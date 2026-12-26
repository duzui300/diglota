"""Unit and integration tests for shared logging, rotation, request IDs, and error handlers."""

from __future__ import annotations

import importlib.util
import io
import json
import logging
import logging.config
import logging.handlers
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

CORE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = CORE_DIR.parents[1]
WIN_DIR = REPO_ROOT / "packages" / "win"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))
if str(WIN_DIR) not in sys.path:
    sys.path.insert(0, str(WIN_DIR))

from app.api import create_app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.jobs import DONE, FAILED, HISTORY_LIMIT, JobManager  # noqa: E402
from app.llm import LLMError  # noqa: E402
from app.logging_setup import (  # noqa: E402
    DEFAULT_BACKUP_COUNT,
    DEFAULT_MAX_BYTES,
    StreamToLogger,
    build_uvicorn_log_config,
    close_managed_handlers,
    configure_logging,
    reset_request_id,
    set_request_id,
)
from app.runtime import App  # noqa: E402
from app.tts import TTSError  # noqa: E402
from app.tutor import Tutor  # noqa: E402


@pytest.fixture(autouse=True)
def _cleanup_managed_logging():
    """Ensure managed handlers created by tests are closed and detached after each test."""
    orig_stdout = sys.stdout
    orig_stderr = sys.stderr
    yield
    sys.stdout = orig_stdout
    sys.stderr = orig_stderr
    close_managed_handlers()


def _wait_for(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    event_name = "message"
    for line in text.splitlines():
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            events.append((event_name, json.loads(line[5:].strip())))
            event_name = "message"
    return events


def _load_web_run_module():
    run_path = REPO_ROOT / "packages" / "web" / "run.py"
    spec = importlib.util.spec_from_file_location("diglota_web_run", run_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------ shared logging_setup --


def test_configure_logging_formats_diglot_info_and_request_id() -> None:
    buf = io.StringIO()
    handlers = configure_logging(level="INFO", console=True, stream=buf)
    assert len(handlers) == 1

    logger = logging.getLogger("diglot.test.sample")
    token = set_request_id("req123456789")
    try:
        logger.info("diglota ready: test event")
    finally:
        reset_request_id(token)

    output = buf.getvalue()
    assert "INFO" in output
    assert "[req123456789]" in output
    assert "diglot.test.sample: diglota ready: test event" in output


def test_configure_logging_level_control() -> None:
    buf = io.StringIO()
    configure_logging(level="WARNING", console=True, stream=buf)

    logger = logging.getLogger("diglot.test.levels")
    logger.info("suppressed info")
    logger.warning("visible warning")

    output = buf.getvalue()
    assert "suppressed info" not in output
    assert "visible warning" in output


def test_rotating_file_handler_rolls_over_and_bounds_backups(tmp_path: Path) -> None:
    log_path = tmp_path / "logs" / "app.log"
    handlers = configure_logging(
        level="INFO",
        log_file=log_path,
        max_bytes=256,
        backup_count=2,
        console=False,
    )
    rotating = [h for h in handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert len(rotating) == 1
    assert rotating[0].maxBytes == 256
    assert rotating[0].backupCount == 2

    logger = logging.getLogger("diglot.test.rotation")
    for idx in range(30):
        logger.info("rotation payload line %02d %s", idx, "x" * 40)

    assert log_path.exists()
    assert (tmp_path / "logs" / "app.log.1").exists()
    assert (tmp_path / "logs" / "app.log.2").exists()
    assert not (tmp_path / "logs" / "app.log.3").exists()


def test_stream_to_logger_buffers_lines_and_prevents_reentrancy() -> None:
    buf = io.StringIO()
    configure_logging(level="INFO", console=True, stream=buf)

    stream = StreamToLogger(logging.getLogger("diglot.stdout"), logging.INFO)
    stream.write("hello ")
    stream.write("world\nline two")
    stream.flush()

    output = buf.getvalue()
    assert "diglot.stdout: hello world" in output
    assert "diglot.stdout: line two" in output
    assert stream.isatty() is False
    assert stream.writable() is True

    # Simulate a re-entrant write from inside a logging call.
    stream._local.writing = True
    try:
        assert stream.write("ignored during reentrancy\n") == len("ignored during reentrancy\n")
    finally:
        stream._local.writing = False
    assert "ignored during reentrancy" not in buf.getvalue()


def test_build_uvicorn_log_config_applies_via_dictconfig_and_rotates(tmp_path: Path) -> None:
    log_path = tmp_path / "reload.log"
    cfg = build_uvicorn_log_config(
        level="INFO",
        log_file=log_path,
        max_bytes=512,
        backup_count=2,
        console=False,
    )
    assert cfg["handlers"]["file"]["class"] == "logging.handlers.RotatingFileHandler"
    assert cfg["handlers"]["file"]["maxBytes"] == 512
    assert cfg["handlers"]["file"]["backupCount"] == 2
    assert cfg["disable_existing_loggers"] is False

    # Simulate Uvicorn applying dictConfig (as happens on startup and --reload).
    logging.config.dictConfig(cfg)
    try:
        token = set_request_id("reloadreq001")
        try:
            logging.getLogger("diglot").info("diglota ready after reload")
        finally:
            reset_request_id(token)
    finally:
        root = logging.getLogger()
        for h in list(root.handlers):
            if isinstance(h, logging.handlers.RotatingFileHandler) and Path(h.baseFilename) == log_path:
                root.removeHandler(h)
                h.close()

    content = log_path.read_text(encoding="utf-8")
    assert "[reloadreq001]" in content
    assert "diglota ready after reload" in content


# ------------------------------------------------------- web runner & desktop --


def test_web_run_bootstraps_rotating_logging_and_passes_log_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    web_run = _load_web_run_module()
    log_path = tmp_path / "web.log"

    captured: dict[str, Any] = {}

    class _FakeServer:
        def __init__(self, config, *, server_file: Path) -> None:
            captured["config"] = config
            captured["server_file"] = server_file
            self.published_server_info = False

        def run(self) -> None:
            # Emit a diglot INFO log while configured by web run bootstrap.
            logging.getLogger("diglot").info("diglota ready: web bootstrap check")

    monkeypatch.setattr(web_run, "_DiglotaServer", _FakeServer)
    monkeypatch.setattr(web_run, "set_shutdown_hook", lambda _app, hook: None)
    monkeypatch.setattr(
        sys,
        "argv",
        ["run.py", "--host", "127.0.0.1", "--port", "8787", "--reload", "--log", str(log_path)],
    )

    web_run.main()

    config = captured["config"]
    assert config.reload is True
    assert isinstance(config.log_config, dict)
    assert config.log_config["handlers"]["file"]["class"] == "logging.handlers.RotatingFileHandler"
    assert Path(config.log_config["handlers"]["file"]["filename"]) == log_path

    # Stdout was routed through StreamToLogger, not a raw second file handle.
    assert isinstance(sys.stdout, StreamToLogger)
    assert isinstance(sys.stderr, StreamToLogger)

    close_managed_handlers()
    text = log_path.read_text(encoding="utf-8")
    assert "diglota ready: web bootstrap check" in text
    assert "http://127.0.0.1:8787" in text


def test_desktop_setup_logging_uses_rotating_handler_and_safe_windowless_stdio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from diglota_win import shell

    settings = Settings(data_dir=tmp_path / "data", corpus_dir=tmp_path / "corpus")
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    path = shell._setup_logging(settings)
    assert path == settings.data_dir / "desktop.log"

    root = logging.getLogger()
    rotating = [
        h for h in root.handlers
        if isinstance(h, logging.handlers.RotatingFileHandler) and Path(h.baseFilename) == path
    ]
    assert len(rotating) == 1
    assert rotating[0].maxBytes == DEFAULT_MAX_BYTES
    assert rotating[0].backupCount == DEFAULT_BACKUP_COUNT

    # Windowless stdout/stderr are StreamToLogger instances (no second file handle).
    assert isinstance(sys.stdout, StreamToLogger)
    assert isinstance(sys.stderr, StreamToLogger)

    print("windowless stdout line")
    print("windowless stderr line", file=sys.stderr)
    logging.getLogger("diglot.desktop").info("desktop started")

    # Force a rollover to confirm no second handle blocks rotation.
    rotating[0].doRollover()
    assert path.exists()
    assert path.with_name("desktop.log.1").exists()

    rolled = path.with_name("desktop.log.1").read_text(encoding="utf-8")
    assert "windowless stdout line" in rolled
    assert "windowless stderr line" in rolled
    assert "desktop started" in rolled


# --------------------------------------------------------- jobs.py logging ----


def test_jobs_worker_failure_logs_traceback_and_transitions_to_failed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    manager = JobManager(workers=1)
    try:
        def failing_work(_ctx):
            raise RuntimeError("boom inside worker")

        with caplog.at_level(logging.ERROR, logger="diglot.jobs"):
            job = manager.submit(kind="import", title="Broken Article", work=failing_work)
            assert _wait_for(lambda: manager.get(job.id).status == FAILED)

        finished = manager.get(job.id)
        assert finished is not None
        assert finished.status == FAILED
        assert "RuntimeError: boom inside worker" in (finished.error or "")

        records = [r for r in caplog.records if r.name == "diglot.jobs" and r.levelno == logging.ERROR]
        assert records, "expected an error log record from diglot.jobs"
        assert records[0].exc_info is not None
        assert "boom inside worker" in str(records[0].exc_info[1])
    finally:
        manager.stop()


def test_jobs_five_store_error_handlers_log_warnings_without_crashing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _BrokenStore:
        def list_jobs(self, limit: int = HISTORY_LIMIT):
            raise OSError("list_jobs disk error")

        def save_job(self, record: dict[str, Any]) -> None:
            raise OSError("save_job disk error")

        def delete_job(self, job_id: str) -> None:
            raise OSError(f"delete_job disk error for {job_id}")

        def clear_finished_jobs(self) -> None:
            raise OSError("clear_finished_jobs disk error")

    with caplog.at_level(logging.WARNING, logger="diglot.jobs"):
        # 1. _load_history failure on init (non-fatal)
        manager = JobManager(workers=1, store=_BrokenStore())
        try:
            # 2. _persist failure during submit & run (non-fatal)
            job = manager.submit(kind="test", title="persist-fail", work=lambda _ctx: {"ok": True})
            assert _wait_for(lambda: manager.get(job.id).status == DONE)

            # 3. _prune_store failure (non-fatal)
            manager._prune_store(["evicted-job-1"])

            # 4. dismiss store deletion failure (non-fatal)
            assert manager.dismiss(job.id) is True

            # 5. clear_finished store failure (non-fatal)
            manager.clear_finished()
        finally:
            manager.stop()

    warnings = [r for r in caplog.records if r.name == "diglot.jobs" and r.levelno == logging.WARNING]
    messages = [r.getMessage() for r in warnings]
    assert any("load job history" in m for m in messages)
    assert any("persist job" in m for m in messages)
    assert any("prune evicted job" in m for m in messages)
    assert any("delete dismissed job" in m for m in messages)
    assert any("clear finished jobs" in m for m in messages)
    assert all(r.exc_info is not None for r in warnings)


# ---------------------------------------------- SSE exercises.py logging ------


def test_sse_explain_and_translate_stream_log_tracebacks_without_leaking_secrets(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir()
    data_dir.mkdir()
    application = App(Settings(corpus_dir=corpus_dir, data_dir=data_dir))
    try:
        api_app = create_app(application)
        client = TestClient(api_app)
        headers = {"X-Diglota-Request": "1"}

        mode = {"error": "llm"}

        class _FailingStreamClient:
            def stream_chat(self, system: str, user: str, **kwargs: Any):
                if mode["error"] == "llm":
                    raise LLMError("provider rate limit")
                raise RuntimeError("secret-db-password-leak")
                yield ""  # pragma: no cover

        application.tutor = Tutor(_FailingStreamClient(), pair=application.active_pair)

        with caplog.at_level(logging.ERROR, logger="diglot.exercises"):
            # 1. explain_stream LLMError
            mode["error"] = "llm"
            r1 = client.post(
                "/api/explain/stream",
                json={"text": "hola", "sentence": "Hola mundo."},
                headers=headers,
            )
            assert r1.status_code == 200
            rid1 = r1.headers.get("X-Request-ID")
            assert rid1
            ev1 = _parse_sse(r1.text)
            assert ev1 == [("error", {"detail": "provider rate limit", "request_id": rid1})]

            # 2. explain_stream unexpected Exception (must not leak secret message or traceback)
            mode["error"] = "unexpected"
            r2 = client.post(
                "/api/explain/stream",
                json={"text": "adios", "sentence": "Adios mundo."},
                headers=headers,
            )
            assert r2.status_code == 200
            rid2 = r2.headers.get("X-Request-ID")
            assert rid2
            ev2 = _parse_sse(r2.text)
            assert ev2 == [("error", {"detail": "Explanation stream failed.", "request_id": rid2})]
            assert "secret-db-password-leak" not in r2.text
            assert "Traceback" not in r2.text

            # 3. translate_stream LLMError
            mode["error"] = "llm"
            r3 = client.post(
                "/api/translate/stream",
                json={"text": "Hola mundo.", "target": "English"},
                headers=headers,
            )
            assert r3.status_code == 200
            rid3 = r3.headers.get("X-Request-ID")
            assert rid3
            ev3 = _parse_sse(r3.text)
            assert ev3 == [("error", {"detail": "provider rate limit", "request_id": rid3})]

            # 4. translate_stream unexpected Exception (must not leak secret message or traceback)
            mode["error"] = "unexpected"
            r4 = client.post(
                "/api/translate/stream",
                json={"text": "Adios mundo.", "target": "English"},
                headers=headers,
            )
            assert r4.status_code == 200
            rid4 = r4.headers.get("X-Request-ID")
            assert rid4
            ev4 = _parse_sse(r4.text)
            assert ev4 == [("error", {"detail": "Translation stream failed.", "request_id": rid4})]
            assert "secret-db-password-leak" not in r4.text
            assert "Traceback" not in r4.text

        exercise_errors = [
            r for r in caplog.records if r.name == "diglot.exercises" and r.levelno == logging.ERROR
        ]
        assert len(exercise_errors) == 4
        assert all(r.exc_info is not None for r in exercise_errors)
    finally:
        application.jobs.stop()
        application.store.close()


# --------------------------- FastAPI request-ID middleware & error handlers --


def test_request_id_header_and_log_correlation_across_responses(tmp_path: Path) -> None:
    buf = io.StringIO()
    configure_logging(level="INFO", console=True, stream=buf)

    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir()
    data_dir.mkdir()
    application = App(Settings(corpus_dir=corpus_dir, data_dir=data_dir))
    try:
        api_app = create_app(application)

        @api_app.get("/api/_test/ping")
        def _ping():
            logging.getLogger("diglot.test.http").info("handling test ping")
            return {"ok": True}

        client = TestClient(api_app)
        resp = client.get("/api/_test/ping")
        assert resp.status_code == 200
        rid = resp.headers.get("X-Request-ID")
        assert rid and rid != "-"

        # Early 403 rejection from same_origin_csrf_guard must still carry X-Request-ID.
        bad_host = client.get("/api/status", headers={"Host": "evil.example.com"})
        assert bad_host.status_code == 403
        assert bad_host.headers.get("X-Request-ID")
        assert bad_host.headers["X-Request-ID"] != rid

        output = buf.getvalue()
        assert f"[{rid}] diglot.test.http: handling test ping" in output
    finally:
        application.jobs.stop()
        application.store.close()


def test_centralized_exception_handlers_status_codes_and_logging(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir()
    data_dir.mkdir()
    application = App(Settings(corpus_dir=corpus_dir, data_dir=data_dir))
    try:
        api_app = create_app(application)

        @api_app.get("/api/_test/llm-fail")
        def _llm_fail():
            raise LLMError("upstream model timeout")

        @api_app.get("/api/_test/tts-fail/{code}")
        def _tts_fail(code: int):
            raise TTSError(f"tts failure {code}", status_code=code if code > 0 else None)

        @api_app.get("/api/_test/boom")
        def _boom():
            raise RuntimeError("TOP_SECRET_API_KEY_12345")

        client = TestClient(api_app, raise_server_exceptions=False)

        with caplog.at_level(logging.WARNING, logger="diglot"):
            # 1. LLMError -> 502 with detail + request_id
            r_llm = client.get("/api/_test/llm-fail")
            assert r_llm.status_code == 502
            rid_llm = r_llm.headers.get("X-Request-ID")
            assert rid_llm
            assert r_llm.json() == {"detail": "upstream model timeout", "request_id": rid_llm}

            # 2. TTSError -> preserves 400/401/403/404/429 and maps other/None to 502
            for code, expected in [
                (400, 400),
                (401, 401),
                (403, 403),
                (404, 404),
                (429, 429),
                (500, 502),
                (0, 502),
            ]:
                r_tts = client.get(f"/api/_test/tts-fail/{code}")
                assert r_tts.status_code == expected
                rid_tts = r_tts.headers.get("X-Request-ID")
                assert rid_tts
                body = r_tts.json()
                assert body["detail"] == f"tts failure {code}"
                assert body["request_id"] == rid_tts

            # 3. RequestValidationError -> 422 preserving FastAPI list detail + request_id
            r_val = client.post(
                "/api/explain",
                json={"sentence": "missing required text field"},
                headers={"X-Diglota-Request": "1"},
            )
            assert r_val.status_code == 422
            rid_val = r_val.headers.get("X-Request-ID")
            assert rid_val
            val_body = r_val.json()
            assert isinstance(val_body["detail"], list)
            assert val_body["detail"]
            assert val_body["request_id"] == rid_val

            # 4. Unhandled Exception -> 500 with no traceback or secrets leaked
            r_500 = client.get("/api/_test/boom")
            assert r_500.status_code == 500
            rid_500 = r_500.headers.get("X-Request-ID")
            assert rid_500
            body_500 = r_500.json()
            assert body_500 == {"detail": "Internal server error", "request_id": rid_500}
            assert "TOP_SECRET_API_KEY_12345" not in r_500.text
            assert "Traceback" not in r_500.text

        # Confirm diagnostic logs were emitted for all 4 handler types
        log_messages = [r.getMessage() for r in caplog.records if r.name == "diglot"]
        assert any("LLM error on GET /api/_test/llm-fail" in m for m in log_messages)
        assert any("TTS error (429) on GET /api/_test/tts-fail/429" in m for m in log_messages)
        assert any("Request validation error on POST /api/explain" in m for m in log_messages)
        unhandled_records = [
            r for r in caplog.records
            if r.name == "diglot" and "Unhandled exception on GET /api/_test/boom" in r.getMessage()
        ]
        assert unhandled_records
        assert unhandled_records[0].exc_info is not None
        assert "TOP_SECRET_API_KEY_12345" in str(unhandled_records[0].exc_info[1])
    finally:
        application.jobs.stop()
        application.store.close()


def test_web_run_non_reload_lookup_override_handler_cleanup_and_server_info_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import uvicorn

    web_run = _load_web_run_module()

    # 1. _DiglotaServer.run() closes managed handlers iff config.log_config is not None
    closed_calls: list[int] = []
    super_runs: list[object] = []
    monkeypatch.setattr(web_run, "close_managed_handlers", lambda: closed_calls.append(1))
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, sockets=None: super_runs.append(sockets))

    async def noop_app(scope, receive, send):
        pass

    srv_with_log = web_run._DiglotaServer(
        uvicorn.Config(
            noop_app,
            host="127.0.0.1",
            port=8787,
            log_config={"version": 1, "disable_existing_loggers": False},
        ),
        server_file=tmp_path / "server.json",
    )
    srv_with_log.run()
    assert len(closed_calls) == 1
    assert len(super_runs) == 1

    srv_no_log = web_run._DiglotaServer(
        uvicorn.Config(noop_app, host="127.0.0.1", port=8787, log_config=None),
        server_file=tmp_path / "server.json",
    )
    srv_no_log.run()
    assert len(closed_calls) == 1
    assert len(super_runs) == 2

    # 2. main() non-reload mode prints lookup override and removes server.json on shutdown
    server_file = tmp_path / "data" / "server.json"
    web_run.write_server_info(server_file, mode="web", host="127.0.0.1", port=8799)
    assert server_file.exists()

    fake_settings = Settings(
        data_dir=tmp_path / "data",
        corpus_dir=tmp_path / "corpus",
        llm_base_url="http://127.0.0.1:11434/v1",
        llm_model="main-model",
        lookup_llm_base_url="http://127.0.0.1:11434/v1",
        lookup_llm_model="fast-lookup-model",
    )
    captured: dict[str, Any] = {}

    class _FakePublishedServer:
        def __init__(self, config, *, server_file: Path) -> None:
            captured["config"] = config
            self._server_file = server_file
            self.published_server_info = False

        def run(self) -> None:
            self.published_server_info = True

    monkeypatch.setattr(web_run.Settings, "load", classmethod(lambda cls: fake_settings))
    monkeypatch.setattr(web_run, "create_app", lambda: object())
    monkeypatch.setattr(web_run, "set_shutdown_hook", lambda _app, _hook: None)
    monkeypatch.setattr(web_run, "_DiglotaServer", _FakePublishedServer)
    monkeypatch.setattr(sys, "argv", ["run.py", "--host", "127.0.0.1", "--port", "8799"])

    web_run.main()

    assert captured["config"].reload is False
    assert not server_file.exists()
    out = capsys.readouterr().out
    assert "lookup   : local/override (fast-lookup-model)" in out


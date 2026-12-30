"""Dedicated tests for central log redaction filtering and error boundary redaction."""

from __future__ import annotations

import io
import json
import logging
import logging.config
import logging.handlers
import sys
import time
import traceback
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

CORE_DIR = Path(__file__).resolve().parents[1]
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from app.api import create_app  # noqa: E402
from app.api.sse import job_event_stream, redact_error_detail  # noqa: E402
from app.config import Settings  # noqa: E402
from app.ingest.finalize import _resolve_anchors  # noqa: E402
from app.ingest.models import _UsageCounter  # noqa: E402
from app.jobs import FAILED, Job  # noqa: E402
from app.jobs.persistence import JobPersistence  # noqa: E402
from app.languages import EN_ES_PAIR  # noqa: E402
from app.llm import LLMClient, LLMError  # noqa: E402
from app.logging_setup import (  # noqa: E402
    SecretRedactionFilter,
    StreamToLogger,
    build_uvicorn_log_config,
    close_managed_handlers,
    configure_logging,
    register_secret_provider,
)
from app.runtime import App  # noqa: E402
from app.store import Store  # noqa: E402
from app.tts import TTSError  # noqa: E402

API_KEY = "sk-central-redact-key-99887766"
PROXY_PASS = "Pr0xyP@ssw0rd!"
PROXY_URL = "http://proxyuser:Pr0xyP%40ssw0rd%21@proxy.internal.invalid:8080"
NEW_API_KEY = "sk-rotated-runtime-key-11223344"
NEW_PROXY_PASS = "RotatedProxySecret99"
NEW_PROXY_URL = f"http://newuser:{NEW_PROXY_PASS}@proxy2.internal.invalid:3128"


@pytest.fixture(autouse=True)
def _reset_logging_and_secret_provider():
    orig_stdout = sys.stdout
    orig_stderr = sys.stderr
    register_secret_provider(None)
    yield
    sys.stdout = orig_stdout
    sys.stderr = orig_stderr
    close_managed_handlers()
    register_secret_provider(None)


def _wait_for(predicate: Any, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _format_records(records: list[logging.LogRecord]) -> str:
    chunks: list[str] = []
    for record in records:
        chunks.append(record.getMessage())
        if record.exc_text:
            chunks.append(record.exc_text)
        elif record.exc_info and record.exc_info[0] is not None:
            chunks.append("".join(traceback.format_exception(*record.exc_info)))
    return "\n".join(chunks)


def _make_app(tmp_path: Path, **settings_kwargs: Any) -> tuple[App, TestClient]:
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir(exist_ok=True)
    data_dir.mkdir(exist_ok=True)
    application = App(Settings(corpus_dir=corpus_dir, data_dir=data_dir, **settings_kwargs))
    api_app = create_app(application)
    return application, TestClient(api_app, raise_server_exceptions=False)


# --------------------------------------------------------------- Settings ---


def test_settings_hides_proxy_in_repr_and_redacts_full_and_partial_proxy_credentials(
    tmp_path: Path,
) -> None:
    settings = Settings(
        corpus_dir=tmp_path / "corpus",
        data_dir=tmp_path / "data",
        llm_api_key=API_KEY,
        proxy=PROXY_URL,
    )

    rendered = repr(settings)
    assert PROXY_URL not in rendered
    assert "proxyuser" not in rendered
    assert "Pr0xyP" not in rendered
    assert API_KEY not in rendered

    secrets = settings.secret_values()
    assert PROXY_URL in secrets
    assert "proxyuser:Pr0xyP%40ssw0rd%21" in secrets
    assert "proxyuser:Pr0xyP@ssw0rd!" in secrets
    assert "Pr0xyP%40ssw0rd%21" in secrets
    assert PROXY_PASS in secrets
    assert API_KEY in secrets
    # Full proxy URL should appear before shorter embedded credential segments.
    assert secrets.index(PROXY_URL) < secrets.index(PROXY_PASS)

    # Full proxy URL, partial password, and API key are all masked.
    full_msg = f"connect failed via {PROXY_URL} using {API_KEY}"
    redacted_full = settings.redact_secrets(full_msg)
    assert PROXY_URL not in redacted_full
    assert "proxyuser" not in redacted_full
    assert API_KEY not in redacted_full
    assert redacted_full == "connect failed via *** using ***"

    partial_msg = f"proxy auth rejected password={PROXY_PASS} and raw=Pr0xyP%40ssw0rd%21"
    redacted_partial = settings.redact_secrets(partial_msg)
    assert PROXY_PASS not in redacted_partial
    assert "Pr0xyP%40ssw0rd%21" not in redacted_partial
    assert "***" in redacted_partial


# ---------------------------------------------------- Central log redaction --


def test_central_log_redaction_masks_console_file_stream_and_uvicorn_without_mutating_exceptions(
    tmp_path: Path,
) -> None:
    settings = Settings(
        corpus_dir=tmp_path / "corpus",
        data_dir=tmp_path / "data",
        llm_api_key=API_KEY,
        proxy=PROXY_URL,
    )
    register_secret_provider(settings.secret_values)

    console_buf = io.StringIO()
    log_path = tmp_path / "logs" / "diglota.log"
    handlers = configure_logging(
        level="INFO",
        log_file=log_path,
        console=True,
        stream=console_buf,
    )
    assert any(isinstance(h, logging.StreamHandler) for h in handlers)
    assert any(isinstance(h, logging.handlers.RotatingFileHandler) for h in handlers)
    for handler in handlers:
        assert any(isinstance(f, SecretRedactionFilter) for f in handler.filters)

    logger = logging.getLogger("diglot.test.redact")
    logger.error("request failed key=%s proxy=%s pass=%s", API_KEY, PROXY_URL, PROXY_PASS)

    original_exc = RuntimeError(f"boom key={API_KEY} proxy={PROXY_URL}")
    try:
        raise original_exc
    except RuntimeError:
        logger.exception("caught exception with key=%s", API_KEY)

    # Original exception object must NOT be mutated in place.
    assert API_KEY in str(original_exc)
    assert PROXY_URL in str(original_exc)

    stream = StreamToLogger(logging.getLogger("diglot.stdout"), logging.INFO)
    stream.write(f"stdout leak key={API_KEY} pass={PROXY_PASS}\n")
    stream.flush()

    close_managed_handlers()

    console_out = console_buf.getvalue()
    file_out = log_path.read_text(encoding="utf-8")
    for output in (console_out, file_out):
        assert API_KEY not in output
        assert PROXY_URL not in output
        assert PROXY_PASS not in output
        assert "proxyuser" not in output
        assert "request failed key=*** proxy=*** pass=***" in output
        assert "caught exception with key=***" in output
        assert "RuntimeError: boom key=*** proxy=***" in output
        assert "stdout leak key=*** pass=***" in output

    # Uvicorn dictConfig handlers must also install SecretRedactionFilter and scrub logs.
    uvicorn_log_path = tmp_path / "logs" / "uvicorn.log"
    cfg = build_uvicorn_log_config(level="INFO", log_file=uvicorn_log_path, console=False)
    assert "redact_secrets" in cfg["filters"]
    assert "redact_secrets" in cfg["handlers"]["file"]["filters"]

    logging.config.dictConfig(cfg)
    try:
        logging.getLogger("uvicorn.error").error("uvicorn leak %s %s", API_KEY, PROXY_URL)
    finally:
        root = logging.getLogger()
        for h in list(root.handlers):
            if isinstance(h, logging.handlers.RotatingFileHandler) and Path(h.baseFilename) == uvicorn_log_path:
                root.removeHandler(h)
                h.close()

    uv_text = uvicorn_log_path.read_text(encoding="utf-8")
    assert API_KEY not in uv_text
    assert PROXY_URL not in uv_text
    assert "uvicorn leak *** ***" in uv_text


def test_runtime_settings_update_immediately_refreshes_central_log_redaction(
    tmp_path: Path,
) -> None:
    buf = io.StringIO()
    configure_logging(level="INFO", console=True, stream=buf)
    application, _client = _make_app(tmp_path, llm_api_key=API_KEY, proxy=PROXY_URL)
    try:
        logger = logging.getLogger("diglot.test.refresh")
        logger.error("before update %s %s", API_KEY, PROXY_PASS)

        application.settings.update_saved({"llm_api_key": NEW_API_KEY})
        application.settings.proxy = NEW_PROXY_URL
        application.settings.apply_saved()
        logger.error("after update %s %s %s", NEW_API_KEY, NEW_PROXY_URL, NEW_PROXY_PASS)

        out = buf.getvalue()
        assert API_KEY not in out
        assert PROXY_PASS not in out
        assert NEW_API_KEY not in out
        assert NEW_PROXY_URL not in out
        assert NEW_PROXY_PASS not in out
        assert "before update *** ***" in out
        assert "after update *** *** ***" in out
    finally:
        application.jobs.stop()
        application.store.close()


# ------------------------------------------------------ HTTP error handlers --


def test_http_llm_tts_and_unhandled_error_handlers_redact_responses_and_logs(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    buf = io.StringIO()
    configure_logging(level="WARNING", console=True, stream=buf)
    application, _client = _make_app(tmp_path, llm_api_key=API_KEY, proxy=PROXY_URL)
    try:
        api_app = create_app(application)

        @api_app.get("/api/_test/http-str")
        def _http_str() -> None:
            raise HTTPException(status_code=400, detail=f"bad request key={API_KEY} proxy={PROXY_URL}")

        @api_app.get("/api/_test/http-dict")
        def _http_dict() -> None:
            raise HTTPException(
                status_code=403,
                detail={"reason": f"denied pass={PROXY_PASS}", "items": [f"key={API_KEY}"]},
            )

        @api_app.get("/api/_test/llm-raw")
        def _llm_raw() -> None:
            raise LLMError(f"upstream rejected {API_KEY} via {PROXY_URL}")

        @api_app.get("/api/_test/tts-raw")
        def _tts_raw() -> None:
            raise TTSError(f"tts rejected {API_KEY} via {PROXY_PASS}", status_code=401)

        @api_app.get("/api/_test/unhandled-secret")
        def _unhandled_secret() -> None:
            raise RuntimeError(f"fatal crash {API_KEY} {PROXY_URL}")

        test_client = TestClient(api_app, raise_server_exceptions=False)

        with caplog.at_level(logging.WARNING, logger="diglot"):
            r_http = test_client.get("/api/_test/http-str")
            assert r_http.status_code == 400
            body_http = r_http.json()
            assert body_http["request_id"] == r_http.headers["X-Request-ID"]
            assert body_http["detail"] == "bad request key=*** proxy=***"

            r_dict = test_client.get("/api/_test/http-dict")
            assert r_dict.status_code == 403
            body_dict = r_dict.json()
            assert body_dict["detail"] == {"reason": "denied pass=***", "items": ["key=***"]}

            r_llm = test_client.get("/api/_test/llm-raw")
            assert r_llm.status_code == 502
            body_llm = r_llm.json()
            assert body_llm["request_id"] == r_llm.headers["X-Request-ID"]
            assert body_llm["detail"] == "upstream rejected *** via ***"

            r_tts = test_client.get("/api/_test/tts-raw")
            assert r_tts.status_code == 401
            body_tts = r_tts.json()
            assert body_tts["request_id"] == r_tts.headers["X-Request-ID"]
            assert body_tts["detail"] == "tts rejected *** via ***"

            r_500 = test_client.get("/api/_test/unhandled-secret")
            assert r_500.status_code == 500
            body_500 = r_500.json()
            assert body_500 == {"detail": "Internal server error", "request_id": r_500.headers["X-Request-ID"]}

        # Shared helper remains exported from app.api.sse
        assert redact_error_detail(f"leak {API_KEY}", application) == "leak ***"

        combined_logs = buf.getvalue() + "\n" + _format_records(caplog.records)
        for secret in (API_KEY, PROXY_URL, PROXY_PASS, "proxyuser"):
            assert secret not in combined_logs
            assert secret not in r_http.text
            assert secret not in r_dict.text
            assert secret not in r_llm.text
            assert secret not in r_tts.text
            assert secret not in r_500.text
    finally:
        application.jobs.stop()
        application.store.close()


# ---------------------------------------------- Background jobs & SQLite -----


def test_failed_job_redacts_sqlite_record_sse_stream_and_logs(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    application, _client = _make_app(tmp_path, llm_api_key=API_KEY, proxy=PROXY_URL)
    try:
        stream_iter = iter(job_event_stream(application.jobs, heartbeat=0.2))
        snapshot_frame = next(stream_iter)
        assert '"type": "snapshot"' in snapshot_frame

        def failing_work(_ctx: Any) -> None:
            raise RuntimeError(f"import failed key={API_KEY} proxy={PROXY_URL}")

        with caplog.at_level(logging.ERROR, logger="diglot.jobs"):
            job = application.jobs.submit(kind="import", title="Secret Test", work=failing_work)
            assert _wait_for(lambda: (j := application.jobs.get(job.id)) is not None and j.status == FAILED)

        # Drain SSE frames until we see the FAILED event.
        sse_frames: list[str] = []
        for _ in range(10):
            frame = next(stream_iter)
            sse_frames.append(frame)
            if '"status": "failed"' in frame:
                break
        stream_iter.close()
        sse_text = "\n".join(sse_frames)

        # 1. In-memory Job error is redacted.
        finished = application.jobs.get(job.id)
        assert finished is not None
        assert finished.status == FAILED
        assert finished.error is not None
        assert API_KEY not in finished.error
        assert PROXY_URL not in finished.error
        assert "RuntimeError: import failed key=*** proxy=***" == finished.error

        # 2. SQLite persisted job row is redacted.
        rows = application.store.list_jobs(limit=10)
        persisted = next(r for r in rows if r["id"] == job.id)
        assert persisted["error"] == "RuntimeError: import failed key=*** proxy=***"
        assert API_KEY not in json.dumps(persisted)
        assert PROXY_URL not in json.dumps(persisted)

        # 3. SSE event stream payload is redacted.
        assert '"status": "failed"' in sse_text
        assert API_KEY not in sse_text
        assert PROXY_URL not in sse_text
        assert "import failed key=*** proxy=***" in sse_text

        # 4. Job logger output is redacted.
        job_logs = _format_records([r for r in caplog.records if r.name == "diglot.jobs"])
        assert API_KEY not in job_logs
        assert PROXY_URL not in job_logs
        assert "***" in job_logs

        # 5. Defense-in-depth: direct JobPersistence.save also redacts error strings.
        store2 = Store(tmp_path / "data" / "direct.db")
        try:
            persistence = JobPersistence(store2, redactor=application.settings.redact_secrets)
            direct_job = Job(id="direct123", kind="import", title="Direct")
            persistence.save(direct_job, status=FAILED, error=f"direct leak {API_KEY} {PROXY_PASS}")
            saved_rows = store2.list_jobs(limit=5)
            assert saved_rows[0]["error"] == "direct leak *** ***"
        finally:
            store2.close()
    finally:
        application.jobs.stop()
        application.store.close()


# ------------------------------------------------ Ingest anchor failures -----


def test_resolve_anchors_logs_warning_with_traceback_and_appends_redacted_note(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = Settings(
        corpus_dir=tmp_path / "corpus",
        data_dir=tmp_path / "data",
        llm_api_key=API_KEY,
        proxy=PROXY_URL,
    )
    register_secret_provider(settings.secret_values)
    buf = io.StringIO()
    configure_logging(level="WARNING", console=True, stream=buf)

    def exploding_anchors(*args: Any, **kwargs: Any) -> Any:
        raise LLMError(f"anchor generation failed key={API_KEY} proxy={PROXY_URL}")

    monkeypatch.setattr("app.ingest.build_anchors", exploding_anchors)

    class _DummyProgress:
        def check(self) -> None:
            return None

    notes: list[str] = []
    client = LLMClient("https://api.example.invalid/v1", API_KEY, "demo-model", max_attempts=1)

    with caplog.at_level(logging.WARNING, logger="diglot.ingest"):
        vocab, grammar = _resolve_anchors(
            client,
            title="Anchor Failure Article",
            woven_text="Hola mundo.",
            focus=[{"target": "hola", "base": "hello"}],
            already_explained=[],
            pair=EN_ES_PAIR,
            model_name="demo-model",
            cache=None,
            usage=_UsageCounter(),
            progress=_DummyProgress(),
            notes=notes,
        )

    assert vocab == []
    assert grammar == []
    assert len(notes) == 1
    assert notes[0] == "post-reading notes could not be generated: LLMError: anchor generation failed key=*** proxy=***"
    assert API_KEY not in notes[0]
    assert PROXY_URL not in notes[0]

    ingest_warnings = [
        r for r in caplog.records if r.name == "diglot.ingest" and r.levelno == logging.WARNING
    ]
    assert len(ingest_warnings) == 1
    assert ingest_warnings[0].exc_info is not None
    assert "Anchor Failure Article" in ingest_warnings[0].getMessage()

    console_out = buf.getvalue()
    assert "diglot.ingest" in console_out
    assert "Traceback (most recent call last):" in console_out
    assert API_KEY not in console_out
    assert PROXY_URL not in console_out
    assert PROXY_PASS not in console_out

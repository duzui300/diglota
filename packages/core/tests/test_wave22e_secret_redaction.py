"""Wave 22E regression tests: centralized secret redaction across LLM, TTS, SSE, and 422 handlers."""

from __future__ import annotations

import io
import json
import logging
import sys
import traceback
import urllib.error
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import net
from app.api import create_app
from app.config import Settings
from app.llm import LLMClient, LLMError
from app.runtime import App
from app.tts import TTSError, synthesize_speech
from app.tutor import Tutor

SECRET = "sk-wave22e-secret-9876543210"
OVERLONG_SECRET = "sk-wave22e-overlong-key-" + ("X" * 520)
HEADERS = {"X-Diglota-Request": "1"}


def _format_records(records: list[logging.LogRecord]) -> str:
    """Format log messages plus any attached exc_info tracebacks to catch chained leaks."""
    chunks: list[str] = []
    for record in records:
        chunks.append(record.getMessage())
        if record.exc_info:
            chunks.append("".join(traceback.format_exception(*record.exc_info)))
    return "\n".join(chunks)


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


def _make_http_error(code: int, body: bytes) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://api.example.invalid/v1/chat/completions",
        code,
        "Unauthorized",
        {},  # type: ignore[arg-type]
        io.BytesIO(body),
    )


class _FakeSSEResponse:
    def __init__(self, lines: list[bytes], content_type: str = "text/event-stream; charset=utf-8"):
        self._lines = list(lines)
        self.headers = {"Content-Type": content_type}

    def __enter__(self) -> _FakeSSEResponse:
        return self

    def __exit__(self, *args: Any) -> bool:
        return False

    def __iter__(self):
        return iter(self._lines)

    def read(self, amt: int = -1) -> bytes:
        raw = b"".join(self._lines)
        return raw if amt < 0 else raw[:amt]


def _make_app(tmp_path: Path, **settings_kwargs: Any) -> tuple[App, TestClient]:
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir(exist_ok=True)
    data_dir.mkdir(exist_ok=True)
    application = App(Settings(corpus_dir=corpus_dir, data_dir=data_dir, **settings_kwargs))
    api_app = create_app(application)
    return application, TestClient(api_app, raise_server_exceptions=False)


# --------------------------------------------------------------- LLMClient --


def test_llm_complete_redacts_http_401_net_error_generic_and_upstream_payload(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = LLMClient("https://api.example.invalid/v1", SECRET, "demo-model", max_attempts=1)

    # 1. HTTP 401 echoing API key
    body = json.dumps({"error": {"message": f"Invalid API key provided: {SECRET}"}}).encode()
    monkeypatch.setattr(
        "app.llm.urllib.request.urlopen",
        lambda req, timeout=None: (_ for _ in ()).throw(_make_http_error(401, body)),
    )
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="diglot.llm"):
        with pytest.raises(LLMError) as caught:
            client.complete("hello")
    assert SECRET not in str(caught.value)
    assert "***" in str(caught.value)
    assert caught.value.status_code == 401
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True
    log_text = _format_records(caplog.records)
    assert SECRET not in log_text
    assert "***" in log_text

    # 2. net.NetError echoing API key
    monkeypatch.setattr(
        "app.llm.urllib.request.urlopen",
        lambda req, timeout=None: (_ for _ in ()).throw(
            net.NetError(f"upstream rejected Bearer {SECRET}", code="network")
        ),
    )
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="diglot.llm"):
        with pytest.raises(LLMError) as caught:
            client.complete("hello")
    assert SECRET not in str(caught.value)
    assert "***" in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True
    log_text = _format_records(caplog.records)
    assert SECRET not in log_text
    assert "***" in log_text

    # 3. Generic Exception echoing API key
    monkeypatch.setattr(
        "app.llm.urllib.request.urlopen",
        lambda req, timeout=None: (_ for _ in ()).throw(RuntimeError(f"socket error for {SECRET}")),
    )
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="diglot.llm"):
        with pytest.raises(LLMError) as caught:
            client.complete("hello")
    assert SECRET not in str(caught.value)
    assert "***" in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True
    log_text = _format_records(caplog.records)
    assert SECRET not in log_text
    assert "***" in log_text

    # 4. Upstream JSON error envelope echoing API key
    err_payload = json.dumps({"error": {"message": f"unauthorized key {SECRET}"}}).encode()
    monkeypatch.setattr(
        "app.llm.urllib.request.urlopen",
        lambda req, timeout=None: io.BytesIO(err_payload),
    )
    with pytest.raises(LLMError) as caught:
        client.complete("hello")
    assert SECRET not in str(caught.value)
    assert "***" in str(caught.value)
    assert caught.value.__cause__ is None


def test_llm_stream_chat_redacts_http_net_generic_and_sse_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = LLMClient("https://api.example.invalid/v1", SECRET, "demo-model", max_attempts=1)

    # 1. HTTP 401 echoing API key
    body = json.dumps({"error": {"message": f"Incorrect API key: {SECRET}"}}).encode()
    monkeypatch.setattr(
        "app.llm.urllib.request.urlopen",
        lambda req, timeout=None: (_ for _ in ()).throw(_make_http_error(401, body)),
    )
    with pytest.raises(LLMError) as caught:
        list(client.stream_chat("sys", "hello"))
    assert SECRET not in str(caught.value)
    assert "***" in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True

    # 2. net.NetError echoing API key
    monkeypatch.setattr(
        "app.llm.urllib.request.urlopen",
        lambda req, timeout=None: (_ for _ in ()).throw(
            net.NetError(f"TLS failed with {SECRET}", code="tls_error")
        ),
    )
    with pytest.raises(LLMError) as caught:
        list(client.stream_chat("sys", "hello"))
    assert SECRET not in str(caught.value)
    assert "***" in str(caught.value)
    assert caught.value.__cause__ is None

    # 3. Generic Exception echoing API key on open
    monkeypatch.setattr(
        "app.llm.urllib.request.urlopen",
        lambda req, timeout=None: (_ for _ in ()).throw(RuntimeError(f"proxy auth failed {SECRET}")),
    )
    with pytest.raises(LLMError) as caught:
        list(client.stream_chat("sys", "hello"))
    assert SECRET not in str(caught.value)
    assert "***" in str(caught.value)
    assert caught.value.__cause__ is None

    # 4. SSE error chunk echoing API key
    sse_err = [f'data: {{"error":{{"message":"invalid token {SECRET}"}}}}\n'.encode()]
    monkeypatch.setattr(
        "app.llm.urllib.request.urlopen",
        lambda req, timeout=None: _FakeSSEResponse(sse_err),
    )
    with pytest.raises(LLMError) as caught:
        list(client.stream_chat("sys", "hello"))
    assert SECRET not in str(caught.value)
    assert "***" in str(caught.value)
    assert caught.value.__cause__ is None

    # 5. Generic Exception raised while iterating stream body
    class _ExplodingBodyResponse(_FakeSSEResponse):
        def __iter__(self):
            raise RuntimeError(f"mid-stream disconnect with {SECRET}")

    monkeypatch.setattr(
        "app.llm.urllib.request.urlopen",
        lambda req, timeout=None: _ExplodingBodyResponse([]),
    )
    with pytest.raises(LLMError) as caught:
        list(client.stream_chat("sys", "hello"))
    assert SECRET not in str(caught.value)
    assert "***" in str(caught.value)
    assert caught.value.__cause__ is None


# --------------------------------------- llm_error_handler & _cached_sse --


def test_llm_error_handler_and_sse_stream_never_leak_api_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    application, client = _make_app(
        tmp_path,
        llm_base_url="https://api.example.invalid/v1",
        llm_api_key=SECRET,
        llm_model="demo-model",
    )
    try:
        llm = LLMClient("https://api.example.invalid/v1", SECRET, "demo-model", max_attempts=1)
        application.tutor = Tutor(llm, pair=application.active_pair)

        # 1. /api/explain (non-streaming -> llm_error_handler -> 502)
        body = json.dumps({"error": {"message": f"Invalid API key: {SECRET}"}}).encode()
        monkeypatch.setattr(
            "app.llm.urllib.request.urlopen",
            lambda req, timeout=None: (_ for _ in ()).throw(_make_http_error(401, body)),
        )
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="diglot"):
            resp = client.post(
                "/api/explain",
                json={"text": "hola", "sentence": "Hola mundo."},
                headers=HEADERS,
            )
        assert resp.status_code == 502
        assert resp.headers.get("X-Request-ID")
        payload = resp.json()
        assert payload["request_id"] == resp.headers["X-Request-ID"]
        assert SECRET not in resp.text
        assert "***" in payload["detail"]
        log_text = _format_records(caplog.records)
        assert SECRET not in log_text
        assert "***" in log_text

        # 2. /api/explain/stream (SSE -> _cached_sse_stream with real LLMClient)
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger="diglot.exercises"):
            sse_resp = client.post(
                "/api/explain/stream",
                json={"text": "hola", "sentence": "Hola mundo."},
                headers=HEADERS,
            )
        assert sse_resp.status_code == 200
        events = _parse_sse(sse_resp.text)
        assert len(events) == 1 and events[0][0] == "error"
        assert SECRET not in sse_resp.text
        assert "***" in events[0][1]["detail"]
        sse_log_text = _format_records(caplog.records)
        assert SECRET not in sse_log_text
        assert "***" in sse_log_text

        # 3. /api/translate/stream defense-in-depth when a stub raises an unredacted LLMError
        class _LeakyStubClient:
            def stream_chat(self, system: str, user: str, **kwargs: Any):
                raise LLMError(f"upstream failure leaking {SECRET}")
                yield ""  # pragma: no cover

        application.tutor = Tutor(_LeakyStubClient(), pair=application.active_pair)
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger="diglot.exercises"):
            tr_resp = client.post(
                "/api/translate/stream",
                json={"text": "Hola mundo.", "target": "English"},
                headers=HEADERS,
            )
        assert tr_resp.status_code == 200
        tr_events = _parse_sse(tr_resp.text)
        assert len(tr_events) == 1 and tr_events[0][0] == "error"
        assert SECRET not in tr_resp.text
        assert "***" in tr_events[0][1]["detail"]
        tr_log_text = _format_records(caplog.records)
        assert SECRET not in tr_log_text
        assert "***" in tr_log_text
    finally:
        application.jobs.stop()
        application.store.close()


# --------------------------------------------------------------- TTSClient --


def test_synthesize_speech_generic_exception_redacts_api_key_and_handler_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def explode_http(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(f"unexpected transport error with key {SECRET}")

    monkeypatch.setattr("app.tts.net.http_request", explode_http)
    with pytest.raises(TTSError) as caught:
        synthesize_speech(
            base_url="https://tts.example.invalid/v1",
            api_key=SECRET,
            model="tts-1",
            voice="alloy",
            text="Hola",
        )
    assert caught.value.status_code == 502
    assert SECRET not in str(caught.value)
    assert "***" in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True

    # Verify through tts_error_handler on /api/tts/speak
    application, client = _make_app(
        tmp_path,
        tts_provider="openai_compat",
        tts_base_url="https://tts.example.invalid/v1",
        tts_api_key=SECRET,
        tts_model="tts-1",
    )
    try:
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger="diglot"):
            resp = client.post(
                "/api/tts/speak",
                json={"text": "Hola mundo", "role": "target"},
                headers=HEADERS,
            )
        assert resp.status_code == 502
        assert resp.headers.get("X-Request-ID")
        body = resp.json()
        assert body["request_id"] == resp.headers["X-Request-ID"]
        assert SECRET not in resp.text
        assert "***" in body["detail"]
        log_text = _format_records(caplog.records)
        assert SECRET not in log_text
        assert "***" in log_text
    finally:
        application.jobs.stop()
        application.store.close()


# ------------------------------------------------- 422 validation_error --


@pytest.mark.parametrize(
    ("path", "payload", "expected_field"),
    [
        ("/api/settings", {"llm_api_key": OVERLONG_SECRET}, "llm_api_key"),
        ("/api/settings", {"lookup_llm_api_key": OVERLONG_SECRET}, "lookup_llm_api_key"),
        ("/api/settings", {"weave_llm_api_key": OVERLONG_SECRET}, "weave_llm_api_key"),
        ("/api/settings", {"tts_api_key": OVERLONG_SECRET}, "tts_api_key"),
        ("/api/settings/test", {"role": "default", "api_key": OVERLONG_SECRET}, "api_key"),
        ("/api/tts/test", {"provider": "openai_compat", "api_key": OVERLONG_SECRET}, "api_key"),
    ],
)
def test_validation_error_422_omits_raw_api_key_in_response_and_logs(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    path: str,
    payload: dict[str, Any],
    expected_field: str,
) -> None:
    application, client = _make_app(tmp_path)
    try:
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="diglot"):
            resp = client.post(path, json=payload, headers=HEADERS)

        assert resp.status_code == 422
        rid = resp.headers.get("X-Request-ID")
        assert rid
        body = resp.json()
        assert body["request_id"] == rid
        assert isinstance(body["detail"], list) and body["detail"]

        first = body["detail"][0]
        assert expected_field in first["loc"]
        assert first.get("msg")
        assert all("input" not in entry for entry in body["detail"] if isinstance(entry, dict))

        assert OVERLONG_SECRET not in resp.text
        assert "sk-wave22e-overlong-key-" not in resp.text

        log_text = _format_records(caplog.records)
        assert "Request validation error" in log_text
        assert OVERLONG_SECRET not in log_text
        assert "sk-wave22e-overlong-key-" not in log_text
    finally:
        application.jobs.stop()
        application.store.close()

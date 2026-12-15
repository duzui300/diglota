"""Tests for token-by-token SSE streaming in LLMClient, Tutor, and exercise routes."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api import create_app
from app.config import Settings
from app.llm import LLMClient, LLMError
from app.runtime import App
from app.tutor import Tutor


class _FakeHTTPResponse:
    def __init__(self, lines: list[bytes], content_type: str = "text/event-stream; charset=utf-8"):
        self._lines = lines
        self.headers = {"Content-Type": content_type}

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: Any) -> bool:
        return False

    def __iter__(self):
        return iter(self._lines)

    def read(self) -> bytes:
        return b"".join(self._lines)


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


def test_llm_stream_chat_yields_sse_deltas_and_strips_think(monkeypatch):
    lines = [
        b'data: {"choices":[{"delta":{"content":"<think>hidden"}}]}\n',
        b'data: {"choices":[{"delta":{"content":" thought</think>Hello "}}]}\n',
        b'data: {"choices":[{"delta":{"content":"world"}}]}\n',
        b"data: [DONE]\n",
    ]
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _FakeHTTPResponse(lines))
    client = LLMClient("https://example.invalid/v1", "sk-test", "demo")
    chunks = list(client.stream_chat("sys", "hi"))
    assert chunks == ["Hello ", "world"]


def test_llm_stream_chat_falls_back_to_json_and_raises_on_error(monkeypatch):
    ok_body = json.dumps({"choices": [{"message": {"content": "Full reply"}}]}).encode()
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=None: _FakeHTTPResponse([ok_body], content_type="application/json"),
    )
    client = LLMClient("https://example.invalid/v1", "sk-test", "demo")
    assert list(client.stream_chat("sys", "hi")) == ["Full reply"]

    err_lines = [b'data: {"error":{"message":"rate limit"}}\n']
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _FakeHTTPResponse(err_lines))
    with pytest.raises(LLMError, match="rate limit"):
        list(client.stream_chat("sys", "hi"))


def test_explain_and_translate_stream_routes_and_caching(tmp_path: Path):
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir()
    data_dir.mkdir()
    application = App(Settings(corpus_dir=corpus_dir, data_dir=data_dir))
    try:
        api_app = create_app(application)
        client = TestClient(api_app)
        headers = {"X-Diglota-Request": "1"}

        resp_off = client.post("/api/explain/stream", json={"text": "hola", "sentence": "Hola mundo."}, headers=headers)
        assert resp_off.status_code == 503

        calls = {"explain": 0, "translate": 0}

        class _StubClient:
            def stream_chat(self, system, user, **kwargs):
                if "Translate this sentence" in user:
                    calls["translate"] += 1
                    yield "Hello "
                    yield "world."
                else:
                    calls["explain"] += 1
                    yield "- **Means:** "
                    yield "hello"

        application.tutor = Tutor(_StubClient(), pair=application.active_pair)

        r1 = client.post("/api/explain/stream", json={"text": "hola", "sentence": "Hola mundo."}, headers=headers)
        assert r1.status_code == 200
        assert "text/event-stream" in r1.headers["content-type"]
        ev1 = _parse_sse(r1.text)
        assert [e[0] for e in ev1] == ["delta", "delta", "done"]
        assert ev1[-1][1] == {"explanation": "- **Means:** hello", "cached": False}
        assert calls["explain"] == 1

        r2 = client.post("/api/explain/stream", json={"text": "hola", "sentence": "Hola mundo."}, headers=headers)
        ev2 = _parse_sse(r2.text)
        assert ev2[-1][1] == {"explanation": "- **Means:** hello", "cached": True}
        assert calls["explain"] == 1

        t1 = client.post(
            "/api/translate/stream",
            json={"text": "Hola mundo.", "target": "English"},
            headers=headers,
        )
        assert t1.status_code == 200
        tev1 = _parse_sse(t1.text)
        assert [e[0] for e in tev1] == ["delta", "delta", "done"]
        assert tev1[-1][1] == {"translation": "Hello world.", "target": "English", "cached": False}
        assert calls["translate"] == 1

        t2 = client.post(
            "/api/translate/stream",
            json={"text": "Hola mundo.", "target": "English"},
            headers=headers,
        )
        tev2 = _parse_sse(t2.text)
        assert tev2[-1][1] == {"translation": "Hello world.", "target": "English", "cached": True}
        assert calls["translate"] == 1
    finally:
        application.store.close()

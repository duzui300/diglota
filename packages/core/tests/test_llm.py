"""Tests for the LLM client's handling of answers that do not come back whole.

The interesting failures are not network failures -- those are retried and were
already understood. They are answers that arrive *cut short*: valid text, valid
JSON syntax right up to the point where the budget ran out, and a
``finish_reason`` that says exactly what happened. A lesson woven from the
reader's own writing lost its whole vocabulary box this way, and because the
anchors degrade softly by design, the only sign was a lesson with an empty
vocabulary box and a line in the report.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.llm import LLMClient, LLMError


class FakeHTTP:
    """Answers with a scripted sequence of completions, and records the requests."""

    def __init__(self, *answers: tuple[str, str]):
        self.answers = list(answers)
        self.asked: list[dict] = []

    def __call__(self, request, timeout=None):
        body = json.loads(request.data.decode())
        self.asked.append(body)
        content, finish = self.answers.pop(0)
        payload = {
            "model": "scripted",
            "choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20},
        }
        return io.BytesIO(json.dumps(payload).encode())


@pytest.fixture()
def client(monkeypatch):
    def build(*answers):
        fake = FakeHTTP(*answers)
        monkeypatch.setattr("app.llm.urllib.request.urlopen", fake)
        return LLMClient("https://example.invalid/v1", "k", "scripted", max_attempts=1), fake

    return build


def test_a_truncated_answer_is_asked_for_again_with_more_room(client):
    """The retry is the whole point: the content was fine, it simply stopped."""
    llm, fake = client(('{"vocab": [{"term": "el río"', "length"),
                       ('{"vocab": [{"term": "el río"}], "grammar": []}', "stop"))
    data, _result = llm.complete_json("give me JSON", max_tokens=1000)
    assert data == {"vocab": [{"term": "el río"}], "grammar": []}
    assert len(fake.asked) == 2
    assert fake.asked[0]["max_tokens"] == 1000
    assert fake.asked[1]["max_tokens"] > 1000, "the second attempt needs more room"


def test_an_unparseable_answer_that_was_not_cut_off_is_not_retried(client):
    """Asking again only helps when the answer ran out of room. A model that
    simply refused gives the same refusal, and the cost of finding that out twice
    is paid on every lesson."""
    llm, fake = client(("I would rather not.", "stop"))
    with pytest.raises(LLMError) as caught:
        llm.complete_json("give me JSON", max_tokens=1000)
    assert len(fake.asked) == 1
    assert "could not parse JSON" in str(caught.value)


def test_the_retry_is_bounded(client):
    """A model that truncates at every budget must not be asked forever -- the
    call is inside a job that is spending the reader's time."""
    llm, fake = client(('{"vocab": [', "length"), ('{"vocab": [', "length"))
    with pytest.raises(LLMError):
        llm.complete_json("give me JSON", max_tokens=1000)
    assert len(fake.asked) == 2, fake.asked


def test_json_wrapped_in_prose_or_fences_still_parses(client):
    """Models add a sentence before the JSON even in JSON mode, and this is the
    path that already existed -- it must keep working through the refactor."""
    llm, _ = client(('Sure, here it is:\n```json\n{"a": [1, 2]}\n```\nHope that helps.', "stop"))
    data, _ = llm.complete_json("give me JSON")
    assert data == {"a": [1, 2]}


def test_an_empty_answer_is_still_an_error(client):
    llm, _ = client(("", "stop"))
    with pytest.raises(LLMError):
        llm.complete_json("give me JSON")


def test_operation_cancelled_subclasses_propagate_through_complete(monkeypatch):
    from app.errors import OperationCancelled
    from app.ingest import _AbortWeave
    from app.jobs import JobCancelled

    class CustomCancelled(OperationCancelled):
        pass

    assert issubclass(JobCancelled, OperationCancelled)
    assert issubclass(_AbortWeave, OperationCancelled)

    calls = 0

    def fail_on_call(request, timeout=None):
        nonlocal calls
        calls += 1
        raise CustomCancelled("stopped by caller")

    monkeypatch.setattr("app.llm.urllib.request.urlopen", fail_on_call)
    llm = LLMClient("https://example.invalid/v1", "k", "scripted", max_attempts=3)
    with pytest.raises(CustomCancelled, match="stopped by caller"):
        llm.complete("hi")
    assert calls == 1


def test_net_read_bounded_enforces_limit_and_zero_arg_stub_fallback(monkeypatch):
    from app import net
    from app.llm import MAX_LLM_RESPONSE_BYTES

    class ZeroArgStub:
        def __init__(self, data: bytes) -> None:
            self._data = data

        def read(self) -> bytes:
            return self._data

        def __enter__(self) -> ZeroArgStub:
            return self

        def __exit__(self, *args) -> bool:
            return False

    assert net.read_bounded(ZeroArgStub(b"hello"), 10) == b"hello"
    with pytest.raises(net.NetError) as exc_info:
        net.read_bounded(ZeroArgStub(b"x" * 11), 10)
    assert exc_info.value.code == "too_large"

    oversized = b"x" * (MAX_LLM_RESPONSE_BYTES + 1)
    monkeypatch.setattr("app.llm.urllib.request.urlopen", lambda req, timeout=None: ZeroArgStub(oversized))
    llm = LLMClient("https://example.invalid/v1", "k", "scripted", max_attempts=1)
    with pytest.raises(LLMError, match="4 MiB"):
        llm.complete("hi")


def _make_tracking_http_error(
    code: int,
    body: object = b"",
    *,
    read_exc: Exception | None = None,
):
    import urllib.error

    class TrackingFP:
        def __init__(self) -> None:
            self._buf = io.BytesIO(body) if isinstance(body, bytes) else None
            self.read_args: list[int | None] = []
            self.closed = False

        def read(self, amt: int | None = None):
            self.read_args.append(amt)
            if read_exc is not None:
                raise read_exc
            if self._buf is None:
                return body
            return self._buf.read(amt)

        def close(self) -> None:
            self.closed = True
            if self._buf is not None:
                self._buf.close()

    fp = TrackingFP()
    err = urllib.error.HTTPError(
        "https://example.invalid/v1/chat/completions",
        code,
        "err",
        {},
        fp,  # type: ignore[arg-type]
    )
    return err, fp


def test_complete_bounds_and_closes_http_error_body(monkeypatch):
    from app.llm import _MAX_HTTP_ERROR_BYTES, _MAX_HTTP_ERROR_CHARS

    err, fp = _make_tracking_http_error(500, b"A" * 10000)

    def fail_http(request, timeout=None):
        raise err

    monkeypatch.setattr("app.llm.urllib.request.urlopen", fail_http)
    llm = LLMClient("https://example.invalid/v1", "k", "scripted", max_attempts=1)
    with pytest.raises(LLMError) as caught:
        llm.complete("hi")

    assert caught.value.status_code == 500
    assert fp.read_args == [_MAX_HTTP_ERROR_BYTES]
    assert fp.closed is True
    assert f"HTTP 500: {'A' * _MAX_HTTP_ERROR_CHARS}" in str(caught.value)
    assert "A" * (_MAX_HTTP_ERROR_CHARS + 1) not in str(caught.value)


def test_stream_chat_bounds_and_closes_http_error_body(monkeypatch):
    from app.llm import _MAX_HTTP_ERROR_BYTES, _MAX_HTTP_ERROR_CHARS

    err, fp = _make_tracking_http_error(502, b"B" * 10000)

    def fail_http(request, timeout=None):
        raise err

    monkeypatch.setattr("app.llm.urllib.request.urlopen", fail_http)
    llm = LLMClient("https://example.invalid/v1", "k", "scripted", max_attempts=1)
    with pytest.raises(LLMError) as caught:
        list(llm.stream_chat(None, "hi"))

    assert caught.value.status_code == 502
    assert fp.read_args == [_MAX_HTTP_ERROR_BYTES]
    assert fp.closed is True
    assert str(caught.value) == f"HTTP 502: {'B' * _MAX_HTTP_ERROR_CHARS}"


def test_http_error_reader_handles_oserror_and_non_bytes_and_closes():
    from app.llm import _MAX_HTTP_ERROR_BYTES, _read_http_error_detail

    os_err, os_fp = _make_tracking_http_error(500, read_exc=OSError("connection reset"))
    assert _read_http_error_detail(os_err) == ""
    assert os_fp.read_args == [_MAX_HTTP_ERROR_BYTES]
    assert os_fp.closed is True

    none_err, none_fp = _make_tracking_http_error(500, body=None)
    assert _read_http_error_detail(none_err) == ""
    assert none_fp.read_args == [_MAX_HTTP_ERROR_BYTES]
    assert none_fp.closed is True

    str_err, str_fp = _make_tracking_http_error(500, body="unexpected-string")
    assert _read_http_error_detail(str_err) == ""
    assert str_fp.read_args == [_MAX_HTTP_ERROR_BYTES]
    assert str_fp.closed is True


def test_complete_downgrades_on_http_400_and_422_with_bounded_error_read(monkeypatch):
    from app.llm import _MAX_HTTP_ERROR_BYTES

    err_400, fp_400 = _make_tracking_http_error(400, b'{"error": "unknown parameter: reasoning_effort"}')
    err_422, fp_422 = _make_tracking_http_error(422, b'{"error": "response_format json_object is not supported"}')
    asked: list[dict] = []

    def scripted_urlopen(request, timeout=None):
        asked.append(json.loads(request.data.decode()))
        if len(asked) == 1:
            raise err_400
        if len(asked) == 2:
            raise err_422
        payload = {
            "model": "scripted",
            "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 5},
        }
        return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr("app.llm.urllib.request.urlopen", scripted_urlopen)
    llm = LLMClient("https://example.invalid/v1", "k", "scripted", max_attempts=1)
    result = llm.complete("hi", json_mode=True, effort="low")

    assert result.text == '{"ok": true}'
    assert len(asked) == 3
    assert "reasoning_effort" in asked[0] and "response_format" in asked[0]
    assert "reasoning_effort" not in asked[1] and "response_format" in asked[1]
    assert "reasoning_effort" not in asked[2] and "response_format" not in asked[2]
    assert fp_400.read_args == [_MAX_HTTP_ERROR_BYTES] and fp_400.closed is True
    assert fp_422.read_args == [_MAX_HTTP_ERROR_BYTES] and fp_422.closed is True


def test_stream_chat_downgrades_on_http_400_and_422_with_bounded_error_read(monkeypatch):
    from app.llm import _MAX_HTTP_ERROR_BYTES

    err_400, fp_400 = _make_tracking_http_error(400, b'{"error": "unrecognized parameter: reasoning_effort"}')
    err_422, fp_422 = _make_tracking_http_error(422, b'{"error": "stream is not supported"}')
    asked: list[dict] = []

    def scripted_urlopen(request, timeout=None):
        asked.append(json.loads(request.data.decode()))
        if len(asked) == 1:
            raise err_400
        if len(asked) == 2:
            raise err_422
        payload = {
            "model": "scripted",
            "choices": [{"message": {"content": "streamed fallback"}, "finish_reason": "stop"}],
        }
        return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr("app.llm.urllib.request.urlopen", scripted_urlopen)
    llm = LLMClient("https://example.invalid/v1", "k", "scripted", max_attempts=1)
    chunks = list(llm.stream_chat(None, "hi", effort="low"))

    assert "".join(chunks) == "streamed fallback"
    assert len(asked) == 3
    assert "reasoning_effort" in asked[0] and asked[0].get("stream") is True
    assert "reasoning_effort" not in asked[1] and asked[1].get("stream") is True
    assert "reasoning_effort" not in asked[2] and "stream" not in asked[2]
    assert fp_400.read_args == [_MAX_HTTP_ERROR_BYTES] and fp_400.closed is True
    assert fp_422.read_args == [_MAX_HTTP_ERROR_BYTES] and fp_422.closed is True



"""Wire protocol decoding, bounded reads, SSE parsing, and JSON validation."""

from __future__ import annotations

import json
import urllib.error
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from .. import net
from .models import _MAX_HTTP_ERROR_BYTES, _MAX_HTTP_ERROR_CHARS, MAX_LLM_RESPONSE_BYTES, LLMError


def _read_http_error_detail(
    exc: urllib.error.HTTPError,
    *,
    max_bytes: int = _MAX_HTTP_ERROR_BYTES,
    max_chars: int = _MAX_HTTP_ERROR_CHARS,
) -> str:
    """Read a bounded snippet from an HTTPError body and always close the stream."""
    try:
        raw = exc.read(max_bytes)
        if not isinstance(raw, bytes):
            return ""
        return raw.decode("utf-8", "replace")[:max_chars]
    except Exception:
        return ""
    finally:
        try:
            exc.close()
        except Exception:
            pass


def _content_text(message: dict[str, Any]) -> str:
    """Pull the assistant text out of a message.

    ``content`` is a string on most providers, but the OpenAI schema also
    allows a list of typed parts (``[{"type": "text", "text": ...}]``) and some
    gateways return that.
    """
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                text = part.get("text") or part.get("content")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts).strip()
    return ""


def _format_size_limit(limit: int) -> str:
    if limit >= 1024 * 1024 and limit % (1024 * 1024) == 0:
        return f"{limit // (1024 * 1024)} MiB"
    return f"{limit} bytes"


def _read_llm_bytes(
    response: Any,
    limit: int = MAX_LLM_RESPONSE_BYTES,
    *,
    cancel_check: Callable[[], None] | None = None,
) -> bytes:
    try:
        return net.read_bounded(response, limit, cancel_check=cancel_check)
    except net.NetError as exc:
        if exc.code == "too_large":
            raise LLMError(f"LLM response exceeded {_format_size_limit(limit)} limit") from exc
        raise


def _line_byte_len(raw_line: Any) -> int:
    if isinstance(raw_line, (bytes, bytearray)):
        return len(raw_line)
    return len(str(raw_line).encode("utf-8"))


def _iter_bounded_lines(response: Any, limit: int = MAX_LLM_RESPONSE_BYTES) -> Iterator[Any]:
    readline = getattr(response, "readline", None)
    total = 0
    if callable(readline):
        while True:
            remaining = limit - total
            try:
                raw_line = readline(remaining + 1)
            except TypeError:
                raw_line = readline()
            if not raw_line:
                break
            total += _line_byte_len(raw_line)
            if total > limit:
                raise LLMError(f"LLM response exceeded {limit // (1024 * 1024)} MiB limit")
            yield raw_line
        return
    for raw_line in response:
        total += _line_byte_len(raw_line)
        if total > limit:
            raise LLMError(f"LLM response exceeded {limit // (1024 * 1024)} MiB limit")
        yield raw_line


def _open_response_body(
    response: Any,
    *,
    cancel_check: Callable[[], None] | None = None,
) -> tuple[str | None, Iterable[Any] | None]:
    """Return ``(json_text, None)`` for JSON bodies or ``(None, lines)`` for SSE streams."""
    headers = getattr(response, "headers", None)
    content_type = str(headers.get("Content-Type", "") if headers else "").lower()
    if "text/event-stream" in content_type:
        return None, _iter_bounded_lines(response, MAX_LLM_RESPONSE_BYTES)
    raw = _read_llm_bytes(response, MAX_LLM_RESPONSE_BYTES, cancel_check=cancel_check)
    text = raw.decode("utf-8", "replace")
    stripped = text.lstrip()
    if stripped.startswith("data:"):
        return None, text.splitlines()
    return stripped, None


def _iter_sse_chunks(
    lines: Iterable[Any],
    *,
    cancel_check: Callable[[], None] | None = None,
) -> Iterator[dict[str, Any]]:
    """Parse OpenAI-compatible SSE ``data:`` lines into JSON chunk dicts."""
    for raw_line in lines:
        if cancel_check is not None:
            cancel_check()
        line = (
            raw_line.decode("utf-8", "replace")
            if isinstance(raw_line, (bytes, bytearray))
            else str(raw_line)
        ).strip()
        if not line or line.startswith(":") or not line.startswith("data:"):
            continue
        data_str = line[5:].strip()
        if data_str == "[DONE]":
            return
        try:
            chunk = json.loads(data_str)
        except json.JSONDecodeError:
            continue
        if isinstance(chunk, dict):
            yield chunk


def _extract_delta_content(delta: dict[str, Any]) -> str:
    piece = _content_text(delta) if isinstance(delta.get("content"), list) else delta.get("content")
    return piece if isinstance(piece, str) else ""


def _upstream_error_detail(err: Any) -> str:
    detail = err.get("message") if isinstance(err, dict) else str(err)
    return str(detail or err)


def _validate_completion_envelope(data: Any, *, include_keys: bool = True) -> dict[str, Any]:
    """Validate an OpenAI-compatible JSON completion envelope and return its first choice."""
    if not isinstance(data, dict):
        raise LLMError(f"malformed completion payload ({type(data).__name__})")
    if data.get("error"):
        raise LLMError(f"upstream error in response: {_upstream_error_detail(data['error'])}")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        if include_keys:
            raise LLMError(f"malformed completion response: missing choices (keys={sorted(data)})")
        raise LLMError("malformed completion response: missing choices")
    return choices[0]


def _consume_sse_choice(
    chunk: dict[str, Any],
    content_parts: list[str],
    reasoning_parts: list[str],
) -> str | None:
    """Extract content, reasoning, and optional finish_reason from one SSE chunk."""
    choices = chunk.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return None
    c0 = choices[0]
    delta = c0.get("delta") or c0.get("message") or {}
    if isinstance(delta, dict):
        piece = _extract_delta_content(delta)
        if piece:
            content_parts.append(piece)
        rc = delta.get("reasoning_content") or delta.get("reasoning")
        if isinstance(rc, str) and rc:
            reasoning_parts.append(rc)
    finish = c0.get("finish_reason")
    return str(finish) if finish else None


def _read_completion_response(
    response: Any, *, cancel_check: Callable[[], None] | None = None
) -> dict[str, Any]:
    """Read either a standard JSON response or an OpenAI-compatible SSE stream."""
    json_text, line_iter = _open_response_body(response, cancel_check=cancel_check)
    if json_text is not None:
        parsed: dict[str, Any] = json.loads(json_text)
        return parsed

    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    finish_reason = ""
    model_name = ""
    usage: dict[str, Any] = {}

    for chunk in _iter_sse_chunks(line_iter or (), cancel_check=cancel_check):
        if chunk.get("error"):
            return {"error": chunk["error"]}
        if chunk.get("model"):
            model_name = str(chunk["model"])
        if isinstance(chunk.get("usage"), dict):
            usage = chunk["usage"]
        chunk_finish = _consume_sse_choice(chunk, content_parts, reasoning_parts)
        if chunk_finish:
            finish_reason = chunk_finish

    message: dict[str, Any] = {"content": "".join(content_parts)}
    if reasoning_parts:
        message["reasoning_content"] = "".join(reasoning_parts)
    return {
        "model": model_name,
        "choices": [{"message": message, "finish_reason": finish_reason}],
        "usage": usage,
    }


def _loads_lenient(cleaned: str) -> Any | None:
    """Parse JSON, tolerating a sentence of commentary around it.

    Models wrap JSON in prose even in JSON mode, so the outermost brace or bracket
    span is tried as well as the whole string. ``None`` means it could not be
    parsed at all -- no valid JSON document parses to None, so the caller can use
    it as the failure marker.
    """
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = cleaned.find(opener), cleaned.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                continue
    return None

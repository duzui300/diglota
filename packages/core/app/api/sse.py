"""Server-Sent Events wire framing, request-ID binding, and cached streaming helpers."""

from __future__ import annotations

import asyncio
import json
import logging
import queue
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Any

from fastapi.responses import StreamingResponse

from ..jobs import JobManager
from ..llm import LLMError
from ..logging_setup import get_request_id, reset_request_id, set_request_id
from ..runtime import App
from .errors import redact_error_detail

log = logging.getLogger("diglot.sse")


def format_sse(event: str, payload: dict[str, Any]) -> str:
    """Format a single Server-Sent Events frame."""
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@contextmanager
def bound_request_id(request_id: str) -> Iterator[None]:
    """Bind ``request_id`` into the logging ContextVar for the duration of the block."""
    token = set_request_id(request_id)
    try:
        yield
    finally:
        reset_request_id(token)


def _log_stream_exception(
    logger: logging.Logger, request_id: str, message: str, *args: Any
) -> None:
    with bound_request_id(request_id):
        logger.exception(message, *args)


def _log_stream_error(
    logger: logging.Logger,
    request_id: str,
    exc: BaseException,
    message: str,
    *args: Any,
) -> None:
    with bound_request_id(request_id):
        logger.error(message, *args, exc_info=exc)


_STREAM_END: object = object()


def _next_chunk(iterator: Iterator[str]) -> str | object:
    try:
        return next(iterator)
    except StopIteration:
        return _STREAM_END


async def _iterate_and_close(iterator: Iterator[str]) -> AsyncIterator[str]:
    """Iterate a sync SSE generator in a worker thread and deterministically close it."""
    try:
        while True:
            chunk = await asyncio.to_thread(_next_chunk, iterator)
            if not isinstance(chunk, str):
                break
            yield chunk
    finally:
        close = getattr(iterator, "close", None)
        if callable(close):
            await asyncio.to_thread(close)


def cached_sse_stream(
    *,
    application: App,
    key: str,
    field_name: str,
    stream_fn: Callable[[], Iterable[str]],
    finalize: Callable[[str], str],
    extra_done: dict[str, Any] | None = None,
    log_label: str,
    log_context: str,
    generic_error_detail: str,
    logger: logging.Logger | None = None,
) -> StreamingResponse:
    """Stream text deltas over SSE with cache lookup/write, request-ID binding, and secret redaction."""
    cached = application.store.cache_get(key)
    request_id = get_request_id()
    done_extras = dict(extra_done or {})
    active_log = logger or log

    def generate() -> Iterator[str]:
        if isinstance(cached, dict) and cached.get(field_name):
            value = str(cached[field_name])
            yield format_sse("delta", {"text": value})
            yield format_sse("done", {field_name: value, **done_extras, "cached": True})
            return
        parts: list[str] = []
        stream_iter: Iterator[str] | None = None
        try:
            with bound_request_id(request_id):
                stream_iter = iter(stream_fn())
            while True:
                with bound_request_id(request_id):
                    try:
                        chunk = next(stream_iter)
                    except StopIteration:
                        break
                if chunk:
                    parts.append(chunk)
                    yield format_sse("delta", {"text": chunk})
            with bound_request_id(request_id):
                final_text = finalize("".join(parts).strip())
                payload = {field_name: final_text}
                if final_text:
                    application.store.cache_put(key, payload)
            yield format_sse("done", {**payload, **done_extras, "cached": False})
        except LLMError as exc:
            raw_detail = str(exc)
            safe_detail = redact_error_detail(raw_detail, application)
            safe_exc = (
                exc
                if safe_detail == raw_detail and exc.__cause__ is None and exc.__suppress_context__
                else LLMError(safe_detail, status_code=exc.status_code, fatal=exc.fatal)
            )
            _log_stream_error(
                active_log, request_id, safe_exc, "%s LLM error %s", log_label, log_context
            )
            yield format_sse("error", {"detail": safe_detail, "request_id": request_id})
        except Exception:
            _log_stream_exception(
                active_log, request_id, "%s unexpected error %s", log_label, log_context
            )
            yield format_sse("error", {"detail": generic_error_detail, "request_id": request_id})
        finally:
            close_iter = getattr(stream_iter, "close", None)
            if callable(close_iter):
                with bound_request_id(request_id):
                    close_iter()

    return StreamingResponse(
        _iterate_and_close(generate()),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def job_event_stream(manager: JobManager, heartbeat: float = 15.0) -> Iterable[str]:
    """Server-sent events: a snapshot on connect, then a line per change."""
    channel = manager.subscribe()
    try:
        yield f"data: {json.dumps({'type': 'snapshot', 'jobs': manager.snapshot()})}\n\n"
        while not manager.stopping:
            try:
                msg = channel.get(timeout=heartbeat)
            except queue.Empty:
                if manager.stopping:
                    break
                yield ": keep-alive\n\n"
                continue
            if msg is None:
                break
            yield f"data: {msg}\n\n"
    finally:
        manager.unsubscribe(channel)


async def async_job_event_stream(
    manager: JobManager,
    heartbeat: float = 15.0,
    request: Any = None,
) -> AsyncIterator[str]:
    """Non-blocking SSE stream on the asyncio event loop."""
    loop = asyncio.get_running_loop()
    channel = manager.subscribe_async(loop)
    try:
        yield f"data: {json.dumps({'type': 'snapshot', 'jobs': manager.snapshot()})}\n\n"
        while not manager.stopping:
            if request is not None and await request.is_disconnected():
                break
            try:
                msg = await asyncio.wait_for(channel.get(), timeout=heartbeat)
            except TimeoutError:
                if manager.stopping:
                    break
                if request is not None and await request.is_disconnected():
                    break
                yield ": keep-alive\n\n"
                continue
            if msg is None:
                break
            yield f"data: {msg}\n\n"
    finally:
        manager.unsubscribe_async(loop, channel)

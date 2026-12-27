"""Server-Sent Events wire framing helpers for background job streams."""

from __future__ import annotations

import asyncio
import json
import queue
from collections.abc import AsyncIterator, Iterable
from typing import Any

from ..jobs import JobManager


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

"""Wave 23D tests: request_id propagation in worker pools & SSE streams, and JobManager drop logging."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import queue
import sys
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

CORE_DIR = Path(__file__).resolve().parents[1]
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from app.api import create_app  # noqa: E402
from app.api.routes.exercises import _cached_sse_stream  # noqa: E402
from app.config import Settings  # noqa: E402
from app.ingest.concurrency import run_cancellable_pool  # noqa: E402
from app.jobs import Job, JobManager, _async_put  # noqa: E402
from app.llm import LLMError  # noqa: E402
from app.logging_setup import (  # noqa: E402
    close_managed_handlers,
    configure_logging,
    get_request_id,
    reset_request_id,
    set_request_id,
)
from app.runtime import App  # noqa: E402
from app.tutor import Tutor  # noqa: E402


@pytest.fixture(autouse=True)
def _cleanup_managed_logging():
    yield
    close_managed_handlers()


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


def test_run_cancellable_pool_propagates_request_id_to_worker_threads() -> None:
    buf = io.StringIO()
    configure_logging(level="INFO", console=True, stream=buf)
    logger = logging.getLogger("diglot.test.wave23d.pool")

    seen_request_ids: dict[int, str] = {}
    lock = threading.Lock()
    abort_event = threading.Event()

    def worker(idx: int, label: str) -> str:
        rid = get_request_id()
        logger.info("worker item=%d label=%s", idx, label)
        with lock:
            seen_request_ids[idx] = rid
        return f"{label}:{rid}"

    results: dict[int, str] = {}

    def on_complete(idx: int, fut: Future[str]) -> None:
        results[idx] = fut.result()

    token = set_request_id("req-pool-777")
    try:
        run_cancellable_pool(
            [(0, "zero"), (1, "one"), (2, "two"), (3, "three")],
            max_workers=3,
            worker=worker,
            on_complete=on_complete,
            check_cancelled=lambda: None,
            abort_event=abort_event,
        )
    finally:
        reset_request_id(token)

    assert seen_request_ids == {0: "req-pool-777", 1: "req-pool-777", 2: "req-pool-777", 3: "req-pool-777"}
    assert results == {
        0: "zero:req-pool-777",
        1: "one:req-pool-777",
        2: "two:req-pool-777",
        3: "three:req-pool-777",
    }
    output = buf.getvalue()
    assert output.count("[req-pool-777]") >= 4
    assert "[-]" not in output
    assert get_request_id() == "-"


def test_cached_sse_stream_binds_request_id_across_stream_and_resets(tmp_path: Path) -> None:
    buf = io.StringIO()
    configure_logging(level="INFO", console=True, stream=buf)
    logger = logging.getLogger("diglot.test.wave23d.sse")

    settings = Settings(
        data_dir=tmp_path / "data",
        corpus_dir=tmp_path / "corpus",
        llm_base_url="http://localhost:11434/v1",
        llm_api_key="test-key",
        llm_model="test-model",
    )
    settings.corpus_dir.mkdir(parents=True, exist_ok=True)
    application = App(settings)

    observed_rids: list[str] = []

    class FakeTutor(Tutor):
        def __init__(self) -> None:
            pass

        def stream_explain(self, *, text: str, sentence: str = "", question: str = ""):
            del text, sentence, question
            observed_rids.append(get_request_id())
            logger.info("sse stream start")
            yield "First "
            observed_rids.append(get_request_id())
            logger.info("sse stream middle")
            yield "chunk."
            observed_rids.append(get_request_id())
            logger.info("sse stream end")

    fake_tutor = FakeTutor()
    application.tutor_for_pair = lambda _pair: fake_tutor  # type: ignore[method-assign]

    fastapi_app = create_app(application)
    with TestClient(fastapi_app) as client:
        resp = client.post(
            "/api/explain/stream",
            json={"text": "buenos días", "sentence": "Buenos días."},
            headers={"X-Diglota-Request": "1"},
        )

    assert resp.status_code == 200
    request_id = resp.headers.get("X-Request-ID")
    assert request_id and request_id != "-"
    events = _parse_sse(resp.text)
    assert any(ev == "done" and data.get("explanation") == "First chunk." for ev, data in events)
    assert observed_rids == [request_id, request_id, request_id]
    output = buf.getvalue()
    assert f"[{request_id}] diglot.test.wave23d.sse: sse stream start" in output
    assert f"[{request_id}] diglot.test.wave23d.sse: sse stream middle" in output
    assert f"[{request_id}] diglot.test.wave23d.sse: sse stream end" in output
    assert get_request_id() == "-"


def test_cached_sse_stream_resets_request_id_on_error_and_early_close(tmp_path: Path) -> None:
    buf = io.StringIO()
    configure_logging(level="INFO", console=True, stream=buf)
    logger = logging.getLogger("diglot.test.wave23d.sse_err")

    settings = Settings(data_dir=tmp_path / "data", corpus_dir=tmp_path / "corpus")
    settings.corpus_dir.mkdir(parents=True, exist_ok=True)
    application = App(settings)

    closed_with_rid: list[str] = []

    def failing_stream():
        logger.info("about to fail")
        yield "partial"
        raise LLMError("upstream exploded")

    token = set_request_id("req-sse-err-1")
    try:
        response = _cached_sse_stream(
            application=application,
            key="k-err",
            field_name="explanation",
            stream_fn=failing_stream,
            finalize=lambda s: s,
            log_label="explain_stream",
            log_context="pair=en-es",
            generic_error_detail="failed",
        )
    finally:
        reset_request_id(token)

    assert get_request_id() == "-"

    async def _collect(resp) -> str:
        out: list[str] = []
        async for chunk in resp.body_iterator:
            out.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk))
        return "".join(out)

    joined = asyncio.run(_collect(response))
    events = _parse_sse(joined)
    assert any(ev == "error" and data.get("request_id") == "req-sse-err-1" for ev, data in events)
    assert "[req-sse-err-1]" in buf.getvalue()
    assert get_request_id() == "-"

    def closable_stream():
        try:
            yield "one"
            yield "two"
        finally:
            closed_with_rid.append(get_request_id())

    token = set_request_id("req-sse-close-2")
    try:
        response2 = _cached_sse_stream(
            application=application,
            key="k-close",
            field_name="explanation",
            stream_fn=closable_stream,
            finalize=lambda s: s,
            log_label="explain_stream",
            log_context="pair=en-es",
            generic_error_detail="failed",
        )
    finally:
        reset_request_id(token)

    async def _consume_first_and_close(resp) -> str:
        it = resp.body_iterator.__aiter__()
        first = await it.__anext__()
        await it.aclose()
        return first.decode("utf-8") if isinstance(first, bytes) else str(first)

    first_text = asyncio.run(_consume_first_and_close(response2))
    assert "one" in first_text
    assert closed_with_rid == ["req-sse-close-2"]
    assert get_request_id() == "-"


def test_job_manager_tracks_sync_and_async_queue_drops_with_throttled_warnings(
    caplog: pytest.LogCaptureFixture,
) -> None:
    manager = JobManager(workers=1)
    try:
        manager._drop_warn_interval_s = 60.0
        sync_channel: queue.Queue[Any] = queue.Queue(maxsize=1)
        sync_channel.put_nowait("occupied")
        with manager._lock:
            manager._subscribers.add(sync_channel)

        job = Job(id="job-overflow-1", kind="import", title="Overflow Test")
        with caplog.at_level(logging.WARNING, logger="diglot.jobs"):
            start = time.monotonic()
            for _ in range(5):
                manager.publish(job)
            elapsed = time.monotonic() - start

        assert elapsed < 1.0
        assert manager.dropped_events == 5
        sync_warnings = [r for r in caplog.records if "slow sync subscriber" in r.getMessage()]
        assert len(sync_warnings) == 1
        assert "job-overflow-1" in sync_warnings[0].getMessage()

        # Verify throttling allows a new warning once the interval elapses.
        manager._drop_warn_interval_s = 0.0
        with caplog.at_level(logging.WARNING, logger="diglot.jobs"):
            manager.publish(job)
        assert manager.dropped_events == 6
        sync_warnings_after = [r for r in caplog.records if "slow sync subscriber" in r.getMessage()]
        assert len(sync_warnings_after) == 2

        manager.unsubscribe(sync_channel)
        assert sync_channel not in manager._drop_state

        # Verify async subscriber queue overflow via _async_put and publish.
        async def _run_async_overflow() -> None:
            loop = asyncio.get_running_loop()
            async_channel: asyncio.Queue[str | None] = asyncio.Queue(maxsize=1)
            async_channel.put_nowait("occupied")
            with manager._lock:
                manager._async_subscribers.add((loop, async_channel))
            manager._drop_warn_interval_s = 60.0
            for _ in range(3):
                manager.publish(job)
            await asyncio.sleep(0.05)
            manager.unsubscribe_async(loop, async_channel)
            assert async_channel not in manager._drop_state

        with caplog.at_level(logging.WARNING, logger="diglot.jobs"):
            asyncio.run(_run_async_overflow())

        assert manager.dropped_events == 9
        async_warnings = [r for r in caplog.records if "slow async subscriber" in r.getMessage()]
        assert len(async_warnings) == 1

        # Direct _async_put fallback without on_full callback also logs a warning.
        full_q: asyncio.Queue[str | None] = asyncio.Queue(maxsize=1)
        full_q.put_nowait("occupied")
        with caplog.at_level(logging.WARNING, logger="diglot.jobs"):
            _async_put(full_q, "dropped")
        assert any("slow async subscriber" in r.getMessage() for r in caplog.records)
    finally:
        manager.stop()

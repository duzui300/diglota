"""Tests for the background job system.

The interesting properties here are the ones that are invisible until they are
wrong: that work actually runs off the calling thread, that concurrency is
bounded, that a cancel is honoured rather than ignored, and that a job which was
mid-flight when the process died is reported as interrupted instead of sitting
in the list forever claiming to be running.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.jobs import CANCELLED, DONE, FAILED, RUNNING, JobCancelled, JobManager
from app.store import Store


@pytest.fixture()
def manager():
    m = JobManager(workers=2)
    yield m
    m.stop()


def wait_for(predicate, timeout=20.0):
    """Wait for a condition, generously.

    These are behavioural assertions, not performance ones: what matters is
    that a job eventually reaches DONE, not that it does so in under five
    seconds. A tight timeout made the suite flaky whenever the machine was
    busy -- which it is, if a real import is weaving in the background.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


# ------------------------------------------------------------------ basics --


def test_job_runs_and_records_its_result(manager):
    job = manager.submit(kind="test", title="quick", work=lambda p: {"answer": 42})
    assert wait_for(lambda: manager.get(job.id).status == DONE)
    assert manager.get(job.id).result == {"answer": 42}


def test_work_runs_off_the_calling_thread(manager):
    caller = threading.current_thread().name
    seen = {}

    def work(progress):
        seen["thread"] = threading.current_thread().name
        return {}

    job = manager.submit(kind="test", title="threads", work=work)
    assert wait_for(lambda: manager.get(job.id).status == DONE)
    assert seen["thread"] != caller
    assert seen["thread"].startswith("job-worker")


def test_failure_is_captured_not_raised(manager):
    def work(progress):
        raise ValueError("the page was paywalled")

    job = manager.submit(kind="test", title="doomed", work=work)
    assert wait_for(lambda: manager.get(job.id).status == FAILED)
    assert "paywalled" in manager.get(job.id).error
    assert "ValueError" in manager.get(job.id).error


def test_a_job_starts_queued(manager):
    release = threading.Event()
    job = manager.submit(kind="test", title="blocked", work=lambda p: release.wait(2) or {})
    assert job.status in ("queued", "running")
    release.set()
    assert wait_for(lambda: manager.get(job.id).status == DONE)


# --------------------------------------------------------------- progress ---


def test_progress_is_recorded(manager):
    def work(progress):
        progress.step("weaving", done=0, total=4)
        for index in range(1, 5):
            progress.step("weaving", done=index, total=4, detail=f"passage {index} of 4")
        return {}

    job = manager.submit(kind="test", title="progress", work=work)
    assert wait_for(lambda: manager.get(job.id).status == DONE)
    record = manager.get(job.id)
    assert record.total == 4
    assert record.done == 4
    assert record.fraction == 1.0
    assert record.step == "weaving"


def test_fraction_is_zero_when_no_total_is_known(manager):
    release = threading.Event()
    job = manager.submit(kind="test", title="opaque", work=lambda p: release.wait(2) or {})
    assert wait_for(lambda: manager.get(job.id).status == RUNNING)
    assert manager.get(job.id).fraction == 0.0
    release.set()
    assert wait_for(lambda: manager.get(job.id).status == DONE)
    assert manager.get(job.id).fraction == 1.0


def test_a_cancelled_job_that_never_ran_is_at_zero(manager):
    """A job stopped before it started has done none of its work -- reporting
    it as 100% complete would read as success in the Activity panel."""
    release = threading.Event()
    blockers = [manager.submit(kind="test", title=f"block {i}", work=lambda p: release.wait(3) or {})
                for i in range(2)]
    queued = manager.submit(kind="test", title="never", work=lambda p: {})
    assert wait_for(lambda: queued.status == "queued" or queued.status == RUNNING)
    manager.cancel(queued.id)
    assert manager.get(queued.id).fraction == 0.0
    release.set()
    assert wait_for(lambda: all(manager.get(b.id).status == DONE for b in blockers), timeout=10)


# ------------------------------------------------------------- concurrency --


def test_concurrency_is_bounded(manager):
    """Four jobs, two workers: the fan-out inside each job must not multiply
    into an unbounded number of model calls."""
    lock = threading.Lock()
    live = 0
    peak = 0

    def work(progress):
        nonlocal live, peak
        with lock:
            live += 1
            peak = max(peak, live)
        time.sleep(0.15)
        with lock:
            live -= 1
        return {}

    jobs = [manager.submit(kind="test", title=f"job {i}", work=work) for i in range(4)]
    assert wait_for(lambda: all(manager.get(j.id).status == DONE for j in jobs), timeout=10)
    assert peak <= 2, f"peak concurrency was {peak}, expected at most 2"


def test_active_counts_both_queued_and_running(manager):
    release = threading.Event()
    jobs = [manager.submit(kind="test", title=f"job {i}", work=lambda p: release.wait(3) or {})
            for i in range(4)]
    assert wait_for(lambda: manager.active == 4)
    release.set()
    assert wait_for(lambda: manager.active == 0, timeout=10)
    assert all(manager.get(j.id).status == DONE for j in jobs)


# ------------------------------------------------------------ cancellation --


def test_cancelling_a_running_job_stops_it(manager):
    started = threading.Event()

    def work(progress):
        started.set()
        for _ in range(200):
            time.sleep(0.01)
            progress.check()      # cooperative: this is where cancellation lands
        return {"finished": True}

    job = manager.submit(kind="test", title="long", work=work)
    assert started.wait(3)
    assert manager.cancel(job.id) is True
    assert wait_for(lambda: manager.get(job.id).status == CANCELLED)
    assert manager.get(job.id).result is None


def test_work_that_ignores_cancellation_still_completes(manager):
    """Cancellation is cooperative, so a job that never checks in finishes.
    That is a deliberate limit, not a bug -- nothing here can interrupt a
    socket read, and pretending otherwise would leave half-written files."""
    def work(progress):
        time.sleep(0.2)
        return {"done": True}

    job = manager.submit(kind="test", title="rude", work=work)
    time.sleep(0.05)
    manager.cancel(job.id)
    assert wait_for(lambda: manager.get(job.id).status in (DONE, CANCELLED))
    assert manager.get(job.id).status == DONE


def test_cancelling_a_queued_job_never_runs_it(manager):
    release = threading.Event()
    blockers = [manager.submit(kind="test", title=f"block {i}", work=lambda p: release.wait(3) or {})
                for i in range(2)]
    ran = threading.Event()
    queued = manager.submit(kind="test", title="never", work=lambda p: ran.set() or {})
    assert wait_for(lambda: queued.status == "queued" or queued.status == RUNNING)
    assert manager.cancel(queued.id) is True
    assert queued.status == CANCELLED
    release.set()
    assert wait_for(lambda: all(manager.get(b.id).status == DONE for b in blockers), timeout=10)
    time.sleep(0.2)
    assert not ran.is_set()


def test_cancelling_a_finished_job_reports_false(manager):
    job = manager.submit(kind="test", title="done", work=lambda p: {})
    assert wait_for(lambda: manager.get(job.id).status == DONE)
    assert manager.cancel(job.id) is False


def test_job_cancelled_exception_is_not_reported_as_a_failure(manager):
    job = manager.submit(kind="test", title="raises",
                         work=lambda p: (_ for _ in ()).throw(JobCancelled("stop")))
    assert wait_for(lambda: manager.get(job.id).status == CANCELLED)
    assert manager.get(job.id).error == "cancelled"


# --------------------------------------------------------------- lifecycle --


def test_dismiss_removes_a_finished_job(manager):
    job = manager.submit(kind="test", title="bye", work=lambda p: {})
    assert wait_for(lambda: manager.get(job.id).status == DONE)
    assert manager.dismiss(job.id) is True
    assert manager.get(job.id) is None


def test_dismiss_refuses_a_running_job(manager):
    release = threading.Event()
    job = manager.submit(kind="test", title="busy", work=lambda p: release.wait(2) or {})
    assert wait_for(lambda: manager.get(job.id).status == RUNNING)
    assert manager.dismiss(job.id) is False
    release.set()
    assert wait_for(lambda: manager.get(job.id).status == DONE)


def test_snapshot_is_newest_first(manager):
    first = manager.submit(kind="test", title="first", work=lambda p: {})
    assert wait_for(lambda: manager.get(first.id).status == DONE)
    second = manager.submit(kind="test", title="second", work=lambda p: {})
    assert wait_for(lambda: manager.get(second.id).status == DONE)
    titles = [job["title"] for job in manager.snapshot()]
    assert titles.index("second") < titles.index("first")


def test_clear_finished_leaves_running_jobs_alone(manager):
    release = threading.Event()
    running = manager.submit(kind="test", title="running", work=lambda p: release.wait(2) or {})
    finished = manager.submit(kind="test", title="finished", work=lambda p: {})
    assert wait_for(lambda: manager.get(finished.id).status == DONE)
    manager.clear_finished()
    assert manager.get(running.id) is not None
    assert manager.get(finished.id) is None
    release.set()


# ------------------------------------------------------------ persistence ---


def test_history_survives_a_restart(tmp_path):
    store = Store(tmp_path / "jobs.db")
    first = JobManager(workers=1, store=store)
    job = first.submit(kind="import", title="An article", work=lambda p: {"words": 1200})
    assert wait_for(lambda: first.get(job.id).status == DONE)
    first.stop()

    second = JobManager(workers=1, store=store)
    try:
        reloaded = second.get(job.id)
        assert reloaded is not None
        assert reloaded.status == DONE
        assert reloaded.result == {"words": 1200}
    finally:
        second.stop()
        store.close()


def test_a_job_interrupted_by_a_restart_is_reported_as_failed(tmp_path):
    store = Store(tmp_path / "jobs.db")
    first = JobManager(workers=1, store=store)
    release = threading.Event()
    job = first.submit(kind="import", title="Interrupted", work=lambda p: release.wait(5) or {})
    assert wait_for(lambda: first.get(job.id).status == RUNNING)
    first.stop()          # the process "dies" with the job still running
    release.set()

    second = JobManager(workers=1, store=store)
    try:
        reloaded = second.get(job.id)
        assert reloaded.status == FAILED
        assert "interrupted" in reloaded.error
    finally:
        second.stop()
        store.close()


# ------------------------------------------------------------- subscribers --


def test_subscribers_receive_updates(manager):
    channel = manager.subscribe()
    try:
        job = manager.submit(kind="test", title="watched", work=lambda p: {})
        assert wait_for(lambda: manager.get(job.id).status == DONE)
        seen = []
        while not channel.empty():
            seen.append(channel.get_nowait())
        assert seen, "expected at least one published update"
        assert any('"done"' in item for item in seen)
    finally:
        manager.unsubscribe(channel)


def test_event_stream_opens_with_a_snapshot(manager):
    from app.api.sse import job_event_stream

    manager.submit(kind="test", title="listed", work=lambda p: {})
    stream = job_event_stream(manager, heartbeat=0.05)
    first = next(stream)
    assert first.startswith("data: ")
    assert '"snapshot"' in first
    stream.close()


def test_sync_event_stream_emits_heartbeat_live_update_and_stops():
    from app.api.sse import job_event_stream
    from app.jobs import Job

    mgr = JobManager(workers=1)
    try:
        stream = job_event_stream(mgr, heartbeat=0.02)
        first = next(stream)
        assert '"snapshot"' in first

        heartbeat = next(stream)
        assert heartbeat == ": keep-alive\n\n"

        mgr.publish(Job(id="job-sync-1", kind="test", title="sync live"))
        update = next(stream)
        assert update.startswith("data: ")
        assert '"job-sync-1"' in update

        mgr.stop()
        assert list(stream) == []
    finally:
        mgr.stop()


def test_unsubscribing_stops_delivery(manager):
    channel = manager.subscribe()
    manager.unsubscribe(channel)
    manager.submit(kind="test", title="ignored", work=lambda p: {})
    time.sleep(0.3)
    assert channel.empty()


def test_async_put_handles_queue_full_with_and_without_callback(caplog):
    import asyncio

    from app.jobs.events import _async_put

    async def scenario():
        q: asyncio.Queue[str | None] = asyncio.Queue(maxsize=1)
        _async_put(q, "first")
        assert q.get_nowait() == "first"

        q.put_nowait("full")
        called: list[str] = []
        _async_put(q, "dropped-1", on_full=lambda: called.append("dropped"))
        assert called == ["dropped"]

        with caplog.at_level("WARNING", logger="diglot.jobs"):
            _async_put(q, "dropped-2")
        assert any("dropped event for slow async subscriber" in r.getMessage() for r in caplog.records)

    asyncio.run(scenario())


def test_async_event_stream_update_heartbeat_stop_and_backpressure():
    import asyncio
    import json

    from app.api.sse import async_job_event_stream
    from app.jobs import Job

    async def scenario():
        mgr = JobManager(workers=1)
        try:
            # 1. Snapshot, heartbeat on timeout, live publish fan-out, and stop wakeup
            stream = async_job_event_stream(mgr, heartbeat=0.02)
            first = await anext(stream)
            assert first.startswith("data: ")
            assert json.loads(first.removeprefix("data: "))["type"] == "snapshot"

            heartbeat = await anext(stream)
            assert heartbeat == ": keep-alive\n\n"

            job = Job(id="job-async-1", kind="test", title="async live")
            mgr.publish(job)
            update = await anext(stream)
            assert update.startswith("data: ")
            payload = json.loads(update.removeprefix("data: "))
            assert payload["type"] == "job"
            assert payload["job"]["id"] == "job-async-1"

            # Fill an async subscriber queue to trigger QueueFull backpressure recording
            loop = asyncio.get_running_loop()
            slow_q = mgr.subscribe_async(loop)
            for i in range(slow_q.maxsize):
                slow_q.put_nowait(f"fill-{i}")
            mgr.publish(job)
            await asyncio.sleep(0)
            assert mgr.dropped_events >= 1
            mgr.unsubscribe_async(loop, slow_q)

            # stop() wakes the async stream cleanly
            mgr.stop()
            with pytest.raises(StopAsyncIteration):
                await anext(stream)
        finally:
            mgr.stop()

    asyncio.run(scenario())


def test_async_event_stream_disconnect_branches_and_runtime_error_tolerance():
    import asyncio

    from app.api.sse import async_job_event_stream
    from app.jobs.events import JobEventBroker

    class _DisconnectRequest:
        def __init__(self, sequence: list[bool]) -> None:
            self._seq = list(sequence)

        async def is_disconnected(self) -> bool:
            return self._seq.pop(0) if self._seq else True

    class _BrokenLoop:
        def is_closed(self) -> bool:
            return False

        def call_soon_threadsafe(self, *_args, **_kwargs) -> None:
            raise RuntimeError("Event loop is closed")

    async def scenario():
        mgr = JobManager(workers=1)
        try:
            # 1. Disconnect immediately before waiting
            req_immediate = _DisconnectRequest([True])
            chunks_immediate = [
                chunk
                async for chunk in async_job_event_stream(
                    mgr, heartbeat=0.05, request=req_immediate
                )
            ]
            assert len(chunks_immediate) == 1
            assert '"snapshot"' in chunks_immediate[0]

            # 2. Disconnect detected after heartbeat timeout
            req_after_timeout = _DisconnectRequest([False, True])
            chunks_timeout = [
                chunk
                async for chunk in async_job_event_stream(
                    mgr, heartbeat=0.02, request=req_after_timeout
                )
            ]
            assert len(chunks_timeout) == 1
            assert '"snapshot"' in chunks_timeout[0]
        finally:
            mgr.stop()

        # 3. RuntimeError from a broken loop during publish() and close() is ignored
        broker = JobEventBroker()
        broken_loop = _BrokenLoop()
        broken_q = broker.subscribe_async(broken_loop)  # type: ignore[arg-type]
        broker.publish('{"type":"job"}', job_id="job-err")
        broker.close()
        broker.unsubscribe_async(broken_loop, broken_q)  # type: ignore[arg-type]

    asyncio.run(scenario())


# --------------------------------------------------------- JobEventBroker ---


def test_job_event_broker_has_dedicated_lock_and_fans_out_sync_and_async(caplog):
    import asyncio

    from app.jobs.events import JobEventBroker

    now = [100.0]
    broker = JobEventBroker(drop_warn_interval_s=30.0, max_queue_size=1, clock=lambda: now[0])
    mgr = JobManager(workers=1, events=broker)
    try:
        # Broker lock is completely independent from JobManager worker lock.
        assert broker._lock is not mgr._lock

        sync_ch = broker.subscribe()
        broker.publish('{"type":"job","id":"1"}', job_id="1")
        assert sync_ch.get_nowait() == '{"type":"job","id":"1"}'

        # Overflow sync subscriber while throttling warnings.
        sync_ch.put_nowait("full")
        with caplog.at_level("WARNING", logger="diglot.jobs"):
            broker.publish('{"type":"job","id":"2"}', job_id="2")
            broker.publish('{"type":"job","id":"3"}', job_id="3")
            now[0] += 31.0
            broker.publish('{"type":"job","id":"4"}', job_id="4")

        assert broker.dropped_events == 3
        warnings = [r for r in caplog.records if "slow sync subscriber" in r.getMessage()]
        assert len(warnings) == 2

        # close() does not raise even when a sync queue is full.
        broker.close()
        broker.unsubscribe(sync_ch)

        async def _async_check() -> None:
            loop = asyncio.get_running_loop()
            ch = broker.subscribe_async(loop)
            broker.publish('{"type":"job","id":"a1"}', job_id="a1")
            assert await ch.get() == '{"type":"job","id":"a1"}'
            broker.close()
            assert await ch.get() is None
            broker.unsubscribe_async(loop, ch)

        asyncio.run(_async_check())
    finally:
        mgr.stop()


# --------------------------------------------------------- JobPersistence ---


def test_job_persistence_deserialization_recovery_timestamps_and_pruning(tmp_path):
    from app.jobs import Job
    from app.jobs.persistence import JobPersistence, _iso, _parse_ts

    # Timestamp helpers
    assert _iso(None) is None
    iso_val = _iso(1735689600.0)
    assert iso_val == "2025-01-01T00:00:00+00:00"
    assert _parse_ts(None) is None
    assert _parse_ts("") is None
    assert _parse_ts(123) == 123.0
    assert _parse_ts("not-a-timestamp") is None
    assert _parse_ts("2025-01-01T00:00:00") == pytest.approx(1735689600.0)
    assert _parse_ts("2025-01-01T00:00:00+00:00") == pytest.approx(1735689600.0)

    # None store is a safe no-op
    noop = JobPersistence(None)
    assert noop.load_history() == []
    noop.save(Job(id="j0", kind="test", title="noop"))
    noop.delete("j0")
    noop.prune(["j0"])
    noop.clear_finished()

    store = Store(tmp_path / "persistence.db")
    try:
        persistence = JobPersistence(store)
        full_record = {
            "id": "job-16",
            "kind": "import",
            "title": "Full 16-field job",
            "status": DONE,
            "step": "done",
            "done": 5,
            "total": 5,
            "detail": "complete",
            "error": None,
            "error_code": "E_NONE",
            "status_code": 200,
            "retryable": True,
            "suggest_extension": True,
            "retry_params": {"url": "https://example.com"},
            "language_pair": "en-es",
            "request_id": "req-42",
            "result": {"slug": "demo"},
            "created_at": "2025-01-01T00:00:00+00:00",
            "finished_at": "2025-01-01T00:01:30+00:00",
        }
        job = persistence.deserialize(full_record)
        assert job.id == "job-16"
        assert job.error_code == "E_NONE"
        assert job.status_code == 200
        assert job.retryable is True
        assert job.suggest_extension is True
        assert job.retry_params == {"url": "https://example.com"}
        assert job.language_pair == "en-es"
        assert job.request_id == "req-42"
        assert job.result == {"slug": "demo"}
        assert job.finished_at is not None
        assert job.finished_at - job.created_at == pytest.approx(90.0)

        # Non-dict retry_params is normalized to None
        non_dict = dict(full_record, retry_params="invalid")
        assert persistence.deserialize(non_dict).retry_params is None

        # Save a finished job and an in-flight job, then test recovery + prune + delete + clear
        persistence.save(job)
        interrupted = Job(
            id="job-mid",
            kind="import",
            title="Mid-flight",
            status=RUNNING,
            retry_params={"url": "https://example.com/mid"},
        )
        persistence.save(interrupted)

        loaded = {j.id: j for j in persistence.load_history()}
        assert loaded["job-16"].status == DONE
        assert loaded["job-mid"].status == FAILED
        assert "interrupted" in (loaded["job-mid"].error or "")
        assert loaded["job-mid"].retryable is True
        assert loaded["job-mid"].finished_at is not None

        persistence.prune(["job-16"])
        remaining_ids = {j.id for j in persistence.load_history()}
        assert "job-16" not in remaining_ids
        assert "job-mid" in remaining_ids

        persistence.delete("job-mid")
        assert persistence.load_history() == []

        persistence.save(job)
        persistence.clear_finished()
        assert persistence.load_history() == []
    finally:
        store.close()


def test_job_persistence_store_errors_are_non_fatal(caplog):
    from app.jobs import Job
    from app.jobs.persistence import JobPersistence

    class _FailingStore:
        def list_jobs(self, limit: int = 30):
            raise OSError("read boom")

        def save_job(self, record):
            raise OSError("write boom")

        def delete_job(self, job_id: str):
            raise OSError(f"delete boom {job_id}")

        def clear_finished_jobs(self):
            raise OSError("clear boom")

    persistence = JobPersistence(_FailingStore())
    with caplog.at_level("WARNING", logger="diglot.jobs"):
        assert persistence.load_history() == []
        persistence.save(Job(id="j-err", kind="test", title="err"))
        persistence.prune(["j-err"])
        persistence.delete("j-err")
        persistence.clear_finished()

    messages = [r.getMessage() for r in caplog.records if r.name == "diglot.jobs"]
    assert any("load job history" in m for m in messages)
    assert any("persist job" in m for m in messages)
    assert any("prune evicted job" in m for m in messages)
    assert any("delete dismissed job" in m for m in messages)
    assert any("clear finished jobs" in m for m in messages)


def test_dismiss_clear_finished_and_trim_publish_deleted_events(manager):
    import json

    from app.jobs import HISTORY_LIMIT

    channel = manager.subscribe()
    try:
        # 1. dismiss() publishes a deleted event for a finished job (and not for running/missing)
        release = threading.Event()
        running = manager.submit(kind="test", title="running", work=lambda p: release.wait(2) or {})
        finished = manager.submit(kind="test", title="finished", work=lambda p: {})
        assert wait_for(lambda: manager.get(running.id).status == RUNNING)
        assert wait_for(lambda: manager.get(finished.id).status == DONE)

        # Drain submission/progress events
        while not channel.empty():
            channel.get_nowait()

        assert manager.dismiss("missing-id") is False
        assert manager.dismiss(running.id) is False
        assert channel.empty()

        assert manager.dismiss(finished.id) is True
        event = json.loads(channel.get_nowait())
        assert event == {"type": "deleted", "job_ids": [finished.id]}

        # 2. clear_finished() publishes all removed finished IDs and skips running jobs
        done_a = manager.submit(kind="test", title="done-a", work=lambda p: {})
        done_b = manager.submit(kind="test", title="done-b", work=lambda p: {})
        assert wait_for(
            lambda: manager.get(done_a.id).status == DONE and manager.get(done_b.id).status == DONE
        )
        while not channel.empty():
            channel.get_nowait()

        manager.clear_finished()
        cleared = json.loads(channel.get_nowait())
        assert cleared["type"] == "deleted"
        assert set(cleared["job_ids"]) == {done_a.id, done_b.id}

        # Calling clear_finished when nothing is finished emits no deleted event
        manager.clear_finished()
        assert channel.empty()

        release.set()
        assert wait_for(lambda: manager.get(running.id).status == DONE)
        manager.clear_finished()
        while not channel.empty():
            channel.get_nowait()

        # 3. _trim_locked() eviction beyond HISTORY_LIMIT publishes evicted IDs
        created = []
        for idx in range(HISTORY_LIMIT + 2):
            job = manager.submit(kind="test", title=f"hist-{idx}", work=lambda p: {})
            assert wait_for(lambda jid=job.id: manager.get(jid) is None or manager.get(jid).status == DONE)
            created.append(job.id)
        manager._trim()

        deleted_ids: list[str] = []
        while not channel.empty():
            payload = json.loads(channel.get_nowait())
            if payload.get("type") == "deleted":
                deleted_ids.extend(payload.get("job_ids", []))
        assert created[0] in deleted_ids
        assert created[1] in deleted_ids
    finally:
        manager.unsubscribe(channel)




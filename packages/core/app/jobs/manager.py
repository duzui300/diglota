"""Bounded worker pool and cooperative job execution manager."""

from __future__ import annotations

import asyncio
import json
import logging
import queue
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from ..logging_setup import get_request_id, redact_log_text, reset_request_id, set_request_id
from .events import JobEventBroker
from .models import (
    CANCELLED,
    DONE,
    FAILED,
    HISTORY_LIMIT,
    MAX_CONCURRENT_JOBS,
    QUEUED,
    RUNNING,
    Job,
    JobCancelled,
)
from .persistence import JobPersistence

log = logging.getLogger("diglot.jobs")


class JobContext:
    """What a job's code uses to report progress and notice cancellation."""

    def __init__(self, job: Job, manager: JobManager) -> None:
        self._job = job
        self._manager = manager

    @property
    def cancelled(self) -> bool:
        return self._job.cancel.is_set()

    def check(self) -> None:
        """Raise if the job has been cancelled. Call at stage boundaries."""
        if self.cancelled:
            raise JobCancelled("cancelled")

    def step(
        self,
        name: str,
        *,
        done: int | None = None,
        total: int | None = None,
        detail: str = "",
    ) -> None:
        """Report the current stage. ``done``/``total`` are optional units."""
        if self.cancelled:
            raise JobCancelled("cancelled")
        with self._manager._lock:
            self._job.step = name
            if done is not None:
                self._job.done = done
            if total is not None:
                self._job.total = total
            self._job.detail = detail
        self._manager._persist(self._job)
        self._manager.publish(self._job)


class JobManager:
    """A queue and a fixed pool of workers coordinating background jobs."""

    def __init__(
        self,
        workers: int = MAX_CONCURRENT_JOBS,
        store: Any = None,
        *,
        persistence: JobPersistence | None = None,
        events: JobEventBroker | None = None,
        redactor: Callable[[str], str] | None = None,
    ) -> None:
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []
        self._lock = threading.RLock()
        self._queue: queue.Queue[str] = queue.Queue()
        self._work: dict[str, Callable[[JobContext], Any]] = {}
        self._redactor = redactor
        self._persistence = (
            persistence
            if persistence is not None
            else JobPersistence(store, history_limit=HISTORY_LIMIT, redactor=redactor)
        )
        self._events = events if events is not None else JobEventBroker()
        self._stopping = False
        self._workers: list[threading.Thread] = []

        if store is not None or persistence is not None:
            self._load_history()

        for index in range(max(1, workers)):
            thread = threading.Thread(target=self._run, name=f"job-worker-{index}", daemon=True)
            thread.start()
            self._workers.append(thread)

    # -- history ---------------------------------------------------------- #

    def _load_history(self) -> None:
        """Reload past jobs and mark anything that was mid-flight as interrupted."""
        for job in self._persistence.load_history():
            self._jobs[job.id] = job
            self._order.append(job.id)

    def _persist(self, job: Job, **overrides: Any) -> None:
        """Write a job's state, with any overrides applied to the record."""
        self._persistence.save(job, **overrides)

    def _redact_text(self, text: str) -> str:
        if self._redactor is not None:
            return str(self._redactor(text))
        return redact_log_text(text)

    # -- submission ------------------------------------------------------- #

    def submit(
        self,
        *,
        kind: str,
        title: str,
        work: Callable[[JobContext], Any],
        language_pair: str | None = None,
        retry_params: dict[str, Any] | None = None,
    ) -> Job:
        active_rid = get_request_id()
        request_id = active_rid if active_rid and active_rid != "-" else None
        job = Job(
            id=uuid.uuid4().hex[:12],
            kind=kind,
            title=title,
            language_pair=language_pair,
            request_id=request_id,
            retry_params=dict(retry_params) if isinstance(retry_params, dict) else None,
        )
        with self._lock:
            self._jobs[job.id] = job
            self._order.insert(0, job.id)
            self._work[job.id] = work
            evicted = self._trim_locked()
        self._prune_store(evicted)
        self.publish_deleted(evicted)
        self._persist(job)
        self.publish(job)
        self._queue.put(job.id)
        return job

    def _trim_locked(self) -> list[str]:
        finished = [
            jid
            for jid in self._order
            if jid in self._jobs and not self._jobs[jid].running
        ]
        evicted = finished[HISTORY_LIMIT:]
        for job_id in evicted:
            self._jobs.pop(job_id, None)
            self._work.pop(job_id, None)
            self._order.remove(job_id)
        return evicted

    def _prune_store(self, job_ids: list[str]) -> None:
        if not job_ids:
            return
        self._persistence.prune(job_ids)

    def _trim(self) -> None:
        with self._lock:
            evicted = self._trim_locked()
        self._prune_store(evicted)
        self.publish_deleted(evicted)

    # -- worker loop ------------------------------------------------------ #

    def _run(self) -> None:
        while not self._stopping:
            try:
                job_id = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue
            with self._lock:
                job = self._jobs.get(job_id)
                work = self._work.pop(job_id, None)
                if job is None or work is None or not job.running:
                    continue
                if job.cancel.is_set():
                    already_cancelled = True
                else:
                    already_cancelled = False
                    job.status = RUNNING
                    job.step = "starting"
            if already_cancelled:
                self._finish(job, CANCELLED, error="cancelled before it started")
                continue

            corr_id = f"{job.request_id}:job:{job.id}" if job.request_id else f"job:{job.id}"
            rid_token = set_request_id(corr_id)
            try:
                self._persist(job)
                self.publish(job)
                context = JobContext(job, self)
                try:
                    result = work(context)
                    self._finish(job, DONE, result=result if isinstance(result, dict) else None)
                except JobCancelled:
                    self._finish(job, CANCELLED, error="cancelled")
                except Exception as exc:
                    self._handle_job_failure(job, exc)
            finally:
                reset_request_id(rid_token)

    def _handle_job_failure(self, job: Job, exc: Exception) -> None:
        raw_error = f"{type(exc).__name__}: {exc}"
        safe_error = self._redact_text(raw_error)
        clean_chain = exc.__cause__ is None and (exc.__context__ is None or exc.__suppress_context__)
        safe_exc: BaseException = (
            exc
            if safe_error == raw_error and clean_chain
            else RuntimeError(safe_error).with_traceback(exc.__traceback__)
        )
        log.error(
            "background job %s (%s: %s) failed",
            job.id,
            job.kind,
            job.title,
            exc_info=safe_exc,
        )
        self._finish(
            job,
            FAILED,
            error=safe_error,
            error_code=getattr(exc, "code", None),
            status_code=getattr(exc, "status_code", None),
            retryable=bool(getattr(exc, "retryable", False)),
            suggest_extension=bool(getattr(exc, "suggest_extension", False)),
        )

    def _finish(
        self,
        job: Job,
        status: str,
        *,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        error_code: str | None = None,
        status_code: int | None = None,
        retryable: bool = False,
        suggest_extension: bool = False,
    ) -> None:
        """Move a job to a terminal state.

        The order matters. The database is written first and the shared object
        is updated second, so a reader can never observe the finished state
        while the stored record still says "running". Otherwise a restart in
        that window would report a completed job as interrupted -- which is
        exactly what a test caught.
        """
        finished = time.time()
        step = "Cancelled" if status == CANCELLED else job.step
        done = max(job.done, job.total) if status == DONE else job.done
        retry_params = job.retry_params if status == FAILED else None

        self._persist(
            job,
            status=status,
            result=result,
            error=error,
            error_code=error_code,
            status_code=status_code,
            retryable=retryable,
            suggest_extension=suggest_extension,
            retry_params=retry_params,
            finished_at=finished,
            step=step,
            done=done,
        )

        with self._lock:
            job.status = status
            job.result = result
            job.error = error
            job.error_code = error_code
            job.status_code = status_code
            job.retryable = retryable
            job.suggest_extension = suggest_extension
            job.retry_params = retry_params
            job.finished_at = finished
            job.step = step
            job.done = done
        self.publish(job)

    # -- control ---------------------------------------------------------- #

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def snapshot(self, limit: int = HISTORY_LIMIT) -> list[dict[str, Any]]:
        with self._lock:
            ids = self._order[:limit]
            return [self._jobs[jid].to_dict() for jid in ids if jid in self._jobs]

    def cancel(self, job_id: str) -> bool:
        """Ask a job to stop. Returns False if it is not around or already done."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or not job.running:
                return False
            job.cancel.set()
            was_queued = job.status == QUEUED
            if not was_queued:
                job.step = "cancelling"
                job.detail = "finishing the current step"
        if was_queued:
            self._finish(job, CANCELLED, error="cancelled before it started")
        else:
            self.publish(job)
        return True

    def dismiss(self, job_id: str) -> bool:
        """Remove a finished job from the list."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            if job.running:
                return False
            self._jobs.pop(job_id, None)
            self._order.remove(job_id)
        self._persistence.delete(job_id)
        self.publish_deleted([job_id])
        return True

    def clear_finished(self) -> None:
        with self._lock:
            removed = [
                jid
                for jid in self._order
                if jid in self._jobs and not self._jobs[jid].running
            ]
            for job_id in removed:
                self._jobs.pop(job_id, None)
                self._order.remove(job_id)
        self._persistence.clear_finished()
        self.publish_deleted(removed)

    @property
    def active(self) -> int:
        with self._lock:
            return sum(1 for job in self._jobs.values() if job.running)

    @property
    def stopping(self) -> bool:
        return self._stopping

    def stop(self) -> None:
        self._stopping = True
        self._events.close()

    # -- subscribers ------------------------------------------------------ #

    def subscribe(self) -> queue.Queue[str | None]:
        return self._events.subscribe()

    @property
    def dropped_events(self) -> int:
        """Total number of job update events dropped due to full subscriber queues."""
        return self._events.dropped_events

    def unsubscribe(self, channel: queue.Queue[str | None]) -> None:
        self._events.unsubscribe(channel)

    def subscribe_async(self, loop: asyncio.AbstractEventLoop) -> asyncio.Queue[str | None]:
        return self._events.subscribe_async(loop)

    def unsubscribe_async(
        self, loop: asyncio.AbstractEventLoop, channel: asyncio.Queue[str | None]
    ) -> None:
        self._events.unsubscribe_async(loop, channel)

    def publish(self, job: Job) -> None:
        """Tell every listener about a change. Never blocks a worker."""
        with self._lock:
            payload = json.dumps({"type": "job", "job": job.to_dict()}, ensure_ascii=False)
            job_id = job.id
        self._events.publish(payload, job_id=job_id)

    def publish_deleted(self, job_ids: Sequence[str]) -> None:
        """Tell every listener about removed jobs. Never blocks a worker."""
        removed = [str(jid) for jid in job_ids if jid]
        if not removed:
            return
        payload = json.dumps({"type": "deleted", "job_ids": removed}, ensure_ascii=False)
        self._events.publish(payload, job_id=removed[0])

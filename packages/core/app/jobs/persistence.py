"""Persistence adapter for background job history and startup recovery."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

from ..logging_setup import redact_log_text
from .models import FAILED, HISTORY_LIMIT, Job

log = logging.getLogger("diglot.jobs")

DEFAULT_HISTORY_LIMIT = HISTORY_LIMIT


class JobPersistence:
    """Adapter bridging :class:`Job` instances and the job history store.

    All store failures are logged and swallowed so persistence outages never
    prevent server startup or background job execution.
    """

    def __init__(
        self,
        store: Any = None,
        *,
        history_limit: int = DEFAULT_HISTORY_LIMIT,
        redactor: Callable[[str], str] | None = None,
    ) -> None:
        self._store = store
        self._history_limit = history_limit
        self._redactor = redactor

    def _redact_text(self, text: str) -> str:
        if self._redactor is not None:
            return str(self._redactor(text))
        return redact_log_text(text)

    @staticmethod
    def deserialize(record: dict[str, Any]) -> Job:
        """Reconstruct a :class:`Job` from a persisted 16-field store record."""
        created = _parse_ts(record.get("created_at"))
        finished = _parse_ts(record.get("finished_at"))
        return Job(
            id=record["id"],
            kind=record["kind"],
            title=record["title"],
            status=record["status"],
            step=record["step"],
            done=record["done"],
            total=record["total"],
            detail=record["detail"],
            error=record["error"],
            error_code=record.get("error_code"),
            status_code=record.get("status_code"),
            retryable=bool(record.get("retryable", False)),
            suggest_extension=bool(record.get("suggest_extension", False)),
            retry_params=record.get("retry_params")
            if isinstance(record.get("retry_params"), dict)
            else None,
            language_pair=record.get("language_pair"),
            request_id=record.get("request_id"),
            result=record.get("result"),
            created_at=created if created is not None else time.time(),
            finished_at=finished,
        )

    def load_history(self) -> list[Job]:
        """Reload past jobs and mark anything that was mid-flight as interrupted.

        A job recorded as running at startup cannot still be running -- the
        process that was running it is gone.
        """
        if self._store is None:
            return []

        loaded: list[Job] = []
        try:
            for record in self._store.list_jobs(limit=self._history_limit):
                job = self.deserialize(record)
                if job.running:
                    job.status = FAILED
                    job.error = "interrupted: the server restarted while this was running"
                    job.retryable = bool(job.retry_params)
                    job.finished_at = time.time()
                    self.save(job)
                loaded.append(job)
        except Exception:  # a broken history must not stop the server booting
            log.warning("failed to load job history from store", exc_info=True)
        return loaded

    def save(self, job: Job, **overrides: Any) -> None:
        """Write a job's state, with any overrides applied to the record.

        Overrides exist so a state change can be made durable *before* it is
        applied to the shared object -- see :meth:`JobManager._finish`.
        """
        if self._store is None:
            return
        try:
            record = job.to_dict(include_retry_params=True)
            record.update(overrides)
            if isinstance(record.get("error"), str) and record["error"]:
                record["error"] = self._redact_text(record["error"])
            created = overrides.get("created_at", job.created_at)
            finished = overrides.get("finished_at", job.finished_at)
            record["created_at"] = _iso(created)
            record["finished_at"] = _iso(finished) if finished else None
            self._store.save_job(record)
        except Exception:  # persistence is a nicety; the job still runs
            log.warning("failed to persist job %s (%s) to store", job.id, job.kind, exc_info=True)

    def delete(self, job_id: str) -> None:
        """Delete a single dismissed job from the store."""
        if self._store is None:
            return
        try:
            self._store.delete_job(job_id)
        except Exception:
            log.warning("failed to delete dismissed job %s from store", job_id, exc_info=True)

    def prune(self, job_ids: Iterable[str]) -> None:
        """Delete evicted finished jobs from the store."""
        if self._store is None:
            return
        for job_id in job_ids:
            try:
                self._store.delete_job(job_id)
            except Exception:
                log.warning("failed to prune evicted job %s from store", job_id, exc_info=True)

    def clear_finished(self) -> None:
        """Delete all finished jobs from the store."""
        if self._store is None:
            return
        try:
            self._store.clear_finished_jobs()
        except Exception:
            log.warning("failed to clear finished jobs from store", exc_info=True)


def _iso(stamp: float | None) -> str | None:
    if stamp is None:
        return None
    return datetime.fromtimestamp(stamp, UTC).isoformat(timespec="seconds")


def _parse_ts(value: str | float | int | None) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()

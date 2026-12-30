"""Leaf data models, exceptions, and status constants for background jobs."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

from ..errors import OperationCancelled

# How many jobs run at once. Each import already fans out over its chunks, so
# this multiplies: two jobs is eight concurrent model calls at the peak, which
# is about as much as the endpoint will take before it starts queueing.
MAX_CONCURRENT_JOBS = 2

# Finished jobs kept in the panel.
HISTORY_LIMIT = 30

QUEUED = "queued"
RUNNING = "running"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"

_TERMINAL = {DONE, FAILED, CANCELLED}


class JobCancelled(OperationCancelled):
    """Raised inside a job's own code when it checks in and finds itself cancelled."""


@dataclass
class Job:
    id: str
    kind: str
    title: str
    status: str = QUEUED
    step: str = ""
    done: int = 0
    total: int = 0
    detail: str = ""
    error: str | None = None
    error_code: str | None = None
    status_code: int | None = None
    retryable: bool = False
    suggest_extension: bool = False
    retry_params: dict[str, Any] | None = None
    language_pair: str | None = None
    request_id: str | None = None
    result: dict[str, Any] | None = None
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    @property
    def running(self) -> bool:
        return self.status in (QUEUED, RUNNING)

    @property
    def fraction(self) -> float:
        if self.total <= 0:
            # No units were ever reported, so there is nothing to be a fraction
            # *of*. Only a finished job can claim to be complete -- a cancelled
            # one that never started is at zero, not at one.
            return 1.0 if self.status == DONE else 0.0
        return min(self.done / self.total, 1.0)

    def to_dict(
        self,
        *,
        include_result: bool = True,
        include_retry_params: bool = False,
    ) -> dict[str, Any]:
        data = {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "status": self.status,
            "step": self.step,
            "done": self.done,
            "total": self.total,
            "detail": self.detail,
            "fraction": round(self.fraction, 3),
            "error": self.error,
            "error_code": self.error_code,
            "status_code": self.status_code,
            "retryable": self.retryable,
            "suggest_extension": self.suggest_extension,
            "retry_params": self.retry_params
            if (include_retry_params or self.status == FAILED)
            else None,
            "language_pair": self.language_pair,
            "request_id": self.request_id,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "elapsed": round((self.finished_at or time.time()) - self.created_at, 1),
        }
        if include_result:
            data["result"] = self.result
        return data


__all__ = [
    "CANCELLED",
    "DONE",
    "FAILED",
    "HISTORY_LIMIT",
    "MAX_CONCURRENT_JOBS",
    "QUEUED",
    "RUNNING",
    "_TERMINAL",
    "Job",
    "JobCancelled",
]

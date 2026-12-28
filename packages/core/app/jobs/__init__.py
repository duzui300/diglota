"""Background jobs: a small work queue with progress, cancellation and history.

Compatibility facade over the focused submodules:

- :mod:`app.jobs.models` — ``Job``, ``JobCancelled``, status and pool constants.
- :mod:`app.jobs.events` — :class:`JobEventBroker` sync/async pub/sub fan-out.
- :mod:`app.jobs.persistence` — :class:`JobPersistence` SQLite history adapter.
- :mod:`app.jobs.manager` — :class:`JobContext` and :class:`JobManager`.
"""

from __future__ import annotations

from .events import JobEventBroker
from .manager import JobContext, JobManager
from .models import (
    _TERMINAL,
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
    "JobContext",
    "JobEventBroker",
    "JobManager",
    "JobPersistence",
]

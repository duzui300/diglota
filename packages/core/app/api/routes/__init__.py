"""Grouped API routers for Diglota."""

from . import exercises, imports, jobs, library, system, transfer, tts, vocabulary

ROUTERS = (
    system.router,
    library.router,
    vocabulary.router,
    exercises.router,
    imports.router,
    transfer.router,
    jobs.router,
    tts.router,
)

__all__ = [
    "ROUTERS",
    "exercises",
    "imports",
    "jobs",
    "library",
    "system",
    "transfer",
    "tts",
    "vocabulary",
]

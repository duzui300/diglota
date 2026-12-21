"""Grouped API routers for Diglota."""

from . import exercises, imports, jobs, library, system, tts, vocabulary

ROUTERS = (
    system.router,
    library.router,
    vocabulary.router,
    exercises.router,
    imports.router,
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
    "tts",
    "vocabulary",
]

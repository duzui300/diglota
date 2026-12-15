"""Shared dependency helpers for API route handlers."""

from __future__ import annotations

from contextvars import ContextVar

from fastapi import HTTPException, Request

from ..library import LibraryEntry
from ..runtime import App

_request_app: ContextVar[App | None] = ContextVar("_request_app", default=None)


def get_app(request: Request | None = None) -> App:
    """Resolve the active :class:`App`.

    Prefers an app bound to ``request.app.state.app`` (or the current HTTP
    request contextvar), falling back to ``app.server.ctx()`` so direct route
    calls and monkeypatched unit tests keep working unchanged.
    """
    if request is not None:
        bound = getattr(request.app.state, "app", None)
        if bound is not None:
            return bound
    current = _request_app.get()
    if current is not None:
        return current
    from .. import server

    return server.ctx()


def require_tutor() -> App:
    application = get_app()
    if application.tutor is None:
        raise HTTPException(
            503,
            "the tutor is not configured; set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL",
        )
    return application


def require_weave_tutor() -> App:
    application = get_app()
    if application.weave_tutor is None:
        raise HTTPException(
            503,
            "the passage weave model is not configured; set a default or weave model in Settings",
        )
    return application


def require_article(application: App, slug: str) -> LibraryEntry:
    entry = application.library.get(slug)
    if entry is None:
        raise HTTPException(404, f"no article {slug!r}")
    return entry

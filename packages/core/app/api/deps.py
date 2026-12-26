"""Shared dependency helpers for API route handlers."""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar

from fastapi import HTTPException, Request

from ..languages import get_registry, list_profiles
from ..library import LibraryEntry
from ..runtime import App

ShutdownHook = Callable[[], None]

_request_app: ContextVar[App | None] = ContextVar("_request_app", default=None)
_request_shutdown_hook: ContextVar[ShutdownHook | None] = ContextVar(
    "_request_shutdown_hook", default=None
)
_in_http_request: ContextVar[bool] = ContextVar("_in_http_request", default=False)

_fallback_app_provider: Callable[[], App] | None = None
_fallback_shutdown_provider: Callable[[], ShutdownHook | None] | None = None


def register_fallback_app_provider(provider: Callable[[], App] | None) -> None:
    """Register a one-way fallback :class:`App` resolver for non-HTTP legacy calls."""
    global _fallback_app_provider
    _fallback_app_provider = provider


def register_fallback_shutdown_provider(
    provider: Callable[[], ShutdownHook | None] | None,
) -> None:
    """Register a one-way fallback shutdown hook resolver for non-HTTP legacy calls."""
    global _fallback_shutdown_provider
    _fallback_shutdown_provider = provider


def get_app(request: Request | None = None) -> App:
    """Resolve the active :class:`App`.

    Prefers an app bound to ``request.app.state.app`` (or the current HTTP
    request contextvar), falling back to a registered compatibility provider
    for direct non-HTTP calls.
    """
    if request is not None:
        bound = getattr(request.app.state, "app", None)
        if bound is not None:
            resolved: App = bound
            return resolved
    current = _request_app.get()
    if current is not None:
        return current
    if _fallback_app_provider is not None:
        return _fallback_app_provider()
    raise RuntimeError("no active Diglota App is bound to this request")


def get_shutdown_hook(request: Request | None = None) -> ShutdownHook | None:
    """Resolve the shutdown hook bound to the active FastAPI application state."""
    if request is not None:
        return getattr(request.app.state, "shutdown_hook", None)
    if _in_http_request.get():
        return _request_shutdown_hook.get()
    if _fallback_shutdown_provider is not None:
        return _fallback_shutdown_provider()
    return None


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


def validate_language_pair(raw_pair: str, *, allow_empty: bool = False) -> str:
    """Normalize and validate a language pair ID, raising HTTP 400/422 on invalid or unknown pairs."""
    pair_id = raw_pair.strip().lower()
    if not pair_id and allow_empty:
        return ""
    parts = pair_id.split("-")
    if len(parts) == 2 and parts[0] and parts[0] == parts[1]:
        raise HTTPException(
            400,
            f"invalid language pair {pair_id!r}: base and target language must differ",
        )
    registry = get_registry()
    if not registry.has(pair_id):
        profiles = ", ".join(p.code for p in list_profiles())
        raise HTTPException(
            422,
            f"unknown language pair {pair_id!r} (available languages: {profiles})",
        )
    return registry.get(pair_id).id

"""FastAPI application factory, middleware, static mounting, and lifespan."""

from __future__ import annotations

import logging
import mimetypes
import os
import urllib.parse
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from ..config import STATIC_DIR, Settings
from ..llm import LLMError
from ..runtime import App
from .deps import _request_app
from .routes import ROUTERS

log = logging.getLogger("diglot")

# Windows HKCR registries sometimes map .js to text/plain, which causes
# browsers and Edge WebView2 to refuse <script type="module">. Registering the
# MIME type explicitly guarantees ES modules always execute cleanly.
mimetypes.add_type("text/javascript", ".js")

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _is_loopback_origin(header_value: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(header_value)
    except ValueError:
        return False
    host = (parsed.hostname or "").strip().lower()
    return parsed.scheme in ("http", "https") and host in _LOOPBACK_HOSTS


@asynccontextmanager
async def lifespan(app: FastAPI):
    if getattr(app.state, "app", None) is not None:
        yield
        return
    settings = Settings.load()
    application = App(settings)
    application.library.refresh()
    app.state.app = application
    log.info(
        "diglota ready: %d articles, %d words, llm=%s judge=%s pair=%s",
        len(application.library), application.store.word_count(),
        settings.llm_ready, settings.judge_ready, settings.active_pair,
    )
    try:
        yield
    finally:
        if application.warmer is not None:
            application.warmer.stop()
        application.jobs.stop()
        if application.judge is not None:
            application.judge.close()
        application.store.close()


class _RevalidatingStatic(StaticFiles):
    """Static files that revalidate before reuse and guarantee JS MIME types."""

    def file_response(
        self,
        full_path: str | os.PathLike[str],
        stat_result: os.stat_result,
        scope: Any,
        status_code: int = 200,
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        response.headers["cache-control"] = "no-cache"
        if str(full_path).lower().endswith(".js"):
            response.headers["content-type"] = "text/javascript; charset=utf-8"
        return response


def create_app(application: App | None = None) -> FastAPI:
    fastapi_app = FastAPI(title="Diglota", version="2.0.0", lifespan=lifespan)
    if application is not None:
        fastapi_app.state.app = application

    @fastapi_app.middleware("http")
    async def same_origin_csrf_guard(request: Request, call_next):
        """Reject cross-site browser mutations and bind the app instance to the request context."""
        if request.method in _MUTATING_METHODS:
            origin = (request.headers.get("origin") or "").strip()
            referer = (request.headers.get("referer") or "").strip()
            has_marker = (request.headers.get("x-diglota-request") or "").strip() == "1"
            if origin:
                if origin.lower() == "null":
                    if not has_marker:
                        return JSONResponse({"detail": "cross-origin mutation refused"}, status_code=403)
                    if referer and not _is_loopback_origin(referer):
                        return JSONResponse({"detail": "cross-origin mutation refused"}, status_code=403)
                elif not _is_loopback_origin(origin):
                    return JSONResponse({"detail": "cross-origin mutation refused"}, status_code=403)
            elif referer and not _is_loopback_origin(referer):
                return JSONResponse({"detail": "cross-origin mutation refused"}, status_code=403)

        bound = getattr(request.app.state, "app", None)
        if bound is not None:
            token = _request_app.set(bound)
            try:
                return await call_next(request)
            finally:
                _request_app.reset(token)
        return await call_next(request)

    for router in ROUTERS:
        fastapi_app.include_router(router)

    @fastapi_app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"cache-control": "no-cache"})

    @fastapi_app.exception_handler(LLMError)
    def llm_error_handler(_request: Request, exc: LLMError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=502)

    fastapi_app.mount("/static", _RevalidatingStatic(directory=STATIC_DIR), name="static")
    return fastapi_app

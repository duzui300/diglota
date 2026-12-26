"""FastAPI application factory, static mounting, and lifespan."""

from __future__ import annotations

import logging
import mimetypes
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from ..config import APP_VERSION, STATIC_DIR, Settings
from ..runtime import App
from .errors import register_exception_handlers
from .middleware import _is_loopback_host, register_middleware
from .routes import ROUTERS

log = logging.getLogger("diglot")

# Windows HKCR registries sometimes map .js to text/plain, which causes
# browsers and Edge WebView2 to refuse <script type="module">. Registering the
# MIME type explicitly guarantees ES modules always execute cleanly.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("application/wasm", ".wasm")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    if getattr(app.state, "app", None) is not None:
        mode = getattr(app.state, "runtime_mode", None)
        if mode:
            app.state.app.runtime_mode = str(mode)
        yield
        return
    settings = Settings.load()
    runtime_mode = str(getattr(app.state, "runtime_mode", "web") or "web")
    application = App(settings, runtime_mode=runtime_mode)
    application.library.refresh()
    app.state.app = application
    log.info(
        "diglota ready: %d articles, %d words, llm=%s pair=%s",
        len(application.library), application.store.word_count(),
        settings.llm_ready, settings.active_pair,
    )
    try:
        yield
    finally:
        application.jobs.stop()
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
        lower_path = str(full_path).lower()
        if lower_path.endswith((".js", ".mjs")):
            response.headers["content-type"] = "text/javascript; charset=utf-8"
        elif lower_path.endswith(".wasm"):
            response.headers["content-type"] = "application/wasm"
        return response


def set_shutdown_hook(fastapi_app: FastAPI, hook: Callable[[], None] | None) -> None:
    """Register or clear the shutdown callback stored on ``fastapi_app.state.shutdown_hook``."""
    fastapi_app.state.shutdown_hook = hook


def create_app(application: App | None = None) -> FastAPI:
    """Construct and wire the FastAPI application."""
    fastapi_app = FastAPI(title="Diglota", version=APP_VERSION, lifespan=lifespan)
    fastapi_app.state.shutdown_hook = None
    if application is not None:
        fastapi_app.state.app = application

    register_middleware(fastapi_app)
    for router in ROUTERS:
        fastapi_app.include_router(router)

    @fastapi_app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"cache-control": "no-cache"})

    register_exception_handlers(fastapi_app)
    fastapi_app.mount("/static", _RevalidatingStatic(directory=STATIC_DIR), name="static")
    return fastapi_app


__all__ = [
    "_is_loopback_host",
    "create_app",
    "lifespan",
    "set_shutdown_hook",
]

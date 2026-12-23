"""FastAPI application factory, middleware, static mounting, and lifespan."""

from __future__ import annotations

import logging
import mimetypes
import os
import re
import urllib.parse
from collections.abc import Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..config import STATIC_DIR, Settings
from ..llm import LLMError
from ..logging_setup import generate_request_id, get_request_id, reset_request_id, set_request_id
from ..runtime import App
from ..tts import TTSError
from .deps import _in_http_request, _request_app, _request_shutdown_hook
from .routes import ROUTERS

log = logging.getLogger("diglot")

# Windows HKCR registries sometimes map .js to text/plain, which causes
# browsers and Edge WebView2 to refuse <script type="module">. Registering the
# MIME type explicitly guarantees ES modules always execute cleanly.
mimetypes.add_type("text/javascript", ".js")

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_ALLOWED_HOST_NAMES = _LOOPBACK_HOSTS | frozenset({"testserver"})
_BRACKETED_HOST_RE = re.compile(r"\A\[([^\]]+)\](?::([0-9]+))?\Z", re.ASCII)
_CHROME_EXT_ORIGIN_RE = re.compile(r"^chrome-extension://([a-p]{32})$")
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_MOZ_EXT_ORIGIN_RE = re.compile(
    r"^moz-extension://([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$",
    re.IGNORECASE,
)
_EXTENSION_GET_PATHS = frozenset(
    {"/api/status", "/api/languages", "/api/import/options", "/api/jobs"}
)
_EXTENSION_POST_PATHS = frozenset(
    {"/api/import/preview", "/api/import/inspect", "/api/import", "/api/import/pair"}
)
_EXTENSION_JOB_GET_RE = re.compile(r"^/api/jobs/[^/]+$")
_EXTENSION_JOB_CANCEL_RE = re.compile(r"^/api/jobs/[^/]+/cancel$")


def _is_loopback_origin(header_value: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(header_value)
    except ValueError:
        return False
    host = (parsed.hostname or "").strip().lower()
    return parsed.scheme in ("http", "https") and host in _LOOPBACK_HOSTS


def _is_loopback_host(host_header: str) -> bool:
    if not host_header or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in host_header):
        return False
    if host_header.startswith("["):
        match = _BRACKETED_HOST_RE.match(host_header)
        if not match or match.group(1).lower() != "::1":
            return False
        port_str = match.group(2)
        return port_str is None or 1 <= int(port_str) <= 65535
    if host_header.lower() == "::1":
        return True
    if ":" in host_header:
        host, _, port_str = host_header.rpartition(":")
        if ":" in host or not (port_str.isascii() and port_str.isdigit()):
            return False
        if not (1 <= int(port_str) <= 65535):
            return False
    else:
        host = host_header
    return host.lower() in _ALLOWED_HOST_NAMES


def _is_extension_origin(origin: str, allowed_ids: Sequence[str] = ()) -> bool:
    match = _CHROME_EXT_ORIGIN_RE.match(origin) or _MOZ_EXT_ORIGIN_RE.match(origin)
    if not match:
        return False
    if allowed_ids:
        allowed = {str(item).strip().lower() for item in allowed_ids if str(item).strip()}
        if allowed and match.group(1).lower() not in allowed:
            return False
    return True


def _extension_origin_refused_detail(origin: str, allowed_ids: Sequence[str] = ()) -> str:
    if origin.lower().startswith("moz-extension://") and allowed_ids:
        has_non_uuid = any(
            str(item).strip() and not _UUID_RE.match(str(item).strip())
            for item in allowed_ids
        )
        if has_non_uuid:
            return (
                "extension origin refused: Firefox sends a per-profile UUID rather than the "
                "manifest add-on ID; copy the runtime ID from Clipper Settings into "
                "DIGLOT_ALLOWED_EXTENSION_IDS."
            )
    return "extension origin refused"


def _is_extension_route(method: str, path: str) -> bool:
    upper = method.upper()
    is_get = path in _EXTENSION_GET_PATHS or bool(_EXTENSION_JOB_GET_RE.match(path))
    is_post = path in _EXTENSION_POST_PATHS or bool(_EXTENSION_JOB_CANCEL_RE.match(path))
    if upper == "GET":
        return is_get
    if upper == "POST":
        return is_post
    if upper == "OPTIONS":
        return is_get or is_post
    return False


def _add_vary_origin(response: Response) -> None:
    existing = response.headers.get("vary")
    if not existing:
        response.headers["Vary"] = "Origin"
    elif "origin" not in {part.strip().lower() for part in existing.split(",")}:
        response.headers["Vary"] = f"{existing}, Origin"


@asynccontextmanager
async def lifespan(app: FastAPI):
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
        if str(full_path).lower().endswith(".js"):
            response.headers["content-type"] = "text/javascript; charset=utf-8"
        return response


def set_shutdown_hook(fastapi_app: FastAPI, hook: Callable[[], None] | None) -> None:
    """Register or clear the shutdown callback stored on ``fastapi_app.state.shutdown_hook``."""
    fastapi_app.state.shutdown_hook = hook


def create_app(application: App | None = None) -> FastAPI:
    fastapi_app = FastAPI(title="Diglota", version="2.1.0", lifespan=lifespan)
    fastapi_app.state.shutdown_hook = None
    if application is not None:
        fastapi_app.state.app = application

    def _request_id_for(request: Request) -> str:
        rid = getattr(request.state, "request_id", None)
        if rid:
            return str(rid)
        active = get_request_id()
        return active if active != "-" else generate_request_id()

    def _csrf_refused(request: Request, detail: str, *, reason: str) -> JSONResponse:
        request_id = _request_id_for(request)
        token = set_request_id(request_id)
        try:
            log.warning(
                "Request refused (403) on %s %s: %s",
                request.method,
                request.url.path,
                reason,
            )
        finally:
            reset_request_id(token)
        return JSONResponse(
            {"detail": detail, "request_id": request_id},
            status_code=403,
            headers={"X-Request-ID": request_id},
        )

    @fastapi_app.middleware("http")
    async def same_origin_csrf_guard(request: Request, call_next):
        """Enforce loopback Host, extension CORS/allowlist, CSRF guard, and request app binding."""
        raw_host = request.headers.get("host")
        if raw_host is not None and not _is_loopback_host(raw_host):
            return _csrf_refused(request, "invalid host header", reason="invalid host header")

        bound = getattr(request.app.state, "app", None)
        allowed_ids = bound.settings.allowed_extension_ids if bound is not None else ()
        origin = (request.headers.get("origin") or "").strip()
        referer = (request.headers.get("referer") or "").strip()
        has_marker = (request.headers.get("x-diglota-request") or "").strip() == "1"
        extension_origin: str | None = None

        if origin.lower().startswith(("chrome-extension://", "moz-extension://")):
            if not _is_extension_origin(origin, allowed_ids):
                return _csrf_refused(
                    request,
                    _extension_origin_refused_detail(origin, allowed_ids),
                    reason="extension origin not allowed",
                )
            if not _is_extension_route(request.method, request.url.path):
                return _csrf_refused(
                    request,
                    "extension access to this route is not allowed",
                    reason="extension route not allowed",
                )
            if request.method == "OPTIONS":
                headers = {
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type, X-Diglota-Request",
                    "Access-Control-Expose-Headers": "X-Request-ID",
                    "Access-Control-Max-Age": "600",
                    "Vary": "Origin",
                }
                pna = (request.headers.get("access-control-request-private-network") or "").strip().lower()
                if pna == "true":
                    headers["Access-Control-Allow-Private-Network"] = "true"
                return Response(status_code=204, headers=headers)
            if request.method in _MUTATING_METHODS:
                if not has_marker:
                    return _csrf_refused(
                        request,
                        "cross-origin mutation refused",
                        reason="missing X-Diglota-Request marker for extension mutation",
                    )
                if referer and not (
                    _is_loopback_origin(referer)
                    or referer == origin
                    or referer.startswith(origin + "/")
                ):
                    return _csrf_refused(
                        request,
                        "cross-origin mutation refused",
                        reason="mismatched referer for extension mutation",
                    )
            extension_origin = origin
        elif request.method in _MUTATING_METHODS:
            if origin:
                if origin.lower() == "null":
                    if not has_marker:
                        return _csrf_refused(
                            request,
                            "cross-origin mutation refused",
                            reason="null origin mutation without X-Diglota-Request marker",
                        )
                    if referer and not _is_loopback_origin(referer):
                        return _csrf_refused(
                            request,
                            "cross-origin mutation refused",
                            reason="null origin mutation with non-loopback referer",
                        )
                elif not _is_loopback_origin(origin):
                    return _csrf_refused(
                        request,
                        "cross-origin mutation refused",
                        reason="non-loopback origin mutation",
                    )
            elif referer and not _is_loopback_origin(referer):
                return _csrf_refused(
                    request,
                    "cross-origin mutation refused",
                    reason="non-loopback referer mutation",
                )

        req_token = _in_http_request.set(True)
        hook_token = _request_shutdown_hook.set(getattr(request.app.state, "shutdown_hook", None))
        app_token = _request_app.set(bound) if bound is not None else None
        try:
            response = await call_next(request)
        finally:
            if app_token is not None:
                _request_app.reset(app_token)
            _request_shutdown_hook.reset(hook_token)
            _in_http_request.reset(req_token)

        if extension_origin is not None:
            response.headers["Access-Control-Allow-Origin"] = extension_origin
            response.headers["Access-Control-Expose-Headers"] = "X-Request-ID"
            _add_vary_origin(response)
        return response

    @fastapi_app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        """Generate a per-request ID, bind it to logging context, and return X-Request-ID."""
        request_id = generate_request_id()
        request.state.request_id = request_id
        token = set_request_id(request_id)
        try:
            response = await call_next(request)
        finally:
            reset_request_id(token)
        response.headers["X-Request-ID"] = request_id
        return response

    for router in ROUTERS:
        fastapi_app.include_router(router)

    @fastapi_app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"cache-control": "no-cache"})

    @fastapi_app.exception_handler(StarletteHTTPException)
    def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        request_id = _request_id_for(request)
        token = set_request_id(request_id)
        try:
            if exc.status_code >= 500:
                log.error(
                    "HTTP %d on %s %s: %s",
                    exc.status_code,
                    request.method,
                    request.url.path,
                    exc.detail,
                )
            else:
                log.warning(
                    "HTTP %d on %s %s: %s",
                    exc.status_code,
                    request.method,
                    request.url.path,
                    exc.detail,
                )
        finally:
            reset_request_id(token)
        headers = dict(exc.headers or {})
        headers["X-Request-ID"] = request_id
        return JSONResponse(
            {"detail": exc.detail, "request_id": request_id},
            status_code=exc.status_code,
            headers=headers,
        )

    @fastapi_app.exception_handler(LLMError)
    def llm_error_handler(request: Request, exc: LLMError) -> JSONResponse:
        request_id = _request_id_for(request)
        token = set_request_id(request_id)
        try:
            log.error(
                "LLM error on %s %s: %s",
                request.method,
                request.url.path,
                exc,
                exc_info=exc,
            )
        finally:
            reset_request_id(token)
        return JSONResponse(
            {"detail": str(exc), "request_id": request_id},
            status_code=502,
            headers={"X-Request-ID": request_id},
        )

    @fastapi_app.exception_handler(TTSError)
    def tts_error_handler(request: Request, exc: TTSError) -> JSONResponse:
        request_id = _request_id_for(request)
        status_code = exc.status_code if exc.status_code in (400, 401, 403, 404, 429) else 502
        token = set_request_id(request_id)
        try:
            log.error(
                "TTS error (%d) on %s %s: %s",
                status_code,
                request.method,
                request.url.path,
                exc,
                exc_info=exc,
            )
        finally:
            reset_request_id(token)
        return JSONResponse(
            {"detail": str(exc), "request_id": request_id},
            status_code=status_code,
            headers={"X-Request-ID": request_id},
        )

    @fastapi_app.exception_handler(RequestValidationError)
    def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        request_id = _request_id_for(request)
        errors = jsonable_encoder(exc.errors())
        token = set_request_id(request_id)
        try:
            log.warning(
                "Request validation error on %s %s: %s",
                request.method,
                request.url.path,
                errors,
            )
        finally:
            reset_request_id(token)
        return JSONResponse(
            {"detail": errors, "request_id": request_id},
            status_code=422,
            headers={"X-Request-ID": request_id},
        )

    @fastapi_app.exception_handler(Exception)
    def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = _request_id_for(request)
        token = set_request_id(request_id)
        try:
            log.error(
                "Unhandled exception on %s %s",
                request.method,
                request.url.path,
                exc_info=exc,
            )
        finally:
            reset_request_id(token)
        return JSONResponse(
            {"detail": "Internal server error", "request_id": request_id},
            status_code=500,
            headers={"X-Request-ID": request_id},
        )

    fastapi_app.mount("/static", _RevalidatingStatic(directory=STATIC_DIR), name="static")
    return fastapi_app

"""HTTP security guard (Host, extension CORS, CSRF) and request-ID middleware."""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from ..logging_setup import generate_request_id, reset_request_id, set_request_id
from .deps import _in_http_request, _request_app, _request_shutdown_hook
from .errors import error_json_response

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
_EXTENSION_JOB_DELETE_RE = _EXTENSION_JOB_GET_RE
_EXTENSION_JOB_CANCEL_RE = re.compile(r"^/api/jobs/[^/]+/cancel$")


def _is_loopback_origin(header_value: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(header_value)
    except ValueError:
        return False
    host = (parsed.hostname or "").strip().lower()
    return parsed.scheme in ("http", "https") and host in _LOOPBACK_HOSTS


def _is_valid_port(port_str: str) -> bool:
    return port_str.isascii() and port_str.isdigit() and 1 <= int(port_str) <= 65535


def _is_loopback_host(host_header: str) -> bool:
    if not host_header or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in host_header):
        return False
    if host_header.startswith("["):
        match = _BRACKETED_HOST_RE.match(host_header)
        if not match or match.group(1).lower() != "::1":
            return False
        port_str = match.group(2)
        return port_str is None or _is_valid_port(port_str)
    if host_header.lower() == "::1":
        return True
    if ":" in host_header:
        host, _, port_str = host_header.rpartition(":")
        if ":" in host or not _is_valid_port(port_str):
            return False
    else:
        host = host_header
    return host.lower() in _ALLOWED_HOST_NAMES


def _is_valid_extension_origin_format(origin: str) -> bool:
    return bool(_CHROME_EXT_ORIGIN_RE.match(origin) or _MOZ_EXT_ORIGIN_RE.match(origin))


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
    is_delete = bool(_EXTENSION_JOB_DELETE_RE.match(path))
    if upper == "GET":
        return is_get
    if upper == "POST":
        return is_post
    if upper == "DELETE":
        return is_delete
    if upper == "OPTIONS":
        return is_get or is_post or is_delete
    return False


def _add_vary_origin(response: Response) -> None:
    existing = response.headers.get("vary")
    if not existing:
        response.headers["Vary"] = "Origin"
    elif "origin" not in {part.strip().lower() for part in existing.split(",")}:
        response.headers["Vary"] = f"{existing}, Origin"


def _csrf_refused(request: Request, detail: str, *, reason: str) -> JSONResponse:
    return error_json_response(
        request,
        status_code=403,
        detail=detail,
        log_level="warning",
        log_message="Request refused (403) on %s %s: %s",
        log_args=(request.method, request.url.path, reason),
    )


def _extension_preflight_response(request: Request, origin: str) -> Response:
    headers = {
        "Access-Control-Allow-Origin": origin,
        "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, X-Diglota-Request",
        "Access-Control-Expose-Headers": "X-Request-ID",
        "Access-Control-Max-Age": "600",
        "Vary": "Origin",
    }
    pna = (request.headers.get("access-control-request-private-network") or "").strip().lower()
    if pna == "true":
        headers["Access-Control-Allow-Private-Network"] = "true"
    return Response(status_code=204, headers=headers)


def _check_extension_request(
    request: Request,
    *,
    origin: str,
    referer: str,
    allowed_ids: Sequence[str],
    has_marker: bool,
) -> tuple[Response | None, str | None]:
    if not _is_extension_origin(origin, allowed_ids):
        refused = _csrf_refused(
            request,
            _extension_origin_refused_detail(origin, allowed_ids),
            reason="extension origin not allowed",
        )
        if (
            request.method == "GET"
            and request.url.path == "/api/status"
            and _is_valid_extension_origin_format(origin)
        ):
            refused.headers["Access-Control-Allow-Origin"] = origin
            _add_vary_origin(refused)
        return refused, None
    if not _is_extension_route(request.method, request.url.path):
        return (
            _csrf_refused(
                request,
                "extension access to this route is not allowed",
                reason="extension route not allowed",
            ),
            None,
        )
    if request.method == "OPTIONS":
        return _extension_preflight_response(request, origin), None
    if request.method in _MUTATING_METHODS:
        if not has_marker:
            return (
                _csrf_refused(
                    request,
                    "cross-origin mutation refused",
                    reason="missing X-Diglota-Request marker for extension mutation",
                ),
                None,
            )
        if referer and not (
            _is_loopback_origin(referer) or referer == origin or referer.startswith(origin + "/")
        ):
            return (
                _csrf_refused(
                    request,
                    "cross-origin mutation refused",
                    reason="mismatched referer for extension mutation",
                ),
                None,
            )
    return None, origin


def _check_mutating_csrf(
    request: Request,
    *,
    origin: str,
    referer: str,
    has_marker: bool,
) -> JSONResponse | None:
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
    return None


async def _call_with_request_context(
    request: Request,
    bound: Any,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    req_token = _in_http_request.set(True)
    hook_token = _request_shutdown_hook.set(getattr(request.app.state, "shutdown_hook", None))
    app_token = _request_app.set(bound) if bound is not None else None
    try:
        return await call_next(request)
    finally:
        if app_token is not None:
            _request_app.reset(app_token)
        _request_shutdown_hook.reset(hook_token)
        _in_http_request.reset(req_token)


def register_middleware(fastapi_app: FastAPI) -> None:
    """Register security guard (inner) and request-ID middleware (outer) on ``fastapi_app``."""

    @fastapi_app.middleware("http")
    async def same_origin_csrf_guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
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
            early, extension_origin = _check_extension_request(
                request,
                origin=origin,
                referer=referer,
                allowed_ids=allowed_ids,
                has_marker=has_marker,
            )
            if early is not None:
                return early
        elif request.method in _MUTATING_METHODS:
            refused = _check_mutating_csrf(
                request, origin=origin, referer=referer, has_marker=has_marker
            )
            if refused is not None:
                return refused

        response = await _call_with_request_context(request, bound, call_next)
        if extension_origin is not None:
            response.headers["Access-Control-Allow-Origin"] = extension_origin
            response.headers["Access-Control-Expose-Headers"] = "X-Request-ID"
            _add_vary_origin(response)
        return response

    # Registered second so Starlette wraps it OUTSIDE same_origin_csrf_guard,
    # guaranteeing early 403 responses still carry X-Request-ID.
    @fastapi_app.middleware("http")
    async def request_id_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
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

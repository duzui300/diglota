"""Unified HTTP exception handlers, request-ID error responses, and upstream status mapping."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..llm import LLMError
from ..logging_setup import (
    generate_request_id,
    get_request_id,
    redact_log_text,
    reset_request_id,
    set_request_id,
)
from ..tts import TTSError

log = logging.getLogger("diglot")

UPSTREAM_CLIENT_ERROR_STATUSES = frozenset({400, 401, 403, 404, 429})


def map_upstream_status(status_code: int | None) -> int:
    """Map an upstream LLM/TTS HTTP status code to a client-facing status code."""
    if status_code in UPSTREAM_CLIENT_ERROR_STATUSES:
        return int(status_code)
    return 502


def request_id_for(request: Request | None) -> str:
    """Return the active request ID for ``request``, generating one if absent."""
    rid = getattr(request.state, "request_id", None) if request is not None else None
    if rid:
        return str(rid)
    active = get_request_id()
    return active if active != "-" else generate_request_id()


def error_json_response(
    request: Request | None,
    *,
    status_code: int,
    detail: Any,
    log_level: str = "error",
    log_message: str,
    log_args: tuple[Any, ...] = (),
    exc_info: BaseException | None = None,
    extra_headers: dict[str, str] | None = None,
    extra_body: dict[str, Any] | None = None,
) -> JSONResponse:
    """Log an error under the request's ID ContextVar and return the unified JSON error envelope."""
    request_id = request_id_for(request)
    token = set_request_id(request_id)
    try:
        log_fn = log.error if log_level == "error" else log.warning
        if exc_info is not None:
            log_fn(log_message, *log_args, exc_info=exc_info)
        else:
            log_fn(log_message, *log_args)
    finally:
        reset_request_id(token)
    headers = dict(extra_headers or {})
    headers["X-Request-ID"] = request_id
    content: dict[str, Any] = {"detail": detail, "request_id": request_id}
    if extra_body:
        for key, value in extra_body.items():
            if key not in ("detail", "request_id"):
                content[key] = value
    return JSONResponse(
        content,
        status_code=status_code,
        headers=headers,
    )


def redact_error_detail(detail: str, application: Any) -> str:
    """Redact all secrets configured on ``application.settings`` from ``detail``."""
    settings = getattr(application, "settings", None)
    if settings is not None:
        redact_fn = getattr(settings, "redact_secrets", None)
        if callable(redact_fn):
            return str(redact_fn(detail))
    return redact_log_text(detail)


def _application_for(request: Request | None) -> Any:
    if request is None:
        return None
    app_obj = getattr(request, "app", None)
    state = getattr(app_obj, "state", None)
    return getattr(state, "app", None)


def _redact_detail_value(detail: Any, application: Any) -> Any:
    if isinstance(detail, str):
        return redact_error_detail(detail, application)
    if isinstance(detail, list):
        return [_redact_detail_value(item, application) for item in detail]
    if isinstance(detail, dict):
        return {k: _redact_detail_value(v, application) for k, v in detail.items()}
    return detail


def _has_clean_chain(exc: BaseException) -> bool:
    return exc.__cause__ is None and (exc.__context__ is None or exc.__suppress_context__)


def _sanitize_validation_errors(raw_errors: Any) -> Any:
    """Strip raw ``input`` values from encoded Pydantic errors so secrets are never echoed."""
    encoded = jsonable_encoder(raw_errors)
    if not isinstance(encoded, list):
        return encoded
    return [
        {k: v for k, v in entry.items() if k != "input"} if isinstance(entry, dict) else entry
        for entry in encoded
    ]


def register_exception_handlers(fastapi_app: FastAPI) -> None:
    """Register unified exception handlers on ``fastapi_app``."""

    @fastapi_app.exception_handler(StarletteHTTPException)
    def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        safe_detail = _redact_detail_value(exc.detail, _application_for(request))
        return error_json_response(
            request,
            status_code=exc.status_code,
            detail=safe_detail,
            log_level="error" if exc.status_code >= 500 else "warning",
            log_message="HTTP %d on %s %s: %s",
            log_args=(exc.status_code, request.method, request.url.path, safe_detail),
            extra_headers=dict(exc.headers or {}),
        )

    @fastapi_app.exception_handler(LLMError)
    def llm_error_handler(request: Request, exc: LLMError) -> JSONResponse:
        raw_detail = str(exc)
        safe_detail = redact_error_detail(raw_detail, _application_for(request))
        safe_exc: BaseException = (
            exc
            if safe_detail == raw_detail and _has_clean_chain(exc)
            else LLMError(safe_detail, status_code=exc.status_code, fatal=exc.fatal).with_traceback(
                exc.__traceback__
            )
        )
        return error_json_response(
            request,
            status_code=502,
            detail=safe_detail,
            log_level="error",
            log_message="LLM error on %s %s: %s",
            log_args=(request.method, request.url.path, safe_detail),
            exc_info=safe_exc,
        )

    @fastapi_app.exception_handler(TTSError)
    def tts_error_handler(request: Request, exc: TTSError) -> JSONResponse:
        status_code = map_upstream_status(exc.status_code)
        raw_detail = str(exc)
        safe_detail = redact_error_detail(raw_detail, _application_for(request))
        safe_exc: BaseException = (
            exc
            if safe_detail == raw_detail and _has_clean_chain(exc)
            else TTSError(safe_detail, status_code=exc.status_code).with_traceback(exc.__traceback__)
        )
        return error_json_response(
            request,
            status_code=status_code,
            detail=safe_detail,
            log_level="error",
            log_message="TTS error (%d) on %s %s: %s",
            log_args=(status_code, request.method, request.url.path, safe_detail),
            exc_info=safe_exc,
        )

    @fastapi_app.exception_handler(RequestValidationError)
    def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = _sanitize_validation_errors(exc.errors())
        return error_json_response(
            request,
            status_code=422,
            detail=errors,
            log_level="warning",
            log_message="Request validation error on %s %s: %s",
            log_args=(request.method, request.url.path, errors),
        )

    @fastapi_app.exception_handler(Exception)
    def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        raw_msg = str(exc)
        safe_msg = redact_error_detail(raw_msg, _application_for(request))
        safe_exc: BaseException = (
            exc
            if safe_msg == raw_msg and _has_clean_chain(exc)
            else RuntimeError(f"{type(exc).__name__}: {safe_msg}").with_traceback(exc.__traceback__)
        )
        return error_json_response(
            request,
            status_code=500,
            detail="Internal server error",
            log_level="error",
            log_message="Unhandled exception on %s %s",
            log_args=(request.method, request.url.path),
            exc_info=safe_exc,
        )

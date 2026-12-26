"""HTTP request execution with unified error classification and retry-backoff."""

from __future__ import annotations

import email.utils
import http.client
import random
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Any

from .decompress import decompress_bounded, read_bounded
from .policy import (
    _MAX_ERROR_SNIPPET_BYTES,
    _MAX_RETRY_AFTER_SECONDS,
    HttpPolicy,
    HttpResponse,
    NetError,
    PinnedTargets,
    _extract_headers,
    _media_type_matches,
    _net_package,
)
from .pool import _open_pooled_stream
from .redirect import _DEFAULT_BUILD_OPENER, _build_opener
from .security import validate_public_url


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    try:
        delay = float(stripped)
        return max(0.0, delay)
    except ValueError:
        pass
    try:
        target_dt = email.utils.parsedate_to_datetime(stripped)
        if target_dt.tzinfo is None:
            target_dt = target_dt.replace(tzinfo=UTC)
        now = datetime.now(UTC)
        return max(0.0, (target_dt - now).total_seconds())
    except Exception:
        return None


def wait_retry(
    delay: float,
    *,
    cancel_check: Callable[[], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> None:
    """Sleep for ``delay`` seconds while honoring cancellation checks or events."""
    if delay <= 0:
        return
    if cancel_event is not None:
        cancel_event.wait(delay)
        if cancel_check is not None:
            cancel_check()
        return
    if cancel_check is None:
        time.sleep(delay)
        return
    end = time.monotonic() + delay
    while True:
        cancel_check()
        rem = end - time.monotonic()
        if rem <= 0:
            break
        time.sleep(min(0.05, rem))
    cancel_check()


_wait_retry = wait_retry


def _backoff_delay(attempt: int, retry_after_header: str | None, deadline: float) -> float | None:
    remaining = deadline - time.monotonic()
    if remaining <= 0.05:
        return None
    parsed = _parse_retry_after(retry_after_header)
    if parsed is not None:
        delay = min(parsed, _MAX_RETRY_AFTER_SECONDS)
    else:
        base = min(_MAX_RETRY_AFTER_SECONDS, 0.5 * (2 ** max(0, attempt - 1)))
        delay = base * random.uniform(0.8, 1.2)
    capped = min(delay, _MAX_RETRY_AFTER_SECONDS, max(0.0, remaining - 0.05))
    return capped if remaining > capped else None


def _read_error_snippet(exc: urllib.error.HTTPError) -> bytes:
    try:
        data = exc.read(_MAX_ERROR_SNIPPET_BYTES)
        return data if isinstance(data, bytes) else b""
    except Exception:
        return b""
    finally:
        try:
            exc.close()
        except Exception:
            pass


def _is_timeout_exception(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, (TimeoutError, socket.timeout)):
        return True
    return "timed out" in str(exc).lower()


def _resolve_opener_builder() -> tuple[Any, bool]:
    pkg = _net_package()
    builder = getattr(pkg, "_build_opener", _build_opener) if pkg is not None else _build_opener
    default_builder = getattr(pkg, "_DEFAULT_BUILD_OPENER", _DEFAULT_BUILD_OPENER) if pkg is not None else _DEFAULT_BUILD_OPENER
    return builder, (builder is default_builder)


def _resolve_decompressor() -> Any:
    pkg = _net_package()
    return getattr(pkg, "decompress_bounded", decompress_bounded) if pkg is not None else decompress_bounded


def open_http_stream(
    request: urllib.request.Request,
    *,
    policy: HttpPolicy,
    timeout: float,
) -> AbstractContextManager[Any]:
    """Open a streaming HTTP response enforcing proxy, redirect, and auth policies."""
    pinned_targets: PinnedTargets = {}
    proxy = (policy.proxy or "").strip() or None
    if not policy.allow_private:
        validated = validate_public_url(
            request.full_url,
            resolve_dns=bool(proxy is None),
        )
        if validated.addresses:
            pinned_targets[(validated.host, validated.port)] = validated.addresses

    builder, is_default = _resolve_opener_builder()
    if proxy is None and is_default:
        return _open_pooled_stream(
            request,
            policy=policy,
            pinned_targets=pinned_targets,
            timeout=timeout,
            deadline=None,
        )

    opener = builder(policy, pinned_targets=pinned_targets, deadline=None)
    try:
        resp: AbstractContextManager[Any] = opener.open(request, timeout=timeout)
        return resp
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, NetError):
            raise exc.reason from None
        raise


def _classify_request_error(
    exc: Exception,
    *,
    url: str,
    policy: HttpPolicy,
) -> tuple[NetError, str | None]:
    """Normalize any transport exception into ``(NetError, retry_after_header)``."""
    if isinstance(exc, NetError):
        return exc, None

    if isinstance(exc, urllib.error.HTTPError):
        err_headers = _extract_headers(getattr(exc, "headers", None))
        err_url = exc.geturl() or url
        err_body = _read_error_snippet(exc)
        is_retryable = exc.code in policy.retry_statuses
        err = NetError(
            f"the site returned HTTP {exc.code}",
            code="http_error",
            status_code=exc.code,
            retryable=is_retryable,
            headers=err_headers,
            body=err_body,
            url=err_url,
        )
        return err, err_headers.get("retry-after")

    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, NetError):
        return exc.reason, None

    if isinstance(exc, ssl.SSLCertVerificationError) or (
        isinstance(exc, urllib.error.URLError)
        and isinstance(exc.reason, ssl.SSLCertVerificationError)
    ):
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        return (
            NetError(
                f"TLS certificate verification failed: {reason}",
                code="tls_error",
                retryable=False,
            ),
            None,
        )

    if _is_timeout_exception(exc):
        return NetError("request timed out", code="timeout", retryable=True), None

    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    return NetError(f"could not reach the site: {reason}", code="network", retryable=True), None


def _execute_attempt(
    url: str,
    *,
    method_upper: str,
    req_headers: dict[str, str],
    body: bytes | None,
    policy: HttpPolicy,
    proxy: str | None,
    allowed_content_types: tuple[str, ...] | None,
    cancel_check: Callable[[], None] | None,
    deadline: float,
) -> HttpResponse:
    pinned_targets: PinnedTargets = {}
    if not policy.allow_private:
        validated = validate_public_url(url, resolve_dns=bool(proxy is None))
        if validated.addresses:
            pinned_targets[(validated.host, validated.port)] = validated.addresses

    attempt_timeout = min(float(policy.per_attempt_timeout), max(0.05, deadline - time.monotonic()))
    request = urllib.request.Request(url, data=body, headers=req_headers, method=method_upper)

    builder, is_default = _resolve_opener_builder()
    if proxy is None and is_default:
        stream_ctx: AbstractContextManager[Any] = _open_pooled_stream(
            request,
            policy=policy,
            pinned_targets=pinned_targets,
            timeout=attempt_timeout,
            deadline=deadline,
        )
    else:
        opener = builder(policy, pinned_targets=pinned_targets, deadline=deadline)
        stream_ctx = opener.open(request, timeout=attempt_timeout)

    decompressor = _resolve_decompressor()
    with stream_ctx as response:
        status = int(getattr(response, "status", 200) or 200)
        final_url = response.geturl() or url
        resp_headers = _extract_headers(getattr(response, "headers", None))
        raw_ct = resp_headers.get("content-type", "")
        media_type = raw_ct.split(";", 1)[0].strip().lower() if raw_ct else ""
        charset_hint: str | None = None
        if getattr(response, "headers", None) is not None and hasattr(response.headers, "get_content_charset"):
            charset_hint = response.headers.get_content_charset()

        if allowed_content_types is not None and media_type:
            if not _media_type_matches(media_type, allowed_content_types):
                raise NetError(
                    f"unsupported content type: {media_type}",
                    code="unsupported_type",
                    status_code=status,
                    headers=resp_headers,
                    url=final_url,
                )

        raw_bytes = read_bounded(
            response,
            policy.max_wire_bytes,
            cancel_check=cancel_check,
            deadline=deadline,
        )
        encoding = resp_headers.get("content-encoding", "")
        decoded_bytes = decompressor(
            raw_bytes,
            encoding,
            policy.max_decompressed_bytes,
            max_layers=policy.max_content_encoding_layers,
            cancel_check=cancel_check,
            deadline=deadline,
        )
        return HttpResponse(
            url=final_url,
            status=status,
            headers=resp_headers,
            body=decoded_bytes,
            content_type=media_type,
            charset_hint=charset_hint,
        )


_RETRYABLE_TRANSPORT_ERRORS = (
    urllib.error.HTTPError,
    NetError,
    urllib.error.URLError,
    TimeoutError,
    ConnectionError,
    http.client.HTTPException,
    OSError,
)


def http_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    policy: HttpPolicy,
    allowed_content_types: tuple[str, ...] | None = None,
    cancel_check: Callable[[], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> HttpResponse:
    """Execute a hardened HTTP request with bounded reads, retries, and deadline enforcement."""
    deadline = time.monotonic() + float(policy.total_deadline)
    max_attempts = max(1, int(policy.max_attempts))
    proxy = (policy.proxy or "").strip() or None
    req_headers = dict(headers or {})
    method_upper = method.upper()

    for attempt in range(1, max_attempts + 1):
        if cancel_check is not None:
            cancel_check()
        if deadline - time.monotonic() <= 0:
            raise NetError("request timed out", code="timeout", retryable=True)

        try:
            return _execute_attempt(
                url,
                method_upper=method_upper,
                req_headers=req_headers,
                body=body,
                policy=policy,
                proxy=proxy,
                allowed_content_types=allowed_content_types,
                cancel_check=cancel_check,
                deadline=deadline,
            )
        except _RETRYABLE_TRANSPORT_ERRORS as exc:
            err, retry_after = _classify_request_error(exc, url=url, policy=policy)
            if err.retryable and attempt < max_attempts:
                delay = _backoff_delay(attempt, retry_after, deadline)
                if delay is not None:
                    _wait_retry(delay, cancel_check=cancel_check, cancel_event=cancel_event)
                    continue
            raise err from None

    raise NetError("request failed after maximum attempts", code="network", retryable=True)

"""Transport policy, response models, errors, and shared low-level helpers."""

from __future__ import annotations

import socket as _socket
import ssl
import sys
import threading
import time
import urllib.parse
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass
from typing import Any, cast

_MAX_RETRY_AFTER_SECONDS = 10.0
_MAX_ERROR_SNIPPET_BYTES = 64 * 1024
_READ_CHUNK_BYTES = 65536
_DEFAULT_MAX_CONTENT_ENCODING_LAYERS = 3
_POOL_MAX_PER_KEY = 4
_POOL_MAX_TOTAL = 32
_POOL_IDLE_TTL_SECONDS = 60.0

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def redact_secret(
    text: str,
    secret: str,
    *,
    default: str = "",
    max_len: int = 240,
) -> str:
    """Strip whitespace, replace occurrences of ``secret`` (len >= 4) with '***', and truncate."""
    cleaned = str(text or default).strip()
    if secret and len(secret) >= 4:
        cleaned = cleaned.replace(secret, "***")
    return cleaned[:max_len]

_GLOBAL_DEFAULT_TIMEOUT: Any = cast(Any, _socket)._GLOBAL_DEFAULT_TIMEOUT
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_CROSS_ORIGIN_STRIP_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie"})
_BODY_DROP_STRIP_HEADERS = frozenset({"content-length", "content-type"})

_SSL_CONTEXT_LOCK = threading.Lock()
_DEFAULT_SSL_CONTEXT: ssl.SSLContext | None = None

_PoolKey = tuple[str, str, int, str | None, bool]
PinnedTargets = dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]]


def _net_package() -> Any:
    """Return the ``app.net`` facade module so module-level monkeypatches apply."""
    return sys.modules.get(__package__ or "")


def _get_default_ssl_context() -> ssl.SSLContext:
    """Return a lazily initialized, process-wide default SSLContext."""
    global _DEFAULT_SSL_CONTEXT
    pkg = _net_package()
    ctx = getattr(pkg, "_DEFAULT_SSL_CONTEXT", _DEFAULT_SSL_CONTEXT) if pkg is not None else _DEFAULT_SSL_CONTEXT
    if ctx is not None:
        return cast(ssl.SSLContext, ctx)
    with _SSL_CONTEXT_LOCK:
        ctx = getattr(pkg, "_DEFAULT_SSL_CONTEXT", _DEFAULT_SSL_CONTEXT) if pkg is not None else _DEFAULT_SSL_CONTEXT
        if ctx is None:
            ssl_mod = getattr(pkg, "ssl", ssl) if pkg is not None else ssl
            ctx = ssl_mod.create_default_context()
            _DEFAULT_SSL_CONTEXT = ctx
            if pkg is not None:
                pkg._DEFAULT_SSL_CONTEXT = ctx
        return cast(ssl.SSLContext, ctx)


@dataclass(frozen=True)
class HttpPolicy:
    proxy: str | None = None
    allow_private: bool = False
    pin_dns: bool = True
    max_redirects: int = 8
    allow_https_downgrade: bool = False
    strip_auth_on_cross_origin: bool = True
    reject_post_body_drop_redirect: bool = True
    use_ephemeral_cookies: bool = False
    max_wire_bytes: int = 5 * 1024 * 1024
    max_decompressed_bytes: int = 20 * 1024 * 1024
    max_content_encoding_layers: int = _DEFAULT_MAX_CONTENT_ENCODING_LAYERS
    per_attempt_timeout: float = 30.0
    total_deadline: float = 60.0
    max_attempts: int = 3
    retry_statuses: frozenset[int] = frozenset({408, 425, 429, 500, 502, 503, 504})


@dataclass(frozen=True)
class HttpResponse:
    url: str
    status: int
    headers: dict[str, str]
    body: bytes
    content_type: str
    charset_hint: str | None


@dataclass(frozen=True)
class ValidatedUrl:
    parsed: urllib.parse.ParseResult
    host: str
    port: int
    addresses: tuple[tuple[int, tuple[Any, ...]], ...]


class NetError(RuntimeError):
    """Structured outbound transport error."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "network",
        status_code: int | None = None,
        retryable: bool = False,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        url: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.retryable = retryable
        self.headers = headers or {}
        self.body = body or b""
        self.url = url


def _remaining_timeout(timeout: float | None, deadline: float | None) -> float | None:
    if deadline is None:
        return timeout
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise NetError("request timed out", code="timeout", retryable=True)
    if timeout is None:
        return remaining
    return min(float(timeout), remaining)


def _check_cancel_and_deadline(
    cancel_check: Callable[[], None] | None,
    deadline: float | None,
) -> None:
    if cancel_check is not None:
        cancel_check()
    if deadline is not None and deadline - time.monotonic() <= 0:
        raise NetError("request timed out", code="timeout", retryable=True)


def _strip_headers_case_insensitive(
    header_dict: MutableMapping[str, str], names: frozenset[str]
) -> None:
    for key in [k for k in header_dict if k.lower() in names]:
        header_dict.pop(key, None)


def _extract_headers(raw_headers: Any) -> dict[str, str]:
    if raw_headers is None:
        return {}
    out: dict[str, str] = {}
    items = raw_headers.items() if hasattr(raw_headers, "items") else []
    for key, value in items:
        low = str(key).lower()
        if low in out:
            out[low] = f"{out[low]}, {value}"
        else:
            out[low] = str(value)
    return out


def _media_type_matches(media_type: str, allowed: tuple[str, ...]) -> bool:
    for pattern in allowed:
        pat = pattern.strip().lower()
        if not pat:
            continue
        if pat == media_type:
            return True
        if pat.endswith("/*") and media_type.startswith(pat[:-1]):
            return True
        if pat.startswith("*+") and media_type.endswith(pat[1:]):
            return True
    return False

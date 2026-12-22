"""Hardened stdlib HTTP transport shared by web fetching and LLM calls."""

from __future__ import annotations

import atexit
import email.utils
import gzip
import http.client
import http.cookiejar
import io
import ipaddress
import random
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable, MutableMapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import IO, Any, cast

try:
    import brotli as _brotli
except ImportError:
    _brotli = None

try:
    from compression import zstd as _stdlib_zstd
except ImportError:
    _stdlib_zstd = None

try:
    import zstandard as _zstandard
except ImportError:
    _zstandard = None

_TUN_FAKE_IP_NETWORKS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("fc00::/18"),
)

_NUMERIC_IPV4_PART_RE = re.compile(r"^(?:0[xX][0-9a-fA-F]+|[0-9]+)$")
_MAX_RETRY_AFTER_SECONDS = 10.0
_MAX_ERROR_SNIPPET_BYTES = 64 * 1024
_READ_CHUNK_BYTES = 65536
_DEFAULT_MAX_CONTENT_ENCODING_LAYERS = 3
_POOL_MAX_PER_KEY = 4
_POOL_MAX_TOTAL = 32
_POOL_IDLE_TTL_SECONDS = 60.0
_GLOBAL_DEFAULT_TIMEOUT: Any = cast(Any, socket)._GLOBAL_DEFAULT_TIMEOUT

_SSL_CONTEXT_LOCK = threading.Lock()
_DEFAULT_SSL_CONTEXT: ssl.SSLContext | None = None


def _get_default_ssl_context() -> ssl.SSLContext:
    """Return a lazily initialized, process-wide default SSLContext."""
    global _DEFAULT_SSL_CONTEXT
    ctx = _DEFAULT_SSL_CONTEXT
    if ctx is not None:
        return ctx
    with _SSL_CONTEXT_LOCK:
        if _DEFAULT_SSL_CONTEXT is None:
            _DEFAULT_SSL_CONTEXT = ssl.create_default_context()
        return _DEFAULT_SSL_CONTEXT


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


def supported_accept_encoding() -> str:
    """Return an Accept-Encoding header listing only encodings this process can decode."""
    tokens = ["gzip", "deflate"]
    if _brotli is not None:
        tokens.append("br")
    if _stdlib_zstd is not None or _zstandard is not None:
        tokens.append("zstd")
    return ", ".join(tokens)


def _is_tun_fake_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(ip in net for net in _TUN_FAKE_IP_NETWORKS)


def is_disallowed_ip(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_tun_fake_ip: bool = False,
) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if allow_tun_fake_ip and _is_tun_fake_ip(ip):
        return False
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _is_nonstandard_ipv4_literal(host: str) -> bool:
    parts = host.split(".")
    if not (1 <= len(parts) <= 4):
        return False
    return all(_NUMERIC_IPV4_PART_RE.match(part) is not None for part in parts)


def _url_origin(url: str) -> tuple[str, str, int]:
    parsed = urllib.parse.urlparse(url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    try:
        port = parsed.port
    except ValueError as exc:
        raise NetError(f"not a usable URL: {url!r}", code="invalid_url") from exc
    if port is None:
        port = 443 if scheme == "https" else 80
    return (scheme, host, port)


def validate_public_url(url: str, *, resolve_dns: bool = True) -> ValidatedUrl:
    """Validate that a URL targets a public HTTP(S) host and optionally resolve pinned IPs."""
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError as exc:
        raise NetError(f"not a usable URL: {url!r}", code="invalid_url") from exc

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        raise NetError(f"not a usable URL: {url!r}", code="invalid_url")

    try:
        explicit_port = parsed.port
    except ValueError as exc:
        raise NetError(f"not a usable URL: {url!r}", code="invalid_url") from exc
    port = explicit_port if explicit_port is not None else (443 if scheme == "https" else 80)
    if not (1 <= port <= 65535):
        raise NetError(f"not a usable URL: {url!r}", code="invalid_url")

    raw_host = parsed.hostname.strip().lower().rstrip(".")
    if not raw_host:
        raise NetError(f"not a usable URL: {url!r}", code="invalid_url")

    if (
        raw_host in ("localhost", "localhost.localdomain")
        or raw_host.endswith(".localhost")
        or raw_host.endswith(".local")
    ):
        raise NetError("refusing to fetch a local or private network address", code="ssrf_blocked")

    # Reject scoped IPv6 literals (e.g. fe80::1%eth0 / %25eth0) even if the base address looks global.
    if "%" in raw_host:
        base_host = raw_host.split("%", 1)[0]
        try:
            ipaddress.ip_address(base_host)
        except ValueError:
            pass
        raise NetError("refusing to fetch a local or private network address", code="ssrf_blocked")

    try:
        ip = ipaddress.ip_address(raw_host)
    except ValueError:
        ip = None

    if ip is not None:
        if is_disallowed_ip(ip, allow_tun_fake_ip=False):
            raise NetError("refusing to fetch a local or private network address", code="ssrf_blocked")
        family = socket.AF_INET6 if isinstance(ip, ipaddress.IPv6Address) else socket.AF_INET
        sockaddr: tuple[Any, ...] = (str(ip), port, 0, 0) if family == socket.AF_INET6 else (str(ip), port)
        return ValidatedUrl(parsed=parsed, host=raw_host, port=port, addresses=((family, sockaddr),))

    if _is_nonstandard_ipv4_literal(raw_host):
        raise NetError("refusing to fetch a local or private network address", code="ssrf_blocked")

    if not resolve_dns:
        return ValidatedUrl(parsed=parsed, host=raw_host, port=port, addresses=())

    try:
        infos = socket.getaddrinfo(raw_host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise NetError(
            f"could not resolve host {raw_host!r}: {exc}",
            code="dns_error",
            retryable=True,
        ) from exc

    if not infos:
        raise NetError(f"could not resolve host {raw_host!r}", code="dns_error", retryable=True)

    validated: list[tuple[int, tuple[Any, ...]]] = []
    seen: set[tuple[int, tuple[Any, ...]]] = set()
    for info in infos:
        family = info[0]
        sockaddr = info[4]
        addr_text = str(sockaddr[0])
        if "%" in addr_text:
            raise NetError("refusing to fetch a local or private network address", code="ssrf_blocked")
        try:
            resolved_ip = ipaddress.ip_address(addr_text)
        except ValueError:
            continue
        if is_disallowed_ip(resolved_ip, allow_tun_fake_ip=True):
            raise NetError("refusing to fetch a local or private network address", code="ssrf_blocked")
        key = (family, sockaddr)
        if key not in seen:
            seen.add(key)
            validated.append(key)

    if not validated:
        raise NetError(f"could not resolve host {raw_host!r}", code="dns_error", retryable=True)

    return ValidatedUrl(parsed=parsed, host=raw_host, port=port, addresses=tuple(validated))


def _remaining_timeout(timeout: float | None, deadline: float | None) -> float | None:
    if deadline is None:
        return timeout
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise NetError("request timed out", code="timeout", retryable=True)
    if timeout is None:
        return remaining
    return min(float(timeout), remaining)


def _connect_pinned_with_ip(
    host: str,
    port: int,
    pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
    timeout: float | None,
    deadline: float | None,
) -> tuple[socket.socket, str]:
    key = (host.strip().lower().rstrip("."), int(port))
    addresses = pinned_targets.get(key)
    if not addresses:
        raise NetError(f"refusing unvalidated connection target {host!r}", code="ssrf_blocked")

    last_err: OSError | None = None
    for family, sockaddr in addresses:
        eff_timeout = _remaining_timeout(timeout, deadline)
        sock: socket.socket | None = None
        try:
            sock = socket.socket(family, socket.SOCK_STREAM)
            if eff_timeout is not None:
                sock.settimeout(eff_timeout)
            sock.connect(sockaddr)
            return sock, str(sockaddr[0])
        except OSError as exc:
            last_err = exc
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    if last_err is not None:
        raise last_err
    raise NetError(f"could not connect to {host!r}", code="network", retryable=True)


def _connect_pinned(
    host: str,
    port: int,
    pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
    timeout: float | None,
    deadline: float | None,
) -> socket.socket:
    sock, _ = _connect_pinned_with_ip(host, port, pinned_targets, timeout, deadline)
    return sock


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: Any = _GLOBAL_DEFAULT_TIMEOUT,
        *,
        pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
        deadline: float | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(host, port=port, timeout=timeout, **kwargs)
        self._pinned_targets = pinned_targets
        self._deadline = deadline
        self._pinned_ip: str | None = None

    def connect(self) -> None:
        timeout = None if self.timeout is _GLOBAL_DEFAULT_TIMEOUT else self.timeout
        self.sock, self._pinned_ip = _connect_pinned_with_ip(
            self.host,
            self.port,
            self._pinned_targets,
            timeout,
            self._deadline,
        )


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: Any = _GLOBAL_DEFAULT_TIMEOUT,
        *,
        context: ssl.SSLContext | None = None,
        pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
        deadline: float | None = None,
        **kwargs: Any,
    ) -> None:
        ssl_ctx = context or _get_default_ssl_context()
        super().__init__(host, port=port, timeout=timeout, context=ssl_ctx, **kwargs)
        self._ssl_context = ssl_ctx
        self._pinned_targets = pinned_targets
        self._deadline = deadline
        self._pinned_ip: str | None = None

    def connect(self) -> None:
        timeout = None if self.timeout is _GLOBAL_DEFAULT_TIMEOUT else self.timeout
        raw_sock, pinned_ip = _connect_pinned_with_ip(
            self.host,
            self.port,
            self._pinned_targets,
            timeout,
            self._deadline,
        )
        try:
            eff_timeout = _remaining_timeout(timeout, self._deadline)
            if eff_timeout is not None:
                raw_sock.settimeout(eff_timeout)
            self.sock = self._ssl_context.wrap_socket(raw_sock, server_hostname=self.host)
            self._pinned_ip = pinned_ip
        except BaseException:
            try:
                raw_sock.close()
            except OSError:
                pass
            raise


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(
        self,
        pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
        *,
        deadline: float | None = None,
    ) -> None:
        super().__init__()
        self._pinned_targets = pinned_targets
        self._deadline = deadline

    def http_open(self, req: urllib.request.Request) -> Any:
        def factory(host: str, **kwargs: Any) -> _PinnedHTTPConnection:
            return _PinnedHTTPConnection(
                host,
                pinned_targets=self._pinned_targets,
                deadline=self._deadline,
                **kwargs,
            )

        return self.do_open(factory, req)


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(
        self,
        pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
        *,
        context: ssl.SSLContext | None = None,
        deadline: float | None = None,
    ) -> None:
        ctx = context or _get_default_ssl_context()
        super().__init__(context=ctx)
        self._ssl_context = ctx
        self._pinned_targets = pinned_targets
        self._deadline = deadline

    def https_open(self, req: urllib.request.Request) -> Any:
        def factory(host: str, **kwargs: Any) -> _PinnedHTTPSConnection:
            return _PinnedHTTPSConnection(
                host,
                pinned_targets=self._pinned_targets,
                deadline=self._deadline,
                **kwargs,
            )

        return self.do_open(factory, req, context=self._ssl_context)


def _strip_headers_case_insensitive(
    header_dict: MutableMapping[str, str], names: frozenset[str]
) -> None:
    for key in [k for k in header_dict if k.lower() in names]:
        header_dict.pop(key, None)


_CROSS_ORIGIN_STRIP_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie"})


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(
        self,
        *,
        policy: HttpPolicy,
        pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
        deadline: float | None = None,
    ) -> None:
        super().__init__()
        self._policy = policy
        self._pinned_targets = pinned_targets
        self._deadline = deadline
        self.__dict__["max_redirections"] = max(policy.max_redirects + 2, 10)

    def http_error_302(self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any) -> Any:
        if "location" in headers:
            location = headers["location"]
        elif "uri" in headers:
            location = headers["uri"]
        else:
            return None

        if any(ch in location for ch in ("\r", "\n")):
            raise NetError(f"invalid redirect location: {location!r}", code="invalid_url")
        try:
            urlparts = urllib.parse.urlparse(location)
            if urlparts.scheme.lower() not in ("http", "https", ""):
                raise NetError(f"refusing redirect to unsupported scheme: {location!r}", code="invalid_url")

            if not urlparts.path and urlparts.netloc:
                urlparts = urlparts._replace(path="/")
            normalized = urllib.parse.urlunparse(urlparts)
            normalized = urllib.parse.quote(
                normalized,
                encoding="utf-8",
                safe=":/?#[]@!$&'()*+,;=%-._~",
            )
            newurl = urllib.parse.urljoin(req.full_url, normalized)
        except NetError:
            raise
        except (ValueError, UnicodeError) as exc:
            raise NetError(f"invalid redirect location: {location!r}", code="invalid_url") from exc

        new_req = self.redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is None:
            return None

        hop_count = int(getattr(req, "_diglota_redirects", 0)) + 1
        if hop_count > self._policy.max_redirects:
            raise NetError(
                f"too many redirects (limit {self._policy.max_redirects})",
                code="too_many_redirects",
                status_code=code,
            )
        cast(Any, new_req)._diglota_redirects = hop_count

        visited = getattr(req, "redirect_dict", None)
        if visited is None:
            visited = {}
        cast(Any, new_req).redirect_dict = visited
        visited[newurl] = visited.get(newurl, 0) + 1
        if visited[newurl] >= self.max_repeats:
            raise NetError("redirect loop detected", code="too_many_redirects", status_code=code)

        # Close without draining an arbitrarily large redirect response body.
        try:
            fp.close()
        except Exception:
            pass

        next_timeout = _remaining_timeout(getattr(req, "timeout", self._policy.per_attempt_timeout), self._deadline)
        return self.parent.open(new_req, timeout=next_timeout)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        old_origin = _url_origin(req.full_url)
        new_origin = _url_origin(newurl)

        if (
            not self._policy.allow_https_downgrade
            and old_origin[0] == "https"
            and new_origin[0] == "http"
        ):
            raise NetError(
                "refusing HTTPS to HTTP downgrade redirect",
                code="https_downgrade",
                status_code=code,
            )

        if not self._policy.allow_private:
            resolve_dns = bool(not self._policy.proxy)
            validated = validate_public_url(newurl, resolve_dns=resolve_dns)
            if validated.addresses:
                self._pinned_targets[(validated.host, validated.port)] = validated.addresses

        method = req.get_method().upper()
        if (
            self._policy.reject_post_body_drop_redirect
            and method == "POST"
            and code in (301, 302, 303)
        ):
            raise NetError(
                f"refusing HTTP {code} redirect that would drop POST body",
                code="redirect_method_change",
                status_code=code,
            )

        newurl_clean = newurl.replace(" ", "%20")
        new_req: urllib.request.Request | None
        if code in (307, 308):
            new_headers = dict(req.headers)
            new_req = urllib.request.Request(
                newurl_clean,
                data=req.data,
                headers=new_headers,
                origin_req_host=req.origin_req_host,
                unverifiable=True,
                method=method,
            )
        else:
            new_req = super().redirect_request(req, fp, code, msg, headers, newurl_clean)
            if new_req is None:
                return None

        if self._policy.strip_auth_on_cross_origin and old_origin != new_origin:
            _strip_headers_case_insensitive(new_req.headers, _CROSS_ORIGIN_STRIP_HEADERS)
            _strip_headers_case_insensitive(new_req.unredirected_hdrs, _CROSS_ORIGIN_STRIP_HEADERS)

        return new_req


def _build_opener(
    policy: HttpPolicy,
    *,
    pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
    deadline: float | None = None,
) -> urllib.request.OpenerDirector:
    proxy = (policy.proxy or "").strip() or None
    use_pinning = (not policy.allow_private) and policy.pin_dns and (proxy is None)
    ssl_ctx = _get_default_ssl_context()

    handlers: list[Any] = [
        _SafeRedirectHandler(policy=policy, pinned_targets=pinned_targets, deadline=deadline)
    ]

    if proxy and not policy.allow_private:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))

    if use_pinning:
        handlers.append(_PinnedHTTPHandler(pinned_targets, deadline=deadline))
        handlers.append(_PinnedHTTPSHandler(pinned_targets, context=ssl_ctx, deadline=deadline))
    else:
        handlers.append(urllib.request.HTTPSHandler(context=ssl_ctx))

    if policy.use_ephemeral_cookies:
        handlers.append(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    return urllib.request.build_opener(*handlers)


_DEFAULT_BUILD_OPENER = _build_opener

_PoolKey = tuple[str, str, int, str | None, bool]


def _close_connection_quietly(conn: http.client.HTTPConnection) -> None:
    try:
        conn.close()
    except Exception:
        pass


@dataclass
class _IdleConnection:
    conn: http.client.HTTPConnection
    stored_at: float


class _KeepAlivePool:
    """Bounded, thread-safe keep-alive pool for stdlib http.client connections."""

    def __init__(
        self,
        *,
        max_per_key: int = _POOL_MAX_PER_KEY,
        max_total: int = _POOL_MAX_TOTAL,
        idle_ttl: float = _POOL_IDLE_TTL_SECONDS,
    ) -> None:
        self._max_per_key = max(1, int(max_per_key))
        self._max_total = max(1, int(max_total))
        self._idle_ttl = max(0.1, float(idle_ttl))
        self._lock = threading.Lock()
        self._pools: dict[_PoolKey, list[_IdleConnection]] = {}
        self._total = 0

    def _evict_expired_locked(self, now: float) -> list[http.client.HTTPConnection]:
        to_close: list[http.client.HTTPConnection] = []
        cutoff = now - self._idle_ttl
        empty_keys: list[_PoolKey] = []
        for key, entries in self._pools.items():
            alive: list[_IdleConnection] = []
            for entry in entries:
                if entry.stored_at < cutoff or entry.conn.sock is None:
                    to_close.append(entry.conn)
                    self._total -= 1
                else:
                    alive.append(entry)
            if alive:
                self._pools[key] = alive
            else:
                empty_keys.append(key)
        for key in empty_keys:
            self._pools.pop(key, None)
        return to_close

    def _evict_oldest_locked(self) -> http.client.HTTPConnection | None:
        oldest_key: _PoolKey | None = None
        oldest_time = float("inf")
        for key, entries in self._pools.items():
            if entries and entries[0].stored_at < oldest_time:
                oldest_time = entries[0].stored_at
                oldest_key = key
        if oldest_key is None:
            return None
        entries = self._pools[oldest_key]
        evicted = entries.pop(0)
        self._total -= 1
        if not entries:
            self._pools.pop(oldest_key, None)
        return evicted.conn

    def acquire(self, keys: list[_PoolKey]) -> tuple[http.client.HTTPConnection, _PoolKey] | None:
        now = time.monotonic()
        to_close: list[http.client.HTTPConnection] = []
        found: tuple[http.client.HTTPConnection, _PoolKey] | None = None
        with self._lock:
            to_close.extend(self._evict_expired_locked(now))
            for key in keys:
                entries = self._pools.get(key)
                while entries:
                    entry = entries.pop()
                    self._total -= 1
                    if not entries:
                        self._pools.pop(key, None)
                    if entry.conn.sock is not None:
                        found = (entry.conn, key)
                        break
                    to_close.append(entry.conn)
                if found is not None:
                    break
        for conn in to_close:
            _close_connection_quietly(conn)
        return found

    def release(self, key: _PoolKey, conn: http.client.HTTPConnection) -> None:
        if conn.sock is None:
            _close_connection_quietly(conn)
            return
        now = time.monotonic()
        to_close: list[http.client.HTTPConnection] = []
        with self._lock:
            to_close.extend(self._evict_expired_locked(now))
            entries = self._pools.setdefault(key, [])
            if len(entries) >= self._max_per_key:
                evicted = entries.pop(0)
                self._total -= 1
                to_close.append(evicted.conn)
            while self._total >= self._max_total:
                evicted_conn = self._evict_oldest_locked()
                if evicted_conn is None:
                    break
                to_close.append(evicted_conn)
            entries = self._pools.setdefault(key, [])
            entries.append(_IdleConnection(conn=conn, stored_at=now))
            self._total += 1
        for stale in to_close:
            _close_connection_quietly(stale)

    def clear(self) -> None:
        to_close: list[http.client.HTTPConnection] = []
        with self._lock:
            for entries in self._pools.values():
                for entry in entries:
                    to_close.append(entry.conn)
            self._pools.clear()
            self._total = 0
        for conn in to_close:
            _close_connection_quietly(conn)


_CONNECTION_POOL = _KeepAlivePool()


def clear_connection_pool() -> None:
    """Close and remove all idle keep-alive connections from the shared pool."""
    _CONNECTION_POOL.clear()


atexit.register(clear_connection_pool)


class _PooledHTTPResponse:
    """Context manager wrapping an http.client.HTTPResponse for safe keep-alive reuse."""

    def __init__(
        self,
        resp: http.client.HTTPResponse,
        conn: http.client.HTTPConnection,
        pool: _KeepAlivePool,
        pool_key: _PoolKey,
        url: str,
    ) -> None:
        self._resp = resp
        self._conn = conn
        self._pool = pool
        self._pool_key = pool_key
        self.url = url
        self.status = int(resp.status)
        self.code = self.status
        self.reason = resp.reason
        self.headers = resp.msg
        self.msg = resp.msg
        self._closed = False
        self._discard = False

    def geturl(self) -> str:
        return self.url

    def info(self) -> Any:
        return self.headers

    def getcode(self) -> int:
        return self.status

    @property
    def fp(self) -> Any:
        return self._resp.fp

    def settimeout(self, timeout: float | None) -> None:
        sock = getattr(self._conn, "sock", None)
        if sock is not None:
            sock.settimeout(timeout)

    def read(self, amt: int | None = None) -> bytes:
        try:
            return self._resp.read(amt)
        except BaseException:
            self._discard = True
            raise

    def read1(self, n: int = -1) -> bytes:
        try:
            return self._resp.read1(n)
        except BaseException:
            self._discard = True
            raise

    def readline(self, limit: int = -1) -> bytes:
        try:
            return self._resp.readline(limit)
        except BaseException:
            self._discard = True
            raise

    def __iter__(self) -> _PooledHTTPResponse:
        return self

    def __next__(self) -> bytes:
        line = self.readline()
        if not line:
            raise StopIteration
        return line

    def _can_reuse(self) -> bool:
        if self._discard:
            return False
        if self._conn.sock is None:
            return False
        if self._resp.will_close:
            return False
        conn_hdr = (self._resp.getheader("Connection") or "").lower()
        if "close" in conn_hdr:
            return False
        return bool(self._resp.isclosed())

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        reusable = self._can_reuse()
        try:
            self._resp.close()
        except Exception:
            reusable = False
        if reusable and self._conn.sock is not None:
            self._pool.release(self._pool_key, self._conn)
        else:
            _close_connection_quietly(self._conn)

    def __enter__(self) -> _PooledHTTPResponse:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is not None:
            self._discard = True
        self.close()


_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_STALE_SOCKET_ERRORS = (
    http.client.RemoteDisconnected,
    http.client.BadStatusLine,
    http.client.ImproperConnectionState,
    ConnectionAbortedError,
    ConnectionResetError,
    BrokenPipeError,
)
_BODY_DROP_STRIP_HEADERS = frozenset({"content-length", "content-type"})


def _parse_direct_target(url: str) -> tuple[str, str, int, str]:
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError as exc:
        raise NetError(f"not a usable URL: {url!r}", code="invalid_url") from exc
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        raise NetError(f"not a usable URL: {url!r}", code="invalid_url")
    try:
        explicit_port = parsed.port
    except ValueError as exc:
        raise NetError(f"not a usable URL: {url!r}", code="invalid_url") from exc
    port = explicit_port if explicit_port is not None else (443 if scheme == "https" else 80)
    if not (1 <= port <= 65535):
        raise NetError(f"not a usable URL: {url!r}", code="invalid_url")
    host = parsed.hostname.strip().lower().rstrip(".")
    if not host:
        raise NetError(f"not a usable URL: {url!r}", code="invalid_url")
    target = parsed.path or "/"
    if parsed.params:
        target = f"{target};{parsed.params}"
    if parsed.query:
        target = f"{target}?{parsed.query}"
    return scheme, host, port, target


def _create_direct_connection(
    scheme: str,
    host: str,
    port: int,
    *,
    use_pinning: bool,
    pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
    timeout: float | None,
    deadline: float | None,
) -> http.client.HTTPConnection:
    if use_pinning:
        if scheme == "https":
            return _PinnedHTTPSConnection(
                host,
                port=port,
                timeout=timeout,
                context=_get_default_ssl_context(),
                pinned_targets=pinned_targets,
                deadline=deadline,
            )
        return _PinnedHTTPConnection(
            host,
            port=port,
            timeout=timeout,
            pinned_targets=pinned_targets,
            deadline=deadline,
        )
    if scheme == "https":
        return http.client.HTTPSConnection(
            host,
            port=port,
            timeout=timeout,
            context=_get_default_ssl_context(),
        )
    return http.client.HTTPConnection(host, port=port, timeout=timeout)


def _send_pooled_hop(
    scheme: str,
    host: str,
    port: int,
    target: str,
    *,
    method: str,
    body: Any,
    headers: dict[str, str],
    policy: HttpPolicy,
    pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
    timeout: float | None,
    deadline: float | None,
) -> tuple[http.client.HTTPResponse, http.client.HTTPConnection, _PoolKey]:
    use_pinning = (not policy.allow_private) and policy.pin_dns
    candidate_keys: list[_PoolKey] = []
    if use_pinning:
        addresses = pinned_targets.get((host, port))
        if not addresses:
            raise NetError(f"refusing unvalidated connection target {host!r}", code="ssrf_blocked")
        for _, sockaddr in addresses:
            candidate_keys.append((scheme, host, port, str(sockaddr[0]), policy.allow_private))
    else:
        candidate_keys.append((scheme, host, port, None, policy.allow_private))

    acquired = _CONNECTION_POOL.acquire(candidate_keys)
    reused = acquired is not None
    if acquired is not None:
        conn, pool_key = acquired
    else:
        eff_timeout = _remaining_timeout(timeout, deadline)
        conn = _create_direct_connection(
            scheme,
            host,
            port,
            use_pinning=use_pinning,
            pinned_targets=pinned_targets,
            timeout=eff_timeout,
            deadline=deadline,
        )
        pool_key = candidate_keys[0]

    for attempt_idx in range(2):
        eff_timeout = _remaining_timeout(timeout, deadline)
        conn.timeout = eff_timeout
        if hasattr(conn, "_deadline"):
            conn._deadline = deadline
        if conn.sock is not None:
            try:
                conn.sock.settimeout(eff_timeout)
            except OSError:
                _close_connection_quietly(conn)
                if not reused or attempt_idx > 0:
                    raise
                reused = False
                conn = _create_direct_connection(
                    scheme,
                    host,
                    port,
                    use_pinning=use_pinning,
                    pinned_targets=pinned_targets,
                    timeout=eff_timeout,
                    deadline=deadline,
                )
        try:
            conn.request(method, target, body=body, headers=headers)
            raw_resp = conn.getresponse()
            if use_pinning:
                actual_ip = getattr(conn, "_pinned_ip", None)
                if actual_ip is not None:
                    pool_key = (scheme, host, port, actual_ip, policy.allow_private)
            return raw_resp, conn, pool_key
        except _STALE_SOCKET_ERRORS:
            _close_connection_quietly(conn)
            if not reused or attempt_idx > 0:
                raise
            reused = False
            eff_timeout = _remaining_timeout(timeout, deadline)
            conn = _create_direct_connection(
                scheme,
                host,
                port,
                use_pinning=use_pinning,
                pinned_targets=pinned_targets,
                timeout=eff_timeout,
                deadline=deadline,
            )
        except BaseException:
            _close_connection_quietly(conn)
            raise

    raise NetError(f"could not connect to {host!r}", code="network", retryable=True)


def _open_pooled_stream(
    request: urllib.request.Request,
    *,
    policy: HttpPolicy,
    pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
    timeout: float,
    deadline: float | None,
) -> _PooledHTTPResponse:
    cookiejar = http.cookiejar.CookieJar() if policy.use_ephemeral_cookies else None
    visited: dict[str, int] = {}
    max_repeats = 4
    current_req = request
    hop_count = 0

    while True:
        if cookiejar is not None:
            cookiejar.add_cookie_header(current_req)

        current_url = current_req.full_url
        scheme, host, port, target = _parse_direct_target(current_url)
        method = current_req.get_method().upper()
        body = current_req.data
        send_headers = dict(current_req.headers)
        for key, value in current_req.unredirected_hdrs.items():
            send_headers[key] = value

        raw_resp, conn, pool_key = _send_pooled_hop(
            scheme,
            host,
            port,
            target,
            method=method,
            body=body,
            headers=send_headers,
            policy=policy,
            pinned_targets=pinned_targets,
            timeout=timeout,
            deadline=deadline,
        )
        pooled_resp = _PooledHTTPResponse(raw_resp, conn, _CONNECTION_POOL, pool_key, current_url)

        if cookiejar is not None:
            cookiejar.extract_cookies(raw_resp, current_req)

        status = pooled_resp.status
        location = raw_resp.getheader("location") or raw_resp.getheader("uri")
        if status in _REDIRECT_STATUSES and location is not None:
            try:
                if any(ch in location for ch in ("\r", "\n")):
                    raise NetError(f"invalid redirect location: {location!r}", code="invalid_url")
                try:
                    urlparts = urllib.parse.urlparse(location)
                    if urlparts.scheme.lower() not in ("http", "https", ""):
                        raise NetError(
                            f"refusing redirect to unsupported scheme: {location!r}",
                            code="invalid_url",
                        )
                    if not urlparts.path and urlparts.netloc:
                        urlparts = urlparts._replace(path="/")
                    normalized = urllib.parse.urlunparse(urlparts)
                    normalized = urllib.parse.quote(
                        normalized,
                        encoding="utf-8",
                        safe=":/?#[]@!$&'()*+,;=%-._~",
                    )
                    newurl = urllib.parse.urljoin(current_url, normalized)
                except NetError:
                    raise
                except (ValueError, UnicodeError) as exc:
                    raise NetError(f"invalid redirect location: {location!r}", code="invalid_url") from exc

                old_origin = _url_origin(current_url)
                new_origin = _url_origin(newurl)
                if (
                    not policy.allow_https_downgrade
                    and old_origin[0] == "https"
                    and new_origin[0] == "http"
                ):
                    raise NetError(
                        "refusing HTTPS to HTTP downgrade redirect",
                        code="https_downgrade",
                        status_code=status,
                    )

                if not policy.allow_private:
                    validated = validate_public_url(newurl, resolve_dns=True)
                    if validated.addresses:
                        pinned_targets[(validated.host, validated.port)] = validated.addresses

                if (
                    policy.reject_post_body_drop_redirect
                    and method == "POST"
                    and status in (301, 302, 303)
                ):
                    raise NetError(
                        f"refusing HTTP {status} redirect that would drop POST body",
                        code="redirect_method_change",
                        status_code=status,
                    )

                hop_count += 1
                if hop_count > policy.max_redirects:
                    raise NetError(
                        f"too many redirects (limit {policy.max_redirects})",
                        code="too_many_redirects",
                        status_code=status,
                    )

                visited[newurl] = visited.get(newurl, 0) + 1
                if visited[newurl] >= max_repeats:
                    raise NetError(
                        "redirect loop detected",
                        code="too_many_redirects",
                        status_code=status,
                    )

                newurl_clean = newurl.replace(" ", "%20")
                if status in (307, 308):
                    next_method = method
                    next_data = current_req.data
                    next_headers = dict(current_req.headers)
                else:
                    next_method = "HEAD" if method == "HEAD" else "GET"
                    next_data = None
                    next_headers = {
                        k: v
                        for k, v in current_req.headers.items()
                        if k.lower() not in _BODY_DROP_STRIP_HEADERS
                    }

                new_req = urllib.request.Request(
                    newurl_clean,
                    data=next_data,
                    headers=next_headers,
                    origin_req_host=current_req.origin_req_host,
                    unverifiable=True,
                    method=next_method,
                )
                if policy.strip_auth_on_cross_origin and old_origin != new_origin:
                    _strip_headers_case_insensitive(new_req.headers, _CROSS_ORIGIN_STRIP_HEADERS)
                    _strip_headers_case_insensitive(new_req.unredirected_hdrs, _CROSS_ORIGIN_STRIP_HEADERS)
            except BaseException:
                pooled_resp._discard = True
                pooled_resp.close()
                raise

            # Close without draining an arbitrarily large redirect response body.
            # If the redirect response has an explicit zero-length body, finish reading
            # 0 bytes so the idle socket can still be reused.
            if raw_resp.length == 0 and not raw_resp.chunked and not raw_resp.will_close:
                try:
                    pooled_resp.read()
                except Exception:
                    pooled_resp._discard = True
            else:
                pooled_resp._discard = True
            pooled_resp.close()

            _remaining_timeout(timeout, deadline)
            current_req = new_req
            continue

        if status < 200 or status >= 300:
            raise urllib.error.HTTPError(
                current_url,
                status,
                pooled_resp.reason,
                pooled_resp.headers,
                cast(IO[bytes], pooled_resp),
            )

        return pooled_resp


def _set_stream_timeout(stream: Any, timeout: float) -> None:
    """Tighten the underlying socket timeout on an HTTP response stream when reachable."""
    cur = stream
    for _ in range(4):
        if cur is None:
            break
        setter = getattr(cur, "settimeout", None)
        if callable(setter):
            try:
                setter(timeout)
            except OSError:
                pass
            return
        raw = getattr(cur, "raw", None)
        if raw is not None:
            sock = getattr(raw, "_sock", None)
            if sock is not None and callable(getattr(sock, "settimeout", None)):
                try:
                    sock.settimeout(timeout)
                except OSError:
                    pass
                return
        sock = getattr(cur, "_sock", None)
        if sock is not None and callable(getattr(sock, "settimeout", None)):
            try:
                sock.settimeout(timeout)
            except OSError:
                pass
            return
        nxt = getattr(cur, "fp", None)
        if nxt is cur:
            break
        cur = nxt


def read_bounded(
    stream: Any,
    limit: int,
    *,
    cancel_check: Callable[[], None] | None = None,
    deadline: float | None = None,
) -> bytes:
    chunks: list[bytes] = []
    total = 0
    read_fn = getattr(stream, "read1", None)
    if not callable(read_fn):
        read_fn = stream.read
    while True:
        if cancel_check is not None:
            cancel_check()
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise NetError("request timed out", code="timeout", retryable=True)
            _set_stream_timeout(stream, remaining)
        chunk = read_fn(_READ_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise NetError("the page is too large to import", code="too_large")
        chunks.append(chunk)
    return b"".join(chunks)


def _check_cancel_and_deadline(
    cancel_check: Callable[[], None] | None,
    deadline: float | None,
) -> None:
    if cancel_check is not None:
        cancel_check()
    if deadline is not None and deadline - time.monotonic() <= 0:
        raise NetError("request timed out", code="timeout", retryable=True)


def _decompress_zlib_bounded(
    raw: bytes,
    limit: int,
    wbits: int,
    *,
    cancel_check: Callable[[], None] | None = None,
    deadline: float | None = None,
) -> bytes:
    decomp = zlib.decompressobj(wbits)
    out_parts: list[bytes] = []
    total = 0
    offset = 0
    view = memoryview(raw)
    while offset < len(view):
        _check_cancel_and_deadline(cancel_check, deadline)
        piece = view[offset : offset + _READ_CHUNK_BYTES]
        offset += len(piece)
        chunk = decomp.decompress(piece, limit - total + 1)
        total += len(chunk)
        if total > limit:
            raise NetError("the page is too large to import", code="too_large")
        if chunk:
            out_parts.append(chunk)
        while decomp.unconsumed_tail:
            _check_cancel_and_deadline(cancel_check, deadline)
            chunk = decomp.decompress(decomp.unconsumed_tail, limit - total + 1)
            total += len(chunk)
            if total > limit:
                raise NetError("the page is too large to import", code="too_large")
            if chunk:
                out_parts.append(chunk)
    _check_cancel_and_deadline(cancel_check, deadline)
    tail = decomp.flush()
    total += len(tail)
    if total > limit:
        raise NetError("the page is too large to import", code="too_large")
    if tail:
        out_parts.append(tail)
    if not decomp.eof:
        raise zlib.error("truncated deflate stream")
    return b"".join(out_parts)


def _read_bounded_preserving_cancel(
    stream: Any,
    limit: int,
    *,
    cancel_check: Callable[[], None] | None,
    deadline: float | None,
) -> bytes:
    cancel_exc: list[BaseException] = []

    def wrapped_cancel() -> None:
        if cancel_check is None:
            return
        try:
            cancel_check()
        except BaseException as exc:
            cancel_exc.append(exc)
            raise

    try:
        return read_bounded(
            stream,
            limit,
            cancel_check=wrapped_cancel if cancel_check is not None else None,
            deadline=deadline,
        )
    except NetError:
        raise
    except Exception as exc:
        if cancel_exc and exc is cancel_exc[0]:
            raise
        raise NetError("could not decode compressed response", code="decode_error") from exc


def _decompress_single(
    raw: bytes,
    token: str,
    limit: int,
    *,
    cancel_check: Callable[[], None] | None = None,
    deadline: float | None = None,
) -> bytes:
    _check_cancel_and_deadline(cancel_check, deadline)
    if token in ("", "identity"):
        return raw

    if token in ("gzip", "x-gzip"):
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
                return read_bounded(gz, limit, cancel_check=cancel_check, deadline=deadline)
        except NetError:
            raise
        except (gzip.BadGzipFile, EOFError, OSError, zlib.error) as exc:
            raise NetError("could not decode compressed response", code="decode_error") from exc

    if token == "deflate":
        last_err: Exception | None = None
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                return _decompress_zlib_bounded(
                    raw,
                    limit,
                    wbits,
                    cancel_check=cancel_check,
                    deadline=deadline,
                )
            except NetError:
                raise
            except zlib.error as exc:
                last_err = exc
                continue
        raise NetError("could not decode compressed response", code="decode_error") from last_err

    if token == "br":
        if _brotli is None:
            raise NetError("unsupported Content-Encoding: br", code="decode_error")
        try:
            decomp = _brotli.Decompressor()
        except Exception as exc:
            raise NetError("could not decode compressed response", code="decode_error") from exc
        out_parts: list[bytes] = []
        total = 0
        for offset in range(0, len(raw), _READ_CHUNK_BYTES):
            _check_cancel_and_deadline(cancel_check, deadline)
            try:
                chunk = decomp.process(
                    raw[offset : offset + _READ_CHUNK_BYTES],
                    output_buffer_limit=limit - total + 1,
                )
            except NetError:
                raise
            except Exception as exc:
                raise NetError("could not decode compressed response", code="decode_error") from exc
            total += len(chunk)
            if total > limit:
                raise NetError("the page is too large to import", code="too_large")
            if chunk:
                out_parts.append(chunk)
        if not decomp.is_finished():
            raise NetError("could not decode compressed response", code="decode_error")
        return b"".join(out_parts)

    if token == "zstd":
        if _stdlib_zstd is not None:
            try:
                with _stdlib_zstd.open(io.BytesIO(raw), "rb") as zs:
                    return _read_bounded_preserving_cancel(
                        zs,
                        limit,
                        cancel_check=cancel_check,
                        deadline=deadline,
                    )
            except NetError:
                raise
            except Exception as exc:
                if cancel_check is not None:
                    cancel_check()
                raise NetError("could not decode compressed response", code="decode_error") from exc
        if _zstandard is not None:
            try:
                dctx = _zstandard.ZstdDecompressor()
                with dctx.stream_reader(io.BytesIO(raw)) as reader:
                    return _read_bounded_preserving_cancel(
                        reader,
                        limit,
                        cancel_check=cancel_check,
                        deadline=deadline,
                    )
            except NetError:
                raise
            except Exception as exc:
                if cancel_check is not None:
                    cancel_check()
                raise NetError("could not decode compressed response", code="decode_error") from exc
        raise NetError("unsupported Content-Encoding: zstd", code="decode_error")

    raise NetError(f"unsupported Content-Encoding: {token}", code="decode_error")


def decompress_bounded(
    raw: bytes,
    encoding: str,
    limit: int,
    *,
    max_layers: int = _DEFAULT_MAX_CONTENT_ENCODING_LAYERS,
    cancel_check: Callable[[], None] | None = None,
    deadline: float | None = None,
) -> bytes:
    """Decode comma-separated Content-Encoding tokens in reverse application order."""
    _check_cancel_and_deadline(cancel_check, deadline)
    raw_encoding = encoding or ""
    if not raw_encoding.strip():
        return raw

    layer_limit = max(0, int(max_layers))
    max_total_tokens = max(layer_limit * 2, 8)
    if raw_encoding.count(",") >= max_total_tokens:
        raise NetError("too many Content-Encoding layers", code="decode_error")

    tokens = [tok.strip().lower() for tok in raw_encoding.split(",") if tok.strip()]
    if not tokens:
        return raw

    non_identity_count = sum(1 for tok in tokens if tok != "identity")
    if non_identity_count > layer_limit or len(tokens) > max_total_tokens:
        raise NetError("too many Content-Encoding layers", code="decode_error")

    data = raw
    for token in reversed(tokens):
        _check_cancel_and_deadline(cancel_check, deadline)
        data = _decompress_single(
            data,
            token,
            limit,
            cancel_check=cancel_check,
            deadline=deadline,
        )
    return data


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


def _wait_retry(
    delay: float,
    *,
    cancel_check: Callable[[], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> None:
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


def open_http_stream(
    request: urllib.request.Request,
    *,
    policy: HttpPolicy,
    timeout: float,
) -> AbstractContextManager[Any]:
    """Open a streaming HTTP response enforcing proxy, redirect, and auth policies."""
    pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]] = {}
    proxy = (policy.proxy or "").strip() or None
    if not policy.allow_private:
        validated = validate_public_url(
            request.full_url,
            resolve_dns=bool(proxy is None),
        )
        if validated.addresses:
            pinned_targets[(validated.host, validated.port)] = validated.addresses

    if proxy is None and _build_opener is _DEFAULT_BUILD_OPENER:
        return _open_pooled_stream(
            request,
            policy=policy,
            pinned_targets=pinned_targets,
            timeout=timeout,
            deadline=None,
        )

    opener = _build_opener(policy, pinned_targets=pinned_targets, deadline=None)
    try:
        return opener.open(request, timeout=timeout)
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, NetError):
            raise exc.reason from None
        raise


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

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise NetError("request timed out", code="timeout", retryable=True)

        pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]] = {}
        try:
            if not policy.allow_private:
                validated = validate_public_url(url, resolve_dns=bool(proxy is None))
                if validated.addresses:
                    pinned_targets[(validated.host, validated.port)] = validated.addresses
        except NetError as exc:
            if exc.retryable and attempt < max_attempts:
                delay = _backoff_delay(attempt, None, deadline)
                if delay is not None:
                    _wait_retry(delay, cancel_check=cancel_check, cancel_event=cancel_event)
                    continue
            raise

        attempt_timeout = min(float(policy.per_attempt_timeout), max(0.05, deadline - time.monotonic()))
        request = urllib.request.Request(url, data=body, headers=req_headers, method=method_upper)

        try:
            if proxy is None and _build_opener is _DEFAULT_BUILD_OPENER:
                stream_ctx: AbstractContextManager[Any] = _open_pooled_stream(
                    request,
                    policy=policy,
                    pinned_targets=pinned_targets,
                    timeout=attempt_timeout,
                    deadline=deadline,
                )
            else:
                opener = _build_opener(policy, pinned_targets=pinned_targets, deadline=deadline)
                stream_ctx = opener.open(request, timeout=attempt_timeout)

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
                decoded_bytes = decompress_bounded(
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

        except urllib.error.HTTPError as exc:
            err_headers = _extract_headers(getattr(exc, "headers", None))
            err_url = exc.geturl() or url
            err_body = _read_error_snippet(exc)
            is_retryable = exc.code in policy.retry_statuses
            if is_retryable and attempt < max_attempts:
                delay = _backoff_delay(attempt, err_headers.get("retry-after"), deadline)
                if delay is not None:
                    _wait_retry(delay, cancel_check=cancel_check, cancel_event=cancel_event)
                    continue
            raise NetError(
                f"the site returned HTTP {exc.code}",
                code="http_error",
                status_code=exc.code,
                retryable=is_retryable,
                headers=err_headers,
                body=err_body,
                url=err_url,
            ) from None

        except NetError as exc:
            if exc.retryable and attempt < max_attempts:
                delay = _backoff_delay(attempt, None, deadline)
                if delay is not None:
                    _wait_retry(delay, cancel_check=cancel_check, cancel_event=cancel_event)
                    continue
            raise

        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException, OSError) as exc:
            if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, NetError):
                inner = exc.reason
                if inner.retryable and attempt < max_attempts:
                    delay = _backoff_delay(attempt, None, deadline)
                    if delay is not None:
                        _wait_retry(delay, cancel_check=cancel_check, cancel_event=cancel_event)
                        continue
                raise inner from None

            if isinstance(exc, ssl.SSLCertVerificationError) or (
                isinstance(exc, urllib.error.URLError)
                and isinstance(exc.reason, ssl.SSLCertVerificationError)
            ):
                reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
                raise NetError(
                    f"TLS certificate verification failed: {reason}",
                    code="tls_error",
                    retryable=False,
                ) from None

            if attempt < max_attempts:
                delay = _backoff_delay(attempt, None, deadline)
                if delay is not None:
                    _wait_retry(delay, cancel_check=cancel_check, cancel_event=cancel_event)
                    continue

            if _is_timeout_exception(exc):
                raise NetError("request timed out", code="timeout", retryable=True) from None
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            raise NetError(f"could not reach the site: {reason}", code="network", retryable=True) from None

    raise NetError("request failed after maximum attempts", code="network", retryable=True)

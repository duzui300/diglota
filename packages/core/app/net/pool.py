"""Keep-alive connection pooling and direct pooled HTTP(S) stream execution."""

from __future__ import annotations

import atexit
import http.client
import http.cookiejar
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import IO, Any, cast

from .policy import (
    _POOL_IDLE_TTL_SECONDS,
    _POOL_MAX_PER_KEY,
    _POOL_MAX_TOTAL,
    _REDIRECT_STATUSES,
    HttpPolicy,
    NetError,
    PinnedTargets,
    _get_default_ssl_context,
    _PoolKey,
    _remaining_timeout,
)
from .redirect import build_redirect_request, validate_redirect
from .security import (
    _parse_direct_target,
    _PinnedHTTPConnection,
    _PinnedHTTPSConnection,
)

_STALE_SOCKET_ERRORS = (
    http.client.RemoteDisconnected,
    http.client.BadStatusLine,
    http.client.ImproperConnectionState,
    ConnectionAbortedError,
    ConnectionResetError,
    BrokenPipeError,
)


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
        if self._discard or self._conn.sock is None or self._resp.will_close:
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


def _create_direct_connection(
    scheme: str,
    host: str,
    port: int,
    *,
    use_pinning: bool,
    pinned_targets: PinnedTargets,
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


def _candidate_pool_keys(
    scheme: str,
    host: str,
    port: int,
    *,
    use_pinning: bool,
    policy: HttpPolicy,
    pinned_targets: PinnedTargets,
) -> list[_PoolKey]:
    if not use_pinning:
        return [(scheme, host, port, None, policy.allow_private)]
    addresses = pinned_targets.get((host, port))
    if not addresses:
        raise NetError(f"refusing unvalidated connection target {host!r}", code="ssrf_blocked")
    return [(scheme, host, port, str(sockaddr[0]), policy.allow_private) for _, sockaddr in addresses]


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
    pinned_targets: PinnedTargets,
    timeout: float | None,
    deadline: float | None,
) -> tuple[http.client.HTTPResponse, http.client.HTTPConnection, _PoolKey]:
    use_pinning = (not policy.allow_private) and policy.pin_dns
    candidate_keys = _candidate_pool_keys(
        scheme, host, port, use_pinning=use_pinning, policy=policy, pinned_targets=pinned_targets
    )
    acquired = _CONNECTION_POOL.acquire(candidate_keys)
    reused = acquired is not None
    if acquired is not None:
        conn, pool_key = acquired
    else:
        conn = _create_direct_connection(
            scheme, host, port, use_pinning=use_pinning, pinned_targets=pinned_targets,
            timeout=_remaining_timeout(timeout, deadline), deadline=deadline,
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
                    scheme, host, port, use_pinning=use_pinning, pinned_targets=pinned_targets,
                    timeout=eff_timeout, deadline=deadline,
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
            conn = _create_direct_connection(
                scheme, host, port, use_pinning=use_pinning, pinned_targets=pinned_targets,
                timeout=_remaining_timeout(timeout, deadline), deadline=deadline,
            )
        except BaseException:
            _close_connection_quietly(conn)
            raise

    raise NetError(f"could not connect to {host!r}", code="network", retryable=True)


def _close_redirect_response(pooled_resp: _PooledHTTPResponse, raw_resp: http.client.HTTPResponse) -> None:
    """Close a redirect response without draining large bodies, preserving zero-length reuse."""
    if raw_resp.length == 0 and not raw_resp.chunked and not raw_resp.will_close:
        try:
            pooled_resp.read()
        except Exception:
            pooled_resp._discard = True
    else:
        pooled_resp._discard = True
    pooled_resp.close()


def _open_pooled_stream(
    request: urllib.request.Request,
    *,
    policy: HttpPolicy,
    pinned_targets: PinnedTargets,
    timeout: float,
    deadline: float | None,
) -> _PooledHTTPResponse:
    cookiejar = http.cookiejar.CookieJar() if policy.use_ephemeral_cookies else None
    visited: dict[str, int] = {}
    current_req = request
    hop_count = 0

    while True:
        if cookiejar is not None:
            cookiejar.add_cookie_header(current_req)

        current_url = current_req.full_url
        scheme, host, port, target = _parse_direct_target(current_url)
        method = current_req.get_method().upper()
        send_headers = {**current_req.headers, **current_req.unredirected_hdrs}

        raw_resp, conn, pool_key = _send_pooled_hop(
            scheme, host, port, target,
            method=method, body=current_req.data, headers=send_headers,
            policy=policy, pinned_targets=pinned_targets, timeout=timeout, deadline=deadline,
        )
        pooled_resp = _PooledHTTPResponse(raw_resp, conn, _CONNECTION_POOL, pool_key, current_url)

        if cookiejar is not None:
            cookiejar.extract_cookies(raw_resp, current_req)

        status = pooled_resp.status
        location = raw_resp.getheader("location") or raw_resp.getheader("uri")
        if status in _REDIRECT_STATUSES and location is not None:
            try:
                decision = validate_redirect(
                    current_url=current_url,
                    location=location,
                    method=method,
                    status_code=status,
                    policy=policy,
                    pinned_targets=pinned_targets,
                    hop_count=hop_count,
                    visited=visited,
                )
                hop_count = decision.hop_count
                new_req = build_redirect_request(current_req, decision, policy=policy)
            except BaseException:
                pooled_resp._discard = True
                pooled_resp.close()
                raise

            _close_redirect_response(pooled_resp, raw_resp)
            _remaining_timeout(timeout, deadline)
            current_req = new_req
            continue

        if status < 200 or status >= 300:
            raise urllib.error.HTTPError(
                current_url, status, pooled_resp.reason, pooled_resp.headers, cast(IO[bytes], pooled_resp)
            )

        return pooled_resp

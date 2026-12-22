"""URL/IP SSRF validation and DNS-pinned HTTP(S) connection handlers."""

from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import urllib.parse
import urllib.request
from typing import Any

from .policy import (
    _GLOBAL_DEFAULT_TIMEOUT,
    NetError,
    PinnedTargets,
    ValidatedUrl,
    _get_default_ssl_context,
    _remaining_timeout,
)

_TUN_FAKE_IP_NETWORKS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("fc00::/18"),
)
_NUMERIC_IPV4_PART_RE = re.compile(r"^(?:0[xX][0-9a-fA-F]+|[0-9]+)$")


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


def _parse_url_host_port(url: str) -> tuple[urllib.parse.ParseResult, str, str, int]:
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
    return parsed, scheme, host, port


def _parse_direct_target(url: str) -> tuple[str, str, int, str]:
    parsed, scheme, host, port = _parse_url_host_port(url)
    target = parsed.path or "/"
    if parsed.params:
        target = f"{target};{parsed.params}"
    if parsed.query:
        target = f"{target}?{parsed.query}"
    return scheme, host, port, target


def _resolve_public_addresses(raw_host: str, port: int) -> tuple[tuple[int, tuple[Any, ...]], ...]:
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
    return tuple(validated)


def validate_public_url(url: str, *, resolve_dns: bool = True) -> ValidatedUrl:
    """Validate that a URL targets a public HTTP(S) host and optionally resolve pinned IPs."""
    parsed, _, raw_host, port = _parse_url_host_port(url)

    if (
        raw_host in ("localhost", "localhost.localdomain")
        or raw_host.endswith(".localhost")
        or raw_host.endswith(".local")
    ):
        raise NetError("refusing to fetch a local or private network address", code="ssrf_blocked")

    # Reject scoped IPv6 literals (e.g. fe80::1%eth0 / %25eth0) even if the base address looks global.
    if "%" in raw_host:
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

    addresses = _resolve_public_addresses(raw_host, port)
    return ValidatedUrl(parsed=parsed, host=raw_host, port=port, addresses=addresses)


def _connect_pinned_with_ip(
    host: str,
    port: int,
    pinned_targets: PinnedTargets,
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
    pinned_targets: PinnedTargets,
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
        pinned_targets: PinnedTargets,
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
        pinned_targets: PinnedTargets,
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
        pinned_targets: PinnedTargets,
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
        pinned_targets: PinnedTargets,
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

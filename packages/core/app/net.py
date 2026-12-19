"""Hardened stdlib HTTP transport shared by web fetching and LLM calls."""

from __future__ import annotations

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
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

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


def _connect_pinned(
    host: str,
    port: int,
    pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
    timeout: float | None,
    deadline: float | None,
) -> socket.socket:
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
            return sock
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


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: Any = socket._GLOBAL_DEFAULT_TIMEOUT,
        *,
        pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
        deadline: float | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(host, port=port, timeout=timeout, **kwargs)
        self._pinned_targets = pinned_targets
        self._deadline = deadline

    def connect(self) -> None:
        timeout = None if self.timeout is socket._GLOBAL_DEFAULT_TIMEOUT else self.timeout
        self.sock = _connect_pinned(self.host, self.port, self._pinned_targets, timeout, self._deadline)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: Any = socket._GLOBAL_DEFAULT_TIMEOUT,
        *,
        context: ssl.SSLContext | None = None,
        pinned_targets: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]],
        deadline: float | None = None,
        **kwargs: Any,
    ) -> None:
        ssl_ctx = context or ssl.create_default_context()
        super().__init__(host, port=port, timeout=timeout, context=ssl_ctx, **kwargs)
        self._pinned_targets = pinned_targets
        self._deadline = deadline

    def connect(self) -> None:
        timeout = None if self.timeout is socket._GLOBAL_DEFAULT_TIMEOUT else self.timeout
        raw_sock = _connect_pinned(self.host, self.port, self._pinned_targets, timeout, self._deadline)
        try:
            eff_timeout = _remaining_timeout(timeout, self._deadline)
            if eff_timeout is not None:
                raw_sock.settimeout(eff_timeout)
            self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)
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
        ctx = context or ssl.create_default_context()
        super().__init__(context=ctx)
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

        return self.do_open(factory, req, context=self._context)


def _strip_headers_case_insensitive(header_dict: dict[str, str], names: frozenset[str]) -> None:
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
        self.max_redirections = max(policy.max_redirects + 2, 10)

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
        setattr(new_req, "_diglota_redirects", hop_count)

        visited = getattr(req, "redirect_dict", None)
        if visited is None:
            visited = {}
        new_req.redirect_dict = visited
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
    ) -> urllib.request.Request:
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

    handlers: list[Any] = [
        _SafeRedirectHandler(policy=policy, pinned_targets=pinned_targets, deadline=deadline)
    ]

    if proxy and not policy.allow_private:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))

    if use_pinning:
        handlers.append(_PinnedHTTPHandler(pinned_targets, deadline=deadline))
        handlers.append(_PinnedHTTPSHandler(pinned_targets, deadline=deadline))

    if policy.use_ephemeral_cookies:
        handlers.append(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    return urllib.request.build_opener(*handlers)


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


def _decompress_zlib_bounded(raw: bytes, limit: int, wbits: int) -> bytes:
    decomp = zlib.decompressobj(wbits)
    out_parts: list[bytes] = []
    total = 0
    offset = 0
    view = memoryview(raw)
    while offset < len(view):
        piece = view[offset : offset + _READ_CHUNK_BYTES]
        offset += len(piece)
        chunk = decomp.decompress(piece, limit - total + 1)
        total += len(chunk)
        if total > limit:
            raise NetError("the page is too large to import", code="too_large")
        if chunk:
            out_parts.append(chunk)
        while decomp.unconsumed_tail:
            chunk = decomp.decompress(decomp.unconsumed_tail, limit - total + 1)
            total += len(chunk)
            if total > limit:
                raise NetError("the page is too large to import", code="too_large")
            if chunk:
                out_parts.append(chunk)
    tail = decomp.flush()
    total += len(tail)
    if total > limit:
        raise NetError("the page is too large to import", code="too_large")
    if tail:
        out_parts.append(tail)
    if not decomp.eof:
        raise zlib.error("truncated deflate stream")
    return b"".join(out_parts)


def _decompress_single(raw: bytes, token: str, limit: int) -> bytes:
    if token in ("", "identity"):
        return raw

    if token in ("gzip", "x-gzip"):
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
                return read_bounded(gz, limit)
        except NetError:
            raise
        except (gzip.BadGzipFile, EOFError, OSError, zlib.error) as exc:
            raise NetError("could not decode compressed response", code="decode_error") from exc

    if token == "deflate":
        last_err: Exception | None = None
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                return _decompress_zlib_bounded(raw, limit, wbits)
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
            out_parts: list[bytes] = []
            total = 0
            for offset in range(0, len(raw), _READ_CHUNK_BYTES):
                chunk = decomp.process(raw[offset : offset + _READ_CHUNK_BYTES], output_buffer_limit=limit - total + 1)
                total += len(chunk)
                if total > limit:
                    raise NetError("the page is too large to import", code="too_large")
                if chunk:
                    out_parts.append(chunk)
            if not decomp.is_finished():
                raise NetError("could not decode compressed response", code="decode_error")
            return b"".join(out_parts)
        except NetError:
            raise
        except Exception as exc:
            raise NetError("could not decode compressed response", code="decode_error") from exc

    if token == "zstd":
        if _stdlib_zstd is not None:
            try:
                with _stdlib_zstd.open(io.BytesIO(raw), "rb") as zs:
                    return read_bounded(zs, limit)
            except NetError:
                raise
            except Exception as exc:
                raise NetError("could not decode compressed response", code="decode_error") from exc
        if _zstandard is not None:
            try:
                dctx = _zstandard.ZstdDecompressor()
                with dctx.stream_reader(io.BytesIO(raw)) as reader:
                    return read_bounded(reader, limit)
            except NetError:
                raise
            except Exception as exc:
                raise NetError("could not decode compressed response", code="decode_error") from exc
        raise NetError("unsupported Content-Encoding: zstd", code="decode_error")

    raise NetError(f"unsupported Content-Encoding: {token}", code="decode_error")


def decompress_bounded(raw: bytes, encoding: str, limit: int) -> bytes:
    """Decode comma-separated Content-Encoding tokens in reverse application order."""
    tokens = [tok.strip().lower() for tok in (encoding or "").split(",") if tok.strip()]
    if not tokens:
        return raw
    data = raw
    for token in reversed(tokens):
        data = _decompress_single(data, token, limit)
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
            target_dt = target_dt.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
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
        opener = _build_opener(policy, pinned_targets=pinned_targets, deadline=deadline)
        request = urllib.request.Request(url, data=body, headers=req_headers, method=method_upper)

        try:
            with opener.open(request, timeout=attempt_timeout) as response:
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
                decoded_bytes = decompress_bounded(raw_bytes, encoding, policy.max_decompressed_bytes)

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

        except (
            urllib.error.URLError,
            TimeoutError,
            socket.timeout,
            ConnectionError,
            http.client.HTTPException,
            OSError,
        ) as exc:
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

from __future__ import annotations

import gzip
import http.server
import io
import ipaddress
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from email.utils import formatdate
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import net
from app.net import (
    HttpPolicy,
    NetError,
    _PinnedHTTPSConnection,
    decompress_bounded,
    http_request,
    open_http_stream,
    validate_public_url,
)


def _start_server(handler_cls: type[http.server.BaseHTTPRequestHandler]):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, server.server_address[1]


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://example.com:99999/page",
        "http://example.com:abc/page",
        "http://example.com:0/page",
        "ftp://example.com/file",
        "javascript:alert(1)",
        "http:///no-host",
    ],
)
def test_validate_public_url_rejects_invalid_ports_and_schemes(bad_url: str):
    with pytest.raises(NetError) as caught:
        validate_public_url(bad_url, resolve_dns=False)
    assert caught.value.code == "invalid_url"


@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://[fe80::1%25eth0]/",
        "http://[2606:2800:220:1:248:1893:25c8:1946%25eth0]/",
        "http://api.localhost/admin",
        "http://sub.app.localhost:8080/",
        "http://printer.local/status",
        "http://localhost.localdomain/",
        "http://198.18.0.5/",
        "http://0x7f000001/",
        "http://2130706433/",
        "http://0177.0.0.1/",
        "http://127.1/",
    ],
)
def test_validate_public_url_blocks_scoped_ipv6_localhost_and_nonstandard_literals(blocked_url: str):
    with pytest.raises(NetError) as caught:
        validate_public_url(blocked_url, resolve_dns=False)
    assert caught.value.code == "ssrf_blocked"


def test_validate_public_url_raises_retryable_dns_error(monkeypatch):
    def fail_dns(host, port, **kwargs):
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(net.socket, "getaddrinfo", fail_dns)
    with pytest.raises(NetError) as caught:
        validate_public_url("https://nonexistent.example/article", resolve_dns=True)
    assert caught.value.code == "dns_error"
    assert caught.value.retryable is True


def test_dns_pinning_connects_to_validated_ip_and_preserves_host_header(monkeypatch):
    seen_hosts: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen_hosts.append(self.headers.get("Host", ""))
            body = b"<html><body>pinned ok</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server, port = _start_server(Handler)
    pinned_ip = "93.184.216.34"
    dns_calls = 0
    connect_targets: list[tuple[Any, ...]] = []
    real_connect = socket.socket.connect

    def fake_getaddrinfo(host, p, **kwargs):
        nonlocal dns_calls
        dns_calls += 1
        if dns_calls == 1:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (pinned_ip, p))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", p))]

    def spy_connect(sock, address):
        connect_targets.append(address)
        if address == (pinned_ip, port):
            return real_connect(sock, ("127.0.0.1", port))
        return real_connect(sock, address)

    monkeypatch.setattr(net.socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", spy_connect)

    try:
        policy = HttpPolicy(allow_private=False, pin_dns=True, max_attempts=1)
        resp = http_request(f"http://pinned.example:{port}/story", policy=policy)
        assert resp.status == 200
        assert b"pinned ok" in resp.body
        assert dns_calls == 1
        assert (pinned_ip, port) in connect_targets
        assert seen_hosts == [f"pinned.example:{port}"]
    finally:
        server.shutdown()
        server.server_close()


def test_pinned_https_connection_uses_validated_ip_and_original_sni(monkeypatch):
    connected: list[tuple[Any, ...]] = []
    wrapped_sni: list[str] = []

    class FakeSocket:
        def settimeout(self, t):
            pass

        def connect(self, addr):
            connected.append(addr)

        def close(self):
            pass

    class FakeContext:
        def wrap_socket(self, sock, *, server_hostname=None):
            wrapped_sni.append(server_hostname)
            return sock

    monkeypatch.setattr(net.socket, "socket", lambda fam, typ: FakeSocket())
    pinned = {("secure.example", 443): ((socket.AF_INET, ("93.184.216.34", 443)),)}
    conn = _PinnedHTTPSConnection("secure.example", 443, context=FakeContext(), pinned_targets=pinned)
    conn.connect()

    assert connected == [("93.184.216.34", 443)]
    assert wrapped_sni == ["secure.example"]


def test_redirect_to_private_ip_is_blocked_with_ssrf_code(monkeypatch):
    class RedirectHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server, port = _start_server(RedirectHandler)
    pinned_ip = "93.184.216.34"
    real_connect = socket.socket.connect

    monkeypatch.setattr(
        net.socket,
        "getaddrinfo",
        lambda host, p, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (pinned_ip, p))],
    )
    monkeypatch.setattr(
        socket.socket,
        "connect",
        lambda sock, addr: real_connect(sock, ("127.0.0.1", port)) if addr == (pinned_ip, port) else real_connect(sock, addr),
    )

    try:
        policy = HttpPolicy(allow_private=False, pin_dns=True, max_attempts=1)
        with pytest.raises(NetError) as caught:
            http_request(f"http://public.example:{port}/go", policy=policy)
        assert caught.value.code == "ssrf_blocked"
    finally:
        server.shutdown()
        server.server_close()


def test_https_to_http_downgrade_redirect_is_blocked():
    policy = HttpPolicy(allow_private=True, allow_https_downgrade=False)
    handler = net._SafeRedirectHandler(policy=policy, pinned_targets={})
    req = urllib.request.Request("https://example.com/secure", method="GET")
    with pytest.raises(NetError) as caught:
        handler.redirect_request(req, None, 302, "Found", {}, "http://example.com/insecure")
    assert caught.value.code == "https_downgrade"


def test_cross_origin_redirect_strips_authorization_and_cookie():
    received_on_target: list[dict[str, str]] = []

    class TargetHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            received_on_target.append({k.lower(): v for k, v in self.headers.items()})
            body = b"done"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    target_server, target_port = _start_server(TargetHandler)

    class OriginHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{target_port}/dest")
            self.end_headers()

        def log_message(self, format, *args):
            pass

    origin_server, origin_port = _start_server(OriginHandler)

    try:
        policy = HttpPolicy(allow_private=True, strip_auth_on_cross_origin=True, max_attempts=1)
        resp = http_request(
            f"http://127.0.0.1:{origin_port}/start",
            headers={"Authorization": "Bearer top-secret", "Cookie": "sid=abc123", "X-Keep": "yes"},
            policy=policy,
        )
        assert resp.status == 200
        assert len(received_on_target) == 1
        assert "authorization" not in received_on_target[0]
        assert "cookie" not in received_on_target[0]
        assert received_on_target[0].get("x-keep") == "yes"
    finally:
        origin_server.shutdown()
        origin_server.server_close()
        target_server.shutdown()
        target_server.server_close()


@pytest.mark.parametrize("status_code", [301, 302, 303])
def test_post_redirect_body_drop_is_rejected(status_code: int):
    class RedirectHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.send_response(status_code)
            self.send_header("Location", "/other")
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server, port = _start_server(RedirectHandler)
    try:
        policy = HttpPolicy(allow_private=True, reject_post_body_drop_redirect=True, max_attempts=1)
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/submit",
            data=b'{"a":1}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(NetError) as caught:
            open_http_stream(req, policy=policy, timeout=5.0)
        assert caught.value.code == "redirect_method_change"
        assert caught.value.status_code == status_code
    finally:
        server.shutdown()
        server.server_close()


def test_ephemeral_cookies_support_bounce_redirect_without_leaking_across_requests():
    class BounceHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/start":
                self.send_response(302)
                self.send_header("Set-Cookie", "gate=passed; Path=/")
                self.send_header("Location", "/article")
                self.end_headers()
                return
            if self.path == "/article":
                cookie = self.headers.get("Cookie", "")
                if "gate=passed" in cookie:
                    body = b"welcome"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(403)
                    self.end_headers()

        def log_message(self, format, *args):
            pass

    server, port = _start_server(BounceHandler)
    try:
        policy = HttpPolicy(allow_private=True, use_ephemeral_cookies=True, max_attempts=1)
        resp = http_request(f"http://127.0.0.1:{port}/start", policy=policy)
        assert resp.status == 200
        assert resp.body == b"welcome"

        with pytest.raises(NetError) as caught:
            http_request(f"http://127.0.0.1:{port}/article", policy=policy)
        assert caught.value.status_code == 403
    finally:
        server.shutdown()
        server.server_close()


def test_content_type_precheck_rejects_pdf_and_image_before_reading_body():
    body_reads: list[bool] = []

    class BinaryHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            ctype = "application/pdf" if self.path == "/doc.pdf" else "image/png"
            payload = b"%PDF-1.7 " + (b"x" * 200000)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            try:
                self.wfile.write(payload)
                body_reads.append(True)
            except OSError:
                body_reads.append(False)

        def log_message(self, format, *args):
            pass

    server, port = _start_server(BinaryHandler)
    try:
        policy = HttpPolicy(allow_private=True, max_wire_bytes=1024, max_attempts=1)
        for path in ("/doc.pdf", "/pic.png"):
            with pytest.raises(NetError) as caught:
                http_request(
                    f"http://127.0.0.1:{port}{path}",
                    policy=policy,
                    allowed_content_types=("text/html", "text/plain"),
                )
            assert caught.value.code == "unsupported_type"
    finally:
        server.shutdown()
        server.server_close()


def test_decompress_bounded_handles_reversed_multi_encoding_and_corrupt_gzip():
    plain = b"hello layered compression world " * 40
    deflated = zlib.compress(plain)
    double_encoded = gzip.compress(deflated)

    assert decompress_bounded(double_encoded, "deflate, gzip", 1024 * 1024) == plain
    assert decompress_bounded(gzip.compress(plain), "x-gzip", 1024 * 1024) == plain

    raw_deflate = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    raw_bytes = raw_deflate.compress(plain) + raw_deflate.flush()
    assert decompress_bounded(raw_bytes, "deflate", 1024 * 1024) == plain

    with pytest.raises(NetError) as corrupt:
        decompress_bounded(b"\x1f\x8bnot-real-gzip", "gzip", 1024 * 1024)
    assert corrupt.value.code == "decode_error"

    with pytest.raises(NetError) as bomb:
        decompress_bounded(gzip.compress(b"A" * 10000), "gzip", 1024)
    assert bomb.value.code == "too_large"


def test_retry_after_and_transient_status_retries():
    calls = 0

    class FlakyHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            nonlocal calls
            calls += 1
            if calls == 1:
                self.send_response(503)
                self.send_header("Retry-After", "0")
                self.end_headers()
                return
            if calls == 2:
                self.send_response(429)
                self.send_header("Retry-After", formatdate(time.time(), usegmt=True))
                self.end_headers()
                return
            body = b"recovered"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server, port = _start_server(FlakyHandler)
    try:
        policy = HttpPolicy(allow_private=True, max_attempts=3, total_deadline=10.0)
        resp = http_request(f"http://127.0.0.1:{port}/flaky", policy=policy)
        assert resp.status == 200
        assert resp.body == b"recovered"
        assert calls == 3
    finally:
        server.shutdown()
        server.server_close()


def test_monotonic_total_deadline_caps_slow_request():
    release = threading.Event()

    class SlowHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            release.wait(2.0)
            try:
                self.send_response(200)
                self.end_headers()
            except OSError:
                pass

        def log_message(self, format, *args):
            pass

    server, port = _start_server(SlowHandler)
    try:
        policy = HttpPolicy(
            allow_private=True,
            per_attempt_timeout=5.0,
            total_deadline=0.25,
            max_attempts=3,
        )
        started = time.monotonic()
        with pytest.raises(NetError) as caught:
            http_request(f"http://127.0.0.1:{port}/slow", policy=policy)
        elapsed = time.monotonic() - started
        assert caught.value.code == "timeout"
        assert elapsed < 1.2
    finally:
        release.set()
        server.shutdown()
        server.server_close()


def test_empty_proxy_ignores_environment_proxy_while_explicit_proxy_routes(monkeypatch):
    direct_hits: list[str] = []
    proxy_hits: list[str] = []

    class DirectHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            direct_hits.append(self.path)
            body = b"direct-ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    class ProxyHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            proxy_hits.append(self.path)
            body = b"proxied-ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    direct_server, direct_port = _start_server(DirectHandler)
    proxy_server, proxy_port = _start_server(ProxyHandler)

    # Point OS env proxy at an unreachable address; empty policy.proxy must ignore it.
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")

    try:
        direct_resp = http_request(
            f"http://127.0.0.1:{direct_port}/local",
            policy=HttpPolicy(proxy=None, allow_private=True, max_attempts=1),
        )
        assert direct_resp.body == b"direct-ok"
        assert direct_hits == ["/local"]

        proxied_resp = http_request(
            "http://example.com/via-proxy",
            policy=HttpPolicy(
                proxy=f"http://127.0.0.1:{proxy_port}",
                allow_private=False,
                pin_dns=True,
                max_attempts=1,
            ),
        )
        assert proxied_resp.body == b"proxied-ok"
        assert proxy_hits == ["http://example.com/via-proxy"]
    finally:
        direct_server.shutdown()
        direct_server.server_close()
        proxy_server.shutdown()
        proxy_server.server_close()


def test_open_http_stream_and_llm_client_enforce_dns_ssrf_validation(monkeypatch):
    from app.llm import LLMClient, LLMError

    monkeypatch.setattr(
        net.socket,
        "getaddrinfo",
        lambda host, p, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", p))],
    )

    req = urllib.request.Request("https://rebind.example/v1/chat/completions", method="POST")
    policy = HttpPolicy(allow_private=False, pin_dns=False, max_attempts=1)
    with pytest.raises(NetError) as caught:
        open_http_stream(req, policy=policy, timeout=5.0)
    assert caught.value.code == "ssrf_blocked"

    client = LLMClient("https://rebind.example/v1", "sk-test", "demo", max_attempts=2)
    with pytest.raises(LLMError) as llm_err:
        client.complete("hello")
    assert llm_err.value.fatal is True


def test_slow_drip_response_aborts_at_total_deadline():
    stop_drip = threading.Event()

    class DripHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", "1000")
            self.end_headers()
            for _ in range(100):
                if stop_drip.is_set():
                    break
                try:
                    self.wfile.write(b"x")
                    self.wfile.flush()
                except OSError:
                    break
                time.sleep(0.08)

        def log_message(self, format, *args):
            pass

    server, port = _start_server(DripHandler)
    try:
        policy = HttpPolicy(
            allow_private=True,
            per_attempt_timeout=5.0,
            total_deadline=0.35,
            max_attempts=1,
        )
        started = time.monotonic()
        with pytest.raises(NetError) as caught:
            http_request(f"http://127.0.0.1:{port}/drip", policy=policy)
        elapsed = time.monotonic() - started
        assert caught.value.code == "timeout"
        assert elapsed < 1.2
    finally:
        stop_drip.set()
        server.shutdown()
        server.server_close()


def test_brotli_truncation_raises_decode_error(monkeypatch):
    class FakeDecompressor:
        def __init__(self) -> None:
            self._finished = False

        def process(self, data: bytes, output_buffer_limit: int = 0) -> bytes:
            if data == b"COMPLETE":
                self._finished = True
                return b"decoded-ok"
            if data == b"TRUNCATED":
                self._finished = False
                return b"partial"
            if data == b"BOMB":
                self._finished = False
                return b"A" * (output_buffer_limit + 1)
            raise RuntimeError("corrupt")

        def is_finished(self) -> bool:
            return self._finished

    class FakeBrotli:
        Decompressor = FakeDecompressor

    monkeypatch.setattr(net, "_brotli", FakeBrotli)

    assert decompress_bounded(b"COMPLETE", "br", 1024) == b"decoded-ok"

    with pytest.raises(NetError) as trunc:
        decompress_bounded(b"TRUNCATED", "br", 1024)
    assert trunc.value.code == "decode_error"

    with pytest.raises(NetError) as bomb:
        decompress_bounded(b"BOMB", "br", 16)
    assert bomb.value.code == "too_large"


def test_redirect_handles_utf8_location_and_rejects_crlf():
    seen_urls: list[str] = []

    class FakeParent:
        def open(self, req, timeout=None):
            seen_urls.append(req.full_url)
            return "ok"

    class DummyFP:
        def close(self):
            pass

    handler = net._SafeRedirectHandler(policy=HttpPolicy(allow_private=True), pinned_targets={})
    handler.parent = FakeParent()
    req = urllib.request.Request("https://example.com/start")
    res = handler.http_error_302(req, DummyFP(), 302, "Found", {"location": "/articles/日本語"})
    assert res == "ok"
    assert seen_urls == ["https://example.com/articles/%E6%97%A5%E6%9C%AC%E8%AA%9E"]

    with pytest.raises(NetError) as crlf:
        handler.http_error_302(req, DummyFP(), 302, "Found", {"location": "/safe\r\nX-Injected: 1"})
    assert crlf.value.code == "invalid_url"

    with pytest.raises(NetError) as bad_unicode:
        handler.http_error_302(req, DummyFP(), 302, "Found", {"location": "/bad/\ud800"})
    assert bad_unicode.value.code == "invalid_url"


def test_ssl_cert_verification_error_fails_fast_without_retrying(monkeypatch):
    import ssl
    import urllib.error

    calls = 0

    class FailingOpener:
        def open(self, req, timeout=None):
            nonlocal calls
            calls += 1
            raise urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed"))

    monkeypatch.setattr(net, "_build_opener", lambda *a, **kw: FailingOpener())
    policy = HttpPolicy(allow_private=True, max_attempts=3, total_deadline=10.0)
    with pytest.raises(NetError) as caught:
        http_request("https://127.0.0.1:8443/page", policy=policy)
    assert caught.value.code == "tls_error"
    assert caught.value.retryable is False
    assert calls == 1


# --------------------------------------------------------------------------- #
# Content-Encoding chain depth & decompression deadline/cancellation tests
# --------------------------------------------------------------------------- #


def test_decompress_bounded_enforces_layer_limit_and_identity_flood():
    plain = b"hello bounded encoding layers"
    one = gzip.compress(plain)
    two = gzip.compress(zlib.compress(plain))
    three = gzip.compress(zlib.compress(gzip.compress(plain)))
    four = gzip.compress(three)

    assert decompress_bounded(one, "gzip", 1024 * 1024) == plain
    assert decompress_bounded(two, "deflate, gzip", 1024 * 1024) == plain
    assert decompress_bounded(three, "gzip, deflate, gzip", 1024 * 1024) == plain
    assert decompress_bounded(one, "identity, gzip, identity", 1024 * 1024) == plain

    with pytest.raises(NetError) as too_deep:
        decompress_bounded(four, "gzip, deflate, gzip, gzip", 1024 * 1024)
    assert too_deep.value.code == "decode_error"

    deep25 = plain
    for _ in range(25):
        deep25 = gzip.compress(deep25)
    with pytest.raises(NetError) as deep_err:
        decompress_bounded(deep25, ", ".join(["gzip"] * 25), 1024 * 1024)
    assert deep_err.value.code == "decode_error"

    with pytest.raises(NetError) as identity_flood:
        decompress_bounded(plain, ", ".join(["identity"] * 100), 1024 * 1024)
    assert identity_flood.value.code == "decode_error"

    with pytest.raises(NetError) as comma_flood:
        decompress_bounded(plain, "," * 100, 1024 * 1024)
    assert comma_flood.value.code == "decode_error"


def test_decompress_bounded_enforces_deadline_and_cancel_check(monkeypatch):
    plain = b"compressible text block " * 4000
    gz_payload = gzip.compress(plain)
    deflate_payload = zlib.compress(plain)

    expired_deadline = time.monotonic() - 1.0
    for payload, enc in ((gz_payload, "gzip"), (deflate_payload, "deflate")):
        with pytest.raises(NetError) as timed_out:
            decompress_bounded(payload, enc, 1024 * 1024, deadline=expired_deadline)
        assert timed_out.value.code == "timeout"

    class CancelledError(RuntimeError):
        pass

    def cancel_immediately() -> None:
        raise CancelledError("cancelled")

    for payload, enc in ((gz_payload, "gzip"), (deflate_payload, "deflate")):
        with pytest.raises(CancelledError):
            decompress_bounded(payload, enc, 1024 * 1024, cancel_check=cancel_immediately)

    # Also verify brotli chunk loop checks deadline and cancel_check per chunk.
    calls = 0

    class FakeBrotliDecompressor:
        def process(self, data: bytes, output_buffer_limit: int = 0) -> bytes:
            nonlocal calls
            calls += 1
            return b"x"

        def is_finished(self) -> bool:
            return True

    class FakeBrotli:
        Decompressor = FakeBrotliDecompressor

    monkeypatch.setattr(net, "_brotli", FakeBrotli)
    multi_chunk = b"a" * (net._READ_CHUNK_BYTES * 2 + 10)

    check_count = 0

    def cancel_on_second_chunk() -> None:
        nonlocal check_count
        check_count += 1
        if check_count >= 4:
            raise CancelledError("cancelled mid-brotli")

    with pytest.raises(CancelledError):
        decompress_bounded(multi_chunk, "br", 1024 * 1024, cancel_check=cancel_on_second_chunk)

    with pytest.raises(NetError) as br_timeout:
        decompress_bounded(multi_chunk, "br", 1024 * 1024, deadline=time.monotonic() - 1.0)
    assert br_timeout.value.code == "timeout"


def test_http_request_rejects_duplicate_content_encoding_headers_above_limit():
    plain = b"<html><body>layered</body></html>"
    payload = plain
    for _ in range(4):
        payload = gzip.compress(payload)

    class MultiHeaderHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Encoding", "gzip, gzip")
            self.send_header("Content-Encoding", "gzip, gzip")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    server, port = _start_server(MultiHeaderHandler)
    try:
        policy = HttpPolicy(allow_private=True, max_attempts=1, max_content_encoding_layers=3)
        with pytest.raises(NetError) as caught:
            http_request(f"http://127.0.0.1:{port}/layered", policy=policy)
        assert caught.value.code == "decode_error"
    finally:
        net.clear_connection_pool()
        server.shutdown()
        server.server_close()


def test_http_request_does_not_retry_decompression_timeout_past_total_deadline(monkeypatch):
    payload = gzip.compress(b"hello " * 100)
    hits = 0

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            nonlocal hits
            hits += 1
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    real_decompress = net.decompress_bounded

    def slow_decompress(raw, encoding, limit, **kwargs):
        deadline = kwargs.get("deadline")
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(remaining + 0.02)
        return real_decompress(raw, encoding, limit, **kwargs)

    monkeypatch.setattr(net, "decompress_bounded", slow_decompress)
    server, port = _start_server(Handler)
    try:
        policy = HttpPolicy(
            allow_private=True,
            per_attempt_timeout=5.0,
            total_deadline=0.15,
            max_attempts=3,
        )
        with pytest.raises(NetError) as caught:
            http_request(f"http://127.0.0.1:{port}/gzip", policy=policy)
        assert caught.value.code == "timeout"
        assert hits == 1
    finally:
        net.clear_connection_pool()
        server.shutdown()
        server.server_close()


def test_import_inspect_rejects_25_layer_gzip_with_422_decode_error(monkeypatch):
    from fastapi.testclient import TestClient

    from app.api import create_app

    html = b"<html><head><title>Deep</title></head><body><p>" + (b"word " * 80) + b"</p></body></html>"
    payload = html
    for _ in range(25):
        payload = gzip.compress(payload)
    encoding_header = ", ".join(["gzip"] * 25)

    class DeepGzipHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Encoding", encoding_header)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    server, port = _start_server(DeepGzipHandler)
    pinned_ip = "93.184.216.34"
    real_connect = socket.socket.connect

    monkeypatch.setattr(
        net.socket,
        "getaddrinfo",
        lambda host, p, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (pinned_ip, p))],
    )
    monkeypatch.setattr(
        socket.socket,
        "connect",
        lambda sock, addr: real_connect(sock, ("127.0.0.1", port)) if addr == (pinned_ip, port) else real_connect(sock, addr),
    )

    try:
        with TestClient(create_app()) as client:
            resp = client.post(
                "/api/import/inspect",
                json={"url": f"http://deepgzip.example:{port}/article"},
            )
        assert resp.status_code == 422
        assert resp.json()["code"] == "decode_error"
    finally:
        net.clear_connection_pool()
        server.shutdown()
        server.server_close()


# --------------------------------------------------------------------------- #
# Cached SSLContext & keep-alive connection pool tests
# --------------------------------------------------------------------------- #


def _start_counting_server(handler_cls: type[http.server.BaseHTTPRequestHandler]):
    accepted = [0]

    class CountingServer(http.server.ThreadingHTTPServer):
        def get_request(self):
            req = super().get_request()
            try:
                req[0].setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            accepted[0] += 1
            return req

    server = CountingServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, server.server_address[1], accepted


def test_ssl_default_context_is_created_at_most_once(monkeypatch):
    import ssl

    create_calls = 0
    real_create = ssl.create_default_context

    def counting_create(*args, **kwargs):
        nonlocal create_calls
        create_calls += 1
        return real_create(*args, **kwargs)

    monkeypatch.setattr(net, "_DEFAULT_SSL_CONTEXT", None)
    monkeypatch.setattr(net.ssl, "create_default_context", counting_create)

    policy_pinned = HttpPolicy(allow_private=False, pin_dns=True)
    policy_unpinned = HttpPolicy(allow_private=True, pin_dns=False)
    pinned = {("example.com", 443): ((socket.AF_INET, ("93.184.216.34", 443)),)}

    for _ in range(5):
        net._build_opener(policy_pinned, pinned_targets=pinned)
        net._build_opener(policy_unpinned, pinned_targets={})
        net._PinnedHTTPSConnection("example.com", 443, pinned_targets=pinned)

    assert create_calls == 1


def test_keepalive_pool_reuses_single_socket_sequential_and_concurrent():
    from concurrent.futures import ThreadPoolExecutor

    net.clear_connection_pool()

    class KeepAliveHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            body = f"ok:{self.path}".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server, port, accepted = _start_counting_server(KeepAliveHandler)
    try:
        policy = HttpPolicy(allow_private=True, max_attempts=1)

        # 10 sequential http_request calls reuse 1 socket.
        for idx in range(10):
            resp = http_request(f"http://127.0.0.1:{port}/seq/{idx}", policy=policy)
            assert resp.status == 200
            assert resp.body == f"ok:/seq/{idx}".encode()
        assert accepted[0] == 1

        # 10 sequential open_http_stream calls also reuse the same pooled socket.
        for idx in range(10):
            req = urllib.request.Request(f"http://127.0.0.1:{port}/stream/{idx}", method="GET")
            with open_http_stream(req, policy=policy, timeout=5.0) as stream:
                assert stream.read() == f"ok:/stream/{idx}".encode()
        assert accepted[0] == 1

        # 3-thread concurrent requests reuse at most 3 sockets across 12 total requests.
        def worker(i: int) -> bytes:
            r = http_request(f"http://127.0.0.1:{port}/conc/{i}", policy=policy)
            return r.body

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(worker, range(12)))
        assert len(results) == 12
        assert accepted[0] <= 3

        # Clearing the pool forces a fresh socket on the next request.
        before_clear = accepted[0]
        net.clear_connection_pool()
        resp = http_request(f"http://127.0.0.1:{port}/after-clear", policy=policy)
        assert resp.status == 200
        assert accepted[0] == before_clear + 1
    finally:
        net.clear_connection_pool()
        server.shutdown()
        server.server_close()


def test_keepalive_pool_reconnects_transparently_on_server_closed_idle_socket():
    net.clear_connection_pool()
    requests_seen = 0

    class CloseAfterFirstHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            nonlocal requests_seen
            requests_seen += 1
            body = f"hit-{requests_seen}".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            # Drop the TCP connection on the first request without sending Connection: close
            # so the client pools it and encounters a stale socket on the next request.
            if requests_seen == 1:
                self.close_connection = True

        def log_message(self, format, *args):
            pass

    server, port, accepted = _start_counting_server(CloseAfterFirstHandler)
    try:
        policy = HttpPolicy(allow_private=True, max_attempts=1)
        r1 = http_request(f"http://127.0.0.1:{port}/first", policy=policy)
        assert r1.body == b"hit-1"
        assert accepted[0] == 1

        # Give server thread a moment to close its end of the first socket.
        time.sleep(0.05)

        r2 = http_request(f"http://127.0.0.1:{port}/second", policy=policy)
        assert r2.body == b"hit-2"
        assert accepted[0] == 2
    finally:
        net.clear_connection_pool()
        server.shutdown()
        server.server_close()


def test_early_closed_stream_discards_socket_instead_of_pooling():
    net.clear_connection_pool()

    class ChunkedStreamHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            body = b"line1\nline2\n" + (b"x" * 1024)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
                self.wfile.flush()
            except OSError:
                pass

        def log_message(self, format, *args):
            pass

    server, port, accepted = _start_counting_server(ChunkedStreamHandler)
    try:
        policy = HttpPolicy(allow_private=True, max_attempts=1)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/stream", method="GET")
        with open_http_stream(req, policy=policy, timeout=5.0) as stream:
            first_line = stream.readline()
            assert first_line == b"line1\n"
            # Exit context early without draining remaining body.

        assert accepted[0] == 1

        # Next request must NOT reuse the half-read socket; it must open a fresh socket and read cleanly.
        resp = http_request(f"http://127.0.0.1:{port}/fresh", policy=policy)
        assert resp.status == 200
        assert resp.body.startswith(b"line1\nline2\n")
        assert accepted[0] == 2
    finally:
        net.clear_connection_pool()
        server.shutdown()
        server.server_close()


def test_dns_change_to_private_ip_blocks_even_with_warm_pooled_socket(monkeypatch):
    net.clear_connection_pool()

    class OKHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            body = b"public-ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server, port, accepted = _start_counting_server(OKHandler)
    public_ip_1 = "93.184.216.34"
    public_ip_2 = "93.184.216.35"
    current_ip = [public_ip_1]
    real_connect = socket.socket.connect

    monkeypatch.setattr(
        net.socket,
        "getaddrinfo",
        lambda host, p, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (current_ip[0], p))],
    )
    monkeypatch.setattr(
        socket.socket,
        "connect",
        lambda sock, addr: real_connect(sock, ("127.0.0.1", port))
        if addr in ((public_ip_1, port), (public_ip_2, port))
        else real_connect(sock, addr),
    )

    try:
        policy = HttpPolicy(allow_private=False, pin_dns=True, max_attempts=1)

        # Warm the pool for public_ip_1 and confirm reuse on same IP.
        r1 = http_request(f"http://rebind.example:{port}/a", policy=policy)
        r2 = http_request(f"http://rebind.example:{port}/b", policy=policy)
        assert r1.body == b"public-ok" and r2.body == b"public-ok"
        assert accepted[0] == 1

        # DNS switches to a different public IP -> pool key misses, new connection opened.
        current_ip[0] = public_ip_2
        r3 = http_request(f"http://rebind.example:{port}/c", policy=policy)
        assert r3.body == b"public-ok"
        assert accepted[0] == 2

        # DNS rebinds to a private IP -> blocked with ssrf_blocked despite warm pool entries.
        current_ip[0] = "127.0.0.1"
        with pytest.raises(NetError) as caught:
            http_request(f"http://rebind.example:{port}/d", policy=policy)
        assert caught.value.code == "ssrf_blocked"
    finally:
        net.clear_connection_pool()
        server.shutdown()
        server.server_close()


def test_https_keepalive_reuses_single_tls_handshake(tmp_path, monkeypatch):
    import shutil
    import ssl
    import subprocess

    openssl_bin = shutil.which("openssl")
    if not openssl_bin:
        pytest.skip("openssl CLI not available")

    cert_file = tmp_path / "cert.pem"
    key_file = tmp_path / "key.pem"
    subprocess.run(
        [
            openssl_bin,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(key_file),
            "-out",
            str(cert_file),
            "-days",
            "1",
            "-nodes",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))

    client_ctx = ssl.create_default_context(cafile=str(cert_file))
    monkeypatch.setattr(net, "_DEFAULT_SSL_CONTEXT", client_ctx)
    net.clear_connection_pool()

    tls_handshakes = [0]

    class HTTPSKeepAliveHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            body = f"tls-ok:{self.path}".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    class CountingTLSServer(http.server.ThreadingHTTPServer):
        def get_request(self):
            sock, addr = super().get_request()
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            tls_sock = server_ctx.wrap_socket(sock, server_side=True)
            tls_handshakes[0] += 1
            return tls_sock, addr

    server = CountingTLSServer(("127.0.0.1", 0), HTTPSKeepAliveHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()

    try:
        policy = HttpPolicy(allow_private=True, max_attempts=1)
        for idx in range(10):
            resp = http_request(f"https://127.0.0.1:{port}/tls/{idx}", policy=policy)
            assert resp.status == 200
            assert resp.body == f"tls-ok:/tls/{idx}".encode()
        assert tls_handshakes[0] == 1
    finally:
        net.clear_connection_pool()
        server.shutdown()
        server.server_close()


# --------------------------------------------------------------------------- #
# Targeted branch coverage: decompress.py
# --------------------------------------------------------------------------- #


def test_supported_accept_encoding_reflects_available_codecs(monkeypatch):
    monkeypatch.setattr(net, "_brotli", None)
    monkeypatch.setattr(net, "_stdlib_zstd", None)
    monkeypatch.setattr(net, "_zstandard", None)
    assert net.supported_accept_encoding() == "gzip, deflate"

    monkeypatch.setattr(net, "_brotli", object())
    monkeypatch.setattr(net, "_stdlib_zstd", object())
    assert net.supported_accept_encoding() == "gzip, deflate, br, zstd"

    monkeypatch.setattr(net, "_brotli", None)
    monkeypatch.setattr(net, "_stdlib_zstd", None)
    monkeypatch.setattr(net, "_zstandard", object())
    assert net.supported_accept_encoding() == "gzip, deflate, zstd"


def test_read_bounded_typeerror_fallback_and_str_encoding():
    class NoArgBytesStream:
        def __init__(self, payload: bytes | str) -> None:
            self._payload = payload

        def read(self):
            return self._payload

    assert net.read_bounded(NoArgBytesStream(b"hello"), 10) == b"hello"
    assert net.read_bounded(NoArgBytesStream(b""), 10) == b""
    assert net.read_bounded(NoArgBytesStream("caf\u00e9"), 10) == "caf\u00e9".encode()

    with pytest.raises(NetError) as too_large:
        net.read_bounded(NoArgBytesStream(b"0123456789!"), 10)
    assert too_large.value.code == "too_large"

    checks = 0

    def on_check() -> None:
        nonlocal checks
        checks += 1

    class StrChunkStream:
        def __init__(self) -> None:
            self._items = ["hi ", "there", ""]

        def read(self, _n: int = -1) -> str:
            return self._items.pop(0)

    assert net.read_bounded(StrChunkStream(), 32, cancel_check=on_check) == b"hi there"
    assert checks == 3


def test_decompress_zlib_bounded_overflow_tail_and_truncated_eof(monkeypatch):
    from app.net import decompress as decompress_mod

    # Direct overflow during initial decompress() call and pass-through in decompress_bounded.
    deflate_bomb = zlib.compress(b"A" * 4096)
    with pytest.raises(NetError) as bomb:
        decompress_bounded(deflate_bomb, "deflate", 64)
    assert bomb.value.code == "too_large"

    # Truncated deflate stream triggers eof=False -> zlib.error -> decode_error.
    full = zlib.compress(b"hello truncated deflate stream " * 20)
    truncated = full[:-6]
    with pytest.raises(zlib.error, match="truncated deflate stream"):
        net._decompress_zlib_bounded(truncated, 4096, zlib.MAX_WBITS)
    with pytest.raises(NetError) as trunc_err:
        decompress_bounded(truncated, "deflate", 4096)
    assert trunc_err.value.code == "decode_error"

    # Exercise unconsumed_tail loop (normal + overflow) and flush() tail (normal + overflow).
    class FakeZlibDecomp:
        def __init__(self, *, tail_chunks: list[bytes], flush_bytes: bytes, eof: bool = True) -> None:
            self._tail_chunks = list(tail_chunks)
            self._flush_bytes = flush_bytes
            self.unconsumed_tail = b""
            self.eof = eof
            self._first = True

        def decompress(self, _data: Any, _max_len: int) -> bytes:
            if self._first:
                self._first = False
                if self._tail_chunks:
                    self.unconsumed_tail = b"more"
                return b"head-"
            chunk = self._tail_chunks.pop(0)
            self.unconsumed_tail = b"more" if self._tail_chunks else b""
            return chunk

        def flush(self) -> bytes:
            return self._flush_bytes

    monkeypatch.setattr(
        decompress_mod.zlib,
        "decompressobj",
        lambda _wbits: FakeZlibDecomp(tail_chunks=[b"mid-"], flush_bytes=b"end"),
    )
    assert net._decompress_zlib_bounded(b"x", 64, zlib.MAX_WBITS) == b"head-mid-end"

    monkeypatch.setattr(
        decompress_mod.zlib,
        "decompressobj",
        lambda _wbits: FakeZlibDecomp(tail_chunks=[b"1234567890"], flush_bytes=b""),
    )
    with pytest.raises(NetError) as tail_over:
        net._decompress_zlib_bounded(b"x", 8, zlib.MAX_WBITS)
    assert tail_over.value.code == "too_large"

    monkeypatch.setattr(
        decompress_mod.zlib,
        "decompressobj",
        lambda _wbits: FakeZlibDecomp(tail_chunks=[], flush_bytes=b"123456"),
    )
    with pytest.raises(NetError) as flush_over:
        net._decompress_zlib_bounded(b"x", 8, zlib.MAX_WBITS)
    assert flush_over.value.code == "too_large"


def test_read_bounded_preserving_cancel_behavior():
    class CustomCancel(RuntimeError):
        pass

    assert (
        net._read_bounded_preserving_cancel(
            io.BytesIO(b"plain"),
            32,
            cancel_check=None,
            deadline=None,
        )
        == b"plain"
    )

    with pytest.raises(NetError) as over:
        net._read_bounded_preserving_cancel(
            io.BytesIO(b"0123456789"),
            4,
            cancel_check=lambda: None,
            deadline=None,
        )
    assert over.value.code == "too_large"

    def raise_cancel() -> None:
        raise CustomCancel("stop now")

    with pytest.raises(CustomCancel, match="stop now"):
        net._read_bounded_preserving_cancel(
            io.BytesIO(b"data"),
            32,
            cancel_check=raise_cancel,
            deadline=None,
        )

    class FailingStream:
        def read1(self, _n: int = -1) -> bytes:
            raise RuntimeError("corrupt frame")

    with pytest.raises(NetError) as wrapped:
        net._read_bounded_preserving_cancel(
            FailingStream(),
            32,
            cancel_check=lambda: None,
            deadline=None,
        )
    assert wrapped.value.code == "decode_error"


def test_decompress_brotli_missing_codec_and_error_paths(monkeypatch):
    monkeypatch.setattr(net, "_brotli", None)
    with pytest.raises(NetError) as missing:
        decompress_bounded(b"payload", "br", 1024)
    assert missing.value.code == "decode_error"
    assert "br" in str(missing.value)

    class BrokenInitBrotli:
        class Decompressor:
            def __init__(self) -> None:
                raise RuntimeError("init failed")

    monkeypatch.setattr(net, "_brotli", BrokenInitBrotli)
    with pytest.raises(NetError) as init_err:
        decompress_bounded(b"payload", "br", 1024)
    assert init_err.value.code == "decode_error"

    class ProcessErrorBrotli:
        class Decompressor:
            def process(self, data: bytes, output_buffer_limit: int = 0) -> bytes:
                if data == b"NETERR":
                    raise NetError("upstream limit", code="too_large")
                raise RuntimeError("corrupt brotli stream")

            def is_finished(self) -> bool:
                return True

    monkeypatch.setattr(net, "_brotli", ProcessErrorBrotli)
    with pytest.raises(NetError) as passthrough:
        decompress_bounded(b"NETERR", "br", 1024)
    assert passthrough.value.code == "too_large"

    with pytest.raises(NetError) as corrupt:
        decompress_bounded(b"BAD", "br", 1024)
    assert corrupt.value.code == "decode_error"


def test_decompress_zstd_stdlib_zstandard_and_unsupported_paths(monkeypatch):
    class CustomCancel(RuntimeError):
        pass

    # 1. stdlib compression.zstd path
    class FakeStdlibZstd:
        @staticmethod
        def open(fileobj: io.BytesIO, mode: str = "rb") -> io.BytesIO:
            raw = fileobj.read()
            if raw == b"FAIL_OPEN":
                raise RuntimeError("bad zstd header")
            return io.BytesIO(raw)

    monkeypatch.setattr(net, "_stdlib_zstd", FakeStdlibZstd)
    monkeypatch.setattr(net, "_zstandard", None)

    assert decompress_bounded(b"stdlib-zstd-ok", "zstd", 64) == b"stdlib-zstd-ok"

    with pytest.raises(NetError) as std_too_large:
        decompress_bounded(b"x" * 32, "zstd", 8)
    assert std_too_large.value.code == "too_large"

    with pytest.raises(NetError) as std_bad:
        decompress_bounded(b"FAIL_OPEN", "zstd", 64)
    assert std_bad.value.code == "decode_error"

    def cancel_on_second() -> None:
        calls[0] += 1
        if calls[0] >= 4:
            raise CustomCancel("cancelled on open error")

    calls = [0]
    with pytest.raises(CustomCancel, match="cancelled on open error"):
        decompress_bounded(b"FAIL_OPEN", "zstd", 64, cancel_check=cancel_on_second)

    # 2. zstandard package fallback path
    class FakeZstdDecompressor:
        def stream_reader(self, fileobj: io.BytesIO) -> io.BytesIO:
            raw = fileobj.read()
            if raw == b"FAIL_READER":
                raise RuntimeError("bad zstd frame")
            return io.BytesIO(raw)

    class FakeZstandard:
        ZstdDecompressor = FakeZstdDecompressor

    monkeypatch.setattr(net, "_stdlib_zstd", None)
    monkeypatch.setattr(net, "_zstandard", FakeZstandard)

    assert decompress_bounded(b"zstandard-ok", "zstd", 64) == b"zstandard-ok"

    with pytest.raises(NetError) as pkg_too_large:
        decompress_bounded(b"y" * 32, "zstd", 8)
    assert pkg_too_large.value.code == "too_large"

    with pytest.raises(NetError) as pkg_bad:
        decompress_bounded(b"FAIL_READER", "zstd", 64)
    assert pkg_bad.value.code == "decode_error"

    calls[0] = 0
    with pytest.raises(CustomCancel, match="cancelled on open error"):
        decompress_bounded(b"FAIL_READER", "zstd", 64, cancel_check=cancel_on_second)

    # 3. Unsupported zstd + unknown token + empty comma-only encoding
    monkeypatch.setattr(net, "_stdlib_zstd", None)
    monkeypatch.setattr(net, "_zstandard", None)
    with pytest.raises(NetError) as unsupported_zstd:
        decompress_bounded(b"data", "zstd", 64)
    assert unsupported_zstd.value.code == "decode_error"
    assert "zstd" in str(unsupported_zstd.value)

    with pytest.raises(NetError) as unknown_enc:
        decompress_bounded(b"data", "lz4", 64)
    assert unknown_enc.value.code == "decode_error"

    assert decompress_bounded(b"raw-bytes", " , , ", 64) == b"raw-bytes"


# --------------------------------------------------------------------------- #
# Targeted branch coverage: security.py
# --------------------------------------------------------------------------- #


def test_is_disallowed_ip_ipv4_mapped_ipv6_and_tun_fake_ip():
    assert net.is_disallowed_ip(ipaddress.ip_address("::ffff:127.0.0.1")) is True
    assert net.is_disallowed_ip(ipaddress.ip_address("::ffff:10.0.0.1")) is True
    assert net.is_disallowed_ip(ipaddress.ip_address("::ffff:93.184.216.34")) is False

    tun_v4 = ipaddress.ip_address("198.18.0.5")
    tun_v6 = ipaddress.ip_address("fc00::1")
    mapped_tun = ipaddress.ip_address("::ffff:198.18.0.5")

    assert net.is_disallowed_ip(tun_v4, allow_tun_fake_ip=False) is True
    assert net.is_disallowed_ip(tun_v4, allow_tun_fake_ip=True) is False
    assert net.is_disallowed_ip(tun_v6, allow_tun_fake_ip=False) is True
    assert net.is_disallowed_ip(tun_v6, allow_tun_fake_ip=True) is False
    assert net.is_disallowed_ip(mapped_tun, allow_tun_fake_ip=True) is False


def test_resolve_public_addresses_scoped_ipv6_unparseable_and_empty_results(monkeypatch):
    # Empty getaddrinfo list -> retryable dns_error
    monkeypatch.setattr(net.socket, "getaddrinfo", lambda host, p, **kw: [])
    with pytest.raises(NetError) as empty_err:
        validate_public_url("https://empty.example/path", resolve_dns=True)
    assert empty_err.value.code == "dns_error"
    assert empty_err.value.retryable is True

    # Scoped IPv6 address returned from DNS -> ssrf_blocked
    monkeypatch.setattr(
        net.socket,
        "getaddrinfo",
        lambda host, p, **kw: [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fe80::1%eth0", p, 0, 1))],
    )
    with pytest.raises(NetError) as scoped_err:
        validate_public_url("https://scoped.example/path", resolve_dns=True)
    assert scoped_err.value.code == "ssrf_blocked"

    # Unparseable address skipped -> empty validated list -> retryable dns_error
    monkeypatch.setattr(
        net.socket,
        "getaddrinfo",
        lambda host, p, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("not-an-ip", p))],
    )
    with pytest.raises(NetError) as unparseable_err:
        validate_public_url("https://weird.example/path", resolve_dns=True)
    assert unparseable_err.value.code == "dns_error"
    assert unparseable_err.value.retryable is True


def test_validate_public_url_accepts_public_ipv4_and_ipv6_literals():
    v4 = validate_public_url("http://93.184.216.34:8080/page", resolve_dns=False)
    assert v4.host == "93.184.216.34"
    assert v4.port == 8080
    assert v4.addresses == ((socket.AF_INET, ("93.184.216.34", 8080)),)

    v6 = validate_public_url("https://[2606:2800:220:1:248:1893:25c8:1946]/page", resolve_dns=False)
    assert v6.host == "2606:2800:220:1:248:1893:25c8:1946"
    assert v6.port == 443
    assert v6.addresses == ((socket.AF_INET6, ("2606:2800:220:1:248:1893:25c8:1946", 443, 0, 0)),)


def test_connect_pinned_multi_address_failover_and_socket_cleanup(monkeypatch):
    # Unvalidated target rejected with ssrf_blocked
    with pytest.raises(NetError) as unvalidated:
        net._connect_pinned_with_ip("unknown.example", 443, {}, 5.0, None)
    assert unvalidated.value.code == "ssrf_blocked"

    created_sockets: list[Any] = []

    class FailThenSucceedSocket:
        def __init__(self, fail_addrs: set[tuple[Any, ...]], fail_close: bool = False) -> None:
            self._fail_addrs = fail_addrs
            self._fail_close = fail_close
            self.closed = False
            self.timeout: float | None = None
            self.connected_to: tuple[Any, ...] | None = None

        def settimeout(self, t: float | None) -> None:
            self.timeout = t

        def connect(self, addr: tuple[Any, ...]) -> None:
            if addr in self._fail_addrs:
                raise OSError(f"refused {addr[0]}")
            self.connected_to = addr

        def close(self) -> None:
            self.closed = True
            if self._fail_close:
                raise OSError("close error")

    fail_addrs = {("93.184.216.34", 80)}

    def make_sock(_fam: int, _typ: int) -> FailThenSucceedSocket:
        s = FailThenSucceedSocket(fail_addrs, fail_close=len(created_sockets) == 0)
        created_sockets.append(s)
        return s

    monkeypatch.setattr(net.socket, "socket", make_sock)
    pinned = {
        ("multi.example", 80): (
            (socket.AF_INET, ("93.184.216.34", 80)),
            (socket.AF_INET, ("93.184.216.35", 80)),
        )
    }

    sock, ip = net._connect_pinned_with_ip("multi.example", 80, pinned, 3.0, None)
    assert ip == "93.184.216.35"
    assert sock.connected_to == ("93.184.216.35", 80)
    assert created_sockets[0].closed is True
    assert created_sockets[1].closed is False

    # _connect_pinned wrapper returns the connected socket directly
    sock2 = net._connect_pinned("multi.example", 80, pinned, 3.0, None)
    assert sock2.connected_to == ("93.184.216.35", 80)

    # All addresses failing propagates last OSError and closes every socket
    created_sockets.clear()
    fail_addrs.add(("93.184.216.35", 80))
    with pytest.raises(OSError, match=r"refused 93\.184\.216\.35"):
        net._connect_pinned_with_ip("multi.example", 80, pinned, 3.0, None)
    assert len(created_sockets) == 2
    assert all(s.closed for s in created_sockets)


def test_pinned_https_connection_tls_failure_closes_raw_socket(monkeypatch):
    timeouts: list[float | None] = []
    closed_flags: list[bool] = []

    class FakeRawSocket:
        def __init__(self, *, fail_close: bool = False) -> None:
            self._fail_close = fail_close

        def settimeout(self, t: float | None) -> None:
            timeouts.append(t)

        def connect(self, _addr: tuple[Any, ...]) -> None:
            pass

        def close(self) -> None:
            closed_flags.append(True)
            if self._fail_close:
                raise OSError("close failed")

    class FailingSSLContext:
        def wrap_socket(self, _sock: Any, *, server_hostname: str | None = None) -> Any:
            raise ssl.SSLError("handshake failed")

    pinned = {("tlsfail.example", 443): ((socket.AF_INET, ("93.184.216.34", 443)),)}

    monkeypatch.setattr(net.socket, "socket", lambda _f, _t: FakeRawSocket(fail_close=False))
    conn = _PinnedHTTPSConnection(
        "tlsfail.example",
        443,
        timeout=4.5,
        context=FailingSSLContext(),
        pinned_targets=pinned,
    )
    with pytest.raises(ssl.SSLError, match="handshake failed"):
        conn.connect()
    assert 4.5 in timeouts
    assert closed_flags == [True]

    # Even if raw_sock.close() raises OSError, the original TLS error is preserved.
    closed_flags.clear()
    monkeypatch.setattr(net.socket, "socket", lambda _f, _t: FakeRawSocket(fail_close=True))
    conn2 = _PinnedHTTPSConnection(
        "tlsfail.example",
        443,
        timeout=2.0,
        context=FailingSSLContext(),
        pinned_targets=pinned,
    )
    with pytest.raises(ssl.SSLError, match="handshake failed"):
        conn2.connect()
    assert closed_flags == [True]


def test_pinned_http_and_https_handlers_build_pinned_connections(monkeypatch):
    pinned = {("handler.example", 80): ((socket.AF_INET, ("93.184.216.34", 80)),)}
    deadline = time.monotonic() + 10.0

    http_handler = net._PinnedHTTPHandler(pinned, deadline=deadline)
    captured_http: list[Any] = []

    def fake_http_do_open(factory: Any, req: urllib.request.Request) -> str:
        conn = factory("handler.example", timeout=3.0)
        captured_http.append(conn)
        return "http-opened"

    monkeypatch.setattr(http_handler, "do_open", fake_http_do_open)
    assert http_handler.http_open(urllib.request.Request("http://handler.example/")) == "http-opened"
    assert isinstance(captured_http[0], net._PinnedHTTPConnection)
    assert captured_http[0]._pinned_targets is pinned
    assert captured_http[0]._deadline == deadline

    ssl_ctx = ssl.create_default_context()
    https_handler = net._PinnedHTTPSHandler(pinned, context=ssl_ctx, deadline=deadline)
    captured_https: list[Any] = []

    def fake_https_do_open(factory: Any, req: urllib.request.Request, **kwargs: Any) -> str:
        conn = factory("handler.example", timeout=3.0, context=kwargs["context"])
        captured_https.append(conn)
        return "https-opened"

    monkeypatch.setattr(https_handler, "do_open", fake_https_do_open)
    assert https_handler.https_open(urllib.request.Request("https://handler.example/")) == "https-opened"
    assert isinstance(captured_https[0], net._PinnedHTTPSConnection)
    assert captured_https[0]._pinned_targets is pinned
    assert captured_https[0]._ssl_context is ssl_ctx
    assert captured_https[0]._deadline == deadline


# --------------------------------------------------------------------------- #
# Targeted branch coverage: client.py
# --------------------------------------------------------------------------- #


def test_wait_retry_cancel_event_and_polling_sleep(monkeypatch):
    from app.net import client as client_mod

    class CustomCancel(RuntimeError):
        pass

    # Non-positive delay returns immediately.
    net._wait_retry(0.0)

    # Pre-set cancel_event wakes immediately without blocking.
    ev = threading.Event()
    ev.set()
    net._wait_retry(10.0, cancel_event=ev)

    called = [0]

    def fail_cancel() -> None:
        called[0] += 1
        raise CustomCancel("event cancelled")

    with pytest.raises(CustomCancel, match="event cancelled"):
        net._wait_retry(10.0, cancel_check=fail_cancel, cancel_event=ev)
    assert called[0] == 1

    # No cancel_event and no cancel_check calls time.sleep directly.
    sleeps: list[float] = []
    monkeypatch.setattr(client_mod.time, "sleep", lambda d: sleeps.append(d))
    net._wait_retry(0.25)
    assert sleeps == [0.25]

    # Polling loop with cancel_check and fake monotonic clock (zero real sleeps).
    now = [100.0]
    poll_sleeps: list[float] = []

    def fake_monotonic() -> float:
        return now[0]

    def fake_sleep(d: float) -> None:
        poll_sleeps.append(d)
        now[0] += d

    monkeypatch.setattr(client_mod.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(client_mod.time, "sleep", fake_sleep)

    checks = [0]
    net._wait_retry(0.12, cancel_check=lambda: checks.__setitem__(0, checks[0] + 1))
    assert len(poll_sleeps) == 3
    assert all(d <= 0.05 + 1e-9 for d in poll_sleeps)
    assert checks[0] >= 4

    # Cancellation during polling loop aborts immediately.
    abort_calls = [0]

    def cancel_on_second_tick() -> None:
        abort_calls[0] += 1
        if abort_calls[0] == 2:
            raise CustomCancel("poll cancelled")

    poll_sleeps.clear()
    with pytest.raises(CustomCancel, match="poll cancelled"):
        net._wait_retry(0.5, cancel_check=cancel_on_second_tick)
    assert len(poll_sleeps) == 1


def test_open_http_stream_custom_opener_and_neterror_unwrapping(monkeypatch):
    seen_pinned: list[Any] = []

    class FakeOpener:
        def __init__(self, outcome: Any) -> None:
            self._outcome = outcome

        def open(self, req: urllib.request.Request, timeout: float | None = None) -> Any:
            if isinstance(self._outcome, BaseException):
                raise self._outcome
            return self._outcome

    def build_success(policy: HttpPolicy, *, pinned_targets: Any, deadline: Any = None) -> FakeOpener:
        seen_pinned.append(dict(pinned_targets))
        return FakeOpener(io.BytesIO(b"stream-ok"))

    monkeypatch.setattr(net, "_build_opener", build_success)
    req = urllib.request.Request("http://93.184.216.34/stream", method="GET")
    policy = HttpPolicy(allow_private=False, max_attempts=1)
    with open_http_stream(req, policy=policy, timeout=3.0) as stream:
        assert stream.read() == b"stream-ok"
    assert ("93.184.216.34", 80) in seen_pinned[0]

    # URLError wrapping a NetError is unwrapped to that NetError.
    inner_err = NetError("blocked by redirect", code="ssrf_blocked")
    monkeypatch.setattr(
        net,
        "_build_opener",
        lambda *a, **kw: FakeOpener(urllib.error.URLError(inner_err)),
    )
    with pytest.raises(NetError) as unwrapped:
        open_http_stream(req, policy=HttpPolicy(allow_private=True), timeout=3.0)
    assert unwrapped.value is inner_err

    # Plain URLError is re-raised directly.
    monkeypatch.setattr(
        net,
        "_build_opener",
        lambda *a, **kw: FakeOpener(urllib.error.URLError("plain failure")),
    )
    with pytest.raises(urllib.error.URLError):
        open_http_stream(req, policy=HttpPolicy(allow_private=True), timeout=3.0)


def test_classify_request_error_and_retry_helpers():
    policy = HttpPolicy(allow_private=True)

    # Wrapped NetError inside URLError
    inner = NetError("inner block", code="ssrf_blocked")
    err, retry_after = net._classify_request_error(
        urllib.error.URLError(inner),
        url="https://example.com/",
        policy=policy,
    )
    assert err is inner
    assert retry_after is None

    # Generic URLError -> retryable network error
    net_err, ra = net._classify_request_error(
        urllib.error.URLError("connection refused"),
        url="https://example.com/",
        policy=policy,
    )
    assert net_err.code == "network"
    assert net_err.retryable is True
    assert ra is None

    # Generic OSError -> retryable network error
    os_err, ra2 = net._classify_request_error(
        OSError("network unreachable"),
        url="https://example.com/",
        policy=policy,
    )
    assert os_err.code == "network"
    assert os_err.retryable is True
    assert ra2 is None

    # _parse_retry_after edge cases
    assert net._parse_retry_after(None) is None
    assert net._parse_retry_after("   ") is None
    assert net._parse_retry_after("not-a-valid-date") is None
    naive_date = net._parse_retry_after("Wed, 21 Oct 2015 07:28:00")
    assert naive_date == 0.0

    # _backoff_delay exponential jitter path without Retry-After header
    delay = net._backoff_delay(1, None, time.monotonic() + 30.0)
    assert delay is not None and 0.35 <= delay <= 0.65

    # _is_timeout_exception branches
    assert net._is_timeout_exception(urllib.error.URLError(TimeoutError("t"))) is True
    assert net._is_timeout_exception(OSError("socket operation timed out")) is True
    assert net._is_timeout_exception(OSError("connection reset")) is False

    # http_request pre-attempt cancel_check and already-expired total_deadline
    class CustomCancel(RuntimeError):
        pass

    with pytest.raises(CustomCancel):
        http_request(
            "http://127.0.0.1:1/never",
            policy=HttpPolicy(allow_private=True, max_attempts=1),
            cancel_check=lambda: (_ for _ in ()).throw(CustomCancel("cancelled")),
        )

    with pytest.raises(NetError) as expired:
        http_request(
            "http://127.0.0.1:1/never",
            policy=HttpPolicy(allow_private=True, max_attempts=1, total_deadline=0.0),
        )
    assert expired.value.code == "timeout"


# --------------------------------------------------------------------------- #
# Targeted branch coverage: pool.py
# --------------------------------------------------------------------------- #


def test_keepalive_pool_eviction_dead_sockets_and_ttl(monkeypatch):
    from app.net import pool as pool_mod

    class FakeConn:
        def __init__(self, *, has_sock: bool = True, fail_close: bool = False) -> None:
            self.sock = object() if has_sock else None
            self.closed = False
            self._fail_close = fail_close

        def close(self) -> None:
            self.closed = True
            self.sock = None
            if self._fail_close:
                raise OSError("close failed")

    # _close_connection_quietly swallows errors.
    broken_conn = FakeConn(has_sock=False, fail_close=True)
    net._close_connection_quietly(broken_conn)  # type: ignore[arg-type]
    assert broken_conn.closed is True

    # Empty pool _evict_oldest_locked returns None.
    pool = net._KeepAlivePool(max_per_key=1, max_total=2, idle_ttl=5.0)
    assert pool._evict_oldest_locked() is None

    key_a = ("http", "a.example", 80, None, True)
    key_b = ("http", "b.example", 80, None, True)
    key_c = ("http", "c.example", 80, None, True)

    # Dead socket (sock=None) is closed immediately instead of pooled.
    dead = FakeConn(has_sock=False)
    pool.release(key_a, dead)  # type: ignore[arg-type]
    assert dead.closed is True
    assert pool.acquire([key_a]) is None

    # Controlled monotonic clock for deterministic per-key, global, and TTL eviction.
    now = [100.0]
    monkeypatch.setattr(pool_mod.time, "monotonic", lambda: now[0])

    # Per-key capacity eviction (max_per_key=1): releasing a2 evicts a1.
    a1 = FakeConn()
    a2 = FakeConn()
    pool.release(key_a, a1)  # type: ignore[arg-type]
    now[0] = 101.0
    pool.release(key_a, a2)  # type: ignore[arg-type]
    assert a1.closed is True
    assert a2.closed is False

    # Global capacity eviction (max_total=2): add b1, then c1 -> evicts oldest (a2) and removes key_a.
    now[0] = 102.0
    b1 = FakeConn()
    pool.release(key_b, b1)  # type: ignore[arg-type]
    now[0] = 103.0
    c1 = FakeConn()
    pool.release(key_c, c1)  # type: ignore[arg-type]
    assert a2.closed is True
    assert key_a not in pool._pools
    assert b1.closed is False and c1.closed is False

    # Expired TTL eviction during acquire() closes expired entries and returns None.
    now[0] = 200.0
    assert pool.acquire([key_b, key_c]) is None
    assert b1.closed is True
    assert c1.closed is True


def test_pooled_http_response_metadata_iteration_and_read_error_discard():
    from email.message import Message

    class FakeRawResp:
        def __init__(
            self,
            *,
            lines: list[bytes] | None = None,
            fail_on: str | None = None,
            conn_header: str = "keep-alive",
            fail_close: bool = False,
        ) -> None:
            self.status = 200
            self.reason = "OK"
            self.msg = Message()
            self.msg["Content-Type"] = "text/plain"
            self.msg["Connection"] = conn_header
            self.fp = io.BytesIO(b"fp-data")
            self.will_close = False
            self._lines = list(lines or [])
            self._fail_on = fail_on
            self._fail_close = fail_close
            self._closed = False

        def getheader(self, name: str, default: str | None = None) -> str | None:
            return self.msg.get(name, default)

        def isclosed(self) -> bool:
            return self._closed

        def read(self, amt: int | None = None) -> bytes:
            if self._fail_on == "read":
                raise OSError("read failed")
            return b"body"

        def read1(self, n: int = -1) -> bytes:
            if self._fail_on == "read1":
                raise OSError("read1 failed")
            return b"chunk"

        def readline(self, limit: int = -1) -> bytes:
            if self._fail_on == "readline":
                raise OSError("readline failed")
            return self._lines.pop(0) if self._lines else b""

        def close(self) -> None:
            self._closed = True
            if self._fail_close:
                raise OSError("resp close failed")

    class FakeConn:
        def __init__(self) -> None:
            self.sock = object()
            self.closed = False

        def close(self) -> None:
            self.closed = True
            self.sock = None

    pool = net._KeepAlivePool()
    key = ("http", "resp.example", 80, None, True)

    # Metadata accessors and line iteration
    raw = FakeRawResp(lines=[b"first\n", b"second\n"])
    conn = FakeConn()
    pooled = net._PooledHTTPResponse(raw, conn, pool, key, "http://resp.example/items")  # type: ignore[arg-type]
    assert pooled.info() is raw.msg
    assert pooled.getcode() == 200
    assert pooled.fp is raw.fp
    assert list(pooled) == [b"first\n", b"second\n"]
    # Mark closed and verify close() is idempotent
    pooled.close()
    pooled.close()

    # Read-error discard paths for read(), read1(), and readline()
    for method_name in ("read", "read1", "readline"):
        err_raw = FakeRawResp(fail_on=method_name)
        err_conn = FakeConn()
        err_pooled = net._PooledHTTPResponse(err_raw, err_conn, pool, key, "http://resp.example/err")  # type: ignore[arg-type]
        with pytest.raises(OSError, match=f"{method_name} failed"):
            getattr(err_pooled, method_name)()
        assert err_pooled._discard is True
        err_pooled.close()
        assert err_conn.closed is True

    # Connection: close header prevents reuse
    close_raw = FakeRawResp(conn_header="close")
    close_raw._closed = True
    close_conn = FakeConn()
    close_pooled = net._PooledHTTPResponse(close_raw, close_conn, pool, key, "http://resp.example/close")  # type: ignore[arg-type]
    assert close_pooled._can_reuse() is False
    close_pooled.close()
    assert close_conn.closed is True

    # Failure inside resp.close() forces connection discard
    bad_close_raw = FakeRawResp(fail_close=True)
    bad_close_raw._closed = True
    bad_close_conn = FakeConn()
    bad_close_pooled = net._PooledHTTPResponse(bad_close_raw, bad_close_conn, pool, key, "http://resp.example/badclose")  # type: ignore[arg-type]
    bad_close_pooled.close()
    assert bad_close_conn.closed is True


def test_pool_pinned_https_connection_factory_and_unvalidated_key():
    from app.net import pool as pool_mod

    pinned = {("secure.example", 443): ((socket.AF_INET, ("93.184.216.34", 443)),)}
    conn = net._create_direct_connection(
        "https",
        "secure.example",
        443,
        use_pinning=True,
        pinned_targets=pinned,
        timeout=5.0,
        deadline=None,
    )
    assert isinstance(conn, _PinnedHTTPSConnection)

    with pytest.raises(NetError) as unvalidated:
        pool_mod._candidate_pool_keys(
            "https",
            "missing.example",
            443,
            use_pinning=True,
            policy=HttpPolicy(allow_private=False, pin_dns=True),
            pinned_targets={},
        )
    assert unvalidated.value.code == "ssrf_blocked"


# ----------------------------------------- net/redirect.py policy & handler paths --


def test_normalize_redirect_location_scheme_empty_path_and_invalid_url():
    from app.net.redirect import normalize_redirect_location

    with pytest.raises(NetError) as bad_scheme:
        normalize_redirect_location("https://example.com/a", "ftp://example.com/file")
    assert bad_scheme.value.code == "invalid_url"

    assert normalize_redirect_location("https://example.com/a", "https://other.example") == "https://other.example/"

    with pytest.raises(NetError) as bad_url:
        normalize_redirect_location("https://example.com/a", "http://[::1")
    assert bad_url.value.code == "invalid_url"


def test_validate_redirect_target_pinning_hop_limit_and_loop_detection(monkeypatch: pytest.MonkeyPatch):
    from app.net import redirect as redirect_mod
    from app.net.policy import ValidatedUrl
    from app.net.redirect import validate_redirect_target

    fake_addrs = ((socket.AF_INET, ("93.184.216.34", 443)),)

    def fake_validate_public_url(url: str, *, resolve_dns: bool = True) -> ValidatedUrl:
        import urllib.parse

        parsed = urllib.parse.urlparse(url)
        return ValidatedUrl(
            parsed=parsed,
            host=parsed.hostname or "other.example",
            port=parsed.port or 443,
            addresses=fake_addrs,
        )

    monkeypatch.setattr(redirect_mod, "validate_public_url", fake_validate_public_url)

    pinned: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]] = {}
    policy = HttpPolicy(allow_private=False, max_redirects=2)
    visited: dict[str, int] = {}

    decision = validate_redirect_target(
        current_url="https://example.com/a",
        new_url="https://other.example/b",
        method="GET",
        status_code=302,
        policy=policy,
        pinned_targets=pinned,
        hop_count=0,
        visited=visited,
    )
    assert decision.cross_origin is True
    assert decision.hop_count == 1
    assert pinned[("other.example", 443)] == fake_addrs

    # Exceeding max_redirects
    with pytest.raises(NetError) as too_many:
        validate_redirect_target(
            current_url="https://example.com/a",
            new_url="https://other.example/c",
            method="GET",
            status_code=302,
            policy=policy,
            pinned_targets=pinned,
            hop_count=2,
            visited=visited,
        )
    assert too_many.value.code == "too_many_redirects"
    assert too_many.value.status_code == 302

    # Redirect loop detection (visited count reaches max_repeats)
    loop_visited = {"https://other.example/loop": 3}
    with pytest.raises(NetError) as loop_err:
        validate_redirect_target(
            current_url="https://example.com/a",
            new_url="https://other.example/loop",
            method="GET",
            status_code=302,
            policy=HttpPolicy(allow_private=True, max_redirects=10),
            pinned_targets={},
            hop_count=0,
            visited=loop_visited,
            max_repeats=4,
        )
    assert loop_err.value.code == "too_many_redirects"
    assert "loop" in str(loop_err.value).lower()


def test_safe_redirect_handler_uri_fallback_none_req_close_error_and_cross_origin_stripping(
    monkeypatch: pytest.MonkeyPatch,
):
    from app.net.redirect import _build_opener, _SafeRedirectHandler

    policy = HttpPolicy(allow_private=True, strip_auth_on_cross_origin=True, use_ephemeral_cookies=True)
    handler = _SafeRedirectHandler(policy=policy, pinned_targets={})

    opened: list[urllib.request.Request] = []

    class _FakeParent:
        def open(self, req: urllib.request.Request, timeout: float | None = None) -> str:
            opened.append(req)
            return "ok"

    handler.parent = _FakeParent()  # type: ignore[assignment]

    class _ExplodingFP:
        def close(self) -> None:
            raise OSError("close failed")

    # Missing both location and uri -> returns None
    req0 = urllib.request.Request("https://origin-a.example/start", method="GET")
    assert handler.http_error_302(req0, _ExplodingFP(), 302, "Found", {}) is None

    # uri header fallback + cross-origin auth-header stripping + fp.close() error tolerance
    req1 = urllib.request.Request(
        "https://origin-a.example/start",
        headers={"Authorization": "Bearer top-secret", "Cookie": "sid=abc", "X-Keep": "1"},
        method="GET",
    )
    req1.add_unredirected_header("Authorization", "Bearer unredirected-secret")
    result = handler.http_error_302(
        req1,
        _ExplodingFP(),
        302,
        "Found",
        {"uri": "https://origin-b.example/next"},
    )
    assert result == "ok"
    assert len(opened) == 1
    next_req = opened[0]
    assert next_req.full_url == "https://origin-b.example/next"
    assert all(k.lower() not in ("authorization", "cookie") for k in next_req.headers)
    assert all(k.lower() not in ("authorization", "cookie") for k in next_req.unredirected_hdrs)
    assert next_req.headers.get("X-keep") == "1"

    # 307 preserves method & body via build_redirect_request and strips cross-origin auth
    req307 = urllib.request.Request(
        "https://origin-a.example/post",
        data=b'{"x":1}',
        headers={"Authorization": "Bearer secret-307", "Content-Type": "application/json"},
        method="POST",
    )
    direct_req = handler.redirect_request(
        req307,
        _ExplodingFP(),
        307,
        "Temporary Redirect",
        {},
        "https://origin-b.example/post2",
    )
    assert direct_req is not None
    assert direct_req.get_method() == "POST"
    assert direct_req.data == b'{"x":1}'
    assert all(k.lower() != "authorization" for k in direct_req.headers)

    # When super().redirect_request returns None, http_error_302 returns None
    monkeypatch.setattr(urllib.request.HTTPRedirectHandler, "redirect_request", lambda *a, **k: None)
    assert (
        handler.http_error_302(
            req0,
            _ExplodingFP(),
            302,
            "Found",
            {"location": "https://origin-a.example/after"},
        )
        is None
    )

    # _build_opener attaches HTTPCookieProcessor when use_ephemeral_cookies=True
    opener = _build_opener(policy, pinned_targets={})
    assert any(isinstance(h, urllib.request.HTTPCookieProcessor) for h in opener.handlers)

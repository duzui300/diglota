from __future__ import annotations

import gzip
import http.server
import socket
import sys
import threading
import time
import urllib.request
import zlib
from email.utils import formatdate
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import net  # noqa: E402
from app.net import (  # noqa: E402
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
    thread = threading.Thread(target=server.serve_forever, daemon=True)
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

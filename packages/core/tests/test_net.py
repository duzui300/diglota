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
    thread = threading.Thread(target=server.serve_forever, daemon=True)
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
    thread = threading.Thread(target=server.serve_forever, daemon=True)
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


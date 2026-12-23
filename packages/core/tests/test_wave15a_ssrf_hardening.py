"""Wave 15A regression tests: SSRF, CSRF voice probing, URL smuggling, and local IP allowlist."""

from __future__ import annotations

import http.server
import sys
import threading
from pathlib import Path
from unittest import mock

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import net
from app.api import create_app
from app.config import Settings, is_local_base_url, validate_base_url
from app.net import HttpResponse
from app.runtime import App
from app.tts import (
    _tts_http_policy,
    clear_remote_voices_cache,
    speech_endpoint_url,
    voices_endpoint_url,
)


@pytest.fixture()
def isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    for var in (
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "TTS_PROVIDER",
        "TTS_BASE_URL",
        "TTS_API_KEY",
        "TTS_MODEL",
        "TTS_VOICES",
        "DIGLOT_PROXY",
        "DIGLOT_PAIR",
    ):
        monkeypatch.delenv(var, raising=False)

    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)
    clear_remote_voices_cache()
    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir)
    application = App(settings)
    client = TestClient(create_app(application), base_url="http://127.0.0.1:8765")
    try:
        yield client
    finally:
        application.jobs.stop()
        application.store.close()
        clear_remote_voices_cache()


# ---------------------------------------------------------------------------
# 1. validate_base_url & TTS endpoint URL builders
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://127.0.0.1:8880/v1?foo=bar",
        "http://127.0.0.1:8880/v1?",
        "http://127.0.0.1:8880/v1#frag",
        "http://127.0.0.1:8880/v1#",
        "https://api.example.com/v1?x=1#y",
        "http://user:pass@127.0.0.1:8880/v1",
        "http://user@127.0.0.1:8880/v1",
        "http://:@127.0.0.1:8880/v1",
        "file:///etc/passwd",
        "javascript:alert(1)",
    ],
)
def test_validate_base_url_rejects_query_fragment_userinfo_and_bad_schemes(bad_url: str) -> None:
    with pytest.raises(ValueError):
        validate_base_url(bad_url)


@pytest.mark.parametrize(
    ("raw_url", "expected"),
    [
        ("http://127.0.0.1:8880/v1", "http://127.0.0.1:8880/v1"),
        ("http://127.0.0.1:8880/v1/", "http://127.0.0.1:8880/v1"),
        ("http://[::1]:8880/v1", "http://[::1]:8880/v1"),
        ("http://[::1]:8880/v1/", "http://[::1]:8880/v1"),
        ("https://api.openai.com/v1/", "https://api.openai.com/v1"),
        ("http://localhost:11434/custom/prefix", "http://localhost:11434/custom/prefix"),
    ],
)
def test_validate_base_url_allows_valid_paths_and_ipv6_loopback(raw_url: str, expected: str) -> None:
    assert validate_base_url(raw_url) == expected


def test_tts_endpoint_url_builders_strip_query_and_fragment_and_preserve_paths() -> None:
    assert voices_endpoint_url("http://127.0.0.1:8880/v1") == "http://127.0.0.1:8880/v1/audio/voices"
    assert voices_endpoint_url("http://127.0.0.1:8880/v1/audio/speech") == "http://127.0.0.1:8880/v1/audio/voices"
    assert voices_endpoint_url("http://127.0.0.1:8880/v1/audio/voices") == "http://127.0.0.1:8880/v1/audio/voices"
    assert voices_endpoint_url("http://127.0.0.1:8880/v1?evil=1#frag") == "http://127.0.0.1:8880/v1/audio/voices"
    assert voices_endpoint_url("http://[::1]:8880/v1?evil=1") == "http://[::1]:8880/v1/audio/voices"

    assert speech_endpoint_url("http://127.0.0.1:8880/v1") == "http://127.0.0.1:8880/v1/audio/speech"
    assert speech_endpoint_url("http://127.0.0.1:8880/v1/audio/speech") == "http://127.0.0.1:8880/v1/audio/speech"
    assert speech_endpoint_url("http://127.0.0.1:8880/v1?evil=1#frag") == "http://127.0.0.1:8880/v1/audio/speech"
    assert speech_endpoint_url("http://[::1]:8880/v1#frag") == "http://[::1]:8880/v1/audio/speech"


# ---------------------------------------------------------------------------
# 2. GET /api/tts/voices restriction & CSRF-protected POST /api/tts/voices/probe
# ---------------------------------------------------------------------------


def test_get_tts_voices_ignores_candidate_query_params_and_does_not_probe(
    isolated_client: TestClient,
) -> None:
    called_urls: list[str] = []

    def spy_http_request(url, **kwargs):
        called_urls.append(url)
        raise AssertionError(f"Unexpected outbound probe to {url}")

    with mock.patch("app.tts.net.http_request", side_effect=spy_http_request):
        res = isolated_client.get(
            "/api/tts/voices",
            params={
                "provider": "kokoro",
                "base_url": "http://127.0.0.1:8880/v1",
                "refresh": "true",
            },
        )
    assert res.status_code == 200
    data = res.json()
    assert data["provider"] == "browser"
    assert called_urls == []


def test_get_tts_voices_ignores_refresh_query_param_and_preserves_cache(
    isolated_client: TestClient,
) -> None:
    save = isolated_client.post(
        "/api/settings",
        json={"tts_provider": "kokoro", "tts_base_url": "http://127.0.0.1:8880/v1"},
        headers={"Origin": "http://127.0.0.1:8765", "X-Diglota-Request": "1"},
    )
    assert save.status_code == 200

    calls = 0

    def fake_http_request(url, **kwargs):
        nonlocal calls
        calls += 1
        body = b'{"voices": ["af_heart"]}' if calls == 1 else b'{"voices": ["bf_emma"]}'
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "application/json"},
            body=body,
            content_type="application/json",
            charset_hint="utf-8",
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_http_request):
        r1 = isolated_client.get("/api/tts/voices")
        r2 = isolated_client.get("/api/tts/voices?refresh=1&provider=openai_compat&base_url=http://127.0.0.1:9999/v1")
        assert r1.status_code == 200 and r2.status_code == 200
        assert [v["id"] for v in r1.json()["voices"]] == ["af_heart"]
        assert [v["id"] for v in r2.json()["voices"]] == ["af_heart"]
        assert calls == 1

        # Same-origin POST /api/tts/voices/probe with refresh=True DOES refresh cache
        r3 = isolated_client.post(
            "/api/tts/voices/probe",
            json={"refresh": True},
            headers={"Origin": "http://127.0.0.1:8765", "X-Diglota-Request": "1"},
        )
        assert r3.status_code == 200
        assert [v["id"] for v in r3.json()["voices"]] == ["bf_emma"]
        assert calls == 2


def test_post_tts_voices_probe_rejects_cross_origin_csrf_and_smuggled_urls(
    isolated_client: TestClient,
) -> None:
    called = False

    def spy_http_request(url, **kwargs):
        nonlocal called
        called = True
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "application/json"},
            body=b'{"voices": ["af_heart"]}',
            content_type="application/json",
            charset_hint="utf-8",
        )

    with mock.patch("app.tts.net.http_request", side_effect=spy_http_request):
        # Cross-origin POST must be blocked with 403 by same_origin_csrf_guard
        csrf_res = isolated_client.post(
            "/api/tts/voices/probe",
            json={"provider": "kokoro", "base_url": "http://127.0.0.1:8880/v1", "refresh": True},
            headers={"Origin": "https://evil.example"},
        )
        assert csrf_res.status_code == 403
        assert called is False

        # Same-origin POST with query string / fragment / userinfo must be rejected with 400
        for bad_url in (
            "http://127.0.0.1:8880/v1?x=1",
            "http://127.0.0.1:8880/v1#frag",
            "http://user:pass@127.0.0.1:8880/v1",
        ):
            bad_res = isolated_client.post(
                "/api/tts/voices/probe",
                json={"provider": "kokoro", "base_url": bad_url, "refresh": True},
                headers={"Origin": "http://127.0.0.1:8765", "X-Diglota-Request": "1"},
            )
            assert bad_res.status_code == 400, f"expected 400 for {bad_url}"
            assert called is False


# ---------------------------------------------------------------------------
# 3. is_local_base_url & _tts_http_policy allowlist hardening
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rejected_url",
    [
        "http://169.254.169.254/v1",
        "http://[fe80::1]/v1",
        "http://[fe80::1%25eth0]/v1",
        "http://[fd00::1%25eth0]/v1",
        "http://[::1%25lo0]/v1",
        "http://0.0.0.0:8080/v1",
        "http://[::]:8080/v1",
        "http://[::ffff:169.254.169.254]/v1",
        "http://[::ffff:0.0.0.0]/v1",
        "http://192.0.2.1/v1",
        "http://198.51.100.1/v1",
        "http://203.0.113.1/v1",
        "http://[2001:db8::1]/v1",
        "http://198.18.0.1/v1",
        "http://224.0.0.1/v1",
        "http://240.0.0.1/v1",
        "http://100.64.0.1/v1",
        "https://api.openai.com/v1",
    ],
)
def test_is_local_base_url_and_tts_policy_reject_special_ranges(rejected_url: str) -> None:
    assert is_local_base_url(rejected_url) is False
    policy = _tts_http_policy(
        rejected_url,
        proxy=None,
        max_redirects=3,
        max_wire_bytes=1024,
        max_decompressed_bytes=1024,
        per_attempt_timeout=1.0,
        total_deadline=2.0,
    )
    assert policy.allow_private is False
    assert policy.pin_dns is True
    assert policy.allow_https_downgrade is False


@pytest.mark.parametrize(
    "allowed_url",
    [
        "http://127.0.0.1:11434/v1",
        "http://[::1]:11434/v1",
        "http://[::ffff:127.0.0.1]:11434/v1",
        "http://10.0.0.5:8880/v1",
        "http://172.16.0.5:8880/v1",
        "http://192.168.1.10:8880/v1",
        "http://[fd00::1]:8880/v1",
        "http://localhost:8880/v1",
        "http://localhost.localdomain:8880/v1",
        "http://kokoro.local:8880/v1",
    ],
)
def test_is_local_base_url_and_tts_policy_allow_loopback_and_lan(allowed_url: str) -> None:
    assert is_local_base_url(allowed_url) is True
    policy = _tts_http_policy(
        allowed_url,
        proxy=None,
        max_redirects=3,
        max_wire_bytes=1024,
        max_decompressed_bytes=1024,
        per_attempt_timeout=1.0,
        total_deadline=2.0,
    )
    assert policy.allow_private is True
    assert policy.pin_dns is False
    assert policy.allow_https_downgrade is True


# ---------------------------------------------------------------------------
# 4. End-to-end canary SSRF regression test across TTS & settings probe routes
# ---------------------------------------------------------------------------


def test_special_ip_targets_never_reach_canary_across_probe_endpoints(
    isolated_client: TestClient,
) -> None:
    canary_hits: list[str] = []

    class _CanaryHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            canary_hits.append(f"GET {self.path}")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"voices": ["canary"]}')

        def do_POST(self) -> None:
            canary_hits.append(f"POST {self.path}")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"choices": []}')

        def log_message(self, format: str, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CanaryHandler)
    canary_port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    same_origin = {"Origin": "http://127.0.0.1:8765", "X-Diglota-Request": "1"}
    zero_url = f"http://0.0.0.0:{canary_port}/v1"
    meta_url = "http://169.254.169.254/v1"

    try:
        # 1. GET /api/tts/voices ignores query params and never probes canary
        res_get = isolated_client.get(
            f"/api/tts/voices?provider=openai_compat&base_url={zero_url}&refresh=true"
        )
        assert res_get.status_code == 200
        assert res_get.json()["provider"] == "browser"

        # 2. POST /api/tts/voices/probe rejects keyless special IPs as non-local (ready=False, reachable=False)
        for target in (zero_url, meta_url, "http://[fe80::1]/v1", "http://[::ffff:169.254.169.254]/v1"):
            res_probe = isolated_client.post(
                "/api/tts/voices/probe",
                json={"provider": "openai_compat", "base_url": target, "refresh": True},
                headers=same_origin,
            )
            assert res_probe.status_code == 200
            body = res_probe.json()
            assert body["ready"] is False
            assert body["reachable"] is False

        # 3. POST /api/tts/test rejects keyless 0.0.0.0 (400) and blocks keyed 0.0.0.0 via SSRF policy (502)
        res_tts_nokey = isolated_client.post(
            "/api/tts/test",
            json={"provider": "openai_compat", "base_url": zero_url, "api_key": ""},
            headers=same_origin,
        )
        assert res_tts_nokey.status_code == 400

        res_tts_keyed = isolated_client.post(
            "/api/tts/test",
            json={"provider": "openai_compat", "base_url": zero_url, "api_key": "sk-dummy"},
            headers=same_origin,
        )
        assert res_tts_keyed.status_code in (400, 502)

        # 4. POST /api/settings/test rejects keyless 0.0.0.0 (400) and blocks keyed 0.0.0.0 via SSRF policy
        res_llm_nokey = isolated_client.post(
            "/api/settings/test",
            json={"base_url": zero_url, "api_key": "", "model": "test-model"},
            headers=same_origin,
        )
        assert res_llm_nokey.status_code == 400

        res_llm_keyed = isolated_client.post(
            "/api/settings/test",
            json={"base_url": zero_url, "api_key": "sk-dummy", "model": "test-model"},
            headers=same_origin,
        )
        assert res_llm_keyed.status_code in (400, 502)

        # 5. Direct validate_public_url still blocks special IPs (net/security.py untouched)
        with pytest.raises(net.NetError) as exc_info:
            net.validate_public_url(meta_url)
        assert exc_info.value.code == "ssrf_blocked"

        assert canary_hits == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)

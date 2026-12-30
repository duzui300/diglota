"""Tests for Wave 4A: Resilient Web Speech, run-aware bilingual scheduler, and pluggable TTS proxy."""

from __future__ import annotations

import http.server
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from app import net
from app import tts as tts_mod
from app.api import create_app
from app.config import Settings, is_local_base_url
from app.net import HttpResponse
from app.runtime import App
from app.tts import (
    OPENAI_DEFAULT_VOICES,
    REMOTE_VOICES_MAX_ENTRIES,
    REMOTE_VOICES_NEGATIVE_TTL_SECONDS,
    REMOTE_VOICES_TTL_SECONDS,
    TTSDiskCache,
    clear_remote_voices_cache,
    fetch_remote_voices,
    synthesize_speech,
)

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def _reset_remote_voices_cache():
    clear_remote_voices_cache()
    yield
    clear_remote_voices_cache()


def _make_client(tmp_path: Path) -> tuple[TestClient, App]:
    settings = Settings(
        corpus_dir=ROOT / "corpus",
        data_dir=tmp_path / "data",
        llm_base_url="",
        llm_api_key="",
        llm_model="",
        tts_provider="browser",
        tts_base_url="",
        tts_api_key="",
        tts_model="",
        tts_voices="",
    )
    application = App(settings)
    application.library.refresh()
    client = TestClient(create_app(application))
    return client, application


def test_tts_disk_cache_lru_hit_miss_eviction_and_clear(tmp_path: Path):
    # Minimum max_bytes is 64 KB
    cache = TTSDiskCache(tmp_path / "tts_cache", max_bytes=64 * 1024)
    assert cache.get("missing") is None

    chunk_a = b"A" * (30 * 1024)
    chunk_b = b"B" * (30 * 1024)
    chunk_c = b"C" * (30 * 1024)

    p_a = cache.put("key_a", chunk_a, "audio/mpeg")
    # Make key_a noticeably older than key_b
    old_ts = time.time() - 120
    os.utime(p_a, (old_ts, old_ts))

    p_b = cache.put("key_b", chunk_b, "audio/mpeg")
    mid_ts = time.time() - 60
    os.utime(p_b, (mid_ts, mid_ts))

    # Access key_a so key_b becomes the least-recently-used entry
    hit_a = cache.get("key_a")
    assert hit_a == (chunk_a, "audio/mpeg")

    # Inserting key_c exceeds 64 KB -> key_b should be evicted, key_a kept
    cache.put("key_c", chunk_c, "audio/mpeg")
    assert cache.get("key_b") is None
    assert cache.get("key_a") is not None
    assert cache.get("key_c") is not None

    stats = cache.stats()
    assert stats["files"] == 2
    assert stats["bytes"] == 60 * 1024

    cleared = cache.clear()
    assert cleared["cleared_files"] == 2
    assert cache.stats()["files"] == 0
    assert cache.stats()["bytes"] == 0


def test_tts_disk_cache_counters_overwrite_lazy_init_and_no_iterdir(tmp_path: Path):
    cache_dir = tmp_path / "tts_cache_perf"
    cache_dir.mkdir(parents=True)
    # Pre-populate directory before creating TTSDiskCache to verify lazy init
    (cache_dir / "existing_a.mp3").write_bytes(b"A" * 1024)
    (cache_dir / "existing_b.mp3").write_bytes(b"B" * 2048)
    (cache_dir / ".hidden.tmp").write_bytes(b"X" * 512)

    cache = TTSDiskCache(cache_dir, max_bytes=64 * 1024)
    assert cache.stats() == {"files": 2, "bytes": 3072, "max_bytes": 64 * 1024}

    # Once initialized, put() and stats() below max_bytes must NOT call iterdir()
    with mock.patch.object(Path, "iterdir", side_effect=AssertionError("unexpected iterdir() scan")):
        cache.put("key_new", b"C" * 4096, "audio/mpeg")
        assert cache.stats() == {"files": 3, "bytes": 7168, "max_bytes": 64 * 1024}

        # Overwriting an existing key adjusts total bytes by delta without incrementing file count
        cache.put("key_new", b"D" * 1000, "audio/mpeg")
        assert cache.stats() == {"files": 3, "bytes": 4072, "max_bytes": 64 * 1024}

        cache.put("key_new", b"E" * 5000, "audio/mpeg")
        assert cache.stats() == {"files": 3, "bytes": 8072, "max_bytes": 64 * 1024}

    # External deletion of cache_dir resets counters cleanly in stats()
    shutil.rmtree(cache_dir)
    assert cache.stats() == {"files": 0, "bytes": 0, "max_bytes": 64 * 1024}

    # Subsequent put recreates directory and tracks accurately without scanning
    cache.put("after_delete", b"F" * 512, "audio/mpeg")
    assert cache.stats() == {"files": 1, "bytes": 512, "max_bytes": 64 * 1024}


def test_tts_http_policy_scopes_private_access_to_local_urls():
    captured_policies = []

    def fake_http_request(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        captured_policies.append((method, url, policy))
        if url.endswith("/audio/voices"):
            return HttpResponse(
                url=url,
                status=200,
                headers={"content-type": "application/json"},
                body=b'{"voices": ["v1"]}',
                content_type="application/json",
                charset_hint="utf-8",
            )
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "audio/mpeg"},
            body=b"ID3-audio",
            content_type="audio/mpeg",
            charset_hint=None,
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_http_request):
        # 1. Remote endpoint without proxy -> allow_private=False, pin_dns=True
        synthesize_speech(
            base_url="https://remote-tts.example/v1",
            api_key="sk-test-remote",
            model="tts-1",
            voice="alloy",
            text="hello",
            provider="openai_compat",
        )
        fetch_remote_voices(
            base_url="https://remote-tts.example/v1",
            api_key="sk-test-remote",
            provider="openai_compat",
        )

        # 2. Remote endpoint with proxy -> allow_private=False, pin_dns=False, proxy preserved
        synthesize_speech(
            base_url="https://remote-tts.example/v1",
            api_key="sk-test-remote",
            model="tts-1",
            voice="alloy",
            text="hello proxy",
            provider="openai_compat",
            proxy="http://proxy.example:8080",
        )

        # 3. Local endpoint even with proxy set -> allow_private=True, pin_dns=False, proxy=None
        synthesize_speech(
            base_url="http://localhost:8880/v1",
            api_key="",
            model="kokoro",
            voice="af_heart",
            text="hello local",
            provider="kokoro",
            proxy="http://proxy.example:8080",
        )

    assert len(captured_policies) == 4
    remote_speak_policy = captured_policies[0][2]
    assert remote_speak_policy.allow_private is False
    assert remote_speak_policy.pin_dns is True
    assert remote_speak_policy.proxy is None
    assert remote_speak_policy.allow_https_downgrade is False
    assert remote_speak_policy.strip_auth_on_cross_origin is True
    assert remote_speak_policy.reject_post_body_drop_redirect is True

    remote_voices_policy = captured_policies[1][2]
    assert remote_voices_policy.allow_private is False
    assert remote_voices_policy.pin_dns is True
    assert remote_voices_policy.proxy is None
    assert remote_voices_policy.allow_https_downgrade is False

    remote_proxy_policy = captured_policies[2][2]
    assert remote_proxy_policy.allow_private is False
    assert remote_proxy_policy.pin_dns is False
    assert remote_proxy_policy.proxy == "http://proxy.example:8080"

    local_policy = captured_policies[3][2]
    assert local_policy.allow_private is True
    assert local_policy.pin_dns is False
    assert local_policy.proxy is None
    assert local_policy.allow_https_downgrade is True


def test_tts_ssrf_blocks_307_redirect_to_loopback_across_endpoints(tmp_path: Path, monkeypatch):
    sink_hits: list[tuple[str, str]] = []
    mock_hits: list[tuple[str, str]] = []

    class SinkHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            sink_hits.append(("GET", self.path))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ssrf-reached")

        def do_POST(self):
            sink_hits.append(("POST", self.path))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ssrf-reached")

        def log_message(self, format, *args):
            pass

    sink_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SinkHandler)
    sink_port = sink_server.server_address[1]
    sink_thread = threading.Thread(target=sink_server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    sink_thread.start()

    class RedirectTTSHandler(http.server.BaseHTTPRequestHandler):
        def _redirect(self, method: str):
            mock_hits.append((method, self.path))
            length = int(self.headers.get("Content-Length") or "0")
            if length > 0:
                self.rfile.read(length)
            self.send_response(307)
            self.send_header("Location", f"http://127.0.0.1:{sink_port}/ssrf-probe-marker")
            self.end_headers()

        def do_GET(self):
            self._redirect("GET")

        def do_POST(self):
            self._redirect("POST")

        def log_message(self, format, *args):
            pass

    mock_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RedirectTTSHandler)
    mock_port = mock_server.server_address[1]
    mock_thread = threading.Thread(target=mock_server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    mock_thread.start()

    pinned_ip = "93.184.216.34"
    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect

    def fake_getaddrinfo(host, port, *args, **kwargs):
        if host == "remote-tts.example":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (pinned_ip, int(port)))]
        return real_getaddrinfo(host, port, *args, **kwargs)

    def fake_connect(sock, addr):
        if addr == (pinned_ip, mock_port):
            return real_connect(sock, ("127.0.0.1", mock_port))
        return real_connect(sock, addr)

    monkeypatch.setattr(net.socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", fake_connect)

    try:
        remote_base_url = f"http://remote-tts.example:{mock_port}/v1"
        assert not is_local_base_url(remote_base_url)

        client, _app = _make_client(tmp_path)
        save_res = client.post(
            "/api/settings",
            json={
                "tts_provider": "openai_compat",
                "tts_base_url": remote_base_url,
                "tts_api_key": "test-key-inert",
                "tts_model": "tts-1",
            },
        )
        assert save_res.status_code == 200

        test_res = client.post(
            "/api/tts/test",
            json={
                "provider": "openai_compat",
                "base_url": remote_base_url,
                "api_key": "test-key-inert",
                "model": "tts-1",
                "text": "hello",
            },
        )
        assert test_res.status_code == 502

        speak_res = client.post(
            "/api/tts/speak",
            json={"text": "hello", "role": "target", "speed": 1.0},
        )
        assert speak_res.status_code == 502

        voices_res = client.get("/api/tts/voices")
        assert voices_res.status_code == 200
        assert voices_res.json()["voices"] == [dict(v) for v in OPENAI_DEFAULT_VOICES]

        assert len(mock_hits) == 3
        assert len(sink_hits) == 0
    finally:
        mock_server.shutdown()
        mock_server.server_close()
        sink_server.shutdown()
        sink_server.server_close()


def test_tts_voices_ttl_cache_refresh_negative_cache_and_isolation(tmp_path: Path, monkeypatch):
    client, _app = _make_client(tmp_path)
    client.post(
        "/api/settings",
        json={
            "tts_provider": "kokoro",
            "tts_base_url": "http://localhost:8880/v1",
            "tts_model": "kokoro",
        },
    )

    clock = [1000.0]
    monkeypatch.setattr(tts_mod.time, "monotonic", lambda: clock[0])

    upstream_calls = []
    mode = ["ok_v1"]

    def fake_http_request(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        upstream_calls.append((url, headers.get("Authorization", "") if headers else ""))
        if mode[0] == "fail":
            raise net.NetError("upstream unreachable")
        payload = b'{"voices": ["ef_dora", "af_heart"]}' if mode[0] == "ok_v1" else b'{"voices": ["bf_emma"]}'
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "application/json"},
            body=payload,
            content_type="application/json",
            charset_hint="utf-8",
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_http_request):
        # 3 consecutive GET /api/tts/voices calls -> only 1 upstream call
        r1 = client.get("/api/tts/voices")
        r2 = client.get("/api/tts/voices")
        r3 = client.get("/api/tts/voices")
        assert r1.status_code == r2.status_code == r3.status_code == 200
        assert [v["id"] for v in r1.json()["voices"]] == ["ef_dora", "af_heart"]
        assert [v["id"] for v in r3.json()["voices"]] == ["ef_dora", "af_heart"]
        assert len(upstream_calls) == 1

        # POST /api/tts/voices/probe with refresh=True bypasses cache and updates cached voices
        mode[0] = "ok_v2"
        r_ref = client.post("/api/tts/voices/probe", json={"refresh": True})
        assert r_ref.status_code == 200
        assert [v["id"] for v in r_ref.json()["voices"]] == ["bf_emma"]
        assert len(upstream_calls) == 2

        # Subsequent normal call serves refreshed cache without upstream I/O
        r_cached = client.get("/api/tts/voices")
        assert [v["id"] for v in r_cached.json()["voices"]] == ["bf_emma"]
        assert len(upstream_calls) == 2

        # POST /api/tts/cache/clear clears remote voice cache too
        c_res = client.post("/api/tts/cache/clear")
        assert c_res.status_code == 200
        mode[0] = "ok_v1"
        r_after_clear = client.get("/api/tts/voices")
        assert [v["id"] for v in r_after_clear.json()["voices"]] == ["ef_dora", "af_heart"]
        assert len(upstream_calls) == 3

        # Positive TTL expiration triggers fresh fetch
        clock[0] += REMOTE_VOICES_TTL_SECONDS + 1.0
        mode[0] = "ok_v2"
        r_expired = client.get("/api/tts/voices")
        assert [v["id"] for v in r_expired.json()["voices"]] == ["bf_emma"]
        assert len(upstream_calls) == 4

        # Negative caching on upstream failure
        clear_remote_voices_cache()
        mode[0] = "fail"
        f1 = client.get("/api/tts/voices")
        f2 = client.get("/api/tts/voices")
        assert f1.json()["voices"] == [dict(v) for v in OPENAI_DEFAULT_VOICES]
        assert f2.json()["voices"] == [dict(v) for v in OPENAI_DEFAULT_VOICES]
        assert len(upstream_calls) == 5

        # Negative cache expires after REMOTE_VOICES_NEGATIVE_TTL_SECONDS
        clock[0] += REMOTE_VOICES_NEGATIVE_TTL_SECONDS + 1.0
        mode[0] = "ok_v1"
        f3 = client.get("/api/tts/voices")
        assert [v["id"] for v in f3.json()["voices"]] == ["ef_dora", "af_heart"]
        assert len(upstream_calls) == 6

        # Mutation safety: mutating returned list does not corrupt cached entry
        got = fetch_remote_voices(base_url="http://localhost:8880/v1", api_key="", provider="kokoro")
        got[0]["id"] = "mutated"
        got_again = fetch_remote_voices(base_url="http://localhost:8880/v1", api_key="", provider="kokoro")
        assert got_again[0]["id"] == "ef_dora"

        # Key isolation across provider, URL, and API key (and secret is hashed, not raw)
        calls_before = len(upstream_calls)
        fetch_remote_voices(base_url="http://localhost:8880/v1", api_key="secret-alpha", provider="kokoro")
        fetch_remote_voices(base_url="http://localhost:8880/v1", api_key="secret-beta", provider="kokoro")
        fetch_remote_voices(base_url="http://localhost:8880/v1", api_key="secret-alpha", provider="openedai")
        fetch_remote_voices(base_url="http://localhost:8881/v1", api_key="secret-alpha", provider="kokoro")
        assert len(upstream_calls) == calls_before + 4
        assert all("secret-alpha" not in str(k) and "secret-beta" not in str(k) for k in tts_mod._VOICES_CACHE)

        # Bounded eviction caps _VOICES_CACHE at REMOTE_VOICES_MAX_ENTRIES
        for idx in range(REMOTE_VOICES_MAX_ENTRIES + 10):
            fetch_remote_voices(
                base_url=f"http://localhost:{9000 + idx}/v1",
                api_key="",
                provider="kokoro",
            )
        assert len(tts_mod._VOICES_CACHE) <= REMOTE_VOICES_MAX_ENTRIES


def test_tts_voices_concurrent_request_coalescing():
    started = threading.Event()
    release = threading.Event()
    upstream_calls = []

    def slow_http_request(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        upstream_calls.append(url)
        started.set()
        release.wait(timeout=5.0)
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "application/json"},
            body=b'{"voices": ["coalesced_voice"]}',
            content_type="application/json",
            charset_hint="utf-8",
        )

    results: list[list[dict[str, str]]] = []
    errors: list[BaseException] = []

    def worker():
        try:
            results.append(
                fetch_remote_voices(
                    base_url="http://localhost:8880/v1",
                    api_key="",
                    provider="kokoro",
                )
            )
        except BaseException as exc:
            errors.append(exc)

    with mock.patch("app.tts.net.http_request", side_effect=slow_http_request):
        t1 = threading.Thread(target=worker)
        t1.start()
        assert started.wait(timeout=3.0)

        waiters = [threading.Thread(target=worker) for _ in range(4)]
        for t in waiters:
            t.start()
        time.sleep(0.05)
        release.set()
        t1.join(timeout=5.0)
        for t in waiters:
            t.join(timeout=5.0)

    assert not errors
    assert len(upstream_calls) == 1
    assert len(results) == 5
    for res in results:
        assert [v["id"] for v in res] == ["coalesced_voice"]


def test_tts_settings_masking_origin_clear_and_voices(tmp_path: Path):
    client, _app = _make_client(tmp_path)

    res = client.get("/api/settings")
    assert res.status_code == 200
    assert res.json()["tts"]["provider"] == "browser"
    assert res.json()["tts"]["ready"] is True

    # Save OpenAI TTS with API key and per-pair voice override
    res = client.post(
        "/api/settings",
        json={
            "tts_provider": "openai",
            "tts_base_url": "https://api.openai.com/v1",
            "tts_model": "tts-1",
            "tts_api_key": "sk-secret-tts-key-9999",
            "tts_voices": {"en-es": {"target": "nova", "base": "alloy"}},
        },
    )
    assert res.status_code == 200
    tts = res.json()["tts"]
    assert tts["provider"] == "openai"
    assert tts["ready"] is True
    assert tts["key_set"] is True
    assert "sk-secret-tts-key-9999" not in str(tts)
    assert tts["key_hint"] == "sk-…9999"
    assert tts["voices"] == {"openai": {"en": "alloy", "es": "nova"}}

    # Switching to a different origin without supplying a key clears the old key
    res2 = client.post(
        "/api/settings",
        json={
            "tts_provider": "kokoro",
            "tts_base_url": "http://localhost:8880/v1",
            "tts_model": "kokoro",
        },
    )
    assert res2.status_code == 200
    tts2 = res2.json()["tts"]
    assert tts2["provider"] == "kokoro"
    assert tts2["local"] is True
    assert tts2["ready"] is True  # localhost does not require API key
    assert tts2["key_set"] is False


def test_tts_speak_caches_on_disk_and_voices_and_test_routes(tmp_path: Path):
    client, _app = _make_client(tmp_path)

    # Configure local Kokoro-FastAPI endpoint (no key required)
    client.post(
        "/api/settings",
        json={
            "tts_provider": "kokoro",
            "tts_base_url": "http://localhost:8880/v1",
            "tts_model": "kokoro",
            "tts_voices": {"en-es": {"target": "ef_dora"}},
        },
    )

    fake_audio = b"ID3-fake-mp3-audio-bytes"
    upstream_calls = []

    def fake_http_request(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        upstream_calls.append((method, url, body))
        if url.endswith("/audio/voices"):
            return HttpResponse(
                url=url,
                status=200,
                headers={"content-type": "application/json"},
                body=b'{"voices": ["ef_dora", "af_heart"]}',
                content_type="application/json",
                charset_hint="utf-8",
            )
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "audio/mpeg"},
            body=fake_audio,
            content_type="audio/mpeg",
            charset_hint=None,
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_http_request):
        # 1. GET /api/tts/voices discovers remote voices
        v_res = client.get("/api/tts/voices")
        assert v_res.status_code == 200
        v_data = v_res.json()
        assert v_data["provider"] == "kokoro"
        assert [v["id"] for v in v_data["voices"]] == ["ef_dora", "af_heart"]

        # 2. First POST /api/tts/speak is a cache miss -> hits upstream
        s1 = client.post("/api/tts/speak", json={"text": "Hola mundo", "role": "target", "speed": 1.0})
        assert s1.status_code == 200
        assert s1.content == fake_audio
        assert s1.headers["x-tts-cache"] == "miss"
        speak_calls_after_first = [c for c in upstream_calls if c[1].endswith("/audio/speech")]
        assert len(speak_calls_after_first) == 1

        # 3. Second identical POST /api/tts/speak is a cache hit -> zero new upstream calls
        s2 = client.post("/api/tts/speak", json={"text": "Hola mundo", "role": "target", "speed": 1.0})
        assert s2.status_code == 200
        assert s2.content == fake_audio
        assert s2.headers["x-tts-cache"] == "hit"
        speak_calls_after_second = [c for c in upstream_calls if c[1].endswith("/audio/speech")]
        assert len(speak_calls_after_second) == 1

        # 4. POST /api/tts/test synthesizes a sample
        t_res = client.post(
            "/api/tts/test",
            json={"provider": "kokoro", "base_url": "http://localhost:8880/v1", "model": "kokoro"},
        )
        assert t_res.status_code == 200
        assert t_res.content == fake_audio
        assert "x-tts-latency-ms" in t_res.headers

        # 5. Clear cache empties disk cache
        c_res = client.post("/api/tts/cache/clear")
        assert c_res.status_code == 200
        assert c_res.json()["cleared_files"] == 1

    # Missing API key on remote cloud URL returns 400
    bad_test = client.post(
        "/api/tts/test",
        json={"provider": "openai", "base_url": "https://api.openai.com/v1", "model": "tts-1"},
    )
    assert bad_test.status_code == 400


def test_wave4a_js_speech_and_language_regressions():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")

    script = """
import assert from 'node:assert/strict';

const storage = new Map();
globalThis.localStorage = {
  getItem: (k) => (storage.has(k) ? storage.get(k) : null),
  setItem: (k, v) => storage.set(k, String(v)),
  removeItem: (k) => storage.delete(k),
};

class FakeClassList {
  constructor(initial = []) { this.set = new Set(initial); }
  add(...cls) { cls.forEach((c) => this.set.add(c)); }
  remove(...cls) { cls.forEach((c) => this.set.delete(c)); }
  toggle(c, force) {
    const on = force === undefined ? !this.set.has(c) : Boolean(force);
    if (on) this.set.add(c); else this.set.delete(c);
    return on;
  }
  contains(c) { return this.set.has(c); }
}

class FakeEl {
  constructor(tag, classes = [], text = '', children = []) {
    this.tagName = tag.toUpperCase();
    this.classList = new FakeClassList(classes);
    this._text = text;
    this.children = children;
    this.dataset = {};
    this.attrs = {};
  }
  get textContent() {
    if (this.children.length) return this.children.map((c) => c.textContent).join('');
    return this._text;
  }
  set textContent(v) { this._text = String(v); this.children = []; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  querySelectorAll(sel) {
    const out = [];
    const wantClasses = sel.split(',').map((s) => s.trim()).filter(Boolean);
    const matches = (el) => wantClasses.some((s) => {
      if (s.startsWith('.')) return el.classList.contains(s.slice(1));
      return el.tagName.toLowerCase() === s.toLowerCase();
    });
    const walk = (node) => {
      for (const ch of node.children) {
        if (matches(ch)) out.push(ch);
        walk(ch);
      }
    };
    walk(this);
    return out;
  }
  cloneNode() {
    const clonedChildren = this.children.map((c) => c.cloneNode(true));
    const clone = new FakeEl(this.tagName, [...this.classList.set], this._text, clonedChildren);
    clone.remove = () => { clone._removed = true; };
    return clone;
  }
  scrollIntoView() {}
}

// Patch extractPlainText compatibility: cloneNode + remove()
const origClone = FakeEl.prototype.cloneNode;
FakeEl.prototype.cloneNode = function cloneNode() {
  const clonedChildren = this.children.map((c) => c.cloneNode(true));
  const clone = new FakeEl(this.tagName, [...this.classList.set], this._text, clonedChildren);
  const attachRemove = (parent) => {
    parent.children.forEach((ch) => {
      ch.remove = () => {
        const idx = parent.children.indexOf(ch);
        if (idx >= 0) parent.children.splice(idx, 1);
      };
      attachRemove(ch);
    });
  };
  attachRemove(clone);
  return clone;
};

const toasts = [];
const toastHost = {
  append(el) { toasts.push({ text: el.textContent, kind: el.className }); },
};

const proseSentences = [];
globalThis.document = {
  body: { classList: new FakeClassList(), appendChild() {} },
  documentElement: { lang: 'en', dataset: {}, style: { setProperty() {} } },
  getElementById: () => null,
  querySelector: (sel) => (sel === '#toasts' ? toastHost : null),
  querySelectorAll: (sel) => (sel === '#prose .sent' ? proseSentences : []),
  createElement: (tag) => ({
    tagName: tag.toUpperCase(),
    className: '',
    textContent: '',
    style: {},
    setAttribute() {},
    remove() {},
  }),
};

globalThis.SpeechSynthesisUtterance = class {
  constructor(text) {
    this.text = text;
    this.lang = '';
    this.voice = null;
    this.rate = 1;
    this.onend = null;
    this.onerror = null;
    this.onboundary = null;
  }
};

let voices = [];
let speaking = false;
let pending = false;
let cancelCount = 0;
const spoken = [];
const synthListeners = new Map();
const winListeners = new Map();

globalThis.window = {
  addEventListener(evt, fn) {
    if (!winListeners.has(evt)) winListeners.set(evt, []);
    winListeners.get(evt).push(fn);
  },
  dispatchEvent(evt) {
    for (const fn of winListeners.get(evt.type) || []) fn(evt);
  },
  speechSynthesis: {
    get speaking() { return speaking; },
    get pending() { return pending; },
    paused: false,
    getVoices: () => voices,
    cancel: () => { cancelCount += 1; speaking = false; pending = false; },
    pause: () => {},
    resume: () => {},
    speak: (u) => {
      speaking = true;
      spoken.push(u);
    },
    addEventListener(evt, fn) {
      if (!synthListeners.has(evt)) synthListeners.set(evt, []);
      synthListeners.get(evt).push(fn);
    },
    removeEventListener(evt, fn) {
      const list = synthListeners.get(evt) || [];
      const idx = list.indexOf(fn);
      if (idx >= 0) list.splice(idx, 1);
    },
  },
};

const {
  pickVoiceFor,
  setLanguagePair,
  setVoiceOverride,
} = await import('./packages/ui/static/js/lib/language.js');
const {
  RATE_STEPS,
  chunkTextForSpeech,
  getActiveUtterance,
  initSpeech,
  pauseReading,
  readAloud,
  reader,
  refreshVoices,
  resolveSpeakRole,
  resumeReading,
  sentenceRuns,
  speak,
  stepReadRate,
  stepReading,
  stopReading,
  syncTtsConfig,
} = await import('./packages/ui/static/js/lib/speech.js');

// 1. RATE_STEPS expanded
assert.deepEqual(RATE_STEPS, [0.6, 0.75, 0.9, 1.0, 1.2, 1.5]);

// 2. pickVoiceFor quality ranking & per-pair override
const testVoices = [
  { name: 'Spanish Compact', lang: 'es-ES', voiceURI: 'es-compact', localService: true },
  { name: 'Microsoft Dalia Online (Natural)', lang: 'es-MX', voiceURI: 'es-mx-natural', localService: false },
  { name: 'English Compact', lang: 'en-US', voiceURI: 'en-compact', localService: true },
  { name: 'Microsoft Aria Online (Natural)', lang: 'en-US', voiceURI: 'en-us-natural', localService: false },
];
assert.equal(pickVoiceFor(testVoices, 'target').voiceURI, 'es-mx-natural');
assert.equal(pickVoiceFor(testVoices, 'base').voiceURI, 'en-us-natural');
setVoiceOverride('target', 'es-compact');
assert.equal(pickVoiceFor(testVoices, 'target').voiceURI, 'es-compact');
setVoiceOverride('target', '');

// 3. Synchronous user-gesture speak() on cold load (empty voices) + background voiceschanged resolution
initSpeech();
voices = [];
speak('hola');
assert.equal(spoken.length, 1); // speaks synchronously within user gesture
assert.equal(spoken[0].voice, null);
assert.equal(spoken[0].lang, 'es-ES');
assert.equal(getActiveUtterance(), spoken[0]); // retained against GC
spoken[0].onend();
assert.equal(getActiveUtterance(), null); // released on onend
speaking = false;
voices = testVoices;
for (const fn of [...(synthListeners.get('voiceschanged') || [])]) fn();
await new Promise((r) => setTimeout(r, 15));
speak('hola otra vez');
assert.equal(spoken.length, 2);
assert.equal(spoken[1].voice.voiceURI, 'es-mx-natural');
spoken[1].onend();

// 4. Deferred cancel when speaking is active
speaking = true;
const beforeSpeak = spoken.length;
speak('buenos días');
assert.equal(spoken.length, beforeSpeak); // deferred until macrotask
await new Promise((r) => setTimeout(r, 60));
assert.equal(spoken.length, beforeSpeak + 1);
assert.equal(spoken[spoken.length - 1].text, 'buenos días');
spoken[spoken.length - 1].onend();

// 5. speak('auto') role resolution + reader.rate
assert.equal(resolveSpeakRole('el perro corre', 'auto'), 'target');
assert.equal(resolveSpeakRole('the dog runs', 'auto'), 'base');
stepReadRate(-1); // 1.0 -> 0.9
assert.equal(reader.rate, 0.9);
speaking = false;
speak('the dog runs', 'auto');
const baseUtt = spoken[spoken.length - 1];
assert.equal(baseUtt.voice.voiceURI, 'en-us-natural');
assert.ok(Math.abs(baseUtt.rate - 0.9) < 0.01);
baseUtt.onend();

// 6. CJK sentenceRuns: zero ASCII spaces, punctuation merged/skipped, ruby <rt> stripped
setLanguagePair({
  id: 'en-ja',
  label: 'English → Japanese',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, tts_locales: ['en-US'] },
  target: { code: 'ja', name: 'Japanese', script: 'kana', word_spaced: false, tts_locales: ['ja-JP'] },
});
const jaSent = new FakeEl('span', ['sent'], '', [
  new FakeEl('button', ['sent-play'], '▸'),
  new FakeEl('span', ['es'], '', [
    new FakeEl('ruby', [], '', [
      new FakeEl('span', [], '東京'),
      new FakeEl('rt', ['reading-aid'], 'とうきょう'),
    ]),
  ]),
  new FakeEl('span', ['es'], 'に行く'),
  new FakeEl('span', ['es'], '。'),
]);
const jaRuns = sentenceRuns(jaSent);
assert.equal(jaRuns.length, 1);
assert.equal(jaRuns[0].text, '東京に行く。');
assert.equal(jaRuns[0].text.includes(' '), false);

// Punctuation-only sentence produces zero runs
const punctSent = new FakeEl('span', ['sent'], '', [
  new FakeEl('span', ['en'], '...'),
]);
assert.equal(sentenceRuns(punctSent).length, 0);

// 7. Long text chunking
const longText = 'Uno, dos, tres, cuatro, cinco. '.repeat(12);
const chunks = chunkTextForSpeech(longText, { role: 'base', maxChars: 90 });
assert.ok(chunks.length >= 4);
assert.ok(chunks.every((c) => c.text.length <= 90));

// 8. Mid-sentence runIndex resume, onboundary word highlight, and error pausing + toast
setLanguagePair({
  id: 'en-es',
  label: 'English → Spanish',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, tts_locales: ['en-US'] },
  target: { code: 'es', name: 'Spanish', script: 'latin', word_spaced: true, tts_locales: ['es-ES', 'es-MX'] },
});
refreshVoices();
const w1 = new FakeEl('span', ['w'], 'gato');
const w2 = new FakeEl('span', ['w'], 'negro');
const esSpan = new FakeEl('span', ['es'], '', [w1, new FakeEl('span', [], ' '), w2]);
const enSpan = new FakeEl('span', ['en'], 'sleeps');
const biSent = new FakeEl('span', ['sent'], '', [esSpan, enSpan]);
proseSentences.push(biSent);

speaking = false;
const readPromise = readAloud(biSent);
await new Promise((r) => setTimeout(r, 20));
assert.equal(reader.state, 'playing');
assert.equal(reader.runIndex, 0);
assert.equal(esSpan.classList.contains('speaking-run'), true);

// Fire onboundary on second word ('negro' starts at index 5)
const u1 = spoken[spoken.length - 1];
u1.onboundary({ name: 'word', charIndex: 5 });
assert.equal(w2.classList.contains('speaking-word'), true);

// Advance to second run
u1.onend();
await new Promise((r) => setTimeout(r, 20));
assert.equal(reader.runIndex, 1);
assert.equal(enSpan.classList.contains('speaking-run'), true);

// Pause and resume must resume at runIndex 1 (not 0)
pauseReading();
assert.equal(reader.state, 'paused');
assert.equal(reader.runIndex, 1);
assert.equal(enSpan.classList.contains('speaking-run'), false);

const resumePromise = resumeReading();
await new Promise((r) => setTimeout(r, 20));
assert.equal(reader.runIndex, 1);
const u2 = spoken[spoken.length - 1];
assert.equal(u2.text, 'sleeps');

// Real synthesis error triggers one fallback voice retry; if fallback also fails, pauses and shows error toast
const toastsBefore = toasts.length;
const spokenBeforeErr = spoken.length;
u2.onerror({ error: 'synthesis-failed' });
await new Promise((r) => setTimeout(r, 60));
assert.equal(spoken.length, spokenBeforeErr + 1);
const u2Fallback = spoken[spoken.length - 1];
assert.equal(u2Fallback.voice?.voiceURI, 'en-compact');
u2Fallback.onerror({ error: 'synthesis-failed' });
await new Promise((r) => setTimeout(r, 20));
assert.equal(reader.state, 'paused');
assert.equal(reader.index, 0);
assert.equal(reader.node, biSent);
assert.ok(toasts.slice(toastsBefore).some((t) => t.kind.includes('err')));

// 9. beforeunload cancels active speech
const cancelsBefore = cancelCount;
for (const fn of winListeners.get('beforeunload') || []) fn();
assert.ok(cancelCount > cancelsBefore);
assert.equal(reader.state, 'idle');

await readPromise;
await resumePromise;

// 10. Neural TTS: per-slot AbortControllers, cacheGeneration guards, blob revocation, and prefetch promotion
let blobCounter = 0;
const createdBlobUrls = [];
const revokedBlobUrls = [];
URL.createObjectURL = () => {
  blobCounter += 1;
  const url = `blob:tts-${blobCounter}`;
  createdBlobUrls.push(url);
  return url;
};
URL.revokeObjectURL = (url) => {
  revokedBlobUrls.push(url);
};

const audioInstances = [];
globalThis.Audio = class FakeAudio {
  constructor(src) {
    this.src = src;
    this.onended = null;
    this.onerror = null;
    this.paused = false;
    audioInstances.push(this);
  }
  play() { return Promise.resolve(); }
  pause() { this.paused = true; }
};

let fetchMode = 'respect-abort';
let inflightCount = 0;
let maxConcurrentInflight = 0;
let completedFetchCount = 0;
const fetchLog = [];

globalThis.fetch = (url, opts = {}) => {
  const body = JSON.parse(opts.body || '{}');
  const signal = opts.signal;
  assert.ok(signal, 'fetch /api/tts/speak must receive an AbortSignal');
  inflightCount += 1;
  if (inflightCount > maxConcurrentInflight) maxConcurrentInflight = inflightCount;

  const rec = {
    id: fetchLog.length + 1,
    url,
    text: body.text,
    role: body.role,
    speed: body.speed,
    signal,
    settled: false,
    aborted: false,
    completed: false,
    resolve: null,
    reject: null,
  };
  fetchLog.push(rec);

  const decrement = () => {
    if (!rec.settled) {
      rec.settled = true;
      inflightCount -= 1;
    }
  };

  return new Promise((resolve, reject) => {
    rec.resolve = (res) => {
      decrement();
      rec.completed = true;
      completedFetchCount += 1;
      resolve(res);
    };
    rec.reject = (err) => {
      decrement();
      reject(err);
    };
    const onAbort = () => {
      rec.aborted = true;
      if (fetchMode === 'respect-abort' && !rec.settled) {
        const err = new Error('The operation was aborted.');
        err.name = 'AbortError';
        rec.reject(err);
      }
    };
    if (signal.aborted) {
      onAbort();
    } else if (typeof signal.addEventListener === 'function') {
      signal.addEventListener('abort', onAbort, { once: true });
    }
  });
};

const flushMicrotasks = () => new Promise((r) => setTimeout(r, 10));

syncTtsConfig({ provider: 'kokoro', ready: true, model: 'kokoro', base_url: 'http://localhost:8880/v1' });

// 10a. Rapid 5-step stepReading + stopReading aborts superseded active & prefetch requests and bounds concurrency <= 2
proseSentences.length = 0;
for (let i = 0; i < 7; i += 1) {
  proseSentences.push(new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], `oracion ${i}`)]));
}
const spokenBeforeNeural = spoken.length;
const toastsBeforeNeural = toasts.length;
maxConcurrentInflight = 0;
completedFetchCount = 0;

const skipP0 = readAloud(proseSentences[0]);
await flushMicrotasks();
assert.equal(inflightCount, 2); // active oracion 0 + prefetch oracion 1

for (let s = 0; s < 5; s += 1) {
  stepReading(1);
  await flushMicrotasks();
  assert.ok(inflightCount <= 2, `expected <= 2 concurrent fetches after step ${s + 1}, got ${inflightCount}`);
}
assert.ok(maxConcurrentInflight <= 2, `maxConcurrentInflight=${maxConcurrentInflight} exceeded 2`);
assert.equal(completedFetchCount, 0); // all superseded fetches aborted before completion

const allBeforeStop = [...fetchLog];
stopReading();
await flushMicrotasks();
await skipP0;

assert.equal(inflightCount, 0);
assert.ok(allBeforeStop.length >= 12);
assert.ok(allBeforeStop.every((r) => r.signal.aborted), 'all superseded & stopped fetches must be aborted');
assert.equal(spoken.length, spokenBeforeNeural, 'aborts must not fall back to Web Speech');
assert.equal(toasts.length, toastsBeforeNeural, 'aborts must not emit fallback toasts');

// 10b. Rapid speak() snippet calls abort previous snippet signals and only play latest without fallback
const fetchStartSnippet = fetchLog.length;
const audioStartSnippet = audioInstances.length;
speak('palabra uno');
speak('palabra dos');
speak('palabra tres');
await flushMicrotasks();

const snippetReqs = fetchLog.slice(fetchStartSnippet);
assert.equal(snippetReqs.length, 3);
assert.equal(snippetReqs[0].signal.aborted, true);
assert.equal(snippetReqs[1].signal.aborted, true);
assert.equal(snippetReqs[2].signal.aborted, false);

snippetReqs[2].resolve({ ok: true, blob: async () => ({ size: 16 }) });
await flushMicrotasks();
assert.equal(audioInstances.length, audioStartSnippet + 1);
assert.equal(spoken.length, spokenBeforeNeural);
assert.equal(toasts.length, toastsBeforeNeural);
audioInstances[audioInstances.length - 1].onended();

// 10c. Late-resolving fetch (ignoring AbortSignal) after stepReadRate & syncTtsConfig revokes stale blob URL and does not repopulate prefetchCache
fetchMode = 'ignore-abort';
// Wave 12A: stepReadRate adjusts playbackRate in place without clearing prefetchCache or aborting in-flight fetches
const fetchStartRate = fetchLog.length;

speak('cambio velocidad');
await flushMicrotasks();
const lateRateReq = fetchLog[fetchStartRate];
assert.equal(lateRateReq.text, 'cambio velocidad');
assert.equal(lateRateReq.speed, 1.0);

const prevRate = reader.rate;
stepReadRate(1);
assert.notEqual(reader.rate, prevRate);
assert.equal(lateRateReq.signal.aborted, false, 'stepReadRate must not abort in-flight fixed-1.0x neural fetch');

lateRateReq.resolve({ ok: true, blob: async () => ({ size: 32 }) });
await flushMicrotasks();
assert.ok(audioInstances[audioInstances.length - 1].playbackRate > 0);
audioInstances[audioInstances.length - 1].onended();

// Switch back to original rate and request same text -> served from speed-independent prefetchCache
fetchMode = 'respect-abort';
stepReadRate(-1);
assert.equal(reader.rate, prevRate);
const fetchCountBeforeRecheck = fetchLog.length;
speak('cambio velocidad');
await flushMicrotasks();
assert.equal(fetchLog.length, fetchCountBeforeRecheck, 'speed-independent prefetchCache must reuse cached 1.0x audio');
audioInstances[audioInstances.length - 1].onended();

// Late-resolving fetch after syncTtsConfig provider change also revokes orphaned blob URL without caching
fetchMode = 'ignore-abort';
const fetchStartProvider = fetchLog.length;
const revokedBeforeProvider = revokedBlobUrls.length;
speak('cambio proveedor');
await flushMicrotasks();
const lateProviderReq = fetchLog[fetchStartProvider];
assert.equal(lateProviderReq.text, 'cambio proveedor');

syncTtsConfig({ provider: 'openai', ready: true, model: 'tts-1', base_url: 'https://api.openai.com/v1' });
assert.equal(lateProviderReq.signal.aborted, true);

lateProviderReq.resolve({ ok: true, blob: async () => ({ size: 48 }) });
await flushMicrotasks();
const staleProviderUrl = createdBlobUrls[createdBlobUrls.length - 1];
assert.ok(revokedBlobUrls.slice(revokedBeforeProvider).includes(staleProviderUrl), 'stale blob URL after provider switch must be revoked');
assert.equal(spoken.length, spokenBeforeNeural);
assert.equal(toasts.length, toastsBeforeNeural);

// 10d. Prefetch promotion reuses single in-flight request without aborting it when advancing runs
fetchMode = 'respect-abort';
proseSentences.length = 0;
const promoSent = new FakeEl('span', ['sent'], '', [
  new FakeEl('span', ['es'], 'primero'),
  new FakeEl('span', ['en'], 'second'),
  new FakeEl('span', ['es'], 'tercero'),
]);
proseSentences.push(promoSent);

const fetchStartPromo = fetchLog.length;
const audioStartPromo = audioInstances.length;
const promoPromise = readAloud(promoSent);
await flushMicrotasks();

// Active 'primero' + speculative prefetch 'second'
assert.equal(fetchLog.length, fetchStartPromo + 2);
const reqPrimero = fetchLog[fetchStartPromo];
const reqSecond = fetchLog[fetchStartPromo + 1];
assert.equal(reqPrimero.text, 'primero');
assert.equal(reqSecond.text, 'second');
assert.equal(reqSecond.signal.aborted, false);

// Resolve 'primero' and finish playing it while 'second' prefetch is STILL in flight
reqPrimero.resolve({ ok: true, blob: async () => ({ size: 16 }) });
await flushMicrotasks();
assert.equal(audioInstances.length, audioStartPromo + 1);
audioInstances[audioInstances.length - 1].onended();
await flushMicrotasks();

// 'second' must be promoted (not aborted, no duplicate fetch) while 'tercero' starts prefetching
assert.equal(reqSecond.signal.aborted, false, 'promoted prefetch must not be aborted');
const secondFetches = fetchLog.slice(fetchStartPromo).filter((r) => r.text === 'second');
assert.equal(secondFetches.length, 1, 'promoted prefetch must reuse the single HTTP request');
const terceroFetches = fetchLog.slice(fetchStartPromo).filter((r) => r.text === 'tercero');
assert.equal(terceroFetches.length, 1, 'next run should prefetch in parallel with promoted active run');
assert.equal(inflightCount, 2);

// Resolve promoted 'second' -> plays audio; resolve 'tercero' and finish cleanly
reqSecond.resolve({ ok: true, blob: async () => ({ size: 16 }) });
await flushMicrotasks();
assert.equal(audioInstances.length, audioStartPromo + 2);
stopReading();
await flushMicrotasks();
await promoPromise;
assert.equal(terceroFetches[0].signal.aborted, true);
assert.equal(inflightCount, 0);
assert.equal(spoken.length, spokenBeforeNeural);
assert.equal(toasts.length, toastsBeforeNeural);

// 10e. Snippet-in-flight -> readAloud() and stopReading() abort & invalidate snippet even if fetch resolves late
fetchMode = 'ignore-abort';
proseSentences.length = 0;
const raceSent = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'oracion lectura')]);
proseSentences.push(raceSent);

const fetchStartRace = fetchLog.length;
const audioStartRace = audioInstances.length;
const revokedBeforeRace = revokedBlobUrls.length;

speak('palabra en vuelo');
await flushMicrotasks();
const raceSnippetReq = fetchLog[fetchStartRace];
assert.equal(raceSnippetReq.text, 'palabra en vuelo');
assert.equal(raceSnippetReq.signal.aborted, false);

let raceReadSettled = false;
const raceReadPromise = readAloud(raceSent).then(() => { raceReadSettled = true; });
await flushMicrotasks();

assert.equal(raceSnippetReq.signal.aborted, true, 'readAloud() must abort in-flight snippet request');
const raceActiveReq = fetchLog[fetchStartRace + 1];
assert.equal(raceActiveReq.text, 'oracion lectura');
assert.equal(raceActiveReq.signal.aborted, false);

// Start read-aloud audio
raceActiveReq.resolve({ ok: true, blob: async () => ({ size: 16 }) });
await flushMicrotasks();
assert.equal(audioInstances.length, audioStartRace + 1);
const raceReadAudio = audioInstances[audioInstances.length - 1];
assert.equal(raceReadAudio.paused, false);
assert.equal(reader.state, 'playing');

// Late snippet resolution despite abort must revoke blob, leave read-aloud audio untouched, and never clobber activeFinish
const createdBeforeLateSnippet = createdBlobUrls.length;
raceSnippetReq.resolve({ ok: true, blob: async () => ({ size: 16 }) });
await flushMicrotasks();
assert.equal(createdBlobUrls.length, createdBeforeLateSnippet + 1);
const lateSnippetUrl = createdBlobUrls[createdBlobUrls.length - 1];
assert.ok(revokedBlobUrls.slice(revokedBeforeRace).includes(lateSnippetUrl), 'late snippet blob URL must be revoked');
assert.equal(audioInstances.length, audioStartRace + 1, 'late snippet must not start Audio over read-aloud');
assert.equal(raceReadAudio.paused, false, 'late snippet must not pause read-aloud Audio');
assert.equal(reader.state, 'playing');
assert.equal(spoken.length, spokenBeforeNeural);
assert.equal(toasts.length, toastsBeforeNeural);

// Finishing read-aloud audio settles readAloud() cleanly
raceReadAudio.onended();
await new Promise((r) => setTimeout(r, 150));
await raceReadPromise;
assert.equal(raceReadSettled, true, 'readAloud() promise must settle after audio ends');
assert.equal(reader.state, 'idle');

// stopReading() also aborts & invalidates an in-flight snippet even if fetch resolves late
const fetchStartStopSnippet = fetchLog.length;
const audioStartStopSnippet = audioInstances.length;
const revokedBeforeStopSnippet = revokedBlobUrls.length;
speak('palabra detenida');
await flushMicrotasks();
const stopSnippetReq = fetchLog[fetchStartStopSnippet];
assert.equal(stopSnippetReq.signal.aborted, false);

stopReading();
assert.equal(stopSnippetReq.signal.aborted, true, 'stopReading() must abort in-flight snippet request');
stopSnippetReq.resolve({ ok: true, blob: async () => ({ size: 16 }) });
await flushMicrotasks();
const lateStopSnippetUrl = createdBlobUrls[createdBlobUrls.length - 1];
assert.ok(revokedBlobUrls.slice(revokedBeforeStopSnippet).includes(lateStopSnippetUrl), 'late stopped snippet blob URL must be revoked');
assert.equal(audioInstances.length, audioStartStopSnippet, 'late stopped snippet must not start Audio');
assert.equal(spoken.length, spokenBeforeNeural);
assert.equal(toasts.length, toastsBeforeNeural);

// 10f. syncTtsConfig() provider switch mid-playback aborts old fetch and restarts readAloud at current runIndex
fetchMode = 'respect-abort';
proseSentences.length = 0;
const switchSent = new FakeEl('span', ['sent'], '', [
  new FakeEl('span', ['es'], 'uno'),
  new FakeEl('span', ['en'], 'two'),
]);
proseSentences.push(switchSent);

const fetchStartSwitch = fetchLog.length;
const audioStartSwitch = audioInstances.length;
const switchReadPromise = readAloud(switchSent, { startRun: 1 });
await flushMicrotasks();

assert.equal(reader.state, 'loading');
assert.equal(reader.runIndex, 1);
assert.equal(fetchLog.length, fetchStartSwitch + 1);
const oldProviderReq = fetchLog[fetchStartSwitch];
assert.equal(oldProviderReq.text, 'two');
assert.equal(oldProviderReq.signal.aborted, false);

syncTtsConfig({ provider: 'kokoro', ready: true, model: 'kokoro', base_url: 'http://localhost:8880/v1' });
await flushMicrotasks();
await switchReadPromise;

assert.equal(oldProviderReq.signal.aborted, true, 'provider switch must abort in-flight active fetch');
assert.equal(reader.state, 'loading', 'provider switch mid-playback must restart playback in loading state');
assert.equal(reader.runIndex, 1, 'restarted playback must preserve current runIndex');
assert.equal(fetchLog.length, fetchStartSwitch + 2, 'restarted playback must issue a fresh fetch under new provider');
const newProviderReq = fetchLog[fetchStartSwitch + 1];
assert.equal(newProviderReq.text, 'two');
assert.equal(newProviderReq.signal.aborted, false);

newProviderReq.resolve({ ok: true, blob: async () => ({ size: 16 }) });
await flushMicrotasks();
assert.equal(audioInstances.length, audioStartSwitch + 1);
audioInstances[audioInstances.length - 1].onended();
await new Promise((r) => setTimeout(r, 150));
assert.equal(reader.state, 'idle', 'restarted playback must finish cleanly to idle');
assert.equal(spoken.length, spokenBeforeNeural);
assert.equal(toasts.length, toastsBeforeNeural);

// 10g. Real non-abort HTTP error still falls back to Web Speech and emits fallback toast
fetchMode = 'respect-abort';
const fetchStartErr = fetchLog.length;
speak('error real');
await flushMicrotasks();
fetchLog[fetchStartErr].resolve({ ok: false, status: 502, json: async () => ({ detail: 'upstream down' }) });
await flushMicrotasks();
assert.equal(spoken.length, spokenBeforeNeural + 1, 'real HTTP error must still fall back to Web Speech');
assert.ok(toasts.slice(toastsBeforeNeural).some((t) => t.text.includes('Neural TTS unavailable')));
spoken[spoken.length - 1].onend();
"""
    proc = subprocess.run([node, "--input-type=module", "-e", script], cwd=ROOT, capture_output=True, text=True, check=False, timeout=30)
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_wave12a_language_aware_voice_routing_and_base_role_test(tmp_path: Path):
    client, _app = _make_client(tmp_path)
    client.post(
        "/api/settings",
        json={
            "tts_provider": "kokoro",
            "tts_base_url": "http://localhost:8880/v1",
            "tts_model": "kokoro",
            "tts_voices": {},
        },
    )

    captured_voices: list[tuple[str, str]] = []

    def fake_http_request(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        import json as _json

        payload = _json.loads((body or b"{}").decode("utf-8"))
        captured_voices.append((url, payload.get("voice", "")))
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "audio/mpeg"},
            body=b"ID3-lang-audio",
            content_type="audio/mpeg",
            charset_hint=None,
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_http_request):
        for lang_code, expected_prefix in [("es", "ef_"), ("fr", "ff_"), ("ja", "jf_"), ("zh", "zf_")]:
            res = client.post(
                "/api/tts/speak",
                json={"text": f"sample {lang_code}", "role": "target", "lang": lang_code, "speed": 1.0},
            )
            assert res.status_code == 200
            assert captured_voices[-1][1].startswith(expected_prefix), f"{lang_code} got {captured_voices[-1][1]}"

        # Korean has no Kokoro-82M v1.0 voice; Auto mode must reject with HTTP 400 instead of af_heart
        ko_res = client.post(
            "/api/tts/speak",
            json={"text": "안녕하세요", "role": "target", "lang": "ko", "speed": 1.0},
        )
        assert ko_res.status_code == 400
        assert "ko" in ko_res.json()["detail"].lower()

        # Base role preview in /api/tts/test honors saved base override
        client.post(
            "/api/settings",
            json={
                "tts_voices": {"en-es": {"target": "ef_dora", "base": "bm_george"}},
            },
        )
        test_res = client.post(
            "/api/tts/test",
            json={
                "provider": "kokoro",
                "base_url": "http://localhost:8880/v1",
                "model": "kokoro",
                "role": "base",
                "lang": "en",
            },
        )
        assert test_res.status_code == 200
        assert captured_voices[-1][1] == "bm_george"


def test_wave12a_voices_probe_diagnostics_candidate_lookup_and_browser_neural(tmp_path: Path):
    client, _app = _make_client(tmp_path)

    # 1. Switching from saved remote Kokoro/OpenAI config to browser_neural clears stale model/base_url
    client.post(
        "/api/settings",
        json={
            "tts_provider": "kokoro",
            "tts_base_url": "http://localhost:8880/v1",
            "tts_model": "kokoro",
        },
    )
    save_res = client.post(
        "/api/settings",
        json={
            "tts_provider": "browser_neural",
            "tts_base_url": "http://localhost:8880/v1",
            "tts_model": "kokoro",
        },
    )
    assert save_res.status_code == 200
    assert save_res.json()["tts"]["provider"] == "browser_neural"
    assert save_res.json()["tts"]["ready"] is True
    assert save_res.json()["tts"]["local"] is True
    assert save_res.json()["tts"]["base_url"] == ""
    assert save_res.json()["tts"]["model"] == "onnx-community/Kokoro-82M-v1.0-ONNX"
    assert _app.settings.resolve_tts().model == "onnx-community/Kokoro-82M-v1.0-ONNX"
    assert _app.settings.resolve_tts().base_url == ""

    # Same when switching from OpenAI without explicitly clearing tts_model/tts_base_url
    client.post(
        "/api/settings",
        json={
            "tts_provider": "openai",
            "tts_base_url": "https://api.openai.com/v1",
            "tts_model": "tts-1",
            "tts_api_key": "sk-test-openai-key-1234",
        },
    )
    save_res2 = client.post("/api/settings", json={"tts_provider": "browser_neural"})
    assert save_res2.status_code == 200
    assert save_res2.json()["tts"]["provider"] == "browser_neural"
    assert save_res2.json()["tts"]["base_url"] == ""
    assert save_res2.json()["tts"]["model"] == "onnx-community/Kokoro-82M-v1.0-ONNX"

    speak_res = client.post("/api/tts/speak", json={"text": "Hola", "role": "target"})
    assert speak_res.status_code == 400
    test_res = client.post("/api/tts/test", json={"provider": "browser_neural"})
    assert test_res.status_code == 400

    # 2. Candidate preset discovery rejects invalid URL schemes
    bad_res = client.post(
        "/api/tts/voices/probe",
        json={"provider": "kokoro", "base_url": "file:///etc/passwd"},
    )
    assert bad_res.status_code == 400

    # 3. Unreachable local server reports reachable=False, fallback_used=True, and non-empty error
    def fail_http_request(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        raise net.NetError("Connection refused on 127.0.0.1:8880", status_code=None)

    with mock.patch("app.tts.net.http_request", side_effect=fail_http_request):
        probe_fail = client.post(
            "/api/tts/voices/probe",
            json={"provider": "kokoro", "base_url": "http://localhost:8880/v1", "refresh": True},
        )
        assert probe_fail.status_code == 200
        data = probe_fail.json()
        assert data["reachable"] is False
        assert data["fallback_used"] is True
        assert data["error"] and "Connection refused" in data["error"]
        assert isinstance(data["latency_ms"], int)

    # 4. Reachable server reports reachable=True, fallback_used=False, and live voices
    def ok_http_request(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "application/json"},
            body=b'{"voices": ["ef_dora", "af_heart"]}',
            content_type="application/json",
            charset_hint="utf-8",
        )

    with mock.patch("app.tts.net.http_request", side_effect=ok_http_request):
        probe_ok = client.post(
            "/api/tts/voices/probe",
            json={"provider": "kokoro", "base_url": "http://localhost:8880/v1", "refresh": True},
        )
        assert probe_ok.status_code == 200
        ok_data = probe_ok.json()
        assert ok_data["reachable"] is True
        assert ok_data["fallback_used"] is False
        assert ok_data["error"] is None
        assert [v["id"] for v in ok_data["voices"]] == ["ef_dora", "af_heart"]


def test_wave12a_tts_disk_cache_lock_free_concurrency(tmp_path: Path):
    cache = TTSDiskCache(tmp_path / "concurrent_cache", max_bytes=256 * 1024)
    cache.put("hot_key", b"H" * 1024, "audio/mpeg")

    write_entered = threading.Event()
    release_write = threading.Event()
    orig_write_bytes = Path.write_bytes

    def slow_write_bytes(self: Path, data: bytes) -> int:
        if "slow_key" in self.name:
            write_entered.set()
            release_write.wait(timeout=5.0)
        return orig_write_bytes(self, data)

    writer_errors: list[BaseException] = []

    def do_slow_put():
        try:
            cache.put("slow_key", b"S" * 2048, "audio/mpeg")
        except BaseException as exc:
            writer_errors.append(exc)

    with mock.patch.object(Path, "write_bytes", slow_write_bytes):
        writer = threading.Thread(target=do_slow_put)
        writer.start()
        assert write_entered.wait(timeout=3.0)

        # While writer is paused inside write_bytes(), get() and stats() must NOT block
        t0 = time.perf_counter()
        hit = cache.get("hot_key")
        st = cache.stats()
        elapsed = time.perf_counter() - t0
        assert hit == (b"H" * 1024, "audio/mpeg")
        assert st["files"] == 1
        assert elapsed < 0.5, f"get/stats blocked during concurrent write_bytes ({elapsed:.3f}s)"

        release_write.set()
        writer.join(timeout=5.0)

    assert not writer_errors
    assert cache.stats()["files"] == 2


def test_wave12a_tts_disk_cache_windows_edge_cases(tmp_path: Path):
    cache = TTSDiskCache(tmp_path / "win_cache", max_bytes=64 * 1024)

    # 1. Transient PermissionError on os.replace retries and succeeds
    replace_attempts = [0]
    real_replace = os.replace

    def flaky_replace(src, dst):
        replace_attempts[0] += 1
        if replace_attempts[0] < 3:
            raise PermissionError("Windows file sharing violation")
        return real_replace(src, dst)

    with mock.patch("app.tts.os.replace", side_effect=flaky_replace):
        cache.put("retry_key", b"R" * (30 * 1024), "audio/mpeg")
    assert replace_attempts[0] == 3
    assert cache.get("retry_key") == (b"R" * (30 * 1024), "audio/mpeg")

    # 2. PermissionError on eviction unlink re-accounts still-existing file
    cache.put("second_key", b"B" * (30 * 1024), "audio/mpeg")
    real_unlink = Path.unlink

    def locked_unlink(self: Path, missing_ok: bool = False):
        if self.name == "retry_key.mp3":
            raise PermissionError("Locked by reader")
        return real_unlink(self, missing_ok=missing_ok)

    with mock.patch.object(Path, "unlink", locked_unlink):
        cache.put("third_key", b"C" * (30 * 1024), "audio/mpeg")
    # retry_key.mp3 could not be unlinked so it was re-accounted
    assert cache.stats()["files"] >= 2
    assert (tmp_path / "win_cache" / "retry_key.mp3").is_file()

    # 3. Clean miss and index prune when file is unlinked before read_bytes()
    (tmp_path / "win_cache" / "third_key.mp3").unlink()
    assert cache.get("third_key") is None
    assert "third_key" not in cache._entries


def test_wave13c_fetch_remote_voices_logs_failures_without_leaking_api_key(
    caplog: pytest.LogCaptureFixture,
):
    secret = "sk-tts-secret-voice-probe-4321"

    # 1. Upstream exception -> WARNING log on diglot.tts, fallback to OPENAI_DEFAULT_VOICES, no key leaked
    caplog.clear()
    with (
        caplog.at_level("DEBUG", logger="diglot.tts"),
        mock.patch("app.tts.net.http_request", side_effect=RuntimeError(f"boom {secret}")),
    ):
        voices = fetch_remote_voices(
            base_url="https://tts.example.com/v1",
            api_key=secret,
            provider="openai_compat",
            refresh=True,
        )
    assert voices == [dict(v) for v in OPENAI_DEFAULT_VOICES]
    warn_msgs = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert any("https://tts.example.com" in m and "RuntimeError" in m for m in warn_msgs)
    assert all(secret not in m for m in warn_msgs)

    # 2. Non-200 HTTP response -> WARNING log on diglot.tts, fallback to defaults, no key leaked
    caplog.clear()
    bad_resp = HttpResponse(
        url="https://tts.example.com/v1/audio/voices",
        status=503,
        headers={"content-type": "text/plain"},
        body=f"unavailable {secret}".encode(),
        content_type="text/plain",
        charset_hint="utf-8",
    )
    with (
        caplog.at_level("DEBUG", logger="diglot.tts"),
        mock.patch("app.tts.net.http_request", return_value=bad_resp),
    ):
        voices = fetch_remote_voices(
            base_url="https://tts.example.com/v1",
            api_key=secret,
            provider="openai_compat",
            refresh=True,
        )
    assert voices == [dict(v) for v in OPENAI_DEFAULT_VOICES]
    warn_msgs = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert any("HTTP 503" in m and "https://tts.example.com" in m for m in warn_msgs)
    assert all(secret not in m for m in warn_msgs)

    # 3. HTTP 200 with empty voice list -> DEBUG log on diglot.tts, fallback to defaults
    caplog.clear()
    empty_resp = HttpResponse(
        url="https://tts.example.com/v1/audio/voices",
        status=200,
        headers={"content-type": "application/json"},
        body=b'{"voices": []}',
        content_type="application/json",
        charset_hint="utf-8",
    )
    with (
        caplog.at_level("DEBUG", logger="diglot.tts"),
        mock.patch("app.tts.net.http_request", return_value=empty_resp),
    ):
        voices = fetch_remote_voices(
            base_url="https://tts.example.com/v1",
            api_key=secret,
            provider="openai_compat",
            refresh=True,
        )
    assert voices == [dict(v) for v in OPENAI_DEFAULT_VOICES]
    assert any(
        r.levelname == "DEBUG" and "no voices" in r.getMessage()
        for r in caplog.records
    )


# ----------------------------------------- Wave 17D TTS error & fallback tests --


def test_tts_extract_error_detail_and_format_tts_error_with_secret_redaction():
    from app.tts import _extract_error_detail, _format_tts_error

    secret = "sk-super-secret-tts-key-12345"

    # Known HTTP status codes (401, 403, 404)
    assert "401" in _extract_error_detail(b"anything", 401, secret)
    assert "403" in _extract_error_detail(b"anything", 403, secret)
    assert "404" in _extract_error_detail(b"anything", 404, secret)

    # JSON error.message, string error, detail, and non-dict JSON with API-key redaction
    msg_nested = _extract_error_detail(
        f'{{"error": {{"message": "Bad key {secret} for model"}}}}'.encode(),
        500,
        secret,
    )
    assert "Bad key" in msg_nested
    assert secret not in msg_nested

    msg_str_err = _extract_error_detail(
        f'{{"error": "Quota exceeded for {secret}"}}'.encode(),
        429,
        secret,
    )
    assert "Quota exceeded" in msg_str_err
    assert secret not in msg_str_err

    msg_detail = _extract_error_detail(
        f'{{"detail": "Upstream failed with {secret}"}}'.encode(),
        502,
        secret,
    )
    assert "Upstream failed" in msg_detail
    assert secret not in msg_detail

    # Non-dict JSON & plain-text fallback with secret redaction
    msg_list = _extract_error_detail(f'["err {secret}"]'.encode(), 500, secret)
    assert "HTTP 500" in msg_list
    assert secret not in msg_list

    msg_empty_json = _extract_error_detail(b"{}", 500, secret)
    assert "HTTP 500" in msg_empty_json

    # Empty body fallback
    assert _extract_error_detail(b"   ", 503, secret) == "TTS request failed with HTTP 503."

    # _format_tts_error dispatches to _extract_error_detail when status_code is present
    http_err = net.NetError(
        f"HTTP 401 with {secret}",
        code="http_error",
        status_code=401,
        body=b"",
    )
    assert "401" in _format_tts_error(http_err, secret)

    http_500 = net.NetError(
        "HTTP 500",
        code="http_error",
        status_code=500,
        body=f'{{"detail": "boom {secret}"}}'.encode(),
    )
    formatted_500 = _format_tts_error(http_500, secret)
    assert "boom" in formatted_500
    assert secret not in formatted_500

    # _format_tts_error sanitizes secret when status_code is None
    conn_err = net.NetError(f"connection failed for {secret}", code="network", status_code=None)
    formatted_conn = _format_tts_error(conn_err, secret)
    assert "connection failed" in formatted_conn
    assert secret not in formatted_conn


def test_synthesize_speech_validation_and_error_paths(tmp_path: Path, caplog):
    from app.tts import TTSError

    secret = "sk-synth-secret-98765"

    # Input validation errors
    with pytest.raises(TTSError) as empty_text:
        synthesize_speech(
            base_url="https://tts.example/v1",
            api_key=secret,
            model="tts-1",
            voice="alloy",
            text="   ",
        )
    assert empty_text.value.status_code == 400

    with pytest.raises(TTSError) as no_url:
        synthesize_speech(
            base_url="   ",
            api_key=secret,
            model="tts-1",
            voice="alloy",
            text="hola",
        )
    assert no_url.value.status_code == 400

    with pytest.raises(TTSError) as no_key:
        synthesize_speech(
            base_url="https://tts.example/v1",
            api_key="",
            model="tts-1",
            voice="alloy",
            text="hola",
        )
    assert no_key.value.status_code == 400

    # Unexpected transport exception -> TTSError 502
    with mock.patch("app.tts.net.http_request", side_effect=RuntimeError("socket exploded")):
        with pytest.raises(TTSError) as transport_err:
            synthesize_speech(
                base_url="https://tts.example/v1",
                api_key=secret,
                model="tts-1",
                voice="alloy",
                text="hola",
                response_format="unknown_fmt",
            )
    assert transport_err.value.status_code == 502
    assert "RuntimeError" in str(transport_err.value)

    # HTTP >= 400 response -> TTSError with status and redacted secret
    resp_500 = HttpResponse(
        url="https://tts.example/v1/audio/speech",
        status=500,
        headers={"content-type": "application/json"},
        body=f'{{"error": {{"message": "Server fail {secret}"}}}}'.encode(),
        content_type="application/json",
        charset_hint="utf-8",
    )
    with mock.patch("app.tts.net.http_request", return_value=resp_500):
        with pytest.raises(TTSError) as http_err:
            synthesize_speech(
                base_url="https://tts.example/v1",
                api_key=secret,
                model="tts-1",
                voice="alloy",
                text="hola",
            )
    assert http_err.value.status_code == 500
    assert secret not in str(http_err.value)

    # Empty audio body on HTTP 200 -> TTSError 502
    resp_empty = HttpResponse(
        url="https://tts.example/v1/audio/speech",
        status=200,
        headers={"content-type": "audio/mpeg"},
        body=b"",
        content_type="audio/mpeg",
        charset_hint=None,
    )
    with mock.patch("app.tts.net.http_request", return_value=resp_empty):
        with pytest.raises(TTSError) as empty_audio:
            synthesize_speech(
                base_url="https://tts.example/v1",
                api_key=secret,
                model="tts-1",
                voice="alloy",
                text="hola",
            )
    assert empty_audio.value.status_code == 502
    assert "empty audio" in str(empty_audio.value).lower()

    # JSON or text payload on HTTP 200 -> TTSError 502
    for ct, payload in (
        ("application/json", f'{{"detail": "json on 200 {secret}"}}'.encode()),
        ("text/plain", f"plain error {secret}".encode()),
    ):
        resp_bad_ct = HttpResponse(
            url="https://tts.example/v1/audio/speech",
            status=200,
            headers={"content-type": ct},
            body=payload,
            content_type=ct,
            charset_hint="utf-8",
        )
        with mock.patch("app.tts.net.http_request", return_value=resp_bad_ct):
            with pytest.raises(TTSError) as bad_ct_err:
                synthesize_speech(
                    base_url="https://tts.example/v1",
                    api_key=secret,
                    model="tts-1",
                    voice="alloy",
                    text="hola",
                )
        assert bad_ct_err.value.status_code == 502
        assert secret not in str(bad_ct_err.value)

    # TTSDiskCache.put raising OSError logs warning and still returns audio
    cache = TTSDiskCache(tmp_path / "tts_cache_oserr")
    resp_ok = HttpResponse(
        url="https://tts.example/v1/audio/speech",
        status=200,
        headers={"content-type": "audio/mpeg"},
        body=b"ID3-audio-bytes",
        content_type="audio/mpeg",
        charset_hint=None,
    )
    caplog.clear()
    with (
        caplog.at_level("WARNING", logger="diglot.tts"),
        mock.patch("app.tts.net.http_request", return_value=resp_ok),
        mock.patch.object(cache, "put", side_effect=OSError("disk full")),
    ):
        result = synthesize_speech(
            base_url="https://tts.example/v1",
            api_key=secret,
            model="tts-1",
            voice="alloy",
            text="hola",
            cache=cache,
        )
    assert result.audio == b"ID3-audio-bytes"
    assert result.cached is False
    assert any("tts cache write failed" in r.getMessage() for r in caplog.records)


def test_probe_remote_voices_static_invalid_json_secret_redaction_and_dict_normalization(caplog):
    from app.tts import _normalize_voice_list, probe_remote_voices

    clear_remote_voices_cache()

    # Static provider probes (browser, empty base_url, openai with/without key)
    browser_probe = probe_remote_voices(base_url="", api_key="", provider="browser")
    assert browser_probe.reachable is True
    assert browser_probe.voices == []

    no_url_probe = probe_remote_voices(base_url="", api_key="", provider="openai_compat")
    assert no_url_probe.reachable is False
    assert no_url_probe.fallback_used is True

    openai_no_key = probe_remote_voices(base_url="https://api.openai.com/v1", api_key="", provider="openai")
    assert openai_no_key.reachable is False
    assert openai_no_key.error is not None

    openai_with_key = probe_remote_voices(base_url="https://api.openai.com/v1", api_key="sk-ok", provider="openai")
    assert openai_with_key.reachable is True
    assert openai_with_key.error is None

    # Invalid JSON response -> fallback to defaults + secret redacted in warning log and error
    secret = "sk-voice-probe-secret-777"
    bad_json_resp = HttpResponse(
        url="https://tts.example/v1/audio/voices",
        status=200,
        headers={"content-type": "application/json"},
        body=b"not-valid-json{",
        content_type="application/json",
        charset_hint="utf-8",
    )
    caplog.clear()
    with (
        caplog.at_level("WARNING", logger="diglot.tts"),
        mock.patch("app.tts.net.http_request", return_value=bad_json_resp),
        mock.patch("app.tts.voices.json.loads", side_effect=ValueError(f"bad json leaking {secret}")),
    ):
        probe = probe_remote_voices(
            base_url="https://tts.example/v1",
            api_key=secret,
            provider="openai_compat",
            refresh=True,
        )
    assert probe.reachable is False
    assert probe.fallback_used is True
    assert probe.voices == [dict(v) for v in OPENAI_DEFAULT_VOICES]
    assert probe.error is not None
    assert "Invalid voice list response" in probe.error
    assert secret not in probe.error
    warn_msgs = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert any("invalid JSON" in m for m in warn_msgs)
    assert all(secret not in m for m in warn_msgs)

    # _normalize_voice_list: dict metadata, language keys, deduplication, and invalid items
    raw_list = [
        {"id": "v1", "name": "Voice One", "lang": "es-ES"},
        {"voice_id": "v2", "name": "Voice Two", "language": "fr-FR"},
        {"name": "v3", "locale": "ja-JP"},
        {"id": "v1", "name": "Duplicate Voice One", "lang": "en-US"},
        {"id": "   "},
        "  v4  ",
        "v4",
        "   ",
        123,
    ]
    normalized = _normalize_voice_list(raw_list)
    assert normalized == [
        {"id": "v1", "name": "Voice One", "lang": "es-ES"},
        {"id": "v2", "name": "Voice Two", "lang": "fr-FR"},
        {"id": "v3", "name": "v3", "lang": "ja-JP"},
        {"id": "v4", "name": "v4", "lang": ""},
    ]
    assert _normalize_voice_list({"data": [{"voice_id": "d1", "locale": "de-DE"}]}) == [
        {"id": "d1", "name": "d1", "lang": "de-DE"}
    ]
    assert _normalize_voice_list({"unrelated": "value"}) == []


def test_tts_presets_remote_voice_matching_fallbacks_and_schemeless_urls():
    from app.tts.presets import TTSError, _endpoint_url, _match_remote_voice, default_voice_for_lang

    remote = [
        {"id": "custom_es_1", "lang": "es-MX"},
        {"id": "jf_alpha", "lang": ""},
        {"id": "  ", "lang": "fr"},
    ]

    # Exact language match
    assert _match_remote_voice(remote, "openai", "es") == "custom_es_1"
    # Kokoro prefix match when remote voice has no lang metadata
    assert _match_remote_voice(remote, "kokoro", "ja") == "jf_alpha"
    assert _match_remote_voice(remote, "browser_neural", "ja") == "jf_alpha"
    # Non-kokoro provider does not use Kokoro prefix matching
    assert _match_remote_voice(remote, "openai", "ja") is None
    # Unmatched language returns None
    assert _match_remote_voice(remote, "kokoro", "de") is None

    # default_voice_for_lang: remote match, Kokoro defaults, unsupported Kokoro guardrail, preset default_voice, and "alloy" fallback
    assert default_voice_for_lang("openai", "es", remote_voices=remote) == "custom_es_1"
    assert default_voice_for_lang("kokoro", "ja", remote_voices=remote) == "jf_alpha"
    assert default_voice_for_lang("kokoro", None) == "af_heart"
    with pytest.raises(TTSError) as exc_info:
        default_voice_for_lang("kokoro", "xx")
    assert exc_info.value.status_code == 400
    assert default_voice_for_lang("openai", "en") == "alloy"
    assert default_voice_for_lang("elevenlabs", "en") == "alloy"
    assert default_voice_for_lang("unknown_provider", "en") == "alloy"

    # _endpoint_url schemeless URL handling
    assert (
        _endpoint_url("localhost:8880/v1/audio/speech", suffix="/audio/voices", replace_suffix="/audio/speech")
        == "localhost:8880/v1/audio/voices"
    )
    assert _endpoint_url("localhost:8880/v1/audio/speech/", suffix="/audio/speech") == "localhost:8880/v1/audio/speech"
    assert _endpoint_url("localhost:8880/v1", suffix="/audio/speech") == "localhost:8880/v1/audio/speech"


def test_tts_disk_cache_retry_exhaustion_cleanup_generation_guard_and_clear_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from app.tts import disk_cache as dc

    # 1. _replace_with_retry exhausts attempts and re-raises PermissionError without real sleeps
    sleeps: list[float] = []
    monkeypatch.setattr(dc.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(dc.os, "replace", mock.Mock(side_effect=PermissionError("locked")))

    src = tmp_path / "src.tmp"
    dst = tmp_path / "dst.mp3"
    src.write_bytes(b"audio")
    with pytest.raises(PermissionError, match="locked"):
        dc._replace_with_retry(src, dst)
    assert len(sleeps) == dc._REPLACE_MAX_ATTEMPTS - 1

    # 2. put() cleans up its temporary file when replace fails (and tolerates unlink OSError)
    cache_dir = tmp_path / "cache"
    cache = dc.TTSDiskCache(cache_dir)
    monkeypatch.setattr(dc, "_replace_with_retry", mock.Mock(side_effect=RuntimeError("replace boom")))
    with pytest.raises(RuntimeError, match="replace boom"):
        cache.put("k_fail", b"bytes")
    assert not list(cache_dir.glob("*.tmp"))

    # Also exercise OSError during temp-file cleanup unlink
    orig_unlink = Path.unlink

    def failing_tmp_unlink(self: Path, *args, **kwargs):
        if self.suffix == ".tmp":
            raise OSError("cannot remove tmp")
        return orig_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", failing_tmp_unlink)
    with pytest.raises(RuntimeError, match="replace boom"):
        cache.put("k_fail_2", b"bytes")
    monkeypatch.setattr(Path, "unlink", orig_unlink)
    monkeypatch.undo()

    # 3. clear() skips keys overwritten at a newer generation and resets _initialized on OSError
    cache2 = dc.TTSDiskCache(tmp_path / "cache2")
    p1 = cache2.put("k1", b"audio-1")
    p2 = cache2.put("k2", b"audio-2")

    orig_unlink2 = Path.unlink

    def guarded_unlink(self: Path, *args, **kwargs):
        if self == p1:
            # Simulate a concurrent put() for k2 at a newer generation before k2 is unlinked
            with cache2._lock:
                cache2._entries["k2"] = (p2.name, "mp3", len(b"audio-2-new"))
                cache2._entry_gen["k2"] = cache2._generation
                cache2._total_bytes += len(b"audio-2-new")
            raise OSError("locked during clear")
        return orig_unlink2(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", guarded_unlink)
    res = cache2.clear()
    assert res["cleared_files"] == 0
    assert cache2._initialized is False
    # p2 was protected by the generation guard and still exists on disk
    assert p2.is_file()
    monkeypatch.setattr(Path, "unlink", orig_unlink2)
    # Subsequent stats() re-scans disk and finds both surviving files
    assert cache2.stats()["files"] == 2


def test_wave26d_auto_voice_discovery_cold_warm_and_provider_matching(tmp_path: Path):
    import json as _json

    client, _app = _make_client(tmp_path)

    # 1. Cold cache on OpenedAI Speech: discovers /audio/voices once with short timeout,
    #    selects language-matched voices instead of static "alloy", and reuses cache.
    client.post(
        "/api/settings",
        json={
            "tts_provider": "openedai",
            "tts_base_url": "http://localhost:8000/v1",
            "tts_model": "tts-1",
            "tts_voices": {},
        },
    )

    voice_calls: list[tuple[str, float | None]] = []
    speech_voices: list[str] = []

    def fake_openedai_http(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        if url.endswith("/audio/voices"):
            voice_calls.append((url, getattr(policy, "per_attempt_timeout", None)))
            return HttpResponse(
                url=url,
                status=200,
                headers={"content-type": "application/json"},
                body=_json.dumps(
                    {
                        "voices": [
                            {"id": "es_ES-davefx-medium", "name": "DaveFX", "lang": "es-ES"},
                            {"id": "fr_FR-siwis-medium", "name": "Siwis", "lang": "fr-FR"},
                        ]
                    }
                ).encode("utf-8"),
                content_type="application/json",
                charset_hint="utf-8",
            )
        payload = _json.loads((body or b"{}").decode("utf-8"))
        speech_voices.append(payload.get("voice", ""))
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "audio/mpeg"},
            body=b"ID3-openedai-audio",
            content_type="audio/mpeg",
            charset_hint=None,
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_openedai_http):
        r1 = client.post(
            "/api/tts/speak",
            json={"text": "Hola mundo", "role": "target", "lang": "es", "speed": 1.0},
        )
        assert r1.status_code == 200
        assert speech_voices[-1] == "es_ES-davefx-medium"
        assert len(voice_calls) == 1
        assert voice_calls[0][1] == 2.0

        # Repeated auto-mode request for another language reuses application.tts_voices_cache
        r2 = client.post(
            "/api/tts/speak",
            json={"text": "Bonjour", "role": "target", "lang": "fr", "speed": 1.0},
        )
        assert r2.status_code == 200
        assert speech_voices[-1] == "fr_FR-siwis-medium"
        assert len(voice_calls) == 1

    # 2. Warm cache on custom Kokoro-FastAPI install: pre-warmed via GET /api/tts/voices
    #    picks custom server-advertised Kokoro voice with zero extra /audio/voices calls.
    client.post(
        "/api/settings",
        json={
            "tts_provider": "kokoro",
            "tts_base_url": "http://localhost:8880/v1",
            "tts_model": "kokoro",
            "tts_voices": {},
        },
    )
    kokoro_voice_calls = 0
    kokoro_speech_voices: list[str] = []

    def fake_kokoro_http(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        nonlocal kokoro_voice_calls
        if url.endswith("/audio/voices"):
            kokoro_voice_calls += 1
            return HttpResponse(
                url=url,
                status=200,
                headers={"content-type": "application/json"},
                body=b'{"voices": ["ef_santa", "af_bella"]}',
                content_type="application/json",
                charset_hint="utf-8",
            )
        payload = _json.loads((body or b"{}").decode("utf-8"))
        kokoro_speech_voices.append(payload.get("voice", ""))
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "audio/mpeg"},
            body=b"ID3-kokoro-audio",
            content_type="audio/mpeg",
            charset_hint=None,
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_kokoro_http):
        warm = client.get("/api/tts/voices")
        assert warm.status_code == 200
        assert kokoro_voice_calls == 1

        speak_res = client.post(
            "/api/tts/speak",
            json={"text": "Buenos dias", "role": "target", "lang": "es", "speed": 1.0},
        )
        assert speak_res.status_code == 200
        assert kokoro_speech_voices[-1] == "ef_santa"
        assert kokoro_voice_calls == 1


def test_wave26d_auto_voice_discovery_negative_cache_fallback_and_non_fatal_errors(tmp_path: Path):
    import json as _json

    client, _app = _make_client(tmp_path)
    client.post(
        "/api/settings",
        json={
            "tts_provider": "openedai",
            "tts_base_url": "http://localhost:8000/v1",
            "tts_model": "tts-1",
            "tts_voices": {},
        },
    )

    voice_hits = 0
    speech_voices: list[str] = []

    def fake_404_voices_http(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        nonlocal voice_hits
        if url.endswith("/audio/voices"):
            voice_hits += 1
            return HttpResponse(
                url=url,
                status=404,
                headers={"content-type": "application/json"},
                body=b'{"error": "not found"}',
                content_type="application/json",
                charset_hint="utf-8",
            )
        payload = _json.loads((body or b"{}").decode("utf-8"))
        speech_voices.append(payload.get("voice", ""))
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "audio/mpeg"},
            body=b"ID3-fallback-audio",
            content_type="audio/mpeg",
            charset_hint=None,
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_404_voices_http):
        r1 = client.post(
            "/api/tts/speak",
            json={"text": "Uno", "role": "target", "lang": "es", "speed": 1.0},
        )
        assert r1.status_code == 200
        assert speech_voices[-1] == "alloy"
        assert voice_hits == 1

        # Negative cache prevents repeated /audio/voices probes on subsequent synthesis
        r2 = client.post(
            "/api/tts/speak",
            json={"text": "Dos", "role": "target", "lang": "es", "speed": 1.0},
        )
        assert r2.status_code == 200
        assert speech_voices[-1] == "alloy"
        assert voice_hits == 1

    # Unexpected exception inside probe_remote_voices is non-fatal and falls back cleanly
    with (
        mock.patch("app.api.routes.tts.probe_remote_voices", side_effect=RuntimeError("probe boom")),
        mock.patch("app.tts.net.http_request", side_effect=fake_404_voices_http),
    ):
        r3 = client.post(
            "/api/tts/speak",
            json={"text": "Tres", "role": "target", "lang": "es", "speed": 1.0},
        )
        assert r3.status_code == 200
        assert speech_voices[-1] == "alloy"


def test_wave26d_auto_voice_discovery_bypass_and_tts_test_candidate_credentials(tmp_path: Path):
    import json as _json

    client, _app = _make_client(tmp_path)
    client.post(
        "/api/settings",
        json={
            "tts_provider": "openedai",
            "tts_base_url": "http://localhost:8000/v1",
            "tts_model": "tts-1",
            "tts_voices": {"en-es": {"target": "saved_es_voice"}},
        },
    )

    speech_voices: list[str] = []

    def fake_speech_only_http(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        if url.endswith("/audio/voices"):
            raise AssertionError(f"unexpected /audio/voices probe for {url}")
        payload = _json.loads((body or b"{}").decode("utf-8"))
        speech_voices.append(payload.get("voice", ""))
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "audio/mpeg"},
            body=b"ID3-bypass-audio",
            content_type="audio/mpeg",
            charset_hint=None,
        )

    # 1. Explicit voice override and saved mapping must NOT call probe_remote_voices
    with (
        mock.patch("app.api.routes.tts.probe_remote_voices", side_effect=AssertionError("should not probe")),
        mock.patch("app.tts.net.http_request", side_effect=fake_speech_only_http),
    ):
        r_override = client.post(
            "/api/tts/speak",
            json={"text": "Hola", "role": "target", "lang": "es", "voice": "explicit_voice"},
        )
        assert r_override.status_code == 200
        assert speech_voices[-1] == "explicit_voice"

        r_saved = client.post(
            "/api/tts/speak",
            json={"text": "Hola saved", "role": "target", "lang": "es"},
        )
        assert r_saved.status_code == 200
        assert speech_voices[-1] == "saved_es_voice"

        t_override = client.post(
            "/api/tts/test",
            json={"provider": "openedai", "base_url": "http://localhost:8000/v1", "voice": "test_explicit"},
        )
        assert t_override.status_code == 200
        assert speech_voices[-1] == "test_explicit"

    # 2. OpenAI provider in auto mode skips remote voice probing
    client.post(
        "/api/settings",
        json={
            "tts_provider": "openai",
            "tts_base_url": "https://api.openai.com/v1",
            "tts_api_key": "sk-test-openai-key",
            "tts_model": "tts-1",
            "tts_voices": {},
        },
    )
    with (
        mock.patch("app.api.routes.tts.probe_remote_voices", side_effect=AssertionError("should not probe openai")),
        mock.patch("app.tts.net.http_request", side_effect=fake_speech_only_http),
    ):
        r_openai = client.post(
            "/api/tts/speak",
            json={"text": "Hello OpenAI", "role": "target", "lang": "es"},
        )
        assert r_openai.status_code == 200
        assert speech_voices[-1] == "alloy"

        t_openai = client.post(
            "/api/tts/test",
            json={"provider": "openai", "lang": "es"},
        )
        assert t_openai.status_code == 200
        assert speech_voices[-1] == "alloy"

    # 3. /api/tts/test in auto mode discovers voices for both saved and unsaved candidate credentials
    client.post(
        "/api/settings",
        json={
            "tts_provider": "openedai",
            "tts_base_url": "http://localhost:8000/v1",
            "tts_api_key": "",
            "tts_model": "tts-1",
            "tts_voices": {},
        },
    )
    seen_voice_requests: list[tuple[str, str]] = []
    test_speech_voices: list[tuple[str, str]] = []

    def fake_candidate_http(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        auth = (headers or {}).get("Authorization", "")
        if url.endswith("/audio/voices"):
            seen_voice_requests.append((url, auth))
            if "8000" in url:
                voices_body = {"voices": [{"id": "saved_srv_es", "lang": "es-ES"}]}
            else:
                voices_body = {"voices": [{"id": "candidate_srv_de", "lang": "de-DE"}]}
            return HttpResponse(
                url=url,
                status=200,
                headers={"content-type": "application/json"},
                body=_json.dumps(voices_body).encode("utf-8"),
                content_type="application/json",
                charset_hint="utf-8",
            )
        payload = _json.loads((body or b"{}").decode("utf-8"))
        test_speech_voices.append((url, payload.get("voice", "")))
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "audio/mpeg"},
            body=b"ID3-test-audio",
            content_type="audio/mpeg",
            charset_hint=None,
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_candidate_http):
        # Saved credentials
        t_saved = client.post("/api/tts/test", json={"role": "target", "lang": "es"})
        assert t_saved.status_code == 200
        assert test_speech_voices[-1] == ("http://localhost:8000/v1/audio/speech", "saved_srv_es")

        # Unsaved candidate credentials (different custom URL + API key + provider)
        t_cand = client.post(
            "/api/tts/test",
            json={
                "provider": "openai_compat",
                "base_url": "http://localhost:9001/v1",
                "api_key": "sk-candidate-secret",
                "model": "tts-1",
                "role": "target",
                "lang": "de",
            },
        )
        assert t_cand.status_code == 200
        assert test_speech_voices[-1] == ("http://localhost:9001/v1/audio/speech", "candidate_srv_de")
        assert seen_voice_requests == [
            ("http://localhost:8000/v1/audio/voices", ""),
            ("http://localhost:9001/v1/audio/voices", "Bearer sk-candidate-secret"),
        ]


def test_tts_voices_language_keyed_persistence_migration_and_cross_pair_resolution(tmp_path: Path):
    from app.config.panel import parse_tts_voices, parse_tts_voices_by_provider
    from app.languages.registry import get_pair
    from app.tts.voices import resolve_voice

    # Canonical {provider: {lang_code: voice_id}} normalizes locales & caps length at 160
    long_voice = "v" * 200
    parsed = parse_tts_voices(
        {"Kokoro": {"en-US": "af_bella", "es_MX": long_voice}, "Browser": {"fr-FR": "Thomas"}},
    )
    assert parsed == {
        "kokoro": {"en": "af_bella", "es": "v" * 160},
        "browser": {"fr": "Thomas"},
    }

    # Deterministic migration of legacy provider-scoped pair maps: active pair wins, then sorted pair order
    legacy_scoped = {
        "kokoro": {
            "en-es": {"base": "af_heart", "target": "ef_dora"},
            "en-fr": {"base": "bm_george", "target": "ff_siwis"},
        }
    }
    migrated_active_fr = parse_tts_voices_by_provider(legacy_scoped, active_pair="en-fr")
    assert migrated_active_fr == {"kokoro": {"en": "bm_george", "fr": "ff_siwis", "es": "ef_dora"}}

    migrated_default_order = parse_tts_voices_by_provider(legacy_scoped)
    assert migrated_default_order == {"kokoro": {"en": "af_heart", "es": "ef_dora", "fr": "ff_siwis"}}

    # Legacy flat pair map migrates into default_provider bucket
    migrated_flat = parse_tts_voices(
        {"en-es": {"base": "alloy", "target": "nova"}},
        default_provider="openai",
    )
    assert migrated_flat == {"openai": {"en": "alloy", "es": "nova"}}

    # Server-side resolve_voice shares saved voices across pairs (en-es -> en-fr and en-es -> es-en)
    saved = {"kokoro": {"en": "bm_george", "es": "em_alex"}, "openai": {"en": "nova"}}
    assert (
        resolve_voice(
            role="base",
            requested_voice=None,
            tts_voices=saved,
            active_pair=get_pair("en-fr"),
            provider="kokoro",
        )
        == "bm_george"
    )
    assert (
        resolve_voice(
            role="base",
            requested_voice=None,
            tts_voices=saved,
            active_pair=get_pair("es-en"),
            provider="kokoro",
        )
        == "em_alex"
    )
    # Cross-language isolation: fr has no saved voice, falls back to default_voice_for_lang (ff_siwis)
    assert (
        resolve_voice(
            role="target",
            requested_voice=None,
            tts_voices=saved,
            active_pair=get_pair("en-fr"),
            provider="kokoro",
        )
        == "ff_siwis"
    )
    # Provider isolation: openai gets nova for en, not kokoro's bm_george
    assert (
        resolve_voice(
            role="base",
            requested_voice=None,
            tts_voices=saved,
            active_pair=get_pair("en-fr"),
            provider="openai",
        )
        == "nova"
    )

    # /api/settings persists canonical {provider: {lang_code: voice_id}}
    client, _app = _make_client(tmp_path)
    save_res = client.post(
        "/api/settings",
        json={
            "tts_provider": "kokoro",
            "tts_base_url": "http://localhost:8880/v1",
            "tts_model": "kokoro",
            "tts_voices": {"kokoro": {"en-US": "bm_george", "es": "em_alex"}, "browser": {"de": "Anna"}},
        },
    )
    assert save_res.status_code == 200
    assert save_res.json()["tts"]["voices"] == {
        "browser": {"de": "Anna"},
        "kokoro": {"en": "bm_george", "es": "em_alex"},
    }


def test_remote_kokoro_unsupported_language_returns_400_and_allows_explicit_override(tmp_path: Path):
    from app.languages.registry import get_pair
    from app.tts.presets import TTSError, is_kokoro_lang_supported
    from app.tts.voices import resolve_voice

    for lang in ("en", "es", "fr", "ja", "zh", "it", "pt", "hi"):
        assert is_kokoro_lang_supported(lang) is True
    for lang in ("de", "ko", "ru", "ar"):
        assert is_kokoro_lang_supported(lang) is False
    assert is_kokoro_lang_supported("de", remote_voices=[{"id": "gf_custom", "lang": "de-DE"}]) is True

    # resolve_voice raises TTSError(400) for unsupported Auto-mode remote kokoro languages
    for lang in ("de", "ko", "ru", "ar"):
        with pytest.raises(TTSError) as exc_info:
            resolve_voice(
                role="target",
                requested_voice=None,
                tts_voices={},
                active_pair=get_pair(f"en-{lang}"),
                provider="kokoro",
                lang=lang,
            )
        assert exc_info.value.status_code == 400

    # Supported ja and zh continue to resolve cleanly
    assert (
        resolve_voice(
            role="target",
            requested_voice=None,
            tts_voices={},
            active_pair=get_pair("en-ja"),
            provider="kokoro",
            lang="ja",
        )
        == "jf_alpha"
    )
    assert (
        resolve_voice(
            role="target",
            requested_voice=None,
            tts_voices={},
            active_pair=get_pair("en-zh"),
            provider="kokoro",
            lang="zh",
        )
        == "zf_xiaobei"
    )

    # Explicit voice override still works for unsupported language
    assert (
        resolve_voice(
            role="target",
            requested_voice="af_heart",
            tts_voices={},
            active_pair=get_pair("en-de"),
            provider="kokoro",
            lang="de",
        )
        == "af_heart"
    )

    # HTTP /api/tts/speak and /api/tts/test return 400 for Auto-mode de/ko/ru/ar, 200 for explicit override & ja/zh
    client, _app = _make_client(tmp_path)
    client.post(
        "/api/settings",
        json={
            "tts_provider": "kokoro",
            "tts_base_url": "http://localhost:8880/v1",
            "tts_model": "kokoro",
            "tts_voices": {},
        },
    )

    synth_calls: list[dict[str, str]] = []

    def fake_http(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        import json as _json

        if url.endswith("/audio/voices"):
            return HttpResponse(
                url=url,
                status=200,
                headers={"content-type": "application/json"},
                body=b'{"voices": ["af_heart", "jf_alpha", "zf_xiaobei"]}',
                content_type="application/json",
                charset_hint="utf-8",
            )
        payload = _json.loads((body or b"{}").decode("utf-8"))
        synth_calls.append(payload)
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "audio/mpeg"},
            body=b"ID3-kokoro-audio",
            content_type="audio/mpeg",
            charset_hint=None,
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_http):
        for lang in ("de", "ko", "ru", "ar"):
            res_speak = client.post("/api/tts/speak", json={"text": "Hallo", "role": "target", "lang": lang})
            assert res_speak.status_code == 400
            res_test = client.post(
                "/api/tts/test",
                json={"provider": "kokoro", "role": "target", "lang": lang, "text": "Hallo"},
            )
            assert res_test.status_code == 400
        assert synth_calls == []

        # Explicit override on de succeeds with HTTP 200
        res_override = client.post(
            "/api/tts/speak",
            json={"text": "Hallo", "role": "target", "lang": "de", "voice": "af_heart"},
        )
        assert res_override.status_code == 200
        assert synth_calls[-1]["voice"] == "af_heart"

        # ja and zh continue to succeed
        for lang, expected_voice in (("ja", "jf_alpha"), ("zh", "zf_xiaobei")):
            res_ok = client.post("/api/tts/speak", json={"text": "test", "role": "target", "lang": lang})
            assert res_ok.status_code == 200
            assert synth_calls[-1]["voice"] == expected_voice


def test_wave49a_tts_test_empty_voice_skips_saved_override(tmp_path: Path):
    client, _app = _make_client(tmp_path)
    client.post(
        "/api/settings",
        json={
            "tts_provider": "kokoro",
            "tts_base_url": "http://localhost:8880/v1",
            "tts_model": "kokoro",
            "tts_voices": {"kokoro": {"en": "bm_george", "es": "em_alex"}},
        },
    )

    synth_voices: list[str] = []

    def fake_http(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        import json as _json

        if url.endswith("/audio/voices"):
            return HttpResponse(
                url=url,
                status=200,
                headers={"content-type": "application/json"},
                body=b'{"voices": ["af_heart", "bm_george", "ef_dora", "em_alex"]}',
                content_type="application/json",
                charset_hint="utf-8",
            )
        payload = _json.loads((body or b"{}").decode("utf-8"))
        synth_voices.append(payload["voice"])
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "audio/mpeg"},
            body=b"ID3-audio",
            content_type="audio/mpeg",
            charset_hint=None,
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_http):
        # Explicit empty string (Auto) must ignore saved override bm_george and resolve default af_heart
        res_auto = client.post(
            "/api/tts/test",
            json={
                "provider": "kokoro",
                "base_url": "http://localhost:8880/v1",
                "model": "kokoro",
                "role": "base",
                "voice": "",
                "lang": "en",
            },
        )
        assert res_auto.status_code == 200
        assert synth_voices[-1] == "af_heart"

        # Whitespace-only voice also resolves Auto without saved override
        res_ws = client.post(
            "/api/tts/test",
            json={
                "provider": "kokoro",
                "base_url": "http://localhost:8880/v1",
                "model": "kokoro",
                "role": "target",
                "voice": "   ",
                "lang": "es",
            },
        )
        assert res_ws.status_code == 200
        assert synth_voices[-1] == "ef_dora"

        # Omitted voice still honors saved override bm_george
        res_omitted = client.post(
            "/api/tts/test",
            json={
                "provider": "kokoro",
                "base_url": "http://localhost:8880/v1",
                "model": "kokoro",
                "role": "base",
                "lang": "en",
            },
        )
        assert res_omitted.status_code == 200
        assert synth_voices[-1] == "bm_george"







"""Tests for Wave 14A backend architecture splits, per-App voice cache isolation, and shared helpers."""

from __future__ import annotations

import threading
from pathlib import Path
from unittest import mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import llm as llm_mod
from app import net
from app import tts as tts_mod
from app.api import _is_loopback_host, create_app, schemas
from app.api.errors import map_upstream_status
from app.api.probes import format_origin, redact_probe_error, resolve_probe_credentials
from app.config import Settings
from app.errors import OperationCancelled
from app.net import HttpResponse
from app.runtime import App
from app.tts import RemoteVoiceCache, fetch_remote_voices, probe_remote_voices

ROOT = Path(__file__).resolve().parents[3]
CSRF_HEADERS = {"X-Diglota-Request": "1"}


def _make_isolated_app(tmp_path: Path, name: str) -> tuple[TestClient, App]:
    settings = Settings(
        corpus_dir=ROOT / "corpus",
        data_dir=tmp_path / name,
        llm_base_url="",
        llm_api_key="",
        llm_model="",
        tts_provider="kokoro",
        tts_base_url="http://localhost:8880/v1",
        tts_api_key="",
        tts_model="kokoro",
        tts_voices="",
    )
    application = App(settings)
    application.library.refresh()
    client = TestClient(create_app(application))
    return client, application


def test_per_app_remote_voice_cache_isolation(tmp_path: Path):
    """Two concurrent App instances maintain independent voice caches and invalidations."""
    client_a, app_a = _make_isolated_app(tmp_path, "app_a")
    client_b, app_b = _make_isolated_app(tmp_path, "app_b")
    assert app_a.tts_voices_cache is not app_b.tts_voices_cache

    calls: list[str] = []
    voice_seq = iter(["voice_a1", "voice_b1", "voice_a2"])

    def fake_http_request(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        calls.append(url)
        vid = next(voice_seq)
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "application/json"},
            body=f'{{"voices": ["{vid}"]}}'.encode(),
            content_type="application/json",
            charset_hint="utf-8",
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_http_request):
        # Populate app_a -> 1 upstream call
        ra1 = client_a.get("/api/tts/voices")
        assert ra1.status_code == 200
        assert [v["id"] for v in ra1.json()["voices"]] == ["voice_a1"]
        assert len(calls) == 1

        # app_b must NOT hit app_a's cache -> triggers 2nd upstream call
        rb1 = client_b.get("/api/tts/voices")
        assert rb1.status_code == 200
        assert [v["id"] for v in rb1.json()["voices"]] == ["voice_b1"]
        assert len(calls) == 2

        # Clearing app_a's cache must NOT invalidate app_b's cache
        cleared = client_a.post("/api/tts/cache/clear", headers=CSRF_HEADERS)
        assert cleared.status_code == 200

        rb2 = client_b.get("/api/tts/voices")
        assert rb2.status_code == 200
        assert [v["id"] for v in rb2.json()["voices"]] == ["voice_b1"]
        assert len(calls) == 2

        # app_a must refetch after its own clear -> 3rd upstream call
        ra2 = client_a.get("/api/tts/voices")
        assert ra2.status_code == 200
        assert [v["id"] for v in ra2.json()["voices"]] == ["voice_a2"]
        assert len(calls) == 3


def test_remote_voice_cache_injectable_clock():
    """RemoteVoiceCache honors an injectable monotonic clock without patching time.monotonic."""
    now = [500.0]
    cache = RemoteVoiceCache(clock=lambda: now[0])
    calls = [0]

    def fake_http_request(url, *, method="GET", headers=None, body=None, policy=None, **kwargs):
        calls[0] += 1
        return HttpResponse(
            url=url,
            status=200,
            headers={"content-type": "application/json"},
            body=f'{{"voices": ["v{calls[0]}"]}}'.encode(),
            content_type="application/json",
            charset_hint="utf-8",
        )

    with mock.patch("app.tts.net.http_request", side_effect=fake_http_request):
        v1 = fetch_remote_voices(
            base_url="http://localhost:8880/v1",
            api_key="",
            provider="kokoro",
            voice_cache=cache,
        )
        v2 = probe_remote_voices(
            base_url="http://localhost:8880/v1",
            api_key="",
            provider="kokoro",
            voice_cache=cache,
        ).voices
        assert v1 == v2 == [{"id": "v1", "name": "v1", "lang": ""}]
        assert calls[0] == 1

        now[0] += tts_mod.REMOTE_VOICES_TTL_SECONDS + 1.0
        v3 = fetch_remote_voices(
            base_url="http://localhost:8880/v1",
            api_key="",
            provider="kokoro",
            voice_cache=cache,
        )
        assert v3 == [{"id": "v2", "name": "v2", "lang": ""}]
        assert calls[0] == 2


def test_shared_net_helpers():
    assert "Mozilla/5.0" in net.BROWSER_USER_AGENT
    assert net.redact_secret("bad key sk-secret-1234", "sk-secret-1234") == "bad key ***"
    assert net.redact_secret("", "sk-secret-1234", default="fallback") == "fallback"
    assert len(net.redact_secret("x" * 500, "", max_len=50)) == 50

    ev = threading.Event()
    ev.set()
    with pytest.raises(OperationCancelled):
        net.wait_retry(
            5.0,
            cancel_event=ev,
            cancel_check=lambda: (_ for _ in ()).throw(OperationCancelled("stopped")),
        )


def test_api_errors_probes_and_settings_prepare_panel_changes(tmp_path: Path):
    for code in (400, 401, 403, 404, 429):
        assert map_upstream_status(code) == code
    assert map_upstream_status(500) == 502
    assert map_upstream_status(None) == 502

    assert redact_probe_error("failed with sk-abc123", "sk-abc123") == "failed with ***"
    assert format_origin("https://api.example.com/v1") == "https://api.example.com:443"
    assert format_origin("not-a-url") == "<unknown>"

    # Origin-scoped fallback preserves saved key on same origin, clears on different origin
    url, key = resolve_probe_credentials(
        raw_url="https://api.example.com/v2",
        raw_key="",
        saved_base_url="https://api.example.com/v1",
        saved_api_key="sk-saved-1234",
        missing_url_detail="no url",
        missing_key_detail="no key",
    )
    assert url == "https://api.example.com/v2"
    assert key == "sk-saved-1234"

    with pytest.raises(HTTPException) as exc_info:
        resolve_probe_credentials(
            raw_url="https://other.example.com/v1",
            raw_key="",
            saved_base_url="https://api.example.com/v1",
            saved_api_key="sk-saved-1234",
            missing_url_detail="no url",
            missing_key_detail="no key",
        )
    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "no key"

    # Settings.prepare_panel_changes validates URLs, providers, and clears key on origin change
    settings = Settings(
        data_dir=tmp_path / "data",
        llm_base_url="https://api.example.com/v1",
        llm_api_key="sk-old-key",
        tts_base_url="https://tts.example.com/v1",
        tts_api_key="sk-tts-old",
    )
    prepared = settings.prepare_panel_changes(
        {
            "llm_base_url": "https://new.example.com/v1",
            "tts_provider": "browser",
        }
    )
    assert prepared["llm_api_key"] == ""
    assert prepared["tts_provider"] == "browser"
    assert prepared["tts_base_url"] == ""
    assert prepared["tts_model"] == ""

    with pytest.raises(ValueError, match="unknown TTS provider"):
        settings.prepare_panel_changes({"tts_provider": "bogus_provider"})


def test_facade_exports_parity():
    assert callable(_is_loopback_host)
    assert schemas.SettingsPatch is schemas.SettingsBody
    assert hasattr(llm_mod, "LLMClient")
    assert hasattr(llm_mod, "LLMError")
    assert hasattr(llm_mod, "LLMResult")
    assert hasattr(llm_mod, "MAX_LLM_RESPONSE_BYTES")
    assert hasattr(llm_mod, "_strip_thinking")
    assert hasattr(llm_mod, "urllib")
    assert hasattr(tts_mod, "RemoteVoiceCache")
    assert hasattr(tts_mod, "TTSDiskCache")
    assert hasattr(tts_mod, "clear_remote_voices_cache")
    assert hasattr(tts_mod, "_VOICES_CACHE")

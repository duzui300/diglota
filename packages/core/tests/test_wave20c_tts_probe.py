"""Tests for Wave 20C: TTS voice probe API key forwarding and provider-scoped voice resolution."""

from __future__ import annotations

import json
from pathlib import Path
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.api.schemas.tts import TTSVoicesResponse
from app.config import Settings
from app.runtime import App
from app.tts import (
    TTSResult,
    clear_remote_voices_cache,
    default_model_for_provider,
    resolve_voice,
    sample_sentence_for,
)
from app.tts.voices import RemoteVoicesProbe

ROOT = Path(__file__).resolve().parents[3]
CSRF_HEADERS = {"X-Diglota-Request": "1"}


@pytest.fixture(autouse=True)
def _reset_remote_voices_cache():
    clear_remote_voices_cache()
    yield
    clear_remote_voices_cache()


def _make_client(
    tmp_path: Path,
    *,
    tts_provider: str = "browser",
    tts_base_url: str = "",
    tts_api_key: str = "",
    tts_model: str = "",
    tts_voices: str = "",
) -> tuple[TestClient, App]:
    settings = Settings(
        corpus_dir=ROOT / "corpus",
        data_dir=tmp_path / "data",
        llm_base_url="",
        llm_api_key="",
        llm_model="",
        tts_provider=tts_provider,
        tts_base_url=tts_base_url,
        tts_api_key=tts_api_key,
        tts_model=tts_model,
        tts_voices=tts_voices,
    )
    application = App(settings)
    application.library.refresh()
    client = TestClient(create_app(application))
    return client, application


def test_probe_new_remote_origin_with_unsaved_api_key(tmp_path: Path):
    client, _ = _make_client(tmp_path, tts_provider="browser")
    captured: list[dict[str, object]] = []

    def fake_probe(**kwargs):
        captured.append(kwargs)
        return RemoteVoicesProbe(
            voices=[{"id": "alloy", "name": "Alloy", "lang": "en"}],
            reachable=True,
            error=None,
            fallback_used=False,
            latency_ms=35,
        )

    with mock.patch("app.api.routes.tts.probe_remote_voices", side_effect=fake_probe):
        res = client.post(
            "/api/tts/voices/probe",
            json={
                "provider": "openai",
                "base_url": "https://api.openai.com/v1",
                "api_key": "sk-unsaved-probe-key",
                "refresh": True,
            },
            headers=CSRF_HEADERS,
        )

    assert res.status_code == 200
    data = res.json()
    assert data["ready"] is True
    assert data["reachable"] is True
    assert data["error"] is None
    assert [v["id"] for v in data["voices"]] == ["alloy"]
    assert len(captured) == 1
    assert captured[0]["api_key"] == "sk-unsaved-probe-key"
    assert captured[0]["base_url"] == "https://api.openai.com/v1"


def test_probe_rotated_api_key_on_saved_origin(tmp_path: Path):
    client, _ = _make_client(
        tmp_path,
        tts_provider="openai",
        tts_base_url="https://api.openai.com/v1",
        tts_api_key="sk-saved-old",
        tts_model="tts-1",
    )
    captured: list[dict[str, object]] = []

    def fake_probe(**kwargs):
        captured.append(kwargs)
        return RemoteVoicesProbe(
            voices=[{"id": "nova", "name": "Nova", "lang": "en"}],
            reachable=True,
            error=None,
            fallback_used=False,
            latency_ms=28,
        )

    with mock.patch("app.api.routes.tts.probe_remote_voices", side_effect=fake_probe):
        res = client.post(
            "/api/tts/voices/probe",
            json={"api_key": "sk-rotated-new", "refresh": True},
            headers=CSRF_HEADERS,
        )

    assert res.status_code == 200
    data = res.json()
    assert data["ready"] is True
    assert data["reachable"] is True
    assert len(captured) == 1
    assert captured[0]["api_key"] == "sk-rotated-new"
    assert captured[0]["base_url"] == "https://api.openai.com/v1"


def test_probe_empty_api_key_on_different_origin_does_not_reuse_saved_key(tmp_path: Path):
    client, _ = _make_client(
        tmp_path,
        tts_provider="openai",
        tts_base_url="https://api.openai.com/v1",
        tts_api_key="sk-saved-secret",
        tts_model="tts-1",
    )

    with mock.patch("app.api.routes.tts.probe_remote_voices") as mocked_probe:
        res = client.post(
            "/api/tts/voices/probe",
            json={
                "provider": "openai",
                "base_url": "https://other-tts.example.com/v1",
                "api_key": "",
                "refresh": True,
            },
            headers=CSRF_HEADERS,
        )

    assert res.status_code == 200
    data = res.json()
    assert data["ready"] is False
    assert data["reachable"] is False
    assert data["fallback_used"] is True
    assert data["error"] == "TTS API key is required for non-local endpoints."
    mocked_probe.assert_not_called()


def test_probe_blank_api_key_on_same_origin_falls_back_to_saved_key(tmp_path: Path):
    client, _ = _make_client(
        tmp_path,
        tts_provider="openai",
        tts_base_url="https://api.openai.com/v1",
        tts_api_key="sk-saved-origin",
        tts_model="tts-1",
    )
    captured: list[dict[str, object]] = []

    def fake_probe(**kwargs):
        captured.append(kwargs)
        return RemoteVoicesProbe(
            voices=[{"id": "alloy", "name": "Alloy", "lang": "en"}],
            reachable=True,
            error=None,
            fallback_used=False,
            latency_ms=19,
        )

    with mock.patch("app.api.routes.tts.probe_remote_voices", side_effect=fake_probe):
        res = client.post(
            "/api/tts/voices/probe",
            json={
                "provider": "openai",
                "base_url": "https://api.openai.com/v1",
                "api_key": "   ",
                "refresh": True,
            },
            headers=CSRF_HEADERS,
        )

    assert res.status_code == 200
    assert res.json()["reachable"] is True
    assert len(captured) == 1
    assert captured[0]["api_key"] == "sk-saved-origin"


def test_resolve_voice_and_schema_support_flat_and_provider_scoped_tts_voices(tmp_path: Path):
    # Legacy flat shape
    _, app_flat = _make_client(
        tmp_path / "flat",
        tts_provider="kokoro",
        tts_voices=json.dumps({"en-es": {"target": "ef_dora", "base": "af_heart"}}),
    )
    assert (
        resolve_voice(
            role="target",
            requested_voice=None,
            tts_voices=app_flat.settings.tts_voices,
            active_pair=app_flat.active_pair,
            pair="en-es",
            provider="kokoro",
        )
        == "ef_dora"
    )
    assert (
        resolve_voice(
            role="base",
            requested_voice=None,
            tts_voices=app_flat.settings.tts_voices,
            active_pair=app_flat.active_pair,
            pair="en-es",
            provider="kokoro",
        )
        == "af_heart"
    )

    # Provider-scoped shape
    scoped_payload = {
        "openai": {"en-es": {"target": "nova", "base": "alloy"}},
        "kokoro": {"en-es": {"target": "em_alex", "base": "bf_emma"}},
    }
    _, app_scoped = _make_client(
        tmp_path / "scoped",
        tts_provider="openai",
        tts_voices=json.dumps(scoped_payload),
    )
    assert (
        resolve_voice(
            role="target",
            requested_voice=None,
            tts_voices=app_scoped.settings.tts_voices,
            active_pair=app_scoped.active_pair,
            pair="en-es",
            provider="openai",
        )
        == "nova"
    )
    assert (
        resolve_voice(
            role="base",
            requested_voice=None,
            tts_voices=app_scoped.settings.tts_voices,
            active_pair=app_scoped.active_pair,
            pair="en-es",
            provider="openai",
        )
        == "alloy"
    )
    assert (
        resolve_voice(
            role="target",
            requested_voice=None,
            tts_voices=app_scoped.settings.tts_voices,
            active_pair=app_scoped.active_pair,
            pair="en-es",
            provider="kokoro",
        )
        == "em_alex"
    )
    assert (
        resolve_voice(
            role="base",
            requested_voice=None,
            tts_voices=app_scoped.settings.tts_voices,
            active_pair=app_scoped.active_pair,
            pair="en-es",
            provider="kokoro",
        )
        == "bf_emma"
    )

    # TTSVoicesResponse accepts both flat and provider-scoped saved_voices
    base_fields = {
        "provider": "openai",
        "ready": True,
        "model": "tts-1",
        "voices": [],
        "presets": [],
        "cache": {"files": 0, "bytes": 0, "max_bytes": 1000},
    }
    flat_resp = TTSVoicesResponse(**base_fields, saved_voices={"en-es": {"target": "nova"}})
    assert flat_resp.saved_voices["en-es"] == {"target": "nova"}
    scoped_resp = TTSVoicesResponse(**base_fields, saved_voices=scoped_payload)
    assert scoped_resp.saved_voices["openai"] == {"en-es": {"target": "nova", "base": "alloy"}}


@pytest.mark.parametrize(
    ("provider", "expected_model"),
    [
        ("browser", ""),
        ("browser_neural", "onnx-community/Kokoro-82M-v1.0-ONNX"),
        ("kokoro", "kokoro"),
        ("openedai", "tts-1"),
        ("openai", "tts-1"),
        ("openai_compat", "tts-1"),
        ("  KOKORO  ", "kokoro"),
        ("custom_unknown", "tts-1"),
    ],
)
def test_default_model_for_provider(provider: str, expected_model: str):
    assert default_model_for_provider(provider) == expected_model


@pytest.mark.parametrize("saved_provider", ["browser_neural", "browser"])
@pytest.mark.parametrize(
    ("target_provider", "base_url", "api_key", "expected_model"),
    [
        ("kokoro", "http://localhost:8880/v1", "", "kokoro"),
        ("openedai", "http://localhost:8000/v1", "", "tts-1"),
        ("openai", "https://api.openai.com/v1", "sk-probe-key", "tts-1"),
        ("openai_compat", "http://localhost:9000/v1", "", "tts-1"),
    ],
)
def test_probe_cross_provider_uses_target_preset_default_model(
    tmp_path: Path,
    saved_provider: str,
    target_provider: str,
    base_url: str,
    api_key: str,
    expected_model: str,
):
    client, _ = _make_client(tmp_path, tts_provider=saved_provider)

    def fake_probe(**kwargs):
        return RemoteVoicesProbe(
            voices=[{"id": "af_heart", "name": "Heart", "lang": "en"}],
            reachable=True,
            error=None,
            fallback_used=False,
            latency_ms=12,
        )

    with mock.patch("app.api.routes.tts.probe_remote_voices", side_effect=fake_probe):
        res = client.post(
            "/api/tts/voices/probe",
            json={
                "provider": target_provider,
                "base_url": base_url,
                "api_key": api_key,
                "refresh": True,
            },
            headers=CSRF_HEADERS,
        )

    assert res.status_code == 200
    data = res.json()
    assert data["provider"] == target_provider
    assert data["model"] == expected_model


def test_probe_same_provider_retains_custom_saved_model(tmp_path: Path):
    client, _ = _make_client(
        tmp_path,
        tts_provider="openai",
        tts_base_url="https://api.openai.com/v1",
        tts_api_key="sk-saved-key",
        tts_model="gpt-4o-mini-tts",
    )

    def fake_probe(**kwargs):
        return RemoteVoicesProbe(
            voices=[{"id": "alloy", "name": "Alloy", "lang": "en"}],
            reachable=True,
            error=None,
            fallback_used=False,
            latency_ms=15,
        )

    with mock.patch("app.api.routes.tts.probe_remote_voices", side_effect=fake_probe):
        res = client.post(
            "/api/tts/voices/probe",
            json={"provider": "openai", "refresh": True},
            headers=CSRF_HEADERS,
        )

    assert res.status_code == 200
    assert res.json()["model"] == "gpt-4o-mini-tts"


@pytest.mark.parametrize("saved_provider", ["browser_neural", "browser"])
@pytest.mark.parametrize(
    ("target_provider", "base_url", "api_key", "expected_model"),
    [
        ("kokoro", "http://localhost:8880/v1", "", "kokoro"),
        ("openedai", "http://localhost:8000/v1", "", "tts-1"),
        ("openai", "https://api.openai.com/v1", "sk-test-key", "tts-1"),
        ("openai_compat", "http://localhost:9000/v1", "", "tts-1"),
    ],
)
def test_tts_test_cross_provider_uses_target_preset_default_model(
    tmp_path: Path,
    saved_provider: str,
    target_provider: str,
    base_url: str,
    api_key: str,
    expected_model: str,
):
    client, _ = _make_client(tmp_path, tts_provider=saved_provider)
    captured: list[dict[str, object]] = []

    def fake_synthesize(**kwargs):
        captured.append(kwargs)
        return TTSResult(audio=b"ID3fake", content_type="audio/mpeg", cached=False, cache_key="k")

    with (
        mock.patch("app.api.routes.tts.synthesize_speech", side_effect=fake_synthesize),
        mock.patch("app.api.routes.tts._load_auto_remote_voices", return_value=None),
    ):
        res = client.post(
            "/api/tts/test",
            json={
                "provider": target_provider,
                "base_url": base_url,
                "api_key": api_key,
                "model": "",
                "lang": "en",
            },
            headers=CSRF_HEADERS,
        )

    assert res.status_code == 200
    assert len(captured) == 1
    assert captured[0]["model"] == expected_model


def test_tts_test_cross_provider_preserves_explicit_model_override(tmp_path: Path):
    client, _ = _make_client(tmp_path, tts_provider="browser_neural")
    captured: list[dict[str, object]] = []

    def fake_synthesize(**kwargs):
        captured.append(kwargs)
        return TTSResult(audio=b"ID3fake", content_type="audio/mpeg", cached=False, cache_key="k")

    with (
        mock.patch("app.api.routes.tts.synthesize_speech", side_effect=fake_synthesize),
        mock.patch("app.api.routes.tts._load_auto_remote_voices", return_value=None),
    ):
        res = client.post(
            "/api/tts/test",
            json={
                "provider": "openai",
                "base_url": "https://api.openai.com/v1",
                "api_key": "sk-test-key",
                "model": "tts-1-hd",
                "lang": "en",
            },
            headers=CSRF_HEADERS,
        )

    assert res.status_code == 200
    assert len(captured) == 1
    assert captured[0]["model"] == "tts-1-hd"


def test_tts_test_same_provider_retains_custom_saved_model(tmp_path: Path):
    client, _ = _make_client(
        tmp_path,
        tts_provider="openai",
        tts_base_url="https://api.openai.com/v1",
        tts_api_key="sk-saved-key",
        tts_model="gpt-4o-mini-tts",
    )
    captured: list[dict[str, object]] = []

    def fake_synthesize(**kwargs):
        captured.append(kwargs)
        return TTSResult(audio=b"ID3fake", content_type="audio/mpeg", cached=False, cache_key="k")

    with (
        mock.patch("app.api.routes.tts.synthesize_speech", side_effect=fake_synthesize),
        mock.patch("app.api.routes.tts._load_auto_remote_voices", return_value=None),
    ):
        res = client.post(
            "/api/tts/test",
            json={"provider": "openai", "lang": "en"},
            headers=CSRF_HEADERS,
        )

    assert res.status_code == 200
    assert len(captured) == 1
    assert captured[0]["model"] == "gpt-4o-mini-tts"


def test_sample_sentence_for_hindi_and_tts_test_default_text(tmp_path: Path):
    expected_hi = "नमस्ते, यह आपके द्विभाषी पठन सत्र के लिए एक आवाज़ नमूना है।"
    assert sample_sentence_for("hi") == expected_hi
    assert sample_sentence_for("hi-IN") == expected_hi

    client, _ = _make_client(tmp_path, tts_provider="browser_neural")
    captured: list[dict[str, object]] = []

    def fake_synthesize(**kwargs):
        captured.append(kwargs)
        return TTSResult(audio=b"ID3fake", content_type="audio/mpeg", cached=False, cache_key="k")

    with (
        mock.patch("app.api.routes.tts.synthesize_speech", side_effect=fake_synthesize),
        mock.patch("app.api.routes.tts._load_auto_remote_voices", return_value=None),
    ):
        res = client.post(
            "/api/tts/test",
            json={
                "provider": "kokoro",
                "base_url": "http://localhost:8880/v1",
                "lang": "hi-IN",
            },
            headers=CSRF_HEADERS,
        )

    assert res.status_code == 200
    assert len(captured) == 1
    assert captured[0]["model"] == "kokoro"
    assert captured[0]["text"] == expected_hi


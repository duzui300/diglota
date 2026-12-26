"""Wave 20B tests for provider-scoped TTS voice overrides and schema validation."""

from __future__ import annotations

import json

from app.api.schemas.system import SettingsBody, StatusTTSInfo, TTSSettingsInfo
from app.config import parse_tts_voices, parse_tts_voices_by_provider


def test_parse_tts_voices_supports_provider_scoped_and_legacy_flat() -> None:
    scoped = parse_tts_voices(
        {
            "Browser_Neural": {"EN-ES": {"target": "ef_dora", "base": "af_heart"}},
            "openai": {"en-es": {"target": "nova"}},
        }
    )
    assert scoped == {
        "browser_neural": {"en-es": {"target": "ef_dora", "base": "af_heart"}},
        "openai": {"en-es": {"target": "nova"}},
    }

    legacy = parse_tts_voices({"EN-ES": {"target": "nova", "base": "alloy"}})
    assert legacy == {"en-es": {"target": "nova", "base": "alloy"}}

    migrated = parse_tts_voices(
        json.dumps({"en-es": {"target": "nova", "base": "alloy"}}),
        default_provider="openai",
    )
    assert migrated == {"openai": {"en-es": {"target": "nova", "base": "alloy"}}}


def test_parse_tts_voices_by_provider_always_returns_provider_buckets() -> None:
    from_legacy = parse_tts_voices_by_provider(
        {"en-es": {"target": "ef_dora"}},
        default_provider="browser_neural",
    )
    assert from_legacy == {"browser_neural": {"en-es": {"target": "ef_dora"}}}

    from_scoped = parse_tts_voices_by_provider(
        {"browser": {"en-de": {"target": "de-natural"}}, "kokoro": {"en-es": {"target": "ef_dora"}}},
        default_provider="openai",
    )
    assert from_scoped == {
        "browser": {"en-de": {"target": "de-natural"}},
        "kokoro": {"en-es": {"target": "ef_dora"}},
    }


def test_system_schemas_accept_both_provider_scoped_and_flat_voice_maps() -> None:
    scoped_map = {
        "browser_neural": {"en-es": {"target": "ef_dora", "base": "af_heart"}},
        "browser": {"en-de": {"target": "de-natural"}},
    }
    flat_map = {"en-es": {"target": "nova", "base": "alloy"}}

    body_scoped = SettingsBody(tts_voices=scoped_map)
    assert body_scoped.tts_voices == scoped_map

    body_flat = SettingsBody(tts_voices=flat_map)
    assert body_flat.tts_voices == flat_map

    status_tts = StatusTTSInfo(
        provider="browser_neural",
        configured=True,
        ready=True,
        voices=scoped_map,
    )
    assert status_tts.voices == scoped_map

    settings_tts = TTSSettingsInfo(
        provider="browser_neural",
        base_url="",
        model="onnx-community/Kokoro-82M-v1.0-ONNX",
        local=True,
        key_set=False,
        key_hint="",
        configured=True,
        ready=True,
        voices=scoped_map,
    )
    assert settings_tts.voices == scoped_map

"""Settings panel schema constants, TTS voice parsing, and diff validation."""

from __future__ import annotations

import json
from typing import Any

from ..net.urls import url_origin, validate_base_url
from ..tts.presets import is_browser_tts_provider
from ..tts.voice_overrides import (
    parse_tts_voices as parse_tts_voices,
)
from ..tts.voice_overrides import (
    parse_tts_voices_by_provider as parse_tts_voices_by_provider,
)

# The settings the panel owns, in the order it shows them. Anything not listed here
# comes from the environment alone.
PANEL_KEYS = (
    "llm_base_url",
    "llm_api_key",
    "llm_model",
    "lookup_llm_base_url",
    "lookup_llm_api_key",
    "lookup_llm_model",
    "weave_llm_base_url",
    "weave_llm_api_key",
    "weave_llm_model",
    "active_pair",
    "tts_provider",
    "tts_base_url",
    "tts_api_key",
    "tts_model",
    "tts_voices",
)

TTS_PROVIDERS = ("browser", "browser_neural", "kokoro", "openedai", "openai", "openai_compat")

_LLM_PANEL_ROLES = (
    ("llm_base_url", "llm_api_key", "default"),
    ("lookup_llm_base_url", "lookup_llm_api_key", "lookup"),
    ("weave_llm_base_url", "weave_llm_api_key", "weave"),
)


def origin_mismatch(old_url: str, new_url: str) -> bool:
    """True when both URLs have valid HTTP(S) origins and they differ."""
    old_origin = url_origin(old_url)
    new_origin = url_origin(new_url)
    return bool(old_origin and new_origin and old_origin != new_origin)


def _prepare_llm_panel_changes(settings: Any, changes: dict[str, Any]) -> None:
    for url_key, key_field, role in _LLM_PANEL_ROLES:
        if url_key not in changes or not str(changes[url_key]).strip():
            continue
        validated = validate_base_url(str(changes[url_key]))
        changes[url_key] = validated
        active_url = getattr(settings, url_key, "") or settings.resolve_llm(role).base_url
        if key_field not in changes and origin_mismatch(active_url, validated):
            changes[key_field] = ""


def _prepare_tts_provider_change(changes: dict[str, Any]) -> None:
    if "tts_provider" not in changes:
        return
    provider = str(changes["tts_provider"] or "").strip().lower()
    if provider and provider not in TTS_PROVIDERS:
        raise ValueError(
            f"unknown TTS provider {provider!r} (expected one of: {', '.join(TTS_PROVIDERS)})"
        )
    changes["tts_provider"] = provider
    if is_browser_tts_provider(provider):
        changes["tts_base_url"] = ""
        changes["tts_model"] = ""


def _prepare_tts_url_change(settings: Any, changes: dict[str, Any]) -> None:
    if "tts_base_url" not in changes or not str(changes["tts_base_url"]).strip():
        return
    validated = validate_base_url(str(changes["tts_base_url"]))
    changes["tts_base_url"] = validated
    if "tts_api_key" not in changes and origin_mismatch(settings.resolve_tts().base_url, validated):
        changes["tts_api_key"] = ""


def _prepare_tts_voices_change(settings: Any, changes: dict[str, Any]) -> None:
    if "tts_voices" not in changes:
        return
    default_provider = str(
        changes.get("tts_provider") or getattr(settings.resolve_tts(), "provider", "") or "browser"
    ).strip().lower() or "browser"
    active_pair = str(changes.get("active_pair") or getattr(settings, "active_pair", "") or "").strip() or None
    parsed_voices = parse_tts_voices(
        changes["tts_voices"],
        default_provider=default_provider,
        active_pair=active_pair,
    )
    changes["tts_voices"] = json.dumps(parsed_voices, sort_keys=True) if parsed_voices else ""


def prepare_panel_changes(settings: Any, raw_changes: dict[str, Any]) -> dict[str, str]:
    """Validate URLs/providers and clear stale keys on origin changes for panel saves."""
    changes: dict[str, Any] = dict(raw_changes)
    _prepare_llm_panel_changes(settings, changes)
    _prepare_tts_provider_change(changes)
    _prepare_tts_url_change(settings, changes)
    _prepare_tts_voices_change(settings, changes)
    return {key: str(value) for key, value in changes.items()}

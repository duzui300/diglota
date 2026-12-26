"""Settings panel schema constants, TTS voice parsing, and diff validation."""

from __future__ import annotations

import json
from typing import Any

from ..net.urls import url_origin, validate_base_url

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


def _decode_voices_mapping(raw: str | dict[str, Any] | None) -> dict[Any, Any] | None:
    if not raw:
        return None
    data: object = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (ValueError, json.JSONDecodeError):
            return None
    return data if isinstance(data, dict) else None


def _extract_pair_voice_roles(entry: Any) -> dict[str, str]:
    if not isinstance(entry, dict):
        return {}
    roles: dict[str, str] = {}
    for role in ("target", "base"):
        val = entry.get(role)
        if isinstance(val, str) and val.strip():
            roles[role] = val.strip()[:160]
    return roles


def _is_flat_pair_voices(data: dict[Any, Any]) -> bool:
    for entry in data.values():
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("target"), str) or isinstance(entry.get("base"), str):
            return True
    return False


def _clean_pair_voice_map(data: dict[Any, Any]) -> dict[str, dict[str, str]]:
    cleaned: dict[str, dict[str, str]] = {}
    for pair_key, entry in data.items():
        if not isinstance(pair_key, str) or not pair_key.strip():
            continue
        roles = _extract_pair_voice_roles(entry)
        if roles:
            cleaned[pair_key.strip().lower()] = roles
    return cleaned


def _clean_scoped_voice_map(data: dict[Any, Any]) -> dict[str, dict[str, dict[str, str]]]:
    scoped: dict[str, dict[str, dict[str, str]]] = {}
    for provider_key, pairs in data.items():
        if not isinstance(provider_key, str) or not isinstance(pairs, dict):
            continue
        norm_provider = provider_key.strip().lower()
        pair_map = _clean_pair_voice_map(pairs) if norm_provider else {}
        if pair_map:
            scoped[norm_provider] = pair_map
    return scoped


def parse_tts_voices_by_provider(
    raw: str | dict[str, Any] | None,
    *,
    default_provider: str = "browser",
) -> dict[str, dict[str, dict[str, str]]]:
    """Parse voice overrides into ``{provider: {pair_id: {target, base}}}``.

    Legacy flat ``{pair_id: {target, base}}`` maps are scoped under ``default_provider``.
    """
    data = _decode_voices_mapping(raw)
    if data is None:
        return {}
    if _is_flat_pair_voices(data):
        pair_map = _clean_pair_voice_map(data)
        provider_key = str(default_provider or "browser").strip().lower() or "browser"
        return {provider_key: pair_map} if pair_map else {}
    return _clean_scoped_voice_map(data)


def parse_tts_voices(
    raw: str | dict[str, Any] | None,
    *,
    default_provider: str | None = None,
) -> dict[str, Any]:
    """Parse voice overrides from a JSON string or dict.

    Supports both provider-scoped ``{provider: {pair_id: {target, base}}}`` and
    legacy flat ``{pair_id: {target, base}}`` payloads. When ``default_provider``
    is provided, legacy flat payloads are migrated into that provider bucket.
    """
    data = _decode_voices_mapping(raw)
    if data is None:
        return {}
    if _is_flat_pair_voices(data):
        pair_map = _clean_pair_voice_map(data)
        if default_provider:
            provider_key = str(default_provider).strip().lower()
            if provider_key:
                return {provider_key: pair_map} if pair_map else {}
        return pair_map
    return _clean_scoped_voice_map(data)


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
    if provider in ("browser", "browser_neural"):
        changes["tts_base_url"] = ""
        changes["tts_model"] = ""


def _prepare_tts_url_change(settings: Any, changes: dict[str, Any]) -> None:
    if "tts_base_url" not in changes or not str(changes["tts_base_url"]).strip():
        return
    validated = validate_base_url(str(changes["tts_base_url"]))
    changes["tts_base_url"] = validated
    if "tts_api_key" not in changes and origin_mismatch(settings.resolve_tts().base_url, validated):
        changes["tts_api_key"] = ""


def _prepare_tts_voices_change(changes: dict[str, Any]) -> None:
    if "tts_voices" not in changes:
        return
    parsed_voices = parse_tts_voices(changes["tts_voices"])
    changes["tts_voices"] = json.dumps(parsed_voices, sort_keys=True) if parsed_voices else ""


def prepare_panel_changes(settings: Any, raw_changes: dict[str, Any]) -> dict[str, str]:
    """Validate URLs/providers and clear stale keys on origin changes for panel saves."""
    changes: dict[str, Any] = dict(raw_changes)
    _prepare_llm_panel_changes(settings, changes)
    _prepare_tts_provider_change(changes)
    _prepare_tts_url_change(settings, changes)
    _prepare_tts_voices_change(changes)
    return {key: str(value) for key, value in changes.items()}

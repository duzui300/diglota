"""Pure TTS voice-override parsing and legacy pair-keyed migration helpers."""

from __future__ import annotations

import json
from typing import Any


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


def _norm_lang_code(lang: str | None) -> str:
    return (lang or "").strip().lower().replace("_", "-").split("-", 1)[0]


def _split_pair_id(pair_id: str) -> tuple[str, str] | None:
    cleaned = pair_id.strip().lower().replace("_", "-")
    parts = [part.strip() for part in cleaned.split("-")]
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    base_lang = _norm_lang_code(parts[0])
    target_lang = _norm_lang_code(parts[1])
    if not base_lang or not target_lang:
        return None
    return base_lang, target_lang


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


def _ordered_pair_keys(keys: list[str], active_pair: str | None = None) -> list[str]:
    norm_active = (active_pair or "").strip().lower().replace("_", "-")
    ordered = sorted(keys)
    if norm_active and norm_active in ordered:
        ordered.remove(norm_active)
        ordered.insert(0, norm_active)
    return ordered


def _migrate_pair_entries_to_lang_map(
    pair_entries: dict[str, dict[str, str]],
    *,
    active_pair: str | None = None,
    existing: dict[str, str] | None = None,
) -> dict[str, str]:
    lang_map: dict[str, str] = dict(existing or {})
    for pair_key in _ordered_pair_keys(list(pair_entries.keys()), active_pair=active_pair):
        split = _split_pair_id(pair_key)
        if split is None:
            continue
        base_lang, target_lang = split
        roles = pair_entries[pair_key]
        if roles.get("target") and target_lang not in lang_map:
            lang_map[target_lang] = roles["target"]
        if roles.get("base") and base_lang not in lang_map:
            lang_map[base_lang] = roles["base"]
    return lang_map


def _clean_pair_voice_map(data: dict[Any, Any]) -> dict[str, dict[str, str]]:
    cleaned: dict[str, dict[str, str]] = {}
    for pair_key, entry in data.items():
        if not isinstance(pair_key, str) or not pair_key.strip():
            continue
        roles = _extract_pair_voice_roles(entry)
        if roles:
            cleaned[pair_key.strip().lower().replace("_", "-")] = roles
    return cleaned


def _clean_provider_lang_map(
    entries: dict[Any, Any],
    *,
    active_pair: str | None = None,
) -> dict[str, str]:
    direct_langs: dict[str, str] = {}
    legacy_pairs: dict[str, dict[str, str]] = {}
    for raw_key, raw_val in entries.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            continue
        if isinstance(raw_val, str):
            voice_id = raw_val.strip()[:160]
            lang_code = _norm_lang_code(raw_key)
            if lang_code and voice_id:
                direct_langs[lang_code] = voice_id
        elif isinstance(raw_val, dict):
            roles = _extract_pair_voice_roles(raw_val)
            if roles:
                legacy_pairs[raw_key.strip().lower().replace("_", "-")] = roles
    if not legacy_pairs:
        return direct_langs
    return _migrate_pair_entries_to_lang_map(
        legacy_pairs,
        active_pair=active_pair,
        existing=direct_langs,
    )


def _clean_scoped_voice_map(
    data: dict[Any, Any],
    *,
    active_pair: str | None = None,
) -> dict[str, dict[str, str]]:
    scoped: dict[str, dict[str, str]] = {}
    for provider_key, bucket in data.items():
        if not isinstance(provider_key, str) or not isinstance(bucket, dict):
            continue
        norm_provider = provider_key.strip().lower()
        lang_map = _clean_provider_lang_map(bucket, active_pair=active_pair) if norm_provider else {}
        if lang_map:
            scoped[norm_provider] = lang_map
    return scoped


def parse_tts_voices_by_provider(
    raw: str | dict[str, Any] | None,
    *,
    default_provider: str = "browser",
    active_pair: str | None = None,
) -> dict[str, dict[str, str]]:
    """Parse voice overrides into ``{provider: {lang_code: voice_id}}``.

    Supports canonical ``{provider: {lang_code: voice_id}}``, legacy provider-scoped
    ``{provider: {pair_id: {target, base}}}``, and legacy flat ``{pair_id: {target, base}}``
    maps (scoped under ``default_provider``).
    """
    data = _decode_voices_mapping(raw)
    if data is None:
        return {}
    if _is_flat_pair_voices(data):
        pair_map = _clean_pair_voice_map(data)
        lang_map = _migrate_pair_entries_to_lang_map(pair_map, active_pair=active_pair)
        provider_key = str(default_provider or "browser").strip().lower() or "browser"
        return {provider_key: lang_map} if lang_map else {}
    return _clean_scoped_voice_map(data, active_pair=active_pair)


def parse_tts_voices(
    raw: str | dict[str, Any] | None,
    *,
    default_provider: str | None = None,
    active_pair: str | None = None,
) -> dict[str, dict[str, str]]:
    """Parse voice overrides from a JSON string or dict into ``{provider: {lang_code: voice_id}}``.

    Supports canonical ``{provider: {lang_code: voice_id}}``, legacy provider-scoped
    ``{provider: {pair_id: {target, base}}}``, and legacy flat ``{pair_id: {target, base}}``
    payloads.
    """
    return parse_tts_voices_by_provider(
        raw,
        default_provider=str(default_provider or "browser"),
        active_pair=active_pair,
    )

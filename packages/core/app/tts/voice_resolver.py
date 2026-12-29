"""Request-time TTS voice resolution from overrides, saved mappings, and defaults."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .presets import _norm_lang_code, default_voice_for_lang, is_static_voice_provider
from .voice_overrides import parse_tts_voices_by_provider


def _pair_lang_for_role(pair: str, role_key: str) -> str | None:
    parts = [part.strip() for part in pair.lower().replace("_", "-").split("-")]
    if len(parts) == 2 and parts[0] and parts[1]:
        return parts[0] if role_key == "base" else parts[1]
    return None


def _resolve_effective_lang(
    *,
    pair: str | None,
    lang: str | None,
    role_key: str,
    active_pair: Any,
) -> str:
    cleaned_lang = (lang or "").strip()
    if cleaned_lang:
        return cleaned_lang
    cleaned_pair = (pair or "").strip()
    if cleaned_pair:
        pair_lang = _pair_lang_for_role(cleaned_pair, role_key)
        if pair_lang:
            return pair_lang
    return str(active_pair.base.code if role_key == "base" else active_pair.target.code)


def _saved_provider_voice(
    *,
    tts_voices: Any,
    eff_provider: str,
    active_pair: Any,
    pair: str | None,
    lang_code: str,
) -> str | None:
    if not lang_code:
        return None
    active_pair_id = (pair or "").strip() or str(getattr(active_pair, "id", "") or "")
    parsed_voices = parse_tts_voices_by_provider(
        tts_voices,
        default_provider=eff_provider,
        active_pair=active_pair_id or None,
    )
    provider_voices = parsed_voices.get(eff_provider) or {}
    return provider_voices.get(lang_code) or None


def resolve_voice(
    *,
    role: str,
    requested_voice: str | None,
    tts_voices: Any,
    active_pair: Any,
    provider: str | None = None,
    default_provider: str | None = None,
    pair: str | None = None,
    lang: str | None = None,
    remote_voices: list[dict[str, str]] | None = None,
    remote_voices_loader: Callable[[], list[dict[str, str]] | None] | None = None,
) -> str:
    """Resolve the effective TTS voice for a request using overrides, saved mappings, and defaults."""
    explicit = (requested_voice or "").strip()
    if explicit:
        return explicit

    eff_provider = (provider or default_provider or "openai_compat").strip().lower()
    role_key = "base" if role == "base" else "target"
    eff_lang = _resolve_effective_lang(pair=pair, lang=lang, role_key=role_key, active_pair=active_pair)
    saved_voice = _saved_provider_voice(
        tts_voices=tts_voices,
        eff_provider=eff_provider,
        active_pair=active_pair,
        pair=pair,
        lang_code=_norm_lang_code(eff_lang),
    )
    if saved_voice:
        return saved_voice

    if remote_voices is None and remote_voices_loader is not None and not is_static_voice_provider(eff_provider):
        remote_voices = remote_voices_loader()
    return default_voice_for_lang(eff_provider, eff_lang, remote_voices=remote_voices)

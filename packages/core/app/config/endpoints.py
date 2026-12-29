"""LLM and TTS endpoint resolution and safe non-secret API view builders."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..net.urls import is_local_base_url
from ..tts.presets import DEFAULT_BROWSER_NEURAL_MODEL, is_browser_tts_provider
from .panel import TTS_PROVIDERS, parse_tts_voices

LLM_ROLES = ("default", "lookup", "weave")


def key_hint_for(key: str) -> str:
    """Enough of a key to recognize which one is set, never disclosing the secret."""
    if not key:
        return ""
    return "set" if len(key) <= 8 else f"{key[:3]}…{key[-4:]}"


@dataclass(frozen=True)
class LLMEndpoint:
    """Resolved connection parameters for one LLM role (default, lookup, or weave)."""

    role: str
    base_url: str
    api_key: str = field(repr=False)
    model: str
    inherited: bool
    source: str | None
    local: bool
    ready: bool


@dataclass(frozen=True)
class TTSEndpoint:
    """Resolved connection parameters for the pluggable TTS provider."""

    provider: str
    base_url: str
    api_key: str = field(repr=False)
    model: str
    source: str | None
    local: bool
    ready: bool


def _resolve_default_llm(settings: Any) -> LLMEndpoint:
    base_url = settings.llm_base_url.rstrip("/")
    api_key, model = settings.llm_api_key, settings.llm_model
    local = is_local_base_url(base_url)
    ready = bool(base_url and model and (api_key or local))
    return LLMEndpoint("default", base_url, api_key, model, False, settings.llm_from, local, ready)


def _inherit_default_llm(role: str, default: LLMEndpoint) -> LLMEndpoint:
    return LLMEndpoint(
        role, default.base_url, default.api_key, default.model,
        True, default.source, default.local, default.ready,
    )


def _resolve_role_override_llm(settings: Any, role: str, prefix: str) -> LLMEndpoint:
    own_url = getattr(settings, f"{prefix}base_url").rstrip("/")
    own_key = getattr(settings, f"{prefix}api_key")
    own_model = getattr(settings, f"{prefix}model")
    default_url = settings.llm_base_url.rstrip("/")
    base_url = own_url or default_url
    same_endpoint = (not own_url) or (own_url == default_url)
    api_key = own_key or (settings.llm_api_key if same_endpoint else "")
    model = own_model or settings.llm_model
    local = is_local_base_url(base_url)
    ready = bool(base_url and model and (api_key or local))
    role_keys = {f"{prefix}base_url", f"{prefix}api_key", f"{prefix}model"}
    source = "app" if (set(settings.saved()) & role_keys) else "env"
    return LLMEndpoint(role, base_url, api_key, model, False, source, local, ready)


def resolve_llm(settings: Any, role: str = "default") -> LLMEndpoint:
    """Resolve effective endpoint credentials for ``default``, ``lookup``, or ``weave``."""
    if role not in LLM_ROLES:
        raise ValueError(f"unknown LLM role: {role!r}")
    if role == "default":
        return _resolve_default_llm(settings)
    prefix = f"{role}_llm_"
    has_override = bool(
        getattr(settings, f"{prefix}base_url").rstrip("/")
        or getattr(settings, f"{prefix}api_key")
        or getattr(settings, f"{prefix}model")
    )
    if not has_override:
        return _inherit_default_llm(role, settings.resolve_llm("default"))
    return _resolve_role_override_llm(settings, role, prefix)


def resolve_tts(settings: Any) -> TTSEndpoint:
    """Resolve effective connection parameters for the TTS provider."""
    provider = (settings.tts_provider or "browser").strip().lower()
    if provider not in TTS_PROVIDERS:
        provider = "browser"
    base_url = settings.tts_base_url.rstrip("/")
    api_key = settings.tts_api_key
    model = (settings.tts_model or "").strip()
    local = is_local_base_url(base_url)
    if is_browser_tts_provider(provider):
        local, ready, base_url, api_key = True, True, "", ""
        model = DEFAULT_BROWSER_NEURAL_MODEL if provider == "browser_neural" else ""
    else:
        ready = bool(base_url and (api_key or local))
    return TTSEndpoint(provider, base_url, api_key, model, settings.tts_from, local, ready)


def build_role_settings(settings: Any, role: str) -> dict[str, object]:
    """Safe, non-secret settings view for ``GET /api/settings``."""
    endpoint = settings.resolve_llm(role)
    if role == "default":
        return {
            "base_url": settings.llm_base_url,
            "model": settings.llm_model,
            "ready": endpoint.ready,
            "local": endpoint.local,
            "key_set": bool(settings.llm_api_key),
            "key_hint": key_hint_for(settings.llm_api_key),
            "from": settings.llm_from,
        }
    prefix = f"{role}_llm_"
    own_key = getattr(settings, f"{prefix}api_key")
    return {
        "base_url": getattr(settings, f"{prefix}base_url"),
        "model": getattr(settings, f"{prefix}model"),
        "effective_base_url": endpoint.base_url,
        "effective_model": endpoint.model,
        "override": not endpoint.inherited,
        "ready": endpoint.ready,
        "local": endpoint.local,
        "key_set": bool(own_key),
        "key_hint": key_hint_for(own_key),
        "effective_key_set": bool(endpoint.api_key),
        "from": None if endpoint.inherited else endpoint.source,
    }


def build_tts_settings(settings: Any) -> dict[str, object]:
    """Safe, non-secret TTS settings view for ``GET /api/settings``."""
    endpoint = settings.resolve_tts()
    is_non_remote = is_browser_tts_provider(endpoint.provider)
    return {
        "provider": endpoint.provider,
        "base_url": "" if is_non_remote else settings.tts_base_url,
        "model": endpoint.model if is_non_remote else settings.tts_model,
        "ready": endpoint.ready,
        "local": endpoint.local,
        "key_set": bool(settings.tts_api_key),
        "key_hint": key_hint_for(settings.tts_api_key),
        "voices": parse_tts_voices(
            settings.tts_voices,
            default_provider=endpoint.provider,
            active_pair=getattr(settings, "active_pair", None),
        ),
        "from": endpoint.source,
    }


def build_status_description(settings: Any) -> dict[str, object]:
    """What the status endpoint reports. Never includes key material."""
    default = settings.resolve_llm("default")
    lookup = settings.resolve_llm("lookup")
    weave = settings.resolve_llm("weave")
    tts = settings.resolve_tts()
    return {
        "env_file": str(settings.env_path) if settings.env_path else None,
        "corpus_dir": str(settings.corpus_dir),
        "corpus_present": settings.corpus_dir.is_dir(),
        "llm": {
            "ready": default.ready,
            "model": default.model or None,
            "base_url": default.base_url or None,
            "from": settings.llm_from,
            "lookup": {"ready": lookup.ready, "model": lookup.model or None, "override": not lookup.inherited},
            "weave": {"ready": weave.ready, "model": weave.model or None, "override": not weave.inherited},
        },
        "tts": {
            "provider": tts.provider,
            "ready": tts.ready,
            "model": tts.model or None,
            "base_url": tts.base_url or None,
            "voices": parse_tts_voices(
                settings.tts_voices,
                default_provider=tts.provider,
                active_pair=getattr(settings, "active_pair", None),
            ),
        },
        "language_pair": settings.active_pair,
    }

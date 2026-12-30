"""TTS orchestration helpers shared by API routes and callers."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from .client import synthesize_speech
from .presets import (
    SAMPLE_SENTENCES,
    TTS_PRESETS,
    RemoteVoicesProbe,
    TTSError,
    TTSResult,
    default_model_for_provider,
    is_browser_tts_provider,
    is_static_voice_provider,
    sample_sentence_for,
)
from .voice_overrides import parse_tts_voices
from .voice_probe import probe_remote_voices
from .voice_resolver import resolve_voice

log = logging.getLogger("diglot.tts")

AUTO_VOICE_PROBE_TIMEOUT = 2.0


def load_auto_remote_voices(
    application: Any,
    *,
    base_url: str,
    api_key: str,
    provider: str,
    probe_fn: Callable[..., RemoteVoicesProbe] = probe_remote_voices,
) -> list[dict[str, str]] | None:
    """Lazily probe cached remote voices for auto-mode voice selection (non-fatal)."""
    norm_provider = (provider or "").strip().lower()
    cleaned_url = (base_url or "").strip()
    if is_static_voice_provider(norm_provider) or not cleaned_url:
        return None
    try:
        probe = probe_fn(
            base_url=base_url,
            api_key=api_key,
            provider=norm_provider,
            proxy=application.settings.proxy or None,
            timeout=AUTO_VOICE_PROBE_TIMEOUT,
            refresh=False,
            voice_cache=application.tts_voices_cache,
        )
    except Exception as exc:
        log.warning("TTS auto voice discovery failed unexpectedly (%s): %s", norm_provider, type(exc).__name__)
        return None
    if probe.reachable and not probe.fallback_used and probe.voices:
        return probe.voices
    return None


def _probe_voices_for_response(
    application: Any,
    *,
    eff_provider: str,
    eff_base_url: str,
    eff_api_key: str,
    eff_ready: bool,
    refresh: bool,
    probe_fn: Callable[..., RemoteVoicesProbe],
) -> tuple[list[dict[str, str]], bool, str | None, bool, int | None]:
    if is_browser_tts_provider(eff_provider):
        return [], True, None, False, None
    if eff_ready:
        probe = probe_fn(
            base_url=eff_base_url,
            api_key=eff_api_key,
            provider=eff_provider,
            proxy=application.settings.proxy or None,
            refresh=refresh,
            voice_cache=application.tts_voices_cache,
        )
        return probe.voices, probe.reachable, probe.error, probe.fallback_used, probe.latency_ms
    error = (
        "Enter a TTS API base URL first."
        if not eff_base_url
        else "TTS API key is required for non-local endpoints."
    )
    return [], False, error, True, None


def build_tts_voices_response(
    application: Any,
    *,
    eff_provider: str,
    eff_model: str,
    eff_base_url: str,
    eff_api_key: str,
    eff_ready: bool,
    refresh: bool = False,
    probe_fn: Callable[..., RemoteVoicesProbe] = probe_remote_voices,
    parse_voices_fn: Callable[..., Any] = parse_tts_voices,
) -> dict[str, Any]:
    """Build the ``/api/tts/voices`` and ``/api/tts/voices/probe`` response payload."""
    voices, reachable, error, fallback_used, latency_ms = _probe_voices_for_response(
        application,
        eff_provider=eff_provider,
        eff_base_url=eff_base_url,
        eff_api_key=eff_api_key,
        eff_ready=eff_ready,
        refresh=refresh,
        probe_fn=probe_fn,
    )
    return {
        "provider": eff_provider,
        "ready": eff_ready,
        "model": eff_model,
        "voices": voices,
        "saved_voices": parse_voices_fn(
            application.settings.tts_voices,
            default_provider=eff_provider,
            active_pair=getattr(application.settings, "active_pair", None),
        ),
        "presets": [dict(p) for p in TTS_PRESETS],
        "samples": dict(SAMPLE_SENTENCES),
        "cache": application.tts_cache.stats(),
        "reachable": reachable,
        "error": error,
        "fallback_used": fallback_used,
        "latency_ms": latency_ms,
    }


def _preset_fallback_url(eff_provider: str, saved_base_url: str) -> str:
    for preset in TTS_PRESETS:
        if preset["id"] == eff_provider and preset.get("base_url"):
            return str(preset["base_url"])
    return saved_base_url


def _has_probe_override(provider: str | None, base_url: str | None, api_key: str | None) -> bool:
    return provider is not None or base_url is not None or bool((api_key or "").strip())


def resolve_voices_probe_target(
    saved: Any,
    *,
    provider: str | None,
    base_url: str | None,
    api_key: str | None,
    resolve_credentials_status: Callable[..., Any],
) -> tuple[str, str, str, str, bool]:
    """Resolve effective provider, model, endpoint URL, API key, and readiness for voice probing."""
    saved_provider = (saved.provider or "browser").strip().lower()
    eff_provider = (provider or "").strip().lower() or saved_provider
    eff_model = saved.model if eff_provider == saved_provider else default_model_for_provider(eff_provider)
    if not _has_probe_override(provider, base_url, api_key):
        return eff_provider, eff_model, saved.base_url, saved.api_key, saved.ready
    if is_browser_tts_provider(eff_provider):
        return eff_provider, eff_model, "", "", True
    resolved = resolve_credentials_status(
        raw_url=base_url,
        raw_key=api_key,
        saved_base_url=saved.base_url,
        saved_api_key=saved.api_key,
        fallback_base_url=_preset_fallback_url(eff_provider, saved.base_url),
        strip_trailing_slash=True,
    )
    return eff_provider, eff_model, resolved.base_url, resolved.api_key, resolved.ready


def get_saved_tts_voices(
    application: Any,
    *,
    probe_fn: Callable[..., RemoteVoicesProbe] = probe_remote_voices,
    parse_voices_fn: Callable[..., Any] = parse_tts_voices,
) -> dict[str, Any]:
    """Return active saved TTS provider info, voices, presets, samples, and cache stats."""
    saved = application.settings.resolve_tts()
    eff_provider = (saved.provider or "browser").strip().lower()
    return build_tts_voices_response(
        application,
        eff_provider=eff_provider,
        eff_model=saved.model,
        eff_base_url=saved.base_url,
        eff_api_key=saved.api_key,
        eff_ready=saved.ready,
        refresh=False,
        probe_fn=probe_fn,
        parse_voices_fn=parse_voices_fn,
    )


def probe_tts_voices(
    application: Any,
    *,
    provider: str | None,
    base_url: str | None,
    api_key: str | None,
    refresh: bool,
    resolve_credentials_status: Callable[..., Any],
    probe_fn: Callable[..., RemoteVoicesProbe] = probe_remote_voices,
    parse_voices_fn: Callable[..., Any] = parse_tts_voices,
) -> dict[str, Any]:
    """Probe a candidate or saved TTS provider for available remote voices."""
    saved = application.settings.resolve_tts()
    eff_provider, eff_model, eff_base_url, eff_api_key, eff_ready = resolve_voices_probe_target(
        saved,
        provider=provider,
        base_url=base_url,
        api_key=api_key,
        resolve_credentials_status=resolve_credentials_status,
    )
    return build_tts_voices_response(
        application,
        eff_provider=eff_provider,
        eff_model=eff_model,
        eff_base_url=eff_base_url,
        eff_api_key=eff_api_key,
        eff_ready=eff_ready,
        refresh=refresh,
        probe_fn=probe_fn,
        parse_voices_fn=parse_voices_fn,
    )


def _validate_remote_speak_endpoint(endpoint: Any) -> None:
    if endpoint.provider == "browser":
        raise TTSError("TTS provider is set to Browser Web Speech.", status_code=400)
    if endpoint.provider == "browser_neural":
        raise TTSError("Browser Neural (Kokoro) synthesis runs directly in your browser.", status_code=400)
    if not endpoint.ready:
        raise TTSError("TTS endpoint is not configured.", status_code=400)


def speak_tts(
    application: Any,
    *,
    text: str,
    role: str,
    voice: str | None,
    speed: float,
    lang: str | None,
    pair: str | None,
    response_format: str,
    synthesize_fn: Callable[..., TTSResult] = synthesize_speech,
    load_auto_voices_fn: Callable[..., list[dict[str, str]] | None] = load_auto_remote_voices,
) -> TTSResult:
    """Synthesize speech using the saved remote TTS provider and disk cache."""
    endpoint = application.settings.resolve_tts()
    _validate_remote_speak_endpoint(endpoint)
    resolved_voice = resolve_voice(
        role=role,
        requested_voice=voice,
        tts_voices=application.settings.tts_voices,
        active_pair=application.active_pair,
        pair=pair,
        lang=lang,
        provider=endpoint.provider,
        default_provider=endpoint.provider,
        remote_voices_loader=lambda: load_auto_voices_fn(
            application,
            base_url=endpoint.base_url,
            api_key=endpoint.api_key,
            provider=endpoint.provider,
        ),
    )
    return synthesize_fn(
        base_url=endpoint.base_url,
        api_key=endpoint.api_key,
        model=endpoint.model,
        voice=resolved_voice,
        text=text,
        speed=speed,
        response_format=response_format,
        provider=endpoint.provider,
        lang=lang,
        proxy=application.settings.proxy or None,
        cache=application.tts_cache,
    )


def _validate_remote_test_provider(provider: str) -> None:
    if provider == "browser":
        raise TTSError("Browser Web Speech is tested directly in your browser.", status_code=400)
    if provider == "browser_neural":
        raise TTSError("Browser Neural (Kokoro) is tested directly in your browser.", status_code=400)


def _resolve_test_model(provider: str, saved_provider: str, saved_model: str, requested_model: str | None) -> str:
    fallback_model = saved_model if provider == saved_provider else default_model_for_provider(provider)
    return (requested_model or "").strip() or fallback_model or default_model_for_provider(provider)


def _resolve_test_lang(active_pair: Any, role_key: str, requested_lang: str | None) -> str:
    default_lang = (active_pair.base.code if role_key == "base" else active_pair.target.code) or "en"
    return (requested_lang or default_lang).strip()


def _effective_test_tts_voices(tts_voices: Any, requested_voice: str | None) -> Any:
    if requested_voice is not None and not requested_voice.strip():
        return None
    return tts_voices


def test_tts_sample(
    application: Any,
    *,
    provider: str | None,
    base_url: str | None,
    api_key: str | None,
    model: str | None,
    role: str,
    voice: str | None,
    lang: str | None,
    text: str | None,
    resolve_credentials: Callable[..., tuple[str, str]],
    synthesize_fn: Callable[..., TTSResult] = synthesize_speech,
    load_auto_voices_fn: Callable[..., list[dict[str, str]] | None] = load_auto_remote_voices,
) -> tuple[TTSResult, int]:
    """Synthesize a short uncached sample sentence and return ``(result, latency_ms)``."""
    saved = application.settings.resolve_tts()
    saved_provider = (saved.provider or "browser").strip().lower()
    eff_provider = (provider or "").strip().lower() or saved_provider or "openai_compat"
    _validate_remote_test_provider(eff_provider)

    eff_base_url, eff_api_key = resolve_credentials(
        raw_url=base_url,
        raw_key=api_key,
        saved_base_url=saved.base_url,
        saved_api_key=saved.api_key,
        missing_url_detail="Enter a TTS API base URL first.",
        missing_key_detail="Enter a TTS API key (keys are optional only for localhost or LAN endpoints).",
    )
    eff_model = _resolve_test_model(eff_provider, saved_provider, saved.model, model)
    role_key = "base" if role == "base" else "target"
    eff_lang = _resolve_test_lang(application.active_pair, role_key, lang)
    resolved_voice = resolve_voice(
        role=role_key,
        requested_voice=voice,
        tts_voices=_effective_test_tts_voices(application.settings.tts_voices, voice),
        active_pair=application.active_pair,
        lang=eff_lang,
        provider=eff_provider,
        default_provider=saved.provider,
        remote_voices_loader=lambda: load_auto_voices_fn(
            application,
            base_url=eff_base_url,
            api_key=eff_api_key,
            provider=eff_provider,
        ),
    )
    sample_text = (text or "").strip() or sample_sentence_for(eff_lang)

    started = time.perf_counter()
    result = synthesize_fn(
        base_url=eff_base_url,
        api_key=eff_api_key,
        model=eff_model,
        voice=resolved_voice,
        text=sample_text,
        speed=1.0,
        response_format="mp3",
        provider=eff_provider,
        lang=eff_lang,
        proxy=application.settings.proxy or None,
        timeout=12.0,
        cache=None,
    )
    latency_ms = int((time.perf_counter() - started) * 1000)
    return result, latency_ms

"""TTS proxy endpoints: ``/api/tts/speak``, ``/api/tts/voices``, ``/api/tts/voices/probe``, ``/api/tts/test``, ``/api/tts/cache/clear``."""

from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from ...config.panel import parse_tts_voices
from ...tts import (
    TTS_PRESETS,
    default_model_for_provider,
    probe_remote_voices,
    resolve_voice,
    sample_sentence_for,
    synthesize_speech,
)
from ..deps import get_app
from ..probes import resolve_probe_credentials, resolve_probe_credentials_status
from ..schemas.tts import (
    TTSCacheClearResponse,
    TTSSpeakBody,
    TTSTestBody,
    TTSVoicesProbeBody,
    TTSVoicesResponse,
)

router = APIRouter(tags=["tts"])
log = logging.getLogger("diglot.tts")

_AUTO_VOICE_PROBE_TIMEOUT = 2.0
_STATIC_VOICE_PROVIDERS = frozenset({"openai", "browser", "browser_neural"})


def _load_auto_remote_voices(
    application: Any,
    *,
    base_url: str,
    api_key: str,
    provider: str,
) -> list[dict[str, str]] | None:
    """Lazily probe cached remote voices for auto-mode voice selection (non-fatal)."""
    norm_provider = (provider or "").strip().lower()
    if norm_provider in _STATIC_VOICE_PROVIDERS or not (base_url or "").strip():
        return None
    try:
        probe = probe_remote_voices(
            base_url=base_url,
            api_key=api_key,
            provider=norm_provider,
            proxy=application.settings.proxy or None,
            timeout=_AUTO_VOICE_PROBE_TIMEOUT,
            refresh=False,
            voice_cache=application.tts_voices_cache,
        )
    except Exception as exc:
        log.warning("TTS auto voice discovery failed unexpectedly (%s): %s", norm_provider, type(exc).__name__)
        return None
    if probe.reachable and not probe.fallback_used and probe.voices:
        return probe.voices
    return None


def _build_tts_voices_response(
    application: Any,
    *,
    eff_provider: str,
    eff_model: str,
    eff_base_url: str,
    eff_api_key: str,
    eff_ready: bool,
    refresh: bool = False,
) -> dict[str, Any]:
    voices: list[dict[str, str]] = []
    reachable = True
    error: str | None = None
    fallback_used = False
    latency_ms: int | None = None

    if eff_provider not in ("browser", "browser_neural"):
        if eff_ready:
            probe = probe_remote_voices(
                base_url=eff_base_url,
                api_key=eff_api_key,
                provider=eff_provider,
                proxy=application.settings.proxy or None,
                refresh=refresh,
                voice_cache=application.tts_voices_cache,
            )
            voices = probe.voices
            reachable = probe.reachable
            error = probe.error
            fallback_used = probe.fallback_used
            latency_ms = probe.latency_ms
        else:
            reachable = False
            error = (
                "Enter a TTS API base URL first."
                if not eff_base_url
                else "TTS API key is required for non-local endpoints."
            )
            fallback_used = True

    return {
        "provider": eff_provider,
        "ready": eff_ready,
        "model": eff_model,
        "voices": voices,
        "saved_voices": parse_tts_voices(
            application.settings.tts_voices,
            default_provider=eff_provider,
            active_pair=getattr(application.settings, "active_pair", None),
        ),
        "presets": [dict(p) for p in TTS_PRESETS],
        "cache": application.tts_cache.stats(),
        "reachable": reachable,
        "error": error,
        "fallback_used": fallback_used,
        "latency_ms": latency_ms,
    }


@router.get("/api/tts/voices", response_model=TTSVoicesResponse)
def tts_voices() -> dict[str, Any]:
    """Return active saved TTS provider info, available remote voices, presets, and cache stats."""
    application = get_app()
    saved = application.settings.resolve_tts()
    eff_provider = (saved.provider or "browser").strip().lower()
    return _build_tts_voices_response(
        application,
        eff_provider=eff_provider,
        eff_model=saved.model,
        eff_base_url=saved.base_url,
        eff_api_key=saved.api_key,
        eff_ready=saved.ready,
        refresh=False,
    )


@router.post("/api/tts/voices/probe", response_model=TTSVoicesResponse)
def tts_voices_probe(body: TTSVoicesProbeBody) -> dict[str, Any]:
    """Probe a candidate or saved TTS provider for available remote voices (CSRF-protected)."""
    application = get_app()
    saved = application.settings.resolve_tts()

    saved_provider = (saved.provider or "browser").strip().lower()
    eff_provider = (body.provider or "").strip().lower() or saved_provider
    eff_model = (
        saved.model
        if eff_provider == saved_provider
        else default_model_for_provider(eff_provider)
    )
    eff_base_url = saved.base_url
    eff_api_key = saved.api_key
    eff_ready = saved.ready

    raw_key = (body.api_key or "").strip()
    if body.provider is not None or body.base_url is not None or raw_key:
        if eff_provider in ("browser", "browser_neural"):
            eff_base_url = ""
            eff_api_key = ""
            eff_ready = True
        else:
            preset_match = next((p for p in TTS_PRESETS if p["id"] == eff_provider), None)
            fallback_url = (
                str(preset_match["base_url"])
                if preset_match and preset_match.get("base_url")
                else saved.base_url
            )
            resolved = resolve_probe_credentials_status(
                raw_url=body.base_url,
                raw_key=body.api_key,
                saved_base_url=saved.base_url,
                saved_api_key=saved.api_key,
                fallback_base_url=fallback_url,
                strip_trailing_slash=True,
            )
            eff_base_url = resolved.base_url
            eff_api_key = resolved.api_key
            eff_ready = resolved.ready

    return _build_tts_voices_response(
        application,
        eff_provider=eff_provider,
        eff_model=eff_model,
        eff_base_url=eff_base_url,
        eff_api_key=eff_api_key,
        eff_ready=eff_ready,
        refresh=body.refresh,
    )


@router.post(
    "/api/tts/speak",
    response_class=Response,
    responses={
        200: {
            "description": "Synthesized speech audio.",
            "content": {"audio/mpeg": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
def tts_speak(body: TTSSpeakBody) -> Response:
    """Synthesize speech through the configured OpenAI-compatible endpoint with LRU disk caching."""
    application = get_app()
    endpoint = application.settings.resolve_tts()
    if endpoint.provider == "browser":
        raise HTTPException(400, "TTS provider is set to Browser Web Speech.")
    if endpoint.provider == "browser_neural":
        raise HTTPException(400, "Browser Neural (Kokoro) synthesis runs directly in your browser.")
    if not endpoint.ready:
        raise HTTPException(400, "TTS endpoint is not configured.")

    voice = resolve_voice(
        role=body.role,
        requested_voice=body.voice,
        tts_voices=application.settings.tts_voices,
        active_pair=application.active_pair,
        pair=body.pair,
        lang=body.lang,
        provider=endpoint.provider,
        default_provider=endpoint.provider,
        remote_voices_loader=lambda: _load_auto_remote_voices(
            application,
            base_url=endpoint.base_url,
            api_key=endpoint.api_key,
            provider=endpoint.provider,
        ),
    )
    cache = application.tts_cache
    result = synthesize_speech(
        base_url=endpoint.base_url,
        api_key=endpoint.api_key,
        model=endpoint.model,
        voice=voice,
        text=body.text,
        speed=body.speed,
        response_format=body.response_format,
        provider=endpoint.provider,
        lang=body.lang,
        proxy=application.settings.proxy or None,
        cache=cache,
    )

    return Response(
        content=result.audio,
        media_type=result.content_type,
        headers={
            "X-TTS-Cache": "hit" if result.cached else "miss",
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.post(
    "/api/tts/test",
    response_class=Response,
    responses={
        200: {
            "description": "Sample synthesized speech audio.",
            "content": {"audio/mpeg": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
def tts_test(body: TTSTestBody) -> Response:
    """Synthesize a short sample sentence to verify a TTS endpoint before or after saving."""
    application = get_app()
    saved = application.settings.resolve_tts()
    saved_provider = (saved.provider or "browser").strip().lower()
    provider = (body.provider or "").strip().lower() or saved_provider or "openai_compat"
    if provider == "browser":
        raise HTTPException(400, "Browser Web Speech is tested directly in your browser.")
    if provider == "browser_neural":
        raise HTTPException(400, "Browser Neural (Kokoro) is tested directly in your browser.")

    base_url, api_key = resolve_probe_credentials(
        raw_url=body.base_url,
        raw_key=body.api_key,
        saved_base_url=saved.base_url,
        saved_api_key=saved.api_key,
        missing_url_detail="Enter a TTS API base URL first.",
        missing_key_detail="Enter a TTS API key (keys are optional only for localhost or LAN endpoints).",
    )

    fallback_model = (
        saved.model
        if provider == saved_provider
        else default_model_for_provider(provider)
    )
    model = (body.model or "").strip() or fallback_model or default_model_for_provider(provider)
    role_key = "base" if body.role == "base" else "target"
    default_lang = (
        application.active_pair.base.code if role_key == "base" else application.active_pair.target.code
    ) or "en"
    lang = (body.lang or default_lang).strip()
    voice = resolve_voice(
        role=role_key,
        requested_voice=body.voice,
        tts_voices=application.settings.tts_voices,
        active_pair=application.active_pair,
        lang=lang,
        provider=provider,
        default_provider=saved.provider,
        remote_voices_loader=lambda: _load_auto_remote_voices(
            application,
            base_url=base_url,
            api_key=api_key,
            provider=provider,
        ),
    )
    text = (body.text or "").strip() or sample_sentence_for(lang)

    started = time.perf_counter()
    result = synthesize_speech(
        base_url=base_url,
        api_key=api_key,
        model=model,
        voice=voice,
        text=text,
        speed=1.0,
        response_format="mp3",
        provider=provider,
        lang=lang,
        proxy=application.settings.proxy or None,
        timeout=12.0,
        cache=None,
    )

    latency_ms = int((time.perf_counter() - started) * 1000)
    return Response(
        content=result.audio,
        media_type=result.content_type,
        headers={
            "X-TTS-Latency-Ms": str(latency_ms),
            "Cache-Control": "no-store",
        },
    )


@router.post("/api/tts/cache/clear", response_model=TTSCacheClearResponse)
def tts_cache_clear() -> dict[str, int]:
    """Delete all cached TTS audio clips from ``data/tts_cache/``."""
    application = get_app()
    cache = application.tts_cache
    application.tts_voices_cache.clear()
    return cache.clear()

"""TTS proxy endpoints: ``/api/tts/speak``, ``/api/tts/voices``, ``/api/tts/voices/probe``, ``/api/tts/test``, ``/api/tts/cache/clear``."""

from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from ...config.panel import parse_tts_voices
from ...net.urls import is_local_base_url, url_origin, validate_base_url
from ...tts import (
    TTS_PRESETS,
    default_voice_for_lang,
    probe_remote_voices,
    sample_sentence_for,
    synthesize_speech,
)
from ..deps import get_app
from ..probes import resolve_probe_credentials
from ..schemas.tts import (
    TTSCacheClearResponse,
    TTSSpeakBody,
    TTSTestBody,
    TTSVoicesProbeBody,
    TTSVoicesResponse,
)

router = APIRouter()


def _extract_pair_roles(entry: Any) -> dict[str, str]:
    if not isinstance(entry, dict):
        return {}
    roles: dict[str, str] = {}
    for role in ("target", "base"):
        val = entry.get(role)
        if isinstance(val, str) and val.strip():
            roles[role] = val.strip()[:160]
    return roles


def _resolve_provider_voices_map(raw_voices: Any, provider: str) -> dict[str, dict[str, str]]:
    """Return pair -> {target, base} map supporting both flat and provider-scoped shapes."""
    data: Any = raw_voices
    if isinstance(raw_voices, str) and raw_voices.strip():
        try:
            data = json.loads(raw_voices)
        except (ValueError, json.JSONDecodeError):
            data = None
    if not isinstance(data, dict):
        return {}

    merged: dict[str, dict[str, str]] = {}
    for key, entry in data.items():
        if not isinstance(key, str) or not key.strip():
            continue
        roles = _extract_pair_roles(entry)
        if roles:
            merged[key.strip().lower()] = roles

    bucket = data.get(provider)
    if isinstance(bucket, dict):
        for pair_key, entry in bucket.items():
            if not isinstance(pair_key, str) or not pair_key.strip():
                continue
            roles = _extract_pair_roles(entry)
            if roles:
                merged[pair_key.strip().lower()] = roles
    return merged


def _resolve_voice(
    application: Any,
    role: str,
    requested_voice: str | None,
    *,
    pair: str | None = None,
    lang: str | None = None,
    provider: str | None = None,
    remote_voices: list[dict[str, str]] | None = None,
) -> str:
    if requested_voice and requested_voice.strip():
        return requested_voice.strip()
    endpoint = application.settings.resolve_tts()
    eff_provider = (provider or endpoint.provider or "openai_compat").strip().lower()
    voices_map = _resolve_provider_voices_map(application.settings.tts_voices, eff_provider)
    role_key = "base" if role == "base" else "target"
    active_pair = application.active_pair
    pair_id: str | None = None
    if pair and pair.strip():
        pair_id = pair.strip().lower()
    elif lang and lang.strip():
        lang_code = lang.strip().lower().split("-")[0]
        active_lang = (
            active_pair.base.code if role_key == "base" else active_pair.target.code
        ).lower()
        if lang_code == active_lang:
            pair_id = active_pair.id.lower()
        elif role_key == "target":
            candidate = f"{active_pair.base.code.lower()}-{lang_code}"
            if candidate in voices_map:
                pair_id = candidate
    else:
        pair_id = active_pair.id.lower()

    if pair_id:
        pair_entry = voices_map.get(pair_id) or {}
        if pair_entry.get(role_key):
            return pair_entry[role_key]

    eff_lang = (
        lang.strip()
        if lang and lang.strip()
        else (active_pair.base.code if role_key == "base" else active_pair.target.code)
    )
    return default_voice_for_lang(eff_provider, eff_lang, remote_voices=remote_voices)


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
        "saved_voices": parse_tts_voices(application.settings.tts_voices),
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

    eff_provider = (body.provider or saved.provider or "browser").strip().lower()
    eff_model = saved.model
    eff_base_url = saved.base_url
    eff_api_key = saved.api_key
    eff_ready = saved.ready

    raw_key = (body.api_key or "").strip()
    if body.provider is not None or body.base_url is not None or raw_key:
        raw_url = (body.base_url or "").strip()
        if eff_provider in ("browser", "browser_neural"):
            eff_base_url = ""
            eff_api_key = ""
            eff_ready = True
        else:
            if raw_url:
                try:
                    eff_base_url = validate_base_url(raw_url).rstrip("/")
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from None
            else:
                preset_match = next((p for p in TTS_PRESETS if p["id"] == eff_provider), None)
                eff_base_url = (
                    str(preset_match["base_url"]).rstrip("/")
                    if preset_match and preset_match.get("base_url")
                    else saved.base_url
                )
            if raw_key:
                eff_api_key = raw_key
            elif url_origin(eff_base_url) and url_origin(eff_base_url) == url_origin(saved.base_url):
                eff_api_key = saved.api_key
            else:
                eff_api_key = ""
            eff_ready = bool(eff_base_url and (eff_api_key or is_local_base_url(eff_base_url)))

    return _build_tts_voices_response(
        application,
        eff_provider=eff_provider,
        eff_model=eff_model,
        eff_base_url=eff_base_url,
        eff_api_key=eff_api_key,
        eff_ready=eff_ready,
        refresh=body.refresh,
    )


@router.post("/api/tts/speak")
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

    voice = _resolve_voice(
        application,
        body.role,
        body.voice,
        pair=body.pair,
        lang=body.lang,
        provider=endpoint.provider,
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


@router.post("/api/tts/test")
def tts_test(body: TTSTestBody) -> Response:
    """Synthesize a short sample sentence to verify a TTS endpoint before or after saving."""
    application = get_app()
    saved = application.settings.resolve_tts()
    provider = (body.provider or saved.provider or "openai_compat").strip().lower()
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

    model = (body.model or "").strip() or saved.model
    role_key = "base" if body.role == "base" else "target"
    default_lang = (
        application.active_pair.base.code if role_key == "base" else application.active_pair.target.code
    ) or "en"
    lang = (body.lang or default_lang).strip()
    voice = _resolve_voice(
        application,
        role_key,
        body.voice,
        lang=lang,
        provider=provider,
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

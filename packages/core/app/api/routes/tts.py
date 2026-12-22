"""TTS proxy endpoints: ``/api/tts/speak``, ``/api/tts/voices``, ``/api/tts/test``, ``/api/tts/cache/clear``."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from ...config import is_local_base_url, parse_tts_voices, url_origin, validate_base_url
from ...tts import (
    TTS_PRESETS,
    TTSError,
    clear_remote_voices_cache,
    fetch_remote_voices,
    sample_sentence_for,
    synthesize_speech,
)
from ..deps import get_app
from ..schemas import (
    TTSCacheClearResponse,
    TTSSpeakBody,
    TTSTestBody,
    TTSVoicesResponse,
)

router = APIRouter()


def _resolve_voice(
    application: Any,
    role: str,
    requested_voice: str | None,
    *,
    pair: str | None = None,
    lang: str | None = None,
) -> str:
    if requested_voice and requested_voice.strip():
        return requested_voice.strip()
    voices_map = parse_tts_voices(application.settings.tts_voices)
    role_key = "base" if role == "base" else "target"
    pair_id: str | None = None
    if pair and pair.strip():
        pair_id = pair.strip().lower()
    elif lang and lang.strip():
        lang_code = lang.strip().lower().split("-")[0]
        active_pair = application.active_pair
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
        pair_id = application.active_pair.id.lower()

    if pair_id:
        pair_entry = voices_map.get(pair_id) or {}
        if pair_entry.get(role_key):
            return pair_entry[role_key]
    endpoint = application.settings.resolve_tts()
    for preset in TTS_PRESETS:
        if preset["id"] == endpoint.provider and preset.get("default_voice"):
            return str(preset["default_voice"])
    return "alloy"


@router.get("/api/tts/voices", response_model=TTSVoicesResponse)
def tts_voices(refresh: bool = False) -> dict[str, Any]:
    """Return active TTS provider info, available remote voices, presets, and cache stats."""
    application = get_app()
    endpoint = application.settings.resolve_tts()
    cache = application.tts_cache
    voices: list[dict[str, str]] = []
    if endpoint.provider != "browser" and endpoint.ready:
        voices = fetch_remote_voices(
            base_url=endpoint.base_url,
            api_key=endpoint.api_key,
            provider=endpoint.provider,
            proxy=application.settings.proxy or None,
            refresh=refresh,
        )
    return {
        "provider": endpoint.provider,
        "ready": endpoint.ready,
        "model": endpoint.model,
        "voices": voices,
        "saved_voices": parse_tts_voices(application.settings.tts_voices),
        "presets": [dict(p) for p in TTS_PRESETS],
        "cache": cache.stats(),
    }


@router.post("/api/tts/speak")
def tts_speak(body: TTSSpeakBody) -> Response:
    """Synthesize speech through the configured OpenAI-compatible endpoint with LRU disk caching."""
    application = get_app()
    endpoint = application.settings.resolve_tts()
    if endpoint.provider == "browser":
        raise HTTPException(400, "TTS provider is set to Browser Web Speech.")
    if not endpoint.ready:
        raise HTTPException(400, "TTS endpoint is not configured.")

    voice = _resolve_voice(
        application,
        body.role,
        body.voice,
        pair=body.pair,
        lang=body.lang,
    )
    cache = application.tts_cache
    try:
        result = synthesize_speech(
            base_url=endpoint.base_url,
            api_key=endpoint.api_key,
            model=endpoint.model,
            voice=voice,
            text=body.text,
            speed=body.speed,
            response_format=body.response_format,
            provider=endpoint.provider,
            proxy=application.settings.proxy or None,
            cache=cache,
        )
    except TTSError as exc:
        status = exc.status_code if exc.status_code in (400, 401, 403, 404, 429) else 502
        raise HTTPException(status, str(exc)) from None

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

    raw_url = (body.base_url or "").strip()
    if raw_url:
        try:
            base_url = validate_base_url(raw_url)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    else:
        base_url = saved.base_url

    if not base_url:
        raise HTTPException(400, "Enter a TTS API base URL first.")

    raw_key = (body.api_key or "").strip()
    if raw_key:
        api_key = raw_key
    elif url_origin(base_url) and url_origin(base_url) == url_origin(saved.base_url):
        api_key = saved.api_key
    else:
        api_key = ""

    if not api_key and not is_local_base_url(base_url):
        raise HTTPException(
            400,
            "Enter a TTS API key (keys are optional only for localhost or LAN endpoints).",
        )

    model = (body.model or "").strip() or saved.model
    voice = _resolve_voice(application, "target", body.voice, lang=body.lang)
    lang = (body.lang or application.active_pair.target.code or "en").strip()
    text = (body.text or "").strip() or sample_sentence_for(lang)

    started = time.perf_counter()
    try:
        result = synthesize_speech(
            base_url=base_url,
            api_key=api_key,
            model=model,
            voice=voice,
            text=text,
            speed=1.0,
            response_format="mp3",
            provider=provider,
            proxy=application.settings.proxy or None,
            timeout=12.0,
            cache=None,
        )
    except TTSError as exc:
        status = exc.status_code if exc.status_code in (400, 401, 403, 404, 429) else 502
        raise HTTPException(status, str(exc)) from None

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
    clear_remote_voices_cache()
    return cache.clear()

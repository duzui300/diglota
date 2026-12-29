"""TTS proxy endpoints: ``/api/tts/speak``, ``/api/tts/voices``, ``/api/tts/voices/probe``, ``/api/tts/test``, ``/api/tts/cache/clear``."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import Response

from ...config.panel import parse_tts_voices
from ...tts import (
    probe_remote_voices,
    synthesize_speech,
)
from ...tts.service import (
    build_tts_voices_response,
    get_saved_tts_voices,
    load_auto_remote_voices,
    probe_tts_voices,
    speak_tts,
    test_tts_sample,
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


def _load_auto_remote_voices(
    application: Any,
    *,
    base_url: str,
    api_key: str,
    provider: str,
) -> list[dict[str, str]] | None:
    """Delegate auto remote voice discovery while preserving route monkeypatch seams."""
    return load_auto_remote_voices(
        application,
        base_url=base_url,
        api_key=api_key,
        provider=provider,
        probe_fn=probe_remote_voices,
    )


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
    """Delegate voices response assembly while preserving route monkeypatch seams."""
    return build_tts_voices_response(
        application,
        eff_provider=eff_provider,
        eff_model=eff_model,
        eff_base_url=eff_base_url,
        eff_api_key=eff_api_key,
        eff_ready=eff_ready,
        refresh=refresh,
        probe_fn=probe_remote_voices,
        parse_voices_fn=parse_tts_voices,
    )


@router.get("/api/tts/voices", response_model=TTSVoicesResponse)
def tts_voices() -> dict[str, Any]:
    """Return active saved TTS provider info, available remote voices, presets, samples, and cache stats."""
    return get_saved_tts_voices(
        get_app(),
        probe_fn=probe_remote_voices,
        parse_voices_fn=parse_tts_voices,
    )


@router.post("/api/tts/voices/probe", response_model=TTSVoicesResponse)
def tts_voices_probe(body: TTSVoicesProbeBody) -> dict[str, Any]:
    """Probe a candidate or saved TTS provider for available remote voices (CSRF-protected)."""
    return probe_tts_voices(
        get_app(),
        provider=body.provider,
        base_url=body.base_url,
        api_key=body.api_key,
        refresh=body.refresh,
        resolve_credentials_status=resolve_probe_credentials_status,
        probe_fn=probe_remote_voices,
        parse_voices_fn=parse_tts_voices,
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
    result = speak_tts(
        get_app(),
        text=body.text,
        role=body.role,
        voice=body.voice,
        speed=body.speed,
        lang=body.lang,
        pair=body.pair,
        response_format=body.response_format,
        synthesize_fn=synthesize_speech,
        load_auto_voices_fn=_load_auto_remote_voices,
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
    result, latency_ms = test_tts_sample(
        get_app(),
        provider=body.provider,
        base_url=body.base_url,
        api_key=body.api_key,
        model=body.model,
        role=body.role,
        voice=body.voice,
        lang=body.lang,
        text=body.text,
        resolve_credentials=resolve_probe_credentials,
        synthesize_fn=synthesize_speech,
        load_auto_voices_fn=_load_auto_remote_voices,
    )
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

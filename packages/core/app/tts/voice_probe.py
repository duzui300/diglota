"""HTTP probing and response normalization for remote TTS voice discovery."""

from __future__ import annotations

import hashlib
import json
import logging
import sys
import time
from typing import Any

from .. import net
from ..net.urls import is_local_base_url, url_origin
from .client import (
    _extract_error_detail,
    _format_tts_error,
    _net_module,
    _sanitize_secret,
    _tts_http_policy,
)
from .presets import (
    REMOTE_VOICES_NEGATIVE_TTL_SECONDS,
    REMOTE_VOICES_TTL_SECONDS,
    RemoteVoicesProbe,
    is_browser_tts_provider,
    voices_endpoint_url,
)
from .voice_cache import (
    _DEFAULT_VOICES_CACHE,
    RemoteVoiceCache,
    _clone_probe,
    _default_voices_copy,
    _InFlightVoices,
)

log = logging.getLogger("diglot.tts")


def _json_module() -> Any:
    voices_mod = sys.modules.get(f"{__package__}.voices") if __package__ else None
    return getattr(voices_mod, "json", json) if voices_mod is not None else json


def _probe_static_voices(
    cleaned_url: str,
    norm_provider: str,
    api_key: str,
) -> RemoteVoicesProbe | None:
    if is_browser_tts_provider(norm_provider):
        return RemoteVoicesProbe(voices=[], reachable=True, error=None, fallback_used=False, latency_ms=None)
    if not cleaned_url:
        return RemoteVoicesProbe(
            voices=_default_voices_copy(),
            reachable=False,
            error="TTS base URL is not configured.",
            fallback_used=True,
            latency_ms=None,
        )
    if norm_provider == "openai":
        ok = bool(api_key or is_local_base_url(cleaned_url))
        return RemoteVoicesProbe(
            voices=_default_voices_copy(),
            reachable=ok,
            error=None if ok else "OpenAI API key is not configured.",
            fallback_used=False,
            latency_ms=None,
        )
    return None


def _parse_voice_probe_response(
    response: net.HttpResponse,
    *,
    origin: str,
    norm_provider: str,
    api_key: str,
    elapsed_ms: int,
) -> tuple[RemoteVoicesProbe, float]:
    if response.status != 200 or not response.body:
        err_msg = _extract_error_detail(response.body or b"", response.status, api_key)
        log.warning(
            "TTS voice discovery failed at %s (%s) with HTTP %d: %s",
            origin, norm_provider, response.status, err_msg,
        )
        return (
            RemoteVoicesProbe(
                voices=_default_voices_copy(),
                reachable=False,
                error=err_msg,
                fallback_used=True,
                latency_ms=elapsed_ms,
            ),
            REMOTE_VOICES_NEGATIVE_TTL_SECONDS,
        )
    try:
        data = _json_module().loads(response.body.decode("utf-8", errors="replace"))
        parsed = _normalize_voice_list(data)
    except (ValueError, json.JSONDecodeError) as exc:
        sanitized = _sanitize_secret(str(exc), api_key)
        log.warning("TTS voice discovery returned invalid JSON from %s (%s): %s", origin, norm_provider, sanitized)
        return (
            RemoteVoicesProbe(
                voices=_default_voices_copy(),
                reachable=False,
                error=f"Invalid voice list response from server: {sanitized}",
                fallback_used=True,
                latency_ms=elapsed_ms,
            ),
            REMOTE_VOICES_NEGATIVE_TTL_SECONDS,
        )
    if parsed:
        return (
            RemoteVoicesProbe(
                voices=parsed,
                reachable=True,
                error=None,
                fallback_used=False,
                latency_ms=elapsed_ms,
            ),
            REMOTE_VOICES_TTL_SECONDS,
        )
    log.debug("TTS voice discovery at %s (%s) returned HTTP 200 with no voices; using defaults", origin, norm_provider)
    return (
        RemoteVoicesProbe(
            voices=_default_voices_copy(),
            reachable=True,
            error="Server responded but returned no voices; showing defaults.",
            fallback_used=True,
            latency_ms=elapsed_ms,
        ),
        REMOTE_VOICES_NEGATIVE_TTL_SECONDS,
    )


def _execute_voice_probe(
    *,
    cleaned_url: str,
    api_key: str,
    norm_provider: str,
    proxy: str | None,
    timeout: float,
) -> tuple[RemoteVoicesProbe, float]:
    headers = {"Accept": "application/json", "User-Agent": net.BROWSER_USER_AGENT}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    policy = _tts_http_policy(
        cleaned_url,
        proxy=proxy,
        max_redirects=3,
        max_wire_bytes=2 * 1024 * 1024,
        max_decompressed_bytes=2 * 1024 * 1024,
        per_attempt_timeout=timeout,
        total_deadline=timeout + 1.0,
    )
    started = time.perf_counter()
    raw_origin = url_origin(cleaned_url)
    origin = f"{raw_origin[0]}://{raw_origin[1]}:{raw_origin[2]}" if raw_origin else "<unknown>"
    try:
        response = _net_module().http_request(
            voices_endpoint_url(cleaned_url),
            method="GET",
            headers=headers,
            policy=policy,
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return _parse_voice_probe_response(
            response, origin=origin, norm_provider=norm_provider, api_key=api_key, elapsed_ms=elapsed_ms
        )
    except net.NetError as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        err_msg = _format_tts_error(exc, api_key)
        log.warning("TTS voice discovery network error at %s (%s): %s", origin, norm_provider, err_msg)
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        err_msg = _sanitize_secret(f"{type(exc).__name__}: {exc}", api_key)
        log.warning("TTS voice discovery unexpected error at %s (%s): %s", origin, norm_provider, err_msg)
    return (
        RemoteVoicesProbe(
            voices=_default_voices_copy(),
            reachable=False,
            error=err_msg,
            fallback_used=True,
            latency_ms=elapsed_ms,
        ),
        REMOTE_VOICES_NEGATIVE_TTL_SECONDS,
    )


def _await_inflight_probe(wait_inflight: _InFlightVoices) -> RemoteVoicesProbe:
    wait_inflight.event.wait()
    if wait_inflight.probe is not None:
        return _clone_probe(wait_inflight.probe)
    return RemoteVoicesProbe(
        voices=_default_voices_copy(),
        reachable=False,
        error="Voice discovery did not complete.",
        fallback_used=True,
        latency_ms=None,
    )


def probe_remote_voices(
    *,
    base_url: str,
    api_key: str,
    provider: str = "openai_compat",
    proxy: str | None = None,
    timeout: float = 4.0,
    refresh: bool = False,
    voice_cache: RemoteVoiceCache | None = None,
) -> RemoteVoicesProbe:
    """Query ``GET <base_url>/audio/voices`` and return structured reachability diagnostics."""
    cleaned_url = (base_url or "").strip().rstrip("/")
    norm_provider = (provider or "").strip().lower()
    static_probe = _probe_static_voices(cleaned_url, norm_provider, api_key)
    if static_probe is not None:
        return static_probe

    cache = voice_cache if voice_cache is not None else _DEFAULT_VOICES_CACHE
    api_key_hash = hashlib.sha256((api_key or "").encode("utf-8")).hexdigest()
    cache_key = (norm_provider, cleaned_url, api_key_hash)

    cached_probe, wait_inflight, our_inflight, start_generation = cache.lookup_or_begin(
        cache_key, refresh=refresh
    )
    if cached_probe is not None:
        return cached_probe
    if wait_inflight is not None:
        return _await_inflight_probe(wait_inflight)

    probe: RemoteVoicesProbe | None = None
    ttl = REMOTE_VOICES_NEGATIVE_TTL_SECONDS
    try:
        probe, ttl = _execute_voice_probe(
            cleaned_url=cleaned_url,
            api_key=api_key,
            norm_provider=norm_provider,
            proxy=proxy,
            timeout=timeout,
        )
    finally:
        cache.finish(
            cache_key,
            start_generation=start_generation,
            our_inflight=our_inflight,
            probe=probe,
            ttl=ttl,
        )

    assert probe is not None
    return _clone_probe(probe)


def fetch_remote_voices(
    *,
    base_url: str,
    api_key: str,
    provider: str = "openai_compat",
    proxy: str | None = None,
    timeout: float = 4.0,
    refresh: bool = False,
    voice_cache: RemoteVoiceCache | None = None,
) -> list[dict[str, str]]:
    """Query ``GET <base_url>/audio/voices`` when supported, falling back to defaults."""
    return probe_remote_voices(
        base_url=base_url,
        api_key=api_key,
        provider=provider,
        proxy=proxy,
        timeout=timeout,
        refresh=refresh,
        voice_cache=voice_cache,
    ).voices


def _extract_raw_voice_list(data: Any) -> list[Any]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("voices", "data", "items"):
            value = data.get(key)
            if isinstance(value, list):
                return value
    return []


def _first_non_empty(item: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = item.get(key)
        if value:
            cleaned = str(value).strip()
            if cleaned:
                return cleaned
    return ""


def _normalize_voice_item(item: Any) -> dict[str, str] | None:
    if isinstance(item, str):
        vid = item.strip()
        return {"id": vid, "name": vid, "lang": ""} if vid else None
    if isinstance(item, dict):
        vid = _first_non_empty(item, ("id", "voice_id", "name"))
        if not vid:
            return None
        name = _first_non_empty(item, ("name",)) or vid
        lang = _first_non_empty(item, ("lang", "language", "locale"))
        return {"id": vid, "name": name, "lang": lang}
    return None


def _normalize_voice_list(data: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in _extract_raw_voice_list(data):
        normalized = _normalize_voice_item(item)
        if normalized is None or normalized["id"] in seen:
            continue
        seen.add(normalized["id"])
        out.append(normalized)
    return out

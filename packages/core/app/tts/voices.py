"""Remote TTS voice discovery, normalization, and App-owned TTL/singleflight cache."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import weakref
from collections.abc import Callable
from typing import Any

from .. import net
from ..net.urls import is_local_base_url, url_origin
from .client import (
    _extract_error_detail,
    _format_tts_error,
    _net_module,
    _sanitize_secret,
    _tts_http_policy,
    _tts_package,
)
from .presets import (
    OPENAI_DEFAULT_VOICES,
    REMOTE_VOICES_MAX_ENTRIES,
    REMOTE_VOICES_NEGATIVE_TTL_SECONDS,
    REMOTE_VOICES_TTL_SECONDS,
    RemoteVoicesProbe,
    default_voice_for_lang,
    voices_endpoint_url,
)

log = logging.getLogger("diglot.tts")

_VoiceCacheKey = tuple[str, str, str]


class _InFlightVoices:
    __slots__ = ("event", "probe")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.probe: RemoteVoicesProbe | None = None


def _default_monotonic() -> float:
    pkg = _tts_package()
    time_mod = getattr(pkg, "time", time) if pkg is not None else time
    return float(time_mod.monotonic())


def _clone_probe(probe: RemoteVoicesProbe) -> RemoteVoicesProbe:
    return RemoteVoicesProbe(
        voices=[dict(v) for v in probe.voices],
        reachable=probe.reachable,
        error=probe.error,
        fallback_used=probe.fallback_used,
        latency_ms=probe.latency_ms,
    )


def _default_voices_copy() -> list[dict[str, str]]:
    return [dict(v) for v in OPENAI_DEFAULT_VOICES]


_REGISTRY_LOCK = threading.Lock()
_LIVE_CACHES: weakref.WeakSet[RemoteVoiceCache] = weakref.WeakSet()


class RemoteVoiceCache:
    """Thread-safe TTL + singleflight cache for remote TTS voice discovery."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] | None = None,
        max_entries: int = REMOTE_VOICES_MAX_ENTRIES,
    ) -> None:
        self._clock = clock or _default_monotonic
        self.max_entries = max(1, int(max_entries))
        self._lock = threading.Lock()
        self.entries: dict[_VoiceCacheKey, tuple[float, RemoteVoicesProbe]] = {}
        self._inflight: dict[_VoiceCacheKey, _InFlightVoices] = {}
        self._generation = 0
        with _REGISTRY_LOCK:
            _LIVE_CACHES.add(self)

    def clear(self) -> None:
        """Clear all cached entries in this cache instance."""
        with self._lock:
            self.entries.clear()
            self._generation += 1

    def lookup_or_begin(
        self,
        cache_key: _VoiceCacheKey,
        *,
        refresh: bool = False,
    ) -> tuple[RemoteVoicesProbe | None, _InFlightVoices | None, _InFlightVoices | None, int]:
        """Return ``(cached_probe, wait_inflight, our_inflight, start_generation)``."""
        with self._lock:
            now = self._clock()
            if not refresh:
                cached = self.entries.get(cache_key)
                if cached is not None:
                    expires_at, cached_probe = cached
                    if now < expires_at:
                        return _clone_probe(cached_probe), None, None, self._generation
                    self.entries.pop(cache_key, None)
                existing = self._inflight.get(cache_key)
                if existing is not None:
                    return None, existing, None, self._generation

            start_generation = self._generation
            our_inflight: _InFlightVoices | None = None
            if cache_key not in self._inflight:
                our_inflight = _InFlightVoices()
                self._inflight[cache_key] = our_inflight
            return None, None, our_inflight, start_generation

    def finish(
        self,
        cache_key: _VoiceCacheKey,
        *,
        start_generation: int,
        our_inflight: _InFlightVoices | None,
        probe: RemoteVoicesProbe | None,
        ttl: float,
    ) -> None:
        """Store ``probe`` if generation still matches and wake singleflight waiters."""
        with self._lock:
            if probe is not None and self._generation == start_generation:
                self.entries.pop(cache_key, None)
                while len(self.entries) >= self.max_entries:
                    self.entries.pop(next(iter(self.entries)), None)
                self.entries[cache_key] = (self._clock() + ttl, _clone_probe(probe))
            if our_inflight is not None:
                our_inflight.probe = probe
                if self._inflight.get(cache_key) is our_inflight:
                    self._inflight.pop(cache_key, None)
                our_inflight.event.set()


_DEFAULT_VOICES_CACHE = RemoteVoiceCache()
_VOICES_CACHE = _DEFAULT_VOICES_CACHE.entries


def clear_remote_voices_cache() -> None:
    """Clear all cached remote TTS voice discovery entries."""
    with _REGISTRY_LOCK:
        caches = list(_LIVE_CACHES)
    for cache in caches:
        cache.clear()


def _probe_static_voices(
    cleaned_url: str,
    norm_provider: str,
    api_key: str,
) -> RemoteVoicesProbe | None:
    if norm_provider in ("browser", "browser_neural"):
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
        data = json.loads(response.body.decode("utf-8", errors="replace"))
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


def _normalize_voice_item(item: Any) -> dict[str, str] | None:
    if isinstance(item, str):
        vid = item.strip()
        return {"id": vid, "name": vid, "lang": ""} if vid else None
    if isinstance(item, dict):
        vid = str(item.get("id") or item.get("voice_id") or item.get("name") or "").strip()
        if not vid:
            return None
        name = str(item.get("name") or vid).strip()
        lang = str(item.get("lang") or item.get("language") or item.get("locale") or "").strip()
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


def _extract_pair_roles(entry: Any) -> dict[str, str]:
    if not isinstance(entry, dict):
        return {}
    roles: dict[str, str] = {}
    for role in ("target", "base"):
        val = entry.get(role)
        if isinstance(val, str) and val.strip():
            roles[role] = val.strip()[:160]
    return roles


def _merge_pair_roles(target_map: dict[str, dict[str, str]], mapping: dict[Any, Any]) -> None:
    for key, entry in mapping.items():
        if not isinstance(key, str) or not key.strip():
            continue
        roles = _extract_pair_roles(entry)
        if roles:
            target_map[key.strip().lower()] = roles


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
    _merge_pair_roles(merged, data)
    bucket = data.get(provider)
    if isinstance(bucket, dict):
        _merge_pair_roles(merged, bucket)
    return merged


def _resolve_voice_pair_id(
    *,
    pair: str | None,
    lang: str | None,
    role_key: str,
    active_pair: Any,
    voices_map: dict[str, dict[str, str]],
) -> str | None:
    if pair and pair.strip():
        return pair.strip().lower()
    if not (lang and lang.strip()):
        return str(active_pair.id).lower()
    lang_code = lang.strip().lower().split("-")[0]
    active_lang = (
        active_pair.base.code if role_key == "base" else active_pair.target.code
    ).lower()
    if lang_code == active_lang:
        return str(active_pair.id).lower()
    if role_key == "target":
        candidate = f"{active_pair.base.code.lower()}-{lang_code}"
        if candidate in voices_map:
            return candidate
    return None


_STATIC_VOICE_PROVIDERS = frozenset({"openai", "browser", "browser_neural"})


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
    if requested_voice and requested_voice.strip():
        return requested_voice.strip()
    eff_provider = (provider or default_provider or "openai_compat").strip().lower()
    voices_map = _resolve_provider_voices_map(tts_voices, eff_provider)
    role_key = "base" if role == "base" else "target"
    pair_id = _resolve_voice_pair_id(
        pair=pair,
        lang=lang,
        role_key=role_key,
        active_pair=active_pair,
        voices_map=voices_map,
    )
    if pair_id:
        pair_entry = voices_map.get(pair_id) or {}
        if pair_entry.get(role_key):
            return pair_entry[role_key]

    eff_lang = (
        lang.strip()
        if lang and lang.strip()
        else (active_pair.base.code if role_key == "base" else active_pair.target.code)
    )
    if remote_voices is None and remote_voices_loader is not None and eff_provider not in _STATIC_VOICE_PROVIDERS:
        remote_voices = remote_voices_loader()
    return default_voice_for_lang(eff_provider, eff_lang, remote_voices=remote_voices)

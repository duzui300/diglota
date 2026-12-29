"""Thread-safe TTL and singleflight cache for remote TTS voice discovery."""

from __future__ import annotations

import threading
import time
import weakref
from collections.abc import Callable

from .client import _tts_package
from .presets import (
    OPENAI_DEFAULT_VOICES,
    REMOTE_VOICES_MAX_ENTRIES,
    RemoteVoicesProbe,
)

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

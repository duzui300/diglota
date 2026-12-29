"""Backwards-compatible re-export facade for TTS voice cache, probing, and resolution."""

from __future__ import annotations

import json as json

from .presets import RemoteVoicesProbe
from .voice_cache import (
    _DEFAULT_VOICES_CACHE,
    _VOICES_CACHE,
    RemoteVoiceCache,
    _clone_probe,
    _default_monotonic,
    _default_voices_copy,
    _InFlightVoices,
    _VoiceCacheKey,
    clear_remote_voices_cache,
)
from .voice_probe import (
    _execute_voice_probe,
    _extract_raw_voice_list,
    _normalize_voice_item,
    _normalize_voice_list,
    _parse_voice_probe_response,
    _probe_static_voices,
    fetch_remote_voices,
    probe_remote_voices,
)
from .voice_resolver import _resolve_effective_lang, resolve_voice

__all__ = [
    "_DEFAULT_VOICES_CACHE",
    "_VOICES_CACHE",
    "RemoteVoiceCache",
    "RemoteVoicesProbe",
    "_InFlightVoices",
    "_VoiceCacheKey",
    "_clone_probe",
    "_default_monotonic",
    "_default_voices_copy",
    "_execute_voice_probe",
    "_extract_raw_voice_list",
    "_normalize_voice_item",
    "_normalize_voice_list",
    "_parse_voice_probe_response",
    "_probe_static_voices",
    "_resolve_effective_lang",
    "clear_remote_voices_cache",
    "fetch_remote_voices",
    "json",
    "probe_remote_voices",
    "resolve_voice",
]

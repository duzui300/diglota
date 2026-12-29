"""Pluggable OpenAI-compatible TTS client and bounded LRU disk cache.

Pure Python only (stdlib + ``app.net``). Communicates with any OpenAI-compatible
``/v1/audio/speech`` server (OpenAI TTS, Kokoro-FastAPI, OpenedAI Speech, or local
Piper HTTP wrappers) and caches synthesized clips under ``data/tts_cache/`` with
automatic LRU eviction.
"""

from __future__ import annotations

import os as os
import time as time

from .. import net as net
from .client import (
    _extract_error_detail,
    _format_tts_error,
    _sanitize_secret,
    _tts_http_policy,
    synthesize_speech,
)
from .disk_cache import TTSDiskCache
from .presets import (
    _FORMAT_MIME,
    _KNOWN_AUDIO_EXTS,
    _KOKORO_LANG_PREFIXES,
    _MIME_EXT,
    DEFAULT_BROWSER_NEURAL_MODEL,
    DEFAULT_CACHE_MAX_BYTES,
    KOKORO_LANG_DEFAULT_VOICES,
    MAX_TTS_AUDIO_BYTES,
    MAX_TTS_TEXT_CHARS,
    OPENAI_DEFAULT_VOICES,
    REMOTE_VOICES_MAX_ENTRIES,
    REMOTE_VOICES_NEGATIVE_TTL_SECONDS,
    REMOTE_VOICES_TTL_SECONDS,
    SAMPLE_SENTENCES,
    STATIC_VOICE_PROVIDERS,
    TTS_PRESETS,
    RemoteVoicesProbe,
    TTSError,
    TTSResult,
    cache_key_for,
    default_model_for_provider,
    default_voice_for_lang,
    is_browser_tts_provider,
    is_static_voice_provider,
    sample_sentence_for,
    speech_endpoint_url,
    voices_endpoint_url,
)
from .voices import (
    _DEFAULT_VOICES_CACHE,
    _VOICES_CACHE,
    RemoteVoiceCache,
    _InFlightVoices,
    _normalize_voice_list,
    clear_remote_voices_cache,
    fetch_remote_voices,
    probe_remote_voices,
    resolve_voice,
)

__all__ = [
    "DEFAULT_BROWSER_NEURAL_MODEL",
    "DEFAULT_CACHE_MAX_BYTES",
    "KOKORO_LANG_DEFAULT_VOICES",
    "MAX_TTS_AUDIO_BYTES",
    "MAX_TTS_TEXT_CHARS",
    "OPENAI_DEFAULT_VOICES",
    "REMOTE_VOICES_MAX_ENTRIES",
    "REMOTE_VOICES_NEGATIVE_TTL_SECONDS",
    "REMOTE_VOICES_TTL_SECONDS",
    "SAMPLE_SENTENCES",
    "STATIC_VOICE_PROVIDERS",
    "TTS_PRESETS",
    "_DEFAULT_VOICES_CACHE",
    "_FORMAT_MIME",
    "_KNOWN_AUDIO_EXTS",
    "_KOKORO_LANG_PREFIXES",
    "_MIME_EXT",
    "_VOICES_CACHE",
    "RemoteVoiceCache",
    "RemoteVoicesProbe",
    "TTSDiskCache",
    "TTSError",
    "TTSResult",
    "_InFlightVoices",
    "_extract_error_detail",
    "_format_tts_error",
    "_normalize_voice_list",
    "_sanitize_secret",
    "_tts_http_policy",
    "cache_key_for",
    "clear_remote_voices_cache",
    "default_model_for_provider",
    "default_voice_for_lang",
    "fetch_remote_voices",
    "is_browser_tts_provider",
    "is_static_voice_provider",
    "net",
    "os",
    "probe_remote_voices",
    "resolve_voice",
    "sample_sentence_for",
    "speech_endpoint_url",
    "synthesize_speech",
    "time",
    "voices_endpoint_url",
]

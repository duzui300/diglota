"""Static TTS presets, defaults, data models, URL builders, and cache keys."""

from __future__ import annotations

import hashlib
import json
import urllib.parse
from dataclasses import dataclass
from typing import Any

from ..net.urls import url_origin

DEFAULT_CACHE_MAX_BYTES = 250 * 1024 * 1024  # 250 MB
MAX_TTS_TEXT_CHARS = 4000
MAX_TTS_AUDIO_BYTES = 16 * 1024 * 1024
REMOTE_VOICES_TTL_SECONDS = 300.0
REMOTE_VOICES_NEGATIVE_TTL_SECONDS = 15.0
REMOTE_VOICES_MAX_ENTRIES = 64
DEFAULT_BROWSER_NEURAL_MODEL = "onnx-community/Kokoro-82M-v1.0-ONNX"
STATIC_VOICE_PROVIDERS: frozenset[str] = frozenset({"openai", "browser", "browser_neural"})


def is_browser_tts_provider(provider: str | None) -> bool:
    """Return True when ``provider`` synthesizes speech directly in the browser."""
    return (provider or "").strip().lower() in ("browser", "browser_neural")


def is_static_voice_provider(provider: str | None) -> bool:
    """Return True when ``provider`` uses static or browser-local voices instead of remote probing."""
    return (provider or "").strip().lower() in STATIC_VOICE_PROVIDERS


TTS_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "browser",
        "label": "Browser Web Speech",
        "base_url": "",
        "model": "",
        "local": True,
        "default_voice": "",
    },
    {
        "id": "browser_neural",
        "label": "Browser Neural (Kokoro)",
        "base_url": "",
        "model": DEFAULT_BROWSER_NEURAL_MODEL,
        "local": True,
        "default_voice": "af_heart",
    },
    {
        "id": "kokoro",
        "label": "Kokoro-FastAPI",
        "base_url": "http://localhost:8880/v1",
        "model": "kokoro",
        "local": True,
        "default_voice": "af_heart",
    },
    {
        "id": "openedai",
        "label": "OpenedAI Speech",
        "base_url": "http://localhost:8000/v1",
        "model": "tts-1",
        "local": True,
        "default_voice": "alloy",
    },
    {
        "id": "openai",
        "label": "OpenAI TTS",
        "base_url": "https://api.openai.com/v1",
        "model": "tts-1",
        "local": False,
        "default_voice": "alloy",
    },
)

KOKORO_LANG_DEFAULT_VOICES: dict[str, str] = {
    "en": "af_heart",
    "es": "ef_dora",
    "fr": "ff_siwis",
    "ja": "jf_alpha",
    "zh": "zf_xiaobei",
    "it": "if_sara",
    "pt": "pf_dora",
    "hi": "hf_alpha",
}

_KOKORO_LANG_PREFIXES: dict[str, tuple[str, ...]] = {
    "en": ("af_", "am_", "bf_", "bm_"),
    "es": ("ef_", "em_"),
    "fr": ("ff_", "fm_"),
    "ja": ("jf_", "jm_"),
    "zh": ("zf_", "zm_"),
    "it": ("if_", "im_"),
    "pt": ("pf_", "pm_"),
    "hi": ("hf_", "hm_"),
}

_KNOWN_AUDIO_EXTS = ("mp3", "wav", "ogg", "opus", "flac", "aac")

OPENAI_DEFAULT_VOICES: tuple[dict[str, str], ...] = (
    {"id": "alloy", "name": "Alloy", "lang": ""},
    {"id": "ash", "name": "Ash", "lang": ""},
    {"id": "coral", "name": "Coral", "lang": ""},
    {"id": "echo", "name": "Echo", "lang": ""},
    {"id": "fable", "name": "Fable", "lang": ""},
    {"id": "nova", "name": "Nova", "lang": ""},
    {"id": "onyx", "name": "Onyx", "lang": ""},
    {"id": "sage", "name": "Sage", "lang": ""},
    {"id": "shimmer", "name": "Shimmer", "lang": ""},
)

SAMPLE_SENTENCES: dict[str, str] = {
    "es": "Hola, esta es una prueba de voz para tu lectura bilingüe.",
    "en": "Hello, this is a voice sample for your bilingual reading session.",
    "fr": "Bonjour, ceci est un exemple de voix pour votre lecture bilingue.",
    "de": "Hallo, dies ist eine Stimmprobe für dein zweisprachiges Lesen.",
    "it": "Ciao, questa è una prova vocale per la tua lettura bilingue.",
    "pt": "Olá, esta é uma amostra de voz para a sua leitura bilíngue.",
    "ja": "こんにちは、これはバイリンガル読書の音声テストです。",
    "ko": "안녕하세요, 이중 언어 읽기 음성 테스트입니다.",
    "zh": "你好，这是双语阅读的语音测试。",
    "hi": "नमस्ते, यह आपके द्विभाषी पठन सत्र के लिए एक आवाज़ नमूना है।",
    "ru": "Привет, это проверка голоса для вашего двуязычного чтения.",
    "ar": "مرحبًا، هذه عينة صوتية لجلسة القراءة ثنائية اللغة.",
}

_FORMAT_MIME: dict[str, str] = {
    "mp3": "audio/mpeg",
    "mpeg": "audio/mpeg",
    "wav": "audio/wav",
    "ogg": "audio/ogg",
    "opus": "audio/opus",
    "flac": "audio/flac",
    "aac": "audio/aac",
}

_MIME_EXT: dict[str, str] = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/ogg": "ogg",
    "audio/opus": "opus",
    "audio/flac": "flac",
    "audio/aac": "aac",
}


class TTSError(RuntimeError):
    """Raised when TTS synthesis fails or is misconfigured."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class TTSResult:
    audio: bytes
    content_type: str
    cached: bool
    cache_key: str


@dataclass(frozen=True)
class RemoteVoicesProbe:
    voices: list[dict[str, str]]
    reachable: bool
    error: str | None = None
    fallback_used: bool = False
    latency_ms: int | None = None


def _norm_lang_code(lang: str | None) -> str:
    return (lang or "").strip().lower().replace("_", "-").split("-", 1)[0]


def _registered_profile(lang_code: str) -> Any | None:
    if not lang_code:
        return None
    from ..languages.registry import get_registry

    try:
        return get_registry().get_profile(lang_code)
    except KeyError:
        return None


def _kokoro_default_voice_for(lang_code: str) -> str | None:
    profile = _registered_profile(lang_code)
    if profile is not None and profile.kokoro_default_voice:
        return str(profile.kokoro_default_voice)
    return KOKORO_LANG_DEFAULT_VOICES.get(lang_code)


def _kokoro_prefixes_for(lang_code: str) -> tuple[str, ...]:
    profile = _registered_profile(lang_code)
    if profile is not None and profile.kokoro_voice_prefixes:
        return tuple(profile.kokoro_voice_prefixes)
    return _KOKORO_LANG_PREFIXES.get(lang_code, ())


def _match_kokoro_prefix_voice(remote_voices: list[dict[str, str]], lang_code: str) -> str | None:
    prefixes = _kokoro_prefixes_for(lang_code)
    if not prefixes:
        return None
    for item in remote_voices:
        vid = str(item.get("id") or "").strip()
        if vid and vid.lower().startswith(prefixes):
            return vid
    return None


def _match_remote_voice(
    remote_voices: list[dict[str, str]],
    norm_provider: str,
    lang_code: str,
) -> str | None:
    for item in remote_voices:
        vid = str(item.get("id") or "").strip()
        if vid and _norm_lang_code(item.get("lang")) == lang_code:
            return vid
    if norm_provider in ("kokoro", "browser_neural"):
        return _match_kokoro_prefix_voice(remote_voices, lang_code)
    return None


def is_kokoro_lang_supported(
    lang: str | None,
    *,
    remote_voices: list[dict[str, str]] | None = None,
) -> bool:
    """Return True if remote Kokoro supports ``lang`` natively or via probed remote voices."""
    lang_code = _norm_lang_code(lang)
    if not lang_code:
        return True
    if _kokoro_default_voice_for(lang_code):
        return True
    if remote_voices and _match_remote_voice(remote_voices, "kokoro", lang_code):
        return True
    return False


def _default_kokoro_voice(norm_provider: str, lang_code: str) -> str:
    if not lang_code:
        return "af_heart"
    voice = _kokoro_default_voice_for(lang_code)
    if voice:
        return voice
    if norm_provider == "browser_neural":
        return "af_heart"
    raise TTSError(
        f"Kokoro-FastAPI does not support language '{lang_code}' in Auto mode. "
        "Use Browser Web Speech or choose a specific voice override.",
        status_code=400,
    )


def default_voice_for_lang(
    provider: str,
    lang: str | None = None,
    *,
    remote_voices: list[dict[str, str]] | None = None,
) -> str:
    """Select a language-appropriate default neural voice when no override is saved."""
    norm_provider = (provider or "").strip().lower()
    lang_code = _norm_lang_code(lang)

    if remote_voices and lang_code:
        matched = _match_remote_voice(remote_voices, norm_provider, lang_code)
        if matched:
            return matched

    if norm_provider in ("kokoro", "browser_neural"):
        return _default_kokoro_voice(norm_provider, lang_code)

    for preset in TTS_PRESETS:
        if preset["id"] == norm_provider and preset.get("default_voice"):
            return str(preset["default_voice"])
    return "alloy"


def default_model_for_provider(provider: str) -> str:
    """Return the default model configured for a TTS provider preset."""
    norm_provider = (provider or "").strip().lower()
    for preset in TTS_PRESETS:
        if preset["id"] == norm_provider:
            return str(preset.get("model") or "")
    return "tts-1"


def sample_sentence_for(lang_code: str) -> str:
    code = _norm_lang_code(lang_code) or "en"
    profile = _registered_profile(code)
    if profile is not None and profile.tts_sample_sentence:
        return str(profile.tts_sample_sentence)
    return SAMPLE_SENTENCES.get(code, SAMPLE_SENTENCES["en"])


def _append_endpoint_suffix(base: str, *, suffix: str, replace_suffix: str | None) -> str:
    if replace_suffix and base.endswith(replace_suffix):
        return base[: -len(replace_suffix)] + suffix
    if base.endswith(suffix):
        return base
    return f"{base}{suffix}"


def _endpoint_url(base_url: str, *, suffix: str, replace_suffix: str | None = None) -> str:
    cleaned = (base_url or "").strip()
    parsed = urllib.parse.urlsplit(cleaned)
    if not parsed.scheme or not parsed.netloc:
        return _append_endpoint_suffix(cleaned.rstrip("/"), suffix=suffix, replace_suffix=replace_suffix)
    new_path = _append_endpoint_suffix((parsed.path or "").rstrip("/"), suffix=suffix, replace_suffix=replace_suffix)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, new_path, "", ""))


def speech_endpoint_url(base_url: str) -> str:
    return _endpoint_url(base_url, suffix="/audio/speech")


def voices_endpoint_url(base_url: str) -> str:
    return _endpoint_url(base_url, suffix="/audio/voices", replace_suffix="/audio/speech")


def cache_key_for(
    *,
    provider: str,
    base_url: str,
    model: str,
    voice: str,
    speed: float,
    response_format: str,
    text: str,
) -> str:
    origin = url_origin(base_url)
    origin_str = f"{origin[0]}://{origin[1]}:{origin[2]}" if origin else (base_url or "").strip().lower()
    payload = json.dumps(
        {
            "provider": (provider or "").strip().lower(),
            "origin": origin_str,
            "model": (model or "").strip(),
            "voice": (voice or "").strip(),
            "speed": round(float(speed), 2),
            "format": (response_format or "mp3").strip().lower(),
            "text": text,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()

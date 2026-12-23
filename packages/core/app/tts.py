"""Pluggable OpenAI-compatible TTS client and bounded LRU disk cache.

Pure Python only (stdlib + ``app.net``). Communicates with any OpenAI-compatible
``/v1/audio/speech`` server (OpenAI TTS, Kokoro-FastAPI, OpenedAI Speech, or local
Piper HTTP wrappers) and caches synthesized clips under ``data/tts_cache/`` with
automatic LRU eviction.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import net
from .config import is_local_base_url, url_origin

log = logging.getLogger("diglot.tts")

DEFAULT_CACHE_MAX_BYTES = 250 * 1024 * 1024  # 250 MB
MAX_TTS_TEXT_CHARS = 4000
MAX_TTS_AUDIO_BYTES = 16 * 1024 * 1024
REMOTE_VOICES_TTL_SECONDS = 300.0
REMOTE_VOICES_NEGATIVE_TTL_SECONDS = 15.0
REMOTE_VOICES_MAX_ENTRIES = 64

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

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
        "model": "onnx-community/Kokoro-82M-v1.0-ONNX",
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

_REPLACE_MAX_ATTEMPTS = 5
_REPLACE_BACKOFF_SECONDS = 0.01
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
    "ru": "Привет, это проверка голоса для вашего двуязычного чтения.",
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
        # 1. Match explicit voice `lang` metadata first
        for item in remote_voices:
            vid = str(item.get("id") or "").strip()
            vlang = _norm_lang_code(item.get("lang"))
            if vid and vlang and vlang == lang_code:
                return vid
        # 2. For Kokoro, match voice ID prefix (e.g. ef_, ff_, jf_, zf_)
        if norm_provider in ("kokoro", "browser_neural"):
            prefixes = _KOKORO_LANG_PREFIXES.get(lang_code, ())
            if prefixes:
                for item in remote_voices:
                    vid = str(item.get("id") or "").strip()
                    if vid and vid.lower().startswith(prefixes):
                        return vid

    if norm_provider in ("kokoro", "browser_neural"):
        if lang_code and lang_code in KOKORO_LANG_DEFAULT_VOICES:
            return KOKORO_LANG_DEFAULT_VOICES[lang_code]
        return "af_heart"

    for preset in TTS_PRESETS:
        if preset["id"] == norm_provider and preset.get("default_voice"):
            return str(preset["default_voice"])
    return "alloy"


def sample_sentence_for(lang_code: str) -> str:
    code = (lang_code or "en").strip().lower().split("-")[0]
    return SAMPLE_SENTENCES.get(code, SAMPLE_SENTENCES["en"])


def speech_endpoint_url(base_url: str) -> str:
    cleaned = (base_url or "").strip().rstrip("/")
    if cleaned.endswith("/audio/speech"):
        return cleaned
    return f"{cleaned}/audio/speech"


def voices_endpoint_url(base_url: str) -> str:
    cleaned = (base_url or "").strip().rstrip("/")
    if cleaned.endswith("/audio/speech"):
        return cleaned[: -len("/speech")] + "/voices"
    if cleaned.endswith("/audio/voices"):
        return cleaned
    return f"{cleaned}/audio/voices"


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


def _replace_with_retry(src: Path, dst: Path) -> None:
    """Atomically replace ``dst`` with ``src``, retrying transient Windows PermissionError."""
    delay = _REPLACE_BACKOFF_SECONDS
    for attempt in range(_REPLACE_MAX_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt + 1 >= _REPLACE_MAX_ATTEMPTS:
                raise
            time.sleep(delay)
            delay *= 2.0


class TTSDiskCache:
    """Thread-safe bounded LRU disk cache with an in-memory OrderedDict index and lock-free I/O."""

    def __init__(self, cache_dir: Path, max_bytes: int = DEFAULT_CACHE_MAX_BYTES) -> None:
        self.cache_dir = Path(cache_dir)
        self.max_bytes = max(1024 * 64, int(max_bytes))
        self._lock = threading.Lock()
        self._initialized = False
        self._entries: OrderedDict[str, tuple[str, str, int]] = OrderedDict()
        self._entry_gen: dict[str, int] = {}
        self._total_bytes = 0
        self._generation = 0

    def _scan_dir_unlocked(self) -> list[tuple[float, str, str, str, int]]:
        if not self.cache_dir.is_dir():
            return []
        scanned: list[tuple[float, str, str, str, int]] = []
        try:
            items = list(self.cache_dir.iterdir())
        except OSError:
            return []
        for item in items:
            if not item.is_file() or item.name.startswith("."):
                continue
            ext = item.suffix.lstrip(".").lower()
            if ext not in _KNOWN_AUDIO_EXTS:
                continue
            key = item.stem
            if not key:
                continue
            try:
                st = item.stat()
            except OSError:
                continue
            scanned.append((st.st_mtime, key, item.name, ext, st.st_size))
        scanned.sort(key=lambda row: row[0])
        return scanned

    def _ensure_initialized(self) -> None:
        with self._lock:
            if self._initialized:
                return
            start_gen = self._generation
        scanned = self._scan_dir_unlocked()
        with self._lock:
            if self._initialized or self._generation != start_gen:
                return
            merged: OrderedDict[str, tuple[str, str, int]] = OrderedDict()
            merged_gen: dict[str, int] = {}
            total = 0
            for _mtime, key, filename, ext, size in scanned:
                if key in self._entries:
                    continue
                if key in merged:
                    total -= merged[key][2]
                merged[key] = (filename, ext, size)
                merged_gen[key] = start_gen
                total += size
            for key, entry in self._entries.items():
                if key in merged:
                    total -= merged[key][2]
                    merged.pop(key, None)
                merged[key] = entry
                merged_gen[key] = self._entry_gen.get(key, start_gen)
                total += entry[2]
            self._entries = merged
            self._entry_gen = merged_gen
            self._total_bytes = total
            self._initialized = True

    def get(self, key: str) -> tuple[bytes, str] | None:
        self._ensure_initialized()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            filename, ext, _size = entry
            self._entries.move_to_end(key)
            path = self.cache_dir / filename

        try:
            data = path.read_bytes()
        except OSError:
            with self._lock:
                cur = self._entries.get(key)
                if cur is not None and cur[0] == filename:
                    self._entries.pop(key, None)
                    self._entry_gen.pop(key, None)
                    self._total_bytes = max(0, self._total_bytes - cur[2])
            return None

        try:
            now = time.time()
            os.utime(path, (now, now))
        except OSError:
            pass
        return data, _FORMAT_MIME.get(ext, "audio/mpeg")

    def put(self, key: str, audio: bytes, content_type: str = "audio/mpeg") -> Path:
        self._ensure_initialized()
        ext = _MIME_EXT.get((content_type or "").split(";", 1)[0].strip().lower(), "mp3")
        filename = f"{key}.{ext}"
        target = self.cache_dir / filename
        new_size = len(audio)

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_dir / f".{key}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            tmp.write_bytes(audio)
            _replace_with_retry(tmp, target)
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise

        to_unlink: list[tuple[str | None, str, str, int, int]] = []
        with self._lock:
            gen = self._generation
            prev = self._entries.get(key)
            if prev is not None:
                prev_filename, prev_ext, prev_size = prev
                self._total_bytes = max(0, self._total_bytes - prev_size)
                if prev_filename != filename:
                    to_unlink.append((None, prev_filename, prev_ext, prev_size, gen))
            self._entries[key] = (filename, ext, new_size)
            self._entries.move_to_end(key)
            self._entry_gen[key] = gen
            self._total_bytes += new_size

            while self._total_bytes > self.max_bytes and len(self._entries) > 1:
                evict_key = next(iter(self._entries))
                if evict_key == key:
                    break
                evict_filename, evict_ext, evict_size = self._entries.pop(evict_key)
                evict_gen = self._entry_gen.pop(evict_key, gen)
                self._total_bytes = max(0, self._total_bytes - evict_size)
                to_unlink.append((evict_key, evict_filename, evict_ext, evict_size, evict_gen))

        for unlink_key, evict_filename, evict_ext, evict_size, evict_gen in to_unlink:
            evict_path = self.cache_dir / evict_filename
            try:
                evict_path.unlink(missing_ok=True)
            except OSError:
                # On Windows a concurrent reader can hold an open handle; re-account if still on disk.
                if unlink_key is not None and evict_path.is_file():
                    with self._lock:
                        if self._generation == evict_gen and unlink_key not in self._entries:
                            self._entries[unlink_key] = (evict_filename, evict_ext, evict_size)
                            self._entries.move_to_end(unlink_key, last=False)
                            self._entry_gen[unlink_key] = evict_gen
                            self._total_bytes += evict_size
        return target

    def stats(self) -> dict[str, int]:
        if not self.cache_dir.is_dir():
            with self._lock:
                self._entries.clear()
                self._entry_gen.clear()
                self._total_bytes = 0
                self._initialized = True
                return {"files": 0, "bytes": 0, "max_bytes": self.max_bytes}
        self._ensure_initialized()
        with self._lock:
            return {
                "files": len(self._entries),
                "bytes": self._total_bytes,
                "max_bytes": self.max_bytes,
            }

    def clear(self) -> dict[str, int]:
        if not self.cache_dir.is_dir():
            with self._lock:
                self._generation += 1
                self._entries.clear()
                self._entry_gen.clear()
                self._total_bytes = 0
                self._initialized = True
                return {"cleared_files": 0, "cleared_bytes": 0}
        self._ensure_initialized()
        with self._lock:
            clear_gen = self._generation
            self._generation += 1
            snapshot = list(self._entries.items())
            self._entries.clear()
            self._entry_gen.clear()
            self._total_bytes = 0
            self._initialized = True

        files = 0
        total = 0
        had_error = False
        for key, (filename, _ext, size) in snapshot:
            with self._lock:
                if key in self._entries and self._entry_gen.get(key, -1) > clear_gen:
                    continue
            path = self.cache_dir / filename
            try:
                path.unlink(missing_ok=True)
                files += 1
                total += size
            except OSError:
                had_error = True
                continue

        if had_error:
            with self._lock:
                self._initialized = False
        return {"cleared_files": files, "cleared_bytes": total}


def _tts_http_policy(
    base_url: str,
    *,
    proxy: str | None,
    max_redirects: int,
    max_wire_bytes: int,
    max_decompressed_bytes: int,
    per_attempt_timeout: float,
    total_deadline: float,
) -> net.HttpPolicy:
    """Build an outbound HTTP policy scoping private-network access to local base URLs."""
    is_local = is_local_base_url(base_url)
    eff_proxy = None if is_local else (proxy or None)
    return net.HttpPolicy(
        proxy=eff_proxy,
        allow_private=is_local,
        pin_dns=not is_local and not eff_proxy,
        max_redirects=max_redirects,
        allow_https_downgrade=is_local,
        strip_auth_on_cross_origin=True,
        reject_post_body_drop_redirect=True,
        max_wire_bytes=max_wire_bytes,
        max_decompressed_bytes=max_decompressed_bytes,
        per_attempt_timeout=per_attempt_timeout,
        total_deadline=total_deadline,
        max_attempts=1,
    )


class _InFlightVoices:
    __slots__ = ("event", "probe")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.probe: RemoteVoicesProbe | None = None


_VOICES_CACHE_LOCK = threading.Lock()
_VOICES_CACHE: dict[tuple[str, str, str], tuple[float, RemoteVoicesProbe]] = {}
_VOICES_INFLIGHT: dict[tuple[str, str, str], _InFlightVoices] = {}
_VOICES_CACHE_GENERATION = 0


def clear_remote_voices_cache() -> None:
    """Clear all cached remote TTS voice discovery entries."""
    global _VOICES_CACHE_GENERATION
    with _VOICES_CACHE_LOCK:
        _VOICES_CACHE.clear()
        _VOICES_CACHE_GENERATION += 1


def synthesize_speech(
    *,
    base_url: str,
    api_key: str,
    model: str,
    voice: str,
    text: str,
    speed: float = 1.0,
    response_format: str = "mp3",
    provider: str = "openai_compat",
    lang: str | None = None,
    proxy: str | None = None,
    timeout: float = 20.0,
    cache: TTSDiskCache | None = None,
) -> TTSResult:
    """Synthesize speech via an OpenAI-compatible ``/v1/audio/speech`` endpoint."""
    cleaned_text = (text or "").strip()
    if not cleaned_text:
        raise TTSError("Text to synthesize must not be empty.", status_code=400)
    if len(cleaned_text) > MAX_TTS_TEXT_CHARS:
        cleaned_text = cleaned_text[:MAX_TTS_TEXT_CHARS]

    cleaned_url = (base_url or "").strip().rstrip("/")
    if not cleaned_url:
        raise TTSError("TTS base URL is not configured.", status_code=400)
    if not api_key and not is_local_base_url(cleaned_url):
        raise TTSError(
            "TTS API key is required for non-local endpoints.",
            status_code=400,
        )

    eff_model = (model or "").strip() or ("kokoro" if provider == "kokoro" else "tts-1")
    eff_voice = (voice or "").strip() or default_voice_for_lang(provider, lang)
    eff_speed = max(0.25, min(4.0, float(speed)))
    eff_format = (response_format or "mp3").strip().lower()
    if eff_format not in _FORMAT_MIME:
        eff_format = "mp3"

    key = cache_key_for(
        provider=provider,
        base_url=cleaned_url,
        model=eff_model,
        voice=eff_voice,
        speed=eff_speed,
        response_format=eff_format,
        text=cleaned_text,
    )

    if cache is not None:
        hit = cache.get(key)
        if hit is not None:
            audio_bytes, mime = hit
            return TTSResult(audio=audio_bytes, content_type=mime, cached=True, cache_key=key)

    payload = json.dumps(
        {
            "model": eff_model,
            "input": cleaned_text,
            "voice": eff_voice,
            "speed": round(eff_speed, 2),
            "response_format": eff_format,
        }
    ).encode("utf-8")

    headers = {
        "Content-Type": "application/json",
        "Accept": "audio/mpeg, audio/*, application/octet-stream",
        "User-Agent": _UA,
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    policy = _tts_http_policy(
        cleaned_url,
        proxy=proxy,
        max_redirects=4,
        max_wire_bytes=MAX_TTS_AUDIO_BYTES,
        max_decompressed_bytes=MAX_TTS_AUDIO_BYTES,
        per_attempt_timeout=timeout,
        total_deadline=timeout + 2.0,
    )
    endpoint = speech_endpoint_url(cleaned_url)
    try:
        response = net.http_request(
            endpoint,
            method="POST",
            headers=headers,
            body=payload,
            policy=policy,
        )
    except net.NetError as exc:
        detail = _format_tts_error(exc, api_key)
        raise TTSError(detail, status_code=exc.status_code or 502) from None
    except Exception as exc:
        raise TTSError(f"TTS request failed: {type(exc).__name__}: {exc}", status_code=502) from None

    if response.status >= 400:
        msg = _extract_error_detail(response.body, response.status, api_key)
        raise TTSError(msg, status_code=response.status)

    audio = response.body
    if not audio:
        raise TTSError("TTS server returned an empty audio response.", status_code=502)

    content_type = response.content_type or _FORMAT_MIME.get(eff_format, "audio/mpeg")
    if content_type.startswith("application/json") or content_type.startswith("text/"):
        msg = _extract_error_detail(audio, response.status, api_key)
        raise TTSError(msg, status_code=502)

    if cache is not None:
        try:
            cache.put(key, audio, content_type)
        except OSError as exc:
            log.warning("tts cache write failed: %s", exc)

    return TTSResult(audio=audio, content_type=content_type, cached=False, cache_key=key)


def _clone_probe(probe: RemoteVoicesProbe) -> RemoteVoicesProbe:
    return RemoteVoicesProbe(
        voices=[dict(v) for v in probe.voices],
        reachable=probe.reachable,
        error=probe.error,
        fallback_used=probe.fallback_used,
        latency_ms=probe.latency_ms,
    )


def probe_remote_voices(
    *,
    base_url: str,
    api_key: str,
    provider: str = "openai_compat",
    proxy: str | None = None,
    timeout: float = 4.0,
    refresh: bool = False,
) -> RemoteVoicesProbe:
    """Query ``GET <base_url>/audio/voices`` and return structured reachability diagnostics."""
    cleaned_url = (base_url or "").strip().rstrip("/")
    norm_provider = (provider or "").strip().lower()
    if norm_provider in ("browser", "browser_neural"):
        return RemoteVoicesProbe(voices=[], reachable=True, error=None, fallback_used=False, latency_ms=None)
    if not cleaned_url:
        return RemoteVoicesProbe(
            voices=[dict(v) for v in OPENAI_DEFAULT_VOICES],
            reachable=False,
            error="TTS base URL is not configured.",
            fallback_used=True,
            latency_ms=None,
        )
    if norm_provider == "openai":
        return RemoteVoicesProbe(
            voices=[dict(v) for v in OPENAI_DEFAULT_VOICES],
            reachable=bool(api_key or is_local_base_url(cleaned_url)),
            error=None if (api_key or is_local_base_url(cleaned_url)) else "OpenAI API key is not configured.",
            fallback_used=False,
            latency_ms=None,
        )

    api_key_hash = hashlib.sha256((api_key or "").encode("utf-8")).hexdigest()
    cache_key = (norm_provider, cleaned_url, api_key_hash)

    our_inflight: _InFlightVoices | None = None
    wait_inflight: _InFlightVoices | None = None
    with _VOICES_CACHE_LOCK:
        now = time.monotonic()
        if not refresh:
            cached = _VOICES_CACHE.get(cache_key)
            if cached is not None:
                expires_at, cached_probe = cached
                if now < expires_at:
                    return _clone_probe(cached_probe)
                _VOICES_CACHE.pop(cache_key, None)
            existing = _VOICES_INFLIGHT.get(cache_key)
            if existing is not None:
                wait_inflight = existing
        if wait_inflight is None:
            start_generation = _VOICES_CACHE_GENERATION
            if cache_key not in _VOICES_INFLIGHT:
                our_inflight = _InFlightVoices()
                _VOICES_INFLIGHT[cache_key] = our_inflight

    if wait_inflight is not None:
        wait_inflight.event.wait()
        if wait_inflight.probe is not None:
            return _clone_probe(wait_inflight.probe)
        return RemoteVoicesProbe(
            voices=[dict(v) for v in OPENAI_DEFAULT_VOICES],
            reachable=False,
            error="Voice discovery did not complete.",
            fallback_used=True,
            latency_ms=None,
        )

    headers = {"Accept": "application/json", "User-Agent": _UA}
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

    probe: RemoteVoicesProbe | None = None
    ttl = REMOTE_VOICES_NEGATIVE_TTL_SECONDS
    started = time.perf_counter()
    raw_origin = url_origin(cleaned_url)
    origin = f"{raw_origin[0]}://{raw_origin[1]}:{raw_origin[2]}" if raw_origin else "<unknown>"
    try:
        try:
            response = net.http_request(
                voices_endpoint_url(cleaned_url),
                method="GET",
                headers=headers,
                policy=policy,
            )
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            if response.status == 200 and response.body:
                try:
                    data = json.loads(response.body.decode("utf-8", errors="replace"))
                    parsed = _normalize_voice_list(data)
                except (ValueError, json.JSONDecodeError) as exc:
                    parsed = []
                    sanitized = _sanitize_secret(str(exc), api_key)
                    log.warning(
                        "TTS voice discovery returned invalid JSON from %s (%s): %s",
                        origin,
                        norm_provider,
                        sanitized,
                    )
                    probe = RemoteVoicesProbe(
                        voices=[dict(v) for v in OPENAI_DEFAULT_VOICES],
                        reachable=False,
                        error=f"Invalid voice list response from server: {sanitized}",
                        fallback_used=True,
                        latency_ms=elapsed_ms,
                    )
                if parsed:
                    probe = RemoteVoicesProbe(
                        voices=parsed,
                        reachable=True,
                        error=None,
                        fallback_used=False,
                        latency_ms=elapsed_ms,
                    )
                    ttl = REMOTE_VOICES_TTL_SECONDS
                elif probe is None:
                    log.debug(
                        "TTS voice discovery at %s (%s) returned HTTP 200 with no voices; using defaults",
                        origin,
                        norm_provider,
                    )
                    probe = RemoteVoicesProbe(
                        voices=[dict(v) for v in OPENAI_DEFAULT_VOICES],
                        reachable=True,
                        error="Server responded but returned no voices; showing defaults.",
                        fallback_used=True,
                        latency_ms=elapsed_ms,
                    )
            else:
                err_msg = _extract_error_detail(response.body or b"", response.status, api_key)
                log.warning(
                    "TTS voice discovery failed at %s (%s) with HTTP %d: %s",
                    origin,
                    norm_provider,
                    response.status,
                    err_msg,
                )
                probe = RemoteVoicesProbe(
                    voices=[dict(v) for v in OPENAI_DEFAULT_VOICES],
                    reachable=False,
                    error=err_msg,
                    fallback_used=True,
                    latency_ms=elapsed_ms,
                )
        except net.NetError as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            err_msg = _format_tts_error(exc, api_key)
            log.warning(
                "TTS voice discovery network error at %s (%s): %s",
                origin,
                norm_provider,
                err_msg,
            )
            probe = RemoteVoicesProbe(
                voices=[dict(v) for v in OPENAI_DEFAULT_VOICES],
                reachable=False,
                error=err_msg,
                fallback_used=True,
                latency_ms=elapsed_ms,
            )
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            err_msg = _sanitize_secret(f"{type(exc).__name__}: {exc}", api_key)
            log.warning(
                "TTS voice discovery unexpected error at %s (%s): %s",
                origin,
                norm_provider,
                err_msg,
            )
            probe = RemoteVoicesProbe(
                voices=[dict(v) for v in OPENAI_DEFAULT_VOICES],
                reachable=False,
                error=err_msg,
                fallback_used=True,
                latency_ms=elapsed_ms,
            )
    finally:
        with _VOICES_CACHE_LOCK:
            if probe is not None and _VOICES_CACHE_GENERATION == start_generation:
                _VOICES_CACHE.pop(cache_key, None)
                while len(_VOICES_CACHE) >= REMOTE_VOICES_MAX_ENTRIES:
                    _VOICES_CACHE.pop(next(iter(_VOICES_CACHE)), None)
                _VOICES_CACHE[cache_key] = (
                    time.monotonic() + ttl,
                    _clone_probe(probe),
                )
            if our_inflight is not None:
                our_inflight.probe = probe
                if _VOICES_INFLIGHT.get(cache_key) is our_inflight:
                    _VOICES_INFLIGHT.pop(cache_key, None)
                our_inflight.event.set()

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
) -> list[dict[str, str]]:
    """Query ``GET <base_url>/audio/voices`` when supported, falling back to defaults."""
    return probe_remote_voices(
        base_url=base_url,
        api_key=api_key,
        provider=provider,
        proxy=proxy,
        timeout=timeout,
        refresh=refresh,
    ).voices


def _normalize_voice_list(data: Any) -> list[dict[str, str]]:
    raw_list: list[Any] = []
    if isinstance(data, list):
        raw_list = data
    elif isinstance(data, dict):
        for key in ("voices", "data", "items"):
            if isinstance(data.get(key), list):
                raw_list = data[key]
                break
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_list:
        if isinstance(item, str) and item.strip():
            vid = item.strip()
            if vid not in seen:
                seen.add(vid)
                out.append({"id": vid, "name": vid, "lang": ""})
        elif isinstance(item, dict):
            vid = str(item.get("id") or item.get("voice_id") or item.get("name") or "").strip()
            if not vid or vid in seen:
                continue
            seen.add(vid)
            name = str(item.get("name") or vid).strip()
            lang = str(item.get("lang") or item.get("language") or item.get("locale") or "").strip()
            out.append({"id": vid, "name": name, "lang": lang})
    return out


def _sanitize_secret(text: str, secret: str) -> str:
    cleaned = str(text or "").strip()
    if secret and len(secret) >= 4:
        cleaned = cleaned.replace(secret, "***")
    return cleaned[:240]


def _extract_error_detail(body: bytes, status: int, secret: str) -> str:
    if status == 401:
        return "TTS authentication failed (HTTP 401): check your API key."
    if status == 403:
        return "TTS access denied (HTTP 403): check key permissions or endpoint URL."
    if status == 404:
        return "TTS endpoint not found (HTTP 404): verify the base URL and /v1/audio/speech path."
    text = body.decode("utf-8", errors="replace").strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict) and err.get("message"):
                return _sanitize_secret(str(err["message"]), secret)
            if isinstance(err, str) and err:
                return _sanitize_secret(err, secret)
            if parsed.get("detail"):
                return _sanitize_secret(str(parsed["detail"]), secret)
    except (ValueError, json.JSONDecodeError):
        pass
    if text:
        return _sanitize_secret(f"TTS error (HTTP {status}): {text}", secret)
    return f"TTS request failed with HTTP {status}."


def _format_tts_error(exc: net.NetError, secret: str) -> str:
    if exc.status_code is not None:
        return _extract_error_detail(exc.body or b"", exc.status_code, secret)
    return _sanitize_secret(str(exc), secret)

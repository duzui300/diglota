"""HTTP synthesis client and upstream error formatting for ``app.tts``."""

from __future__ import annotations

import json
import logging
import sys
from typing import Any

from .. import net
from ..net.urls import is_local_base_url
from .disk_cache import TTSDiskCache
from .presets import (
    _FORMAT_MIME,
    MAX_TTS_AUDIO_BYTES,
    MAX_TTS_TEXT_CHARS,
    TTSError,
    TTSResult,
    cache_key_for,
    default_voice_for_lang,
    speech_endpoint_url,
)

log = logging.getLogger("diglot.tts")

_STATUS_ERROR_MESSAGES: dict[int, str] = {
    401: "TTS authentication failed (HTTP 401): check your API key.",
    403: "TTS access denied (HTTP 403): check key permissions or endpoint URL.",
    404: "TTS endpoint not found (HTTP 404): verify the base URL and /v1/audio/speech path.",
}


def _tts_package() -> Any:
    """Return the ``app.tts`` facade module so facade monkeypatches apply."""
    return sys.modules.get(__package__ or "")


def _net_module() -> Any:
    pkg = _tts_package()
    return getattr(pkg, "net", net) if pkg is not None else net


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


def _sanitize_secret(text: str, secret: str) -> str:
    return net.redact_secret(text, secret, max_len=240)


def _extract_json_error_message(text: str) -> str | None:
    try:
        parsed = json.loads(text)
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict):
        return None
    err = parsed.get("error")
    if isinstance(err, dict) and err.get("message"):
        return str(err["message"])
    if isinstance(err, str) and err:
        return err
    if parsed.get("detail"):
        return str(parsed["detail"])
    return None


def _extract_error_detail(body: bytes, status: int, secret: str) -> str:
    known = _STATUS_ERROR_MESSAGES.get(status)
    if known is not None:
        return known
    text = body.decode("utf-8", errors="replace").strip()
    json_msg = _extract_json_error_message(text)
    if json_msg is not None:
        return _sanitize_secret(json_msg, secret)
    if text:
        return _sanitize_secret(f"TTS error (HTTP {status}): {text}", secret)
    return f"TTS request failed with HTTP {status}."


def _format_tts_error(exc: net.NetError, secret: str) -> str:
    if exc.status_code is not None:
        return _extract_error_detail(exc.body or b"", exc.status_code, secret)
    return _sanitize_secret(str(exc), secret)


def _validate_speech_endpoint(base_url: str, api_key: str) -> str:
    cleaned_url = (base_url or "").strip().rstrip("/")
    if not cleaned_url:
        raise TTSError("TTS base URL is not configured.", status_code=400)
    if not api_key and not is_local_base_url(cleaned_url):
        raise TTSError("TTS API key is required for non-local endpoints.", status_code=400)
    return cleaned_url


def _normalize_speech_inputs(
    *,
    base_url: str,
    api_key: str,
    model: str,
    voice: str,
    text: str,
    speed: float,
    response_format: str,
    provider: str,
    lang: str | None,
) -> tuple[str, str, str, str, float, str]:
    cleaned_text = (text or "").replace("\u0301", "").strip()[:MAX_TTS_TEXT_CHARS]
    if not cleaned_text:
        raise TTSError("Text to synthesize must not be empty.", status_code=400)

    cleaned_url = _validate_speech_endpoint(base_url, api_key)
    default_model = "kokoro" if provider == "kokoro" else "tts-1"
    eff_model = (model or "").strip() or default_model
    eff_voice = (voice or "").strip() or default_voice_for_lang(provider, lang)
    eff_speed = max(0.25, min(4.0, float(speed)))
    eff_format = (response_format or "mp3").strip().lower()
    if eff_format not in _FORMAT_MIME:
        eff_format = "mp3"
    return cleaned_text, cleaned_url, eff_model, eff_voice, eff_speed, eff_format


def _parse_speech_response(
    response: net.HttpResponse,
    *,
    eff_format: str,
    api_key: str,
) -> tuple[bytes, str]:
    if response.status >= 400:
        raise TTSError(_extract_error_detail(response.body, response.status, api_key), status_code=response.status)
    audio = response.body
    if not audio:
        raise TTSError("TTS server returned an empty audio response.", status_code=502)
    content_type = response.content_type or _FORMAT_MIME.get(eff_format, "audio/mpeg")
    if content_type.startswith("application/json") or content_type.startswith("text/"):
        raise TTSError(_extract_error_detail(audio, response.status, api_key), status_code=502)
    return audio, content_type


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
    cleaned_text, cleaned_url, eff_model, eff_voice, eff_speed, eff_format = _normalize_speech_inputs(
        base_url=base_url,
        api_key=api_key,
        model=model,
        voice=voice,
        text=text,
        speed=speed,
        response_format=response_format,
        provider=provider,
        lang=lang,
    )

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
        "User-Agent": net.BROWSER_USER_AGENT,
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
    try:
        response = _net_module().http_request(
            speech_endpoint_url(cleaned_url),
            method="POST",
            headers=headers,
            body=payload,
            policy=policy,
        )
    except net.NetError as exc:
        raise TTSError(_format_tts_error(exc, api_key), status_code=exc.status_code or 502) from None
    except Exception as exc:
        safe_detail = _sanitize_secret(f"TTS request failed: {type(exc).__name__}: {exc}", api_key)
        raise TTSError(safe_detail, status_code=502) from None

    audio, content_type = _parse_speech_response(response, eff_format=eff_format, api_key=api_key)
    if cache is not None:
        try:
            cache.put(key, audio, content_type)
        except OSError as exc:
            log.warning("tts cache write failed: %s", exc)
    return TTSResult(audio=audio, content_type=content_type, cached=False, cache_key=key)

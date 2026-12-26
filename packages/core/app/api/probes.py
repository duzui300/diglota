"""Shared probe credential resolution and secret redaction for LLM and TTS test routes."""

from __future__ import annotations

from fastapi import HTTPException

from .. import net
from ..net.urls import is_local_base_url, url_origin, validate_base_url


def resolve_probe_credentials(
    *,
    raw_url: str | None,
    raw_key: str | None,
    saved_base_url: str,
    saved_api_key: str,
    missing_url_detail: str,
    missing_key_detail: str,
) -> tuple[str, str]:
    """Validate candidate probe URL and resolve API key with origin-scoped fallback."""
    cleaned_url = (raw_url or "").strip()
    if cleaned_url:
        try:
            base_url = validate_base_url(cleaned_url)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    else:
        base_url = saved_base_url

    if not base_url:
        raise HTTPException(400, missing_url_detail)

    cleaned_key = (raw_key or "").strip()
    if cleaned_key:
        api_key = cleaned_key
    elif url_origin(base_url) and url_origin(base_url) == url_origin(saved_base_url):
        api_key = saved_api_key
    else:
        api_key = ""

    if not api_key and not is_local_base_url(base_url):
        raise HTTPException(400, missing_key_detail)
    return base_url, api_key


def redact_probe_error(detail: str, secret: str, *, max_len: int = 220) -> str:
    """Redact credentials from probe error messages and bound length."""
    return net.redact_secret(detail, secret, default="connection failed", max_len=max_len)


def format_origin(url: str) -> str:
    """Return a concise ``scheme://host:port`` origin label for log lines."""
    raw = url_origin(url)
    return f"{raw[0]}://{raw[1]}:{raw[2]}" if raw else "<unknown>"

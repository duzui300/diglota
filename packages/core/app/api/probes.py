"""Shared probe credential resolution and secret redaction for LLM and TTS test routes."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException

from .. import net
from ..net.urls import is_local_base_url, url_origin, validate_base_url


@dataclass(frozen=True)
class ProbeCredentials:
    """Resolved candidate probe URL, API key, and readiness status."""

    base_url: str
    api_key: str
    ready: bool


def resolve_probe_credentials_status(
    *,
    raw_url: str | None,
    raw_key: str | None,
    saved_base_url: str,
    saved_api_key: str,
    fallback_base_url: str | None = None,
    strip_trailing_slash: bool = False,
) -> ProbeCredentials:
    """Validate an optional candidate probe URL and resolve API key and readiness."""
    cleaned_url = (raw_url or "").strip()
    if cleaned_url:
        try:
            base_url = validate_base_url(cleaned_url)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    else:
        base_url = saved_base_url if fallback_base_url is None else fallback_base_url

    if strip_trailing_slash:
        base_url = base_url.rstrip("/")

    cleaned_key = (raw_key or "").strip()
    if cleaned_key:
        api_key = cleaned_key
    elif url_origin(base_url) and url_origin(base_url) == url_origin(saved_base_url):
        api_key = saved_api_key
    else:
        api_key = ""

    ready = bool(base_url and (api_key or is_local_base_url(base_url)))
    return ProbeCredentials(base_url=base_url, api_key=api_key, ready=ready)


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
    resolved = resolve_probe_credentials_status(
        raw_url=raw_url,
        raw_key=raw_key,
        saved_base_url=saved_base_url,
        saved_api_key=saved_api_key,
    )
    if not resolved.base_url:
        raise HTTPException(400, missing_url_detail)
    if not resolved.ready:
        raise HTTPException(400, missing_key_detail)
    return resolved.base_url, resolved.api_key


def redact_probe_error(detail: str, secret: str, *, max_len: int = 220) -> str:
    """Redact credentials from probe error messages and bound length."""
    return net.redact_secret(detail, secret, default="connection failed", max_len=max_len)


def format_origin(url: str) -> str:
    """Return a concise ``scheme://host:port`` origin label for log lines."""
    raw = url_origin(url)
    return f"{raw[0]}://{raw[1]}:{raw[2]}" if raw else "<unknown>"

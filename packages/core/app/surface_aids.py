"""Shared surface punctuation normalization, exact-surface checks, and reading-aid backfill."""

from __future__ import annotations

from typing import Any

from .languages import (
    arabic_has_tashkeel,
    arabic_strip_tashkeel,
    arabic_transliterate,
    deterministic_ipa,
    deterministic_pronunciation_note,
    korean_reading_aid,
    resolve_surface_ipa,
)

SURFACE_AID_FIELDS: tuple[str, ...] = ("reading", "hanja", "ipa", "pronunciation_note")

# Leading/trailing whitespace and Latin, Arabic (؟؛،), and CJK (。！？「」『』、，) punctuation.
SURFACE_PUNCT_STRIP: str = " \t\r\n.,;:!?\"'“”‘’()[]¿¡—–-؟؛،«»。！？「」『』、，"


def strip_surface_punctuation(term: str | None) -> str:
    """Strip surrounding whitespace and Latin/Arabic/CJK punctuation from ``term``."""
    stripped = (term or "").strip()
    if not stripped:
        return ""
    cleaned = stripped.strip(SURFACE_PUNCT_STRIP)
    return cleaned or stripped


def normalize_surface_term(term: str | None) -> str:
    """Normalize a surface token for exact-surface reading-aid matching."""
    cleaned = strip_surface_punctuation(term)
    if not cleaned:
        return ""
    return cleaned.replace("’", "'").lower()


def is_exact_surface(surface: str | None, entry_term: str | None) -> bool:
    """Return True when ``entry_term`` matches the requested ``surface`` form."""
    norm_surface = normalize_surface_term(surface)
    norm_entry = normalize_surface_term(entry_term)
    return bool(norm_surface and norm_entry and norm_surface == norm_entry)


def strip_surface_aids(payload: dict[str, Any]) -> dict[str, Any]:
    """Remove surface-specific reading-aid fields from ``payload`` in-place."""
    for field_name in SURFACE_AID_FIELDS:
        payload.pop(field_name, None)
    return payload


def _has_nonempty_str(payload: dict[str, Any], key: str) -> bool:
    val = payload.get(key)
    return isinstance(val, str) and bool(val.strip())


def _apply_ipa_aid(
    payload: dict[str, Any],
    *,
    term: str,
    target_code: str,
    prefer_deterministic_ipa: bool,
    keep_blank_ipa: bool,
) -> None:
    raw_ipa = payload.get("ipa")
    raw_str = raw_ipa if isinstance(raw_ipa, str) else None
    if prefer_deterministic_ipa:
        resolved = deterministic_ipa(term, target_code) or resolve_surface_ipa(
            raw_str,
            term=term,
            target_code=target_code,
            allow_fallback=False,
        )
    else:
        resolved = resolve_surface_ipa(
            raw_str,
            term=term,
            target_code=target_code,
            allow_fallback=True,
        )
    if resolved:
        payload["ipa"] = resolved
    elif keep_blank_ipa:
        if "ipa" in payload:
            payload["ipa"] = ""
    else:
        payload.pop("ipa", None)


def _is_exact_arabic_surface_display(term: str, display: str) -> bool:
    norm_term = normalize_surface_term(term)
    norm_display = normalize_surface_term(display)
    if not norm_term or not norm_display:
        return False
    return arabic_strip_tashkeel(norm_display) == arabic_strip_tashkeel(norm_term)


def _resolve_arabic_reading(term: str, display: str | None) -> str | None:
    if (
        display
        and arabic_has_tashkeel(display)
        and _is_exact_arabic_surface_display(term, display)
    ):
        translit = arabic_transliterate(display)
        if translit:
            return translit
    if arabic_has_tashkeel(term):
        return arabic_transliterate(term)
    return None


def _apply_script_reading_aid(
    payload: dict[str, Any],
    *,
    term: str,
    target_code: str,
    display: str | None,
) -> None:
    if _has_nonempty_str(payload, "reading"):
        return
    if target_code == "ar":
        reading = _resolve_arabic_reading(term, display)
    elif target_code == "ko":
        reading = (korean_reading_aid(display) if display else None) or korean_reading_aid(term)
    else:
        reading = None
    if reading:
        payload["reading"] = reading


def apply_surface_aids(
    payload: dict[str, Any],
    *,
    term: str,
    target_code: str,
    exact_surface: bool = True,
    include_ipa: bool = True,
    prefer_deterministic_ipa: bool = False,
    keep_blank_ipa: bool = False,
    display: str | None = None,
) -> dict[str, Any]:
    """Backfill surface-accurate IPA, pronunciation note, and Arabic/Korean reading aids."""
    if not term:
        return payload
    if include_ipa:
        _apply_ipa_aid(
            payload,
            term=term,
            target_code=target_code,
            prefer_deterministic_ipa=prefer_deterministic_ipa,
            keep_blank_ipa=keep_blank_ipa,
        )
    if (exact_surface or target_code == "ar") and not _has_nonempty_str(payload, "pronunciation_note"):
        note = deterministic_pronunciation_note(term, target_code)
        if note:
            payload["pronunciation_note"] = note
    _apply_script_reading_aid(payload, term=term, target_code=target_code, display=display)
    return payload


__all__ = [
    "SURFACE_AID_FIELDS",
    "SURFACE_PUNCT_STRIP",
    "apply_surface_aids",
    "is_exact_surface",
    "normalize_surface_term",
    "strip_surface_aids",
    "strip_surface_punctuation",
]

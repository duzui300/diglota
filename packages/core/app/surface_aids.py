"""Shared surface punctuation normalization, exact-surface checks, and reading-aid backfill."""

from __future__ import annotations

import functools
import re
from typing import Any

from .languages import (
    arabic_has_tashkeel,
    arabic_strip_tashkeel,
    arabic_transliterate,
    deterministic_ipa,
    deterministic_pronunciation_note,
    get_profile,
    korean_reading_aid,
    resolve_surface_ipa,
)
from .languages.phonetics.ru import russian_stress_aid

SURFACE_AID_FIELDS: tuple[str, ...] = ("reading", "hanja", "ipa", "pronunciation_note")

# Leading/trailing whitespace and Latin, Arabic (؟؛،), and CJK (。！？「」『』、，) punctuation.
SURFACE_PUNCT_STRIP: str = " \t\r\n.,;:!?\"'“”‘’()[]¿¡—–-؟؛،«»。！？「」『』、，"


@functools.lru_cache(maxsize=32)
def _compile_strip_pattern(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


def _inline_strip_patterns(target_code: str | None) -> tuple[re.Pattern[str], ...]:
    if not target_code:
        return ()
    try:
        profile = get_profile(target_code)
    except KeyError:
        return ()
    return tuple(
        _compile_strip_pattern(aid.strip_pattern)
        for aid in profile.reading_aids
        if aid.kind == "inline" and aid.strip_pattern
    )


def _has_inline_reading_aid(target_code: str | None) -> bool:
    if not target_code:
        return False
    try:
        profile = get_profile(target_code)
    except KeyError:
        return False
    return any(aid.kind == "inline" for aid in profile.reading_aids)


def strip_surface_punctuation(term: str | None) -> str:
    """Strip surrounding whitespace and Latin/Arabic/CJK punctuation from ``term``."""
    stripped = (term or "").strip()
    if not stripped:
        return ""
    cleaned = stripped.strip(SURFACE_PUNCT_STRIP)
    return cleaned or stripped


_DEFAULT_INLINE_STRIP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"[\u064b-\u065f\u0670]"),
    re.compile(r"(?<=[А-Яа-яЁё])\u0301"),
)


def normalize_surface_term(term: str | None, *, target_code: str | None = None) -> str:
    """Normalize a surface token for exact-surface reading-aid matching."""
    cleaned = strip_surface_punctuation(term)
    if not cleaned:
        return ""
    patterns = _inline_strip_patterns(target_code) if target_code else _DEFAULT_INLINE_STRIP_PATTERNS
    for pattern in patterns:
        cleaned = pattern.sub("", cleaned)
    return cleaned.replace("’", "'").lower()


def is_exact_surface(
    surface: str | None,
    entry_term: str | None,
    *,
    target_code: str | None = None,
) -> bool:
    """Return True when ``entry_term`` matches the requested ``surface`` form."""
    norm_surface = normalize_surface_term(surface, target_code=target_code)
    norm_entry = normalize_surface_term(entry_term, target_code=target_code)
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


def _resolve_russian_reading(term: str, display: str | None) -> str | None:
    cleaned_term = strip_surface_punctuation(term)
    if not cleaned_term:
        return None
    if "\u0301" in cleaned_term:
        return russian_stress_aid(cleaned_term)
    if display:
        cleaned_display = strip_surface_punctuation(display)
        if (
            cleaned_display
            and "\u0301" in cleaned_display
            and is_exact_surface(cleaned_term, cleaned_display, target_code="ru")
        ):
            stressed = russian_stress_aid(cleaned_display)
            if stressed:
                return stressed
    return russian_stress_aid(cleaned_term)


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
    elif target_code == "ru":
        reading = _resolve_russian_reading(term, display)
    else:
        reading = None
    if reading:
        payload["reading"] = reading


def _effective_marked_surface(term: str, target_code: str, display: str | None) -> str:
    if not display:
        return term
    if (
        target_code == "ar"
        and not arabic_has_tashkeel(term)
        and arabic_has_tashkeel(display)
        and _is_exact_arabic_surface_display(term, display)
    ):
        return display
    if (
        target_code == "ru"
        and "\u0301" not in term
        and "\u0301" in display
        and is_exact_surface(term, display, target_code="ru")
    ):
        return display
    return term


def apply_surface_aids(
    payload: dict[str, Any],
    *,
    term: str,
    target_code: str,
    base_code: str = "en",
    exact_surface: bool = True,
    include_ipa: bool = True,
    prefer_deterministic_ipa: bool = False,
    keep_blank_ipa: bool = False,
    display: str | None = None,
) -> dict[str, Any]:
    """Backfill surface-accurate IPA, pronunciation note, and Arabic/Korean/Russian reading aids."""
    if not term:
        return payload
    aid_term = _effective_marked_surface(term, target_code, display)
    if include_ipa:
        _apply_ipa_aid(
            payload,
            term=aid_term,
            target_code=target_code,
            prefer_deterministic_ipa=prefer_deterministic_ipa,
            keep_blank_ipa=keep_blank_ipa,
        )
    if (exact_surface or _has_inline_reading_aid(target_code)) and not _has_nonempty_str(
        payload, "pronunciation_note"
    ):
        note = deterministic_pronunciation_note(aid_term, target_code, base_code=base_code)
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

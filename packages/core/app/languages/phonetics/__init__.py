"""Phonetic transcription and IPA normalization package.

Provides:
- Deterministic broad phonemic IPA transcribers for all eight IPA languages:
  ``spanish_to_ipa`` (``es``), ``french_to_ipa`` (``fr``),
  ``german_to_ipa`` (``de``), ``english_to_ipa`` (``en``),
  ``italian_to_ipa`` (``it``), ``portuguese_to_ipa`` (``pt``),
  ``russian_to_ipa`` (``ru``), and ``arabic_to_ipa`` (``ar``).
- ``arabic_transliterate(text)``: deterministic Latin transliteration for Arabic.
- ``korean_romanize(text)``: deterministic Revised Romanization for Korean Hangul.
- ``deterministic_ipa(text, lang_code)``: registry-based dispatcher returning
  normalized ``/.../`` IPA for supported languages
  (``es``, ``fr``, ``de``, ``en``, ``it``, ``pt``, ``ru``, ``ar``).
- ``has_deterministic_ipa(lang_code)``: returns ``True`` when a deterministic
  IPA transcriber is registered for ``lang_code``.
- ``normalize_ipa(raw)``: validates and normalizes IPA strings into ``/.../``
  form, rejecting English respellings, prose explanations, and garbage.
- ``resolve_surface_ipa(...)``: normalizes raw IPA with optional deterministic
  surface fallback.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Protocol, cast

from .ar import arabic_has_tashkeel, arabic_strip_tashkeel, arabic_to_ipa, arabic_transliterate
from .ar_notes import arabic_pronunciation_note
from .cues import normalize_base_code
from .de import german_to_ipa
from .de_notes import german_pronunciation_note
from .en import english_to_ipa
from .en_notes import english_pronunciation_note
from .es import spanish_to_ipa
from .es_notes import spanish_pronunciation_note
from .fr import french_to_ipa
from .fr_notes import french_pronunciation_note
from .ipa import _VALID_IPA_RE, _is_valid_ipa_char, normalize_ipa
from .it import italian_to_ipa
from .it_notes import italian_pronunciation_note
from .ko import korean_has_hangul, korean_reading_aid, korean_romanize
from .pt import portuguese_to_ipa
from .pt_notes import portuguese_pronunciation_note
from .ru import russian_to_ipa
from .ru_notes import russian_pronunciation_note

Transcriber = Callable[[str | None], str | None]


class PronunciationNoter(Protocol):
    def __call__(self, text: str | None, *, base_code: str = "en") -> str | None: ...
    def __hash__(self) -> int: ...


_TRANSCRIBERS: dict[str, Transcriber] = {
    "es": spanish_to_ipa,
    "fr": french_to_ipa,
    "de": german_to_ipa,
    "en": english_to_ipa,
    "it": italian_to_ipa,
    "pt": portuguese_to_ipa,
    "ru": russian_to_ipa,
    "ar": arabic_to_ipa,
}

_PRONUNCIATION_NOTERS: dict[str, PronunciationNoter] = {
    "en": english_pronunciation_note,
    "es": spanish_pronunciation_note,
    "de": german_pronunciation_note,
    "fr": french_pronunciation_note,
    "it": italian_pronunciation_note,
    "pt": portuguese_pronunciation_note,
    "ru": russian_pronunciation_note,
    "ar": arabic_pronunciation_note,
}

_MAX_CACHEABLE_INPUT_LEN = 256


def _resolve_registered_profile(code: str) -> object | None:
    from ..registry import get_registry

    try:
        return get_registry().get_profile(code)
    except KeyError:
        return None


def _resolve_transcriber(code: str) -> Transcriber | None:
    profile = _resolve_registered_profile(code)
    if profile is not None:
        hook = getattr(profile, "ipa_transcriber", None)
        if callable(hook):
            return cast(Transcriber, hook)
    return _TRANSCRIBERS.get(code)


def _resolve_noter(code: str) -> PronunciationNoter | None:
    profile = _resolve_registered_profile(code)
    if profile is not None:
        hook = getattr(profile, "pronunciation_noter", None)
        if callable(hook):
            return cast(PronunciationNoter, hook)
    return _PRONUNCIATION_NOTERS.get(code)


def _run_transcriber(text: str, transcriber: Transcriber) -> str | None:
    raw_transcriber: Transcriber | None = getattr(transcriber, "_raw_transcriber", None)
    if raw_transcriber is not None:
        raw = raw_transcriber(text)
        return normalize_ipa(raw) if raw else None
    return transcriber(text)


def _dispatch_ipa(text: str, lang_code: str) -> str | None:
    transcriber = _resolve_transcriber(lang_code)
    if transcriber is None:
        return None
    return _run_transcriber(text, transcriber)


@functools.lru_cache(maxsize=8192)
def _deterministic_ipa_cached(text: str, transcriber: Transcriber) -> str | None:
    return _run_transcriber(text, transcriber)


def has_deterministic_ipa(lang_code: str | None) -> bool:
    """Return ``True`` when a deterministic IPA transcriber is registered for ``lang_code``."""
    if not lang_code or not isinstance(lang_code, str):
        return False
    return _resolve_transcriber(lang_code.strip().lower()) is not None


def deterministic_ipa(text: str | None, lang_code: str | None) -> str | None:
    """Return deterministic normalized ``/.../`` IPA for supported languages."""
    if not text or not isinstance(text, str) or not lang_code or not isinstance(lang_code, str):
        return None
    code = lang_code.strip().lower()
    transcriber = _resolve_transcriber(code)
    if transcriber is None:
        return None
    if len(text) > _MAX_CACHEABLE_INPUT_LEN:
        return _run_transcriber(text, transcriber)
    return _deterministic_ipa_cached(text, transcriber)


@functools.lru_cache(maxsize=8192)
def _deterministic_note_cached(text: str, noter: PronunciationNoter, base_code: str) -> str | None:
    return noter(text, base_code=base_code)


def deterministic_pronunciation_note(
    text: str | None,
    lang_code: str | None,
    *,
    base_code: str = "en",
) -> str | None:
    """Return a concise deterministic pronunciation note localized to ``base_code``."""
    if not text or not isinstance(text, str) or not lang_code or not isinstance(lang_code, str):
        return None
    code = lang_code.strip().lower()
    noter = _resolve_noter(code)
    if noter is None:
        return None
    base = normalize_base_code(base_code)
    if len(text) > _MAX_CACHEABLE_INPUT_LEN:
        return noter(text, base_code=base)
    return _deterministic_note_cached(text, noter, base)


def resolve_surface_ipa(
    raw_ipa: str | None,
    *,
    term: str,
    target_code: str,
    allow_fallback: bool = True,
) -> str | None:
    """Normalize ``raw_ipa`` and optionally fall back to deterministic surface IPA."""
    normalized = normalize_ipa(raw_ipa if isinstance(raw_ipa, str) else None)
    if normalized:
        return normalized
    if allow_fallback:
        return deterministic_ipa(term, target_code)
    return None


__all__ = [
    "_VALID_IPA_RE",
    "_is_valid_ipa_char",
    "arabic_has_tashkeel",
    "arabic_pronunciation_note",
    "arabic_strip_tashkeel",
    "arabic_to_ipa",
    "arabic_transliterate",
    "deterministic_ipa",
    "deterministic_pronunciation_note",
    "english_pronunciation_note",
    "english_to_ipa",
    "french_pronunciation_note",
    "french_to_ipa",
    "german_pronunciation_note",
    "german_to_ipa",
    "has_deterministic_ipa",
    "italian_pronunciation_note",
    "italian_to_ipa",
    "korean_has_hangul",
    "korean_reading_aid",
    "korean_romanize",
    "normalize_ipa",
    "portuguese_pronunciation_note",
    "portuguese_to_ipa",
    "resolve_surface_ipa",
    "russian_pronunciation_note",
    "russian_to_ipa",
    "spanish_pronunciation_note",
    "spanish_to_ipa",
]

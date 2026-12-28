"""Shared grapheme-to-phoneme (G2P) primitives for deterministic IPA transcribers."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from typing import Any, cast

from .ipa import normalize_ipa

Transcriber = Callable[[str | None], str | None]


def extract_phrase_words(
    text: str | None,
    *,
    non_script_re: re.Pattern[str],
    word_re: re.Pattern[str],
) -> list[str] | None:
    """Validate, NFC-normalize, reject foreign scripts, and extract lowercase words."""
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or non_script_re.search(normalized):
        return None
    words = word_re.findall(normalized.lower())
    return words or None


def transcribe_phrase(
    text: str | None,
    *,
    non_script_re: re.Pattern[str],
    word_re: re.Pattern[str],
    transcribe_word: Callable[[str], str] | None = None,
    transcribe_words: Callable[[list[str]], list[str] | None] | None = None,
) -> str | None:
    """Transcribe a phrase into raw ``/.../`` IPA using shared normalization."""
    words = extract_phrase_words(text, non_script_re=non_script_re, word_re=word_re)
    if words is None:
        return None
    if transcribe_words is not None:
        transcribed = transcribe_words(words)
    elif transcribe_word is not None:
        transcribed = [t for w in words if (t := transcribe_word(w))]
    else:
        return None
    return f"/{' '.join(transcribed)}/" if transcribed else None


def make_ipa_transcriber(
    raw_fn: Transcriber,
    *,
    name: str,
    doc: str,
) -> Transcriber:
    """Wrap a raw IPA transcriber with ``normalize_ipa`` and attach raw metadata."""

    def _transcribe(text: str | None) -> str | None:
        raw = raw_fn(text)
        return normalize_ipa(raw) if raw else None

    _transcribe.__name__ = name
    _transcribe.__qualname__ = name
    _transcribe.__doc__ = doc
    _transcribe.__module__ = raw_fn.__module__
    cast(Any, _transcribe)._raw_transcriber = raw_fn
    return _transcribe


def syllabify_maximal_onset[T](
    tokens: list[T],
    nuclei: list[tuple[int, int]],
    split_cluster: Callable[[list[T], int, int], int] | None = None,
) -> list[list[T]]:
    """Split ``tokens`` into syllables using the Maximal Onset Principle.

    Between consecutive vowel nuclei ``(_, end1)`` and ``(start2, _)``, a single
    intervocalic consonant attaches to the following syllable. Multi-consonant
    clusters delegate to ``split_cluster(cons, end1, start2)`` when provided, or
    split after the first consonant (``end1 + 1``) by default.
    """
    if not nuclei:
        return [tokens] if tokens else []
    boundaries: list[int] = [0]
    for idx in range(len(nuclei) - 1):
        _, end1 = nuclei[idx]
        start2, _ = nuclei[idx + 1]
        cons = tokens[end1:start2]
        if len(cons) <= 1:
            boundaries.append(end1)
        elif split_cluster is not None:
            boundaries.append(split_cluster(cons, end1, start2))
        else:
            boundaries.append(end1 + 1)
    boundaries.append(len(tokens))
    return [tokens[boundaries[k] : boundaries[k + 1]] for k in range(len(boundaries) - 1)]


def match_prefix_table(
    rem: str,
    table: tuple[tuple[str, str], ...],
) -> tuple[str, int] | None:
    """Match the first ``(sequence, ipa)`` entry in ``table`` that prefixes ``rem``."""
    for seq, ipa in table:
        if rem.startswith(seq):
            return ipa, len(seq)
    return None

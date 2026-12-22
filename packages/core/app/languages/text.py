"""Canonical script-aware text utilities for Diglota language profiles."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_HEAD_WORD_SPLIT_RE = re.compile(r"[\s/,(]")
_CONTENT_WORD_SPLIT_RE = re.compile(r"[\s/,(]+")

_SENTENCE_BOUNDARY_RE = re.compile(
    r"(?P<cjk>[。！？]+[」』\"”'’)\]]*)"
    r"|(?P<latin>[.!?…]+[\"”'’)\]]*)(?=\s+|$)"
)

_KANJI_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\u3005]")
_SIMPLE_WORD_CLASS_RE = re.compile(
    r"^\[([^\]]+)\]\+(?:\(\?:\['’\]\[[^\]]+\]\+\)\*)?$"
)


def fold_text(text: str) -> str:
    """Lowercase and strip combining diacritics (``atención`` -> ``atencion``).

    Safe for Latin and Cyrillic scripts; for scripts where NFD decomposes base
    characters semantically (such as Hangul), callers can supply a custom
    ``folder`` on :class:`LanguageProfile`.
    """
    raw = text or ""
    if raw.isascii():
        return raw.lower()
    decomposed = unicodedata.normalize("NFD", raw.lower())
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def slugify_text(text: str, fallback: str = "article", *, max_length: int = 80) -> str:
    """Turn a title into a portable ASCII filename slug.

    Pure non-ASCII titles (for example Japanese or Korean) receive a
    deterministic short SHA-1 suffix so distinct titles never collide on
    ``fallback``.
    """
    raw = (text or "").strip()
    folded = fold_text(raw)
    slug = _SLUG_RE.sub("-", folded).strip("-")
    if slug:
        return slug[:max_length].strip("-") or fallback
    if not raw:
        return fallback
    normalized = unicodedata.normalize("NFKC", raw)
    digest = hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:10]
    base = _SLUG_RE.sub("-", fold_text(fallback)).strip("-") or "article"
    return f"{base}-{digest}"[:max_length].strip("-")


def default_head_word(term: str) -> str:
    """The first word of a possibly multi-word entry."""
    return _HEAD_WORD_SPLIT_RE.split((term or "").strip(), maxsplit=1)[0]


def default_content_word(term: str) -> str:
    """The longest token in a phrase, used as a heuristic content head."""
    raw = (term or "").strip()
    pieces = [p for p in _CONTENT_WORD_SPLIT_RE.split(raw) if p]
    if not pieces:
        return raw
    if len(pieces) == 1:
        return pieces[0]
    return max(pieces, key=len)


def _build_abbrev_re(abbreviations: Sequence[str]) -> re.Pattern[str] | None:
    cleaned = tuple(dict.fromkeys(item.strip() for item in abbreviations if item and item.strip()))
    if not cleaned:
        return None
    joined = "|".join(re.escape(item) for item in cleaned)
    return re.compile(rf"(?:\b[A-Z]\.|(?i:\b(?:{joined})\.))$")


def _split_sentences_impl(text: str, abbrev_re: re.Pattern[str] | None) -> list[str]:
    """Split prose into sentences across both spaced Latin and unspaced CJK scripts."""
    source = (text or "").strip()
    if not source:
        return []

    sentences: list[str] = []
    start = 0
    for match in _SENTENCE_BOUNDARY_RE.finditer(source):
        end = match.end()
        if match.group("latin") is not None and abbrev_re is not None:
            candidate = source[start:end].rstrip()
            if abbrev_re.search(candidate):
                continue
        piece = source[start:end].strip()
        if piece:
            sentences.append(piece)
        start = end
        while start < len(source) and source[start].isspace():
            start += 1

    tail = source[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences


def union_word_patterns(pattern_a: str, pattern_b: str) -> re.Pattern[str]:
    """Build a combined word regex for same-script pairs without splitting accented words."""
    if pattern_a == pattern_b:
        return re.compile(pattern_a)
    match_a = _SIMPLE_WORD_CLASS_RE.fullmatch(pattern_a)
    match_b = _SIMPLE_WORD_CLASS_RE.fullmatch(pattern_b)
    if match_a and match_b:
        chars = match_a.group(1) + match_b.group(1)
        has_apos = "['’]" in pattern_a or "['’]" in pattern_b
        if has_apos:
            return re.compile(rf"[{chars}]+(?:['’][{chars}]+)*")
        return re.compile(rf"[{chars}]+")
    first, second = (pattern_a, pattern_b) if len(pattern_a) >= len(pattern_b) else (pattern_b, pattern_a)
    return re.compile(rf"(?:{first})|(?:{second})")

"""Canonical script-aware text utilities for Diglota language profiles."""

from __future__ import annotations

import hashlib
import re
import textwrap
import unicodedata
from collections.abc import Sequence

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_HEAD_WORD_SPLIT_RE = re.compile(r"[\s/,(]")
_CONTENT_WORD_SPLIT_RE = re.compile(r"[\s/,(]+")

_DEFAULT_SPACED_SENTENCE_END = r"[.!?…؟؛।॥]+[\"”'’)\]]*"
_CJK_SENTENCE_END_GROUP = r"(?P<cjk>[。！？]+[」』\"”'’)\]]*)"
_SENTENCE_BOUNDARY_RE = re.compile(
    rf"{_CJK_SENTENCE_END_GROUP}|(?P<latin>{_DEFAULT_SPACED_SENTENCE_END})(?=\s+|$)"
)

_KANJI_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\u3005]")
_SIMPLE_WORD_CLASS_RE = re.compile(
    r"^\[([^\]]+)\]\+(?:\(\?:\['’\]\[[^\]]+\]\+\)\*)?$"
)
_RUBY_RE = re.compile(r"\{([^{}|\n]+)\|([^{}|\n]+)\}")
_MALFORMED_RUBY_RE = re.compile(r"\{([^{}|\n]+)\|\}|\{\|([^{}|\n]+)\}")
_QUOTE_SPAN_RE = re.compile(
    r'["“][^"”]{8,}["”]|「[^」]{4,}」|『[^』]{4,}』|«[^»]{8,}»'
)
_CJK_SENTENCE_END = ("。", "！", "？", "」", "』")
_PREVIEW_BREAK_CHARS = ("。", "！", "？", "、", "，", "；", " ")
_PRESERVED_COMBINING_MARKS = frozenset({"\u3099", "\u309a"})


def fold_text(text: str) -> str:
    """Lowercase and strip combining diacritics (``atención`` -> ``atencion``).

    Preserves composed Hangul syllables (NFC) and Kana combining voicing marks
    (dakuten ``U+3099`` and handakuten ``U+309A``) while remaining
    accent-insensitive for Latin and Cyrillic scripts.
    """
    raw = text or ""
    if raw.isascii():
        return raw.lower()
    decomposed = unicodedata.normalize("NFD", raw.lower())
    filtered = "".join(
        ch
        for ch in decomposed
        if unicodedata.category(ch) != "Mn" or ch in _PRESERVED_COMBINING_MARKS
    )
    return unicodedata.normalize("NFC", filtered)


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


def _compile_sentence_boundary_re(
    sentence_end_patterns: Sequence[str] = (),
) -> re.Pattern[str]:
    """Compile a sentence-boundary regex incorporating profile-specific ``sentence_end_pattern`` values."""
    extras: list[str] = []
    seen: set[str] = set()
    for raw in sentence_end_patterns:
        pattern = (raw or "").strip()
        if not pattern or pattern in seen or "。" in pattern:
            continue
        seen.add(pattern)
        extras.append(pattern)
    if not extras:
        return _SENTENCE_BOUNDARY_RE
    spaced = "|".join(f"(?:{p})" for p in (_DEFAULT_SPACED_SENTENCE_END, *extras))
    try:
        return re.compile(rf"{_CJK_SENTENCE_END_GROUP}|(?P<latin>{spaced})(?=\s+|$)")
    except re.error:
        return _SENTENCE_BOUNDARY_RE


def _split_sentences_impl(
    text: str,
    abbrev_re: re.Pattern[str] | None,
    sentence_boundary_re: re.Pattern[str] | None = None,
) -> list[str]:
    """Split prose into sentences across spaced (Latin/Arabic/Indic/Cyrillic) and unspaced CJK scripts."""
    source = (text or "").strip()
    if not source:
        return []

    boundary_re = sentence_boundary_re or _SENTENCE_BOUNDARY_RE
    sentences: list[str] = []
    start = 0
    for match in boundary_re.finditer(source):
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


def strip_ruby_markup(text: str | None) -> str:
    """Replace valid ``{base|aid}`` and malformed ``{base|}``/``{|aid}`` spans with plain base text."""
    source = text or ""
    if "{" not in source or "|" not in source:
        return source
    cleaned = _MALFORMED_RUBY_RE.sub(lambda m: (m.group(1) or "").strip(), source)
    return _RUBY_RE.sub(lambda m: m.group(1).strip(), cleaned)


def is_quote_heavy(text: str | None, *, threshold: float = 0.45) -> bool:
    """Return True when quoted speech accounts for at least ``threshold`` of ``text``."""
    source = text or ""
    if not source:
        return False
    quoted = sum(len(m.group(0)) for m in _QUOTE_SPAN_RE.finditer(source))
    return quoted >= len(source) * threshold


def join_sentences(
    sentences: Sequence[str],
    *,
    word_spaced: bool | None = None,
) -> str:
    """Join sentences cleanly for both spaced and unspaced scripts."""
    pieces = [sent.strip() for sent in sentences if sent and sent.strip()]
    if not pieces:
        return ""
    if word_spaced is False:
        return "".join(pieces)
    out: list[str] = []
    for piece in pieces:
        if out and not out[-1].endswith(_CJK_SENTENCE_END):
            out.append(" " + piece)
        else:
            out.append(piece)
    return "".join(out)


def shorten_preview(
    text: str | None,
    *,
    width: int = 320,
    placeholder: str = " ...",
    word_spaced: bool = True,
) -> str:
    """Shorten a lesson preview without collapsing unspaced CJK text to ``...``."""
    collapsed = " ".join((text or "").split())
    if not collapsed or len(collapsed) <= width:
        return collapsed

    if word_spaced:
        shortened = textwrap.shorten(collapsed, width=width, placeholder=placeholder)
        if shortened and shortened.strip() != placeholder.strip():
            return shortened

    budget = max(1, width - len(placeholder))
    head = collapsed[:budget]
    min_cut = budget // 2
    best_cut = -1
    for ch in _PREVIEW_BREAK_CHARS:
        idx = head.rfind(ch)
        if idx >= min_cut:
            cut_pos = idx if ch == " " else idx + 1
            if cut_pos > best_cut:
                best_cut = cut_pos
    prefix = head[:best_cut].rstrip() if best_cut > 0 else head.rstrip()
    if not prefix:
        prefix = collapsed[:budget]
    return f"{prefix}{placeholder}"

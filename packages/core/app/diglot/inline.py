"""Inline Markdown cleaning, ruby annotation extraction, and placeholder helpers."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ..languages import LanguagePair, is_pure_kana, script_predicate

_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.S)
_ITALIC_GLOSS_RE = re.compile(r"\(\*(.+?)\*\)")
_ITALIC_RE = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_RUBY_RE = re.compile(r"\{([^{}|\n]+)\|([^{}|\n]+)\}")
_MALFORMED_RUBY_RE = re.compile(r"\{([^{}|\n]+)\|\}|\{\|([^{}|\n]+)\}")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_SUP_RE = re.compile(r"<sup>(.*?)</sup>", re.S)

# Placeholders are smuggled through word segmentation as single opaque tokens.
_PLACEHOLDER_RE = re.compile("\x00([BGA])(\\d+)\x00")
_BOLD_PLACEHOLDER_RE = re.compile("\x00B\\d+\x00")
_GLOSS_PLACEHOLDER_RE = re.compile("\x00G\\d+\x00")
_RUBY_PLACEHOLDER_RE = re.compile("\x00A\\d+\x00")
_UNIT_SPLIT = re.compile("(\\s+|\x00[BGA]\\d+\x00)")
_HAS_WORD_CHAR_RE = re.compile(r"[^\W_]", re.UNICODE)
_HAN_PUNCT_SPLIT_RE = re.compile(r"([。！？；：、，…]+[」』”\"'’)\]]*)")


def _is_han_overlap_pair(pair: LanguagePair) -> bool:
    return {pair.base.script, pair.target.script} == {"cjk", "kana"}


def _score_reading_aid(aid: str, pair: LanguagePair) -> float:
    """Score a ruby reading aid for Han-overlap pairs (kana -> ja, Latin pinyin -> zh)."""
    if not aid or not _is_han_overlap_pair(pair):
        return 0.0
    if any(is_pure_kana(ch) for ch in aid):
        return 2.5 if pair.target.script == "kana" else -2.5
    if any(script_predicate("latin")(ch) for ch in aid):
        return 2.5 if pair.target.script == "cjk" else -2.5
    return 0.0


def _strip_links(text: str) -> str:
    return _LINK_RE.sub(r"\1", text)


def _clean_gloss(text: str) -> str:
    """Strip whatever a parenthetical gloss was wrapped in."""
    out = text.strip()
    while out and out[-1] in "):;,*":
        out = out[:-1].strip()
    while out and out[0] in "(*":
        out = out[1:].strip()
    return out


def _clean(text: str) -> str:
    return _strip_links(_SUP_RE.sub("", text))


def _extract_annotations(text: str) -> tuple[str, list[dict[str, Any]] | None]:
    """Parse ``{base|aid}`` inline ruby pairs into plain text plus offset annotations."""
    cleaned = _MALFORMED_RUBY_RE.sub(lambda m: (m.group(1) or "").strip(), text)
    if "{" not in cleaned or "|" not in cleaned:
        return cleaned, None
    out_parts: list[str] = []
    annotations: list[dict[str, Any]] = []
    cursor = 0
    plain_len = 0
    for match in _RUBY_RE.finditer(cleaned):
        prefix = cleaned[cursor : match.start()]
        if prefix:
            out_parts.append(prefix)
            plain_len += len(prefix)
        base, aid = match.group(1).strip(), match.group(2).strip()
        if base and aid:
            start = plain_len
            out_parts.append(base)
            plain_len += len(base)
            annotations.append({"base": base, "aid": aid, "start": start, "end": plain_len})
        elif base:
            out_parts.append(base)
            plain_len += len(base)
        cursor = match.end()
    if cursor < len(cleaned):
        out_parts.append(cleaned[cursor:])
    return "".join(out_parts), (annotations or None)


def _shift_annotations(annotations: Sequence[dict[str, Any]], offset: int) -> list[dict[str, Any]]:
    return [
        {
            **ann,
            "start": int(ann.get("start", 0)) + offset,
            "end": int(ann.get("end", 0)) + offset,
        }
        for ann in annotations
    ]


@dataclass
class _ExtractedInline:
    text: str
    bold_spans: list[str]
    gloss_spans: list[str]
    ruby_spans: list[tuple[str, str]]


def _extract_inline_placeholders(raw: str, *, pair: LanguagePair | None = None) -> _ExtractedInline:
    """Replace inline gloss, bold, and ruby markup with opaque placeholders."""
    text = _clean(raw)
    bold_spans: list[str] = []
    gloss_spans: list[str] = []
    ruby_spans: list[tuple[str, str]] = []

    def _take_bold(match: re.Match[str]) -> str:
        bold_spans.append(match.group(1).strip())
        return f"\x00B{len(bold_spans) - 1}\x00"

    def _take_gloss(match: re.Match[str]) -> str:
        raw_inner = match.group(1)
        cleaned = _clean_gloss(raw_inner)
        if (
            pair is not None
            and raw_inner.startswith("*")
            and raw_inner.endswith("*")
            and pair.segmenter.has_target_language(cleaned)
        ):
            return match.group(0)
        gloss_spans.append(cleaned)
        return f"\x00G{len(gloss_spans) - 1}\x00"

    def _take_ruby(match: re.Match[str]) -> str:
        base, aid = match.group(1).strip(), match.group(2).strip()
        if not base:
            return ""
        if not aid:
            return base
        ruby_spans.append((base, aid))
        return f"\x00A{len(ruby_spans) - 1}\x00"

    text = _ITALIC_GLOSS_RE.sub(_take_gloss, text)
    text = _BOLD_RE.sub(_take_bold, text)
    text = _MALFORMED_RUBY_RE.sub(lambda m: (m.group(1) or "").strip(), text)
    text = _RUBY_RE.sub(_take_ruby, text)
    text = _ITALIC_RE.sub(r"\1", text)
    return _ExtractedInline(text=text, bold_spans=bold_spans, gloss_spans=gloss_spans, ruby_spans=ruby_spans)

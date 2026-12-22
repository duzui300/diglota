"""Inline Markdown cleaning, unit splitting, scoring, and span segmentation."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from ..languages import (
    EN_ES_PAIR,
    EN_PROFILE,
    ES_PROFILE,
    DiglotSegmenter,
    LanguagePair,
    fold_text,
    get_pair_or_default,
    script_predicate,
)
from ..languages.pairs import EN_ES_AMBIGUOUS
from .models import Span

_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.S)
_ITALIC_GLOSS_RE = re.compile(r"\(\*(.+?)\*\)")
_ITALIC_RE = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_RUBY_RE = re.compile(r"\{([^{}|\n]+)\|([^{}|\n]+)\}")
_MALFORMED_RUBY_RE = re.compile(r"\{([^{}|\n]+)\|\}|\{\|([^{}|\n]+)\}")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_SUP_RE = re.compile(r"<sup>(.*?)</sup>", re.S)

# Placeholders are smuggled through word segmentation as single opaque tokens.
_PLACEHOLDER_RE = re.compile("\x00([BGA])(\\d+)\x00")
_UNIT_SPLIT = re.compile("(\\s+|\x00[BGA]\\d+\x00)")

# Language identification defaults (delegated to ``app.languages``; EN-ES kept as default).
_ES_WORDS = ES_PROFILE.hmm_words
_EN_WORDS = EN_PROFILE.hmm_words
_AMBIGUOUS = EN_ES_AMBIGUOUS | (_ES_WORDS & _EN_WORDS)
_ACCENTS = set(ES_PROFILE.accent_chars)
_ES_SUFFIXES = ES_PROFILE.hmm_suffixes
_EN_SUFFIXES = EN_PROFILE.hmm_suffixes
_WORD_RE = ES_PROFILE.word_re

_SWITCH_PENALTY = 1.8
_PUNCTUATED_SWITCH = 0.40
_BREAK_CHARS = ".!?;:,…\"”’)]—–。！？；：、"
_MAX_SPAN_EVIDENCE = 3.5
_SWITCH_PUNCT_RE = re.compile(rf"[{re.escape(_BREAK_CHARS)}]\s*$")


def _fold(word: str) -> str:
    """Lowercase and strip accents, for dictionary lookup only."""
    return fold_text(word)


def word_score(word: str, *, pair: LanguagePair | None = None) -> float:
    """Positive leans target language, negative leans base language, zero is undecided."""
    return (pair or EN_ES_PAIR).segmenter.word_score(word)


def segment(
    scores: Sequence[float],
    weights: Sequence[float] | None = None,
    soft_break: Sequence[bool] | None = None,
    *,
    pair: LanguagePair | None = None,
) -> list[int]:
    """Viterbi decode per-token language scores into 0=base / 1=target labels."""
    return (pair or EN_ES_PAIR).segmenter.decode(scores, weights=weights, soft_break=soft_break)


def _has_target_language(text: str, *, pair: LanguagePair = EN_ES_PAIR) -> bool:
    """Return whether ``text`` contains target-language evidence for ``pair``."""
    return pair.segmenter.has_target_language(text)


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


def _soft_breaks(units: Sequence[str]) -> list[bool]:
    """Mark token positions where a language switch is expected to be cheap."""
    flags: list[bool] = []
    previous = ""
    for unit in units:
        flags.append(bool(previous) and bool(_SWITCH_PUNCT_RE.search(previous)))
        if not unit.isspace():
            previous = unit
    return flags


@dataclass
class _ExtractedInline:
    text: str
    bold_spans: list[str]
    gloss_spans: list[str]
    ruby_spans: list[tuple[str, str]]


def _extract_inline_placeholders(raw: str) -> _ExtractedInline:
    """Replace inline gloss, bold, and ruby markup with opaque placeholders."""
    text = _clean(raw)
    bold_spans: list[str] = []
    gloss_spans: list[str] = []
    ruby_spans: list[tuple[str, str]] = []

    def _take_bold(match: re.Match[str]) -> str:
        bold_spans.append(match.group(1).strip())
        return f"\x00B{len(bold_spans) - 1}\x00"

    def _take_gloss(match: re.Match[str]) -> str:
        gloss_spans.append(_clean_gloss(match.group(1)))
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


def _char_script_kind(ch: str, is_target: Callable[[str], bool], is_base: Callable[[str], bool]) -> str:
    in_t, in_b = is_target(ch), is_base(ch)
    if in_t and not in_b:
        return "t"
    if in_b and not in_t:
        return "b"
    return "n"


def _split_script_runs(unit: str, is_target: Callable[[str], bool], is_base: Callable[[str], bool]) -> list[str]:
    """Split a single non-whitespace unit along cross-script transitions."""
    runs: list[str] = []
    buf: list[str] = []
    cur_kind: str | None = None
    for ch in unit:
        kind = _char_script_kind(ch, is_target, is_base)
        if cur_kind is not None and kind != "n" and cur_kind != "n" and kind != cur_kind:
            runs.append("".join(buf))
            buf = [ch]
            cur_kind = kind
        else:
            buf.append(ch)
            if kind != "n":
                cur_kind = kind
    if buf:
        runs.append("".join(buf))
    return runs


def _split_units(text: str, pair: LanguagePair) -> list[str]:
    """Split text into whitespace, placeholder, and script-coherent units."""
    raw_units = [u for u in _UNIT_SPLIT.split(text) if u != ""]
    if pair.base.script == pair.target.script:
        return raw_units

    is_target = script_predicate(pair.target.script)
    is_base = script_predicate(pair.base.script)
    out: list[str] = []
    for unit in raw_units:
        if unit.isspace() or _PLACEHOLDER_RE.fullmatch(unit):
            out.append(unit)
        else:
            out.extend(_split_script_runs(unit, is_target, is_base))
    return out


def _score_text_unit(chunk: str, seg: DiglotSegmenter, token_re: re.Pattern[str] | None) -> tuple[float, float]:
    if token_re is not None:
        words = token_re.findall(chunk)
        if not words:
            return 0.0, 0.0
        return sum(seg.word_score(w) for w in words) / len(words), 1.0
    score = seg.word_score(chunk)
    return (score, 1.0) if score != 0.0 else (0.0, 0.0)


def _score_placeholder(
    kind: str,
    placeholder_idx: int,
    extracted: _ExtractedInline,
    seg: DiglotSegmenter,
    token_re: re.Pattern[str] | None,
) -> tuple[float, float]:
    if kind == "B":
        inner_text, _ = _extract_annotations(extracted.bold_spans[placeholder_idx])
        own = (
            sum(seg.word_score(w) for w in token_re.findall(inner_text))
            if token_re is not None
            else seg.word_score(inner_text)
        )
        return (3.0 if own >= 0 else max(own, -_MAX_SPAN_EVIDENCE)), 1.0
    if kind == "A":
        base_text, _aid = extracted.ruby_spans[placeholder_idx]
        return _score_text_unit(base_text, seg, token_re)
    return 0.0, 1.0


def _score_units(
    units: Sequence[str],
    extracted: _ExtractedInline,
    pair: LanguagePair,
) -> tuple[list[float], list[float], list[tuple[str, int | None]]]:
    """Compute per-unit language scores, weights, and placeholder metadata."""
    seg = pair.segmenter
    token_re = pair.same_script_word_re if pair.base.script == pair.target.script else None
    scores: list[float] = []
    weights: list[float] = []
    meta: list[tuple[str, int | None]] = []

    for unit in units:
        if unit.isspace():
            scores.append(0.0)
            weights.append(0.0)
            meta.append(("ws", None))
            continue
        match = _PLACEHOLDER_RE.fullmatch(unit)
        if match:
            kind, idx = match.group(1), int(match.group(2))
            score, weight = _score_placeholder(kind, idx, extracted, seg, token_re)
            scores.append(score)
            weights.append(weight)
            meta.append((kind, idx))
            continue
        score, weight = _score_text_unit(unit, seg, token_re)
        scores.append(score)
        weights.append(weight)
        meta.append(("txt", None))

    return scores, weights, meta


def _attach_gloss(spans: list[Span], gloss: str, *, pair: LanguagePair) -> bool:
    """Attach an inline gloss to the nearest preceding unglossed target span."""
    host = next((s for s in reversed(spans) if s.lang == pair.target.code), None)
    if host is not None and host.gloss is None:
        host.gloss = gloss
        host.text = host.text.rstrip() + (" " if pair.base.word_spaced else "")
        return True
    spans.append(Span(lang=pair.base.code, text=f"({gloss})"))
    return False


def _append_plain_unit(spans: list[Span], lang: str, unit: str, *, pending_break: bool) -> None:
    if (
        spans
        and spans[-1].lang == lang
        and not spans[-1].target
        and not spans[-1].annotations
        and not pending_break
    ):
        spans[-1].text += unit
    else:
        spans.append(Span(lang=lang, text=unit))


def _assemble_spans(
    units: Sequence[str],
    labels: Sequence[int],
    meta: Sequence[tuple[str, int | None]],
    extracted: _ExtractedInline,
    pair: LanguagePair,
) -> list[Span]:
    """Reassemble decoded units and placeholders into :class:`Span` objects."""
    base_code, target_code = pair.base.code, pair.target.code
    spans: list[Span] = []
    pending_break = False

    for unit, label, (kind, idx) in zip(units, labels, meta, strict=True):
        if kind == "ws":
            if spans:
                spans[-1].text += unit
            continue

        lang = target_code if label == 1 else base_code
        if kind == "B" and idx is not None:
            inner, anns = _extract_annotations(extracted.bold_spans[idx])
            spans.append(Span(lang=lang, text=inner, bold=True, target=lang == target_code, annotations=anns))
            pending_break = False
        elif kind == "A" and idx is not None:
            base_text, aid_text = extracted.ruby_spans[idx]
            ann = [{"base": base_text, "aid": aid_text, "start": 0, "end": len(base_text)}]
            spans.append(Span(lang=lang, text=base_text, annotations=ann))
            pending_break = False
        elif kind == "G" and idx is not None:
            if _attach_gloss(spans, extracted.gloss_spans[idx], pair=pair):
                pending_break = True
        else:
            _append_plain_unit(spans, lang, unit, pending_break=pending_break)
            pending_break = False

    return spans


def parse_spans(raw: str, *, pair: LanguagePair | str | None = None) -> list[Span]:
    """Turn one line of diglot prose into alternating base / target spans."""
    resolved = pair if isinstance(pair, LanguagePair) else get_pair_or_default(pair)
    extracted = _extract_inline_placeholders(raw)
    units = _split_units(extracted.text, resolved)
    scores, weights, meta = _score_units(units, extracted, resolved)
    labels = resolved.segmenter.decode(scores, weights, _soft_breaks(units))
    spans = _assemble_spans(units, labels, meta, extracted, resolved)
    spans = _absorb_plain_glosses(spans, pair=resolved)
    return _tidy(spans)


def _absorb_plain_glosses(spans: list[Span], *, pair: LanguagePair = EN_ES_PAIR) -> list[Span]:
    """Fold ``**phrase** (gloss)`` glosses into the phrase they follow."""
    base_code = pair.base.code
    out: list[Span] = []
    i = 0
    while i < len(spans):
        span = spans[i]
        stripped = span.text.strip()
        if (
            span.lang == base_code
            and stripped.startswith("(")
            and stripped.endswith(")")
            and out
            and out[-1].target
            and out[-1].gloss is None
        ):
            inner = stripped[1:-1].strip()
            if not pair.segmenter.has_target_language(inner):
                out[-1].gloss = inner
                i += 1
                continue
        out.append(span)
        i += 1
    return out


def _can_merge_spans(prev: Span, nxt: Span) -> bool:
    return (
        prev.lang == nxt.lang
        and prev.bold == nxt.bold
        and prev.gloss is None
        and not prev.annotations
        and not nxt.annotations
    )


def _tidy(spans: list[Span]) -> list[Span]:
    """Merge neighbours, move trailing whitespace to the next span, drop empties."""
    merged: list[Span] = []
    for span in spans:
        span.text = _PLACEHOLDER_RE.sub("", span.text)
        if not span.text.strip():
            if merged:
                merged[-1].text += span.text
            continue
        if merged and _can_merge_spans(merged[-1], span):
            merged[-1].text += span.text
            if merged[-1].gloss is None:
                merged[-1].gloss = span.gloss
        else:
            merged.append(span)

    for idx, span in enumerate(merged):
        if idx == 0:
            lstrip_text = span.text.lstrip()
            delta = len(span.text) - len(lstrip_text)
            if delta and span.annotations:
                for ann in span.annotations:
                    ann["start"] = max(0, int(ann.get("start", 0)) - delta)
                    ann["end"] = max(ann["start"], int(ann.get("end", 0)) - delta)
            span.text = lstrip_text
        if not span.annotations:
            span.text = re.sub(r"[ \t]{2,}", " ", span.text)
    return [s for s in merged if s.text.strip() or s.text == " "]

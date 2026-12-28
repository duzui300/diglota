"""Inline Markdown cleaning, unit splitting, scoring, and span segmentation."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence

from ..languages import (
    EN_ES_PAIR,
    EN_PROFILE,
    ES_PROFILE,
    DiglotSegmenter,
    LanguagePair,
    fold_text,
    get_pair_or_default,
    is_pure_kana,
    script_predicate,
)
from ..languages.pairs import EN_ES_AMBIGUOUS
from ..languages.segmenters import HanVocabProvider, HanVocabSet, split_han_unit
from .inline import _BOLD_RE as _BOLD_RE
from .inline import (
    _HAN_PUNCT_SPLIT_RE,
    _HAS_WORD_CHAR_RE,
    _PLACEHOLDER_RE,
    _UNIT_SPLIT,
    _extract_annotations,
    _extract_inline_placeholders,
    _ExtractedInline,
    _is_han_overlap_pair,
    _score_reading_aid,
    _shift_annotations,
)
from .inline import _ITALIC_GLOSS_RE as _ITALIC_GLOSS_RE
from .inline import _ITALIC_RE as _ITALIC_RE
from .inline import _clean as _clean
from .inline import _clean_gloss as _clean_gloss
from .models import Span

_GLOSS_HOST_PRIOR = 2.0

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
_BREAK_CHARS = ".!?;:,…\"”’)]—–。！？；：、，」』"
_MAX_SPAN_EVIDENCE = 3.5
_SWITCH_PUNCT_RE = re.compile(rf"[{re.escape(_BREAK_CHARS)}]\s*$")
_JA_PARTICLE_CHARS = frozenset("はをにへのもやとがで")
_ZH_BOUNDARY_CHARS = frozenset(
    "的了是在和与也都就而被把给让向从到对于着过呢吗吧啊很更最不没会能要这那我你他她它还又再只才们什么为虽经个哪"
)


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


def _placeholder_kind(unit: str) -> str:
    match = _PLACEHOLDER_RE.fullmatch(unit)
    return match.group(1) if match else ""


def _is_inline_end(unit: str, han_overlap: bool) -> bool:
    kind = _placeholder_kind(unit)
    return kind in ("B", "G") or (han_overlap and kind == "A")


def _soft_breaks(units: Sequence[str], *, han_overlap: bool = False) -> list[bool]:
    """Mark token positions where a language switch is expected to be cheap."""
    flags: list[bool] = []
    previous = ""
    for unit in units:
        kind = _placeholder_kind(unit)
        is_bound = kind == "B" or (han_overlap and kind == "A")
        is_soft = is_bound or (
            bool(previous) and (bool(_SWITCH_PUNCT_RE.search(previous)) or _is_inline_end(previous, han_overlap))
        )
        flags.append(is_soft)
        if not unit.isspace():
            previous = unit
    return flags


def _target_enters(units: Sequence[str], *, han_overlap: bool = False) -> list[bool]:
    return [(k := _placeholder_kind(u)) == "B" or (han_overlap and k == "A") for u in units]


def _base_returns(units: Sequence[str], *, han_overlap: bool = False) -> list[bool]:
    """Mark positions immediately after bold/gloss (and Han-overlap ruby) placeholders."""
    flags: list[bool] = []
    previous = ""
    for unit in units:
        flags.append(bool(previous) and _is_inline_end(previous, han_overlap))
        if not unit.isspace():
            previous = unit
    return flags


def _merge_kanji_okurigana(parts: list[str], is_cjk: Callable[[str], bool]) -> list[str]:
    """Preserve Japanese kanji-stem + okurigana boundaries when splitting Han-overlap runs."""
    out: list[str] = []
    i = 0
    while i < len(parts):
        cur = parts[i]
        nxt = parts[i + 1] if i + 1 < len(parts) else ""
        if cur and nxt and all(is_cjk(ch) for ch in cur) and "\u3040" <= nxt[0] <= "\u309f" and nxt[0] not in _JA_PARTICLE_CHARS:
            zh_idx = max((j for j, ch in enumerate(cur[:-1]) if ch in _ZH_BOUNDARY_CHARS), default=-1)
            if zh_idx >= 0:
                cut = max(zh_idx + 1, len(cur) - 2)
                out.extend((cur[:cut], cur[cut:] + nxt))
                i += 2
                continue
            if len(cur) <= 2:
                out.append(cur + nxt)
                i += 2
                continue
        out.append(cur)
        i += 1
    return out


def _split_han_overlap_runs(unit: str, *, vocab: HanVocabSet | HanVocabProvider | None = None) -> list[str]:
    """Split unspaced Han-overlap prose at punctuation, kana transitions, and Han lexicons."""
    is_cjk = script_predicate("cjk")
    raw_parts = _HAN_PUNCT_SPLIT_RE.split(unit)
    runs: list[str] = []
    for i in range(0, len(raw_parts), 2):
        if chunk := raw_parts[i] + (raw_parts[i + 1] if i + 1 < len(raw_parts) else ""):
            merged = _merge_kanji_okurigana(_split_script_runs(chunk, is_pure_kana, is_cjk), is_cjk)
            runs.extend(p for m in merged for p in split_han_unit(m, vocab=vocab))
    return runs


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

    han_overlap = _is_han_overlap_pair(pair)
    is_target = script_predicate(pair.target.script)
    is_base = script_predicate(pair.base.script)
    out: list[str] = []
    for unit in raw_units:
        if unit.isspace() or _PLACEHOLDER_RE.fullmatch(unit):
            out.append(unit)
        elif han_overlap:
            out.extend(_split_han_overlap_runs(unit, vocab=getattr(pair.segmenter, "vocab_provider", None)))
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
    pair: LanguagePair,
    token_re: re.Pattern[str] | None,
) -> tuple[float, float]:
    seg = pair.segmenter
    han_overlap = _is_han_overlap_pair(pair)
    if kind == "B":
        inner_text, anns = _extract_annotations(extracted.bold_spans[placeholder_idx])
        if han_overlap and anns:
            aid_total = sum(_score_reading_aid(str(a.get("aid", "")), pair) for a in anns)
            if aid_total > 0:
                return 3.0, 1.0
            if aid_total < 0:
                return max(aid_total, -_MAX_SPAN_EVIDENCE), 1.0
        own = (
            sum(seg.word_score(w) for w in token_re.findall(inner_text))
            if token_re is not None
            else seg.word_score(inner_text)
        )
        min_bold = -0.5 if han_overlap else 0.0
        return (3.0 if own >= min_bold else max(own, -_MAX_SPAN_EVIDENCE)), 1.0
    if kind == "A":
        base_text, aid = extracted.ruby_spans[placeholder_idx]
        aid_score = _score_reading_aid(aid, pair)
        if aid_score != 0.0:
            return aid_score, 1.0
        return _score_text_unit(base_text, seg, token_re)
    return 0.0, 0.0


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
    prev_non_ws: int | None = None

    for unit in units:
        if unit.isspace():
            scores.append(0.0)
            weights.append(0.0)
            meta.append(("ws", None))
            continue
        match = _PLACEHOLDER_RE.fullmatch(unit)
        if match:
            kind, idx = match.group(1), int(match.group(2))
            if kind == "G" and prev_non_ws is not None:
                gloss_text = extracted.gloss_spans[idx]
                prev_kind = meta[prev_non_ws][0]
                min_host = -0.5 if _is_han_overlap_pair(pair) else 0.0
                if (
                    ")" not in gloss_text
                    and "**" not in gloss_text
                    and scores[prev_non_ws] >= min_host
                    and (
                        (prev_kind == "txt" and _HAS_WORD_CHAR_RE.search(units[prev_non_ws]))
                        or prev_kind == "A"
                    )
                ):
                    scores[prev_non_ws] = max(scores[prev_non_ws], 0.0) + _GLOSS_HOST_PRIOR
                    weights[prev_non_ws] = 1.0
            score, weight = _score_placeholder(kind, idx, extracted, pair, token_re)
            scores.append(score)
            weights.append(weight)
            meta.append((kind, idx))
            prev_non_ws = len(scores) - 1
            continue
        score, weight = _score_text_unit(unit, seg, token_re)
        scores.append(score)
        weights.append(weight)
        meta.append(("txt", None))
        prev_non_ws = len(scores) - 1

    return scores, weights, meta


def _attach_gloss(spans: list[Span], gloss: str, *, pair: LanguagePair) -> bool:
    """Attach an inline gloss to the immediately preceding unglossed target span."""
    host = next((c for c in reversed(spans) if c.text.strip()), None)
    if host is not None and host.lang == pair.target.code and host.gloss is None and _HAS_WORD_CHAR_RE.search(host.text):
        host.gloss = gloss
        host.text = host.text.rstrip() + (" " if pair.base.word_spaced else "")
        return True
    spans.append(Span(lang=pair.base.code, text=f"({gloss})"))
    return False


def _can_extend_plain(spans: list[Span], lang: str, pending_break: bool) -> bool:
    return bool(
        spans and spans[-1].lang == lang and not spans[-1].target and not spans[-1].bold
        and spans[-1].gloss is None and not pending_break
    )


def _append_plain_unit(spans: list[Span], lang: str, unit: str, *, pending_break: bool) -> None:
    if _can_extend_plain(spans, lang, pending_break):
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
            if _can_extend_plain(spans, lang, pending_break):
                offset = len(spans[-1].text)
                spans[-1].text += base_text
                ann_entry = {"base": base_text, "aid": aid_text, "start": offset, "end": offset + len(base_text)}
                spans[-1].annotations = [*(spans[-1].annotations or []), ann_entry]
            else:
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
    extracted = _extract_inline_placeholders(raw, pair=resolved)
    units = _split_units(extracted.text, resolved)
    scores, weights, meta = _score_units(units, extracted, resolved)
    han_overlap = _is_han_overlap_pair(resolved)
    labels = resolved.segmenter.decode(
        scores, weights, _soft_breaks(units, han_overlap=han_overlap),
        base_return=_base_returns(units, han_overlap=han_overlap),
        target_enter=_target_enters(units, han_overlap=True) if han_overlap else None,
    )
    spans = _assemble_spans(units, labels, meta, extracted, resolved)
    return _tidy(_absorb_plain_glosses(spans, pair=resolved))


def _absorb_plain_glosses(spans: list[Span], *, pair: LanguagePair = EN_ES_PAIR) -> list[Span]:
    """Fold ``**phrase** (gloss)`` glosses into the phrase they follow."""
    base_code = pair.base.code
    out: list[Span] = []
    for span in spans:
        stripped = span.text.strip()
        if (
            span.lang == base_code and stripped.startswith("(") and stripped.endswith(")")
            and out and out[-1].target and out[-1].gloss is None
        ):
            inner = stripped[1:-1].strip()
            if not pair.segmenter.has_target_language(inner):
                out[-1].gloss = inner
                continue
        out.append(span)
    return out


def _can_merge_spans(prev: Span, nxt: Span) -> bool:
    return prev.lang == nxt.lang and prev.bold == nxt.bold and prev.target == nxt.target and prev.gloss is None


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
            offset = len(merged[-1].text)
            merged[-1].text += span.text
            if span.annotations:
                shifted = _shift_annotations(span.annotations, offset)
                if merged[-1].annotations is None:
                    merged[-1].annotations = shifted
                else:
                    merged[-1].annotations.extend(shifted)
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

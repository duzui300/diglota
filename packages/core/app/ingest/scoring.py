"""Text measurement, spread heuristics, and weave attempt scoring."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from ..diglot import parse_spans
from ..languages import DEFAULT_PAIR, LanguagePair, is_quote_heavy, strip_ruby_markup
from ..levels import Weave
from .chunking import _redistribute, _split_paragraphs
from .models import (
    _INLINE_GLOSS_RE,
    MIN_LENGTH_RATIO,
    MIN_PARAGRAPH_WORDS,
    _count_units,
)


def _paragraph_counts(text: str, *, pair: LanguagePair | None = None) -> tuple[int, int]:
    """Return ``(target_units, total_units)`` from a single ``parse_spans`` pass."""
    if not text.strip():
        return 0, 0
    resolved = pair or DEFAULT_PAIR
    target_code = resolved.target.code
    target_n = base_n = 0
    for span in parse_spans(" ".join(text.split()), pair=resolved):
        if span.lang == target_code:
            target_n += resolved.target.count_units(span.text)
        else:
            base_n += resolved.base.count_units(span.text)
    return target_n, target_n + base_n


def _ratio_from_counts(counts: Sequence[tuple[int, int]]) -> float:
    """Aggregate target-language share from per-paragraph ``(target_units, total_units)``."""
    target_n = sum(target_units for target_units, _ in counts)
    total = sum(total_units for _, total_units in counts)
    return target_n / total if total else 0.0


def _ratio_of(text: str, *, pair: LanguagePair | None = None) -> float:
    """Share of words the segmenter reads as target language, for one passage."""
    target_n, total = _paragraph_counts(text, pair=pair)
    return target_n / total if total else 0.0


def _measure(text: str, *, pair: LanguagePair | None = None) -> float:
    """Share of words the segmenter reads as target language."""
    return _ratio_of(text, pair=pair)


def _prose_word_count(text: str, *, pair: LanguagePair | None = None) -> int:
    """Unit count excluding inline parenthesized glosses ``(*...*)`` and ruby aids."""
    stripped = strip_ruby_markup(_INLINE_GLOSS_RE.sub("", text or ""))
    return _count_units(stripped, pair=pair)


def _is_quote_heavy(text: str) -> bool:
    """True when half or more of a paragraph is direct quoted speech."""
    return is_quote_heavy(text)


def _sentence_count(text: str, *, pair: LanguagePair | None = None) -> int:
    return len((pair or DEFAULT_PAIR).split_sentences(text or ""))


def _spread(
    paragraphs: list[str],
    *,
    floor: int = MIN_PARAGRAPH_WORDS,
    pair: LanguagePair | None = None,
    sentence_mode: bool = False,
) -> float:
    """The gap between the least and most target-language paragraph."""
    eligible: list[str] = []
    for p in paragraphs:
        words = _prose_word_count(p, pair=pair)
        if words < floor:
            continue
        if sentence_mode and (_sentence_count(p, pair=pair) < 2 or _is_quote_heavy(p)):
            continue
        eligible.append(p)
    ratios = [_ratio_of(p, pair=pair) for p in eligible]
    if len(ratios) < 2:
        return 0.0
    return max(ratios) - min(ratios)


def _spread_from_counts(
    paragraphs: Sequence[str],
    counts: Sequence[tuple[int, int]],
    *,
    floor: int = MIN_PARAGRAPH_WORDS,
    pair: LanguagePair | None = None,
    sentence_mode: bool = False,
) -> float:
    """The gap between the least and most target-language paragraph, reusing precomputed counts."""
    ratios: list[float] = []
    for p, (target_n, total) in zip(paragraphs, counts, strict=True):
        words = _prose_word_count(p, pair=pair)
        if words < floor:
            continue
        if sentence_mode and (_sentence_count(p, pair=pair) < 2 or _is_quote_heavy(p)):
            continue
        ratios.append(target_n / total if total else 0.0)
    if len(ratios) < 2:
        return 0.0
    return max(ratios) - min(ratios)


@dataclass(frozen=True)
class _AttemptMetrics:
    ratio: float
    spread: float
    output_words: int
    kept: float
    paragraph_counts: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class _AttemptEvaluation:
    paragraphs: list[str]
    ratio: float
    spread: float
    score: tuple[int, int, float, float]
    accepted: bool
    next_ask: float
    feedback: str | None
    notes: list[str]
    paragraph_counts: list[tuple[int, int]] = field(default_factory=list)


def _measure_attempt_metrics(
    paragraphs: list[str],
    *,
    source_words: int,
    grain: Weave,
    resolved: LanguagePair,
) -> _AttemptMetrics:
    """Compute target-language ratio, paragraph spread, and length retention."""
    paragraph_counts = [_paragraph_counts(p, pair=resolved) for p in paragraphs]
    ratio = _ratio_from_counts(paragraph_counts)
    sentence_mode = not grain.mixes_within_a_sentence
    spread = _spread_from_counts(
        paragraphs,
        paragraph_counts,
        floor=(55 if sentence_mode else MIN_PARAGRAPH_WORDS),
        pair=resolved,
        sentence_mode=sentence_mode,
    )
    blob = "\n\n".join(paragraphs)
    output_words = _prose_word_count(blob, pair=resolved)
    kept = output_words / source_words if source_words else 1.0
    return _AttemptMetrics(
        ratio=ratio,
        spread=spread,
        output_words=output_words,
        kept=kept,
        paragraph_counts=paragraph_counts,
    )


def _score_attempt(
    *,
    paragraphs: list[str],
    wanted: list[str],
    metrics: _AttemptMetrics,
    target: float,
    spread_limit: float,
) -> tuple[int, int, float, float]:
    """Rank weave attempts: non-truncated first, exact paragraph count, closest ratio, lowest spread."""
    truncated = metrics.kept < MIN_LENGTH_RATIO
    return (
        0 if truncated else 1,
        1 if len(paragraphs) == len(wanted) else 0,
        -abs(metrics.ratio - target),
        -max(0.0, metrics.spread - spread_limit),
    )


def _format_retry_feedback(
    *,
    attempt: int,
    metrics: _AttemptMetrics,
    source_words: int,
    target: float,
    ask: float,
    truncated: bool,
    amount_off: bool,
    lumpy: bool,
    resolved: LanguagePair,
) -> tuple[float, str, list[str]]:
    """Build retry prompt feedback, adjusted target ask, and diagnostic notes."""
    target_name = resolved.target.name
    next_ask = ask
    problems: list[str] = []
    notes: list[str] = []

    if truncated:
        problems.append(
            f"You returned {metrics.output_words} words for a passage of {source_words}. "
            "Every sentence must be present and complete -- translate phrases within the "
            "sentences, but do not shorten, summarise or drop any of them."
        )
        notes.append(f"attempt {attempt}: kept only {metrics.kept:.0%} of the words, retrying")
    if amount_off:
        error = metrics.ratio - ask
        next_ask = round(min(0.85, max(0.06, ask - error)), 3)
        direction = "less" if error > 0 else "more"
        problems.append(
            f"It came out {metrics.ratio:.0%} {target_name} and the target is {target:.0%}. "
            f"Use noticeably {direction} {target_name} this time -- aim for about {next_ask:.0%}."
        )
    if lumpy:
        problems.append(
            f"The {target_name} is unevenly spread -- some paragraphs are {metrics.spread:.0%} apart in how "
            "much they carry. Keep the amount the same but distribute it evenly: a phrase in "
            f"most sentences, rather than a run of untouched {resolved.base.name} then a whole {target_name} paragraph."
        )
    if not truncated:
        notes.append(
            f"attempt {attempt}: {metrics.ratio:.0%} {target_name}"
            + (f", {metrics.spread:.0%} spread" if lumpy else "")
            + (f", retrying at {next_ask:.0%}" if amount_off else ", retrying")
        )
    return next_ask, " ".join(problems), notes


def _evaluate_weave_attempt(
    raw_text: str,
    *,
    attempt: int,
    wanted: list[str],
    source_words: int,
    target: float,
    ask: float,
    tolerance: float,
    spread_limit: float,
    grain: Weave,
    resolved: LanguagePair,
) -> _AttemptEvaluation | None:
    paragraphs = _split_paragraphs(raw_text)
    if not paragraphs:
        return None

    notes: list[str] = []
    if len(paragraphs) < len(wanted) and len(wanted) > 1:
        repaired = _redistribute(paragraphs, wanted, pair=resolved)
        notes.append(
            f"attempt {attempt}: {len(paragraphs)} paragraphs for {len(wanted)} input "
            f"paragraphs, redistributed to {len(repaired)}"
        )
        paragraphs = repaired

    metrics = _measure_attempt_metrics(
        paragraphs, source_words=source_words, grain=grain, resolved=resolved
    )
    score = _score_attempt(
        paragraphs=paragraphs, wanted=wanted, metrics=metrics, target=target, spread_limit=spread_limit
    )

    if len(paragraphs) != len(wanted):
        notes.append(f"attempt {attempt}: {len(paragraphs)} paragraphs for {len(wanted)} input paragraphs")

    truncated = metrics.kept < MIN_LENGTH_RATIO
    amount_off = abs(metrics.ratio - target) > tolerance
    lumpy = metrics.spread > spread_limit

    if not truncated and not amount_off and not lumpy:
        return _AttemptEvaluation(
            paragraphs=paragraphs, ratio=metrics.ratio, spread=metrics.spread, score=score,
            accepted=True, next_ask=ask, feedback=None, notes=notes,
            paragraph_counts=metrics.paragraph_counts,
        )

    next_ask, feedback, retry_notes = _format_retry_feedback(
        attempt=attempt,
        metrics=metrics,
        source_words=source_words,
        target=target,
        ask=ask,
        truncated=truncated,
        amount_off=amount_off,
        lumpy=lumpy,
        resolved=resolved,
    )
    notes.extend(retry_notes)
    return _AttemptEvaluation(
        paragraphs=paragraphs, ratio=metrics.ratio, spread=metrics.spread, score=score,
        accepted=False, next_ask=next_ask, feedback=feedback, notes=notes,
        paragraph_counts=metrics.paragraph_counts,
    )

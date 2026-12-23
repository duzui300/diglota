"""Chunk measurement, paragraph redistribution, chunking, and LLM weaving loop."""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from ..diglot import parse_spans
from ..errors import OperationCancelled
from ..languages import DEFAULT_PAIR, LanguagePair
from ..levels import Level, Weave, resolve_level, resolve_weave, tolerance_for
from ..llm import LLMError, _strip_thinking
from ..tutor import Tutor
from .compat import call_compat
from .models import (
    _INLINE_GLOSS_RE,
    CHUNK_WORDS,
    MIN_LENGTH_RATIO,
    MIN_PARAGRAPH_WORDS,
    PARAGRAPH_MARK,
    SENTENCE_SPREAD_LIMIT,
    SPREAD_LIMIT,
    TARGET_RATIO,
    ImportError_,
    WovenChunk,
    _count_units,
    _join_sentences,
    _UsageCounter,
    log,
)
from .prompts import _weave_prompt

_QUOTE_SPAN_RE = re.compile(r'["“][^"”]{8,}["”]')


def _ratio_of(text: str, *, pair: LanguagePair | None = None) -> float:
    """Share of words the segmenter reads as target language, for one passage."""
    if not text.strip():
        return 0.0
    resolved = pair or DEFAULT_PAIR
    target_code = resolved.target.code
    target_n = base_n = 0
    for span in parse_spans(" ".join(text.split()), pair=resolved):
        if span.lang == target_code:
            target_n += resolved.target.count_units(span.text)
        else:
            base_n += resolved.base.count_units(span.text)
    total = target_n + base_n
    return target_n / total if total else 0.0


def _measure(text: str, *, pair: LanguagePair | None = None) -> float:
    """Share of words the segmenter reads as target language."""
    return _ratio_of(text, pair=pair)


def _prose_word_count(text: str, *, pair: LanguagePair | None = None) -> int:
    """Unit count excluding inline parenthesized glosses ``(*...*)``."""
    stripped = _INLINE_GLOSS_RE.sub("", text or "")
    return _count_units(stripped, pair=pair)


def _is_quote_heavy(text: str) -> bool:
    """True when half or more of a paragraph is direct quoted speech (left in English by rule)."""
    if not text:
        return False
    quoted = sum(len(m.group(0)) for m in _QUOTE_SPAN_RE.finditer(text))
    return quoted >= len(text) * 0.45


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
        words = _count_units(p, pair=pair)
        if words < floor:
            continue
        if sentence_mode and (_sentence_count(p, pair=pair) < 2 or _is_quote_heavy(p)):
            continue
        eligible.append(p)
    ratios = [_ratio_of(p, pair=pair) for p in eligible]
    if len(ratios) < 2:
        return 0.0
    return max(ratios) - min(ratios)


def _redistribute(
    paragraphs: list[str],
    wanted: list[str],
    *,
    pair: LanguagePair | None = None,
) -> list[str]:
    """Re-split a merged weave back into the source's paragraph structure."""
    resolved = pair or DEFAULT_PAIR
    text = _join_sentences([p.strip() for p in paragraphs if p.strip()])
    sentences = resolved.split_sentences(text)
    if len(sentences) < len(wanted):
        return paragraphs

    weights = [max(_count_units(w, pair=pair), 1) for w in wanted]
    total = sum(weights)
    out: list[str] = []
    index = 0
    for position, weight in enumerate(weights):
        remaining_paragraphs = len(weights) - position - 1
        if remaining_paragraphs == 0:
            take = len(sentences) - index
        else:
            share = weight / total
            take = max(1, round(len(sentences) * share))
            take = min(take, len(sentences) - index - remaining_paragraphs)
        if take <= 0:
            continue
        out.append(_join_sentences(sentences[index : index + take]))
        index += take
    return out if len(out) == len(wanted) else paragraphs


def _split_paragraphs(text: str) -> list[str]:
    text = _strip_thinking(text or "")
    text = re.sub(r"^\s*```[a-z]*\s*$", "", text, flags=re.M).strip()
    if text.startswith("{") and text.endswith("}"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict) and isinstance(parsed.get("paragraphs"), list):
                items = [re.sub(r"\s+", " ", str(p)).strip() for p in parsed["paragraphs"] if str(p).strip()]
                if items:
                    return items
        except json.JSONDecodeError:
            pass
    if PARAGRAPH_MARK in text:
        parts = [p.strip() for p in text.split(PARAGRAPH_MARK)]
    else:
        parts = [p.strip() for p in re.split(r"\n\s*\n", text)]
    return [re.sub(r"\s+", " ", p) for p in parts if p.strip()]


def _chunk_paragraphs(
    paragraphs: list[str],
    max_words: int = CHUNK_WORDS,
    *,
    pair: LanguagePair | None = None,
) -> list[list[str]]:
    chunks: list[list[str]] = []
    current: list[str] = []
    count = 0
    for paragraph in paragraphs:
        words = _count_units(paragraph, pair=pair)
        if current and count + words > max_words:
            chunks.append(current)
            current, count = [], 0
        current.append(paragraph)
        count += words
    if current:
        chunks.append(current)
    return chunks


def _chunk_pieces(
    pieces: list[tuple[str, str]],
    max_words: int = CHUNK_WORDS,
    *,
    pair: LanguagePair | None = None,
) -> tuple[list[list[str]], list[tuple[str, Any]]]:
    """Split an ordered block list into weavable groups, plus a layout to reassemble."""
    groups: list[list[str]] = []
    layout: list[tuple[str, Any]] = []
    current: list[str] = []
    words = 0

    def close_group() -> None:
        nonlocal current, words
        if current:
            groups.append(current)
            layout.append(("g", len(groups) - 1))
            current, words = [], 0

    for kind, text in pieces:
        if kind == "h":
            close_group()
            layout.append(("h", text))
            continue
        size = _count_units(text, pair=pair)
        if current and words + size > max_words:
            close_group()
        current.append(text)
        words += size
    close_group()
    return groups, layout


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

    blob = "\n\n".join(paragraphs)
    ratio = _measure(blob, pair=resolved)
    sentence_mode = not grain.mixes_within_a_sentence
    spread = _spread(
        paragraphs,
        floor=(55 if sentence_mode else MIN_PARAGRAPH_WORDS),
        pair=resolved,
        sentence_mode=sentence_mode,
    )
    output_words = _prose_word_count(blob, pair=resolved)
    kept = output_words / source_words if source_words else 1.0

    truncated = kept < MIN_LENGTH_RATIO
    amount_off = abs(ratio - target) > tolerance
    lumpy = spread > spread_limit

    score = (
        0 if truncated else 1,
        1 if len(paragraphs) == len(wanted) else 0,
        -abs(ratio - target),
        -max(0.0, spread - spread_limit),
    )

    if len(paragraphs) != len(wanted):
        notes.append(f"attempt {attempt}: {len(paragraphs)} paragraphs for {len(wanted)} input paragraphs")

    if not truncated and not amount_off and not lumpy:
        return _AttemptEvaluation(
            paragraphs=paragraphs, ratio=ratio, spread=spread, score=score,
            accepted=True, next_ask=ask, feedback=None, notes=notes,
        )

    target_name = resolved.target.name
    next_ask = ask
    problems: list[str] = []
    if truncated:
        problems.append(
            f"You returned {output_words} words for a passage of {source_words}. "
            "Every sentence must be present and complete -- translate phrases within the "
            "sentences, but do not shorten, summarise or drop any of them."
        )
        notes.append(f"attempt {attempt}: kept only {kept:.0%} of the words, retrying")
    if amount_off:
        error = ratio - ask
        next_ask = round(min(0.85, max(0.06, ask - error)), 3)
        direction = "less" if error > 0 else "more"
        problems.append(
            f"It came out {ratio:.0%} {target_name} and the target is {target:.0%}. "
            f"Use noticeably {direction} {target_name} this time -- aim for about {next_ask:.0%}."
        )
    if lumpy:
        problems.append(
            f"The {target_name} is unevenly spread -- some paragraphs are {spread:.0%} apart in how "
            "much they carry. Keep the amount the same but distribute it evenly: a phrase in "
            f"most sentences, rather than a run of untouched {resolved.base.name} then a whole {target_name} paragraph."
        )
    if not truncated:
        notes.append(
            f"attempt {attempt}: {ratio:.0%} {target_name}"
            + (f", {spread:.0%} spread" if lumpy else "")
            + (f", retrying at {next_ask:.0%}" if amount_off else ", retrying")
        )
    return _AttemptEvaluation(
        paragraphs=paragraphs, ratio=ratio, spread=spread, score=score,
        accepted=False, next_ask=next_ask, feedback=" ".join(problems), notes=notes,
    )


_SALVAGE_MAX_WORKERS = 4


@contextmanager
def _acquire_llm_slot(
    semaphore: threading.Semaphore | None,
    *,
    cancel_check: Callable[[], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Iterator[None]:
    """Acquire a shared LLM concurrency slot around a leaf completion call."""
    if semaphore is None:
        yield
        return
    while True:
        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelled("cancelled")
        if cancel_check is not None:
            cancel_check()
        if semaphore.acquire(timeout=0.05):
            break
    try:
        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelled("cancelled")
        if cancel_check is not None:
            cancel_check()
        yield
    finally:
        semaphore.release()


def _check_salvage_cancelled(
    progress: Any,
    cancel_event: threading.Event | None,
    local_abort: threading.Event | None = None,
) -> None:
    if local_abort is not None and local_abort.is_set():
        raise OperationCancelled("cancelled")
    if cancel_event is not None and cancel_event.is_set():
        raise OperationCancelled("cancelled")
    if progress is not None:
        progress.check()


def _record_salvage_piece_result(
    zero_idx: int,
    piece: str,
    woven_piece: str | None,
    llm_err: LLMError | None,
    *,
    total_pieces: int,
    chunk_label: str,
    salvaged: list[str],
    piece_notes: dict[int, str],
    piece_errors: int,
    result: WovenChunk,
) -> int:
    if llm_err is None:
        salvaged[zero_idx] = woven_piece if woven_piece is not None else piece
        return piece_errors

    piece_errors += 1
    piece_notes[zero_idx] = f"piece {zero_idx + 1} failed: {llm_err}"
    log.warning(
        "weave %s piece %d/%d failed: %s",
        chunk_label or "chunk", zero_idx + 1, total_pieces, llm_err,
    )
    if getattr(llm_err, "fatal", False) or piece_errors >= 2:
        for note_idx in sorted(piece_notes):
            result.notes.append(piece_notes[note_idx])
        raise ImportError_(
            f"weave model failed: {llm_err}",
            status_code=getattr(llm_err, "status_code", None),
            retryable=not getattr(llm_err, "fatal", False),
        ) from None
    salvaged[zero_idx] = piece
    return piece_errors


def _run_salvage_parallel(
    pieces: list[str],
    *,
    run_piece: Callable[[str, threading.Event | None], tuple[str | None, LLMError | None]],
    progress: Any,
    cancel_event: threading.Event | None,
    chunk_label: str,
    salvaged: list[str],
    piece_notes: dict[int, str],
    result: WovenChunk,
) -> None:
    salvage_abort = threading.Event()
    max_workers = min(_SALVAGE_MAX_WORKERS, len(pieces))
    pool = ThreadPoolExecutor(max_workers=max_workers)
    futures = {
        pool.submit(run_piece, piece, salvage_abort): zero_idx
        for zero_idx, piece in enumerate(pieces)
    }
    aborted = False
    piece_errors = 0
    try:
        pending_set = set(futures.keys())
        while pending_set:
            _check_salvage_cancelled(progress, cancel_event)
            done_set, pending_set = wait(pending_set, timeout=0.1, return_when=FIRST_COMPLETED)
            for future in done_set:
                _check_salvage_cancelled(progress, cancel_event)
                zero_idx = futures[future]
                woven_piece, llm_err = future.result()
                piece_errors = _record_salvage_piece_result(
                    zero_idx,
                    pieces[zero_idx],
                    woven_piece,
                    llm_err,
                    total_pieces=len(pieces),
                    chunk_label=chunk_label,
                    salvaged=salvaged,
                    piece_notes=piece_notes,
                    piece_errors=piece_errors,
                    result=result,
                )
    except BaseException:
        aborted = True
        salvage_abort.set()
        for pending in futures:
            pending.cancel()
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    finally:
        if not aborted:
            pool.shutdown(wait=True)


def _salvage_chunk_pieces(
    tutor: Tutor,
    *,
    wanted: list[str],
    focus: list[dict[str, str]],
    target: float,
    level: Level,
    grain: Weave,
    resolved: LanguagePair,
    usage: _UsageCounter | None,
    progress: Any,
    chunk_label: str,
    mature_words: Sequence[str],
    review_words: Sequence[str],
    cancel_event: threading.Event | None,
    report: Callable[[str], None],
    result: WovenChunk,
    last_llm_error: LLMError | None,
    consecutive_llm_errors: int,
    llm_semaphore: threading.Semaphore | None = None,
    single_slot_local: bool = False,
) -> None:
    if len(wanted) > 1:
        pieces = wanted
        result.notes.append("falling back to paragraph-by-paragraph weaving")
        report(f"splitting into {len(pieces)} paragraphs")
    elif last_llm_error is not None and consecutive_llm_errors >= 2:
        raise ImportError_(
            f"weave model failed: {last_llm_error}",
            status_code=getattr(last_llm_error, "status_code", None),
            retryable=not getattr(last_llm_error, "fatal", False),
        ) from None
    else:
        pieces = resolved.split_sentences(wanted[0])
        result.notes.append(f"falling back to sentence-by-sentence weaving ({len(pieces)} sentences)")
        report(f"splitting into {len(pieces)} sentences")
    if not pieces:
        return

    def _run_piece(
        piece: str,
        local_abort: threading.Event | None = None,
    ) -> tuple[str | None, LLMError | None]:
        def piece_cancel_check() -> None:
            _check_salvage_cancelled(progress, cancel_event, local_abort)

        piece_cancel_check()
        prompt = _weave_prompt(
            chunk=piece, focus=focus, target=target, level=level,
            weave=grain, pair=resolved, mature_words=mature_words, review_words=review_words,
        )
        piece_budget = min(5000, max(1500, int(_count_units(piece, pair=resolved) * 5.0) + 800))
        effective_cancel_event = local_abort if local_abort is not None else cancel_event
        try:
            with _acquire_llm_slot(
                llm_semaphore,
                cancel_check=piece_cancel_check,
                cancel_event=effective_cancel_event,
            ):
                response = call_compat(
                    tutor.client.complete,
                    prompt,
                    system=resolved.system_prompt(),
                    max_tokens=piece_budget,
                    temperature=0.5,
                    effort="low",
                    attempts=1,
                    stream=True,
                    cancel_check=piece_cancel_check,
                    cancel_event=effective_cancel_event,
                )
            if usage is not None:
                usage.add(response)
        except LLMError as exc:
            return None, exc
        parts = _split_paragraphs(response.text)
        return (parts[0] if parts else piece), None

    salvaged: list[str] = list(pieces)
    piece_notes: dict[int, str] = {}

    if single_slot_local or len(pieces) <= 1:
        piece_errors = 0
        for zero_idx, piece in enumerate(pieces):
            _check_salvage_cancelled(progress, cancel_event)
            woven_piece, llm_err = _run_piece(piece)
            piece_errors = _record_salvage_piece_result(
                zero_idx,
                piece,
                woven_piece,
                llm_err,
                total_pieces=len(pieces),
                chunk_label=chunk_label,
                salvaged=salvaged,
                piece_notes=piece_notes,
                piece_errors=piece_errors,
                result=result,
            )
    else:
        _run_salvage_parallel(
            pieces,
            run_piece=_run_piece,
            progress=progress,
            cancel_event=cancel_event,
            chunk_label=chunk_label,
            salvaged=salvaged,
            piece_notes=piece_notes,
            result=result,
        )

    for note_idx in sorted(piece_notes):
        result.notes.append(piece_notes[note_idx])

    result.paragraphs = salvaged if len(wanted) > 1 else [" ".join(salvaged)]
    result.ratio = _measure("\n\n".join(result.paragraphs), pair=resolved)


def _invoke_weave_llm(
    tutor: Tutor,
    prompt: str,
    *,
    system: str,
    max_tokens: int,
    attempts: int,
    progress: Any,
    cancel_event: threading.Event | None,
    usage: _UsageCounter | None,
    llm_semaphore: threading.Semaphore | None = None,
) -> Any:
    cancel_check = progress.check if progress is not None else None
    with _acquire_llm_slot(
        llm_semaphore,
        cancel_check=cancel_check,
        cancel_event=cancel_event,
    ):
        response = call_compat(
            tutor.client.complete,
            prompt,
            system=system,
            max_tokens=max_tokens,
            temperature=0.5,
            effort="low",
            attempts=attempts,
            stream=True,
            cancel_check=cancel_check,
            cancel_event=cancel_event,
        )
    if usage is not None:
        usage.add(response)
    return response


def weave_chunk(
    tutor: Tutor,
    *,
    chunk: str,
    focus: list[dict[str, str]],
    target: float = TARGET_RATIO,
    level: Level | None = None,
    weave: Weave | str | None = None,
    pair: LanguagePair | None = None,
    usage: _UsageCounter | None = None,
    progress: Any = None,
    chunk_label: str = "",
    mature_words: Sequence[str] = (),
    review_words: Sequence[str] = (),
    cancel_event: threading.Event | None = None,
    llm_semaphore: threading.Semaphore | None = None,
    single_slot_local: bool = False,
) -> WovenChunk:
    """Weave one chunk, measuring the result, retrying with feedback, and keeping the best attempt."""
    resolved = pair or getattr(tutor, "pair", None) or DEFAULT_PAIR
    target_name = resolved.target.name
    level = level or resolve_level(None)
    grain = resolve_weave(weave)
    tolerance = tolerance_for(target, grain)
    spread_limit = SPREAD_LIMIT if grain.mixes_within_a_sentence else SENTENCE_SPREAD_LIMIT
    wanted = [p for p in chunk.split("\n") if p.strip()]
    source_words = _count_units(chunk, pair=resolved)
    budget = min(20000, max(12000, int(source_words * 10.0) + 4000))

    result = WovenChunk(paragraphs=[])
    feedback: str | None = None
    ask = target
    best_score: tuple[int, int, float, float] | None = None
    best_snapshot: tuple[list[str], float, float, int] | None = None
    consecutive_llm_errors = 0
    last_llm_error: LLMError | None = None

    def _report(detail: str) -> None:
        if progress is not None and chunk_label:
            progress.step(f"Weaving {target_name} into the text", detail=f"{chunk_label} ({detail})")

    for attempt in (1, 2, 3):
        if progress is not None:
            progress.check()
        if attempt > 1:
            _report(f"attempt {attempt}/3")
        prompt = _weave_prompt(
            chunk=chunk, focus=focus, target=ask, level=level,
            weave=grain, feedback=feedback, pair=resolved,
            mature_words=mature_words, review_words=review_words,
        )
        try:
            response = _invoke_weave_llm(
                tutor, prompt, system=resolved.system_prompt(), max_tokens=budget,
                attempts=2, progress=progress, cancel_event=cancel_event, usage=usage,
                llm_semaphore=llm_semaphore,
            )
            consecutive_llm_errors = 0
        except LLMError as exc:
            last_llm_error = exc
            consecutive_llm_errors += 1
            result.notes.append(f"attempt {attempt}: {exc}")
            log.warning("weave %s attempt %d failed: %s", chunk_label or "chunk", attempt, exc)
            if getattr(exc, "fatal", False):
                raise ImportError_(
                    f"weave model rejected the request: {exc}",
                    status_code=getattr(exc, "status_code", None),
                    retryable=not getattr(exc, "fatal", False),
                ) from None
            feedback = None
            if consecutive_llm_errors >= 2:
                break
            continue

        ev = _evaluate_weave_attempt(
            response.text,
            attempt=attempt, wanted=wanted, source_words=source_words,
            target=target, ask=ask, tolerance=tolerance, spread_limit=spread_limit,
            grain=grain, resolved=resolved,
        )
        if ev is None:
            feedback = "The output was empty. Return the woven passage."
            result.notes.append(f"attempt {attempt}: empty output")
            continue

        result.notes.extend(ev.notes)
        if best_score is None or ev.score > best_score:
            best_score = ev.score
            best_snapshot = (ev.paragraphs, ev.ratio, ev.spread, attempt)

        result.attempts, result.ratio, result.spread, result.paragraphs = (
            attempt, ev.ratio, ev.spread, ev.paragraphs,
        )
        if ev.accepted:
            return result
        ask, feedback = ev.next_ask, ev.feedback

    if best_snapshot is not None:
        best_paragraphs, best_ratio, best_spread, best_attempt = best_snapshot
        if best_attempt != result.attempts:
            result.notes.append(f"kept best attempt ({best_attempt} at {best_ratio:.0%})")
        result.paragraphs, result.ratio, result.spread = best_paragraphs, best_ratio, best_spread

    if not result.paragraphs and wanted:
        _salvage_chunk_pieces(
            tutor, wanted=wanted, focus=focus, target=target, level=level,
            grain=grain, resolved=resolved, usage=usage, progress=progress,
            chunk_label=chunk_label, mature_words=mature_words, review_words=review_words,
            cancel_event=cancel_event, report=_report, result=result,
            last_llm_error=last_llm_error, consecutive_llm_errors=consecutive_llm_errors,
            llm_semaphore=llm_semaphore, single_slot_local=single_slot_local,
        )
    return result

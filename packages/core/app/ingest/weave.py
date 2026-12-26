"""LLM chunk weaving loop delegating scoring, chunking, concurrency, and salvage."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from typing import Any

from ..languages import DEFAULT_PAIR, LanguagePair
from ..levels import Level, Weave, resolve_level, resolve_weave, tolerance_for
from ..llm import LLMClient, LLMError
from .chunking import _chunk_paragraphs as _chunk_paragraphs
from .chunking import _chunk_pieces as _chunk_pieces
from .chunking import _redistribute as _redistribute
from .chunking import _split_paragraphs as _split_paragraphs
from .compat import call_compat
from .concurrency import _acquire_llm_slot as _acquire_llm_slot
from .models import (
    SENTENCE_SPREAD_LIMIT,
    SPREAD_LIMIT,
    TARGET_RATIO,
    ImportError_,
    WeaveClientContext,
    WovenChunk,
    _count_units,
    _UsageCounter,
    log,
    resolve_weave_context,
)
from .prompts import _weave_prompt
from .salvage import _SALVAGE_MAX_WORKERS as _SALVAGE_MAX_WORKERS
from .salvage import _check_salvage_cancelled as _check_salvage_cancelled
from .salvage import _record_salvage_piece_result as _record_salvage_piece_result
from .salvage import _run_salvage_parallel as _run_salvage_parallel
from .salvage import _salvage_chunk_pieces as _salvage_chunk_pieces
from .scoring import _AttemptEvaluation as _AttemptEvaluation
from .scoring import _evaluate_weave_attempt as _evaluate_weave_attempt
from .scoring import _is_quote_heavy as _is_quote_heavy
from .scoring import _measure as _measure
from .scoring import _prose_word_count as _prose_word_count
from .scoring import _ratio_of as _ratio_of
from .scoring import _sentence_count as _sentence_count
from .scoring import _spread as _spread


def _invoke_weave_llm(
    tutor: WeaveClientContext | LLMClient,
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
    ctx = resolve_weave_context(tutor)
    cancel_check = progress.check if progress is not None else None
    with _acquire_llm_slot(llm_semaphore, cancel_check=cancel_check, cancel_event=cancel_event):
        response = call_compat(
            ctx.client.complete, prompt, system=system, max_tokens=max_tokens,
            temperature=0.5, effort="low", attempts=attempts, stream=True,
            cancel_check=cancel_check, cancel_event=cancel_event,
        )
    if usage is not None:
        usage.add(response)
    return response


def _run_weave_attempts(
    ctx: WeaveClientContext,
    *,
    chunk: str,
    wanted: list[str],
    source_words: int,
    budget: int,
    focus: list[dict[str, str]],
    target: float,
    level: Level,
    grain: Weave,
    tolerance: float,
    spread_limit: float,
    resolved: LanguagePair,
    usage: _UsageCounter | None,
    progress: Any,
    chunk_label: str,
    mature_words: Sequence[str],
    review_words: Sequence[str],
    cancel_event: threading.Event | None,
    llm_semaphore: threading.Semaphore | None,
    report: Callable[[str], None],
    result: WovenChunk,
) -> tuple[tuple[list[str], float, float, int, list[tuple[int, int]]] | None, LLMError | None, int, bool]:
    feedback: str | None = None
    ask = target
    best_score: tuple[int, int, float, float] | None = None
    best_snapshot: tuple[list[str], float, float, int, list[tuple[int, int]]] | None = None
    consecutive_llm_errors = 0
    last_llm_error: LLMError | None = None

    for attempt in (1, 2, 3):
        if progress is not None:
            progress.check()
        if attempt > 1:
            report(f"attempt {attempt}/3")
        prompt = _weave_prompt(
            chunk=chunk, focus=focus, target=ask, level=level, weave=grain,
            feedback=feedback, pair=resolved, mature_words=mature_words, review_words=review_words,
        )
        try:
            response = _invoke_weave_llm(
                ctx, prompt, system=resolved.system_prompt(), max_tokens=budget, attempts=2,
                progress=progress, cancel_event=cancel_event, usage=usage, llm_semaphore=llm_semaphore,
            )
            consecutive_llm_errors = 0
        except LLMError as exc:
            last_llm_error, consecutive_llm_errors = exc, consecutive_llm_errors + 1
            result.notes.append(f"attempt {attempt}: {exc}")
            log.warning("weave %s attempt %d failed: %s", chunk_label or "chunk", attempt, exc)
            if getattr(exc, "fatal", False):
                raise ImportError_(
                    f"weave model rejected the request: {exc}",
                    status_code=getattr(exc, "status_code", None),
                    retryable=False,
                ) from None
            feedback = None
            if consecutive_llm_errors >= 2:
                break
            continue

        ev = _evaluate_weave_attempt(
            response.text, attempt=attempt, wanted=wanted, source_words=source_words,
            target=target, ask=ask, tolerance=tolerance, spread_limit=spread_limit,
            grain=grain, resolved=resolved,
        )
        if ev is None:
            feedback = "The output was empty. Return the woven passage."
            result.notes.append(f"attempt {attempt}: empty output")
            continue

        result.notes.extend(ev.notes)
        if best_score is None or ev.score > best_score:
            best_score, best_snapshot = ev.score, (
                ev.paragraphs, ev.ratio, ev.spread, attempt, ev.paragraph_counts,
            )
        result.attempts, result.ratio, result.spread, result.paragraphs, result.paragraph_counts = (
            attempt, ev.ratio, ev.spread, ev.paragraphs, ev.paragraph_counts,
        )
        if ev.accepted:
            return best_snapshot, last_llm_error, consecutive_llm_errors, True
        ask, feedback = ev.next_ask, ev.feedback

    return best_snapshot, last_llm_error, consecutive_llm_errors, False


def weave_chunk(
    tutor: WeaveClientContext | LLMClient,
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
    ctx = resolve_weave_context(tutor, pair=pair)
    resolved = ctx.pair or DEFAULT_PAIR
    target_name = resolved.target.name
    level = level or resolve_level(None)
    grain = resolve_weave(weave)
    tolerance = tolerance_for(target, grain)
    spread_limit = SPREAD_LIMIT if grain.mixes_within_a_sentence else SENTENCE_SPREAD_LIMIT
    wanted = [p for p in chunk.split("\n") if p.strip()]
    source_words = _count_units(chunk, pair=resolved)
    budget = min(20000, max(12000, int(source_words * 10.0) + 4000))
    result = WovenChunk(paragraphs=[])

    def _report(detail: str) -> None:
        if progress is not None and chunk_label:
            progress.step(f"Weaving {target_name} into the text", detail=f"{chunk_label} ({detail})")

    best_snapshot, last_llm_error, consecutive_llm_errors, accepted = _run_weave_attempts(
        ctx, chunk=chunk, wanted=wanted, source_words=source_words, budget=budget,
        focus=focus, target=target, level=level, grain=grain, tolerance=tolerance,
        spread_limit=spread_limit, resolved=resolved, usage=usage, progress=progress,
        chunk_label=chunk_label, mature_words=mature_words, review_words=review_words,
        cancel_event=cancel_event, llm_semaphore=llm_semaphore, report=_report, result=result,
    )
    if accepted:
        return result

    if best_snapshot is not None:
        best_paragraphs, best_ratio, best_spread, best_attempt, best_counts = best_snapshot
        if best_attempt != result.attempts:
            result.notes.append(f"kept best attempt ({best_attempt} at {best_ratio:.0%})")
        result.paragraphs, result.ratio, result.spread, result.paragraph_counts = (
            best_paragraphs, best_ratio, best_spread, best_counts,
        )

    if not result.paragraphs and wanted:
        _salvage_chunk_pieces(
            ctx, wanted=wanted, focus=focus, target=target, level=level, grain=grain,
            resolved=resolved, usage=usage, progress=progress, chunk_label=chunk_label,
            mature_words=mature_words, review_words=review_words, cancel_event=cancel_event,
            report=_report, result=result, last_llm_error=last_llm_error,
            consecutive_llm_errors=consecutive_llm_errors,
            llm_semaphore=llm_semaphore, single_slot_local=single_slot_local,
        )
    return result

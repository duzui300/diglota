"""Fallback paragraph-by-paragraph and sentence-by-sentence salvage weaving."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from typing import Any

from ..errors import OperationCancelled
from ..languages import LanguagePair
from ..levels import Level, Weave
from ..llm import LLMClient, LLMError
from .chunking import _split_paragraphs
from .compat import call_compat
from .concurrency import _acquire_llm_slot, run_cancellable_pool
from .models import (
    ImportError_,
    WeaveClientContext,
    WovenChunk,
    _count_units,
    _join_sentences,
    _UsageCounter,
    log,
    resolve_weave_context,
)
from .prompts import _weave_prompt
from .scoring import _paragraph_counts, _ratio_from_counts

_SALVAGE_MAX_WORKERS = 4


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
    piece_errors = 0

    def _on_complete(zero_idx: int, future: Future[tuple[str | None, LLMError | None]]) -> None:
        nonlocal piece_errors
        woven_piece, llm_err = future.result()
        piece_errors = _record_salvage_piece_result(
            zero_idx, pieces[zero_idx], woven_piece, llm_err,
            total_pieces=len(pieces), chunk_label=chunk_label,
            salvaged=salvaged, piece_notes=piece_notes,
            piece_errors=piece_errors, result=result,
        )

    run_cancellable_pool(
        list(enumerate(pieces)),
        max_workers=_SALVAGE_MAX_WORKERS,
        worker=lambda _idx, piece: run_piece(piece, salvage_abort),
        on_complete=_on_complete,
        check_cancelled=lambda: _check_salvage_cancelled(progress, cancel_event),
        abort_event=salvage_abort,
    )


def _select_salvage_pieces(
    wanted: list[str],
    *,
    resolved: LanguagePair,
    result: WovenChunk,
    report: Callable[[str], None],
    last_llm_error: LLMError | None,
    consecutive_llm_errors: int,
) -> list[str]:
    if len(wanted) > 1:
        result.notes.append("falling back to paragraph-by-paragraph weaving")
        report(f"splitting into {len(wanted)} paragraphs")
        return wanted
    if last_llm_error is not None and consecutive_llm_errors >= 2:
        raise ImportError_(
            f"weave model failed: {last_llm_error}",
            status_code=getattr(last_llm_error, "status_code", None),
            retryable=not getattr(last_llm_error, "fatal", False),
        ) from None
    pieces = resolved.split_sentences(wanted[0])
    result.notes.append(f"falling back to sentence-by-sentence weaving ({len(pieces)} sentences)")
    report(f"splitting into {len(pieces)} sentences")
    return pieces


def _salvage_chunk_pieces(
    tutor: WeaveClientContext | LLMClient,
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
    ctx = resolve_weave_context(tutor, pair=resolved)
    pieces = _select_salvage_pieces(
        wanted, resolved=resolved, result=result, report=report,
        last_llm_error=last_llm_error, consecutive_llm_errors=consecutive_llm_errors,
    )
    if not pieces:
        return

    def _run_piece(piece: str, local_abort: threading.Event | None = None) -> tuple[str | None, LLMError | None]:
        def piece_cancel_check() -> None:
            _check_salvage_cancelled(progress, cancel_event, local_abort)

        piece_cancel_check()
        prompt = _weave_prompt(
            chunk=piece, focus=focus, target=target, level=level,
            weave=grain, pair=resolved, mature_words=mature_words, review_words=review_words,
        )
        piece_budget = min(5000, max(1500, int(_count_units(piece, pair=resolved) * 5.0) + 800))
        effective_cancel = local_abort if local_abort is not None else cancel_event
        try:
            with _acquire_llm_slot(llm_semaphore, cancel_check=piece_cancel_check, cancel_event=effective_cancel):
                response = call_compat(
                    ctx.client.complete, prompt, system=resolved.system_prompt(),
                    max_tokens=piece_budget, temperature=0.5, effort="low", attempts=1, stream=True,
                    cancel_check=piece_cancel_check, cancel_event=effective_cancel,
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
                zero_idx, piece, woven_piece, llm_err,
                total_pieces=len(pieces), chunk_label=chunk_label,
                salvaged=salvaged, piece_notes=piece_notes, piece_errors=piece_errors, result=result,
            )
    else:
        _run_salvage_parallel(
            pieces, run_piece=_run_piece, progress=progress, cancel_event=cancel_event,
            chunk_label=chunk_label, salvaged=salvaged, piece_notes=piece_notes, result=result,
        )

    for note_idx in sorted(piece_notes):
        result.notes.append(piece_notes[note_idx])
    result.paragraphs = salvaged if len(wanted) > 1 else [_join_sentences(salvaged, pair=resolved)]
    result.paragraph_counts = [_paragraph_counts(p, pair=resolved) for p in result.paragraphs]
    result.ratio = _ratio_from_counts(result.paragraph_counts)

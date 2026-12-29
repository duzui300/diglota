"""End-to-end article ingestion pipeline orchestrator and stage helpers."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from concurrent.futures import Future
from typing import Any

from ..errors import OperationCancelled
from ..fetch import MIN_SOURCE_WORDS
from ..languages import LanguagePair, get_pair_or_default
from ..levels import Level, Weave, clamp_ratio, resolve_level, resolve_weave, tolerance_for, validate_profile_level
from ..llm import LLMClient
from .cache import focus_cache_key, weave_cache_key
from .chunking import _chunk_pieces
from .compat import _seam, call_compat
from .concurrency import run_cancellable_pool
from .finalize import _build_import_report, _prepare_import_blocks, _resolve_anchors, _save_and_verify_lesson
from .finalize import _PreparedBlocks as _PreparedBlocks
from .models import (
    CHUNK_WORDS,
    CLOUD_CHUNK_WORDS,
    MIN_PARAGRAPH_WORDS,
    ImportError_,
    ImportSource,
    WeaveClientContext,
    WovenChunk,
    _AbortableProgress,
    _AbortWeave,
    _client_model,
    _count_units,
    _SilentProgress,
    _UsageCounter,
    log,
    resolve_weave_context,
)
from .prompts import FocusVocabulary, choose_focus_vocabulary
from .scoring import _paragraph_counts, _prose_word_count, _ratio_from_counts, _spread_from_counts
from .sources import ExtractedSource as ExtractedSource
from .sources import _apply_title_hint as _apply_title_hint
from .sources import _clean_str as _clean_str
from .sources import _extract_html_source as _extract_html_source
from .sources import _extract_source, _resolve_import_source
from .sources import _extract_text_source as _extract_text_source
from .sources import _extract_url_source as _extract_url_source
from .sources import _ExtractedPayload as _ExtractedPayload
from .sources import extract_import_source as extract_import_source
from .sources import resolve_import_source as resolve_import_source
from .weave import weave_chunk


def _resolve_focus_vocabulary(
    tutor: WeaveClientContext | LLMClient,
    *,
    title: str,
    whole: str,
    requested_level: Level,
    already_taught: Sequence[str] | None,
    pair: LanguagePair,
    model_name: str,
    cache: Any,
    usage: _UsageCounter,
    progress: Any,
) -> list[dict[str, str]]:
    f_key = focus_cache_key(whole, requested_level, model=model_name, pair=pair)
    cached_focus = cache.get(f_key) if cache is not None else None
    if isinstance(cached_focus, list) and cached_focus:
        usage.add_cache_hit()
        return FocusVocabulary(cached_focus)
    if isinstance(cached_focus, dict):
        cached_items = cached_focus.get("items")
        if isinstance(cached_items, list) and cached_items:
            usage.add_cache_hit()
            cached_level = validate_profile_level(cached_focus.get("level"), pair=pair)
            return FocusVocabulary(cached_items, inferred_level=cached_level)

    choose_fn = _seam("choose_focus_vocabulary", choose_focus_vocabulary)
    focus: list[dict[str, str]] = call_compat(
        choose_fn,
        tutor,
        title=title,
        text=whole,
        level=requested_level,
        already_taught=already_taught,
        pair=pair,
        usage=usage,
        cancel_check=progress.check,
    )
    inferred = validate_profile_level(getattr(focus, "inferred_level", None), pair=pair)
    if cache is not None and focus:
        cache.put(f_key, {"items": list(focus), "level": inferred} if inferred else list(focus))
    return focus


_CLOUD_WEAVE_CONCURRENCY = 4
_FIRST_CHUNK_DISPATCH_HEADSTART_S = 0.005


def _weave_groups_parallel(
    items: list[tuple[int, list[str]]],
    *,
    max_workers: int,
    weave_one: Any,
    record_chunk: Any,
    progress: Any,
    abort_event: threading.Event,
) -> None:
    def _on_complete(idx: int, future: Future[WovenChunk]) -> None:
        try:
            chunk_result = future.result()
        except ImportError_:
            raise
        except _AbortWeave:
            progress.check()
            raise
        except OperationCancelled:
            raise
        except Exception as exc:
            log.warning("weave passage %d failed: %s: %s", idx + 1, type(exc).__name__, exc)
            raise ImportError_(
                f"weaving passage {idx + 1} failed: {type(exc).__name__}: {exc}"
            ) from None
        record_chunk(idx, chunk_result)

    run_cancellable_pool(
        items,
        max_workers=max_workers,
        worker=weave_one,
        on_complete=_on_complete,
        check_cancelled=progress.check,
        abort_event=abort_event,
        first_item_headstart_s=_FIRST_CHUNK_DISPATCH_HEADSTART_S,
    )


def _weave_all_groups(
    tutor: WeaveClientContext | LLMClient,
    *,
    groups: list[list[str]],
    focus: list[dict[str, str]],
    target: float,
    requested_level: Level,
    grain: Weave,
    pair: LanguagePair,
    model_name: str,
    single_slot_local: bool,
    mature_words: Sequence[str],
    review_words: Sequence[str],
    cache: Any,
    usage: _UsageCounter,
    progress: Any,
    total_units: int,
) -> tuple[list[WovenChunk], int]:
    target_name = pair.target.name
    abort_event = threading.Event()
    worker_progress = _AbortableProgress(progress, abort_event)
    weave_fn = _seam("weave_chunk", weave_chunk)
    llm_concurrency = 1 if single_slot_local else _CLOUD_WEAVE_CONCURRENCY
    llm_semaphore = threading.BoundedSemaphore(llm_concurrency)

    def weave_one(index: int, group: list[str]) -> WovenChunk:
        worker_progress.check()
        chunk = "\n".join(group)
        key = weave_cache_key(
            chunk, focus, target, requested_level, grain,
            model=model_name, pair=pair, mature_words=mature_words, review_words=review_words,
        )
        if cache is not None:
            hit = cache.get(key)
            if hit:
                usage.add_cache_hit()
                return WovenChunk.from_dict(hit)
        result: WovenChunk = call_compat(
            weave_fn, tutor, chunk=chunk, focus=focus, target=target,
            level=requested_level, weave=grain, pair=pair, usage=usage,
            progress=worker_progress, chunk_label=f"passage {index + 1} of {len(groups)}",
            mature_words=mature_words, review_words=review_words, cancel_event=abort_event,
            llm_semaphore=llm_semaphore, single_slot_local=single_slot_local,
        )
        if abort_event.is_set():
            raise _AbortWeave("aborted")
        if cache is not None and result.paragraphs:
            cache.put(key, result.to_dict())
        return result

    woven: list[WovenChunk] = [WovenChunk(paragraphs=[]) for _ in groups]
    done_units = 2

    def _record_chunk(index: int, result: WovenChunk) -> None:
        nonlocal done_units
        woven[index] = result
        done_units += 1
        progress.step(
            f"Weaving {target_name} into the text", done=done_units, total=total_units,
            detail=f"passage {done_units - 2} of {len(groups)}",
        )

    if not groups:
        return woven, done_units

    if single_slot_local or len(groups) == 1:
        for idx, group in enumerate(groups):
            progress.check()
            progress.step(
                f"Weaving {target_name} into the text", done=done_units, total=total_units,
                detail=f"passage {idx + 1} of {len(groups)}",
            )
            _record_chunk(idx, weave_one(idx, group))
    else:
        progress.check()
        progress.step(
            f"Weaving {target_name} into the text", done=done_units, total=total_units,
            detail=f"passage 1 of {len(groups)}",
        )
        _weave_groups_parallel(
            list(enumerate(groups)),
            max_workers=llm_concurrency,
            weave_one=weave_one,
            record_chunk=_record_chunk,
            progress=progress,
            abort_event=abort_event,
        )

    return woven, done_units


def _chunk_paragraph_counts(
    selected: list[str],
    result: WovenChunk,
    *,
    used_result: bool,
    pair: LanguagePair,
) -> list[tuple[int, int]]:
    if used_result and result.paragraph_counts is not None and len(result.paragraph_counts) == len(selected):
        return result.paragraph_counts
    return [_paragraph_counts(p, pair=pair) for p in selected]


def _flatten_woven_layout(
    groups: list[list[str]],
    woven: list[WovenChunk],
    layout: list[tuple[str, Any]],
    *,
    pair: LanguagePair,
) -> tuple[list[tuple[str, str]], list[tuple[int, int]], list[str]]:
    woven_by_group: list[list[str]] = []
    counts_by_group: list[list[tuple[int, int]]] = []
    notes: list[str] = []
    for group, result in zip(groups, woven, strict=True):
        notes += result.notes
        used_result = bool(result.paragraphs)
        selected = result.paragraphs if used_result else group
        woven_by_group.append(selected)
        counts_by_group.append(
            _chunk_paragraph_counts(selected, result, used_result=used_result, pair=pair)
        )

    out_items: list[tuple[str, str]] = []
    out_counts: list[tuple[int, int]] = []
    for kind, payload in layout:
        if kind == "h":
            out_items.append(("h", payload))
        else:
            out_items.extend(("p", text) for text in woven_by_group[payload])
            out_counts.extend(counts_by_group[payload])
    return out_items, out_counts, notes


def _reassemble_woven_items(
    *,
    groups: list[list[str]],
    woven: list[WovenChunk],
    layout: list[tuple[str, Any]],
    whole: str,
    target: float,
    grain: Weave,
    pair: LanguagePair,
) -> tuple[list[tuple[str, str]], str, float, float, list[str]]:
    out_items, out_counts, notes = _flatten_woven_layout(groups, woven, layout, pair=pair)
    out_paragraphs = [text for kind, text in out_items if kind == "p"]
    woven_text = "\n\n".join(out_paragraphs)
    measured = _ratio_from_counts(out_counts)
    sentence_mode = not grain.mixes_within_a_sentence
    spread = _spread_from_counts(
        out_paragraphs,
        out_counts,
        floor=(55 if sentence_mode else MIN_PARAGRAPH_WORDS),
        pair=pair,
        sentence_mode=sentence_mode,
    )
    source_words = _count_units(whole, pair=pair)
    retained = round(_prose_word_count(woven_text, pair=pair) / source_words, 3) if source_words else 1.0
    if not woven_text.strip() or measured <= 0.0:
        raise ImportError_(
            f"the weave produced no {pair.target.name} text -- try again or check the model"
        )
    if abs(measured - target) > max(0.32, tolerance_for(target, grain) * 2.5):
        notes.append(
            f"measured {measured:.0%} {pair.target.name} against requested {target:.0%}; saved anyway"
        )
    return out_items, woven_text, spread, retained, notes


def import_article(
    *,
    url: str | None = None,
    settings: Any,
    tutor: WeaveClientContext | LLMClient,
    title_hint: str | None = None,
    progress: Any = None,
    level_code: str | None = None,
    ratio: float | None = None,
    weave: Weave | str | None = None,
    cache: Any = None,
    text: str | None = None,
    html: str | None = None,
    source: ImportSource | None = None,
    source_url: str | None = None,
    source_label: str | None = None,
    source_id: str | None = None,
    min_words: int = MIN_SOURCE_WORDS,
    already_taught: Sequence[str] | None = None,
    already_explained: Sequence[str] | None = None,
    mature_words: Sequence[str] = (),
    review_words: Sequence[str] = (),
    pair: LanguagePair | None = None,
) -> dict[str, Any]:
    """Fetch, extract, weave and shelve one article. Returns a report."""
    progress = progress or _SilentProgress()
    resolved_pair = pair or get_pair_or_default(getattr(settings, "active_pair", None))
    requested_level = resolve_level(level_code, pair=resolved_pair)
    grain = resolve_weave(weave)
    target = clamp_ratio(ratio, requested_level)
    resolved_source = _resolve_import_source(
        source=source, url=url, html=html, text=text, source_url=source_url, title_hint=title_hint,
    )
    effective_title_hint = (title_hint or resolved_source.title_hint or "").strip() or None

    payload = _extract_source(
        resolved_source, settings=settings, resolved_pair=resolved_pair,
        min_words=min_words, effective_title_hint=effective_title_hint, progress=progress,
    )
    prepared = _prepare_import_blocks(
        payload.extracted, effective_title_hint=effective_title_hint, final_url=payload.final_url,
    )
    ctx = resolve_weave_context(tutor, pair=resolved_pair)
    model_name = _client_model(ctx)
    single_slot_local = bool(getattr(ctx.client, "is_local", False)) and not bool(getattr(ctx.client, "api_key", ""))
    groups, layout = _chunk_pieces(
        prepared.pieces, max_words=(CHUNK_WORDS if single_slot_local else CLOUD_CHUNK_WORDS), pair=resolved_pair,
    )
    usage = _UsageCounter()
    total_units = len(groups) + 3

    progress.step(f"Choosing the vocabulary to teach ({len(groups)} passages to weave)", done=2, total=total_units)
    focus = _resolve_focus_vocabulary(
        tutor, title=prepared.title, whole=prepared.whole, requested_level=requested_level,
        already_taught=already_taught, pair=resolved_pair, model_name=model_name,
        cache=cache, usage=usage, progress=progress,
    )
    inferred_level = validate_profile_level(getattr(focus, "inferred_level", None), pair=resolved_pair)
    level: str | None = requested_level.code if requested_level.code != "auto" else inferred_level

    progress.check()
    progress.step(f"Weaving {resolved_pair.target.name} into the text (aiming for {target:.0%})", done=2, total=total_units)
    woven, done_units = _weave_all_groups(
        tutor, groups=groups, focus=focus, target=target, requested_level=requested_level,
        grain=grain, pair=resolved_pair, model_name=model_name, single_slot_local=single_slot_local,
        mature_words=mature_words, review_words=review_words,
        cache=cache, usage=usage, progress=progress, total_units=total_units,
    )
    reused = sum(1 for result in woven if any("reused" in note for note in result.notes))

    out_items, woven_text, spread, retained, notes = _reassemble_woven_items(
        groups=groups, woven=woven, layout=layout, whole=prepared.whole, target=target, grain=grain, pair=resolved_pair,
    )

    progress.check()
    progress.step("Writing the post-reading notes", done=done_units, total=total_units)
    vocab, grammar = _resolve_anchors(
        tutor, title=prepared.title, woven_text=woven_text, focus=focus, already_explained=already_explained,
        pair=resolved_pair, model_name=model_name, cache=cache, usage=usage, progress=progress, notes=notes,
    )

    article, slug, path = _save_and_verify_lesson(
        settings=settings, title=prepared.title, extracted=payload.extracted, final_url=payload.final_url,
        paragraphs=prepared.paragraphs, out_items=out_items, vocab=vocab, grammar=grammar,
        focus=focus, level=level, grain=grain, target=target, requested_level=requested_level,
        source_id=source_id, source_label=source_label, payload=payload, pair=resolved_pair,
        progress=progress, total_units=total_units,
    )

    return _build_import_report(
        article=article, slug=slug, final_url=payload.final_url, path=path, grain=grain, pair=resolved_pair,
        focus=focus, spread=spread, retained=retained, notes=notes, heading_count=prepared.heading_count,
        requested_level=requested_level, target=target, reused=reused, usage=usage,
    )

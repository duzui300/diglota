"""Stage 3 article ingestion: block preparation, anchor resolution, lesson persistence, and reporting."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ..diglot import parse_article
from ..errors import OperationCancelled
from ..languages import LanguagePair, shorten_preview
from ..levels import Level, Weave
from ..llm import LLMClient
from ..logging_setup import redact_log_text
from .assemble import assemble_markdown, slugify, write_lesson_atomic
from .cache import anchors_cache_key
from .compat import _seam, call_compat
from .models import ImportError_, WeaveClientContext, _focus_target, _UsageCounter
from .prompts import build_anchors
from .sources import ExtractedSource

log = logging.getLogger("diglot.ingest")


def _redact_anchor_error(message: str, tutor: Any) -> str:
    safe = redact_log_text(message)
    extra_secrets: list[str] = []
    for candidate in (
        getattr(tutor, "api_key", None),
        getattr(getattr(tutor, "llm", None), "api_key", None),
    ):
        if isinstance(candidate, str) and candidate:
            extra_secrets.append(candidate)
    if extra_secrets:
        safe = redact_log_text(safe, secrets=extra_secrets)
    return safe


@dataclass(frozen=True)
class _PreparedBlocks:
    title: str
    paragraphs: list[str]
    pieces: list[tuple[str, str]]
    heading_count: int
    whole: str


def _prepare_import_blocks(
    extracted: dict[str, Any],
    *,
    effective_title_hint: str | None,
    final_url: str,
) -> _PreparedBlocks:
    title = (effective_title_hint or extracted["title"] or final_url or "Pasted text").strip()
    blocks = extracted["blocks"]
    paragraphs = [b["text"] for b in blocks if b["kind"] == "p"]
    if not paragraphs:
        raise ImportError_("no body text found on that page")
    pieces: list[tuple[str, str]] = [
        ("h" if b["kind"] == "h" else "p", b["text"]) for b in blocks if b["kind"] in ("h", "p")
    ]
    heading_count = sum(1 for kind, _ in pieces if kind == "h")
    return _PreparedBlocks(
        title=title,
        paragraphs=paragraphs,
        pieces=pieces,
        heading_count=heading_count,
        whole="\n\n".join(paragraphs),
    )


def _resolve_anchors(
    tutor: WeaveClientContext | LLMClient,
    *,
    title: str,
    woven_text: str,
    focus: list[dict[str, str]],
    already_explained: Sequence[str] | None,
    pair: LanguagePair,
    model_name: str,
    cache: Any,
    usage: _UsageCounter,
    progress: Any,
    notes: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    a_key = anchors_cache_key(woven_text, focus, model=model_name, pair=pair)
    cached_anchors = cache.get(a_key) if cache is not None else None
    if isinstance(cached_anchors, dict) and ("vocab" in cached_anchors or "grammar" in cached_anchors):
        usage.add_cache_hit()
        return list(cached_anchors.get("vocab") or []), list(cached_anchors.get("grammar") or [])

    anchors_fn = _seam("build_anchors", build_anchors)
    try:
        vocab, grammar = call_compat(
            anchors_fn,
            tutor,
            title=title,
            woven=woven_text,
            focus=focus,
            already_explained=already_explained,
            pair=pair,
            usage=usage,
            cancel_check=progress.check,
        )
        if cache is not None and (vocab or grammar):
            cache.put(a_key, {"vocab": vocab, "grammar": grammar})
        return vocab, grammar
    except OperationCancelled:
        raise
    except Exception as exc:
        safe_exc_msg = _redact_anchor_error(f"{type(exc).__name__}: {exc}", tutor)
        log.warning(
            "post-reading anchor generation failed for %r: %s",
            title,
            safe_exc_msg,
            exc_info=True,
        )
        notes.append(f"post-reading notes could not be generated: {safe_exc_msg}")
        return [], []


def _save_and_verify_lesson(
    *,
    settings: Any,
    title: str,
    extracted: dict[str, Any],
    final_url: str,
    paragraphs: list[str],
    out_items: list[tuple[str, str]],
    vocab: list[dict[str, Any]],
    grammar: list[dict[str, Any]],
    focus: list[dict[str, str]],
    level: str | None,
    grain: Weave,
    target: float,
    requested_level: Level,
    source_id: str | None,
    source_label: str | None,
    payload: ExtractedSource,
    pair: LanguagePair,
    progress: Any,
    total_units: int,
) -> tuple[Any, str, Any]:
    preview = shorten_preview(
        paragraphs[0],
        width=320,
        placeholder=" ...",
        word_spaced=pair.base.word_spaced and pair.target.word_spaced,
    )
    resolved_source_id = (
        source_id or final_url or f"pasted:{hashlib.sha1(payload.hash_payload.encode('utf-8')).hexdigest()}"
    )
    markdown = assemble_markdown(
        title=title,
        byline=extracted.get("byline"),
        url=final_url,
        preview=preview,
        items=out_items,
        vocab=vocab,
        grammar=grammar,
        focus=focus,
        level=level,
        weave=grain,
        target=target,
        requested_level=requested_level,
        source_note=source_label or payload.default_source_note,
        pair=pair,
    )
    slug, path = write_lesson_atomic(settings.library_dir, slugify(title, resolved_source_id), markdown)
    progress.step("Checking the lesson reads correctly", done=total_units, total=total_units)
    article = parse_article(markdown, fallback_slug=slug, pair=pair)
    if article is None:
        path.unlink(missing_ok=True)
        raise ImportError_("the generated lesson did not parse back cleanly; nothing was saved")
    return article, slug, path


def _build_import_report(
    *,
    article: Any,
    slug: str,
    final_url: str,
    path: Any,
    grain: Weave,
    pair: LanguagePair,
    focus: list[dict[str, str]],
    spread: float,
    retained: float,
    notes: list[str],
    heading_count: int,
    requested_level: Level,
    target: float,
    reused: int,
    usage: _UsageCounter,
) -> dict[str, Any]:
    stats = article.stats()
    return {
        "slug": slug,
        "title": article.title,
        "author": article.author,
        "url": final_url,
        "path": str(path),
        "level": article.level,
        "weave": grain.code,
        "weave_name": grain.name,
        "language_pair": pair.id,
        "focus": [_focus_target(f) for f in focus if _focus_target(f)],
        "spanish_ratio": stats["spanish_ratio"],
        "target_ratio": stats["spanish_ratio"],
        "spread": round(spread, 3),
        "retained": retained,
        "words": stats["words"],
        "paragraphs": stats["paragraphs"],
        "anchors": {"vocab": len(article.vocab), "grammar": len(article.grammar)},
        "notes": notes,
        "headings": heading_count,
        "requested": {
            "level": requested_level.code,
            "level_name": requested_level.name,
            "target_ratio": round(target, 3),
        },
        "level_estimated": requested_level.code == "auto",
        "reused": reused,
        "usage": usage.to_dict(),
    }

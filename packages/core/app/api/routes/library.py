"""Library, article reading, progress, and lightweight stats routes."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from ...languages import get_pair_or_default
from ...runtime import DECK_PAGE_LIMIT
from ...services import LibraryFileError, build_reading_stats, pick_next_lesson
from ..deps import get_app, require_article
from ..schemas.library import (
    ArticleDetailResponse,
    DeleteArticleResponse,
    LibraryResponse,
    OkResponse,
    ProgressBody,
    StatsResponse,
)

log = logging.getLogger("diglot")
router = APIRouter(tags=["library"])


@router.get("/api/library", response_model=LibraryResponse)
def library() -> dict[str, Any]:
    application = get_app()
    pair = application.active_pair
    pair_id = pair.id
    vocab_rev = application.store.vocab_revision(pair_id)

    def load_deck() -> list[dict[str, Any]]:
        return application.store.list_deck_terms(
            limit=DECK_PAGE_LIMIT, language_pair=pair_id
        )

    progress = application.store.all_progress(language_pair=pair_id)
    return {
        "articles": application.library.catalogue(
            None, progress, pair_id=pair_id, deck_rev=vocab_rev, deck_provider=load_deck
        ),
        "words": application.store.word_count(language_pair=pair_id),
        "due": application.store.due_count(language_pair=pair_id),
        "worth_saving": application.store.frequent_lookups(
            minimum=2, limit=8, skip=pair.combined_stopwords, language_pair=pair_id
        ),
    }


@router.get("/api/article/{slug}", response_model=ArticleDetailResponse)
def article(slug: str) -> dict[str, Any]:
    application = get_app()
    entry = require_article(application, slug)
    art_pair_id = getattr(entry.article, "language_pair", application.active_pair.id)
    deck_rev = application.store.deck_revision(art_pair_id)
    vocab_rev = application.store.vocab_revision(art_pair_id)
    loaded_deck: list[dict[str, Any]] | None = None

    def load_deck() -> list[dict[str, Any]]:
        nonlocal loaded_deck
        if loaded_deck is None:
            loaded_deck = application.store.list_deck_stages(
                limit=DECK_PAGE_LIMIT, language_pair=art_pair_id
            )
        return loaded_deck

    data = entry.to_dict(with_blocks=True)
    known, known_stages = application.article_deck_view(
        art_pair_id, deck_rev=deck_rev, deck_provider=load_deck
    )
    data["coverage"] = application.library.coverage(
        entry.article,
        deck_rev=vocab_rev,
        deck_provider=load_deck,
        known_stems=set(known_stages["stems"].keys()),
    )
    data["progress"] = application.store.progress_for(slug, language_pair=art_pair_id)
    data["focus"] = [pair.to_dict() for pair in entry.article.focus_pairs()]
    data["known"] = known
    data["known_stages"] = known_stages
    entries = application.library.all(pair_id=art_pair_id)
    progress_map = application.store.all_progress(language_pair=art_pair_id)
    data["next_lesson"] = pick_next_lesson(entries, progress_map, entry.article.slug)
    return data


@router.delete("/api/article/{slug}", response_model=DeleteArticleResponse)
def delete_article(slug: str) -> dict[str, Any]:
    """Remove a lesson this app made, and what the reader accumulated on it."""
    application = get_app()
    try:
        result = application.library_files.delete_article_file(
            slug, active_pair_id=application.active_pair.id
        )
    except LibraryFileError as exc:
        raise HTTPException(exc.status_code, exc.detail) from None
    return {
        "slug": result.slug,
        "removed": str(result.removed),
        "articles": result.articles,
        "words_kept": result.words_kept,
    }


@router.post("/api/article/{slug}/progress", response_model=OkResponse)
def save_progress(slug: str, body: ProgressBody) -> dict[str, Any]:
    """Save reading position and completion state for an article."""
    application = get_app()
    entry = require_article(application, slug)
    art_pair = get_pair_or_default(getattr(entry.article, "language_pair", None))
    pair_id = art_pair.id
    seconds = max(0, int(body.seconds or 0))
    position = min(max(body.position, 0.0), 1.0) if body.position is not None else None

    with application.store.write():
        application.store.save_progress(
            slug, position=position, seconds=seconds, completed=body.completed,
            language_pair=pair_id,
        )
        if seconds or body.completed:
            application.store.log_event("read", slug=slug, amount=seconds, language_pair=pair_id)
    return {"ok": True}


@router.get("/api/stats", response_model=StatsResponse)
def stats() -> dict[str, Any]:
    """Lightweight reading and vocabulary progress summary for the active language pair."""
    application = get_app()
    pair = application.active_pair
    pair_id = pair.id
    return build_reading_stats(
        base_stats=application.store.stats(language_pair=pair_id),
        entries=application.library.all(pair_id=pair_id),
        progress_map=application.store.all_progress(language_pair=pair_id),
        frequent_lookups=application.store.frequent_lookups(
            minimum=2, limit=12, skip=pair.combined_stopwords, language_pair=pair_id
        ),
    )

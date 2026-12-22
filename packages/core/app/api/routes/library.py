"""Library, article reading, progress, and lightweight stats routes."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from ...languages import get_pair_or_default
from ...runtime import DECK_PAGE_LIMIT
from ..deps import get_app, require_article
from ..schemas import (
    ArticleDetailResponse,
    DeleteArticleResponse,
    LibraryResponse,
    OkResponse,
    ProgressBody,
    StatsResponse,
)

log = logging.getLogger("diglot")
router = APIRouter()


@router.get("/api/library", response_model=LibraryResponse)
def library() -> dict[str, Any]:
    application = get_app()
    pair = application.active_pair
    pair_id = pair.id
    deck_rev = application.store.deck_revision(pair_id)

    def load_deck() -> list[dict[str, Any]]:
        return application.store.list_words(
            limit=DECK_PAGE_LIMIT, include_preview=False, language_pair=pair_id
        )

    progress = application.store.all_progress(language_pair=pair_id)
    return {
        "articles": application.library.catalogue(
            None, progress, pair_id=pair_id, deck_rev=deck_rev, deck_provider=load_deck
        ),
        "words": application.store.word_count(language_pair=pair_id),
        "due": application.store.due_count(language_pair=pair_id),
        "worth_saving": application.store.frequent_lookups(
            minimum=2, limit=8, skip=pair.combined_stopwords, language_pair=pair_id
        ),
    }


def _pick_next_lesson(
    entries: list[Any],
    progress_map: dict[str, dict[str, Any]],
    current_slug: str,
) -> dict[str, str] | None:
    """Choose the next lesson using the exact precedence of reader.js pickNextLesson()."""
    others = [entry for entry in entries if entry.article.slug != current_slug]
    for entry in others:
        state = progress_map.get(entry.article.slug) or {}
        if float(state.get("position") or 0.0) > 0.02 and not state.get("completed_at"):
            return {"slug": entry.article.slug, "title": entry.article.title}
    for entry in others:
        state = progress_map.get(entry.article.slug) or {}
        if not state.get("completed_at"):
            return {"slug": entry.article.slug, "title": entry.article.title}
    return None


@router.get("/api/article/{slug}", response_model=ArticleDetailResponse)
def article(slug: str) -> dict[str, Any]:
    application = get_app()
    entry = require_article(application, slug)
    art_pair_id = getattr(entry.article, "language_pair", application.active_pair.id)
    deck_rev = application.store.deck_revision(art_pair_id)
    loaded_deck: list[dict[str, Any]] | None = None

    def load_deck() -> list[dict[str, Any]]:
        nonlocal loaded_deck
        if loaded_deck is None:
            loaded_deck = application.store.list_words(
                limit=DECK_PAGE_LIMIT, include_preview=False, language_pair=art_pair_id
            )
        return loaded_deck

    data = entry.to_dict(with_blocks=True)
    known, known_stages = application.article_deck_view(
        art_pair_id, deck_rev=deck_rev, deck_provider=load_deck
    )
    data["coverage"] = application.library.coverage(
        entry.article,
        deck_rev=deck_rev,
        deck_provider=load_deck,
        known_stems=set(known_stages["stems"].keys()),
    )
    data["progress"] = application.store.progress_for(slug, language_pair=art_pair_id)
    data["focus"] = [pair.to_dict() for pair in entry.article.focus_pairs()]
    data["known"] = known
    data["known_stages"] = known_stages
    entries = application.library.all(pair_id=art_pair_id)
    progress_map = application.store.all_progress(language_pair=art_pair_id)
    data["next_lesson"] = _pick_next_lesson(entries, progress_map, entry.article.slug)
    return data


@router.delete("/api/article/{slug}", response_model=DeleteArticleResponse)
def delete_article(slug: str) -> dict[str, Any]:
    """Remove a lesson this app made, and what the reader accumulated on it."""
    application = get_app()
    entry = application.library.get(slug)
    if entry is None:
        raise HTTPException(404, f"no article {slug}")
    if not entry.imported:
        raise HTTPException(
            409,
            f"“{entry.article.title}” is one of your own files, in "
            f"{application.settings.corpus_dir}. The app reads that folder and does not "
            "delete from it. Remove the file there and it will disappear from the library.",
        )
    if entry.path is None:
        raise HTTPException(409, "this lesson has no file to delete")

    library_dir = application.settings.library_dir.resolve()
    path = entry.path.resolve()
    if not path.is_relative_to(library_dir):
        raise HTTPException(409, f"refusing to delete {path}, which is outside the app's library folder")
    if application.library.passages_per_file().get(str(entry.path), 1) > 1:
        raise HTTPException(
            409, "this file holds more than one passage, so deleting it would take the others too"
        )

    pair_id = application.active_pair.id
    art_pair_id = getattr(entry.article, "language_pair", pair_id)
    path.unlink(missing_ok=True)
    application.store.forget_article(slug, language_pair=art_pair_id)
    application.library.refresh()
    log.info("deleted lesson %s (%s)", slug, path)
    return {
        "slug": slug,
        "removed": str(path),
        "articles": len(application.library.all(pair_id=pair_id)),
        "words_kept": application.store.word_count(language_pair=pair_id),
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
    base = application.store.stats(language_pair=pair_id)
    entries = application.library.all(pair_id=pair_id)
    progress_map = application.store.all_progress(language_pair=pair_id)

    articles_total = len(entries)
    articles_finished = 0
    articles_started = 0
    target_words_read = 0
    articles_list: list[dict[str, Any]] = []

    for entry in entries:
        art = entry.article
        state = progress_map.get(art.slug)
        if not state:
            continue
        scroll_pct = min(max(float(state.get("position") or 0.0), 0.0), 1.0)
        completed = bool(state.get("completed_at"))
        started = completed or scroll_pct > 0.0 or int(state.get("seconds_spent") or 0) > 0
        if not started:
            continue
        art_stats = art.stats()
        target_words = int(art_stats.get("target_words", art_stats.get("es_words", 0)) or 0)
        if completed:
            articles_finished += 1
            target_words_read += target_words
        else:
            articles_started += 1
            target_words_read += round(target_words * scroll_pct)
        articles_list.append({
            "slug": art.slug,
            "title": art.title,
            "completed": completed,
            "scroll_pct": 1.0 if completed else round(scroll_pct, 3),
            "target_words": target_words,
            "updated_at": state.get("completed_at") or state.get("last_opened_at"),
        })

    articles_list.sort(
        key=lambda item: (item["completed"], item["updated_at"] or ""),
        reverse=True,
    )
    activity_30d = [
        {"day": row["day"], "reads": int(row["reads"]), "reviews": int(row["reviews"])}
        for row in base["activity"]
    ]
    frequent_lookups = application.store.frequent_lookups(
        minimum=2, limit=12, skip=pair.combined_stopwords, language_pair=pair_id
    )
    return {
        **base,
        "articles_total": articles_total,
        "articles_finished": articles_finished,
        "articles_started": articles_started,
        "target_words_read": target_words_read,
        "words_saved": base["words"],
        "due_today": base["due"],
        "streak_days": int(base["streak"].get("current", 0)),
        "activity_30d": activity_30d,
        "frequent_lookups": frequent_lookups,
        "articles": articles_list,
    }

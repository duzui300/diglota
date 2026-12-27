"""Library domain helpers: next-lesson selection and reading statistics assembly."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def pick_next_lesson(
    entries: Sequence[Any],
    progress_map: Mapping[str, Mapping[str, Any]],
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


def build_reading_stats(
    *,
    base_stats: Mapping[str, Any],
    entries: Sequence[Any],
    progress_map: Mapping[str, Mapping[str, Any]],
    frequent_lookups: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble lightweight reading and vocabulary progress summary for a language pair."""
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
        for row in base_stats["activity"]
    ]
    return {
        **base_stats,
        "articles_total": articles_total,
        "articles_finished": articles_finished,
        "articles_started": articles_started,
        "target_words_read": target_words_read,
        "words_saved": base_stats["words"],
        "due_today": base_stats["due"],
        "streak_days": int(base_stats["streak"].get("current", 0)),
        "activity_30d": activity_30d,
        "frequent_lookups": frequent_lookups,
        "articles": articles_list,
    }

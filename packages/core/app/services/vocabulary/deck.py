"""Vocabulary deck indexing, paginated queries, and word save/update orchestration."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ... import vocab
from ...languages import get_pair_or_default, resolve_surface_ipa
from ...library import Library
from ...store import Store
from .review_cloze import hydrate_context_and_runs

_VALID_SORT_MODES = frozenset({"recent", "alpha", "due", "stuck"})


def build_vocabulary_index(
    library_index: Mapping[str, Mapping[str, Any]],
    known_terms: set[str] | frozenset[str],
) -> dict[str, list[dict[str, str]]]:
    """Join library vocabulary index against saved known terms, grouped by article slug."""
    out: dict[str, list[dict[str, str]]] = {}
    for key, record in library_index.items():
        if key not in known_terms:
            continue
        for article_ref in record["articles"]:
            out.setdefault(article_ref["slug"], []).append(
                {"term": record["term"], "gloss": record.get("gloss") or ""}
            )
    return out


def _normalize_deck_query(
    *,
    search: str | None,
    stage: str | None,
    sort: str | None,
    limit: int,
    offset: int,
    max_limit: int,
) -> tuple[str, str | None, str, int, int]:
    page_limit = max(1, min(int(limit), max_limit))
    page_offset = max(0, int(offset))
    stage_filter = (stage or "").strip().lower() or None
    if stage_filter == "all":
        stage_filter = None
    sort_mode = (sort or "").strip().lower()
    if sort_mode not in _VALID_SORT_MODES:
        sort_mode = "recent"
    query = vocab.fold((search or "").strip())
    return query, stage_filter, sort_mode, page_limit, page_offset


def _matching_article_slugs(titles: Mapping[str, str], query: str) -> list[str] | None:
    if not query:
        return None
    return [slug for slug, title in titles.items() if query in vocab.fold(title)]


def _resolve_article_title(library: Any, article_slug: str | None) -> str:
    slug = article_slug or ""
    entry = library.get(slug) if slug else None
    return entry.article.title if entry is not None else ""


def list_deck_words(
    store: Store,
    library: Library,
    *,
    pair_id: str,
    search: str | None = None,
    stage: str | None = None,
    sort: str | None = None,
    limit: int,
    offset: int = 0,
    include_preview: bool = True,
    max_limit: int,
) -> dict[str, Any]:
    """Query paginated deck words with article title enrichment and stage counts."""
    query, stage_filter, sort_mode, page_limit, page_offset = _normalize_deck_query(
        search=search,
        stage=stage,
        sort=sort,
        limit=limit,
        offset=offset,
        max_limit=max_limit,
    )
    titles = {
        entry.article.slug: entry.article.title
        for entry in library.all(pair_id=pair_id)
    }
    matching_slugs = _matching_article_slugs(titles, query)
    rows = store.list_words(
        limit=page_limit,
        offset=page_offset,
        search=query or None,
        article_slugs=matching_slugs,
        stage=stage_filter,
        sort=sort_mode,
        language_pair=pair_id,
        include_preview=False,
    )
    for row in rows:
        row["article_title"] = titles.get(row.get("article_slug") or "", "")
    if include_preview:
        store.attach_previews(rows)

    total = store.word_count(language_pair=pair_id)
    stages = store.stage_counts(
        search=query or None, article_slugs=matching_slugs, language_pair=pair_id
    )
    matched = stages.get(stage_filter, 0) if stage_filter else sum(stages.values())
    return {
        "words": rows,
        "total": total,
        "limit": page_limit,
        "offset": page_offset,
        "matched": matched,
        "stages": stages,
    }


def save_vocabulary_word(
    store: Store,
    library: Library,
    *,
    pair: Any,
    term: str,
    gloss: str | None = None,
    lemma: str | None = None,
    pos: str | None = None,
    note: str | None = None,
    reading: str | None = None,
    hanja: str | None = None,
    ipa: str | None = None,
    pronunciation_note: str | None = None,
    article_slug: str | None = None,
    context: str | None = None,
    context_runs: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Resolve surface IPA, hydrate article context, persist a saved word, and return deck total."""
    resolved_ipa = resolve_surface_ipa(
        ipa,
        term=term,
        target_code=pair.target.code,
        allow_fallback=True,
    )
    hydrated_context, hydrated_runs = hydrate_context_and_runs(
        library,
        article_slug=article_slug,
        term=term,
        context=context,
        context_runs=context_runs,
    )
    word = store.add_word(
        term=term,
        gloss=gloss,
        lemma=lemma,
        pos=pos,
        note=note,
        reading=reading,
        hanja=hanja,
        ipa=resolved_ipa,
        pronunciation_note=pronunciation_note,
        article_slug=article_slug,
        context=hydrated_context,
        context_runs=hydrated_runs,
        language_pair=pair.id,
    )
    return {"word": word, "total": store.word_count(language_pair=pair.id)}


def _normalize_word_changes(
    raw_changes: Mapping[str, Any],
    existing: Mapping[str, Any],
) -> dict[str, Any]:
    changes = {
        key: (value.strip() or None) if isinstance(value, str) else value
        for key, value in raw_changes.items()
    }
    if "ipa" in changes:
        raw_ipa = changes["ipa"]
        word_pair = get_pair_or_default(existing.get("language_pair"))
        changes["ipa"] = resolve_surface_ipa(
            raw_ipa if isinstance(raw_ipa, str) else None,
            term=str(existing.get("term") or ""),
            target_code=word_pair.target.code,
            allow_fallback=raw_ipa is not None,
        )
    return changes


def update_vocabulary_word(
    store: Store,
    library: Library,
    *,
    word_id: int,
    raw_changes: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Apply normalized updates to a saved word and hydrate its article title, or return ``None``."""
    existing = store.get_word(word_id, include_preview=False)
    if existing is None:
        return None
    changes = _normalize_word_changes(raw_changes, existing)
    if changes:
        store.update_word(word_id, **changes)
    updated = store.get_word(word_id, include_preview=False)
    if updated is None:
        return None
    updated["article_title"] = _resolve_article_title(library, updated.get("article_slug"))
    return {"word": updated}

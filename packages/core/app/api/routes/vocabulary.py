"""Vocabulary deck, lookups, glossary, CSV export, and SRS review routes."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Path, Query
from fastapi.responses import StreamingResponse

from ...languages import (
    get_pair_or_default,
    korean_reading_aid,
    resolve_surface_ipa,
)
from ...runtime import DECK_PAGE_LIMIT
from ...services.vocabulary import (
    article_base_lexicon_entries,
    article_glossary_entries,
    article_ipa_map,
    article_lexicon_entries,
    build_vocabulary_index,
    csv_safe,
    enrich_review_cards,
    format_vocabulary_csv,
    hydrate_card_context,
    hydrate_context_and_runs,
    list_deck_words,
    resolve_review_cloze,
)
from ...storage import UndoReviewStatus
from ..deps import get_app
from ..schemas.vocabulary import (
    ArticleGlossaryResponse,
    ClozeBody,
    GlossaryResponse,
    LookupsResponse,
    LookupWordBody,
    OkResponse,
    ReviewBody,
    ReviewClozeResponse,
    ReviewQueueResponse,
    ReviewResultResponse,
    SaveWordBody,
    SaveWordResponse,
    UndoReviewBody,
    UndoReviewResponse,
    UpdateWordBody,
    UpdateWordResponse,
    VocabularyIndexResponse,
    WordLookupResponse,
    WordsListResponse,
)

router = APIRouter(tags=["vocabulary"])

# Compatibility alias for tests importing _csv_safe from this route module.
_csv_safe = csv_safe


@router.post("/api/word/lookup", response_model=WordLookupResponse)
def lookup(body: LookupWordBody) -> dict[str, Any]:
    application = get_app()
    term = body.term.strip()

    pair = application.pair_for_slug(body.slug, pair=body.pair)
    pair_id = pair.id
    data = application.resolve_word(
        term, body.sentence, body.slug, deep=body.deep, fresh=body.fresh, pair=pair, log_lookup=True
    )
    lemma = str(data.get("lemma") or term)
    data["looked_up_before"] = application.store.lookup_count(lemma, language_pair=pair_id)
    return data


@router.get("/api/glossary", response_model=GlossaryResponse, response_model_exclude_unset=True)
def glossary(slug: Annotated[str | None, Query(max_length=200)] = None) -> dict[str, Any]:
    application = get_app()
    index = application.ensure_glossary()
    entries = index.compact()
    if application.active_pair.target.code == "ko":
        for bucket in entries.values():
            for item in bucket:
                if not item.get("reading"):
                    romanized = korean_reading_aid(str(item.get("term") or ""))
                    if romanized:
                        item["reading"] = romanized
    if slug:
        lex_entries = article_lexicon_entries(
            application.library,
            application.lexicons,
            application.active_pair.id,
            slug,
            exclude_keys=set(entries.keys()),
        )
        entries.update(lex_entries)
        return {"entries": entries, "count": len(index), "lexicon_count": len(lex_entries)}
    return {"entries": entries, "count": len(index)}


@router.get("/api/glossary/article/{slug}", response_model=ArticleGlossaryResponse)
def article_glossary(slug: str) -> dict[str, Any]:
    """Return article-scoped offline lexicon entries and deterministic IPA map for ``slug``."""
    application = get_app()
    pair = application.pair_for_slug(slug)
    index = application.ensure_glossary(pair=pair)
    compact_keys = index.compact_keys()
    lex_entries = article_lexicon_entries(
        application.library,
        application.lexicons,
        pair.id,
        slug,
        exclude_keys=compact_keys,
    )
    index_entries = getattr(index, "entries", None) or {}
    is_cross_pair = pair.id != application.active_pair.id
    if is_cross_pair:
        glossary_article = article_glossary_entries(
            application.library,
            slug,
            pair,
            index_entries,
        )
        entries: dict[str, list[dict[str, Any]]] = dict(lex_entries)
        for key, items in glossary_article.items():
            entries[key] = [*items, *entries[key]] if key in entries else items
        ipa_glossary: dict[str, list[Any]] = {}
    else:
        entries = lex_entries
        ipa_glossary = index_entries
    ipa_map = article_ipa_map(
        application.library,
        slug,
        pair,
        ipa_glossary,
        entries,
    )
    base_entries = article_base_lexicon_entries(
        application.library,
        application.lexicons,
        pair.id,
        slug,
    )
    return {
        "slug": slug,
        "entries": entries,
        "base_entries": base_entries,
        "count": len(entries),
        "ipa": ipa_map,
    }


@router.get("/api/lookups", response_model=LookupsResponse)
def lookups(minimum: int = Query(default=2, ge=1, le=1000)) -> dict[str, Any]:
    application = get_app()
    pair = application.active_pair
    return {
        "words": application.store.frequent_lookups(
            minimum=minimum, skip=pair.combined_stopwords, language_pair=pair.id
        )
    }


@router.post("/api/word/save", response_model=SaveWordResponse)
def save_word(body: SaveWordBody) -> dict[str, Any]:
    application = get_app()
    pair = application.pair_for_slug(body.article_slug)
    pair_id = pair.id
    resolved_ipa = resolve_surface_ipa(
        body.ipa,
        term=body.term,
        target_code=pair.target.code,
        allow_fallback=True,
    )
    raw_runs = [run.model_dump() for run in body.context_runs] if body.context_runs else None
    hydrated_context, hydrated_runs = hydrate_context_and_runs(
        application.library,
        article_slug=body.article_slug,
        term=body.term,
        context=body.context,
        context_runs=raw_runs,
    )
    word = application.store.add_word(
        term=body.term, gloss=body.gloss, lemma=body.lemma, pos=body.pos,
        note=body.note, reading=body.reading, hanja=body.hanja,
        ipa=resolved_ipa, pronunciation_note=body.pronunciation_note,
        article_slug=body.article_slug, context=hydrated_context,
        context_runs=hydrated_runs,
        language_pair=pair_id,
    )
    return {"word": word, "total": application.store.word_count(language_pair=pair_id)}


@router.get("/api/words", response_model=WordsListResponse, response_model_exclude_unset=True)
def words(
    search: Annotated[str | None, Query(max_length=200)] = None,
    stage: Annotated[Literal["all", "new", "learning", "young", "mature"] | None, Query()] = None,
    sort: Annotated[Literal["recent", "alpha", "due", "stuck"] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=DECK_PAGE_LIMIT)] = DECK_PAGE_LIMIT,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    include_preview: bool = True,
) -> dict[str, Any]:
    application = get_app()
    return list_deck_words(
        application.store,
        application.library,
        pair_id=application.active_pair.id,
        search=search,
        stage=stage,
        sort=sort,
        limit=limit,
        offset=offset,
        include_preview=include_preview,
        max_limit=DECK_PAGE_LIMIT,
    )


@router.patch("/api/word/{word_id}", response_model=UpdateWordResponse)
def update_word(word_id: Annotated[int, Path(ge=1)], body: UpdateWordBody) -> dict[str, Any]:
    application = get_app()
    existing = application.store.get_word(word_id, include_preview=False)
    if existing is None:
        raise HTTPException(404, f"no word {word_id}")
    raw_changes = body.model_dump(exclude_unset=True)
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
    if changes:
        application.store.update_word(word_id, **changes)
    updated = application.store.get_word(word_id, include_preview=False)
    if updated is None:
        raise HTTPException(404, f"no word {word_id}")
    slug = updated.get("article_slug") or ""
    entry = application.library.get(slug) if slug else None
    updated["article_title"] = entry.article.title if entry is not None else ""
    return {"word": updated}


@router.delete("/api/word/{word_id}", response_model=OkResponse)
def delete_word(word_id: Annotated[int, Path(ge=1)]) -> dict[str, Any]:
    if not get_app().store.delete_word(word_id):
        raise HTTPException(404, f"no word {word_id}")
    return {"ok": True}


@router.get(
    "/api/export.csv",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "CSV export of saved vocabulary.",
            "content": {"text/csv": {"schema": {"type": "string"}}},
        }
    },
)
def export_csv() -> StreamingResponse:
    application = get_app()
    pair = application.active_pair
    rows = application.store.export_rows(language_pair=pair.id)
    content = format_vocabulary_csv(
        rows,
        target_name=pair.target.name,
        base_name=pair.base.name,
    )
    return StreamingResponse(
        iter([content]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="diglot-vocabulary.csv"'},
    )


@router.get("/api/vocabulary-index", response_model=VocabularyIndexResponse)
def vocabulary_index() -> dict[str, Any]:
    application = get_app()
    pair_id = application.active_pair.id
    index = application.library.vocabulary_index(pair_id=pair_id)
    known = application.store.known_terms(language_pair=pair_id)
    return {"by_article": build_vocabulary_index(index, known)}


@router.get("/api/review", response_model=ReviewQueueResponse)
def review_queue(
    limit: int = Query(default=40, ge=1, le=200),
    new: int = Query(default=12, ge=0, le=200),
) -> dict[str, Any]:
    application = get_app()
    pair_id = application.active_pair.id
    cards = enrich_review_cards(
        application.store.due_cards(limit=limit, include_new=new, language_pair=pair_id),
        application.library,
    )
    return {
        "cards": cards,
        "due": application.store.due_count(language_pair=pair_id),
        "new_ready": application.store.new_ready_count(language_pair=pair_id),
        "total_words": application.store.word_count(language_pair=pair_id),
    }


@router.post("/api/review/undo", response_model=UndoReviewResponse)
def undo_review(body: UndoReviewBody) -> dict[str, Any]:
    application = get_app()
    result = application.store.undo_review(body.review_id, with_status=True)
    if result.status is UndoReviewStatus.NOT_LATEST:
        raise HTTPException(409, "only the latest review for a card can be undone")
    if result.status is UndoReviewStatus.NOT_FOUND or result.card is None:
        raise HTTPException(404, f"no review {body.review_id}")
    hydrate_card_context(result.card, application.library)
    return {
        "ok": True,
        "card": result.card,
        "due": application.store.due_count(language_pair=application.active_pair.id),
    }


@router.post("/api/review/cloze", response_model=ReviewClozeResponse)
def review_cloze(body: ClozeBody) -> dict[str, Any]:
    application = get_app()
    return resolve_review_cloze(
        application.store,
        word=body.word,
        sentence=body.sentence,
        pair_id=application.active_pair.id,
        lookup_tutor=application.lookup_tutor,
        tutor=application.tutor,
    )


@router.post("/api/review/{card_id}", response_model=ReviewResultResponse)
def submit_review(card_id: Annotated[int, Path(ge=1)], body: ReviewBody) -> dict[str, Any]:
    application = get_app()
    try:
        return application.store.review_card(card_id, body.rating, elapsed_ms=body.elapsed_ms)
    except KeyError:
        raise HTTPException(404, f"no card {card_id}") from None

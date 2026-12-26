"""Vocabulary deck, lookups, glossary, CSV export, and SRS review routes."""

from __future__ import annotations

import csv
import hashlib
import io
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Path, Query
from fastapi.responses import StreamingResponse

from ... import vocab
from ...languages import (
    deterministic_ipa,
    get_pair_or_default,
    has_deterministic_ipa,
    resolve_surface_ipa,
)
from ...llm import LLMError
from ...runtime import DECK_PAGE_LIMIT
from ...services.vocabulary import article_lexicon_entries, list_deck_words
from ...storage import UndoReviewStatus
from ...tutor import cache_key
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

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")
_CSV_FORMULA_TRIGGERS = ("=", "+", "-", "@")
_CLOZE_MISS_TTL_SECONDS = 86_400


def _article_ipa_map(
    application: Any,
    slug: str,
    pair: Any,
    glossary_entries: dict[str, list[Any]],
    lex_entries: dict[str, list[dict[str, Any]]],
) -> dict[str, str]:
    """Build deterministic IPA fallback map for all target tokens lacking IPA in glossary/lexicon."""
    lib_entry = application.library.get(slug)
    if lib_entry is None:
        return {}
    article = lib_entry.article
    target = pair.target
    target_code = getattr(article, "target_lang", target.code)
    if not has_deterministic_ipa(target.code):
        return {}

    ipa_map: dict[str, str] = {}
    seen: set[str] = set()
    for block in article.blocks:
        for span in block.spans:
            if span.lang != target_code:
                continue
            for token in target.tokenize(span.text):
                folded = target.fold(token)
                if not folded:
                    continue
                key = f"w:{folded}"
                if key in seen:
                    continue
                seen.add(key)
                if any(
                    (entry.get("ipa") if isinstance(entry, dict) else getattr(entry, "ipa", None))
                    for entry in glossary_entries.get(key, ())
                ):
                    continue
                if any(entry.get("ipa") for entry in lex_entries.get(key, ())):
                    continue
                det = deterministic_ipa(token, target.code)
                if det:
                    ipa_map[key] = det
    return ipa_map


def _csv_safe(value: Any) -> str:
    """Neutralize spreadsheet formula prefixes (CSV injection defense)."""
    text = str(value or "")
    if text and (
        text[0] in _CSV_FORMULA_PREFIXES
        or text.lstrip().startswith(_CSV_FORMULA_TRIGGERS)
    ):
        return "'" + text
    return text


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
        application.active_pair.id,
        slug,
        exclude_keys=compact_keys,
    )
    ipa_map = _article_ipa_map(application, slug, pair, getattr(index, "entries", None) or {}, lex_entries)
    return {"slug": slug, "entries": lex_entries, "count": len(lex_entries), "ipa": ipa_map}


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
    word = application.store.add_word(
        term=body.term, gloss=body.gloss, lemma=body.lemma, pos=body.pos,
        note=body.note, reading=body.reading, hanja=body.hanja,
        ipa=resolved_ipa, pronunciation_note=body.pronunciation_note,
        article_slug=body.article_slug, context=body.context,
        context_runs=[run.model_dump() for run in body.context_runs] if body.context_runs else None,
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
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        pair.target.name, pair.base.name, "Part of speech",
        "Context", "Article", "Interval (days)", "Stability", "Difficulty",
        "IPA", "Pronunciation note", "Reading", "Hanja",
    ])
    for row in rows:
        writer.writerow([
            _csv_safe(row["term"]),
            _csv_safe(row["gloss"] or ""),
            _csv_safe(row["pos"] or ""),
            _csv_safe(row["context"] or ""),
            _csv_safe(row["article_slug"] or ""),
            f"{row['interval_days'] or 0:.1f}",
            f"{row['stability'] or 0:.2f}",
            f"{row['difficulty'] or 0:.2f}",
            _csv_safe(row["ipa"] or ""),
            _csv_safe(row["pronunciation_note"] or ""),
            _csv_safe(row["reading"] or ""),
            _csv_safe(row["hanja"] or ""),
        ])
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="diglot-vocabulary.csv"'},
    )


@router.get("/api/vocabulary-index", response_model=VocabularyIndexResponse)
def vocabulary_index() -> dict[str, Any]:
    application = get_app()
    pair_id = application.active_pair.id
    index = application.library.vocabulary_index(pair_id=pair_id)
    known = application.store.known_terms(language_pair=pair_id)
    out: dict[str, list[dict[str, str]]] = {}
    for key, record in index.items():
        if key not in known:
            continue
        for article_ref in record["articles"]:
            out.setdefault(article_ref["slug"], []).append(
                {"term": record["term"], "gloss": record.get("gloss") or ""}
            )
    return {"by_article": out}


@router.get("/api/review", response_model=ReviewQueueResponse)
def review_queue(
    limit: int = Query(default=40, ge=1, le=200),
    new: int = Query(default=12, ge=0, le=200),
) -> dict[str, Any]:
    application = get_app()
    pair_id = application.active_pair.id
    cards = application.store.due_cards(limit=limit, include_new=new, language_pair=pair_id)
    for card in cards:
        if card.get("context"):
            continue
        entry = application.library.get(card.get("article_slug") or "")
        if entry is not None:
            card["context"] = entry.article.context_for(card["term"])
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
    return {
        "ok": True,
        "card": result.card,
        "due": application.store.due_count(language_pair=application.active_pair.id),
    }


@router.post("/api/review/cloze", response_model=ReviewClozeResponse)
def review_cloze(body: ClozeBody) -> dict[str, Any]:
    application = get_app()
    word = body.word.strip()
    sentence = body.sentence.strip()

    pair_id = application.active_pair.id
    digest = hashlib.sha1(sentence.encode("utf-8")).hexdigest()[:16]
    key = cache_key("cloze", vocab.fold(word), digest, pair=pair_id)
    cached = application.store.cache_get(key)
    if isinstance(cached, dict) and "sentence" in cached:
        if cached["sentence"] is not None:
            return {"sentence": cached["sentence"], "cached": True}
        fresh_miss = application.store.cache_get(key, max_age_seconds=_CLOZE_MISS_TTL_SECONDS)
        if isinstance(fresh_miss, dict) and "sentence" in fresh_miss:
            return {"sentence": None, "cached": True}

    tutor = application.lookup_tutor or application.tutor
    if tutor is None:
        return {"sentence": None, "cached": False}

    if hasattr(tutor, "cloze_candidates_result"):
        outcome = tutor.cloze_candidates_result(word=word, sentence=sentence)
        if outcome.error:
            return {"sentence": None, "cached": False}
        blanked = outcome.sentence
    else:
        try:
            blanked = tutor.cloze_candidates(word=word, sentence=sentence)
        except LLMError:
            return {"sentence": None, "cached": False}

    application.store.cache_put(key, {"sentence": blanked})
    return {"sentence": blanked, "cached": False}


@router.post("/api/review/{card_id}", response_model=ReviewResultResponse)
def submit_review(card_id: Annotated[int, Path(ge=1)], body: ReviewBody) -> dict[str, Any]:
    application = get_app()
    try:
        return application.store.review_card(card_id, body.rating, elapsed_ms=body.elapsed_ms)
    except KeyError:
        raise HTTPException(404, f"no card {card_id}") from None

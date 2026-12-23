"""Vocabulary deck, lookups, glossary, CSV export, and SRS review routes."""

from __future__ import annotations

import csv
import hashlib
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from ... import vocab
from ...languages import deterministic_ipa, get_pair_or_default, resolve_surface_ipa
from ...runtime import DECK_PAGE_LIMIT
from ...storage.vocabulary import UndoReviewStatus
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

router = APIRouter()

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")
_CSV_FORMULA_TRIGGERS = ("=", "+", "-", "@")


def _csv_safe(value: Any) -> str:
    """Neutralize spreadsheet formula prefixes (CSV injection defense)."""
    text = str(value or "")
    if text and (
        text[0] in _CSV_FORMULA_PREFIXES
        or text.lstrip().startswith(_CSV_FORMULA_TRIGGERS)
    ):
        return "'" + text
    return text


def _pair_id_for_slug(application: Any, slug: str | None) -> str:
    if slug:
        entry = application.library.get(slug)
        if entry is not None:
            art_pair = getattr(entry.article, "language_pair", None)
            if art_pair:
                return get_pair_or_default(art_pair).id
    return application.active_pair.id


@router.post("/api/word/lookup", response_model=WordLookupResponse)
def lookup(body: LookupWordBody) -> dict[str, Any]:
    application = get_app()
    term = body.term.strip()
    if not term:
        raise HTTPException(400, "term is required")

    pair = application.pair_for_slug(body.slug, pair=body.pair)
    pair_id = pair.id
    data = application.resolve_word(
        term, body.sentence, body.slug, deep=body.deep, fresh=body.fresh, pair=pair, log_lookup=True
    )
    lemma = str(data.get("lemma") or term)
    data["looked_up_before"] = application.store.lookup_count(lemma, language_pair=pair_id)
    return data


def _article_lexicon_entries(
    application: Any,
    slug: str,
    *,
    exclude_keys: set[str] | frozenset[str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Resolve uncovered target-language words in ``slug`` via the offline SQLite lexicon."""
    lib_entry = application.library.get(slug)
    if lib_entry is None:
        return {}
    article = lib_entry.article
    pair = get_pair_or_default(getattr(article, "language_pair", application.active_pair.id))
    target = pair.target
    target_code = getattr(article, "target_lang", target.code)

    tokens: list[str] = []
    folded_to_token: dict[str, str] = {}
    for block in article.blocks:
        for span in block.spans:
            if span.lang != target_code:
                continue
            for token in target.tokenize(span.text):
                folded = target.fold(token)
                if not folded or len(folded) < target.min_word_length or folded in folded_to_token:
                    continue
                if exclude_keys and f"w:{folded}" in exclude_keys:
                    continue
                folded_to_token[folded] = token
                tokens.append(token)

    if not tokens:
        return {}
    hits = application.lexicons.lookup_many(tokens, pair=pair)
    out: dict[str, list[dict[str, Any]]] = {}
    for key, entry in hits.items():
        payload = entry.to_dict()
        if not payload.get("ipa"):
            surface = folded_to_token.get(key[2:]) if key.startswith("w:") else None
            det = deterministic_ipa(surface or entry.term, target.code)
            if det:
                payload["ipa"] = det
        out[key] = [payload]
    return out


@router.get("/api/glossary", response_model=GlossaryResponse, response_model_exclude_unset=True)
def glossary(slug: str | None = None) -> dict[str, Any]:
    application = get_app()
    index = application.ensure_glossary()
    entries = index.compact()
    if slug:
        lex_entries = _article_lexicon_entries(
            application, slug, exclude_keys=set(entries.keys())
        )
        entries.update(lex_entries)
        return {"entries": entries, "count": len(index), "lexicon_count": len(lex_entries)}
    return {"entries": entries, "count": len(index)}


@router.get("/api/glossary/article/{slug}", response_model=ArticleGlossaryResponse)
def article_glossary(slug: str) -> dict[str, Any]:
    """Return article-scoped offline lexicon entries for uncovered words in ``slug``."""
    application = get_app()
    pair = application.pair_for_slug(slug)
    index = application.ensure_glossary(pair=pair)
    compact_keys = index.compact_keys()
    lex_entries = _article_lexicon_entries(application, slug, exclude_keys=compact_keys)
    return {"slug": slug, "entries": lex_entries, "count": len(lex_entries)}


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
    pair_id = _pair_id_for_slug(application, body.article_slug)
    pair = get_pair_or_default(pair_id)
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
    search: str | None = None,
    stage: str | None = None,
    sort: str | None = None,
    limit: int = DECK_PAGE_LIMIT,
    offset: int = 0,
    include_preview: bool = True,
) -> dict[str, Any]:
    application = get_app()
    pair_id = application.active_pair.id
    page_limit = max(1, min(int(limit), DECK_PAGE_LIMIT))
    page_offset = max(0, int(offset))
    stage_filter = (stage or "").strip().lower() or None
    if stage_filter == "all":
        stage_filter = None
    sort_mode = (sort or "").strip().lower()
    if sort_mode not in {"recent", "alpha", "due", "stuck"}:
        sort_mode = "recent"
    titles = {
        entry.article.slug: entry.article.title
        for entry in application.library.all(pair_id=pair_id)
    }
    query = vocab.fold((search or "").strip())
    matching_slugs = (
        [slug for slug, title in titles.items() if query in vocab.fold(title)]
        if query
        else None
    )
    rows = application.store.list_words(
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
        application.store.attach_previews(rows)

    total = application.store.word_count(language_pair=pair_id)
    stages = application.store.stage_counts(
        search=query or None, article_slugs=matching_slugs, language_pair=pair_id
    )
    matched = (
        stages.get(stage_filter, 0)
        if stage_filter
        else sum(stages.values())
    )
    return {
        "words": rows,
        "total": total,
        "limit": page_limit,
        "offset": page_offset,
        "matched": matched,
        "stages": stages,
    }


@router.patch("/api/word/{word_id}", response_model=UpdateWordResponse)
def update_word(word_id: int, body: UpdateWordBody) -> dict[str, Any]:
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
def delete_word(word_id: int) -> dict[str, Any]:
    get_app().store.delete_word(word_id)
    return {"ok": True}


@router.get("/api/export.csv")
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
    result = application.store.vocab.undo_review(body.review_id, with_status=True)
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
        return {"sentence": cached["sentence"], "cached": True}

    tutor = application.lookup_tutor or application.tutor
    if tutor is None:
        return {"sentence": None, "cached": False}

    blanked = tutor.cloze_candidates(word=word, sentence=sentence)
    application.store.cache_put(key, {"sentence": blanked})
    return {"sentence": blanked, "cached": False}


@router.post("/api/review/{card_id}", response_model=ReviewResultResponse)
def submit_review(card_id: int, body: ReviewBody) -> dict[str, Any]:
    application = get_app()
    try:
        return application.store.review_card(card_id, body.rating, elapsed_ms=body.elapsed_ms)
    except KeyError:
        raise HTTPException(404, f"no card {card_id}") from None

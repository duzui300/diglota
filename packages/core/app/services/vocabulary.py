"""Vocabulary deck query orchestration, article IPA/lexicon helpers, and cloze resolution."""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Iterable, Mapping
from typing import Any

from .. import vocab
from ..cache_keys import cache_key
from ..glossary import SURFACE_AID_FIELDS, is_exact_surface
from ..languages import (
    arabic_has_tashkeel,
    arabic_transliterate,
    deterministic_ipa,
    deterministic_pronunciation_note,
    get_pair,
    get_pair_or_default,
    has_deterministic_ipa,
    korean_reading_aid,
)
from ..lexicon import LexiconManager
from ..library import Library
from ..llm import LLMError
from ..store import Store

_VALID_SORT_MODES = frozenset({"recent", "alpha", "due", "stuck"})
_CLOZE_MISS_TTL_SECONDS = 86_400
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")
_CSV_FORMULA_TRIGGERS = ("=", "+", "-", "@")


def csv_safe(value: Any) -> str:
    """Neutralize spreadsheet formula prefixes (CSV injection defense)."""
    text = str(value or "")
    if text and (
        text[0] in _CSV_FORMULA_PREFIXES
        or text.lstrip().startswith(_CSV_FORMULA_TRIGGERS)
    ):
        return "'" + text
    return text


def format_vocabulary_csv(
    rows: Iterable[Any],
    *,
    target_name: str,
    base_name: str,
) -> str:
    """Serialize exported vocabulary rows into a formula-safe CSV string."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        target_name, base_name, "Part of speech",
        "Context", "Article", "Interval (days)", "Stability", "Difficulty",
        "IPA", "Pronunciation note", "Reading", "Hanja",
    ])
    for row in rows:
        writer.writerow([
            csv_safe(row["term"]),
            csv_safe(row["gloss"] or ""),
            csv_safe(row["pos"] or ""),
            csv_safe(row["context"] or ""),
            csv_safe(row["article_slug"] or ""),
            f"{row['interval_days'] or 0:.1f}",
            f"{row['stability'] or 0:.2f}",
            f"{row['difficulty'] or 0:.2f}",
            csv_safe(row["ipa"] or ""),
            csv_safe(row["pronunciation_note"] or ""),
            csv_safe(row["reading"] or ""),
            csv_safe(row["hanja"] or ""),
        ])
    return buffer.getvalue()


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


def hydrate_context_and_runs(
    library: Any,
    *,
    article_slug: str | None,
    term: str,
    context: str | None,
    context_runs: list[dict[str, str]] | None,
) -> tuple[str | None, list[dict[str, str]] | None]:
    """Hydrate missing context and/or bilingual ``context_runs`` from the source article."""
    slug = (article_slug or "").strip()
    has_context = bool((context or "").strip())
    runs = context_runs if context_runs else None
    if not slug or (has_context and runs):
        return context, runs
    entry = library.get(slug)
    if entry is None:
        return context, runs
    if not has_context:
        derived_context, derived_runs = entry.article.context_with_runs_for(term)
        return derived_context or context, runs or derived_runs
    derived_runs = entry.article.context_runs_for(context or "")
    return context, derived_runs or runs


def hydrate_card_context(card: dict[str, Any], library: Any) -> None:
    """In-place backfill of missing ``context`` / ``context_runs`` on a review card."""
    hydrated_context, hydrated_runs = hydrate_context_and_runs(
        library,
        article_slug=card.get("article_slug"),
        term=str(card.get("term") or ""),
        context=card.get("context"),
        context_runs=card.get("context_runs"),
    )
    if hydrated_context and not (card.get("context") or "").strip():
        card["context"] = hydrated_context
    if hydrated_runs and not card.get("context_runs"):
        card["context_runs"] = hydrated_runs


def enrich_review_cards(cards: list[dict[str, Any]], library: Any) -> list[dict[str, Any]]:
    """Backfill missing context and bilingual runs across a list of review cards."""
    for card in cards:
        hydrate_card_context(card, library)
    return cards


def _collect_uncovered_article_tokens(
    article: Any,
    *,
    target: Any,
    target_code: str,
    exclude_keys: set[str] | frozenset[str] | None = None,
    apply_min_length: bool = True,
) -> tuple[list[str], dict[str, str]]:
    tokens: list[str] = []
    folded_to_token: dict[str, str] = {}
    min_len = target.min_word_length if apply_min_length else 1
    for block in article.blocks:
        for span in block.spans:
            if span.lang != target_code:
                continue
            for token in target.tokenize(span.text):
                folded = target.fold(token)
                if not folded or len(folded) < min_len or folded in folded_to_token:
                    continue
                if exclude_keys and f"w:{folded}" in exclude_keys:
                    continue
                folded_to_token[folded] = token
                tokens.append(token)
    return tokens, folded_to_token


def _apply_arabic_surface_aids(payload: dict[str, Any], surface_term: str) -> None:
    """Populate missing Arabic pronunciation note and vocalized transliteration on ``payload``."""
    raw_note = payload.get("pronunciation_note")
    if not (isinstance(raw_note, str) and raw_note.strip()):
        note = deterministic_pronunciation_note(surface_term, "ar")
        if note:
            payload["pronunciation_note"] = note
    raw_reading = payload.get("reading")
    if not (isinstance(raw_reading, str) and raw_reading.strip()) and arabic_has_tashkeel(surface_term):
        translit = arabic_transliterate(surface_term)
        if translit:
            payload["reading"] = translit


def _apply_korean_surface_aids(payload: dict[str, Any], surface_term: str) -> None:
    """Populate missing Korean Revised Romanization reading on ``payload``."""
    raw_reading = payload.get("reading")
    if not (isinstance(raw_reading, str) and raw_reading.strip()):
        romanized = korean_reading_aid(surface_term)
        if romanized:
            payload["reading"] = romanized


def _fill_korean_reading_entries(
    out: dict[str, list[dict[str, Any]]],
    folded_to_token: Mapping[str, str],
) -> None:
    """Synthesize deterministic Korean romanization entries for Hangul tokens absent from ``out``."""
    for folded, token in folded_to_token.items():
        key = f"w:{folded}"
        if key in out:
            continue
        romanized = korean_reading_aid(token)
        if romanized:
            out[key] = [{"term": token, "gloss": "", "source": "phonetics", "reading": romanized}]


def _format_lexicon_hits(
    hits: Mapping[str, Any],
    folded_to_token: Mapping[str, str],
    *,
    target_code: str,
    include_ipa: bool = True,
) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for key, entry in hits.items():
        payload = entry.to_dict()
        surface = folded_to_token.get(key[2:]) if key.startswith("w:") else None
        exact = is_exact_surface(surface, entry.term) if surface else True
        if not exact:
            for field_name in SURFACE_AID_FIELDS:
                payload.pop(field_name, None)
        surface_term = surface or entry.term
        if include_ipa and not payload.get("ipa"):
            det = deterministic_ipa(surface_term, target_code)
            if det:
                payload["ipa"] = det
        if target_code == "ar":
            _apply_arabic_surface_aids(payload, surface_term)
        elif target_code == "ko":
            _apply_korean_surface_aids(payload, surface_term)
        out[key] = [payload]
    return out


def _has_active_base_ruby_aid(pair: Any) -> bool:
    return any(
        getattr(aid, "kind", None) == "ruby" and getattr(aid, "applies_to", None) in ("base", "both")
        for aid in getattr(pair.base, "reading_aids", ())
    )


def article_lexicon_entries(
    library: Library,
    lexicons: LexiconManager,
    active_pair_id: str,
    slug: str,
    *,
    exclude_keys: set[str] | frozenset[str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Resolve uncovered target-language words in ``slug`` via the offline SQLite lexicon."""
    lib_entry = library.get(slug)
    if lib_entry is None:
        return {}
    article = lib_entry.article
    pair = get_pair_or_default(getattr(article, "language_pair", active_pair_id))
    target = pair.target
    target_code = getattr(article, "target_lang", target.code)

    tokens, folded_to_token = _collect_uncovered_article_tokens(
        article,
        target=target,
        target_code=target_code,
        exclude_keys=exclude_keys,
    )
    hits = lexicons.lookup_many(tokens, pair=pair) if tokens else {}
    out = _format_lexicon_hits(hits, folded_to_token, target_code=target.code, include_ipa=True)
    if target.code == "ko":
        _all_ko_tokens, all_ko_folded = _collect_uncovered_article_tokens(
            article,
            target=target,
            target_code=target_code,
            exclude_keys=exclude_keys,
            apply_min_length=False,
        )
        _fill_korean_reading_entries(out, all_ko_folded)
    return out


def article_base_lexicon_entries(
    library: Library,
    lexicons: LexiconManager,
    active_pair_id: str,
    slug: str,
) -> dict[str, list[dict[str, Any]]]:
    """Resolve base-language tokens in ``slug`` via the reverse pair's offline SQLite lexicon."""
    lib_entry = library.get(slug)
    if lib_entry is None:
        return {}
    article = lib_entry.article
    pair = get_pair_or_default(getattr(article, "language_pair", active_pair_id))
    if not _has_active_base_ruby_aid(pair):
        return {}

    base = pair.base
    base_code = getattr(article, "base_lang", base.code)
    try:
        reverse_pair = get_pair(f"{pair.target.code}-{pair.base.code}")
    except KeyError:
        reverse_pair = None

    out: dict[str, list[dict[str, Any]]] = {}
    if reverse_pair is not None:
        tokens, folded_to_token = _collect_uncovered_article_tokens(
            article,
            target=base,
            target_code=base_code,
            exclude_keys=None,
        )
        if tokens:
            hits = lexicons.lookup_many(tokens, pair=reverse_pair)
            out = _format_lexicon_hits(hits, folded_to_token, target_code=base.code, include_ipa=False)

    if base.code == "ko":
        _all_base_tokens, all_base_folded = _collect_uncovered_article_tokens(
            article,
            target=base,
            target_code=base_code,
            exclude_keys=None,
            apply_min_length=False,
        )
        _fill_korean_reading_entries(out, all_base_folded)
    return out


def article_glossary_entries(
    library: Library,
    slug: str,
    pair: Any,
    glossary_entries: dict[str, list[Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Collect compact target-pair glossary entries for words appearing in ``slug``."""
    lib_entry = library.get(slug)
    if lib_entry is None or not glossary_entries:
        return {}
    article = lib_entry.article
    target = pair.target
    target_code = getattr(article, "target_lang", target.code)
    _tokens, folded_to_token = _collect_uncovered_article_tokens(
        article,
        target=target,
        target_code=target_code,
        exclude_keys=None,
        apply_min_length=False,
    )
    candidate_keys = [f"w:{folded}" for folded in folded_to_token]
    for focus in article.focus_pairs():
        folded_focus = target.fold(focus.es)
        if folded_focus:
            key = f"w:{folded_focus}"
            if key not in candidate_keys:
                candidate_keys.append(key)

    out: dict[str, list[dict[str, Any]]] = {}
    for key in candidate_keys:
        bucket = glossary_entries.get(key)
        if not bucket:
            continue
        ordered = sorted(
            bucket,
            key=lambda item: (
                0
                if (item.get("article") if isinstance(item, dict) else getattr(item, "article", None))
                == slug
                else 1
            ),
        )
        formatted: list[dict[str, Any]] = []
        for item in ordered:
            item_dict = dict(item) if isinstance(item, dict) else item.to_dict()
            if target.code == "ar":
                item_term = str(item_dict.get("term") or "")
                if item_term:
                    _apply_arabic_surface_aids(item_dict, item_term)
            elif target.code == "ko":
                item_term = str(item_dict.get("term") or "")
                if item_term:
                    _apply_korean_surface_aids(item_dict, item_term)
            formatted.append(item_dict)
        out[key] = formatted
    return out


def article_ipa_map(
    library: Library,
    slug: str,
    pair: Any,
    glossary_entries: dict[str, list[Any]],
    lex_entries: dict[str, list[dict[str, Any]]],
) -> dict[str, str]:
    """Build deterministic IPA fallback map for all target tokens lacking IPA in glossary/lexicon."""
    lib_entry = library.get(slug)
    if lib_entry is None:
        return {}
    article = lib_entry.article
    target = pair.target
    target_code = getattr(article, "target_lang", target.code)
    if not has_deterministic_ipa(target.code):
        return {}

    _tokens, folded_to_token = _collect_uncovered_article_tokens(
        article,
        target=target,
        target_code=target_code,
        exclude_keys=None,
        apply_min_length=False,
    )
    ipa_map: dict[str, str] = {}
    for folded, token in folded_to_token.items():
        key = f"w:{folded}"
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


def resolve_review_cloze(
    store: Store,
    *,
    word: str,
    sentence: str,
    pair_id: str,
    lookup_tutor: Any = None,
    tutor: Any = None,
) -> dict[str, Any]:
    """Generate or fetch a cached cloze-blanked review sentence for ``word`` in ``sentence``."""
    clean_word = word.strip()
    clean_sentence = sentence.strip()

    digest = hashlib.sha1(clean_sentence.encode("utf-8")).hexdigest()[:16]
    key = cache_key("cloze", vocab.fold(clean_word), digest, pair=pair_id)
    cached = store.cache_get(key)
    if isinstance(cached, dict) and "sentence" in cached:
        raw_surface = cached.get("surface")
        cached_surface = raw_surface.strip() if isinstance(raw_surface, str) and raw_surface.strip() else None
        if cached["sentence"] is not None:
            return {"sentence": cached["sentence"], "surface": cached_surface, "cached": True}
        fresh_miss = store.cache_get(key, max_age_seconds=_CLOZE_MISS_TTL_SECONDS)
        if isinstance(fresh_miss, dict) and "sentence" in fresh_miss:
            return {"sentence": None, "surface": None, "cached": True}

    active_tutor = lookup_tutor or tutor
    if active_tutor is None:
        return {"sentence": None, "surface": None, "cached": False}

    surface: str | None = None
    if hasattr(active_tutor, "cloze_candidates_result"):
        outcome = active_tutor.cloze_candidates_result(word=clean_word, sentence=clean_sentence)
        if outcome.error:
            return {"sentence": None, "surface": None, "cached": False}
        blanked = outcome.sentence
        raw_surface = getattr(outcome, "surface", None)
        if isinstance(raw_surface, str) and raw_surface.strip():
            surface = raw_surface.strip()
    else:
        try:
            blanked = active_tutor.cloze_candidates(word=clean_word, sentence=clean_sentence)
        except LLMError:
            return {"sentence": None, "surface": None, "cached": False}

    cache_payload: dict[str, Any] = {"sentence": blanked}
    if surface is not None:
        cache_payload["surface"] = surface
    store.cache_put(key, cache_payload)
    return {"sentence": blanked, "surface": surface, "cached": False}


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
    page_limit = max(1, min(int(limit), max_limit))
    page_offset = max(0, int(offset))
    stage_filter = (stage or "").strip().lower() or None
    if stage_filter == "all":
        stage_filter = None
    sort_mode = (sort or "").strip().lower()
    if sort_mode not in _VALID_SORT_MODES:
        sort_mode = "recent"

    titles = {
        entry.article.slug: entry.article.title
        for entry in library.all(pair_id=pair_id)
    }
    query = vocab.fold((search or "").strip())
    matching_slugs = (
        [slug for slug, title in titles.items() if query in vocab.fold(title)]
        if query
        else None
    )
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

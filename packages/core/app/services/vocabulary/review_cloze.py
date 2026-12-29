"""Review card context hydration and LLM cloze caching."""

from __future__ import annotations

import hashlib
from typing import Any

from ... import vocab
from ...cache_keys import cache_key
from ...llm import LLMError
from ...store import Store

_CLOZE_MISS_TTL_SECONDS = 86_400


def _hydrate_from_article(
    article: Any,
    *,
    term: str,
    context: str | None,
    has_context: bool,
    runs: list[dict[str, str]] | None,
) -> tuple[str | None, list[dict[str, str]] | None]:
    if not has_context:
        derived_context, derived_runs = article.context_with_runs_for(term)
        return derived_context or context, runs or derived_runs
    derived_runs = article.context_runs_for(context or "")
    return context, derived_runs or runs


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
    runs = context_runs or None
    if not slug or (has_context and runs):
        return context, runs
    entry = library.get(slug)
    if entry is None:
        return context, runs
    return _hydrate_from_article(
        entry.article,
        term=term,
        context=context,
        has_context=has_context,
        runs=runs,
    )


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


def _normalize_surface(raw: Any) -> str | None:
    if isinstance(raw, str):
        cleaned = raw.strip()
        if cleaned:
            return cleaned
    return None


def _lookup_cached_cloze(store: Store, key: str) -> dict[str, Any] | None:
    cached = store.cache_get(key)
    if not isinstance(cached, dict) or "sentence" not in cached:
        return None
    if cached["sentence"] is not None:
        return {
            "sentence": cached["sentence"],
            "surface": _normalize_surface(cached.get("surface")),
            "cached": True,
        }
    fresh_miss = store.cache_get(key, max_age_seconds=_CLOZE_MISS_TTL_SECONDS)
    if isinstance(fresh_miss, dict) and "sentence" in fresh_miss:
        return {"sentence": None, "surface": None, "cached": True}
    return None


def _generate_cloze_from_tutor(
    active_tutor: Any,
    *,
    word: str,
    sentence: str,
) -> tuple[bool, str | None, str | None]:
    if hasattr(active_tutor, "cloze_candidates_result"):
        outcome = active_tutor.cloze_candidates_result(word=word, sentence=sentence)
        if outcome.error:
            return False, None, None
        return True, outcome.sentence, _normalize_surface(getattr(outcome, "surface", None))
    try:
        blanked = active_tutor.cloze_candidates(word=word, sentence=sentence)
    except LLMError:
        return False, None, None
    return True, blanked, None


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
    cached_hit = _lookup_cached_cloze(store, key)
    if cached_hit is not None:
        return cached_hit

    active_tutor = lookup_tutor or tutor
    if active_tutor is None:
        return {"sentence": None, "surface": None, "cached": False}

    ok, blanked, surface = _generate_cloze_from_tutor(
        active_tutor,
        word=clean_word,
        sentence=clean_sentence,
    )
    if not ok:
        return {"sentence": None, "surface": None, "cached": False}

    cache_payload: dict[str, Any] = {"sentence": blanked}
    if surface is not None:
        cache_payload["surface"] = surface
    store.cache_put(key, cache_payload)
    return {"sentence": blanked, "surface": surface, "cached": False}

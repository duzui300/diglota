"""Word lookup resolution, cache layering, single-flight deduplication, and tutor fallback."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from ..glossary import Glossary
from ..languages import LanguagePair, normalize_ipa, spanish_to_ipa
from ..lexicon import LexiconManager
from ..library import Library
from ..llm import LLMError
from ..store import Store
from ..tutor import Tutor, cache_key

log = logging.getLogger("diglot")

DEFAULT_FAILURE_TTL = 180


class LookupService:
    """Resolve word lookups cheapest source first with single-flight tutor deduplication."""

    def __init__(
        self,
        *,
        store: Store,
        library: Library,
        lexicons: LexiconManager,
        get_active_pair: Callable[[], LanguagePair],
        get_lookup_tutor: Callable[[], Tutor | None],
        ensure_glossary: Callable[[], Glossary],
        failure_ttl: int = DEFAULT_FAILURE_TTL,
    ) -> None:
        self._store = store
        self._library = library
        self._lexicons = lexicons
        self._get_active_pair = get_active_pair
        self._get_lookup_tutor = get_lookup_tutor
        self._ensure_glossary = ensure_glossary
        self._failure_ttl = failure_ttl

        self._inflight_lock = threading.Lock()
        self._inflight_lookups: dict[str, tuple[threading.Event, list[dict[str, Any]]]] = {}

    def _cached_lookup(self, key: str, *, allow_failed: bool = True) -> dict[str, Any] | None:
        hit = self._store.cache_get(key)
        if hit is None:
            return None
        if hit.get("failed"):
            if not allow_failed:
                return None
            return self._store.cache_get(key, max_age_seconds=self._failure_ttl)
        return hit

    @staticmethod
    def _apply_surface_ipa(
        payload: dict[str, Any],
        *,
        term: str,
        pair: LanguagePair,
    ) -> dict[str, Any]:
        if "ipa" in payload:
            raw_ipa = payload.get("ipa")
            normalized = normalize_ipa(raw_ipa if isinstance(raw_ipa, str) else None)
            if normalized:
                payload["ipa"] = normalized
            else:
                payload.pop("ipa", None)
        if pair.target.code == "es" and not payload.get("ipa"):
            det = spanish_to_ipa(term)
            if det:
                payload["ipa"] = det
        return payload

    def _from_cache(
        self,
        term: str,
        hit: dict[str, Any],
        *,
        exact_surface: bool,
        pair: LanguagePair,
    ) -> dict[str, Any]:
        if hit.get("failed"):
            out: dict[str, Any] = {
                "term": term,
                "error": "the tutor could not be reached",
                "retryable": True,
                "instant": True,
                "model": False,
            }
            if hit.get("detail"):
                out["detail"] = hit["detail"]
            return out

        cleaned_hit = {k: v for k, v in hit.items() if k != "_surface"}
        out = {"term": term, **cleaned_hit, "instant": True, "model": False}
        if not exact_surface:
            cached_surface = str(hit.get("_surface") or hit.get("display") or hit.get("term") or "").strip()
            term_lower, _ = self._normalize_term(term, pair=pair)
            cached_lower = self._normalize_term(cached_surface, pair=pair)[0] if cached_surface else ""
            if not cached_lower or cached_lower != term_lower:
                out.pop("ipa", None)
                out.pop("pronunciation_note", None)
        return self._apply_surface_ipa(out, term=term, pair=pair)

    def _normalize_term(self, term: str, *, pair: LanguagePair | None = None) -> tuple[str, str]:
        cleaned = term.strip(" \t\r\n.,;:!?\"'“”‘’()[]¿¡—–-")
        lower = (cleaned or term.strip()).lower()
        folded = (pair or self._get_active_pair()).target.fold(lower)
        return lower, folded

    def resolve_word(
        self,
        term: str,
        sentence: str,
        slug: str | None,
        *,
        deep: bool = False,
        fresh: bool = False,
    ) -> dict[str, Any]:
        """Answer a lookup, cheapest source first."""
        pair = self._get_active_pair()
        if deep:
            return self._ask_tutor(
                term,
                sentence,
                slug,
                preserve_existing_cache=True,
            )

        lower, folded = self._normalize_term(term, pair=pair)
        allow_failed = not fresh

        for key, exact_surface in (
            (cache_key("gloss", term.lower(), pair=pair), True),
            (cache_key("gloss", lower, pair=pair), True),
            (cache_key("gloss", "fold", folded, pair=pair) if folded else "", False),
            (cache_key("gloss", "lemma", folded, pair=pair) if folded else "", False),
        ):
            if not key:
                continue
            hit = self._cached_lookup(key, allow_failed=allow_failed)
            if hit is not None:
                return self._from_cache(term, hit, exact_surface=exact_surface, pair=pair)

        glossary = self._ensure_glossary()
        entry = glossary.lookup(term, article=slug)
        if entry is not None:
            out = {"term": term, **entry.to_dict(), "instant": True, "model": False}
            entry_lower, _ = self._normalize_term(entry.term, pair=pair)
            if entry_lower != lower:
                out.pop("ipa", None)
                out.pop("pronunciation_note", None)
            return self._apply_surface_ipa(out, term=term, pair=pair)

        lex_entry = self._lexicons.lookup(term, pair=pair)
        if lex_entry is not None:
            out = {"term": term, **lex_entry.to_dict(), "instant": True, "model": False}
            return self._apply_surface_ipa(out, term=term, pair=pair)

        for candidate in Glossary.keys_for(term, pair=pair):
            if not candidate.startswith("s:"):
                continue
            stem_hit = self._cached_lookup(
                cache_key("gloss", "stem", candidate[2:], pair=pair),
                allow_failed=allow_failed,
            )
            if stem_hit is not None:
                answer = self._from_cache(term, stem_hit, exact_surface=False, pair=pair)
                answer["note_from"] = "a related form"
                return answer

        return self._ask_tutor(term, sentence, slug)

    def _ask_tutor(
        self,
        term: str,
        sentence: str,
        slug: str | None,
        *,
        preserve_existing_cache: bool = False,
    ) -> dict[str, Any]:
        tutor = self._get_lookup_tutor()
        if tutor is None:
            return {
                "term": term,
                "gloss": None,
                "error": "not in the glossary, and the lookup model is not configured",
            }
        pair = getattr(tutor, "pair", None) or self._get_active_pair()
        lower, folded = self._normalize_term(term, pair=pair)
        flight_key = f"{pair.id}:{lower or folded}:{1 if preserve_existing_cache else 0}"
        leader = False
        with self._inflight_lock:
            existing = self._inflight_lookups.get(flight_key)
            if existing is None:
                event = threading.Event()
                holder: list[dict[str, Any]] = []
                self._inflight_lookups[flight_key] = (event, holder)
                leader = True
            else:
                event, holder = existing

        if not leader:
            event.wait(timeout=65)
            if holder:
                return {"term": term, **{k: v for k, v in holder[0].items() if k != "term"}}

        try:
            result = self._run_tutor_lookup(
                tutor,
                term,
                lower,
                folded,
                sentence,
                slug,
                preserve_existing_cache=preserve_existing_cache,
            )
            if leader:
                holder.append(result)
            return result
        finally:
            if leader:
                with self._inflight_lock:
                    self._inflight_lookups.pop(flight_key, None)
                event.set()

    def _run_tutor_lookup(
        self,
        tutor: Tutor,
        term: str,
        lower: str,
        folded: str,
        sentence: str,
        slug: str | None,
        *,
        preserve_existing_cache: bool,
    ) -> dict[str, Any]:
        pair = getattr(tutor, "pair", None) or self._get_active_pair()
        title = ""
        if slug:
            entry = self._library.get(slug)
            title = entry.article.title if entry else ""
        key = cache_key("gloss", term.lower(), pair=pair)
        try:
            data = tutor.gloss_word(word=term, sentence=sentence or term, article_title=title)
        except LLMError as exc:
            detail = str(exc)[:180]
            log.warning("gloss failed for %r: %s", term, detail)
            existing = self._store.cache_get(key) if preserve_existing_cache else None
            if not (existing and not existing.get("failed")):
                self._store.cache_put(key, {"gloss": None, "failed": True, "detail": detail})
            return {
                "term": term,
                "error": "the tutor could not be reached",
                "detail": detail,
                "retryable": True,
            }

        data = self._apply_surface_ipa(dict(data), term=term, pair=pair)
        cached_data = {**data, "_surface": lower}

        self._store.cache_put(key, data)
        if lower != term.lower():
            self._store.cache_put(cache_key("gloss", lower, pair=pair), data)
        if folded:
            self._store.cache_put(cache_key("gloss", "fold", folded, pair=pair), cached_data)
        lemma = str(data.get("lemma") or "").strip()
        if lemma:
            lemma_lower, lemma_folded = self._normalize_term(lemma, pair=pair)
            if lemma_folded:
                lemma_key = cache_key("gloss", "lemma", lemma_folded, pair=pair)
                if lemma_lower == lower:
                    self._store.cache_put(lemma_key, cached_data)
                else:
                    existing_lemma = self._store.cache_get(lemma_key)
                    if not (existing_lemma and not existing_lemma.get("failed")):
                        lemma_data = {
                            k: v for k, v in cached_data.items() if k not in ("ipa", "pronunciation_note")
                        }
                        self._store.cache_put(lemma_key, lemma_data)
        for candidate in Glossary.keys_for(term, pair=pair):
            if candidate.startswith("s:"):
                self._store.cache_put(cache_key("gloss", "stem", candidate[2:], pair=pair), cached_data)
        model_name = getattr(getattr(tutor, "client", None), "model", "")
        out = {"term": term, **data, "instant": False, "model": True}
        if model_name:
            out["model_name"] = model_name
        return out

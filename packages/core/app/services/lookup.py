"""Word lookup resolution, cache layering, single-flight deduplication, and tutor fallback."""

from __future__ import annotations

import inspect
import logging
import threading
from collections.abc import Callable
from typing import Any

from ..glossary import Glossary
from ..languages import LanguagePair, deterministic_ipa, get_pair_or_default, normalize_ipa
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
        ensure_glossary: Callable[..., Glossary],
        get_lookup_tutor_for_pair: Callable[[LanguagePair], Tutor | None] | None = None,
        failure_ttl: int = DEFAULT_FAILURE_TTL,
    ) -> None:
        self._store = store
        self._library = library
        self._lexicons = lexicons
        self._get_active_pair = get_active_pair
        self._get_lookup_tutor = get_lookup_tutor
        self._get_lookup_tutor_for_pair = get_lookup_tutor_for_pair
        self._ensure_glossary = ensure_glossary
        try:
            self._glossary_accepts_pair = len(inspect.signature(ensure_glossary).parameters) > 0
        except (TypeError, ValueError):
            self._glossary_accepts_pair = False
        self._failure_ttl = failure_ttl

        self._inflight_lock = threading.Lock()
        self._inflight_lookups: dict[str, tuple[threading.Event, list[dict[str, Any]]]] = {}

    def _resolve_pair(
        self,
        slug: str | None,
        *,
        pair: LanguagePair | str | None = None,
    ) -> LanguagePair:
        if pair is not None:
            if isinstance(pair, LanguagePair):
                return pair
            if isinstance(pair, str) and pair.strip():
                return get_pair_or_default(pair.strip())
        if slug:
            entry = self._library.get(slug)
            if entry is not None:
                art_pair = getattr(entry.article, "language_pair", None)
                if art_pair:
                    return get_pair_or_default(art_pair)
        return self._get_active_pair()

    def _glossary_for(self, pair: LanguagePair) -> Glossary:
        if self._glossary_accepts_pair and pair.id != self._get_active_pair().id:
            return self._ensure_glossary(pair)
        return self._ensure_glossary()

    def _tutor_for(self, pair: LanguagePair) -> Tutor | None:
        if self._get_lookup_tutor_for_pair is not None:
            return self._get_lookup_tutor_for_pair(pair)
        tutor = self._get_lookup_tutor()
        if tutor is None:
            return None
        if isinstance(tutor, Tutor) and getattr(tutor.pair, "id", None) != pair.id:
            return Tutor(tutor.client, pair=pair)
        return tutor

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
        if not payload.get("ipa"):
            det = deterministic_ipa(term, pair.target.code)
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

    def _log_lookup_result(
        self,
        *,
        term: str,
        result: dict[str, Any],
        sentence: str,
        slug: str | None,
        pair_id: str,
    ) -> None:
        lemma = str(result.get("lemma") or term)
        self._store.log_lookup(
            term=term,
            lemma=lemma,
            gloss=result.get("gloss"),
            article_slug=slug,
            context=sentence or None,
            language_pair=pair_id,
        )

    def resolve_word(
        self,
        term: str,
        sentence: str,
        slug: str | None,
        *,
        deep: bool = False,
        fresh: bool = False,
        pair: LanguagePair | str | None = None,
        log_lookup: bool = False,
    ) -> dict[str, Any]:
        """Answer a lookup, cheapest source first."""
        resolved_pair = self._resolve_pair(slug, pair=pair)
        if deep:
            return self._ask_tutor(
                term,
                sentence,
                slug,
                pair=resolved_pair,
                preserve_existing_cache=True,
                log_lookup=log_lookup,
            )

        lower, folded = self._normalize_term(term, pair=resolved_pair)
        allow_failed = not fresh

        for key, exact_surface in (
            (cache_key("gloss", term.lower(), pair=resolved_pair), True),
            (cache_key("gloss", lower, pair=resolved_pair), True),
            (cache_key("gloss", "fold", folded, pair=resolved_pair) if folded else "", False),
            (cache_key("gloss", "lemma", folded, pair=resolved_pair) if folded else "", False),
        ):
            if not key:
                continue
            hit = self._cached_lookup(key, allow_failed=allow_failed)
            if hit is not None:
                answer = self._from_cache(term, hit, exact_surface=exact_surface, pair=resolved_pair)
                if log_lookup:
                    self._log_lookup_result(
                        term=term, result=answer, sentence=sentence, slug=slug, pair_id=resolved_pair.id
                    )
                return answer

        glossary = self._glossary_for(resolved_pair)
        entry = glossary.lookup(term, article=slug, pair=resolved_pair)
        if entry is not None:
            out = {"term": term, **entry.to_dict(), "instant": True, "model": False}
            entry_lower, _ = self._normalize_term(entry.term, pair=resolved_pair)
            if entry_lower != lower:
                out.pop("ipa", None)
                out.pop("pronunciation_note", None)
            answer = self._apply_surface_ipa(out, term=term, pair=resolved_pair)
            if log_lookup:
                self._log_lookup_result(
                    term=term, result=answer, sentence=sentence, slug=slug, pair_id=resolved_pair.id
                )
            return answer

        lex_entry = self._lexicons.lookup(term, pair=resolved_pair)
        if lex_entry is not None:
            out = {"term": term, **lex_entry.to_dict(), "instant": True, "model": False}
            answer = self._apply_surface_ipa(out, term=term, pair=resolved_pair)
            if log_lookup:
                self._log_lookup_result(
                    term=term, result=answer, sentence=sentence, slug=slug, pair_id=resolved_pair.id
                )
            return answer

        for candidate in Glossary.keys_for(term, pair=resolved_pair):
            if not candidate.startswith("s:"):
                continue
            stem_hit = self._cached_lookup(
                cache_key("gloss", "stem", candidate[2:], pair=resolved_pair),
                allow_failed=allow_failed,
            )
            if stem_hit is not None:
                answer = self._from_cache(term, stem_hit, exact_surface=False, pair=resolved_pair)
                answer["note_from"] = "a related form"
                if log_lookup:
                    self._log_lookup_result(
                        term=term, result=answer, sentence=sentence, slug=slug, pair_id=resolved_pair.id
                    )
                return answer

        return self._ask_tutor(term, sentence, slug, pair=resolved_pair, log_lookup=log_lookup)

    def _ask_tutor(
        self,
        term: str,
        sentence: str,
        slug: str | None,
        *,
        pair: LanguagePair | None = None,
        preserve_existing_cache: bool = False,
        log_lookup: bool = False,
    ) -> dict[str, Any]:
        resolved_pair = pair or self._resolve_pair(slug)
        tutor = self._tutor_for(resolved_pair)
        if tutor is None:
            out = {
                "term": term,
                "gloss": None,
                "error": "not in the glossary, and the lookup model is not configured",
            }
            if log_lookup:
                self._log_lookup_result(
                    term=term, result=out, sentence=sentence, slug=slug, pair_id=resolved_pair.id
                )
            return out
        effective_pair = pair or getattr(tutor, "pair", None) or resolved_pair
        lower, folded = self._normalize_term(term, pair=effective_pair)
        flight_key = f"{effective_pair.id}:{lower or folded}:{1 if preserve_existing_cache else 0}"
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
                follower_result = {"term": term, **{k: v for k, v in holder[0].items() if k != "term"}}
                if log_lookup:
                    self._log_lookup_result(
                        term=term,
                        result=follower_result,
                        sentence=sentence,
                        slug=slug,
                        pair_id=effective_pair.id,
                    )
                return follower_result

        try:
            result = self._run_tutor_lookup(
                tutor,
                term,
                lower,
                folded,
                sentence,
                slug,
                pair=effective_pair,
                preserve_existing_cache=preserve_existing_cache,
                log_lookup=log_lookup,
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
        pair: LanguagePair | None = None,
        preserve_existing_cache: bool,
        log_lookup: bool = False,
    ) -> dict[str, Any]:
        resolved_pair = pair or getattr(tutor, "pair", None) or self._get_active_pair()
        title = ""
        if slug:
            entry = self._library.get(slug)
            title = entry.article.title if entry else ""
        key = cache_key("gloss", term.lower(), pair=resolved_pair)
        try:
            data = tutor.gloss_word(word=term, sentence=sentence or term, article_title=title)
        except LLMError as exc:
            detail = str(exc)[:180]
            log.warning("gloss failed for %r: %s", term, detail)
            error_result = {
                "term": term,
                "error": "the tutor could not be reached",
                "detail": detail,
                "retryable": True,
            }
            with self._store.write():
                existing = self._store.cache_get(key) if preserve_existing_cache else None
                if not (existing and not existing.get("failed")):
                    self._store.cache_put(key, {"gloss": None, "failed": True, "detail": detail})
                if log_lookup:
                    self._log_lookup_result(
                        term=term,
                        result=error_result,
                        sentence=sentence,
                        slug=slug,
                        pair_id=resolved_pair.id,
                    )
            return error_result

        data = self._apply_surface_ipa(dict(data), term=term, pair=resolved_pair)
        cached_data = {**data, "_surface": lower}

        cache_entries: list[tuple[str, Any]] = [(key, data)]
        if lower != term.lower():
            cache_entries.append((cache_key("gloss", lower, pair=resolved_pair), data))
        if folded:
            cache_entries.append((cache_key("gloss", "fold", folded, pair=resolved_pair), cached_data))

        lemma = str(data.get("lemma") or "").strip()
        lemma_key: str | None = None
        lemma_same_surface = False
        if lemma:
            lemma_lower, lemma_folded = self._normalize_term(lemma, pair=resolved_pair)
            if lemma_folded:
                lemma_key = cache_key("gloss", "lemma", lemma_folded, pair=resolved_pair)
                lemma_same_surface = lemma_lower == lower

        for candidate in Glossary.keys_for(term, pair=resolved_pair):
            if candidate.startswith("s:"):
                cache_entries.append(
                    (cache_key("gloss", "stem", candidate[2:], pair=resolved_pair), cached_data)
                )

        model_name = getattr(getattr(tutor, "client", None), "model", "")
        out = {"term": term, **data, "instant": False, "model": True}
        if model_name:
            out["model_name"] = model_name

        with self._store.write():
            if lemma_key is not None:
                if lemma_same_surface:
                    cache_entries.append((lemma_key, cached_data))
                else:
                    existing_lemma = self._store.cache_get(lemma_key)
                    if not (existing_lemma and not existing_lemma.get("failed")):
                        lemma_data = {
                            k: v for k, v in cached_data.items() if k not in ("ipa", "pronunciation_note")
                        }
                        cache_entries.append((lemma_key, lemma_data))
            self._store.cache_put_many(cache_entries)
            if log_lookup:
                self._log_lookup_result(
                    term=term,
                    result=out,
                    sentence=sentence,
                    slug=slug,
                    pair_id=resolved_pair.id,
                )
        return out

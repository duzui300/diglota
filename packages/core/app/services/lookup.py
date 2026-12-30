"""Word lookup resolution, cache layering, single-flight deduplication, and tutor fallback."""

from __future__ import annotations

import inspect
import logging
import threading
from collections.abc import Callable
from typing import Any

from ..glossary import Glossary
from ..languages import (
    LanguagePair,
    arabic_has_tashkeel,
    get_pair_or_default,
)
from ..lexicon import LexiconManager
from ..library import Library
from ..llm import LLMError
from ..store import Store
from ..surface_aids import (
    SURFACE_AID_FIELDS,
    apply_surface_aids,
    is_exact_surface,
    strip_surface_aids,
    strip_surface_punctuation,
)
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
        hit: dict[str, Any] | None = self._store.cache_get(key)
        if hit is None:
            return None
        if hit.get("failed"):
            if not allow_failed:
                return None
            refreshed: dict[str, Any] | None = self._store.cache_get(key, max_age_seconds=self._failure_ttl)
            return refreshed
        return hit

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
        is_exact = exact_surface
        if not exact_surface:
            cached_surface = str(hit.get("_surface") or hit.get("display") or hit.get("term") or "").strip()
            if cached_surface and is_exact_surface(term, cached_surface, target_code=pair.target.code):
                is_exact = True
            else:
                out.pop("ipa", None)
                out.pop("pronunciation_note", None)
        return apply_surface_aids(
            out,
            term=term,
            target_code=pair.target.code,
            base_code=pair.base.code,
            exact_surface=is_exact,
        )

    def _normalize_term(self, term: str, *, pair: LanguagePair | None = None) -> tuple[str, str]:
        lower = strip_surface_punctuation(term).lower()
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

    def _maybe_log_lookup(
        self,
        *,
        log_lookup: bool,
        term: str,
        result: dict[str, Any],
        sentence: str,
        slug: str | None,
        pair_id: str,
    ) -> None:
        if log_lookup:
            self._log_lookup_result(
                term=term,
                result=result,
                sentence=sentence,
                slug=slug,
                pair_id=pair_id,
            )

    def _lookup_cached_exact(
        self,
        term: str,
        lower: str,
        folded: str,
        *,
        resolved_pair: LanguagePair,
        allow_failed: bool,
    ) -> dict[str, Any] | None:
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
                return self._from_cache(term, hit, exact_surface=exact_surface, pair=resolved_pair)
        return None

    def _lookup_cached_stem(
        self,
        term: str,
        *,
        resolved_pair: LanguagePair,
        allow_failed: bool,
    ) -> dict[str, Any] | None:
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
                return answer
        return None

    def _backfill_lexicon_donor_aids(
        self,
        out: dict[str, Any],
        *,
        term: str,
        resolved_pair: LanguagePair,
        exact_surface: bool,
        glossary_enriched: bool,
    ) -> None:
        target_code = resolved_pair.target.code
        if not exact_surface:
            if target_code == "ar" and not arabic_has_tashkeel(term):
                lex_donor = self._lexicons.lookup(term, pair=resolved_pair)
                if (
                    lex_donor is not None
                    and is_exact_surface(term, lex_donor.term, target_code=target_code)
                    and lex_donor.reading
                ):
                    out["reading"] = lex_donor.reading
            return
        if glossary_enriched or all(out.get(field_name) for field_name in SURFACE_AID_FIELDS):
            return
        lex_donor = self._lexicons.lookup(term, pair=resolved_pair)
        if lex_donor is None or not is_exact_surface(term, lex_donor.term, target_code=target_code):
            return
        for field_name in SURFACE_AID_FIELDS:
            if not out.get(field_name):
                donor_val = getattr(lex_donor, field_name, None)
                if donor_val:
                    out[field_name] = donor_val

    def _lookup_glossary_hit(
        self,
        term: str,
        slug: str | None,
        *,
        resolved_pair: LanguagePair,
    ) -> dict[str, Any] | None:
        glossary = self._glossary_for(resolved_pair)
        entry = glossary.lookup(term, article=slug, pair=resolved_pair)
        if entry is None:
            return None
        out = {"term": term, **entry.to_dict(), "instant": True, "model": False}
        is_exact = is_exact_surface(term, entry.term, target_code=resolved_pair.target.code)
        if not is_exact:
            strip_surface_aids(out)
        self._backfill_lexicon_donor_aids(
            out,
            term=term,
            resolved_pair=resolved_pair,
            exact_surface=is_exact,
            glossary_enriched=glossary.is_lexicon_enriched,
        )
        return apply_surface_aids(
            out,
            term=term,
            target_code=resolved_pair.target.code,
            base_code=resolved_pair.base.code,
            exact_surface=is_exact,
        )

    def _format_lexicon_hit(
        self,
        term: str,
        lex_entry: Any,
        *,
        resolved_pair: LanguagePair,
    ) -> dict[str, Any]:
        out = {"term": term, **lex_entry.to_dict(), "instant": True, "model": False}
        is_exact = is_exact_surface(term, lex_entry.term, target_code=resolved_pair.target.code)
        if not is_exact:
            strip_surface_aids(out)
        return apply_surface_aids(
            out,
            term=term,
            target_code=resolved_pair.target.code,
            base_code=resolved_pair.base.code,
            exact_surface=is_exact,
        )

    def _lookup_local_sources(
        self,
        term: str,
        lower: str,
        folded: str,
        slug: str | None,
        *,
        resolved_pair: LanguagePair,
        allow_failed: bool,
    ) -> dict[str, Any] | None:
        cached = self._lookup_cached_exact(
            term, lower, folded, resolved_pair=resolved_pair, allow_failed=False
        )
        if cached is not None:
            return cached

        glossary_hit = self._lookup_glossary_hit(term, slug, resolved_pair=resolved_pair)
        if glossary_hit is not None:
            return glossary_hit

        lex_entry = self._lexicons.lookup(term, pair=resolved_pair)
        if lex_entry is not None:
            return self._format_lexicon_hit(term, lex_entry, resolved_pair=resolved_pair)

        cached_stem = self._lookup_cached_stem(
            term, resolved_pair=resolved_pair, allow_failed=False
        )
        if cached_stem is not None:
            return cached_stem

        if not allow_failed:
            return None

        cached_failure = self._lookup_cached_exact(
            term, lower, folded, resolved_pair=resolved_pair, allow_failed=True
        )
        if cached_failure is not None:
            return cached_failure

        return self._lookup_cached_stem(term, resolved_pair=resolved_pair, allow_failed=True)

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
        local_answer = self._lookup_local_sources(
            term,
            lower,
            folded,
            slug,
            resolved_pair=resolved_pair,
            allow_failed=not fresh,
        )
        if local_answer is not None:
            self._maybe_log_lookup(
                log_lookup=log_lookup,
                term=term,
                result=local_answer,
                sentence=sentence,
                slug=slug,
                pair_id=resolved_pair.id,
            )
            return local_answer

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
            error_msg = (
                "full entry requires an AI model; configure a default or lookup model in Settings"
                if preserve_existing_cache
                else "not in the glossary, and the lookup model is not configured; configure a default or lookup model in Settings"
            )
            out = {
                "term": term,
                "gloss": None,
                "error": error_msg,
            }
            self._maybe_log_lookup(
                log_lookup=log_lookup,
                term=term,
                result=out,
                sentence=sentence,
                slug=slug,
                pair_id=resolved_pair.id,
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
                self._maybe_log_lookup(
                    log_lookup=log_lookup,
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

    def _cache_tutor_error(
        self,
        *,
        key: str,
        term: str,
        detail: str,
        sentence: str,
        slug: str | None,
        pair_id: str,
        preserve_existing_cache: bool,
        log_lookup: bool,
    ) -> dict[str, Any]:
        error_result = {
            "term": term,
            "error": "the tutor could not be reached",
            "detail": detail,
            "retryable": True,
        }
        if not preserve_existing_cache or log_lookup:
            with self._store.write():
                if not preserve_existing_cache:
                    self._store.cache_put(key, {"gloss": None, "failed": True, "detail": detail})
                self._maybe_log_lookup(
                    log_lookup=log_lookup,
                    term=term,
                    result=error_result,
                    sentence=sentence,
                    slug=slug,
                    pair_id=pair_id,
                )
        return error_result

    def _build_tutor_cache_entries(
        self,
        *,
        key: str,
        term: str,
        lower: str,
        folded: str,
        data: dict[str, Any],
        pair: LanguagePair,
    ) -> tuple[list[tuple[str, Any]], str | None, bool, dict[str, Any]]:
        cached_data = {**data, "_surface": lower}
        cache_entries: list[tuple[str, Any]] = [(key, data)]
        if lower != term.lower():
            cache_entries.append((cache_key("gloss", lower, pair=pair), data))
        if folded:
            cache_entries.append((cache_key("gloss", "fold", folded, pair=pair), cached_data))

        lemma = str(data.get("lemma") or "").strip()
        lemma_key: str | None = None
        lemma_same_surface = False
        if lemma:
            lemma_lower, lemma_folded = self._normalize_term(lemma, pair=pair)
            if lemma_folded:
                lemma_key = cache_key("gloss", "lemma", lemma_folded, pair=pair)
                lemma_same_surface = lemma_lower == lower

        for candidate in Glossary.keys_for(term, pair=pair):
            if candidate.startswith("s:"):
                cache_entries.append(
                    (cache_key("gloss", "stem", candidate[2:], pair=pair), cached_data)
                )
        return cache_entries, lemma_key, lemma_same_surface, cached_data

    def _persist_tutor_result(
        self,
        *,
        cache_entries: list[tuple[str, Any]],
        lemma_key: str | None,
        lemma_same_surface: bool,
        cached_data: dict[str, Any],
        term: str,
        result: dict[str, Any],
        sentence: str,
        slug: str | None,
        pair_id: str,
        log_lookup: bool,
    ) -> None:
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
            self._maybe_log_lookup(
                log_lookup=log_lookup,
                term=term,
                result=result,
                sentence=sentence,
                slug=slug,
                pair_id=pair_id,
            )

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
        entry = self._library.get(slug) if slug else None
        title = entry.article.title if entry else ""
        key = cache_key("gloss", term.lower(), pair=resolved_pair)
        try:
            data = tutor.gloss_word(word=term, sentence=sentence or term, article_title=title)
        except LLMError as exc:
            detail = str(exc)[:180]
            log.warning("gloss failed for %r: %s", term, detail)
            return self._cache_tutor_error(
                key=key,
                term=term,
                detail=detail,
                sentence=sentence,
                slug=slug,
                pair_id=resolved_pair.id,
                preserve_existing_cache=preserve_existing_cache,
                log_lookup=log_lookup,
            )

        data = apply_surface_aids(
            dict(data),
            term=term,
            target_code=resolved_pair.target.code,
            base_code=resolved_pair.base.code,
        )
        cache_entries, lemma_key, lemma_same_surface, cached_data = self._build_tutor_cache_entries(
            key=key, term=term, lower=lower, folded=folded, data=data, pair=resolved_pair
        )
        model_name = getattr(getattr(tutor, "client", None), "model", "")
        out = {"term": term, **data, "instant": False, "model": True}
        if model_name:
            out["model_name"] = model_name

        self._persist_tutor_result(
            cache_entries=cache_entries,
            lemma_key=lemma_key,
            lemma_same_surface=lemma_same_surface,
            cached_data=cached_data,
            term=term,
            result=out,
            sentence=sentence,
            slug=slug,
            pair_id=resolved_pair.id,
            log_lookup=log_lookup,
        )
        return out

"""Application runtime container: models, library, glossary, and import job launcher."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import vocab
from .config import Settings
from .glossary import Glossary
from .ingest import ImportSource
from .jobs import Job, JobManager
from .languages import LanguagePair, get_pair_or_default
from .lexicon import LexiconManager
from .library import Library
from .llm import LLMClient, LLMError
from .services import ImportService, LibraryFilesService, LookupService
from .services.imports import (
    DEFAULT_DECK_PAGE_LIMIT as DECK_PAGE_LIMIT,
)
from .services.imports import (
    job_title as _job_title,
)
from .services.imports import (
    paste_title as _paste_title,
)
from .services.lookup import DEFAULT_FAILURE_TTL as FAILURE_TTL
from .store import Store
from .tts import RemoteVoiceCache, TTSDiskCache
from .tutor import Tutor

log = logging.getLogger("diglot")


class _WeaveCache:
    """Adapts the store's cache to the two-method shape the weaver wants."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def get(self, key: str) -> Any | None:
        return self._store.cache_get(key)

    def put(self, key: str, value: Any) -> None:
        self._store.cache_put(key, value)


@dataclass
class _GlossaryFlight:
    """Single-flight coordination state for a concurrent glossary rebuild."""

    event: threading.Event = field(default_factory=threading.Event)
    result: Glossary | None = None
    error: BaseException | None = None
    stale: bool = False


class App:
    """Everything the routes need, built once at startup with thread-safe reloads."""

    def __init__(self, settings: Settings, *, runtime_mode: str = "web") -> None:
        self.settings = settings
        self.runtime_mode: str = runtime_mode
        self.store = Store(settings.db_path)
        self.library = Library(
            settings.corpus_dir, settings.library_dir, pair_id=self.active_pair.id
        )
        self.jobs = JobManager(store=self.store)
        self.glossary = Glossary(pair=self.active_pair)
        self.lexicons = LexiconManager(settings.lexicons_dir, settings.user_lexicons_dir)
        self.weave_cache = _WeaveCache(self.store)

        self._model_lock = threading.RLock()
        self._glossary_lock = threading.Lock()
        self._deck_view_lock = threading.Lock()

        self._glossary_revision = -1
        self._glossary_deck = -1
        self._glossary_pair = ""
        self._glossary_epoch = 0
        # Single-flight rebuild table: (pair_id, epoch, lib_rev, vocab_rev) -> flight.
        self._glossary_inflight: dict[tuple[str, int, int, int], _GlossaryFlight] = {}
        # Per-pair cache for cross-pair glossaries: pair_id -> (lib_rev, vocab_rev, Glossary).
        self._pair_glossaries: dict[str, tuple[int, int, Glossary]] = {}
        # Bounded per-pair cache: pair_id -> (deck_rev, known_terms, stage_map, next_due_at).
        self._deck_view_cache: dict[
            str, tuple[int, list[str], dict[str, Any], datetime | None]
        ] = {}
        self._tts_cache: TTSDiskCache | None = None
        self.tts_voices_cache = RemoteVoiceCache()

        self.llm: LLMClient | None = None
        self.tutor: Tutor | None = None
        self._lookup_llm: LLMClient | None = None
        self._lookup_tutor: Tutor | None = None
        self._lookup_override: bool = False
        self._weave_llm: LLMClient | None = None
        self._weave_tutor: Tutor | None = None
        self._weave_override: bool = False
        self._build_models()

        self.lookup_service = LookupService(
            store=self.store,
            library=self.library,
            lexicons=self.lexicons,
            get_active_pair=lambda: self.active_pair,
            get_lookup_tutor=lambda: self.lookup_tutor,
            get_lookup_tutor_for_pair=lambda pair: self.tutor_for_pair(pair, role="lookup"),
            ensure_glossary=self.ensure_glossary,
            failure_ttl=FAILURE_TTL,
        )
        self.import_service = ImportService(
            settings=self.settings,
            store=self.store,
            library=self.library,
            jobs=self.jobs,
            weave_cache=self.weave_cache,
            get_active_pair=lambda: self.active_pair,
            get_weave_tutor=lambda: self.weave_tutor,
            deck_page_limit=DECK_PAGE_LIMIT,
        )
        self.library_files = LibraryFilesService(
            settings=self.settings,
            library=self.library,
            store=self.store,
        )

    @property
    def tts_cache(self) -> TTSDiskCache:
        """Disk cache for synthesized TTS clips, rebuilt if ``settings.tts_cache_dir`` changes."""
        if self._tts_cache is None or self._tts_cache.cache_dir != self.settings.tts_cache_dir:
            self._tts_cache = TTSDiskCache(self.settings.tts_cache_dir)
        return self._tts_cache

    @property
    def active_pair(self) -> LanguagePair:
        return get_pair_or_default(self.settings.active_pair)

    def pair_for_slug(
        self,
        slug: str | None = None,
        *,
        pair: LanguagePair | str | None = None,
    ) -> LanguagePair:
        """Resolve the language pair for an article slug or explicit pair override."""
        if pair is not None:
            if isinstance(pair, LanguagePair):
                return pair
            if isinstance(pair, str) and pair.strip():
                return get_pair_or_default(pair.strip())
        if slug:
            entry = self.library.get(slug)
            if entry is not None:
                art_pair = getattr(entry.article, "language_pair", None)
                if art_pair:
                    return get_pair_or_default(art_pair)
        return self.active_pair

    def tutor_for_pair(
        self,
        pair: LanguagePair | str | None = None,
        *,
        role: str = "default",
    ) -> Tutor | None:
        """Return a Tutor bound to ``pair`` (defaulting to ``active_pair``)."""
        base_tutor = self.lookup_tutor if role == "lookup" else self.tutor
        if base_tutor is None:
            return None
        resolved = self.pair_for_slug(pair=pair)
        base_pair = getattr(base_tutor, "pair", None)
        if getattr(base_pair, "id", None) == resolved.id:
            return base_tutor
        if isinstance(base_tutor, Tutor):
            return Tutor(base_tutor.client, pair=resolved)
        return base_tutor

    @property
    def lookup_tutor(self) -> Tutor | None:
        """Tutor used for word gloss lookups (falls back to default tutor unless overridden)."""
        with self._model_lock:
            if self._lookup_override:
                return self._lookup_tutor
            return self.tutor

    @property
    def weave_tutor(self) -> Tutor | None:
        """Tutor used for weaving passages into diglot lessons (falls back to default unless overridden)."""
        with self._model_lock:
            if self._weave_override:
                return self._weave_tutor
            return self.tutor

    def _build_client_for(self, role: str) -> tuple[LLMClient | None, Tutor | None, bool]:
        endpoint = self.settings.resolve_llm(role)
        override = role != "default" and not endpoint.inherited
        if role != "default" and not override:
            return None, None, False
        if not endpoint.ready:
            return None, None, override
        try:
            client = LLMClient(
                endpoint.base_url, endpoint.api_key, endpoint.model,
                proxy=self.settings.proxy or None,
            )
            return client, Tutor(client, pair=self.active_pair), override
        except LLMError as exc:
            log.warning("LLM tier %s unavailable: %s", role, exc)
            return None, None, override

    def _build_models(self) -> None:
        """Build the AI tiers from the current settings (thread-safe)."""
        with self._model_lock:
            new_llm, new_tutor, _ = self._build_client_for("default")
            new_lookup_llm, new_lookup_tutor, new_lookup_override = self._build_client_for("lookup")
            new_weave_llm, new_weave_tutor, new_weave_override = self._build_client_for("weave")

            self.llm = new_llm
            self.tutor = new_tutor
            self._lookup_llm = new_lookup_llm
            self._lookup_tutor = new_lookup_tutor
            self._lookup_override = new_lookup_override
            self._weave_llm = new_weave_llm
            self._weave_tutor = new_weave_tutor
            self._weave_override = new_weave_override

    def invalidate_pair_caches(self) -> None:
        """Clear glossary and deck-view caches after switching the active language pair."""
        with self._glossary_lock:
            self._glossary_epoch += 1
            self._glossary_revision = -1
            self._glossary_deck = -1
            self._glossary_pair = ""
            self._pair_glossaries.clear()
            self.glossary = Glossary(pair=self.active_pair)
            inflight = list(self._glossary_inflight.values())
            self._glossary_inflight.clear()
            for flight in inflight:
                flight.stale = True
                flight.event.set()
        with self._deck_view_lock:
            self._deck_view_cache.clear()

    def reload_models(self) -> None:
        """Re-read the settings file, rebuild AI clients, and sync active-pair caches."""
        prev_pair = self.library.pair_id
        self.settings.apply_saved()
        new_pair = self.active_pair.id
        self.library.pair_id = new_pair
        if new_pair != prev_pair:
            self.invalidate_pair_caches()
        self._build_models()
        log.info(
            "models rebuilt (pair=%s): default %s, lookup %s, weave %s",
            new_pair,
            "ready" if self.tutor else "not configured",
            "ready" if self.lookup_tutor else "not configured",
            "ready" if self.weave_tutor else "not configured",
        )

    def ensure_glossary(self, pair: LanguagePair | str | None = None) -> Glossary:
        """Rebuild the local glossary if the pair, shelves, or vocabulary have changed."""
        resolved = self.pair_for_slug(pair=pair) if pair is not None else self.active_pair
        pair_id = resolved.id
        if pair_id != self.active_pair.id:
            return self._ensure_pair_glossary(resolved)
        vocab_rev = self.store.vocab_revision(pair_id)
        lib_rev = self.library.revision
        leader = False
        with self._glossary_lock:
            if (
                pair_id == self._glossary_pair
                and lib_rev == self._glossary_revision
                and vocab_rev == self._glossary_deck
            ):
                return self.glossary
            epoch = self._glossary_epoch
            flight_key = (pair_id, epoch, lib_rev, vocab_rev)
            flight = self._glossary_inflight.get(flight_key)
            if flight is None:
                flight = _GlossaryFlight()
                self._glossary_inflight[flight_key] = flight
                leader = True

        if not leader:
            flight.event.wait()
            if flight.error is not None:
                raise flight.error
            if flight.result is not None:
                return flight.result
            with self._glossary_lock:
                return self.glossary

        # Snapshot library and vocabulary revisions before reading articles and rows so
        # any concurrent mutation triggers a refresh on the next call.
        try:
            snapshot_lib_rev = self.library.revision
            snapshot_vocab_rev = self.store.vocab_revision(pair_id)
            articles = [entry.article for entry in self.library.all(pair_id=pair_id)]
            deck = self.store.list_glossary_words(limit=5000, language_pair=pair_id)
            rebuilt = Glossary(pair=resolved).build(articles, deck)
        except BaseException as exc:
            with self._glossary_lock:
                if self._glossary_inflight.get(flight_key) is flight:
                    self._glossary_inflight.pop(flight_key, None)
                flight.error = exc
                flight.event.set()
            raise

        with self._glossary_lock:
            if self._glossary_inflight.get(flight_key) is flight:
                self._glossary_inflight.pop(flight_key, None)
            if self.active_pair.id != pair_id or self._glossary_epoch != epoch:
                result = self.glossary
            elif self._glossary_pair == pair_id and (
                snapshot_lib_rev < self._glossary_revision
                or snapshot_vocab_rev < self._glossary_deck
                or (
                    snapshot_lib_rev == self._glossary_revision
                    and snapshot_vocab_rev == self._glossary_deck
                )
            ):
                result = self.glossary
            else:
                self.glossary = rebuilt
                self._glossary_pair = pair_id
                self._glossary_revision = snapshot_lib_rev
                self._glossary_deck = snapshot_vocab_rev
                log.info("glossary rebuilt (%s): %d entries", pair_id, len(self.glossary))
                result = self.glossary
            flight.result = result
            flight.event.set()
            return result

    def _ensure_pair_glossary(self, pair: LanguagePair) -> Glossary:
        """Build or return a cached glossary for a non-active language pair."""
        pair_id = pair.id
        vocab_rev = self.store.vocab_revision(pair_id)
        lib_rev = self.library.revision
        leader = False
        with self._glossary_lock:
            cached = self._pair_glossaries.get(pair_id)
            if cached is not None and cached[0] == lib_rev and cached[1] == vocab_rev:
                return cached[2]
            epoch = self._glossary_epoch
            flight_key = (pair_id, epoch, lib_rev, vocab_rev)
            flight = self._glossary_inflight.get(flight_key)
            if flight is None:
                flight = _GlossaryFlight()
                self._glossary_inflight[flight_key] = flight
                leader = True

        if not leader:
            flight.event.wait()
            if flight.error is not None:
                raise flight.error
            if flight.result is not None:
                return flight.result
            with self._glossary_lock:
                return self.glossary

        try:
            snapshot_lib_rev = self.library.revision
            snapshot_vocab_rev = self.store.vocab_revision(pair_id)
            articles = [entry.article for entry in self.library.all(pair_id=pair_id)]
            deck = self.store.list_glossary_words(limit=5000, language_pair=pair_id)
            rebuilt = Glossary(pair=pair).build(articles, deck)
        except BaseException as exc:
            with self._glossary_lock:
                if self._glossary_inflight.get(flight_key) is flight:
                    self._glossary_inflight.pop(flight_key, None)
                flight.error = exc
                flight.event.set()
            raise

        with self._glossary_lock:
            if self._glossary_inflight.get(flight_key) is flight:
                self._glossary_inflight.pop(flight_key, None)
            if self._glossary_epoch != epoch:
                result = rebuilt
            else:
                cached = self._pair_glossaries.get(pair_id)
                if cached is not None and (
                    snapshot_lib_rev < cached[0]
                    or snapshot_vocab_rev < cached[1]
                    or (snapshot_lib_rev == cached[0] and snapshot_vocab_rev == cached[1])
                ):
                    result = cached[2]
                else:
                    self._pair_glossaries[pair_id] = (snapshot_lib_rev, snapshot_vocab_rev, rebuilt)
                    log.info("glossary rebuilt (%s): %d entries", pair_id, len(rebuilt))
                    result = rebuilt
            flight.result = result
            flight.event.set()
            return result

    def article_deck_view(
        self,
        pair_id: str,
        *,
        deck_rev: int | None = None,
        deck_provider: Callable[[], list[dict[str, Any]]] | None = None,
        now: datetime | None = None,
    ) -> tuple[list[str], dict[str, Any]]:
        """Return cached ``(known, known_stages)`` for ``pair_id`` keyed by deck revision."""
        ref_now = now or vocab._utcnow()
        rev = self.store.deck_revision(pair_id) if deck_rev is None else deck_rev
        with self._deck_view_lock:
            cached = self._deck_view_cache.get(pair_id)
            if (
                cached is not None
                and cached[0] == rev
                and (cached[3] is None or ref_now < cached[3])
            ):
                return cached[1], cached[2]

        deck = (
            deck_provider()
            if deck_provider is not None
            else self.store.list_words(
                limit=DECK_PAGE_LIMIT, include_preview=False, language_pair=pair_id
            )
        )
        known_set = {w.get("lemma") or "" for w in deck} | {w.get("term") or "" for w in deck}
        known = sorted(term for term in known_set if term)
        stage_map, next_due_at = vocab.known_stage_map_with_next_due(
            deck, pair=get_pair_or_default(pair_id), now=ref_now
        )

        with self._deck_view_lock:
            if self.store.deck_revision(pair_id) == rev:
                self._deck_view_cache[pair_id] = (rev, known, stage_map, next_due_at)
        return known, stage_map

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
        return self.lookup_service.resolve_word(
            term, sentence, slug, deep=deep, fresh=fresh, pair=pair, log_lookup=log_lookup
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
        preserve_existing_cache: bool,
    ) -> dict[str, Any]:
        return self.lookup_service._run_tutor_lookup(
            tutor,
            term,
            lower,
            folded,
            sentence,
            slug,
            preserve_existing_cache=preserve_existing_cache,
        )

    def cached(self, key: str, produce):
        """Return a cached AI result, or produce and cache it."""
        hit = self.store.cache_get(key)
        if hit is not None:
            return hit
        value = produce()
        if value is not None:
            self.store.cache_put(key, value)
        return value

    def already_taught(
        self, *, exclude: str | None = None, pair_id: str | None = None
    ) -> dict[str, list[str]]:
        return self.import_service.already_taught(exclude=exclude, pair_id=pair_id)

    def deck_weave_signals(self, *, pair_id: str | None = None) -> tuple[list[str], list[str]]:
        """Extract mature and due/struggling lemmas from the learner's deck for deck-aware weaving."""
        return self.import_service.deck_weave_signals(pair_id=pair_id)

    def start_import(
        self,
        url: str | None,
        title_hint: str | None,
        level: str | None = None,
        ratio: float | None = None,
        weave: str | None = None,
        text: str | None = None,
        source_url: str | None = None,
        html: str | None = None,
        source: ImportSource | None = None,
        language_pair: str | None = None,
    ) -> Job:
        return self.import_service.start_import(
            url,
            title_hint,
            level=level,
            ratio=ratio,
            weave=weave,
            text=text,
            source_url=source_url,
            html=html,
            source=source,
            language_pair=language_pair,
        )


__all__ = [
    "DECK_PAGE_LIMIT",
    "FAILURE_TTL",
    "App",
    "_WeaveCache",
    "_job_title",
    "_paste_title",
]

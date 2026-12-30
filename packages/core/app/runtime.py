"""Application runtime container: models, library, glossary, and import job launcher."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from .config import Settings
from .deck_view_cache import DeckViewCache
from .glossary import Glossary
from .glossary.cache import GlossaryCache
from .ingest import ImportSource
from .jobs import Job, JobManager
from .languages import (
    LanguagePair,
    get_pair_or_default,
    set_ja_lexicons_dir,
    set_zh_lexicons_dir,
)
from .languages.segmenters import set_default_han_vocab_provider
from .lexicon import LexiconManager, make_han_vocab_provider
from .library import Library
from .llm import LLMClient
from .logging_setup import register_secret_provider
from .model_registry import ModelRegistry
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


class App:
    """Everything the routes need, built once at startup with thread-safe reloads."""

    def __init__(self, settings: Settings, *, runtime_mode: str = "web") -> None:
        self.settings = settings
        register_secret_provider(self.settings.secret_values)
        self.runtime_mode: str = runtime_mode
        self.store = Store(settings.db_path)
        self.library = Library(
            settings.corpus_dir, settings.library_dir, pair_id=self.active_pair.id
        )
        self.jobs = JobManager(store=self.store, redactor=self.settings.redact_secrets)
        if settings.lexicons_dir.is_dir():
            has_pivot = (settings.lexicons_dir / "pivot.db").is_file()
            if has_pivot or any(settings.lexicons_dir.glob("*-zh.db")):
                set_zh_lexicons_dir(settings.lexicons_dir)
            if has_pivot or any(settings.lexicons_dir.glob("*-ja.db")):
                set_ja_lexicons_dir(settings.lexicons_dir)
            set_default_han_vocab_provider(make_han_vocab_provider(settings.lexicons_dir))
        self.lexicons = LexiconManager(settings.lexicons_dir, settings.user_lexicons_dir)
        self.weave_cache = _WeaveCache(self.store)

        self.glossary_cache = GlossaryCache(
            store=self.store,
            library=self.library,
            lexicons=self.lexicons,
            get_active_pair=lambda: self.active_pair,
            resolve_pair=lambda pair: (
                self.pair_for_slug(pair=pair) if pair is not None else self.active_pair
            ),
        )
        self.deck_view_cache = DeckViewCache(
            store=self.store,
            deck_page_limit=DECK_PAGE_LIMIT,
        )
        self._tts_cache: TTSDiskCache | None = None
        self.tts_voices_cache = RemoteVoiceCache()

        self.models = ModelRegistry(
            settings=self.settings,
            get_active_pair=lambda: self.active_pair,
            resolve_pair=lambda pair: self.pair_for_slug(pair=pair),
        )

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

    @property
    def glossary(self) -> Glossary:
        return self.glossary_cache.active_glossary

    @glossary.setter
    def glossary(self, value: Glossary) -> None:
        self.glossary_cache.active_glossary = value

    @property
    def llm(self) -> LLMClient | None:
        return self.models.llm

    @llm.setter
    def llm(self, value: LLMClient | None) -> None:
        self.models.llm = value

    @property
    def tutor(self) -> Tutor | None:
        return self.models.tutor

    @tutor.setter
    def tutor(self, value: Tutor | None) -> None:
        self.models.tutor = value

    @property
    def lookup_tutor(self) -> Tutor | None:
        """Tutor used for word gloss lookups (falls back to default tutor unless overridden)."""
        return self.models.lookup_tutor

    @property
    def weave_tutor(self) -> Tutor | None:
        """Tutor used for weaving passages into diglot lessons (falls back to default unless overridden)."""
        return self.models.weave_tutor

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
        return self.models.tutor_for_pair(pair=pair, role=role)

    def invalidate_pair_caches(self) -> None:
        """Clear glossary and deck-view caches after switching the active language pair."""
        self.glossary_cache.invalidate()
        self.deck_view_cache.invalidate()

    def reload_models(self) -> None:
        """Re-read the settings file, rebuild AI clients, and sync active-pair caches."""
        prev_pair = self.library.pair_id

        def _on_pair_change(_old: str, new_pair: str) -> None:
            self.library.pair_id = new_pair
            self.invalidate_pair_caches()

        new_pair = self.models.reload(prev_pair=prev_pair, on_pair_change=_on_pair_change)
        self.library.pair_id = new_pair

    def ensure_glossary(self, pair: LanguagePair | str | None = None) -> Glossary:
        """Rebuild the local glossary if the pair, shelves, or vocabulary have changed."""
        return self.glossary_cache.ensure(pair=pair)

    def article_deck_view(
        self,
        pair_id: str,
        *,
        deck_rev: int | None = None,
        deck_provider: Callable[[], list[dict[str, Any]]] | None = None,
        now: datetime | None = None,
    ) -> tuple[list[str], dict[str, Any]]:
        """Return cached ``(known, known_stages)`` for ``pair_id`` keyed by deck revision."""
        return self.deck_view_cache.get(
            pair_id,
            deck_rev=deck_rev,
            deck_provider=deck_provider,
            now=now,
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

    def cached(self, key: str, produce: Callable[[], Any]) -> Any:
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

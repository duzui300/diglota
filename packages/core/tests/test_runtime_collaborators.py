"""Unit tests for GlossaryCache, DeckViewCache, and ModelRegistry collaborators."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app import runtime
from app.config import Settings
from app.deck_view_cache import DeckViewCache
from app.glossary import Glossary
from app.glossary_cache import GlossaryCache
from app.languages import get_pair_or_default
from app.library import Library
from app.llm import LLMClient, LLMError
from app.model_registry import ModelRegistry
from app.runtime import App
from app.store import Store
from app.tutor import Tutor


def _make_store_and_library(tmp_path: Path, pair_id: str = "en-es") -> tuple[Store, Library]:
    corpus = tmp_path / "corpus"
    library_dir = tmp_path / "library"
    corpus.mkdir(exist_ok=True)
    library_dir.mkdir(exist_ok=True)
    store = Store(tmp_path / "diglot.db")
    library = Library(corpus, library_dir, pair_id=pair_id)
    library.refresh()
    return store, library


# ------------------------------------------------------------ GlossaryCache --


def test_glossary_cache_cross_pair_invalidation_never_falls_back_to_active_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Waiter woken by invalidate() during a non-active pair rebuild never gets the active glossary."""
    store, library = _make_store_and_library(tmp_path, pair_id="en-es")
    try:
        active = [get_pair_or_default("en-es")]
        store.add_word(term="sol", lemma="sol", gloss="sun", language_pair="en-es")
        store.add_word(term="lune", lemma="lune", gloss="moon", language_pair="en-fr")

        cache = GlossaryCache(
            store=store,
            library=library,
            get_active_pair=lambda: active[0],
        )

        # Warm the active-pair glossary (en-es) so active_glossary is populated.
        es_glossary = cache.ensure()
        assert es_glossary.pair.id == "en-es"
        assert es_glossary.lookup("sol") is not None

        orig_build = Glossary.build
        leader_entered = threading.Event()
        release_leader = threading.Event()
        fr_builds = 0
        fr_lock = threading.Lock()

        def gated_build(self: Glossary, articles, deck):
            nonlocal fr_builds
            if self.pair.id == "en-fr":
                with fr_lock:
                    fr_builds += 1
                    is_first = fr_builds == 1
                if is_first:
                    leader_entered.set()
                    assert release_leader.wait(timeout=5), "timed out waiting to release leader"
            return orig_build(self, articles, deck)

        monkeypatch.setattr(Glossary, "build", gated_build)

        leader_results: list[Glossary] = []
        waiter_results: list[Glossary] = []
        errors: list[BaseException] = []

        def run_leader() -> None:
            try:
                leader_results.append(cache.ensure("en-fr"))
            except BaseException as exc:
                errors.append(exc)

        def run_waiter() -> None:
            try:
                waiter_results.append(cache.ensure("en-fr"))
            except BaseException as exc:
                errors.append(exc)

        t_leader = threading.Thread(target=run_leader)
        t_waiter = threading.Thread(target=run_waiter)

        t_leader.start()
        assert leader_entered.wait(timeout=5), "leader never entered Glossary.build()"

        # Waiter joins the in-flight en-fr build.
        t_waiter.start()
        threading.Event().wait(0.05)
        assert cache.is_lock_free(timeout=0.5)

        # Invalidate caches while the en-fr build is still in flight (e.g., active pair switched).
        active[0] = get_pair_or_default("en-es")
        cache.invalidate()

        # Waiter wakes up immediately without blocking on the stale leader.
        t_waiter.join(timeout=5)
        assert not t_waiter.is_alive(), "waiter did not recover after invalidation"

        release_leader.set()
        t_leader.join(timeout=5)
        assert not t_leader.is_alive()

        assert not errors
        assert len(waiter_results) == 1
        assert len(leader_results) == 1

        waiter_glossary = waiter_results[0]
        assert waiter_glossary.pair.id == "en-fr"
        assert waiter_glossary.lookup("sol") is None

        leader_glossary = leader_results[0]
        assert leader_glossary.pair.id == "en-fr"
        assert leader_glossary.lookup("lune") is not None

        # Subsequent ensure("en-fr") cleanly rebuilds the full en-fr glossary.
        rebuilt_fr = cache.ensure("en-fr")
        assert rebuilt_fr.pair.id == "en-fr"
        assert rebuilt_fr.lookup("lune") is not None
        assert rebuilt_fr.lookup("sol") is None
        assert fr_builds == 2
    finally:
        store.close()


def test_glossary_cache_single_flight_and_revision_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GlossaryCache coalesces concurrent builds, caches per pair, and refreshes on vocab bumps."""
    store, library = _make_store_and_library(tmp_path, pair_id="en-es")
    try:
        cache = GlossaryCache(
            store=store,
            library=library,
            get_active_pair=lambda: get_pair_or_default("en-es"),
        )
        store.add_word(term="agua", lemma="agua", gloss="water", language_pair="en-es")
        store.add_word(term="eau", lemma="eau", gloss="water", language_pair="en-fr")

        calls: list[str] = []
        orig_build = Glossary.build

        def counting_build(self: Glossary, articles, deck):
            calls.append(self.pair.id)
            return orig_build(self, articles, deck)

        monkeypatch.setattr(Glossary, "build", counting_build)

        g_es_1 = cache.ensure()
        g_es_2 = cache.ensure("en-es")
        g_fr_1 = cache.ensure("en-fr")
        g_fr_2 = cache.ensure(get_pair_or_default("en-fr"))

        assert g_es_1 is g_es_2
        assert g_fr_1 is g_fr_2
        assert calls == ["en-es", "en-fr"]
        assert cache.is_cached("en-es")
        assert cache.is_cached("en-fr")
        assert cache.active_glossary is g_es_1

        # Mutating only en-fr vocabulary refreshes en-fr without rebuilding en-es.
        store.add_word(term="pain", lemma="pain", gloss="bread", language_pair="en-fr")
        g_es_3 = cache.ensure("en-es")
        g_fr_3 = cache.ensure("en-fr")
        assert g_es_3 is g_es_1
        assert g_fr_3 is not g_fr_1
        assert g_fr_3.lookup("pain") is not None
        assert calls == ["en-es", "en-fr", "en-fr"]
    finally:
        store.close()


def test_glossary_cache_active_glossary_setter_and_empty_fallback(tmp_path: Path) -> None:
    """active_glossary returns an empty fallback for the active pair and supports assignment."""
    store, library = _make_store_and_library(tmp_path, pair_id="en-es")
    try:
        active = [get_pair_or_default("en-es")]
        cache = GlossaryCache(
            store=store,
            library=library,
            get_active_pair=lambda: active[0],
        )
        assert cache.active_glossary.pair.id == "en-es"
        assert len(cache.active_glossary) == 0

        # Switching active pair without rebuilding updates the fallback pair.
        active[0] = get_pair_or_default("en-fr")
        assert cache.active_glossary.pair.id == "en-fr"

        custom = Glossary(pair=get_pair_or_default("en-fr"))
        cache.active_glossary = custom
        assert cache.active_glossary is custom
    finally:
        store.close()


# ------------------------------------------------------------ DeckViewCache --


def test_deck_view_cache_revision_invalidation_and_due_expiry(tmp_path: Path) -> None:
    """DeckViewCache caches by revision, expires at next_due_at, and supports invalidation."""
    store = Store(tmp_path / "diglot.db")
    try:
        cache = DeckViewCache(store, deck_page_limit=100)
        t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)
        due_at = (t0 + timedelta(hours=2)).isoformat()

        store.add_word(term="libro", lemma="libro", gloss="book", language_pair="en-es")
        provider_calls = 0

        def provider():
            nonlocal provider_calls
            provider_calls += 1
            return [
                {
                    "term": "libro",
                    "lemma": "libro",
                    "language_pair": "en-es",
                    "reps": 3,
                    "stability": 5.0,
                    "due_at": due_at,
                }
            ]

        known1, stages1 = cache.get("en-es", deck_provider=provider, now=t0)
        known2, stages2 = cache.get("en-es", deck_provider=provider, now=t0 + timedelta(minutes=30))
        assert provider_calls == 1
        assert known1 == ["libro"]
        assert known2 == known1
        assert stages2 == stages1
        assert cache.is_cached("en-es")

        # Advancing past next_due_at forces recomputation even at the same revision.
        cache.get("en-es", deck_provider=provider, now=t0 + timedelta(hours=3))
        assert provider_calls == 2

        # Adding a word bumps deck_revision and invalidates the cached entry.
        store.add_word(term="casa", lemma="casa", gloss="house", language_pair="en-es")
        cache.get("en-es", deck_provider=provider, now=t0)
        assert provider_calls == 3

        # Explicit per-pair invalidation clears only the targeted pair.
        cache.get("en-fr", deck_provider=lambda: [], now=t0)
        assert cache.is_cached("en-es") and cache.is_cached("en-fr")
        cache.invalidate("en-es")
        assert not cache.is_cached("en-es")
        assert cache.is_cached("en-fr")

        cache.invalidate()
        assert not cache.is_cached("en-fr")
    finally:
        store.close()


def test_deck_view_cache_skips_storing_stale_snapshot_on_concurrent_mutation(tmp_path: Path) -> None:
    """If deck_revision advances during deck_provider(), the stale result is not cached."""
    store = Store(tmp_path / "diglot.db")
    try:
        cache = DeckViewCache(store, deck_page_limit=100)
        store.add_word(term="uno", lemma="uno", gloss="one", language_pair="en-es")

        def mutating_provider():
            store.add_word(term="dos", lemma="dos", gloss="two", language_pair="en-es")
            return [{"term": "uno", "lemma": "uno", "language_pair": "en-es"}]

        known, _ = cache.get("en-es", deck_provider=mutating_provider)
        assert known == ["uno"]
        assert not cache.is_cached("en-es")
    finally:
        store.close()


# ------------------------------------------------------------ ModelRegistry --


def test_model_registry_tiers_overrides_and_tutor_for_pair(tmp_path: Path) -> None:
    """ModelRegistry manages default/lookup/weave tiers, overrides, and pair cloning."""
    settings = Settings(
        corpus_dir=tmp_path / "corpus",
        data_dir=tmp_path / "data",
        llm_base_url="http://127.0.0.1:11434/v1",
        llm_api_key="default-key",
        llm_model="default-model",
        lookup_llm_base_url="http://127.0.0.1:11435/v1",
        lookup_llm_api_key="lookup-key",
        lookup_llm_model="lookup-model",
        weave_llm_base_url="",
        weave_llm_api_key="",
        weave_llm_model="",
        active_pair="en-es",
    )
    registry = ModelRegistry(
        settings=settings,
        get_active_pair=lambda: get_pair_or_default(settings.active_pair),
    )

    assert registry.llm is not None
    assert registry.tutor is not None
    assert registry.tutor.client.model == "default-model"
    assert registry.lookup_tutor is not None
    assert registry.lookup_tutor is not registry.tutor
    assert registry.lookup_tutor.client.model == "lookup-model"
    # Weave inherits default tutor when not overridden.
    assert registry.weave_tutor is registry.tutor

    # tutor_for_pair returns same instance for active pair, clones for non-active pair.
    assert registry.tutor_for_pair("en-es") is registry.tutor
    fr_tutor = registry.tutor_for_pair("en-fr")
    assert isinstance(fr_tutor, Tutor)
    assert fr_tutor is not registry.tutor
    assert fr_tutor.pair.id == "en-fr"
    assert fr_tutor.client is registry.tutor.client

    fr_lookup = registry.tutor_for_pair("en-fr", role="lookup")
    assert isinstance(fr_lookup, Tutor)
    assert fr_lookup.pair.id == "en-fr"
    assert fr_lookup.client.model == "lookup-model"


def test_model_registry_hot_reload_pair_change_and_llm_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ModelRegistry.reload() applies saved settings, fires on_pair_change, and tolerates LLMError."""
    data_dir = tmp_path / "data"
    settings = Settings(
        corpus_dir=tmp_path / "corpus",
        data_dir=data_dir,
        llm_base_url="",
        llm_api_key="",
        llm_model="",
        active_pair="en-es",
    )
    registry = ModelRegistry(
        settings=settings,
        get_active_pair=lambda: get_pair_or_default(settings.active_pair),
    )
    assert registry.tutor is None
    assert registry.tutor_for_pair("en-fr") is None

    # Save updated settings switching active_pair to en-fr and configuring a model.
    settings.settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings.settings_file.write_text(
        json.dumps(
            {
                "active_pair": "en-fr",
                "llm_base_url": "http://127.0.0.1:11434/v1",
                "llm_api_key": "k",
                "llm_model": "reloaded-model",
            }
        ),
        encoding="utf-8",
    )

    pair_changes: list[tuple[str, str]] = []
    new_pair = registry.reload(
        prev_pair="en-es",
        on_pair_change=lambda old, new: pair_changes.append((old, new)),
    )
    assert new_pair == "en-fr"
    assert pair_changes == [("en-es", "en-fr")]
    assert registry.tutor is not None
    assert registry.tutor.pair.id == "en-fr"
    assert registry.tutor.client.model == "reloaded-model"

    # Reloading again without a pair change must not re-fire on_pair_change.
    registry.reload(
        prev_pair="en-fr",
        on_pair_change=lambda old, new: pair_changes.append((old, new)),
    )
    assert pair_changes == [("en-es", "en-fr")]

    # LLMError during client creation leaves the tier None instead of crashing.
    def failing_client(*args, **kwargs):
        raise LLMError("bad endpoint")

    monkeypatch.setattr("app.model_registry.LLMClient", failing_client)
    registry.rebuild()
    assert registry.llm is None
    assert registry.tutor is None


def test_model_registry_reentrant_lock_and_setters(tmp_path: Path) -> None:
    """ModelRegistry._lock is reentrant during tier resolution and supports tutor/llm setters."""
    settings = Settings(
        corpus_dir=tmp_path / "corpus",
        data_dir=tmp_path / "data",
        llm_base_url="",
        llm_api_key="",
        llm_model="",
    )
    registry = ModelRegistry(
        settings=settings,
        get_active_pair=lambda: get_pair_or_default(settings.active_pair),
    )

    fake_client = LLMClient("http://127.0.0.1:11434/v1", "k", "m")
    fake_tutor = Tutor(fake_client, pair=get_pair_or_default("en-es"))
    registry.llm = fake_client
    registry.tutor = fake_tutor

    with registry._lock:
        assert registry.llm is fake_client
        assert registry.tutor is fake_tutor
        assert registry.lookup_tutor is fake_tutor
        assert registry.weave_tutor is fake_tutor
        assert registry.tutor_for_pair("en-es") is fake_tutor


# ------------------------------------------------ Runtime Integration Check --


def test_app_wires_collaborators_and_preserves_exports(tmp_path: Path) -> None:
    """App exposes collaborators, keeps __all__ intact, and delegates cross-pair invalidation."""
    expected_exports = {
        "DECK_PAGE_LIMIT",
        "FAILURE_TTL",
        "App",
        "_WeaveCache",
        "_job_title",
        "_paste_title",
    }
    assert set(runtime.__all__) == expected_exports

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    settings = Settings(corpus_dir=corpus, data_dir=tmp_path / "data", active_pair="en-es")
    application = App(settings)
    try:
        assert isinstance(application.glossary_cache, GlossaryCache)
        assert isinstance(application.deck_view_cache, DeckViewCache)
        assert isinstance(application.models, ModelRegistry)
        assert application.glossary is application.glossary_cache.active_glossary

        application.store.add_word(term="gato", lemma="gato", gloss="cat", language_pair="en-es")
        known, _ = application.article_deck_view("en-es")
        assert "gato" in known
        assert application.deck_view_cache.is_cached("en-es")

        application.invalidate_pair_caches()
        assert not application.deck_view_cache.is_cached("en-es")
        assert not application.glossary_cache.is_cached("en-es")
    finally:
        application.jobs.stop()
        application.store.close()

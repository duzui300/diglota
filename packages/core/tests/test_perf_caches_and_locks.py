"""Regression tests for deck revision caching, next_due_at refresh, and Library refresh lock."""

from __future__ import annotations

import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import library as library_module  # noqa: E402
from app import vocab as vocab_module  # noqa: E402
from app.api import create_app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.diglot import parse_article  # noqa: E402
from app.library import Library  # noqa: E402
from app.runtime import App  # noqa: E402
from app.store import Store  # noqa: E402

SAMPLE_ARTICLE = """### Article Identification & Preview

- **Article Title:** Cached Reading Article
- **Author:** Tester

# Cached Reading Article

**By Tester**

El arte se vuelve **más personal** (*more personal*) cada vez, y los anales (*annals*)
de la historia del arte **pintan** (*they paint*) un panorama diferente.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **volverse** / **se vuelve** (*to become*)
"""

SECOND_ARTICLE = """### Article Identification & Preview

- **Article Title:** Second Cached Article
- **Author:** Tester

# Second Cached Article

**By Tester**

La ciencia avanza con **nuevos descubrimientos** (*new discoveries*) cada semana.
"""


def _make_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "cached-reading-article.md").write_text(SAMPLE_ARTICLE, encoding="utf-8")
    settings = Settings(corpus_dir=corpus, data_dir=tmp_path / "data")
    application = App(settings)
    application.library.refresh()
    fastapi_app = create_app(application)
    return application, TestClient(fastapi_app)


def test_store_deck_revision_monotonic_per_pair_and_reset(tmp_path):
    store = Store(tmp_path / "deck.db")
    try:
        r0_es = store.deck_revision("es-en")
        r0_fr = store.deck_revision("fr-en")
        assert r0_es == 0
        assert r0_fr == 0

        w1 = store.add_word(term="anales", lemma="anales", gloss="annals", language_pair="es-en")
        r1_es = store.deck_revision("es-en")
        assert r1_es > r0_es
        assert store.deck_revision("fr-en") == r0_fr

        # Idempotent add of existing lemma does not spuriously bump.
        store.add_word(term="anales", lemma="anales", gloss="annals", language_pair="es-en")
        assert store.deck_revision("es-en") == r1_es

        # update_word bumps only the word's pair.
        store.update_word(w1["id"], gloss="chronicles")
        r2_es = store.deck_revision("es-en")
        assert r2_es > r1_es
        assert store.deck_revision("fr-en") == r0_fr

        # review_card and record_review bump only the card's pair.
        due = store.due_cards(language_pair="es-en")
        card_id = due[0]["card_id"]
        rev1 = store.review_card(card_id, "good")
        r3_es = store.deck_revision("es-en")
        assert r3_es > r2_es
        assert store.deck_revision("fr-en") == r0_fr

        # undo_review bumps the card's pair.
        undone = store.undo_review(rev1["review_id"])
        assert undone is not None
        r4_es = store.deck_revision("es-en")
        assert r4_es > r3_es
        assert store.deck_revision("fr-en") == r0_fr

        # record_review alias also bumps.
        store.record_review(card_id, "hard")
        r5_es = store.deck_revision("es-en")
        assert r5_es > r4_es

        # French word bumps fr-en without bumping es-en.
        w_fr = store.add_word(term="bonjour", lemma="bonjour", gloss="hello", language_pair="fr-en")
        r1_fr = store.deck_revision("fr-en")
        assert r1_fr > r0_fr
        assert store.deck_revision("es-en") == r5_es

        # delete_word bumps only the deleted word's pair.
        assert store.delete_word(w_fr["id"]) is True
        r2_fr = store.deck_revision("fr-en")
        assert r2_fr > r1_fr
        assert store.deck_revision("es-en") == r5_es

        # Non-existent delete/update do not bump.
        assert store.delete_word(999999) is False
        store.update_word(999999, gloss="noop")
        assert store.deck_revision("es-en") == r5_es
        assert store.deck_revision("fr-en") == r2_fr

        # reset() performs a global monotonic bump across all pairs.
        store.reset(keep_words=True)
        r_reset_es = store.deck_revision("es-en")
        r_reset_fr = store.deck_revision("fr-en")
        r_reset_de = store.deck_revision("de-en")
        assert r_reset_es > r5_es
        assert r_reset_fr > r2_fr
        assert r_reset_de > 0
        assert r_reset_es == r_reset_fr == r_reset_de

        store.reset(keep_words=False)
        assert store.deck_revision("es-en") > r_reset_es
    finally:
        store.close()


def test_warm_routes_trigger_zero_list_words_and_zero_deck_signature(tmp_path, monkeypatch):
    application, client = _make_client(tmp_path, monkeypatch)
    try:
        w = application.store.add_word(term="anales", lemma="anales", gloss="annals")
        w_deck = application.store.add_word(term="el genoma", lemma="genoma", gloss="the genome")

        # Cold calls warm library coverage, article deck view, and glossary caches.
        r_lib = client.get("/api/library")
        assert r_lib.status_code == 200
        r_art = client.get("/api/article/cached-reading-article")
        assert r_art.status_code == 200
        assert "anales" in r_art.json()["known"]
        r_lookup = client.post(
            "/api/word/lookup",
            json={"term": "genoma"},
            headers={"X-Diglota-Request": "1"},
        )
        assert r_lookup.status_code == 200
        assert r_lookup.json()["gloss"] == "the genome"

        # Instrument list_words and deck_signature to assert zero calls on warm requests.
        list_words_calls = 0
        orig_list_words = application.store.list_words

        def counting_list_words(*args, **kwargs):
            nonlocal list_words_calls
            list_words_calls += 1
            return orig_list_words(*args, **kwargs)

        sig_calls = 0
        orig_sig = library_module.deck_signature

        def counting_sig(*args, **kwargs):
            nonlocal sig_calls
            sig_calls += 1
            return orig_sig(*args, **kwargs)

        monkeypatch.setattr(application.store, "list_words", counting_list_words)
        monkeypatch.setattr(library_module, "deck_signature", counting_sig)

        # Second calls with unchanged deck must hit caches with zero list_words and zero sorts.
        assert client.get("/api/library").status_code == 200
        assert client.get("/api/article/cached-reading-article").status_code == 200
        # Uncached lookup term that misses SQLite cache and resolves via glossary.
        r_miss = client.post(
            "/api/word/lookup",
            json={"term": "pintan"},
            headers={"X-Diglota-Request": "1"},
        )
        assert r_miss.status_code == 200
        assert r_miss.json()["gloss"] == "they paint"

        assert list_words_calls == 0, f"expected 0 list_words calls, got {list_words_calls}"
        assert sig_calls == 0, f"expected 0 deck_signature calls, got {sig_calls}"

        # Mutations must bump deck_revision and refresh derived views on the next read.
        application.store.update_word(w_deck["id"], gloss="human genome")
        r_lookup2 = client.post(
            "/api/word/lookup",
            json={"term": "genoma"},
            headers={"X-Diglota-Request": "1"},
        )
        assert r_lookup2.status_code == 200
        assert r_lookup2.json()["gloss"] == "human genome"

        application.store.add_word(term="pintan", lemma="pintar", gloss="they paint")
        r_art2 = client.get("/api/article/cached-reading-article")
        assert r_art2.status_code == 200
        assert "pintan" in r_art2.json()["known"]
        assert "pintar" in r_art2.json()["known_stages"]["lemmas"]

        application.store.delete_word(w["id"])
        r_art3 = client.get("/api/article/cached-reading-article")
        assert r_art3.status_code == 200
        assert "anales" not in r_art3.json()["known"]

        application.store.reset()
        r_art4 = client.get("/api/article/cached-reading-article")
        assert r_art4.status_code == 200
        assert r_art4.json()["known"] == []
    finally:
        application.jobs.stop()
        application.store.close()


def test_article_due_sets_refresh_when_clock_passes_next_due_at(tmp_path, monkeypatch):
    application, client = _make_client(tmp_path, monkeypatch)
    try:
        application.store.add_word(term="anales", lemma="anales", gloss="annals")
        due_cards = application.store.due_cards()
        card_id = due_cards[0]["card_id"]
        reviewed = application.store.review_card(card_id, "good")
        due_at = datetime.fromisoformat(reviewed["due_at"])
        if due_at.tzinfo is None:
            due_at = due_at.replace(tzinfo=timezone.utc)

        current_time = [due_at - timedelta(hours=2)]
        monkeypatch.setattr(vocab_module, "_utcnow", lambda: current_time[0])

        # First call before due_at: not due yet.
        r1 = client.get("/api/article/cached-reading-article")
        assert r1.status_code == 200
        stages1 = r1.json()["known_stages"]
        assert "anales" not in stages1["due_lemmas"]

        # Second call still before due_at: served from cache with zero list_words calls.
        list_calls = 0
        orig_list = application.store.list_words

        def counting_list(*args, **kwargs):
            nonlocal list_calls
            list_calls += 1
            return orig_list(*args, **kwargs)

        monkeypatch.setattr(application.store, "list_words", counting_list)
        current_time[0] = due_at - timedelta(minutes=5)
        r2 = client.get("/api/article/cached-reading-article")
        assert r2.status_code == 200
        assert "anales" not in r2.json()["known_stages"]["due_lemmas"]
        assert list_calls == 0

        # Advance clock past due_at WITHOUT any deck write: due sets must refresh.
        current_time[0] = due_at + timedelta(seconds=1)
        r3 = client.get("/api/article/cached-reading-article")
        assert r3.status_code == 200
        stages3 = r3.json()["known_stages"]
        assert "anales" in stages3["due_lemmas"]
        assert len(stages3["due_stems"]) > 0
        assert list_calls == 1
    finally:
        application.jobs.stop()
        application.store.close()


def test_library_raw_deck_fallback_compatibility(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "cached-reading-article.md").write_text(SAMPLE_ARTICLE, encoding="utf-8")
    lib = Library(corpus, tmp_path / "lib")
    lib.refresh()

    entry = lib.get("cached-reading-article")
    assert entry is not None
    raw_deck = [{"term": "anales", "lemma": "anales", "gloss": "annals"}]

    cov = lib.coverage(entry.article, raw_deck)
    assert cov["text"]["known_types"] >= 1
    ratios = lib.coverage_ratios([entry], raw_deck)
    assert ratios[entry.article.slug] == cov["text"]["token_ratio"]
    cat = lib.catalogue(raw_deck, {})
    assert len(cat) == 1
    assert cat[0]["coverage"] == cov


def test_library_refresh_does_not_block_concurrent_reads(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    lib_dir = tmp_path / "lib"
    corpus.mkdir()
    lib_dir.mkdir()
    (corpus / "cached-reading-article.md").write_text(SAMPLE_ARTICLE, encoding="utf-8")

    lib = Library(corpus, lib_dir)
    lib.refresh()
    rev_before = lib.revision
    assert lib.get("cached-reading-article") is not None

    # Write a new article to trigger parsing on the next refresh.
    new_path = lib_dir / "second-cached-article.md"
    new_path.write_text(SECOND_ARTICLE, encoding="utf-8")

    parse_entered = threading.Event()
    allow_parse = threading.Event()
    orig_safe_parse = library_module._safe_parse

    def slow_safe_parse(path: Path):
        if path == new_path:
            parse_entered.set()
            assert allow_parse.wait(timeout=5), "timed out waiting to release _safe_parse"
        return orig_safe_parse(path)

    monkeypatch.setattr(library_module, "_safe_parse", slow_safe_parse)

    refresh_thread = threading.Thread(target=lib.refresh)
    refresh_thread.start()
    assert parse_entered.wait(timeout=5), "refresh did not reach _safe_parse"

    # While refresh is blocked inside _safe_parse, concurrent reads must not block.
    read_done = threading.Event()
    read_results: list[object] = []

    def reader():
        read_results.append(lib.get("cached-reading-article"))
        read_results.append(lib.all())
        read_done.set()

    reader_thread = threading.Thread(target=reader)
    reader_thread.start()
    assert read_done.wait(timeout=1.0), "concurrent library.get()/all() blocked during refresh()"
    reader_thread.join(timeout=1.0)
    assert read_results[0] is not None
    assert len(read_results[1]) == 1

    # Release parse and verify atomic visibility + monotonic revision.
    allow_parse.set()
    refresh_thread.join(timeout=5)
    assert not refresh_thread.is_alive()
    assert lib.revision > rev_before
    assert lib.get("second-cached-article") is not None
    assert len(lib.all()) == 2


def test_library_concurrent_refreshes_and_add_article_serialize_cleanly(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    lib_dir = tmp_path / "lib"
    corpus.mkdir()
    lib_dir.mkdir()
    (corpus / "cached-reading-article.md").write_text(SAMPLE_ARTICLE, encoding="utf-8")

    lib = Library(corpus, lib_dir)
    lib.refresh()
    start_rev = lib.revision

    new_path = lib_dir / "second-cached-article.md"
    new_path.write_text(SECOND_ARTICLE, encoding="utf-8")

    parse_entered = threading.Event()
    allow_parse = threading.Event()
    orig_safe_parse = library_module._safe_parse
    parse_calls = 0

    def gated_parse(path: Path):
        nonlocal parse_calls
        if path == new_path:
            parse_calls += 1
            parse_entered.set()
            assert allow_parse.wait(timeout=5)
        return orig_safe_parse(path)

    monkeypatch.setattr(library_module, "_safe_parse", gated_parse)

    t1 = threading.Thread(target=lib.refresh)
    t2 = threading.Thread(target=lib.refresh)
    t1.start()
    assert parse_entered.wait(timeout=5)
    t2.start()

    # Also register an article concurrently via add_article; it must serialize cleanly.
    extra = parse_article(
        SECOND_ARTICLE.replace("Second Cached Article", "Third Added Article"),
        fallback_slug="third-added-article",
    )
    assert extra is not None
    t3 = threading.Thread(target=lambda: lib.add_article(extra.slug, extra, imported=True))
    t3.start()

    allow_parse.set()
    for t in (t1, t2, t3):
        t.join(timeout=5)
        assert not t.is_alive()

    # The second refresh reused the warm _file_cache populated by the first refresh.
    assert parse_calls == 1
    assert lib.revision > start_rev
    assert lib.get("cached-reading-article") is not None
    assert lib.get("second-cached-article") is not None
    assert lib.get("third-added-article") is not None
    assert new_path in lib._file_cache


def test_cold_article_reuses_deck_stems_without_calling_known_stems(tmp_path, monkeypatch):
    application, client = _make_client(tmp_path, monkeypatch)
    try:
        application.store.add_word(term="anales", lemma="anales", gloss="annals")
        application.store.add_word(term="se vuelve", lemma="volverse", gloss="to become")

        stage_calls = 0
        orig_stage_map = vocab_module.known_stage_map_with_next_due

        def counting_stage_map(*args, **kwargs):
            nonlocal stage_calls
            stage_calls += 1
            return orig_stage_map(*args, **kwargs)

        known_stems_calls = 0
        orig_known_stems = vocab_module.known_stems

        def counting_known_stems(*args, **kwargs):
            nonlocal known_stems_calls
            known_stems_calls += 1
            return orig_known_stems(*args, **kwargs)

        monkeypatch.setattr(vocab_module, "known_stage_map_with_next_due", counting_stage_map)
        monkeypatch.setattr(vocab_module, "known_stems", counting_known_stems)

        resp = client.get("/api/article/cached-reading-article")
        assert resp.status_code == 200
        payload = resp.json()
        assert stage_calls == 1, f"expected 1 known_stage_map_with_next_due call, got {stage_calls}"
        assert known_stems_calls == 0, f"expected 0 known_stems calls, got {known_stems_calls}"

        # Coverage matches direct text_coverage calculation.
        entry = application.library.get("cached-reading-article")
        assert entry is not None
        deck = application.store.list_words(limit=5000, include_preview=False)
        expected_text = vocab_module.text_coverage(entry.article, deck)
        assert payload["coverage"]["text"] == expected_text
    finally:
        application.jobs.stop()
        application.store.close()


def test_ensure_glossary_uses_list_glossary_words_and_article_glossary_avoids_to_dict(tmp_path, monkeypatch):
    from app.glossary import Entry, Glossary

    application, client = _make_client(tmp_path, monkeypatch)
    try:
        application.store.add_word(term="anales", lemma="anales", gloss="annals", pos="noun")
        application.store.add_word(term="el genoma", lemma="genoma", gloss="the genome", pos="noun")

        glossary_word_calls = 0
        orig_list_glossary_words = application.store.list_glossary_words

        def counting_list_glossary_words(*args, **kwargs):
            nonlocal glossary_word_calls
            glossary_word_calls += 1
            return orig_list_glossary_words(*args, **kwargs)

        list_words_calls = 0
        orig_list_words = application.store.list_words

        def counting_list_words(*args, **kwargs):
            nonlocal list_words_calls
            list_words_calls += 1
            return orig_list_words(*args, **kwargs)

        monkeypatch.setattr(application.store, "list_glossary_words", counting_list_glossary_words)
        monkeypatch.setattr(application.store, "list_words", counting_list_words)

        built = application.ensure_glossary()
        assert glossary_word_calls == 1
        assert list_words_calls == 0

        # Exact equivalence with Glossary built from list_words(include_preview=False).
        articles = [e.article for e in application.library.all(pair_id=application.active_pair.id)]
        ref_deck = orig_list_words(limit=5000, include_preview=False, language_pair=application.active_pair.id)
        reference = Glossary(pair=application.active_pair).build(articles, ref_deck)
        assert built.compact() == reference.compact()
        assert len(built) == len(reference)

        # GET /api/glossary/article/{slug} uses compact_keys() with zero Entry.to_dict() calls on existing glossary entries.
        existing_entry_ids = {id(e) for bucket in built.entries.values() for e in bucket}
        glossary_to_dict_calls = 0
        orig_to_dict = Entry.to_dict

        def counting_to_dict(self):
            nonlocal glossary_to_dict_calls
            if id(self) in existing_entry_ids:
                glossary_to_dict_calls += 1
            return orig_to_dict(self)

        compact_calls = 0
        orig_compact = Glossary.compact

        def counting_compact(self):
            nonlocal compact_calls
            compact_calls += 1
            return orig_compact(self)

        monkeypatch.setattr(Entry, "to_dict", counting_to_dict)
        monkeypatch.setattr(Glossary, "compact", counting_compact)
        resp = client.get("/api/glossary/article/cached-reading-article")
        assert resp.status_code == 200
        assert compact_calls == 0, f"expected 0 Glossary.compact calls, got {compact_calls}"
        assert glossary_to_dict_calls == 0, (
            f"expected 0 Entry.to_dict calls on existing glossary entries, got {glossary_to_dict_calls}"
        )
    finally:
        application.jobs.stop()
        application.store.close()


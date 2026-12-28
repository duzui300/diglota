"""Regression, parity, and query-plan tests for Wave 22B core backend performance optimizations."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app import library as library_module
from app import transfer
from app.config import Settings
from app.diglot import Article, Block, Span, content_fingerprint, parse_article
from app.glossary import Glossary, build_glossary
from app.glossary import extract as glossary_extract
from app.languages import LanguagePair, fold_text
from app.runtime import App
from app.server import create_app
from app.storage.migrations import migrate
from app.store import Store

SAMPLE_ES_A = """### Article Identification & Preview

- **Article Title:** La Galaxia
- **Author:** Tester
- **Direct URL:** https://example.com/galaxia
- **Preview:** A short astronomy story.

# La Galaxia

**By Tester**

Los **anales** (*annals*) del cosmos muestran **estrellas** (*stars*) muy antiguas.
Otra frase tiene **planetas** (*planets*) lejanos y brillantes.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **brillar / brilla, brilló** (*to shine*)
"""

SAMPLE_ES_B = """### Article Identification & Preview

- **Article Title:** El Océano
- **Author:** Tester
- **Direct URL:** https://example.com/oceano
- **Preview:** A short ocean story.

# El Océano

**By Tester**

El **océano** (*ocean*) guarda **corrientes** (*currents*) profundas.
"""


def _make_app_and_client(tmp_path: Path, monkeypatch: Any) -> tuple[App, TestClient]:
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir(exist_ok=True)
    (corpus_dir / "la-galaxia.md").write_text(SAMPLE_ES_A, encoding="utf-8")
    settings = Settings(
        data_dir=tmp_path / "data",
        corpus_dir=corpus_dir,
    )
    settings.library_dir.mkdir(parents=True, exist_ok=True)
    application = App(settings)
    application.library.refresh()
    client = TestClient(create_app(application))
    return application, client


# --------------------------------------------------------------------------- #
# 1. Layered Glossary & Incremental Updates
# --------------------------------------------------------------------------- #


def _assert_glossary_parity(actual: Glossary, expected: Glossary, probe_terms: list[str]) -> None:
    assert len(actual) == len(expected)
    assert actual.compact_keys() == expected.compact_keys()
    assert actual.compact() == expected.compact()
    for term in probe_terms:
        got = actual.lookup(term)
        want = expected.lookup(term)
        assert (got.to_dict() if got else None) == (want.to_dict() if want else None), term


def test_layered_glossary_equivalence_and_donor_enrichment(tmp_path: Path, monkeypatch: Any) -> None:
    application, _ = _make_app_and_client(tmp_path, monkeypatch)
    try:
        pair = application.active_pair

        def fresh_build() -> Glossary:
            articles = [e.article for e in application.library.all(pair_id=pair.id)]
            deck = application.store.list_glossary_words(limit=5000, language_pair=pair.id)
            return build_glossary(pair, articles, deck, lexicons=application.lexicons)

        probes = ["anales", "estrellas", "brilla", "genoma", "planetas", "océano", "corrientes"]

        # Cold build parity.
        g = application.ensure_glossary()
        _assert_glossary_parity(g, fresh_build(), probes)

        # Add word with phonetic donor fields matching an existing corpus surface ("anales").
        w_donor = application.store.add_word(
            term="anales",
            lemma="anales",
            gloss="historical annals",
            reading="a-na-les",
            ipa="/aˈnales/",
            pronunciation_note="stress on second syllable",
        )
        g = application.ensure_glossary()
        _assert_glossary_parity(g, fresh_build(), probes)
        hit = g.lookup("anales")
        assert hit is not None
        assert hit.source == "focus"
        assert hit.reading == "a-na-les"
        assert hit.pronunciation_note == "stress on second syllable"

        # Add a new deck-only word with distinct lemma.
        w_new = application.store.add_word(
            term="el genoma", lemma="genoma", gloss="the genome", pos="noun"
        )
        g = application.ensure_glossary()
        _assert_glossary_parity(g, fresh_build(), probes)
        assert g.lookup("genoma") is not None
        assert g.lookup("genoma").gloss == "the genome"  # type: ignore[union-attr]

        # Update word gloss.
        application.store.update_word(w_new["id"], gloss="human genome")
        g = application.ensure_glossary()
        _assert_glossary_parity(g, fresh_build(), probes)
        assert g.lookup("genoma").gloss == "human genome"  # type: ignore[union-attr]

        # Delete donor deck word: corpus entry must revert to original fields without leakage.
        application.store.delete_word(w_donor["id"])
        g = application.ensure_glossary()
        _assert_glossary_parity(g, fresh_build(), probes)
        hit_after = g.lookup("anales")
        assert hit_after is not None
        assert hit_after.reading is None
        assert hit_after.pronunciation_note is None

        # Add a new article on disk and refresh library.
        (application.settings.library_dir / "el-oceano.md").write_text(SAMPLE_ES_B, encoding="utf-8")
        application.library.refresh()
        g = application.ensure_glossary()
        _assert_glossary_parity(g, fresh_build(), probes)
        assert g.lookup("océano") is not None

        # Bulk reset triggers clean full deck resync.
        application.store.reset(keep_words=False)
        g = application.ensure_glossary()
        _assert_glossary_parity(g, fresh_build(), probes)
        assert g.lookup("genoma") is None
    finally:
        application.jobs.stop()
        application.store.close()


def test_word_edits_skip_article_reabsorb_and_library_refresh_mines_only_new_article(
    tmp_path: Path, monkeypatch: Any
) -> None:
    application, _ = _make_app_and_client(tmp_path, monkeypatch)
    try:
        for idx in range(5):
            application.store.add_word(
                term=f"palabra{idx}", lemma=f"palabra{idx}", gloss=f"word {idx}"
            )
        # Warm initial layered glossary.
        application.ensure_glossary()

        article_calls = 0
        orig_mine_article = glossary_extract._mine_article

        def spy_mine_article(article: Article, pair: LanguagePair) -> Any:
            nonlocal article_calls
            article_calls += 1
            return orig_mine_article(article, pair)

        deck_calls = 0
        orig_mine_deck = glossary_extract._mine_deck_word

        def spy_mine_deck(word: dict[str, Any], pair: LanguagePair, **kwargs: Any) -> Any:
            nonlocal deck_calls
            deck_calls += 1
            return orig_mine_deck(word, pair, **kwargs)

        list_glossary_calls = 0
        orig_list_glossary = application.store.list_glossary_words

        def spy_list_glossary(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            nonlocal list_glossary_calls
            list_glossary_calls += 1
            return orig_list_glossary(*args, **kwargs)

        monkeypatch.setattr(glossary_extract, "_mine_article", spy_mine_article)
        monkeypatch.setattr(glossary_extract, "_mine_deck_word", spy_mine_deck)
        monkeypatch.setattr(application.store, "list_glossary_words", spy_list_glossary)

        # Single add_word: 0 article absorbs, 1 deck word absorb, 0 full deck reloads.
        w = application.store.add_word(term="cometa", lemma="cometa", gloss="comet")
        g = application.ensure_glossary()
        assert g.lookup("cometa") is not None
        assert article_calls == 0
        assert deck_calls == 1
        assert list_glossary_calls == 0

        # Single update_word: 0 article absorbs, 1 deck word absorb, 0 full deck reloads.
        application.store.update_word(w["id"], gloss="bright comet")
        g = application.ensure_glossary()
        assert g.lookup("cometa").gloss == "bright comet"  # type: ignore[union-attr]
        assert article_calls == 0
        assert deck_calls == 2
        assert list_glossary_calls == 0

        # Single delete_word: 0 article absorbs, 0 deck word absorbs, 0 full deck reloads.
        application.store.delete_word(w["id"])
        g = application.ensure_glossary()
        assert g.lookup("cometa") is None
        assert article_calls == 0
        assert deck_calls == 2
        assert list_glossary_calls == 0

        # Importing 1 new article mines ONLY that article and performs 0 deck reloads.
        (application.settings.library_dir / "el-oceano.md").write_text(SAMPLE_ES_B, encoding="utf-8")
        application.library.refresh()
        g = application.ensure_glossary()
        assert g.lookup("océano") is not None
        assert article_calls == 1
        assert deck_calls == 2
        assert list_glossary_calls == 0
    finally:
        application.jobs.stop()
        application.store.close()


# --------------------------------------------------------------------------- #
# 2. Shared Lesson Parsing, Fingerprints, and Coverage Cache
# --------------------------------------------------------------------------- #


def test_share_routes_parse_once_cache_fingerprints_and_avoid_deck_signature(
    tmp_path: Path, monkeypatch: Any
) -> None:
    application, client = _make_app_and_client(tmp_path, monkeypatch)
    try:
        application.store.add_word(term="océano", lemma="océano", gloss="ocean")
        # Warm library and fingerprint cache on existing library articles.
        existing_entries = application.library.all(pair_id="en-es")
        assert len(existing_entries) == 1
        _ = content_fingerprint(existing_entries[0].article)
        assert existing_entries[0].article._content_fingerprint_cache is not None

        parse_calls = 0
        orig_parse = transfer.parse_article

        def spy_parse(*args: Any, **kwargs: Any) -> Any:
            nonlocal parse_calls
            parse_calls += 1
            return orig_parse(*args, **kwargs)

        sig_calls = 0
        orig_sig = library_module.deck_signature

        def spy_sig(*args: Any, **kwargs: Any) -> int:
            nonlocal sig_calls
            sig_calls += 1
            return orig_sig(*args, **kwargs)

        list_words_calls = 0
        orig_list_words = application.store.list_words

        def spy_list_words(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            nonlocal list_words_calls
            list_words_calls += 1
            return orig_list_words(*args, **kwargs)

        monkeypatch.setattr(transfer, "parse_article", spy_parse)
        monkeypatch.setattr(library_module, "deck_signature", spy_sig)
        monkeypatch.setattr(application.store, "list_words", spy_list_words)

        # Inspect parses exactly once, uses vocab_revision (0 deck_signature), and 0 list_words.
        r_insp = client.post(
            "/api/transfer/inspect",
            json={"text": SAMPLE_ES_B},
            headers={"X-Diglota-Request": "1"},
        )
        assert r_insp.status_code == 200
        assert r_insp.json()["ok"] is True
        assert r_insp.json()["known"]["known"] >= 1
        assert parse_calls == 1
        assert sig_calls == 0
        assert list_words_calls == 0

        # Import parses exactly once (direct registration via Library.add_article, no refresh reparse).
        parse_calls = 0
        r_imp = client.post(
            "/api/transfer/import",
            json={"text": SAMPLE_ES_B},
            headers={"X-Diglota-Request": "1"},
        )
        assert r_imp.status_code == 200
        slug = r_imp.json()["slug"]
        assert parse_calls == 1
        assert sig_calls == 0
        assert list_words_calls == 0
        entry = application.library.get(slug)
        assert entry is not None
        assert entry.imported is True
        assert entry.path is not None and entry.path.exists()
        assert entry.path in application.library._file_cache
    finally:
        application.jobs.stop()
        application.store.close()


def test_transfer_inspect_coverage_cache_key_prevents_slug_collision(
    tmp_path: Path, monkeypatch: Any
) -> None:
    application, client = _make_app_and_client(tmp_path, monkeypatch)
    try:
        application.store.add_word(term="océano", lemma="océano", gloss="ocean")

        lesson_two = """### Article Identification & Preview

- **Article Title:** La Montaña
- **Author:** Tester

# La Montaña

**By Tester**

La **montaña** (*mountain*) tiene **nieve** (*snow*) blanca.
"""
        r1 = client.post(
            "/api/transfer/inspect",
            json={"text": SAMPLE_ES_B},
            headers={"X-Diglota-Request": "1"},
        )
        r2 = client.post(
            "/api/transfer/inspect",
            json={"text": lesson_two},
            headers={"X-Diglota-Request": "1"},
        )
        assert r1.status_code == 200 and r2.status_code == 200
        assert r1.json()["known"]["known"] >= 1
        assert r2.json()["known"]["known"] == 0
    finally:
        application.jobs.stop()
        application.store.close()


# --------------------------------------------------------------------------- #
# 3. SQLite Indexes, term_folded Migration, Sort Plans, and Stage Counts
# --------------------------------------------------------------------------- #


def test_term_folded_migration_and_indexed_sorts_and_stage_counts(tmp_path: Path) -> None:
    db_path = tmp_path / "deck.db"
    store = Store(db_path)
    try:
        now = datetime.now(UTC)
        # Seed words across accented Latin terms and all 4 SRS stages.
        w_accent = store.add_word(term="Árbol", lemma="arbol", gloss="tree")
        w_b = store.add_word(term="barco", lemma="barco", gloss="boat")
        w_a = store.add_word(term="azul", lemma="azul", gloss="blue")
        store.add_word(term="Época", lemma="epoca", gloss="era")
        assert "term_folded" not in w_accent

        # Assign distinct SRS stages/lapses/due_at directly for deterministic ordering checks.
        with store.write() as conn:
            # w_accent: mature (interval_days >= 21)
            conn.execute(
                "UPDATE cards SET state='review', interval_days=30.0, reps=5, lapses=0, due_at=? WHERE word_id=?",
                ((now + timedelta(days=10)).isoformat(), w_accent["id"]),
            )
            # w_b: young (1 <= interval_days < 21, reps >= 1)
            conn.execute(
                "UPDATE cards SET state='review', interval_days=5.0, reps=2, lapses=3, due_at=? WHERE word_id=?",
                ((now - timedelta(hours=2)).isoformat(), w_b["id"]),
            )
            # w_a: learning (reps=0, state='learning')
            conn.execute(
                "UPDATE cards SET state='learning', interval_days=0.0, reps=0, lapses=1, due_at=? WHERE word_id=?",
                ((now - timedelta(hours=5)).isoformat(), w_a["id"]),
            )
            # w_e remains new (reps=0, state='new')

        # Verify stage_counts matches exact distribution.
        assert store.stage_counts() == {"new": 1, "learning": 1, "young": 1, "mature": 1}

        # Verify EXPLAIN QUERY PLAN for unfiltered sorts has no temp B-tree.
        conn = store.conn
        conn.execute("ANALYZE")
        alpha_plan = " ".join(
            row[3]
            for row in conn.execute(
                """EXPLAIN QUERY PLAN
                   SELECT w.*, c.stability FROM words w
                     LEFT JOIN cards c ON c.word_id = w.id AND c.kind = 'recall'
                    WHERE w.language_pair = 'en-es'
                    ORDER BY w.term_folded ASC, w.id DESC LIMIT 50 OFFSET 0"""
            ).fetchall()
        )
        assert "TEMP B-TREE" not in alpha_plan.upper(), alpha_plan
        assert "idx_words_pair_term_folded" in alpha_plan, alpha_plan

        stuck_plan = " ".join(
            row[3]
            for row in conn.execute(
                """EXPLAIN QUERY PLAN
                   SELECT w.*, c.stability FROM cards c
                     JOIN words w ON w.id = c.word_id
                    WHERE c.language_pair = 'en-es' AND c.kind = 'recall'
                    ORDER BY c.lapses DESC, c.interval_days ASC, c.word_id DESC LIMIT 50 OFFSET 0"""
            ).fetchall()
        )
        assert "TEMP B-TREE" not in stuck_plan.upper(), stuck_plan
        assert "idx_cards_pair_kind_stuck" in stuck_plan, stuck_plan

        due_plan = " ".join(
            row[3]
            for row in conn.execute(
                """EXPLAIN QUERY PLAN
                   SELECT w.*, c.stability FROM cards c
                     JOIN words w ON w.id = c.word_id
                    WHERE c.language_pair = 'en-es' AND c.kind = 'recall'
                    ORDER BY (CASE WHEN c.interval_days < 21.0 AND c.reps = 0 AND c.state NOT IN ('learning', 'relearning') THEN 1 ELSE 0 END) ASC,
                             c.due_at ASC, c.word_id DESC LIMIT 50 OFFSET 0"""
            ).fetchall()
        )
        assert "TEMP B-TREE" not in due_plan.upper(), due_plan
        assert "idx_cards_pair_kind_due" in due_plan, due_plan

        stage_plan = " ".join(
            row[3]
            for row in conn.execute(
                """EXPLAIN QUERY PLAN
                   SELECT COALESCE(SUM(CASE WHEN interval_days >= 21.0 THEN 1 ELSE 0 END), 0)
                     FROM cards WHERE language_pair = 'en-es' AND kind = 'recall'"""
            ).fetchall()
        )
        assert "TEMP B-TREE" not in stage_plan.upper(), stage_plan
        assert "idx_cards_pair_kind_stage" in stage_plan, stage_plan
        assert "COVERING INDEX" in stage_plan.upper(), stage_plan

        # Verify list_words(sort="alpha") makes 0 diglot_fold UDF calls and orders accented terms properly.
        fold_udf_calls = 0

        def counting_fold(text: str | None) -> str:
            nonlocal fold_udf_calls
            fold_udf_calls += 1
            return fold_text(text or "")

        conn.create_function("diglot_fold", 1, counting_fold)
        alpha_rows = store.list_words(sort="alpha", include_preview=False)
        assert fold_udf_calls == 0
        assert [r["term"] for r in alpha_rows] == ["Árbol", "azul", "barco", "Época"]
        assert all("term_folded" not in r for r in alpha_rows)

        # Verify due and stuck ordering.
        due_rows = store.list_words(sort="due", include_preview=False)
        assert [r["term"] for r in due_rows] == ["azul", "barco", "Árbol", "Época"]
        stuck_rows = store.list_words(sort="stuck", include_preview=False)
        assert [r["term"] for r in stuck_rows][:2] == ["barco", "azul"]

        # Orphan words after reset(keep_words=True) must fall back cleanly and count as 'new'.
        store.reset(keep_words=True)
        assert store.stage_counts() == {"new": 4, "learning": 0, "young": 0, "mature": 0}
        assert len(store.list_words(sort="due", include_preview=False)) == 4
        assert len(store.list_words(sort="stuck", include_preview=False)) == 4

        # Simulate NULL term_folded and verify idempotent migration backfill.
        with store.write() as wconn:
            wconn.execute("UPDATE words SET term_folded = NULL")
        migrate(store.conn, db_path)
        folded_vals = store.conn.execute("SELECT term, term_folded FROM words").fetchall()
        assert all(row[1] == fold_text(row[0]) for row in folded_vals)
    finally:
        store.close()


# --------------------------------------------------------------------------- #
# 4. Article.context_for Folded-Sentence Cache
# --------------------------------------------------------------------------- #


def test_article_context_for_caches_sentences_across_scripts_and_empty_articles(
    monkeypatch: Any,
) -> None:
    article = parse_article(SAMPLE_ES_A, fallback_slug="galaxia")
    assert article is not None

    split_calls = 0
    orig_split = LanguagePair.split_sentences

    def spy_split(self: LanguagePair, text: str) -> list[str]:
        nonlocal split_calls
        split_calls += 1
        return orig_split(self, text)

    monkeypatch.setattr(LanguagePair, "split_sentences", spy_split)

    # First call builds cache (1 call per paragraph block).
    ctx1 = article.context_for("estrellas")
    assert ctx1 is not None and "estrellas" in ctx1
    initial_splits = split_calls
    assert initial_splits >= 1

    # Subsequent calls (hit, accented hit, miss) reuse cache with 0 split_sentences calls.
    ctx2 = article.context_for("planetas")
    assert ctx2 is not None and "planetas" in ctx2
    assert article.context_for("inexistente") is None
    assert split_calls == initial_splits

    # Article with no paragraph blocks caches empty tuple () and skips rescanning.
    empty_art = Article(
        slug="empty",
        title="Empty",
        author=None,
        url=None,
        preview=None,
        date=None,
        day=None,
        blocks=[Block(kind="h", spans=[Span(lang="en", text="Heading")], level=1)],
        vocab=[],
        grammar=[],
        source="test",
    )
    assert empty_art.context_for("anything") is None
    assert empty_art._context_sentences_cache == ()
    assert empty_art.context_for("anything") is None

    # CJK (en-ja) and Hangul (en-ko) parity.
    ja_art = Article(
        slug="ja",
        title="JA",
        author=None,
        url=None,
        preview=None,
        date=None,
        day=None,
        blocks=[Block(kind="p", spans=[Span(lang="ja", text="猫が寝ている。犬が走る。")])],
        vocab=[],
        grammar=[],
        source="test",
        language_pair="en-ja",
        base_lang="en",
        target_lang="ja",
    )
    assert ja_art.context_for("犬") == "犬が走る。"
    assert ja_art.context_for("猫") == "猫が寝ている。"

    ko_art = Article(
        slug="ko",
        title="KO",
        author=None,
        url=None,
        preview=None,
        date=None,
        day=None,
        blocks=[Block(kind="p", spans=[Span(lang="ko", text="오늘은 날씨가 좋다. 내일은 비가 온다.")])],
        vocab=[],
        grammar=[],
        source="test",
        language_pair="en-ko",
        base_lang="en",
        target_lang="ko",
    )
    assert ko_art.context_for("비가") == "내일은 비가 온다."


# --------------------------------------------------------------------------- #
# 5. Slim Deck Projections & Shared Import Snapshot
# --------------------------------------------------------------------------- #


def test_slim_deck_projections_parity_and_zero_list_words_on_hot_paths(
    tmp_path: Path, monkeypatch: Any
) -> None:
    application, client = _make_app_and_client(tmp_path, monkeypatch)
    try:
        now = datetime.now(UTC)
        w1 = application.store.add_word(term="anales", lemma="anales", gloss="annals")
        w2 = application.store.add_word(term="estrellas", lemma="estrella", gloss="stars")
        w3 = application.store.add_word(term="planetas", lemma="planeta", gloss="planets")
        with application.store.write() as conn:
            conn.execute(
                "UPDATE cards SET state='review', interval_days=30.0, reps=6, lapses=0, due_at=? WHERE word_id=?",
                ((now + timedelta(days=5)).isoformat(), w1["id"]),
            )
            conn.execute(
                "UPDATE cards SET state='review', interval_days=4.0, reps=2, lapses=2, due_at=? WHERE word_id=?",
                ((now - timedelta(hours=1)).isoformat(), w2["id"]),
            )
            conn.execute(
                "UPDATE cards SET state='learning', interval_days=0.0, reps=1, lapses=0, due_at=? WHERE word_id=?",
                ((now + timedelta(hours=1)).isoformat(), w3["id"]),
            )

        # Verify exact projection parity against list_words(include_preview=False).
        full = application.store.list_words(limit=2000, include_preview=False)
        terms = application.store.list_deck_terms(limit=2000)
        stages = application.store.list_deck_stages(limit=2000)
        assert terms == [{"term": r["term"], "lemma": r["lemma"]} for r in full]
        assert stages == [
            {
                "term": r["term"],
                "lemma": r["lemma"],
                "stage": r["stage"],
                "reps": r["reps"],
                "lapses": r["lapses"],
                "due_at": r["due_at"],
            }
            for r in full
        ]

        # Spy on list_words and list_deck_stages across all hot paths.
        list_words_calls = 0
        orig_list_words = application.store.list_words

        def spy_list_words(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            nonlocal list_words_calls
            list_words_calls += 1
            return orig_list_words(*args, **kwargs)

        stage_calls = 0
        orig_list_stages = application.store.list_deck_stages

        def spy_list_stages(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            nonlocal stage_calls
            stage_calls += 1
            return orig_list_stages(*args, **kwargs)

        monkeypatch.setattr(application.store, "list_words", spy_list_words)
        monkeypatch.setattr(application.store, "list_deck_stages", spy_list_stages)

        # 1. GET /api/library
        r_lib = client.get("/api/library")
        assert r_lib.status_code == 200
        assert list_words_calls == 0

        # 2. GET /api/article/{slug}
        r_art = client.get("/api/article/la-galaxia")
        assert r_art.status_code == 200
        assert "anales" in r_art.json()["known"]
        assert list_words_calls == 0
        assert stage_calls == 1

        # 3. Direct App.article_deck_view() (cold after invalidation)
        application.deck_view_cache.invalidate()
        known, known_stages = application.article_deck_view("en-es")
        assert "anales" in known
        assert known_stages["lemmas"]["anales"] == "mature"
        assert list_words_calls == 0
        assert stage_calls == 2

        # 4. Standalone ImportService.already_taught() and deck_weave_signals()
        taught = application.import_service.already_taught(pair_id="en-es")
        assert "anales" in taught["taught"]
        mature, review = application.import_service.deck_weave_signals(pair_id="en-es", now=now)
        assert "anales" in mature
        assert "estrella" in review
        assert list_words_calls == 0
        assert stage_calls == 3

        # 5. ImportService.start_import() runs ONE list_deck_stages() snapshot and 0 list_words().
        captured_work: list[Any] = []

        class CaptureJobs:
            def submit(self, **kwargs: Any) -> Any:
                captured_work.append(kwargs["work"])
                return type("Job", (), {"id": "j1", "status": "queued"})()

        from app.services import imports as imports_service_module

        monkeypatch.setattr(
            imports_service_module,
            "import_article",
            lambda **kwargs: {"slug": "ok", "mature": kwargs["mature_words"], "review": kwargs["review_words"]},
        )
        svc = imports_service_module.ImportService(
            settings=application.settings,
            store=application.store,
            library=application.library,
            jobs=CaptureJobs(),  # type: ignore[arg-type]
            weave_cache=application.weave_cache,
            get_active_pair=lambda: application.active_pair,
            get_weave_tutor=lambda: object(),  # type: ignore[arg-type]
        )
        stage_calls = 0
        svc.start_import(None, "Pasted", text="Hello world")
        res = captured_work[0](lambda *_a, **_kw: None)
        assert "anales" in res["mature"]
        assert "estrella" in res["review"]
        assert stage_calls == 1
        assert list_words_calls == 0
    finally:
        application.jobs.stop()
        application.store.close()

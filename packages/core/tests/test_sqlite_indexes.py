"""Tests for composite SQLite indexes, v5 startup upgrade, and EXPLAIN QUERY PLAN access paths."""

from __future__ import annotations

import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.storage.schema import SCHEMA, SCHEMA_VERSION, migrate
from app.store import Store

COMPOSITE_INDEXES = {
    "idx_events_pair_at",
    "idx_reviews_card_id",
    "idx_lookups_pair_lemma",
}

LEGACY_INDEXES = {
    "idx_cards_due",
    "idx_events_at",
    "idx_reviews_at",
    "idx_lookups_lemma",
    "idx_lookups_pair_at",
    "idx_words_pair_created",
    "idx_article_progress_pair_completed",
    "idx_jobs_created",
}


def _index_names(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
    }


def _query_plan_lines(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[str]:
    return [
        str(row[3])
        for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
    ]


def _seed_multi_pair_data(store: Store) -> dict[str, int]:
    """Populate realistic multi-pair data across words, cards, reviews, events, and lookups."""
    now = datetime.now(UTC)
    with store.db.write() as conn:
        first_word_id = 0
        first_card_id = 0
        card_ids: list[int] = []
        for i in range(60):
            pair = "en-es" if i < 30 else "en-fr"
            created = (now - timedelta(days=i % 30)).isoformat(timespec="seconds")
            cur = conn.execute(
                "INSERT INTO words (lemma, term, gloss, created_at, language_pair) VALUES (?, ?, ?, ?, ?)",
                (f"palabra{i}", f"palabra{i}", f"gloss{i}", created, pair),
            )
            wid = int(cur.lastrowid)
            ccur = conn.execute(
                "INSERT INTO cards (word_id, kind, state, reps, interval_days, due_at) "
                "VALUES (?, 'recall', 'review', 2, 5.0, ?)",
                (wid, created),
            )
            cid = int(ccur.lastrowid)
            if i == 0:
                first_word_id = wid
                first_card_id = cid
            card_ids.append(cid)

        event_rows = []
        for i in range(400):
            pair = "en-es" if i % 2 == 0 else "en-fr"
            at = (now - timedelta(days=i % 45, seconds=i)).isoformat(timespec="seconds")
            kind = "review" if i % 2 == 0 else "read"
            event_rows.append((at, kind, None, 1.0, pair))
        conn.executemany(
            "INSERT INTO events (at, kind, slug, amount, language_pair) VALUES (?, ?, ?, ?, ?)",
            event_rows,
        )

        review_rows = []
        for i in range(400):
            cid = card_ids[i % len(card_ids)]
            at = (now - timedelta(days=i % 30, seconds=i)).isoformat(timespec="seconds")
            review_rows.append((cid, "good", at, 800, None))
        conn.executemany(
            "INSERT INTO reviews (card_id, rating, reviewed_at, elapsed_ms, prev_state) "
            "VALUES (?, ?, ?, ?, ?)",
            review_rows,
        )

        lookup_rows = []
        for i in range(400):
            pair = "en-es" if i % 2 == 0 else "en-fr"
            lemma = f"buscar{i % 40}"
            at = (now - timedelta(days=i % 20, seconds=i)).isoformat(timespec="seconds")
            lookup_rows.append((lemma, lemma, f"meaning {i % 40}", None, None, at, pair))
        conn.executemany(
            "INSERT INTO lookups (term, lemma, gloss, article_slug, context, at, language_pair) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            lookup_rows,
        )

    return {"word_id": first_word_id, "card_id": first_card_id}


def test_preexisting_v5_database_receives_composite_indexes_without_backup_or_version_bump(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "existing-v5.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA)
        for index_name in COMPOSITE_INDEXES:
            conn.execute(f"DROP INDEX IF EXISTS {index_name}")
        conn.execute(
            "INSERT INTO events (at, kind, slug, amount, language_pair) "
            "VALUES ('2026-01-10T10:00:00+00:00', 'read', 'demo', 10, 'en-es')"
        )
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
        before_indexes = _index_names(conn)
        assert COMPOSITE_INDEXES.isdisjoint(before_indexes)
    finally:
        conn.close()

    store = Store(db_path)
    try:
        assert int(store.conn.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION
        after_indexes = _index_names(store.conn)
        assert COMPOSITE_INDEXES.issubset(after_indexes)
        assert LEGACY_INDEXES.issubset(after_indexes)
        assert not (tmp_path / "backups").exists()
        assert store.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
    finally:
        store.close()

    # Re-opening an already upgraded v5 database must be an idempotent no-op.
    reopened = Store(db_path)
    try:
        assert int(reopened.conn.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION
        assert COMPOSITE_INDEXES.issubset(_index_names(reopened.conn))
        assert not (tmp_path / "backups").exists()
        assert reopened.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
    finally:
        reopened.close()


def test_newer_schema_version_still_raises_on_migrate(tmp_path: Path) -> None:
    db_path = tmp_path / "future.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
        conn.commit()
        with pytest.raises(RuntimeError, match="newer than supported version"):
            migrate(conn, db_path)
        assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION + 1
    finally:
        conn.close()


def test_explain_query_plans_use_composite_indexes(tmp_path: Path) -> None:
    store = Store(tmp_path / "plans.db")
    try:
        ids = _seed_multi_pair_data(store)
        conn = store.conn
        since = (datetime.now(UTC) - timedelta(days=29)).date().isoformat()

        # 1. ReadingRepo.streak()
        streak_plan = _query_plan_lines(
            conn,
            "SELECT DISTINCT substr(at, 1, 10) FROM events WHERE language_pair = ?",
            ("en-es",),
        )
        streak_text = "\n".join(streak_plan)
        assert "SEARCH events" in streak_text
        assert ("idx_events_pair_day" in streak_text or "idx_events_pair_at" in streak_text)
        assert "SCAN events" not in streak_text

        # 2. ReadingRepo.activity()
        activity_plan = _query_plan_lines(
            conn,
            "SELECT at, kind, amount FROM events WHERE at >= ? AND language_pair = ?",
            (since, "en-es"),
        )
        activity_text = "\n".join(activity_plan)
        assert "SEARCH events" in activity_text
        assert "idx_events_pair_at" in activity_text
        assert "SCAN events" not in activity_text

        # 3. ReadingRepo.stats() total_reviews
        total_reviews_plan = _query_plan_lines(
            conn,
            """SELECT COUNT(*)
                 FROM reviews r
                 JOIN cards c ON c.id = r.card_id
                 JOIN words w ON w.id = c.word_id
                WHERE w.language_pair = ?""",
            ("en-es",),
        )
        total_reviews_text = "\n".join(total_reviews_plan)
        assert "SEARCH r" in total_reviews_text
        assert "idx_reviews_card_id" in total_reviews_text
        assert "SCAN reviews" not in total_reviews_text
        assert "SCAN r" not in total_reviews_text

        # 4. ReadingRepo.frequent_lookups()
        frequent_plan = _query_plan_lines(
            conn,
            """SELECT l.lemma, COUNT(*) AS times,
                      MAX(l.term) AS term, MAX(l.gloss) AS gloss,
                      MAX(l.context) AS context, MAX(l.article_slug) AS article_slug
                 FROM lookups l
                 LEFT JOIN words w ON w.lemma = l.lemma AND w.language_pair = l.language_pair
                WHERE w.id IS NULL AND l.language_pair = ?
                GROUP BY l.lemma
               HAVING times >= ?
                ORDER BY times DESC, term ASC
                LIMIT ?""",
            ("en-es", 2, 12),
        )
        frequent_text = "\n".join(frequent_plan)
        assert "SEARCH l" in frequent_text
        assert "idx_lookups_pair_lemma" in frequent_text
        assert "USE TEMP B-TREE FOR GROUP BY" not in frequent_text

        # 5. ReadingRepo.lookup_count()
        lookup_count_plan = _query_plan_lines(
            conn,
            "SELECT COUNT(*) FROM lookups WHERE language_pair = ? AND lemma = ?",
            ("en-es", "buscar0"),
        )
        lookup_count_text = "\n".join(lookup_count_plan)
        assert "SEARCH lookups" in lookup_count_text
        assert "idx_lookups_pair_lemma" in lookup_count_text

        # 6. VocabularyRepo.undo_review() MAX(id) lookup
        undo_plan = _query_plan_lines(
            conn,
            "SELECT MAX(id) FROM reviews WHERE card_id = ?",
            (ids["card_id"],),
        )
        undo_text = "\n".join(undo_plan)
        assert "SEARCH reviews" in undo_text
        assert "idx_reviews_card_id" in undo_text
        assert "SCAN reviews" not in undo_text

        # 7. DELETE FROM reviews WHERE card_id = ? (and ON DELETE CASCADE path)
        delete_plan = _query_plan_lines(
            conn,
            "DELETE FROM reviews WHERE card_id = ?",
            (ids["card_id"],),
        )
        delete_text = "\n".join(delete_plan)
        assert "SEARCH reviews" in delete_text
        assert "idx_reviews_card_id" in delete_text
        assert "SCAN reviews" not in delete_text

        # Behavioral sanity check on the repo methods themselves.
        stats = store.stats(language_pair="en-es")
        assert stats["reviews_total"] > 0
        assert stats["streak"]["longest"] >= 1
        assert len(stats["activity"]) == 30
        assert store.lookup_count("buscar0", language_pair="en-es") > 0
        assert len(store.frequent_lookups(minimum=2, limit=8, language_pair="en-es")) > 0

        review = store.review_card(ids["card_id"], "good")
        undone = store.undo_review(review["review_id"])
        assert undone is not None
        assert store.delete_word(ids["word_id"]) is True
    finally:
        store.close()


V6_PERF_INDEXES = {
    "idx_cards_pair_due_active",
    "idx_cards_pair_new",
    "idx_cards_pair_stage",
    "idx_reviews_pair_at",
    "idx_events_pair_day",
    "idx_lookup_stats_pair_times",
}


def test_preexisting_v6_database_migrates_pair_columns_and_lookup_stats_idempotently(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "legacy-v6.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE words (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lemma TEXT NOT NULL,
                term TEXT NOT NULL,
                gloss TEXT,
                pos TEXT,
                note TEXT,
                reading TEXT,
                hanja TEXT,
                ipa TEXT,
                pronunciation_note TEXT,
                article_slug TEXT,
                context TEXT,
                context_runs TEXT,
                created_at TEXT NOT NULL,
                language_pair TEXT NOT NULL DEFAULT 'en-es',
                search_text TEXT,
                UNIQUE (language_pair, lemma)
            );
            CREATE TABLE cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                word_id INTEGER NOT NULL REFERENCES words(id) ON DELETE CASCADE,
                kind TEXT NOT NULL DEFAULT 'recall',
                stability REAL NOT NULL DEFAULT 0.0,
                difficulty REAL NOT NULL DEFAULT 0.0,
                state TEXT NOT NULL DEFAULT 'new',
                interval_days REAL NOT NULL DEFAULT 0.0,
                reps INTEGER NOT NULL DEFAULT 0,
                lapses INTEGER NOT NULL DEFAULT 0,
                last_review TEXT,
                due_at TEXT NOT NULL,
                UNIQUE (word_id, kind)
            );
            CREATE TABLE reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                card_id INTEGER NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
                rating TEXT NOT NULL,
                reviewed_at TEXT NOT NULL,
                elapsed_ms INTEGER DEFAULT 0,
                prev_state TEXT
            );
            CREATE TABLE article_progress (
                language_pair TEXT NOT NULL DEFAULT 'en-es',
                slug TEXT NOT NULL,
                position REAL NOT NULL DEFAULT 0,
                completed_at TEXT,
                last_opened_at TEXT,
                seconds_spent INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (language_pair, slug)
            );
            CREATE TABLE events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                at TEXT NOT NULL,
                kind TEXT NOT NULL,
                slug TEXT,
                amount REAL NOT NULL DEFAULT 0,
                language_pair TEXT NOT NULL DEFAULT 'en-es'
            );
            CREATE TABLE cache (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE lookups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                term TEXT NOT NULL,
                lemma TEXT,
                gloss TEXT,
                article_slug TEXT,
                context TEXT,
                at TEXT NOT NULL,
                language_pair TEXT NOT NULL DEFAULT 'en-es'
            );
            CREATE TABLE jobs (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                status TEXT NOT NULL,
                step TEXT NOT NULL DEFAULT '',
                done INTEGER NOT NULL DEFAULT 0,
                total INTEGER NOT NULL DEFAULT 0,
                detail TEXT NOT NULL DEFAULT '',
                error TEXT,
                result TEXT,
                created_at TEXT NOT NULL,
                finished_at TEXT,
                language_pair TEXT NOT NULL DEFAULT 'en-es',
                meta TEXT
            );
            INSERT INTO words (id, lemma, term, gloss, created_at, language_pair)
            VALUES (1, 'hola', 'hola', 'hello', '2026-01-01T00:00:00+00:00', 'en-es'),
                   (2, 'salut', 'salut', 'hi', '2026-01-01T00:00:00+00:00', 'en-fr');
            INSERT INTO cards (id, word_id, state, reps, interval_days, due_at)
            VALUES (10, 1, 'review', 2, 5.0, '2026-01-02T00:00:00+00:00'),
                   (20, 2, 'review', 1, 2.0, '2026-01-02T00:00:00+00:00');
            INSERT INTO reviews (card_id, rating, reviewed_at, elapsed_ms)
            VALUES (10, 'good', '2026-01-01T12:00:00+00:00', 500),
                   (20, 'good', '2026-01-01T13:00:00+00:00', 600);
            INSERT INTO lookups (term, lemma, gloss, article_slug, context, at, language_pair)
            VALUES ('agua', 'agua', NULL, 'art-1', NULL, '2026-01-01T10:00:00+00:00', 'en-es'),
                   ('agua', 'agua', 'water', NULL, 'el agua', '2026-01-01T11:00:00+00:00', 'en-es'),
                   ('eau', 'eau', 'water', 'art-2', 'de l eau', '2026-01-01T11:00:00+00:00', 'en-fr');
            PRAGMA user_version = 6;
            """
        )
        conn.commit()
    finally:
        conn.close()

    store = Store(db_path)
    try:
        assert int(store.conn.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION == 6
        assert not (tmp_path / "backups").exists()
        assert V6_PERF_INDEXES.issubset(_index_names(store.conn))

        card_pairs = dict(store.conn.execute("SELECT id, language_pair FROM cards").fetchall())
        assert card_pairs == {10: "en-es", 20: "en-fr"}
        review_pairs = dict(store.conn.execute("SELECT card_id, language_pair FROM reviews").fetchall())
        assert review_pairs == {10: "en-es", 20: "en-fr"}

        assert store.lookup_count("agua", language_pair="en-es") == 2
        assert store.lookup_count("eau", language_pair="en-fr") == 1
        es_freq = store.frequent_lookups(minimum=2, language_pair="en-es")
        assert len(es_freq) == 1
        assert es_freq[0]["lemma"] == "agua"
        assert es_freq[0]["gloss"] == "water"
        assert es_freq[0]["context"] == "el agua"
        assert es_freq[0]["article_slug"] == "art-1"
    finally:
        store.close()

    # Re-opening must be idempotent with no duplicate backfill or backup churn.
    reopened = Store(db_path)
    try:
        assert reopened.lookup_count("agua", language_pair="en-es") == 2
        assert reopened.stats(language_pair="en-es")["reviews_total"] == 1
        assert reopened.stats(language_pair="en-fr")["reviews_total"] == 1
        assert not (tmp_path / "backups").exists()
    finally:
        reopened.close()


def test_explain_query_plans_for_v6_perf_queries(tmp_path: Path) -> None:
    store = Store(tmp_path / "v6-plans.db")
    try:
        _seed_multi_pair_data(store)
        store.conn.execute("ANALYZE")
        conn = store.conn
        now = datetime.now(UTC)
        today_start = now.date().isoformat()
        tomorrow_start = (now.date() + timedelta(days=1)).isoformat()
        stamp = now.isoformat(timespec="seconds")

        def assert_indexed(name: str, sql: str, params: tuple, expected_index: str) -> None:
            plan_lines = _query_plan_lines(conn, sql, params)
            plan = "\n".join(plan_lines)
            assert expected_index in plan, f"{name} expected {expected_index} in:\n{plan}"
            assert "USE TEMP B-TREE" not in plan, f"{name} used temp B-tree:\n{plan}"
            for line in plan_lines:
                if line.startswith("SCAN "):
                    assert line == "SCAN distinct_days", f"{name} performed table scan:\n{plan}"

        assert_indexed(
            "reviews_today",
            "SELECT COUNT(*) FROM reviews WHERE language_pair = ? AND reviewed_at >= ? AND reviewed_at < ?",
            ("en-es", today_start, tomorrow_start),
            "idx_reviews_pair_at",
        )
        assert_indexed(
            "total_reviews",
            "SELECT COUNT(*) FROM reviews WHERE language_pair = ?",
            ("en-es",),
            "idx_reviews_pair_at",
        )
        assert_indexed(
            "due_cards",
            """SELECT c.id, w.term FROM cards c JOIN words w ON w.id = c.word_id
                WHERE c.due_at IS NOT NULL AND c.due_at <= ?
                  AND NOT (c.reps = 0 AND c.lapses = 0) AND c.language_pair = ?
                ORDER BY c.due_at ASC LIMIT ?""",
            (stamp, "en-es", 40),
            "idx_cards_pair_due_active",
        )
        assert_indexed(
            "due_count",
            """SELECT COUNT(*) FROM cards
                WHERE language_pair = ? AND due_at IS NOT NULL AND due_at <= ?
                  AND NOT (reps = 0 AND lapses = 0)""",
            ("en-es", stamp),
            "idx_cards_pair_due_active",
        )
        assert_indexed(
            "new_ready_count",
            "SELECT COUNT(*) FROM cards WHERE language_pair = ? AND reps = 0 AND lapses = 0",
            ("en-es",),
            "idx_cards_pair_new",
        )
        assert_indexed(
            "streak",
            """WITH RECURSIVE distinct_days(day) AS (
                   SELECT MAX(substr(at, 1, 10)) FROM events WHERE language_pair = ?
                   UNION ALL
                   SELECT (
                       SELECT MAX(substr(at, 1, 10)) FROM events
                        WHERE language_pair = ? AND substr(at, 1, 10) < distinct_days.day
                   )
                     FROM distinct_days WHERE distinct_days.day IS NOT NULL
               )
               SELECT day FROM distinct_days WHERE day IS NOT NULL""",
            ("en-es", "en-es"),
            "idx_events_pair_day",
        )
        assert_indexed(
            "frequent_lookups",
            """SELECT ls.lemma, ls.times, ls.term, ls.gloss, ls.context, ls.article_slug
                 FROM lookup_stats ls
                WHERE ls.language_pair = ? AND ls.times >= ?
                  AND NOT EXISTS (
                      SELECT 1 FROM words w
                       WHERE w.language_pair = ls.language_pair AND w.lemma = ls.lemma
                  )
                ORDER BY ls.times DESC, ls.term ASC LIMIT ?""",
            ("en-es", 2, 12),
            "idx_lookup_stats_pair_times",
        )
        assert_indexed(
            "lookup_count",
            "SELECT times FROM lookup_stats WHERE language_pair = ? AND lemma = ?",
            ("en-es", "buscar0"),
            "sqlite_autoindex_lookup_stats_1",
        )
    finally:
        store.close()


def test_v6_query_behavioral_parity_triggers_and_reset(tmp_path: Path) -> None:
    store = Store(tmp_path / "parity.db")
    try:
        # Direct SQL inserts without language_pair fire compatibility triggers.
        with store.write() as conn:
            cur = conn.execute(
                "INSERT INTO words (lemma, term, gloss, created_at, language_pair) "
                "VALUES ('chat', 'chat', 'cat', '2026-01-01T00:00:00+00:00', 'en-fr')"
            )
            wid = int(cur.lastrowid)
            ccur = conn.execute(
                "INSERT INTO cards (word_id, due_at) VALUES (?, '2026-01-01T00:00:00+00:00')",
                (wid,),
            )
            cid = int(ccur.lastrowid)
            conn.execute(
                "INSERT INTO reviews (card_id, rating, reviewed_at) VALUES (?, 'good', '2026-01-01T10:00:00+00:00')",
                (cid,),
            )
        assert store.conn.execute("SELECT language_pair FROM cards WHERE id = ?", (cid,)).fetchone()[0] == "en-fr"
        assert store.conn.execute("SELECT language_pair FROM reviews WHERE card_id = ?", (cid,)).fetchone()[0] == "en-fr"

        # NULL-safe lookup_stats trigger + tie-breaking (times DESC, term ASC) + skip + language_pair=None.
        store.log_lookup(term="zeta", lemma="zeta", gloss=None, article_slug="a1", language_pair="en-es")
        store.log_lookup(term="zeta", lemma="zeta", gloss="z-gloss", context="ctx", language_pair="en-es")
        store.log_lookup(term="alfa", lemma="alfa", gloss="a-gloss", language_pair="en-es")
        store.log_lookup(term="alfa", lemma="alfa", gloss=None, language_pair="en-es")
        store.log_lookup(term="alfa", lemma="alfa", gloss="a-fr", language_pair="en-fr")

        es_rows = store.frequent_lookups(minimum=2, language_pair="en-es")
        assert [r["lemma"] for r in es_rows] == ["alfa", "zeta"]
        assert es_rows[0]["gloss"] == "a-gloss"
        assert es_rows[1]["gloss"] == "z-gloss"
        assert es_rows[1]["article_slug"] == "a1"

        skipped = store.frequent_lookups(minimum=2, skip={"alfa"}, language_pair="en-es")
        assert [r["lemma"] for r in skipped] == ["zeta"]

        all_pairs = store.frequent_lookups(minimum=2, language_pair=None)
        assert [r["lemma"] for r in all_pairs] == ["alfa", "zeta"]
        assert all_pairs[0]["times"] == 3

        # reset() clears lookup_stats alongside lookups.
        store.reset(keep_words=False)
        assert store.lookup_count("alfa", language_pair="en-es") == 0
        assert store.frequent_lookups(minimum=1, language_pair=None) == []
    finally:
        store.close()


def test_synchronous_normal_and_batched_commit_counts(tmp_path: Path, monkeypatch) -> None:
    import threading

    from fastapi.testclient import TestClient

    from app.api import create_app
    from app.config import Settings
    from app.runtime import App

    # 1. PRAGMA journal_mode=wal and PRAGMA synchronous=1 (NORMAL) on disk.
    store = Store(tmp_path / "sync.db")
    try:
        journal = str(store.conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        sync_mode = int(store.conn.execute("PRAGMA synchronous").fetchone()[0])
        assert journal == "wal"
        assert sync_mode == 1

        # 2. Store.cache_put_many() with 5 entries executes exactly 1 COMMIT.
        commits: list[str] = []
        store.conn.set_trace_callback(
            lambda sql: commits.append(sql) if sql.strip().upper().startswith("COMMIT") else None
        )
        store.cache_put_many([(f"k{i}", {"v": i}) for i in range(5)])
        store.conn.set_trace_callback(None)
        assert len(commits) == 1
        assert all(store.cache_get(f"k{i}") == {"v": i} for i in range(5))
    finally:
        store.close()

    # 3. POST /api/word/lookup and POST /api/article/{slug}/progress commit batching.
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "demo-article.md").write_text(
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Demo Article\n"
        "- **Author:** Tester\n\n"
        "# Demo Article\n\n"
        "El perro **corre** (*runs*) rápido.\n",
        encoding="utf-8",
    )
    application = App(Settings(corpus_dir=corpus, data_dir=tmp_path / "data"))
    application.library.refresh()
    client = TestClient(create_app(application))
    try:
        in_tx_during_gloss: list[bool] = []
        gloss_entered = threading.Event()
        allow_gloss = threading.Event()
        allow_gloss.set()

        class _FakeTutor:
            pair = application.active_pair

            def gloss_word(self, *, word: str, sentence: str, article_title: str = "") -> dict:
                in_tx_during_gloss.append(application.store.conn.in_transaction)
                gloss_entered.set()
                assert allow_gloss.wait(timeout=5)
                return {"lemma": "relampaguear", "gloss": "to flash", "pos": "verb"}

        application.tutor = _FakeTutor()  # type: ignore[assignment]

        # Trace COMMITs on the SQLite connection used by requests.
        commit_count = 0

        orig_connect = application.store.db._connect

        def traced_connect() -> sqlite3.Connection:
            c = orig_connect()

            def _trace(sql: str) -> None:
                nonlocal commit_count
                if sql.strip().upper().startswith("COMMIT"):
                    commit_count += 1

            c.set_trace_callback(_trace)
            return c

        # Force fresh connections through traced_connect.
        application.store.close()
        monkeypatch.setattr(application.store.db, "_connect", traced_connect)

        commit_count = 0
        resp = client.post(
            "/api/word/lookup",
            json={"term": "relampagueando", "sentence": "Estaba relampagueando.", "slug": "demo-article"},
            headers={"X-Diglota-Request": "1"},
        )
        assert resp.status_code == 200
        assert in_tx_during_gloss == [False], "DB transaction must not be open during tutor.gloss_word()"
        assert commit_count == 1, f"expected 1 COMMIT for tutor lookup + log_lookup, got {commit_count}"
        assert application.store.lookup_count("relampaguear") == 1

        # Cache hit still logs lookup.
        resp_hit = client.post(
            "/api/word/lookup",
            json={"term": "relampagueando", "sentence": "Estaba relampagueando.", "slug": "demo-article"},
            headers={"X-Diglota-Request": "1"},
        )
        assert resp_hit.status_code == 200
        assert resp_hit.json()["instant"] is True
        assert application.store.lookup_count("relampaguear") == 2

        # Single-flight follower also logs its lookup.
        gloss_entered.clear()
        allow_gloss.clear()
        follower_responses: list[int] = []

        def call_lookup(term: str) -> None:
            r = client.post(
                "/api/word/lookup",
                json={"term": term, "sentence": "Test", "slug": "demo-article"},
                headers={"X-Diglota-Request": "1"},
            )
            follower_responses.append(r.status_code)

        t1 = threading.Thread(target=call_lookup, args=("centelleando",))
        t2 = threading.Thread(target=call_lookup, args=("Centelleando!",))
        t1.start()
        assert gloss_entered.wait(timeout=5)
        t2.start()
        threading.Event().wait(0.05)
        allow_gloss.set()
        t1.join(timeout=5)
        t2.join(timeout=5)
        assert follower_responses == [200, 200]
        assert application.store.lookup_count("relampaguear") == 4

        # Progress save with seconds > 0 and completed=True executes exactly 1 COMMIT.
        commit_count = 0
        prog_resp = client.post(
            "/api/article/demo-article/progress",
            json={"position": 0.75, "seconds": 30, "completed": True},
            headers={"X-Diglota-Request": "1"},
        )
        assert prog_resp.status_code == 200
        assert commit_count == 1, f"expected 1 COMMIT for progress + event, got {commit_count}"

        # Rollback atomicity: if log_event fails inside progress write, article_progress rolls back too.
        def failing_log_event(*args, **kwargs):
            raise RuntimeError("disk full")

        monkeypatch.setattr(application.store, "log_event", failing_log_event)
        before_events = application.store.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        with pytest.raises(RuntimeError, match="disk full"):
            client.post(
                "/api/article/demo-article/progress",
                json={"position": 0.99, "seconds": 45, "completed": False},
                headers={"X-Diglota-Request": "1"},
            )
        after_prog = application.store.progress_for("demo-article")
        after_events = application.store.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        assert after_prog["position"] == pytest.approx(0.75)
        assert after_prog["seconds_spent"] == 30
        assert after_events == before_events
    finally:
        application.jobs.stop()
        application.store.close()


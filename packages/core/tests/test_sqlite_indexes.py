"""Tests for composite SQLite indexes, v5 startup upgrade, and EXPLAIN QUERY PLAN access paths."""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.storage.schema import SCHEMA, SCHEMA_VERSION, migrate  # noqa: E402
from app.store import Store  # noqa: E402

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
    now = datetime.now(timezone.utc)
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
        since = (datetime.now(timezone.utc) - timedelta(days=29)).date().isoformat()

        # 1. ReadingRepo.streak()
        streak_plan = _query_plan_lines(
            conn,
            "SELECT DISTINCT substr(at, 1, 10) FROM events WHERE language_pair = ?",
            ("en-es",),
        )
        streak_text = "\n".join(streak_plan)
        assert "SEARCH events" in streak_text
        assert "idx_events_pair_at" in streak_text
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

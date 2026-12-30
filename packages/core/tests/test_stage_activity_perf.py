"""Query-plan, parity, and migration tests for stage expression indexes and SQL activity aggregation."""

from __future__ import annotations

import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import srs
from app.storage.schema import SCHEMA, SCHEMA_VERSION
from app.storage.vocabulary_queries import (
    _CARDS_STAGE_CASE_SQL,
    _CARDS_STAGE_SORT_ORDER_SQL,
)
from app.store import Store

NEW_PERF_INDEXES = {
    "idx_cards_pair_kind_stage_due",
    "idx_cards_pair_kind_stage_stuck",
    "idx_events_pair_day_kind_amount",
}


def _index_names(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
    }


def _query_plan_lines(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[str]:
    return [
        str(row[3])
        for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
    ]


def _seed_stage_deck(store: Store) -> dict[str, list[int]]:
    """Seed words across all four FSRS stages with deliberate tie-breaker cases."""
    now = datetime.now(UTC)
    same_due = (now + timedelta(days=2)).isoformat(timespec="seconds")
    earlier_due = (now - timedelta(hours=3)).isoformat(timespec="seconds")
    later_due = (now + timedelta(days=10)).isoformat(timespec="seconds")

    stage_word_ids: dict[str, list[int]] = {
        srs.MATURE: [],
        srs.YOUNG: [],
        srs.LEARNING: [],
        srs.NEW: [],
    }

    specs: list[tuple[str, str, float, int, int, str, str]] = [
        # (lemma, state, interval_days, reps, lapses, due_at, expected_stage)
        # Mature: tie on due_at, tie on lapses+interval_days
        ("maduro1", srs.STATE_REVIEW, 25.0, 6, 2, same_due, srs.MATURE),
        ("maduro2", srs.STATE_REVIEW, 25.0, 7, 2, same_due, srs.MATURE),
        ("maduro3", srs.STATE_REVIEW, 40.0, 9, 2, earlier_due, srs.MATURE),
        ("maduro4", srs.STATE_REVIEW, 21.0, 4, 0, later_due, srs.MATURE),
        # Young: boundary interval 1.0 and tie-breakers
        ("joven1", srs.STATE_REVIEW, 1.0, 1, 3, same_due, srs.YOUNG),
        ("joven2", srs.STATE_REVIEW, 1.0, 2, 3, same_due, srs.YOUNG),
        ("joven3", srs.STATE_REVIEW, 10.0, 3, 1, earlier_due, srs.YOUNG),
        ("joven4", srs.STATE_REVIEW, 20.9, 5, 3, later_due, srs.YOUNG),
        # Learning: state=learning (reps=0), state=relearning, and reps>=1 with interval<1.0
        ("aprende1", srs.STATE_LEARNING, 0.0, 0, 1, same_due, srs.LEARNING),
        ("aprende2", srs.STATE_RELEARNING, 0.5, 2, 4, earlier_due, srs.LEARNING),
        ("aprende3", srs.STATE_REVIEW, 0.5, 1, 1, same_due, srs.LEARNING),
        ("aprende4", srs.STATE_LEARNING, 0.0, 0, 1, later_due, srs.LEARNING),
        # New: state=new, reps=0, interval<21
        ("nuevo1", srs.STATE_NEW, 0.0, 0, 0, same_due, srs.NEW),
        ("nuevo2", srs.STATE_NEW, 0.0, 0, 0, same_due, srs.NEW),
        ("nuevo3", srs.STATE_NEW, 0.0, 0, 0, earlier_due, srs.NEW),
        ("nuevo4", srs.STATE_NEW, 0.0, 0, 0, later_due, srs.NEW),
    ]

    for lemma, state, interval_days, reps, lapses, due_at, expected_stage in specs:
        w = store.add_word(term=lemma, lemma=lemma, gloss=f"gloss-{lemma}", language_pair="en-es")
        stage_word_ids[expected_stage].append(int(w["id"]))
        with store.write() as conn:
            conn.execute(
                """UPDATE cards
                      SET state = ?, interval_days = ?, reps = ?, lapses = ?, due_at = ?
                    WHERE word_id = ? AND kind = 'recall'""",
                (state, interval_days, reps, lapses, due_at, w["id"]),
            )

    # Add a second language pair to ensure isolation.
    fr_word = store.add_word(term="bonjour", lemma="bonjour", gloss="hello", language_pair="en-fr")
    with store.write() as conn:
        conn.execute(
            """UPDATE cards
                  SET state = ?, interval_days = 30.0, reps = 6, lapses = 5, due_at = ?
                WHERE word_id = ? AND kind = 'recall'""",
            (srs.STATE_REVIEW, earlier_due, fr_word["id"]),
        )
    return stage_word_ids


def test_stage_filtered_due_and_stuck_query_plans_use_expression_indexes(tmp_path: Path) -> None:
    store = Store(tmp_path / "stage-plans.db")
    try:
        _seed_stage_deck(store)
        store.conn.execute("ANALYZE")
        conn = store.conn

        for stage in (srs.MATURE, srs.YOUNG, srs.LEARNING, srs.NEW):
            for sort_key, expected_index in (
                ("due", "idx_cards_pair_kind_stage_due"),
                ("stuck", "idx_cards_pair_kind_stage_stuck"),
            ):
                order_sql = _CARDS_STAGE_SORT_ORDER_SQL[sort_key]
                sql = f"""
                    SELECT w.*, c.stability, c.difficulty, c.state, c.interval_days,
                           c.reps, c.lapses, c.last_review, c.due_at
                      FROM cards c
                      JOIN words w ON w.id = c.word_id
                     WHERE c.language_pair = ? AND c.kind = 'recall'
                       AND ({_CARDS_STAGE_CASE_SQL}) = ?
                     ORDER BY {order_sql} LIMIT 50 OFFSET 0
                """
                plan_lines = _query_plan_lines(conn, sql, ("en-es", stage))
                plan = "\n".join(plan_lines)
                assert expected_index in plan, f"{sort_key}/{stage} expected {expected_index} in:\n{plan}"
                assert "TEMP B-TREE" not in plan.upper(), f"{sort_key}/{stage} used temp B-tree:\n{plan}"
                assert not any(line.startswith("SCAN ") for line in plan_lines), (
                    f"{sort_key}/{stage} performed table scan:\n{plan}"
                )
    finally:
        store.close()


def test_stage_cards_fast_path_matches_joined_path_and_handles_edge_cases(tmp_path: Path) -> None:
    store = Store(tmp_path / "stage-parity.db")
    try:
        _seed_stage_deck(store)
        queries = store.vocab._queries

        for sort_key in ("due", "stuck"):
            for stage in (srs.MATURE, srs.YOUNG, srs.LEARNING, srs.NEW, "all", None, " Mature "):
                assert queries._can_use_cards_fast_path(
                    language_pair="en-es",
                    sort_key=sort_key,
                    stage=stage,
                    search=None,
                    article_slugs=None,
                ) is True

                for limit, offset in ((50, 0), (2, 0), (2, 1), (2, 2)):
                    fast = queries._list_words_via_cards(
                        language_pair="en-es",
                        sort_key=sort_key,
                        limit=limit,
                        offset=offset,
                        include_preview=False,
                        stage=stage,
                    )
                    joined = queries._list_words_joined(
                        language_pair="en-es",
                        search=None,
                        article_slugs=None,
                        stage=stage,
                        sort_key=sort_key,
                        limit=limit,
                        offset=offset,
                        include_preview=False,
                    )
                    via_public = store.list_words(
                        language_pair="en-es",
                        sort=sort_key,
                        stage=stage,
                        limit=limit,
                        offset=offset,
                        include_preview=False,
                    )
                    assert [r["id"] for r in fast] == [r["id"] for r in joined]
                    assert [r["stage"] for r in fast] == [r["stage"] for r in joined]
                    assert [r["id"] for r in via_public] == [r["id"] for r in joined]
                    if stage and stage.strip().lower() != "all":
                        expected_stage = stage.strip().lower()
                        assert all(r["stage"] == expected_stage for r in via_public)
                        assert len(via_public) > 0

        # Invalid stage returns zero rows via joined fallback.
        assert queries._can_use_cards_fast_path(
            language_pair="en-es",
            sort_key="due",
            stage="invalid_stage",
            search=None,
            article_slugs=None,
        ) is False
        assert store.list_words(language_pair="en-es", sort="due", stage="invalid_stage") == []
        assert store.list_words(language_pair="en-es", sort="stuck", stage="invalid_stage") == []

        # Search combined with stage disables fast path and returns accurate results.
        assert queries._can_use_cards_fast_path(
            language_pair="en-es",
            sort_key="due",
            stage=srs.MATURE,
            search="maduro3",
            article_slugs=None,
        ) is False
        searched = store.list_words(
            language_pair="en-es",
            sort="due",
            stage=srs.MATURE,
            search="maduro3",
            include_preview=False,
        )
        assert [r["lemma"] for r in searched] == ["maduro3"]

        # Orphan word disables fast path and falls back to joined path safely.
        orphan = store.add_word(term="huerfano", lemma="huerfano", gloss="orphan", language_pair="en-es")
        with store.write() as conn:
            conn.execute("DELETE FROM cards WHERE word_id = ?", (orphan["id"],))
        assert queries._can_use_cards_fast_path(
            language_pair="en-es",
            sort_key="due",
            stage=srs.NEW,
            search=None,
            article_slugs=None,
        ) is False
        new_words = store.list_words(
            language_pair="en-es",
            sort="due",
            stage=srs.NEW,
            include_preview=False,
        )
        assert any(r["id"] == orphan["id"] and r["stage"] == srs.NEW for r in new_words)
    finally:
        store.close()


def test_activity_query_plan_uses_covering_index(tmp_path: Path) -> None:
    store = Store(tmp_path / "activity-plan.db")
    try:
        now = datetime.now(UTC)
        with store.write() as conn:
            conn.executemany(
                "INSERT INTO events (at, kind, slug, amount, language_pair) VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        (now - timedelta(days=i % 40, seconds=i)).isoformat(timespec="seconds"),
                        "read" if i % 2 == 0 else "review",
                        None,
                        12.5 if i % 2 == 0 else 1.0,
                        "en-es" if i % 3 != 0 else "en-fr",
                    )
                    for i in range(300)
                ],
            )
        store.conn.execute("ANALYZE")
        since = (now - timedelta(days=29)).date().isoformat()
        plan_lines = _query_plan_lines(
            store.conn,
            """SELECT substr(at, 1, 10) AS day,
                      SUM(CASE WHEN kind = 'read' THEN 1 ELSE 0 END) AS reads,
                      SUM(CASE WHEN kind = 'review' THEN 1 ELSE 0 END) AS reviews,
                      COALESCE(SUM(CASE WHEN kind = 'read' THEN amount ELSE 0.0 END), 0.0) AS words_read,
                      COUNT(*) AS events
                 FROM events
                WHERE language_pair = ? AND substr(at, 1, 10) >= ?
                GROUP BY substr(at, 1, 10)""",
            ("en-es", since),
        )
        plan = "\n".join(plan_lines)
        assert "COVERING INDEX idx_events_pair_day_kind_amount" in plan, plan
        assert "TEMP B-TREE" not in plan.upper(), plan
        assert not any(line.startswith("SCAN ") for line in plan_lines), plan
    finally:
        store.close()


def test_activity_aggregation_parity_across_kinds_windows_pairs_and_undo(tmp_path: Path) -> None:
    store = Store(tmp_path / "activity-parity.db")
    try:
        today = datetime.now(UTC).date()
        day_0 = today.isoformat()
        day_2 = (today - timedelta(days=2)).isoformat()
        day_6 = (today - timedelta(days=6)).isoformat()
        day_old = (today - timedelta(days=10)).isoformat()

        with store.write() as conn:
            conn.executemany(
                "INSERT INTO events (at, kind, slug, amount, language_pair) VALUES (?, ?, ?, ?, ?)",
                [
                    # Today (en-es): 2 reads (15.5 + 4.5 = 20.0), 1 review, 1 other kind
                    (f"{day_0}T08:00:00+00:00", "read", "a1", 15.5, "en-es"),
                    (f"{day_0}T09:30:00+00:00", "read", "a2", 4.5, "en-es"),
                    (f"{day_0}T10:00:00+00:00", "review", None, 1.0, "en-es"),
                    (f"{day_0}T11:00:00+00:00", "complete", "a1", 99.0, "en-es"),
                    # 2 days ago (en-es): 1 read, 0 reviews
                    (f"{day_2}T14:00:00+00:00", "read", "a1", 10.0, "en-es"),
                    # Exact boundary (6 days ago for days=7): 1 review
                    (f"{day_6}T00:00:00+00:00", "review", None, 1.0, "en-es"),
                    # Outside days=7 window: should be ignored for days=7, included for days=15
                    (f"{day_old}T12:00:00+00:00", "read", "old", 50.0, "en-es"),
                    # Different language pair: must not leak into en-es
                    (f"{day_0}T12:00:00+00:00", "read", "fr1", 100.0, "en-fr"),
                    (f"{day_0}T12:05:00+00:00", "review", None, 1.0, "en-fr"),
                ],
            )

        act_7 = store.activity(days=7, language_pair="en-es")
        assert len(act_7) == 7
        assert [row["day"] for row in act_7] == [
            (today - timedelta(days=6 - i)).isoformat() for i in range(7)
        ]

        by_day = {row["day"]: row for row in act_7}
        assert by_day[day_0] == {
            "day": day_0,
            "reads": 2,
            "reviews": 1,
            "words_read": pytest.approx(20.0),
            "events": 4,
        }
        assert isinstance(by_day[day_0]["words_read"], float)
        assert by_day[day_2] == {
            "day": day_2,
            "reads": 1,
            "reviews": 0,
            "words_read": pytest.approx(10.0),
            "events": 1,
        }
        assert by_day[day_6] == {
            "day": day_6,
            "reads": 0,
            "reviews": 1,
            "words_read": 0.0,
            "events": 1,
        }
        # Empty day has zero defaults.
        empty_day = (today - timedelta(days=1)).isoformat()
        assert by_day[empty_day] == {
            "day": empty_day,
            "reads": 0,
            "reviews": 0,
            "words_read": 0.0,
            "events": 0,
        }

        # Larger window includes day_old.
        act_15 = store.activity(days=15, language_pair="en-es")
        assert len(act_15) == 15
        assert {r["day"]: r for r in act_15}[day_old]["words_read"] == pytest.approx(50.0)

        # Other language pair isolated.
        fr_today = store.activity(days=1, language_pair="en-fr")[0]
        assert fr_today == {
            "day": day_0,
            "reads": 1,
            "reviews": 1,
            "words_read": pytest.approx(100.0),
            "events": 2,
        }

        # Review + undo_review immediately reflects in activity.
        store.add_word(term="casa", lemma="casa", gloss="house", language_pair="en-es")
        due_card = store.due_cards(language_pair="en-es")[0]
        rev = store.review_card(due_card["card_id"], "good")
        after_rev = store.activity(days=1, language_pair="en-es")[0]
        assert after_rev["reviews"] == 2
        assert after_rev["events"] == 5

        undone = store.undo_review(rev["review_id"])
        assert undone is not None
        after_undo = store.activity(days=1, language_pair="en-es")[0]
        assert after_undo["reviews"] == 1
        assert after_undo["events"] == 4
    finally:
        store.close()


def test_preexisting_v6_database_receives_stage_and_activity_indexes_idempotently(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "existing-v6.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA)
        for index_name in NEW_PERF_INDEXES:
            conn.execute(f"DROP INDEX IF EXISTS {index_name}")
        conn.execute(
            "INSERT INTO words (lemma, term, gloss, created_at, language_pair) "
            "VALUES ('sol', 'sol', 'sun', '2026-01-01T00:00:00+00:00', 'en-es')"
        )
        conn.execute(
            "INSERT INTO cards (word_id, kind, state, interval_days, reps, due_at, language_pair) "
            "VALUES (1, 'recall', 'review', 30.0, 5, '2026-01-10T00:00:00+00:00', 'en-es')"
        )
        conn.execute(
            "INSERT INTO events (at, kind, slug, amount, language_pair) "
            "VALUES ('2026-01-01T10:00:00+00:00', 'read', 's1', 25.0, 'en-es')"
        )
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
        assert NEW_PERF_INDEXES.isdisjoint(_index_names(conn))
    finally:
        conn.close()

    store = Store(db_path)
    try:
        assert int(store.conn.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION
        assert not (tmp_path / "backups").exists()
        assert NEW_PERF_INDEXES.issubset(_index_names(store.conn))
        # ANALYZE populated sqlite_stat1 for the newly created indexes.
        stat_indexes = {
            str(row[0])
            for row in store.conn.execute("SELECT idx FROM sqlite_stat1 WHERE idx IS NOT NULL")
        }
        assert NEW_PERF_INDEXES.issubset(stat_indexes)
        assert store.conn.execute("SELECT COUNT(*) FROM words").fetchone()[0] == 1
        assert store.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
    finally:
        store.close()

    # Re-opening is an idempotent no-op.
    reopened = Store(db_path)
    try:
        assert NEW_PERF_INDEXES.issubset(_index_names(reopened.conn))
        assert not (tmp_path / "backups").exists()
        assert reopened.conn.execute("SELECT COUNT(*) FROM words").fetchone()[0] == 1
    finally:
        reopened.close()

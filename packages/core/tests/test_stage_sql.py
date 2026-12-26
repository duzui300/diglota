"""Parity and structural tests for shared FSRS stage SQL builders and VocabularyRepo decomposition."""

from __future__ import annotations

import itertools
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import srs
from app.storage import SCHEMA_VERSION, VocabularyRepo, stage_sql
from app.storage import schema_ddl as schema_ddl_mod
from app.storage import vocabulary_queries as vocab_queries_mod
from app.store import Store

STORAGE_DIR = Path(__file__).resolve().parents[1] / "app" / "storage"

BOUNDARY_INTERVALS = (0.0, 0.99, 1.0, 20.99, 21.0, 100.0)
BOUNDARY_REPS = (0, 1, 5)
ALL_STATES = (
    srs.STATE_NEW,
    srs.STATE_LEARNING,
    srs.STATE_REVIEW,
    srs.STATE_RELEARNING,
)


def _setup_cards_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        """CREATE TABLE cards (
               id INTEGER PRIMARY KEY,
               interval_days REAL NOT NULL,
               reps INTEGER NOT NULL,
               state TEXT NOT NULL
           )"""
    )
    return conn


def test_stage_sql_builders_match_srs_stage_across_all_boundaries() -> None:
    conn = _setup_cards_conn()
    try:
        case_plain = stage_sql.stage_case_sql()
        case_aliased = stage_sql.stage_case_sql(alias="c", coalesce=True)
        is_new_plain = stage_sql.is_new_card_expr()
        is_new_aliased = stage_sql.is_new_card_expr(alias="c")
        sum_cols = stage_sql.stage_sum_columns_sql()
        sum_cols_aliased = stage_sql.stage_sum_columns_sql(alias="c")

        for interval_days, reps, state_name in itertools.product(
            BOUNDARY_INTERVALS, BOUNDARY_REPS, ALL_STATES
        ):
            expected = srs.stage(
                srs.CardState(
                    interval_days=interval_days,
                    reps=reps,
                    state=state_name,
                )
            )
            conn.execute("DELETE FROM cards")
            conn.execute(
                "INSERT INTO cards (id, interval_days, reps, state) VALUES (1, ?, ?, ?)",
                (interval_days, reps, state_name),
            )

            got_plain = conn.execute(f"SELECT {case_plain} FROM cards").fetchone()[0]
            got_aliased = conn.execute(f"SELECT {case_aliased} FROM cards c").fetchone()[0]
            assert got_plain == expected, (interval_days, reps, state_name)
            assert got_aliased == expected, (interval_days, reps, state_name)

            expected_is_new = 1 if expected == srs.NEW else 0
            got_is_new = conn.execute(f"SELECT {is_new_plain} FROM cards").fetchone()[0]
            got_is_new_aliased = conn.execute(f"SELECT {is_new_aliased} FROM cards c").fetchone()[0]
            assert got_is_new == expected_is_new, (interval_days, reps, state_name)
            assert got_is_new_aliased == expected_is_new, (interval_days, reps, state_name)

            expected_tuple = (
                1 if expected == srs.MATURE else 0,
                1 if expected == srs.YOUNG else 0,
                1 if expected == srs.LEARNING else 0,
                1 if expected == srs.NEW else 0,
            )
            got_sums = conn.execute(f"SELECT {sum_cols} FROM cards").fetchone()
            got_sums_aliased = conn.execute(f"SELECT {sum_cols_aliased} FROM cards c").fetchone()
            assert got_sums == expected_tuple, (interval_days, reps, state_name)
            assert got_sums_aliased == expected_tuple, (interval_days, reps, state_name)
    finally:
        conn.close()


def test_stage_case_sql_coalesce_handles_null_left_join_cards() -> None:
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE TABLE words (id INTEGER PRIMARY KEY)")
        conn.execute(
            """CREATE TABLE cards (
                   word_id INTEGER,
                   interval_days REAL,
                   reps INTEGER,
                   state TEXT
               )"""
        )
        conn.execute("INSERT INTO words (id) VALUES (1)")
        got = conn.execute(
            f"""SELECT {stage_sql.stage_case_sql(alias="c", coalesce=True)}
                  FROM words w LEFT JOIN cards c ON c.word_id = w.id"""
        ).fetchone()[0]
        assert got == srs.NEW
    finally:
        conn.close()


def test_due_index_ddl_and_query_plans_preserve_indexes_without_temp_btree(tmp_path: Path) -> None:
    assert SCHEMA_VERSION == 6
    due_idx_ddl = dict(schema_ddl_mod._V6_PERF_INDEXES)["idx_cards_pair_kind_due"]
    assert due_idx_ddl == (
        "CREATE INDEX IF NOT EXISTS idx_cards_pair_kind_due "
        "ON cards (language_pair, kind, "
        "(CASE WHEN interval_days < 21.0 AND reps = 0 AND state NOT IN ('learning', 'relearning') THEN 1 ELSE 0 END) ASC, "
        "due_at ASC, word_id DESC)"
    )

    store = Store(tmp_path / "plans.db")
    try:
        for i in range(4):
            store.add_word(term=f"word{i}", lemma=f"word{i}", gloss=f"g{i}", language_pair="en-es")

        due_order = vocab_queries_mod._CARDS_SORT_ORDER_SQL["due"]
        due_plan = " ".join(
            row[3]
            for row in store.conn.execute(
                f"""EXPLAIN QUERY PLAN
                    SELECT w.*, c.stability FROM cards c
                      JOIN words w ON w.id = c.word_id
                     WHERE c.language_pair = 'en-es' AND c.kind = 'recall'
                     ORDER BY {due_order} LIMIT 50 OFFSET 0"""
            ).fetchall()
        )
        assert "TEMP B-TREE" not in due_plan.upper(), due_plan
        assert "idx_cards_pair_kind_due" in due_plan, due_plan

        sum_plan = " ".join(
            row[3]
            for row in store.conn.execute(
                f"""EXPLAIN QUERY PLAN
                    SELECT {stage_sql.stage_sum_columns_sql()}
                      FROM cards
                     WHERE language_pair = 'en-es' AND kind = 'recall'"""
            ).fetchall()
        )
        assert "TEMP B-TREE" not in sum_plan.upper(), sum_plan
        assert "idx_cards_pair_kind_stage" in sum_plan, sum_plan
        assert "COVERING INDEX" in sum_plan.upper(), sum_plan
    finally:
        store.close()


def test_reading_stats_matches_stage_counts_with_orphans_and_non_recall_cards(tmp_path: Path) -> None:
    store = Store(tmp_path / "stats_parity.db")
    try:
        w_new = store.add_word(term="uno", lemma="uno", gloss="one", language_pair="en-es")
        w_learn = store.add_word(term="dos", lemma="dos", gloss="two", language_pair="en-es")
        w_young = store.add_word(term="tres", lemma="tres", gloss="three", language_pair="en-es")
        w_mature = store.add_word(term="cuatro", lemma="cuatro", gloss="four", language_pair="en-es")
        w_orphan = store.add_word(term="cinco", lemma="cinco", gloss="five", language_pair="en-es")

        with store.write() as conn:
            conn.execute(
                "UPDATE cards SET reps = 1, interval_days = 0.5, state = ? WHERE word_id = ? AND kind = 'recall'",
                (srs.STATE_LEARNING, w_learn["id"]),
            )
            conn.execute(
                "UPDATE cards SET reps = 2, interval_days = 5.0, state = ? WHERE word_id = ? AND kind = 'recall'",
                (srs.STATE_REVIEW, w_young["id"]),
            )
            conn.execute(
                "UPDATE cards SET reps = 6, interval_days = 25.0, state = ? WHERE word_id = ? AND kind = 'recall'",
                (srs.STATE_REVIEW, w_mature["id"]),
            )
            # Make w_orphan an orphan word (no recall card) and add a non-recall card on w_new.
            conn.execute("DELETE FROM cards WHERE word_id = ?", (w_orphan["id"],))
            conn.execute(
                """INSERT INTO cards (word_id, kind, state, interval_days, reps, due_at, language_pair)
                   VALUES (?, 'listening', ?, 30.0, 5, '2026-01-01T00:00:00+00:00', 'en-es')""",
                (w_new["id"], srs.STATE_REVIEW),
            )

        expected = {
            srs.NEW: 2,  # w_new + w_orphan
            srs.LEARNING: 1,
            srs.YOUNG: 1,
            srs.MATURE: 1,
        }
        assert store.stage_counts(language_pair="en-es") == expected
        assert store.stats(language_pair="en-es")["stages"] == expected
    finally:
        store.close()


def test_vocabulary_repo_facade_constraints() -> None:
    vocab_path = STORAGE_DIR / "vocabulary.py"
    line_count = len(vocab_path.read_text(encoding="utf-8").splitlines())
    assert line_count < 200, f"vocabulary.py facade should be <200 lines, got {line_count}"
    assert not hasattr(VocabularyRepo, "review_count")
    assert not hasattr(VocabularyRepo, "undo_review")

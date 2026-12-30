"""Versioned SQLite schema migrations and idempotent backfill routines."""

from __future__ import annotations

import logging
import sqlite3
import uuid
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from ..languages import fold_text
from .schema_ddl import (
    _V5_COMPOSITE_INDEXES,
    _V6_LOOKUP_STATS_DDL,
    _V6_PERF_INDEXES,
    _V6_PERF_TRIGGERS,
    _V6_WORD_COLUMNS,
    DEAD_V4_TABLES,
    SCHEMA,
    SCHEMA_VERSION,
)
from .search_text import _SEARCH_COLS, build_word_search_text

log = logging.getLogger("diglot.store")


def _ensure_v6_word_columns(conn: sqlite3.Connection) -> None:
    """Add nullable v6 reading-aid columns to an existing ``words`` table."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(words)").fetchall()}
    if not existing:
        return
    for column in _V6_WORD_COLUMNS:
        if column not in existing:
            conn.execute(f'ALTER TABLE words ADD COLUMN "{column}" TEXT')


def _ensure_v6_job_columns(conn: sqlite3.Connection) -> None:
    """Add nullable ``meta`` column to an existing ``jobs`` table."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if not existing:
        return
    if "meta" not in existing:
        conn.execute('ALTER TABLE jobs ADD COLUMN "meta" TEXT')


def _execute_backfill(
    conn: sqlite3.Connection, sql: str, updates: list[tuple[str, int]]
) -> None:
    """Apply a batch of row updates atomically if not already in a transaction."""
    started_tx = not conn.in_transaction
    if started_tx:
        conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(sql, updates)
        if started_tx and conn.in_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if started_tx and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _ensure_word_search_text(conn: sqlite3.Connection) -> None:
    """Add and idempotently backfill the pre-folded ``search_text`` column on ``words``."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(words)").fetchall()}
    if not existing:
        return
    if "search_text" not in existing:
        conn.execute('ALTER TABLE words ADD COLUMN "search_text" TEXT')

    select_cols = ", ".join(("id", "search_text", *_SEARCH_COLS))
    rows = conn.execute(f"SELECT {select_cols} FROM words").fetchall()
    if not rows:
        return
    updates: list[tuple[str, int]] = []
    for row in rows:
        expected = build_word_search_text(
            {col: row[idx + 2] for idx, col in enumerate(_SEARCH_COLS)}
        )
        if row[1] != expected:
            updates.append((expected, int(row[0])))
    if updates:
        _execute_backfill(conn, "UPDATE words SET search_text = ? WHERE id = ?", updates)


def _ensure_word_term_folded(conn: sqlite3.Connection) -> bool:
    """Add and idempotently backfill the pre-folded ``term_folded`` sort column on ``words``."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(words)").fetchall()}
    if not existing:
        return False
    changed = False
    if "term_folded" not in existing:
        conn.execute('ALTER TABLE words ADD COLUMN "term_folded" TEXT')
        changed = True
    rows = conn.execute("SELECT id, term, term_folded FROM words").fetchall()
    updates = [
        (expected, int(row[0]))
        for row in rows
        if (expected := fold_text(str(row[1] or ""))) != row[2]
    ]
    if updates:
        _execute_backfill(conn, "UPDATE words SET term_folded = ? WHERE id = ?", updates)
        changed = True
    return changed


def _ensure_pair_columns(conn: sqlite3.Connection) -> bool:
    """Add ``language_pair`` to existing ``cards`` and ``reviews`` tables if missing."""
    changed = False
    for table in ("cards", "reviews"):
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if existing and "language_pair" not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN language_pair TEXT NOT NULL DEFAULT ''")
            changed = True
    return changed


def _ensure_lookup_stats_table(conn: sqlite3.Connection) -> bool:
    """Create ``lookup_stats`` if missing and return whether it was newly created."""
    has_table = (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'lookup_stats'"
        ).fetchone()
        is not None
    )
    if has_table:
        return False
    conn.execute(_V6_LOOKUP_STATS_DDL)
    return True


def _backfill_cards_language_pair(conn: sqlite3.Connection) -> None:
    """Populate missing ``cards.language_pair`` from parent ``words`` rows."""
    conn.execute(
        """UPDATE cards
              SET language_pair = COALESCE(
                  (SELECT language_pair FROM words WHERE words.id = cards.word_id),
                  'en-es'
              )
            WHERE language_pair = ''"""
    )


def _backfill_reviews_language_pair(conn: sqlite3.Connection) -> None:
    """Populate missing ``reviews.language_pair`` from parent ``cards`` rows."""
    conn.execute(
        """UPDATE reviews
              SET language_pair = COALESCE(
                  (SELECT language_pair FROM cards WHERE cards.id = reviews.card_id AND cards.language_pair != ''),
                  'en-es'
              )
            WHERE language_pair = ''"""
    )


def _backfill_lookup_stats(conn: sqlite3.Connection) -> None:
    """Rebuild ``lookup_stats`` aggregates from historical ``lookups`` rows."""
    conn.execute(
        """INSERT INTO lookup_stats (language_pair, lemma, times, term, gloss, context, article_slug)
           SELECT language_pair, lemma, COUNT(*), MAX(term), MAX(gloss), MAX(context), MAX(article_slug)
             FROM lookups
            WHERE lemma IS NOT NULL
            GROUP BY language_pair, lemma"""
    )


def _ensure_v6_indexes_and_triggers(conn: sqlite3.Connection) -> bool:
    """Create missing v6 performance indexes and idempotent triggers."""
    changed = False
    existing_indexes = {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'").fetchall()
    }
    for index_name, statement in _V6_PERF_INDEXES:
        if index_name not in existing_indexes:
            conn.execute(statement)
            changed = True

    for trigger_sql in _V6_PERF_TRIGGERS:
        conn.execute(trigger_sql)
    return changed


def _ensure_pair_denormalization_and_indexes(
    conn: sqlite3.Connection, *, force_analyze: bool = False
) -> None:
    """Idempotently add pair columns, backfill rows, build ``lookup_stats``, indexes, and triggers."""
    changed = _ensure_pair_columns(conn) or force_analyze
    if _ensure_lookup_stats_table(conn):
        changed = True

    cards_need_backfill = (
        conn.execute("SELECT 1 FROM cards WHERE language_pair = '' LIMIT 1").fetchone() is not None
    )
    reviews_need_backfill = (
        conn.execute("SELECT 1 FROM reviews WHERE language_pair = '' LIMIT 1").fetchone() is not None
    )
    stats_need_backfill = (
        conn.execute("SELECT 1 FROM lookup_stats LIMIT 1").fetchone() is None
        and conn.execute("SELECT 1 FROM lookups WHERE lemma IS NOT NULL LIMIT 1").fetchone()
        is not None
    )

    if cards_need_backfill or reviews_need_backfill or stats_need_backfill:
        started_tx = not conn.in_transaction
        if started_tx:
            conn.execute("BEGIN IMMEDIATE")
        try:
            if cards_need_backfill:
                _backfill_cards_language_pair(conn)
            if reviews_need_backfill:
                _backfill_reviews_language_pair(conn)
            if stats_need_backfill:
                _backfill_lookup_stats(conn)
            if started_tx and conn.in_transaction:
                conn.execute("COMMIT")
        except BaseException:
            if started_tx and conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        changed = True

    if _ensure_v6_indexes_and_triggers(conn):
        changed = True

    if changed:
        conn.execute("ANALYZE")


def _user_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return [str(row[0]) for row in rows]


def _drop_tables(conn: sqlite3.Connection, tables: Iterable[str]) -> None:
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        for table in tables:
            conn.execute(f'DROP TABLE IF EXISTS "{table}"')
    finally:
        conn.execute("PRAGMA foreign_keys=ON")


def _finalize_v6_schema(conn: sqlite3.Connection) -> None:
    _ensure_v6_word_columns(conn)
    _ensure_v6_job_columns(conn)
    _ensure_word_search_text(conn)
    term_folded_changed = _ensure_word_term_folded(conn)
    _ensure_pair_denormalization_and_indexes(conn, force_analyze=term_folded_changed)


def _backup_legacy(conn: sqlite3.Connection, db_path: Path, version: int) -> Path:
    backup_dir = db_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = backup_dir / f"{db_path.stem}-legacy-v{version}-{stamp}-{uuid.uuid4().hex[:6]}.db"
    destination = sqlite3.connect(target)
    try:
        with destination:
            conn.backup(destination)
    finally:
        destination.close()
    return target


def migrate(conn: sqlite3.Connection, db_path: Path | None = None) -> Path | None:
    """Ensure the database matches :data:`SCHEMA_VERSION`.

    v5 databases are migrated in place by adding nullable reading-aid columns
    to ``words`` while preserving all existing rows.
    v4 databases are backed up into ``backups/`` and migrated in place by
    dropping removed peripheral tables, preserving all 8 core tables, and
    adding the v6 reading-aid columns.
    Incompatible pre-v4 databases are backed up and recreated cleanly.
    """
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version == SCHEMA_VERSION:
        for statement in _V5_COMPOSITE_INDEXES:
            conn.execute(statement)
        _finalize_v6_schema(conn)
        return None
    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"database schema version {version} is newer than supported version {SCHEMA_VERSION}"
        )

    tables = _user_tables(conn)
    backup_path: Path | None = None
    has_disk_file = db_path is not None and str(db_path) != ":memory:" and db_path.exists()

    if version == 5:
        _ensure_pair_columns(conn)
        _ensure_word_term_folded(conn)
        conn.executescript(SCHEMA)
        for statement in _V5_COMPOSITE_INDEXES:
            conn.execute(statement)
        _finalize_v6_schema(conn)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return None

    if version == 4:
        if has_disk_file and db_path is not None:
            backup_path = _backup_legacy(conn, db_path, version)
            log.warning(
                "SQLite schema v4 backed up to %s; migrating in place to v%d",
                backup_path,
                SCHEMA_VERSION,
            )
        _drop_tables(conn, DEAD_V4_TABLES)
        _ensure_v6_word_columns(conn)
        _ensure_pair_columns(conn)
        _ensure_word_term_folded(conn)
    elif (0 < version < 4) or (version == 0 and bool(tables)):
        if has_disk_file and db_path is not None:
            backup_path = _backup_legacy(conn, db_path, version)
            log.warning(
                "legacy SQLite schema v%d backed up to %s; recreating clean v%d schema",
                version,
                backup_path,
                SCHEMA_VERSION,
            )
        _drop_tables(conn, tables)

    conn.executescript(SCHEMA)
    _finalize_v6_schema(conn)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return backup_path

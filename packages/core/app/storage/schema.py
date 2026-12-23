"""SQLite schema DDL and versioned lifecycle for Diglota."""

from __future__ import annotations

import logging
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

log = logging.getLogger("diglot.store")

SCHEMA_VERSION = 6

DEAD_V4_TABLES = (
    "quiz_attempts",
    "exposure",
    "scaffolding",
    "quotes",
    "challenges",
    "revisions",
    "writings",
)

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS words (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    lemma              TEXT NOT NULL,
    term               TEXT NOT NULL,
    gloss              TEXT,
    pos                TEXT,
    note               TEXT,
    reading            TEXT,
    hanja              TEXT,
    ipa                TEXT,
    pronunciation_note TEXT,
    article_slug       TEXT,
    context            TEXT,
    context_runs       TEXT,
    created_at         TEXT NOT NULL,
    language_pair      TEXT NOT NULL DEFAULT 'en-es',
    search_text        TEXT,
    UNIQUE (language_pair, lemma)
);

CREATE TABLE IF NOT EXISTS cards (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    word_id       INTEGER NOT NULL REFERENCES words(id) ON DELETE CASCADE,
    kind          TEXT NOT NULL DEFAULT 'recall',
    stability     REAL NOT NULL DEFAULT 0.0,
    difficulty    REAL NOT NULL DEFAULT 0.0,
    state         TEXT NOT NULL DEFAULT 'new',
    interval_days REAL NOT NULL DEFAULT 0.0,
    reps          INTEGER NOT NULL DEFAULT 0,
    lapses        INTEGER NOT NULL DEFAULT 0,
    last_review   TEXT,
    due_at        TEXT NOT NULL,
    UNIQUE (word_id, kind)
);

CREATE TABLE IF NOT EXISTS reviews (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id     INTEGER NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    rating      TEXT NOT NULL,
    reviewed_at TEXT NOT NULL,
    elapsed_ms  INTEGER DEFAULT 0,
    prev_state  TEXT
);

CREATE TABLE IF NOT EXISTS article_progress (
    language_pair  TEXT NOT NULL DEFAULT 'en-es',
    slug           TEXT NOT NULL,
    position       REAL NOT NULL DEFAULT 0,
    completed_at   TEXT,
    last_opened_at TEXT,
    seconds_spent  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (language_pair, slug)
);

CREATE TABLE IF NOT EXISTS events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    at            TEXT NOT NULL,
    kind          TEXT NOT NULL,
    slug          TEXT,
    amount        REAL NOT NULL DEFAULT 0,
    language_pair TEXT NOT NULL DEFAULT 'en-es'
);

CREATE TABLE IF NOT EXISTS cache (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lookups (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    term          TEXT NOT NULL,
    lemma         TEXT,
    gloss         TEXT,
    article_slug  TEXT,
    context       TEXT,
    at            TEXT NOT NULL,
    language_pair TEXT NOT NULL DEFAULT 'en-es'
);

CREATE TABLE IF NOT EXISTS jobs (
    id            TEXT PRIMARY KEY,
    kind          TEXT NOT NULL,
    title         TEXT NOT NULL,
    status        TEXT NOT NULL,
    step          TEXT NOT NULL DEFAULT '',
    done          INTEGER NOT NULL DEFAULT 0,
    total         INTEGER NOT NULL DEFAULT 0,
    detail        TEXT NOT NULL DEFAULT '',
    error         TEXT,
    result        TEXT,
    created_at    TEXT NOT NULL,
    finished_at   TEXT,
    language_pair TEXT NOT NULL DEFAULT 'en-es',
    meta          TEXT
);

CREATE INDEX IF NOT EXISTS idx_cards_due ON cards (due_at);
CREATE INDEX IF NOT EXISTS idx_events_at ON events (at);
CREATE INDEX IF NOT EXISTS idx_events_pair_at ON events (language_pair, at);
CREATE INDEX IF NOT EXISTS idx_reviews_at ON reviews (reviewed_at);
CREATE INDEX IF NOT EXISTS idx_reviews_card_id ON reviews (card_id, id);
CREATE INDEX IF NOT EXISTS idx_lookups_lemma ON lookups (lemma);
CREATE INDEX IF NOT EXISTS idx_lookups_pair_at ON lookups (language_pair, at);
CREATE INDEX IF NOT EXISTS idx_lookups_pair_lemma ON lookups (language_pair, lemma);
CREATE INDEX IF NOT EXISTS idx_words_pair_created ON words (language_pair, created_at);
CREATE INDEX IF NOT EXISTS idx_article_progress_pair_completed ON article_progress (language_pair, completed_at);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs (created_at DESC);
"""

_V5_COMPOSITE_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_events_pair_at ON events (language_pair, at)",
    "CREATE INDEX IF NOT EXISTS idx_reviews_card_id ON reviews (card_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_lookups_pair_lemma ON lookups (language_pair, lemma)",
)

_V6_WORD_COLUMNS = (
    "reading",
    "hanja",
    "ipa",
    "pronunciation_note",
    "context_runs",
)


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


def _ensure_word_search_text(conn: sqlite3.Connection) -> None:
    """Add and backfill the pre-folded ``search_text`` column on ``words``."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(words)").fetchall()}
    if not existing:
        return
    if "search_text" not in existing:
        conn.execute('ALTER TABLE words ADD COLUMN "search_text" TEXT')
    from .vocabulary import _SEARCH_COLS, build_word_search_text

    select_cols = ", ".join(("id", *_SEARCH_COLS))
    rows = conn.execute(
        f"SELECT {select_cols} FROM words WHERE search_text IS NULL"
    ).fetchall()
    if not rows:
        return
    updates = [
        (
            build_word_search_text({col: row[idx + 1] for idx, col in enumerate(_SEARCH_COLS)}),
            row[0],
        )
        for row in rows
    ]
    conn.executemany("UPDATE words SET search_text = ? WHERE id = ?", updates)


def _user_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return [str(row[0]) for row in rows]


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
        _ensure_v6_word_columns(conn)
        _ensure_v6_job_columns(conn)
        _ensure_word_search_text(conn)
        return None
    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"database schema version {version} is newer than supported version {SCHEMA_VERSION}"
        )

    tables = _user_tables(conn)
    backup_path: Path | None = None
    has_disk_file = db_path is not None and str(db_path) != ":memory:" and db_path.exists()

    if version == 5:
        conn.executescript(SCHEMA)
        _ensure_v6_word_columns(conn)
        _ensure_v6_job_columns(conn)
        _ensure_word_search_text(conn)
        for statement in _V5_COMPOSITE_INDEXES:
            conn.execute(statement)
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
        conn.execute("PRAGMA foreign_keys=OFF")
        try:
            for table in DEAD_V4_TABLES:
                conn.execute(f'DROP TABLE IF EXISTS "{table}"')
        finally:
            conn.execute("PRAGMA foreign_keys=ON")
        _ensure_v6_word_columns(conn)
    elif (0 < version < 4) or (version == 0 and bool(tables)):
        if has_disk_file and db_path is not None:
            backup_path = _backup_legacy(conn, db_path, version)
            log.warning(
                "legacy SQLite schema v%d backed up to %s; recreating clean v%d schema",
                version,
                backup_path,
                SCHEMA_VERSION,
            )
        conn.execute("PRAGMA foreign_keys=OFF")
        try:
            for table in tables:
                conn.execute(f'DROP TABLE IF EXISTS "{table}"')
        finally:
            conn.execute("PRAGMA foreign_keys=ON")

    conn.executescript(SCHEMA)
    _ensure_v6_word_columns(conn)
    _ensure_v6_job_columns(conn)
    _ensure_word_search_text(conn)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return backup_path

"""SQLite schema DDL and versioned lifecycle for Diglota."""

from __future__ import annotations

import logging
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

log = logging.getLogger("diglot.store")

SCHEMA_VERSION = 4

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS words (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    lemma         TEXT NOT NULL,
    term          TEXT NOT NULL,
    gloss         TEXT,
    pos           TEXT,
    note          TEXT,
    article_slug  TEXT,
    context       TEXT,
    created_at    TEXT NOT NULL,
    language_pair TEXT NOT NULL DEFAULT 'en-es',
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
    credited_to    REAL NOT NULL DEFAULT 0,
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

CREATE TABLE IF NOT EXISTS quiz_attempts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    slug          TEXT,
    question      TEXT NOT NULL,
    answer        TEXT,
    verdict       TEXT,
    score         REAL,
    feedback      TEXT,
    at            TEXT NOT NULL,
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
    language_pair TEXT NOT NULL DEFAULT 'en-es'
);

CREATE TABLE IF NOT EXISTS exposure (
    day           TEXT NOT NULL,
    language_pair TEXT NOT NULL DEFAULT 'en-es',
    slug          TEXT NOT NULL,
    lemma         TEXT NOT NULL,
    times         INTEGER NOT NULL DEFAULT 0,
    known         INTEGER NOT NULL DEFAULT 0,
    glossed       INTEGER NOT NULL DEFAULT 0,
    first_day     TEXT NOT NULL,
    PRIMARY KEY (day, language_pair, slug, lemma)
);

CREATE TABLE IF NOT EXISTS scaffolding (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    at            TEXT NOT NULL,
    kind          TEXT NOT NULL,
    slug          TEXT,
    term          TEXT,
    language_pair TEXT NOT NULL DEFAULT 'en-es'
);

CREATE TABLE IF NOT EXISTS quotes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    text          TEXT NOT NULL,
    es            TEXT NOT NULL,
    en            TEXT NOT NULL DEFAULT '',
    glosses       TEXT NOT NULL DEFAULT '',
    note          TEXT,
    article_slug  TEXT,
    block_index   INTEGER,
    start         INTEGER,
    end           INTEGER,
    term          TEXT,
    created_at    TEXT NOT NULL,
    language_pair TEXT NOT NULL DEFAULT 'en-es',
    UNIQUE (language_pair, text)
);

CREATE TABLE IF NOT EXISTS challenges (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    kind          TEXT NOT NULL,
    target        INTEGER NOT NULL,
    started_at    TEXT NOT NULL,
    ended_at      TEXT,
    completed_at  TEXT,
    language_pair TEXT NOT NULL DEFAULT 'en-es'
);

CREATE TABLE IF NOT EXISTS writings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    title         TEXT NOT NULL DEFAULT '',
    prompt        TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    language_pair TEXT NOT NULL DEFAULT 'en-es'
);

CREATE TABLE IF NOT EXISTS revisions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    writing_id INTEGER NOT NULL REFERENCES writings(id) ON DELETE CASCADE,
    text       TEXT NOT NULL,
    reading    TEXT NOT NULL DEFAULT '',
    verdict    TEXT NOT NULL DEFAULT '',
    feedback   TEXT NOT NULL DEFAULT '',
    words      INTEGER NOT NULL DEFAULT 0,
    checked    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_revisions_writing ON revisions (writing_id, id);
CREATE INDEX IF NOT EXISTS idx_cards_due ON cards (due_at);
CREATE INDEX IF NOT EXISTS idx_events_at ON events (at);
CREATE INDEX IF NOT EXISTS idx_reviews_at ON reviews (reviewed_at);
CREATE INDEX IF NOT EXISTS idx_lookups_lemma ON lookups (lemma);
CREATE INDEX IF NOT EXISTS idx_lookups_pair_at ON lookups (language_pair, at);
CREATE INDEX IF NOT EXISTS idx_words_pair_created ON words (language_pair, created_at);
CREATE INDEX IF NOT EXISTS idx_quiz_attempts_pair_slug_at ON quiz_attempts (language_pair, slug, at);
CREATE INDEX IF NOT EXISTS idx_article_progress_pair_completed ON article_progress (language_pair, completed_at);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_exposure_day ON exposure (day);
CREATE INDEX IF NOT EXISTS idx_exposure_lemma ON exposure (lemma);
CREATE INDEX IF NOT EXISTS idx_scaffolding_at ON scaffolding (at);
CREATE INDEX IF NOT EXISTS idx_quotes_slug ON quotes (article_slug);
CREATE INDEX IF NOT EXISTS idx_quotes_created ON quotes (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_quotes_pair_created ON quotes (language_pair, created_at);
"""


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

    Existing v4 databases return immediately. Incompatible pre-v4 databases are
    backed up into ``backups/`` (when backed by a real disk path) and recreated
    cleanly with the v4 FSRS schema.
    """
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version == SCHEMA_VERSION:
        return None
    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"database schema version {version} is newer than supported version {SCHEMA_VERSION}"
        )

    tables = _user_tables(conn)
    backup_path: Path | None = None
    is_legacy = (0 < version < SCHEMA_VERSION) or (version == 0 and bool(tables))
    if is_legacy:
        if db_path is not None and str(db_path) != ":memory:" and db_path.exists():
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
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return backup_path

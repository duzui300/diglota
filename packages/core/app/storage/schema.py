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
    language_pair TEXT NOT NULL DEFAULT '',
    UNIQUE (word_id, kind)
);

CREATE TABLE IF NOT EXISTS reviews (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id       INTEGER NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    rating        TEXT NOT NULL,
    reviewed_at   TEXT NOT NULL,
    elapsed_ms    INTEGER DEFAULT 0,
    prev_state    TEXT,
    language_pair TEXT NOT NULL DEFAULT ''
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

CREATE TABLE IF NOT EXISTS lookup_stats (
    language_pair TEXT NOT NULL DEFAULT 'en-es',
    lemma         TEXT NOT NULL,
    times         INTEGER NOT NULL DEFAULT 0,
    term          TEXT NOT NULL,
    gloss         TEXT,
    context       TEXT,
    article_slug  TEXT,
    PRIMARY KEY (language_pair, lemma)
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
CREATE INDEX IF NOT EXISTS idx_cards_pair_due_active ON cards (language_pair, due_at) WHERE NOT (reps = 0 AND lapses = 0);
CREATE INDEX IF NOT EXISTS idx_cards_pair_new ON cards (language_pair) WHERE reps = 0 AND lapses = 0;
CREATE INDEX IF NOT EXISTS idx_cards_pair_stage ON cards (language_pair, interval_days, reps, state);
CREATE INDEX IF NOT EXISTS idx_reviews_pair_at ON reviews (language_pair, reviewed_at);
CREATE INDEX IF NOT EXISTS idx_events_pair_day ON events (language_pair, substr(at, 1, 10));
CREATE INDEX IF NOT EXISTS idx_lookup_stats_pair_times ON lookup_stats (language_pair, times DESC, term ASC);

CREATE TRIGGER IF NOT EXISTS trg_cards_fill_pair
AFTER INSERT ON cards
WHEN NEW.language_pair = '' OR NEW.language_pair IS NULL
BEGIN
    UPDATE cards
       SET language_pair = COALESCE(
           (SELECT language_pair FROM words WHERE id = NEW.word_id),
           'en-es'
       )
     WHERE id = NEW.id;
END;

CREATE TRIGGER IF NOT EXISTS trg_reviews_fill_pair
AFTER INSERT ON reviews
WHEN NEW.language_pair = '' OR NEW.language_pair IS NULL
BEGIN
    UPDATE reviews
       SET language_pair = COALESCE(
           (SELECT language_pair FROM cards WHERE id = NEW.card_id AND language_pair != ''),
           (SELECT w.language_pair FROM cards c JOIN words w ON w.id = c.word_id WHERE c.id = NEW.card_id),
           'en-es'
       )
     WHERE id = NEW.id;
END;

CREATE TRIGGER IF NOT EXISTS trg_lookups_stats_insert
AFTER INSERT ON lookups
WHEN NEW.lemma IS NOT NULL
BEGIN
    INSERT INTO lookup_stats (language_pair, lemma, times, term, gloss, context, article_slug)
    VALUES (NEW.language_pair, NEW.lemma, 1, NEW.term, NEW.gloss, NEW.context, NEW.article_slug)
    ON CONFLICT(language_pair, lemma) DO UPDATE SET
        times = lookup_stats.times + 1,
        term = CASE
            WHEN excluded.term > lookup_stats.term THEN excluded.term
            ELSE lookup_stats.term
        END,
        gloss = CASE
            WHEN lookup_stats.gloss IS NULL THEN excluded.gloss
            WHEN excluded.gloss IS NULL THEN lookup_stats.gloss
            WHEN excluded.gloss > lookup_stats.gloss THEN excluded.gloss
            ELSE lookup_stats.gloss
        END,
        context = CASE
            WHEN lookup_stats.context IS NULL THEN excluded.context
            WHEN excluded.context IS NULL THEN lookup_stats.context
            WHEN excluded.context > lookup_stats.context THEN excluded.context
            ELSE lookup_stats.context
        END,
        article_slug = CASE
            WHEN lookup_stats.article_slug IS NULL THEN excluded.article_slug
            WHEN excluded.article_slug IS NULL THEN lookup_stats.article_slug
            WHEN excluded.article_slug > lookup_stats.article_slug THEN excluded.article_slug
            ELSE lookup_stats.article_slug
        END;
END;
"""

_V5_COMPOSITE_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_events_pair_at ON events (language_pair, at)",
    "CREATE INDEX IF NOT EXISTS idx_reviews_card_id ON reviews (card_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_lookups_pair_lemma ON lookups (language_pair, lemma)",
)

_V6_PERF_INDEXES: tuple[tuple[str, str], ...] = (
    (
        "idx_cards_pair_due_active",
        "CREATE INDEX IF NOT EXISTS idx_cards_pair_due_active ON cards (language_pair, due_at) WHERE NOT (reps = 0 AND lapses = 0)",
    ),
    (
        "idx_cards_pair_new",
        "CREATE INDEX IF NOT EXISTS idx_cards_pair_new ON cards (language_pair) WHERE reps = 0 AND lapses = 0",
    ),
    (
        "idx_cards_pair_stage",
        "CREATE INDEX IF NOT EXISTS idx_cards_pair_stage ON cards (language_pair, interval_days, reps, state)",
    ),
    (
        "idx_reviews_pair_at",
        "CREATE INDEX IF NOT EXISTS idx_reviews_pair_at ON reviews (language_pair, reviewed_at)",
    ),
    (
        "idx_events_pair_day",
        "CREATE INDEX IF NOT EXISTS idx_events_pair_day ON events (language_pair, substr(at, 1, 10))",
    ),
    (
        "idx_lookup_stats_pair_times",
        "CREATE INDEX IF NOT EXISTS idx_lookup_stats_pair_times ON lookup_stats (language_pair, times DESC, term ASC)",
    ),
)

_V6_LOOKUP_STATS_DDL = """
CREATE TABLE IF NOT EXISTS lookup_stats (
    language_pair TEXT NOT NULL DEFAULT 'en-es',
    lemma         TEXT NOT NULL,
    times         INTEGER NOT NULL DEFAULT 0,
    term          TEXT NOT NULL,
    gloss         TEXT,
    context       TEXT,
    article_slug  TEXT,
    PRIMARY KEY (language_pair, lemma)
)
"""

_V6_PERF_TRIGGERS: tuple[str, ...] = (
    """CREATE TRIGGER IF NOT EXISTS trg_cards_fill_pair
AFTER INSERT ON cards
WHEN NEW.language_pair = '' OR NEW.language_pair IS NULL
BEGIN
    UPDATE cards
       SET language_pair = COALESCE(
           (SELECT language_pair FROM words WHERE id = NEW.word_id),
           'en-es'
       )
     WHERE id = NEW.id;
END""",
    """CREATE TRIGGER IF NOT EXISTS trg_reviews_fill_pair
AFTER INSERT ON reviews
WHEN NEW.language_pair = '' OR NEW.language_pair IS NULL
BEGIN
    UPDATE reviews
       SET language_pair = COALESCE(
           (SELECT language_pair FROM cards WHERE id = NEW.card_id AND language_pair != ''),
           (SELECT w.language_pair FROM cards c JOIN words w ON w.id = c.word_id WHERE c.id = NEW.card_id),
           'en-es'
       )
     WHERE id = NEW.id;
END""",
    """CREATE TRIGGER IF NOT EXISTS trg_lookups_stats_insert
AFTER INSERT ON lookups
WHEN NEW.lemma IS NOT NULL
BEGIN
    INSERT INTO lookup_stats (language_pair, lemma, times, term, gloss, context, article_slug)
    VALUES (NEW.language_pair, NEW.lemma, 1, NEW.term, NEW.gloss, NEW.context, NEW.article_slug)
    ON CONFLICT(language_pair, lemma) DO UPDATE SET
        times = lookup_stats.times + 1,
        term = CASE
            WHEN excluded.term > lookup_stats.term THEN excluded.term
            ELSE lookup_stats.term
        END,
        gloss = CASE
            WHEN lookup_stats.gloss IS NULL THEN excluded.gloss
            WHEN excluded.gloss IS NULL THEN lookup_stats.gloss
            WHEN excluded.gloss > lookup_stats.gloss THEN excluded.gloss
            ELSE lookup_stats.gloss
        END,
        context = CASE
            WHEN lookup_stats.context IS NULL THEN excluded.context
            WHEN excluded.context IS NULL THEN lookup_stats.context
            WHEN excluded.context > lookup_stats.context THEN excluded.context
            ELSE lookup_stats.context
        END,
        article_slug = CASE
            WHEN lookup_stats.article_slug IS NULL THEN excluded.article_slug
            WHEN excluded.article_slug IS NULL THEN lookup_stats.article_slug
            WHEN excluded.article_slug > lookup_stats.article_slug THEN excluded.article_slug
            ELSE lookup_stats.article_slug
        END;
END""",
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
    from .vocabulary import _SEARCH_COLS, _SEARCH_DELIM, build_word_search_text

    select_cols = ", ".join(("id", *_SEARCH_COLS))
    expected_delims = len(_SEARCH_COLS) - 1
    rows = conn.execute(
        f"""SELECT {select_cols} FROM words
             WHERE search_text IS NULL
                OR (
                    COALESCE(TRIM(pronunciation_note), '') != ''
                    AND (length(search_text) - length(replace(search_text, ?, ''))) < ?
                )""",
        (_SEARCH_DELIM, expected_delims),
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


def _ensure_pair_columns(conn: sqlite3.Connection) -> bool:
    """Add ``language_pair`` to existing ``cards`` and ``reviews`` tables if missing."""
    changed = False
    for table in ("cards", "reviews"):
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if existing and "language_pair" not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN language_pair TEXT NOT NULL DEFAULT ''")
            changed = True
    return changed


def _ensure_pair_denormalization_and_indexes(conn: sqlite3.Connection) -> None:
    """Idempotently add pair columns, backfill rows, build ``lookup_stats``, indexes, and triggers."""
    changed = _ensure_pair_columns(conn)

    cards_need_backfill = (
        conn.execute("SELECT 1 FROM cards WHERE language_pair = '' LIMIT 1").fetchone() is not None
    )
    reviews_need_backfill = (
        conn.execute("SELECT 1 FROM reviews WHERE language_pair = '' LIMIT 1").fetchone() is not None
    )

    has_lookup_stats = (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'lookup_stats'"
        ).fetchone()
        is not None
    )
    if not has_lookup_stats:
        conn.execute(_V6_LOOKUP_STATS_DDL)
        changed = True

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
                conn.execute(
                    """UPDATE cards
                          SET language_pair = COALESCE(
                              (SELECT language_pair FROM words WHERE words.id = cards.word_id),
                              'en-es'
                          )
                        WHERE language_pair = ''"""
                )
            if reviews_need_backfill:
                conn.execute(
                    """UPDATE reviews
                          SET language_pair = COALESCE(
                              (SELECT language_pair FROM cards WHERE cards.id = reviews.card_id AND cards.language_pair != ''),
                              'en-es'
                          )
                        WHERE language_pair = ''"""
                )
            if stats_need_backfill:
                conn.execute(
                    """INSERT INTO lookup_stats (language_pair, lemma, times, term, gloss, context, article_slug)
                       SELECT language_pair, lemma, COUNT(*), MAX(term), MAX(gloss), MAX(context), MAX(article_slug)
                         FROM lookups
                        WHERE lemma IS NOT NULL
                        GROUP BY language_pair, lemma"""
                )
            if started_tx and conn.in_transaction:
                conn.execute("COMMIT")
        except BaseException:
            if started_tx and conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        changed = True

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

    if changed:
        conn.execute("ANALYZE")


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
        _ensure_pair_denormalization_and_indexes(conn)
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
        conn.executescript(SCHEMA)
        _ensure_v6_word_columns(conn)
        _ensure_v6_job_columns(conn)
        _ensure_word_search_text(conn)
        for statement in _V5_COMPOSITE_INDEXES:
            conn.execute(statement)
        _ensure_pair_denormalization_and_indexes(conn)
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
        _ensure_pair_columns(conn)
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
    _ensure_pair_denormalization_and_indexes(conn)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return backup_path

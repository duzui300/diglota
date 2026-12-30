"""Single-source-of-truth SQLite schema DDL constants for Diglota."""

from __future__ import annotations

from .stage_sql import is_new_card_expr, stage_case_sql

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
    (
        "idx_words_pair_term_folded",
        "CREATE INDEX IF NOT EXISTS idx_words_pair_term_folded ON words (language_pair, term_folded ASC, id DESC)",
    ),
    (
        "idx_cards_pair_kind_stuck",
        "CREATE INDEX IF NOT EXISTS idx_cards_pair_kind_stuck ON cards (language_pair, kind, lapses DESC, interval_days ASC, word_id DESC)",
    ),
    (
        "idx_cards_pair_kind_due",
        f"CREATE INDEX IF NOT EXISTS idx_cards_pair_kind_due ON cards (language_pair, kind, {is_new_card_expr()} ASC, due_at ASC, word_id DESC)",
    ),
    (
        "idx_cards_pair_kind_stage",
        "CREATE INDEX IF NOT EXISTS idx_cards_pair_kind_stage ON cards (language_pair, kind, interval_days, reps, state)",
    ),
    (
        "idx_cards_pair_kind_stage_due",
        f"CREATE INDEX IF NOT EXISTS idx_cards_pair_kind_stage_due ON cards (language_pair, kind, ({stage_case_sql(coalesce=False)}), due_at ASC, word_id DESC)",
    ),
    (
        "idx_cards_pair_kind_stage_stuck",
        f"CREATE INDEX IF NOT EXISTS idx_cards_pair_kind_stage_stuck ON cards (language_pair, kind, ({stage_case_sql(coalesce=False)}), lapses DESC, interval_days ASC, word_id DESC)",
    ),
    (
        "idx_events_pair_day_kind_amount",
        "CREATE INDEX IF NOT EXISTS idx_events_pair_day_kind_amount ON events (language_pair, substr(at, 1, 10), kind, amount, at)",
    ),
)

_V6_LOOKUP_STATS_DDL = """CREATE TABLE IF NOT EXISTS lookup_stats (
    language_pair TEXT NOT NULL DEFAULT 'en-es',
    lemma         TEXT NOT NULL,
    times         INTEGER NOT NULL DEFAULT 0,
    term          TEXT NOT NULL,
    gloss         TEXT,
    context       TEXT,
    article_slug  TEXT,
    PRIMARY KEY (language_pair, lemma)
)"""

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

_BASE_TABLES_DDL = """PRAGMA journal_mode=WAL;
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
    term_folded        TEXT,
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
);"""

_JOBS_TABLE_DDL = """CREATE TABLE IF NOT EXISTS jobs (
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
);"""

_BASE_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_cards_due ON cards (due_at)",
    "CREATE INDEX IF NOT EXISTS idx_events_at ON events (at)",
    "CREATE INDEX IF NOT EXISTS idx_reviews_at ON reviews (reviewed_at)",
    "CREATE INDEX IF NOT EXISTS idx_lookups_lemma ON lookups (lemma)",
    "CREATE INDEX IF NOT EXISTS idx_lookups_pair_at ON lookups (language_pair, at)",
    "CREATE INDEX IF NOT EXISTS idx_words_pair_created ON words (language_pair, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_article_progress_pair_completed ON article_progress (language_pair, completed_at)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs (created_at DESC)",
)

_ALL_INDEXES_DDL = "\n".join(
    f"{stmt};"
    for stmt in (
        *_BASE_INDEXES,
        *_V5_COMPOSITE_INDEXES,
        *(stmt for _, stmt in _V6_PERF_INDEXES),
    )
)

_ALL_TRIGGERS_DDL = "\n\n".join(f"{trigger};" for trigger in _V6_PERF_TRIGGERS)

SCHEMA = "\n\n".join(
    (
        _BASE_TABLES_DDL,
        f"{_V6_LOOKUP_STATS_DDL.strip()};",
        _JOBS_TABLE_DDL,
        _ALL_INDEXES_DDL,
        _ALL_TRIGGERS_DDL,
    )
) + "\n"

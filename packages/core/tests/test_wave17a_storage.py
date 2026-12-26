"""Wave 17A tests: storage modularization, AST acyclicity, DDL single source of truth, and ReviewRepo."""

from __future__ import annotations

import ast
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import storage
from app.storage import (
    DEAD_V4_TABLES,
    SCHEMA,
    SCHEMA_VERSION,
    ReviewRepo,
    UndoReviewResult,
    UndoReviewStatus,
    build_word_search_text,
    migrate,
)
from app.storage import migrations as migrations_mod
from app.storage import schema as schema_mod
from app.storage import schema_ddl as schema_ddl_mod
from app.storage import search_text as search_text_mod
from app.storage import vocabulary as vocab_mod
from app.store import Store

STORAGE_DIR = Path(__file__).resolve().parents[1] / "app" / "storage"


def _resolve_storage_import(module_name: str, node: ast.Import | ast.ImportFrom) -> set[str]:
    """Return intra-package ``app.storage.<mod>`` targets referenced by ``node``."""
    targets: set[str] = set()
    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name.startswith("app.storage."):
                targets.add(alias.name.split(".")[2])
    elif isinstance(node, ast.ImportFrom):
        if node.level == 1:
            if node.module:
                targets.add(node.module.split(".")[0])
            else:
                for alias in node.names:
                    targets.add(alias.name)
        elif node.level == 0 and node.module and node.module.startswith("app.storage."):
            targets.add(node.module.split(".")[2])
    targets.discard(module_name)
    return targets


def _build_storage_import_graph() -> dict[str, set[str]]:
    py_files = sorted(STORAGE_DIR.glob("*.py"))
    known = {p.stem for p in py_files}
    graph: dict[str, set[str]] = {name: set() for name in known}
    for path in py_files:
        mod_name = path.stem
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for target in _resolve_storage_import(mod_name, node):
                    if target in known:
                        graph[mod_name].add(target)
    return graph


def _find_cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    visited: set[str] = set()
    stack: list[str] = []
    on_stack: set[str] = set()
    cycles: list[list[str]] = []

    def dfs(node: str) -> None:
        visited.add(node)
        stack.append(node)
        on_stack.add(node)
        for neighbor in sorted(graph.get(node, ())):
            if neighbor not in visited:
                dfs(neighbor)
            elif neighbor in on_stack:
                idx = stack.index(neighbor)
                cycles.append([*stack[idx:], neighbor])
        stack.pop()
        on_stack.remove(node)

    for node in sorted(graph):
        if node not in visited:
            dfs(node)
    return cycles


def test_storage_package_has_zero_ast_import_cycles() -> None:
    graph = _build_storage_import_graph()
    cycles = _find_cycles(graph)
    assert cycles == [], f"Found circular imports in app.storage: {cycles}"


def test_schema_and_migrations_have_no_deferred_imports() -> None:
    for filename in ("schema.py", "schema_ddl.py", "migrations.py", "search_text.py"):
        path = STORAGE_DIR / filename
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        deferred: list[tuple[str, int]] = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for child in ast.walk(node):
                    if isinstance(child, (ast.Import, ast.ImportFrom)):
                        deferred.append((node.name, child.lineno))
        assert deferred == [], f"Deferred imports found in {filename}: {deferred}"


def test_search_text_is_pure_leaf_module() -> None:
    path = STORAGE_DIR / "search_text.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    stdlib = set(sys.stdlib_module_names)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in stdlib
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                assert node.module is not None
                assert node.module.split(".")[0] in stdlib
            else:
                assert node.level == 2 and node.module == "languages"
                assert [alias.name for alias in node.names] == ["fold_text"]


def test_schema_single_source_of_truth_and_reexports() -> None:
    assert schema_mod.SCHEMA is schema_ddl_mod.SCHEMA is storage.SCHEMA is SCHEMA
    assert schema_mod.SCHEMA_VERSION == schema_ddl_mod.SCHEMA_VERSION == storage.SCHEMA_VERSION == SCHEMA_VERSION == 6
    assert schema_mod.DEAD_V4_TABLES is schema_ddl_mod.DEAD_V4_TABLES is storage.DEAD_V4_TABLES is DEAD_V4_TABLES
    assert schema_mod.migrate is migrations_mod.migrate is storage.migrate is migrate

    # Every v5/v6 index and trigger appears once in SCHEMA.
    for stmt in schema_ddl_mod._V5_COMPOSITE_INDEXES:
        assert SCHEMA.count(stmt) == 1
    for _, stmt in schema_ddl_mod._V6_PERF_INDEXES:
        assert SCHEMA.count(stmt) == 1
    for trigger in schema_ddl_mod._V6_PERF_TRIGGERS:
        assert SCHEMA.count(trigger) == 1
    assert SCHEMA.count(schema_ddl_mod._V6_LOOKUP_STATS_DDL.strip()) == 1

    # Fresh SQLite database executes SCHEMA cleanly.
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(SCHEMA)
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert {
            "words",
            "cards",
            "reviews",
            "article_progress",
            "events",
            "cache",
            "lookups",
            "lookup_stats",
            "jobs",
        }.issubset(tables)
    finally:
        conn.close()


def test_v4_and_v5_in_place_migrations_preserve_rows_and_backfill(tmp_path: Path) -> None:
    # 1. v4 database with dead peripheral table and missing v6 columns/tables.
    v4_path = tmp_path / "v4.db"
    conn = sqlite3.connect(v4_path)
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
                article_slug TEXT,
                context TEXT,
                created_at TEXT NOT NULL,
                language_pair TEXT NOT NULL DEFAULT 'en-es',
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
            CREATE TABLE quiz_attempts (id INTEGER PRIMARY KEY);
            INSERT INTO words (id, lemma, term, gloss, created_at, language_pair)
            VALUES (1, 'café', 'Café', 'coffee', '2026-01-01T00:00:00+00:00', 'en-es');
            INSERT INTO cards (id, word_id, due_at)
            VALUES (10, 1, '2026-01-01T00:00:00+00:00');
            INSERT INTO reviews (card_id, rating, reviewed_at)
            VALUES (10, 'good', '2026-01-01T10:00:00+00:00');
            INSERT INTO lookups (term, lemma, gloss, at, language_pair)
            VALUES ('agua', 'agua', 'water', '2026-01-01T09:00:00+00:00', 'en-es'),
                   ('agua', 'agua', 'water', '2026-01-01T09:05:00+00:00', 'en-es');
            PRAGMA user_version = 4;
            """
        )
        conn.commit()
    finally:
        conn.close()

    store_v4 = Store(v4_path)
    try:
        assert int(store_v4.conn.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION
        tables = {
            row[0]
            for row in store_v4.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert "quiz_attempts" not in tables
        assert (tmp_path / "backups").exists()
        assert store_v4.conn.execute("SELECT language_pair FROM cards WHERE id = 10").fetchone()[0] == "en-es"
        assert store_v4.conn.execute("SELECT language_pair FROM reviews WHERE card_id = 10").fetchone()[0] == "en-es"
        search_txt = store_v4.conn.execute("SELECT search_text FROM words WHERE id = 1").fetchone()[0]
        assert "cafe" in search_txt
        assert store_v4.lookup_count("agua", language_pair="en-es") == 2
    finally:
        store_v4.close()

    # 2. v5 database migrates in place without backup.
    v5_dir = tmp_path / "v5_dir"
    v5_dir.mkdir()
    v5_path = v5_dir / "v5.db"
    conn = sqlite3.connect(v5_path)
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
                article_slug TEXT,
                context TEXT,
                created_at TEXT NOT NULL,
                language_pair TEXT NOT NULL DEFAULT 'en-es',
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
            INSERT INTO words (id, lemma, term, gloss, created_at, language_pair)
            VALUES (1, 'lune', 'lune', 'moon', '2026-01-01T00:00:00+00:00', 'en-fr');
            INSERT INTO cards (id, word_id, due_at)
            VALUES (11, 1, '2026-01-01T00:00:00+00:00');
            INSERT INTO reviews (card_id, rating, reviewed_at)
            VALUES (11, 'easy', '2026-01-01T10:00:00+00:00');
            PRAGMA user_version = 5;
            """
        )
        conn.commit()
    finally:
        conn.close()

    store_v5 = Store(v5_path)
    try:
        assert int(store_v5.conn.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION
        assert not (v5_dir / "backups").exists()
        assert store_v5.conn.execute("SELECT language_pair FROM cards WHERE id = 11").fetchone()[0] == "en-fr"
        assert store_v5.conn.execute("SELECT language_pair FROM reviews WHERE card_id = 11").fetchone()[0] == "en-fr"
        assert store_v5.list_words(search="moon", language_pair="en-fr")[0]["lemma"] == "lune"
    finally:
        store_v5.close()


def test_review_repo_store_delegation_revisions_and_backcompat_shims(tmp_path: Path) -> None:
    assert vocab_mod.UndoReviewStatus is UndoReviewStatus
    assert vocab_mod.UndoReviewResult is UndoReviewResult
    assert vocab_mod.build_word_search_text is build_word_search_text is search_text_mod.build_word_search_text

    store = Store(tmp_path / "reviews.db")
    try:
        assert isinstance(store.reviews, ReviewRepo)
        assert store.deck_revision("en-es") == 0
        assert store.vocab_revision("en-es") == 0

        word = store.add_word(term="puente", lemma="puente", gloss="bridge", language_pair="en-es")
        assert store.deck_revision("en-es") == 1
        assert store.vocab_revision("en-es") == 1

        cards = store.due_cards(language_pair="en-es")
        assert len(cards) == 1
        card_id = cards[0]["card_id"]

        r1 = store.review_card(card_id, "good")
        assert store.deck_revision("en-es") == 2
        assert store.vocab_revision("en-es") == 1
        assert store.review_count(language_pair="en-es") == 1

        r2 = store.record_review(card_id, "easy")
        assert store.deck_revision("en-es") == 3
        assert store.vocab_revision("en-es") == 1

        # Store.undo_review with_status=True typed outcomes
        missing = store.undo_review(999_999, with_status=True)
        assert missing == UndoReviewResult(status=UndoReviewStatus.NOT_FOUND, card=None)

        stale = store.undo_review(r1["review_id"], with_status=True)
        assert stale == UndoReviewResult(status=UndoReviewStatus.NOT_LATEST, card=None)
        assert store.undo_review(r1["review_id"]) is None

        restored_r2 = store.undo_review(r2["review_id"], with_status=True)
        assert restored_r2.status is UndoReviewStatus.RESTORED
        assert restored_r2.card is not None
        assert restored_r2.card["reps"] == r1["reps"]
        assert store.deck_revision("en-es") == 4
        assert store.vocab_revision("en-es") == 1

        # Direct ReviewRepo.undo_review restores and bumps deck_revision; dead shims are removed from VocabularyRepo
        assert not hasattr(store.vocab, "undo_review")
        assert not hasattr(store.vocab, "review_count")
        restored_r1 = store.reviews.undo_review(r1["review_id"], with_status=True)
        assert restored_r1.status is UndoReviewStatus.RESTORED
        assert restored_r1.card is not None
        assert restored_r1.card["reps"] == 0
        assert store.deck_revision("en-es") == 5
        assert store.vocab_revision("en-es") == 1

        # Word update bumps both vocab_revision and deck_revision
        assert store.update_word(word["id"], note="edited") is True
        assert store.vocab_revision("en-es") == 2
        assert store.deck_revision("en-es") == 6
    finally:
        store.close()


def test_vocabulary_filter_helpers_and_search_behavior(tmp_path: Path) -> None:
    store = Store(tmp_path / "filters.db")
    try:
        store.add_word(
            term="árbol",
            lemma="árbol",
            gloss="tree",
            article_slug="forest-story",
            language_pair="en-es",
        )
        store.add_word(
            term="río",
            lemma="río",
            gloss="river",
            article_slug="water-story",
            language_pair="en-es",
        )

        assert [w["lemma"] for w in store.list_words(search="arbol", language_pair="en-es")] == ["árbol"]
        assert [
            w["lemma"]
            for w in store.list_words(search="zzzz", article_slugs=["water-story"], language_pair="en-es")
        ] == ["río"]
        assert store.count_words(stage="new", language_pair="en-es") == 2
        assert store.count_words(stage="all", language_pair="en-es") == 2
        assert store.count_words(stage="nonexistent", language_pair="en-es") == 0
        assert store.list_words(search=f"tree{search_text_mod._SEARCH_DELIM}x", language_pair="en-es") == []
    finally:
        store.close()

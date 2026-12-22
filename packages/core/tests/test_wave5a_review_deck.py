"""Tests for Wave 5A: inline word editing, SQL-backed deck search/pagination, and review counts."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api import create_app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.runtime import App  # noqa: E402


@pytest.fixture()
def wave5a_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for var in (
        "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL",
        "LOOKUP_LLM_BASE_URL", "LOOKUP_LLM_API_KEY", "LOOKUP_LLM_MODEL",
        "WEAVE_LLM_BASE_URL", "WEAVE_LLM_API_KEY", "WEAVE_LLM_MODEL",
        "TYPESAFE_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)

    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir)
    application = App(settings)
    fastapi_app = create_app(application)
    client = TestClient(fastapi_app, headers={"X-Diglota-Request": "1"})
    try:
        yield application, client
    finally:
        client.close()
        application.jobs.stop()
        application.store.close()


def test_patch_word_updates_fields_and_preserves_fsrs_card_state(wave5a_client):
    application, client = wave5a_client
    saved = application.store.add_word(
        term="amanecer",
        lemma="amanecer",
        gloss="dawn",
        pos="noun",
        context="Al amanecer salimos.",
        note="initial note",
    )
    word_id = saved["id"]

    # Seed non-default FSRS state on the recall card.
    past = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds")
    future = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(timespec="seconds")
    with application.store.write() as conn:
        conn.execute(
            """UPDATE cards
                  SET stability = 8.4, difficulty = 4.9, state = 'review',
                      interval_days = 7.0, reps = 5, lapses = 1,
                      last_review = ?, due_at = ?
                WHERE word_id = ?""",
            (past, future, word_id),
        )

    resp = client.patch(
        f"/api/word/{word_id}",
        json={
            "gloss": "dawn, daybreak",
            "pos": "verb / noun",
            "context": "Al amanecer el cielo estaba despejado.",
            "note": "Also used as a verb: to wake up at dawn",
        },
    )
    assert resp.status_code == 200
    updated = resp.json()["word"]
    assert updated["id"] == word_id
    assert updated["gloss"] == "dawn, daybreak"
    assert updated["pos"] == "verb / noun"
    assert updated["context"] == "Al amanecer el cielo estaba despejado."
    assert updated["note"] == "Also used as a verb: to wake up at dawn"

    # FSRS scheduling columns must remain completely unchanged.
    assert updated["stability"] == pytest.approx(8.4)
    assert updated["difficulty"] == pytest.approx(4.9)
    assert updated["state"] == "review"
    assert updated["interval_days"] == pytest.approx(7.0)
    assert updated["reps"] == 5
    assert updated["lapses"] == 1
    assert updated["due_at"] == future

    # Clearing note via empty string sets it to None.
    cleared = client.patch(f"/api/word/{word_id}", json={"note": "   "})
    assert cleared.status_code == 200
    assert cleared.json()["word"]["note"] is None

    # Non-existent word returns HTTP 404.
    missing = client.patch("/api/word/999999", json={"gloss": "nope"})
    assert missing.status_code == 404


def test_sql_backed_words_search_and_pagination_beyond_2000_rows(wave5a_client):
    application, client = wave5a_client

    # Insert an older target word plus > 2000 newer rows directly to verify SQL-side filtering.
    old_ts = "2025-01-01T00:00:00+00:00"
    new_ts = "2026-01-01T00:00:00+00:00"
    with application.store.write() as conn:
        cur = conn.execute(
            """INSERT INTO words (lemma, term, gloss, pos, note, context, article_slug, created_at, language_pair)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'en-es')""",
            (
                "canción antigua",
                "canción antigua",
                "ancient song",
                "noun",
                "accented note: corazón",
                "Cantaban una canción antigua en la plaza.",
                "crónicas-del-sur",
                old_ts,
            ),
        )
        old_id = cur.lastrowid
        conn.execute(
            "INSERT INTO cards (word_id, kind, state, due_at) VALUES (?, 'recall', 'new', ?)",
            (old_id, old_ts),
        )

        # Insert 2050 newer filler words.
        word_rows = [
            (f"filler-{i}", f"filler-{i}", f"meaning {i}", "noun", None, None, None, new_ts, "en-es")
            for i in range(2050)
        ]
        conn.executemany(
            """INSERT INTO words (lemma, term, gloss, pos, note, context, article_slug, created_at, language_pair)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            word_rows,
        )

    # Accent-insensitive search finds the older word beyond the 2000-row cap.
    by_term = client.get("/api/words", params={"search": "CANCION antigua", "include_preview": "false"})
    assert by_term.status_code == 200
    data = by_term.json()
    assert data["total"] == 2051
    assert data["matched"] == 1
    assert len(data["words"]) == 1
    assert data["words"][0]["id"] == old_id

    # Search also matches note (accent-insensitive) and context.
    by_note = client.get("/api/words", params={"search": "corazon", "include_preview": "false"})
    assert by_note.status_code == 200
    assert by_note.json()["matched"] == 1
    assert by_note.json()["words"][0]["id"] == old_id

    # Paginated loading via limit and offset.
    page1 = client.get("/api/words", params={"limit": 50, "offset": 0, "include_preview": "false"}).json()
    page2 = client.get("/api/words", params={"limit": 50, "offset": 50, "include_preview": "false"}).json()
    assert page1["total"] == 2051
    assert page1["matched"] == 2051
    assert page1["limit"] == 50
    assert page1["offset"] == 0
    assert len(page1["words"]) == 50
    assert len(page2["words"]) == 50
    assert {w["id"] for w in page1["words"]}.isdisjoint({w["id"] for w in page2["words"]})


def test_review_and_status_expose_new_ready_and_total_words(wave5a_client):
    application, client = wave5a_client

    # Empty deck -> 0 total_words, 0 due, 0 new_ready.
    empty_review = client.get("/api/review").json()
    assert empty_review["cards"] == []
    assert empty_review["due"] == 0
    assert empty_review["new_ready"] == 0
    assert empty_review["total_words"] == 0

    empty_status = client.get("/api/status").json()
    assert empty_status["words"] == 0
    assert empty_status["due"] == 0
    assert empty_status["new_ready"] == 0

    # Add two new words and one reviewed future word.
    w1 = application.store.add_word(term="madrugada", lemma="madrugada", gloss="dawn")
    w2 = application.store.add_word(term="velada", lemma="velada", gloss="evening")
    w3 = application.store.add_word(term="trasnochar", lemma="trasnochar", gloss="stay up late")

    future = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(timespec="seconds")
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
    with application.store.write() as conn:
        # w2 is reviewed and scheduled in the future -> neither due nor new_ready.
        conn.execute(
            "UPDATE cards SET reps = 2, state = 'review', due_at = ? WHERE word_id = ?",
            (future, w2["id"]),
        )
        # w3 is reviewed and overdue -> due=1.
        conn.execute(
            "UPDATE cards SET reps = 1, state = 'review', due_at = ? WHERE word_id = ?",
            (past, w3["id"]),
        )

    review = client.get("/api/review").json()
    assert review["total_words"] == 3
    assert review["due"] == 1
    assert review["new_ready"] == 1
    assert len(review["cards"]) == 2  # w3 (due) + w1 (new)

    status = client.get("/api/status").json()
    assert status["words"] == 3
    assert status["due"] == 1
    assert status["new_ready"] == 1


def test_words_server_side_stage_filtering_and_full_deck_stage_counts(wave5a_client):
    application, client = wave5a_client

    old_ts = "2025-01-01T00:00:00+00:00"
    new_ts = "2026-01-01T00:00:00+00:00"
    with application.store.write() as conn:
        # Insert 3 older words in mature, young, and learning stages so they fall past page 1.
        stage_specs = [
            ("maduro", "mature word", "review", 30.0, 6),
            ("joven", "young word", "review", 5.0, 2),
            ("aprendiz", "learning word", "learning", 0.5, 1),
        ]
        stage_ids = {}
        for lemma, gloss, state, interval_days, reps in stage_specs:
            cur = conn.execute(
                """INSERT INTO words (lemma, term, gloss, pos, created_at, language_pair)
                   VALUES (?, ?, ?, 'noun', ?, 'en-es')""",
                (lemma, lemma, gloss, old_ts),
            )
            wid = cur.lastrowid
            stage_ids[lemma] = wid
            conn.execute(
                """INSERT INTO cards (word_id, kind, state, interval_days, reps, due_at)
                   VALUES (?, 'recall', ?, ?, ?, ?)""",
                (wid, state, interval_days, reps, old_ts),
            )

        # Insert 120 newer 'new' words so page 1 (limit=50) contains only 'new' words.
        for i in range(120):
            cur = conn.execute(
                """INSERT INTO words (lemma, term, gloss, pos, created_at, language_pair)
                   VALUES (?, ?, ?, 'noun', ?, 'en-es')""",
                (f"nuevo-{i}", f"nuevo-{i}", f"new word {i}", new_ts),
            )
            conn.execute(
                "INSERT INTO cards (word_id, kind, state, due_at) VALUES (?, 'recall', 'new', ?)",
                (cur.lastrowid, new_ts),
            )

    # Page 1 without stage filter still reports full-deck stage counts across all 123 words.
    page1 = client.get("/api/words", params={"limit": 50, "offset": 0, "include_preview": "false"}).json()
    assert page1["total"] == 123
    assert page1["matched"] == 123
    assert len(page1["words"]) == 50
    assert all(w["stage"] == "new" for w in page1["words"])
    assert page1["stages"] == {"new": 120, "learning": 1, "young": 1, "mature": 1}

    # Filtering by a stage absent from page 1 returns the matching rows directly on page 1.
    mature = client.get(
        "/api/words", params={"stage": "mature", "limit": 50, "offset": 0, "include_preview": "false"}
    ).json()
    assert mature["matched"] == 1
    assert [w["id"] for w in mature["words"]] == [stage_ids["maduro"]]
    assert mature["stages"] == {"new": 120, "learning": 1, "young": 1, "mature": 1}

    young = client.get(
        "/api/words", params={"stage": "young", "limit": 50, "offset": 0, "include_preview": "false"}
    ).json()
    assert young["matched"] == 1
    assert [w["id"] for w in young["words"]] == [stage_ids["joven"]]

    learning = client.get(
        "/api/words", params={"stage": "learning", "limit": 50, "offset": 0, "include_preview": "false"}
    ).json()
    assert learning["matched"] == 1
    assert [w["id"] for w in learning["words"]] == [stage_ids["aprendiz"]]

    # Combining search and stage keeps stage counts scoped to the search query.
    combo = client.get(
        "/api/words", params={"search": "word", "stage": "young", "limit": 50, "offset": 0, "include_preview": "false"}
    ).json()
    assert combo["matched"] == 1
    assert combo["stages"] == {"new": 120, "learning": 1, "young": 1, "mature": 1}


def test_search_text_migration_backfill_write_sync_boundaries_and_fallback(tmp_path: Path):
    import sqlite3

    from app.storage.schema import SCHEMA_VERSION
    from app.store import Store

    # 1. Create a legacy v6 database missing the words.search_text column.
    db_path = tmp_path / "legacy_v6.db"
    raw = sqlite3.connect(db_path)
    raw.executescript(
        """
        CREATE TABLE words (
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
            created_at         TEXT NOT NULL,
            language_pair      TEXT NOT NULL DEFAULT 'en-es',
            UNIQUE (language_pair, lemma)
        );
        CREATE TABLE cards (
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
        CREATE TABLE reviews (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            card_id     INTEGER NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
            rating      TEXT NOT NULL,
            reviewed_at TEXT NOT NULL,
            elapsed_ms  INTEGER DEFAULT 0,
            prev_state  TEXT
        );
        CREATE TABLE article_progress (
            language_pair  TEXT NOT NULL DEFAULT 'en-es',
            slug           TEXT NOT NULL,
            position       REAL NOT NULL DEFAULT 0,
            completed_at   TEXT,
            last_opened_at TEXT,
            seconds_spent  INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (language_pair, slug)
        );
        CREATE TABLE events (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            at            TEXT NOT NULL,
            kind          TEXT NOT NULL,
            slug          TEXT,
            amount        REAL NOT NULL DEFAULT 0,
            language_pair TEXT NOT NULL DEFAULT 'en-es'
        );
        CREATE TABLE cache (
            key        TEXT PRIMARY KEY,
            value      TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE lookups (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            term          TEXT NOT NULL,
            lemma         TEXT,
            gloss         TEXT,
            article_slug  TEXT,
            context       TEXT,
            at            TEXT NOT NULL,
            language_pair TEXT NOT NULL DEFAULT 'en-es'
        );
        CREATE TABLE jobs (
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
        PRAGMA user_version = 6;
        """
    )
    raw.execute(
        """INSERT INTO words (lemma, term, gloss, pos, note, created_at, language_pair)
           VALUES ('canción', 'canción', '100% pure_song', 'noun', 'de corazón', '2026-01-01T00:00:00+00:00', 'en-es')"""
    )
    raw.commit()
    raw.close()

    store = Store(db_path)
    try:
        assert int(store.conn.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION
        cols = {row[1] for row in store.conn.execute("PRAGMA table_info(words)").fetchall()}
        assert "search_text" in cols
        backfilled = store.conn.execute("SELECT search_text FROM words WHERE lemma = 'canción'").fetchone()[0]
        assert backfilled is not None
        assert "cancion" in backfilled
        assert "corazon" in backfilled

        # Accent-insensitive and literal wildcard matching via instr().
        assert len(store.list_words(search="CANCION", include_preview=False)) == 1
        assert len(store.list_words(search="100% pure_song", include_preview=False)) == 1
        assert len(store.list_words(search="100x pureysong", include_preview=False)) == 0

        # add_word populates search_text and strips it from the returned dict.
        added = store.add_word(term="alpha", lemma="alpha", gloss="beta", note="initial")
        assert "search_text" not in added
        fetched = store.get_word(added["id"])
        assert fetched is not None and "search_text" not in fetched

        # Substrings must not match across column boundaries or match delimiter.
        assert store.list_words(search="alphabeta", include_preview=False) == []
        assert store.list_words(search="alpha\x1fbeta", include_preview=False) == []

        # update_word refreshes search_text atomically.
        assert store.update_word(added["id"], gloss="gamma", note="árbol") is True
        assert [w["id"] for w in store.list_words(search="arbol", include_preview=False)] == [added["id"]]
        assert store.list_words(search="beta", include_preview=False) == []

        # Raw SQL row with NULL search_text falls back to diglot_fold LIKE.
        with store.write() as conn:
            conn.execute(
                """INSERT INTO words (lemma, term, gloss, created_at, language_pair, search_text)
                   VALUES ('sueño', 'sueño', 'dream', '2026-01-02T00:00:00+00:00', 'en-es', NULL)"""
            )
        fallback_hits = store.list_words(search="sueno", include_preview=False)
        assert [w["lemma"] for w in fallback_hits] == ["sueño"]
    finally:
        store.close()


def test_migrated_words_search_triggers_zero_diglot_fold_udf_calls(wave5a_client):
    from app.languages import fold_text

    application, client = wave5a_client
    for idx in range(30):
        application.store.add_word(
            term=f"palabra-{idx}",
            lemma=f"palabra-{idx}",
            gloss=f"meaning {idx}",
            note="corazón especial" if idx == 17 else f"note {idx}",
        )

    udf_calls = 0

    def counting_fold(value):
        nonlocal udf_calls
        udf_calls += 1
        return fold_text(str(value)) if value is not None else ""

    application.store.conn.create_function("diglot_fold", 1, counting_fold, deterministic=True)

    resp = client.get("/api/words", params={"search": "corazon", "include_preview": "false"})
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["matched"] == 1
    assert payload["words"][0]["lemma"] == "palabra-17"
    assert "search_text" not in payload["words"][0]
    assert udf_calls == 0, f"expected 0 diglot_fold UDF calls, got {udf_calls}"



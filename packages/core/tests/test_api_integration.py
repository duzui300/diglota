"""End-to-end API integration, security hardening, reliability, and hot-path invariant tests."""

from __future__ import annotations

import csv
import io
import json
import sys
import threading
import time
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import fetch, ingest, srs
from app import library as library_mod
from app.api import create_app
from app.config import Settings
from app.jobs import DONE, HISTORY_LIMIT, JobManager
from app.llm import LLMClient, LLMError
from app.runtime import App
from app.store import Store

SAMPLE_ARTICLE = """### Article Identification & Preview

- **Article Title:** How Memory Builds Language
- **Author:** Elena Morales
- **Direct URL:** https://example.com/memory-language
- **Preview:** Reading in two languages strengthens recall.

# How Memory Builds Language

**By Elena Morales**

Every reader notices that **el idioma** (*the language*) becomes clearer when phrases repeat
naturally. La memoria guarda cada palabra nueva sin esfuerzo cuando el contexto ayuda.

With enough chapters, **la cuestión** (*the question*) stops being translation and turns into
comprehension. Los lectores reconocen patrones y disfrutan la lectura cada día.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **el idioma** (*the language*)
1. El idioma cambia con el uso.

- **la cuestión** (*the question*)
1. La cuestión principal es la práctica.

**Grammar Breakdown**

1. **Present Tense:**
- *Example:* "La memoria guarda cada palabra."
- *Explanation:* Regular -ar verbs use -a for third-person singular.
"""


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for var in (
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "LOOKUP_LLM_BASE_URL",
        "LOOKUP_LLM_API_KEY",
        "LOOKUP_LLM_MODEL",
        "WEAVE_LLM_BASE_URL",
        "WEAVE_LLM_API_KEY",
        "WEAVE_LLM_MODEL",
    ):
        monkeypatch.delenv(var, raising=False)

    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)

    (corpus_dir / "memory-language.md").write_text(SAMPLE_ARTICLE, encoding="utf-8")
    (corpus_dir / "second-lesson.md").write_text(
        SAMPLE_ARTICLE.replace("How Memory Builds Language", "Second Lesson on Reading"),
        encoding="utf-8",
    )

    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir)
    application = App(settings)
    application.library.refresh()
    fastapi_app = create_app(application)
    client = TestClient(fastapi_app)
    try:
        yield application, client
    finally:
        client.close()
        application.jobs.stop()
        application.store.close()


def test_core_endpoints_and_static_js_mime(isolated_env):
    _application, client = isolated_env

    status = client.get("/api/status")
    assert status.status_code == 200
    status_data = status.json()
    assert status_data["articles"] == 2
    assert status_data["words"] == 0
    assert status_data["language"]["id"] == "en-es"

    lib_resp = client.get("/api/library")
    assert lib_resp.status_code == 200
    articles = lib_resp.json()["articles"]
    assert len(articles) == 2
    slug = articles[0]["slug"]

    art_resp = client.get(f"/api/article/{slug}")
    assert art_resp.status_code == 200
    art_data = art_resp.json()
    assert art_data["slug"] == slug
    assert art_data["blocks"]
    assert "coverage" in art_data

    lookup = client.post(
        "/api/word/lookup",
        json={"term": "cuestion", "slug": slug},
        headers={"X-Diglota-Request": "1"},
    )
    assert lookup.status_code == 200
    lookup_data = lookup.json()
    assert lookup_data["gloss"] == "the question"

    saved = client.post(
        "/api/word/save",
        json={"term": "idioma", "lemma": "idioma", "gloss": "language", "article_slug": slug},
        headers={"X-Diglota-Request": "1"},
    )
    assert saved.status_code == 200
    assert saved.json()["total"] == 1

    words_resp = client.get("/api/words")
    assert words_resp.status_code == 200
    word_rows = words_resp.json()["words"]
    assert len(word_rows) == 1
    assert "preview" in word_rows[0]

    settings_resp = client.get("/api/settings")
    assert settings_resp.status_code == 200
    assert "llm" in settings_resp.json()

    js_resp = client.get("/static/js/main.js")
    assert js_resp.status_code == 200
    assert js_resp.headers["content-type"].startswith("text/javascript")

    mjs_resp = client.get("/static/vendor/kokoro/ort-wasm-simd-threaded.jsep.mjs")
    assert mjs_resp.status_code == 200
    assert mjs_resp.headers["content-type"].startswith("text/javascript")

    wasm_resp = client.get("/static/vendor/espeak-phonemizer/engine/espeak-ng.wasm")
    assert wasm_resp.status_code == 200
    assert wasm_resp.headers["content-type"].startswith("application/wasm")


def test_jobs_stream_sends_initial_snapshot_and_closes(isolated_env):
    application, client = isolated_env
    timer = threading.Timer(0.08, application.jobs.stop)
    timer.start()
    try:
        with client.stream("GET", "/api/jobs/stream") as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers["content-type"]
            first_data = next(line for line in resp.iter_lines() if line.startswith("data:"))
            payload = json.loads(first_data[5:].strip())
            assert payload["type"] == "snapshot"
            assert isinstance(payload["jobs"], list)
    finally:
        timer.cancel()


def test_csrf_guard_blocks_cross_origin_and_bare_null_origin(isolated_env):
    _, client = isolated_env
    body = {"term": "memoria", "gloss": "memory"}

    evil = client.post("/api/word/save", json=body, headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403

    bad_referer = client.post(
        "/api/word/save", json=body, headers={"Referer": "https://evil.example/phish"}
    )
    assert bad_referer.status_code == 403

    bare_null = client.post("/api/word/save", json=body, headers={"Origin": "null"})
    assert bare_null.status_code == 403

    upper_null = client.post("/api/word/save", json=body, headers={"Origin": "NULL"})
    assert upper_null.status_code == 403

    marked_null = client.post(
        "/api/word/save",
        json=body,
        headers={"Origin": "null", "X-Diglota-Request": "1"},
    )
    assert marked_null.status_code == 200

    loopback = client.post(
        "/api/word/save",
        json={"term": "lectura", "gloss": "reading"},
        headers={"Origin": "http://127.0.0.1:8000"},
    )
    assert loopback.status_code == 200


def test_word_lookup_requires_post_and_blocks_cross_origin_csrf(isolated_env):
    application, client = isolated_env
    llm_calls: list[str] = []

    class _CountingTutor:
        def gloss_word(self, word: str, sentence: str = "", article_title: str = "") -> dict:
            llm_calls.append(word)
            return {"term": word, "lemma": word.lower(), "gloss": "canary gloss", "pos": "noun"}

    application.tutor = _CountingTutor()

    def _counts() -> tuple[int, int]:
        lookups_count = application.store.conn.execute("SELECT COUNT(*) FROM lookups").fetchone()[0]
        cache_count = application.store.conn.execute("SELECT COUNT(*) FROM cache").fetchone()[0]
        return int(lookups_count), int(cache_count)

    # Cross-origin GET must be rejected with 405 and cause zero side effects.
    get_resp = client.get(
        "/api/word/lookup",
        params={"term": "canaryterm", "sentence": "Canary context", "fresh": "true", "deep": "true"},
        headers={
            "Origin": "https://evil.example",
            "Referer": "https://evil.example/",
            "Sec-Fetch-Site": "cross-site",
        },
    )
    assert get_resp.status_code == 405
    assert _counts() == (0, 0)
    assert llm_calls == []

    # Cross-origin POST with non-loopback Origin must be blocked with 403 and zero side effects.
    evil_origin = client.post(
        "/api/word/lookup",
        json={"term": "canaryterm", "sentence": "Canary context", "fresh": True, "deep": True},
        headers={"Origin": "https://evil.example"},
    )
    assert evil_origin.status_code == 403
    assert _counts() == (0, 0)
    assert llm_calls == []

    # Cross-origin POST with non-loopback Referer must be blocked with 403 and zero side effects.
    evil_referer = client.post(
        "/api/word/lookup",
        json={"term": "canaryterm", "sentence": "Canary context", "fresh": True, "deep": True},
        headers={"Referer": "https://evil.example/phish"},
    )
    assert evil_referer.status_code == 403
    assert _counts() == (0, 0)
    assert llm_calls == []

    # Empty/whitespace term returns 422 with zero side effects.
    empty_term = client.post(
        "/api/word/lookup",
        json={"term": "   ", "sentence": "Canary context"},
        headers={"Origin": "http://127.0.0.1:8000", "X-Diglota-Request": "1"},
    )
    assert empty_term.status_code == 422
    assert _counts() == (0, 0)
    assert llm_calls == []

    # Same-origin loopback POST succeeds, calls the lookup tutor, and logs the lookup.
    ok_resp = client.post(
        "/api/word/lookup",
        json={"term": "canaryterm", "sentence": "Canary context", "fresh": True, "deep": True},
        headers={"Origin": "http://127.0.0.1:8000", "X-Diglota-Request": "1"},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["gloss"] == "canary gloss"
    assert llm_calls == ["canaryterm"]
    lookups_count, cache_count = _counts()
    assert lookups_count == 1
    assert cache_count >= 1


def test_export_csv_neutralizes_leading_whitespace_and_newline_formulas(isolated_env):
    _, client = isolated_env
    saved = client.post(
        "/api/word/save",
        json={
            "term": "canaryword",
            "gloss": "\n=1+1",
            "pos": "noun",
            "context": " =1+1",
        },
        headers={"X-Diglota-Request": "1"},
    )
    assert saved.status_code == 200

    export_resp = client.get("/api/export.csv")
    assert export_resp.status_code == 200
    rows = list(csv.reader(io.StringIO(export_resp.text)))
    target_row = next(row for row in rows[1:] if row[0] == "canaryword")
    assert target_row[1] == "'\n=1+1"
    assert target_row[3] == "' =1+1"


def test_settings_clears_api_key_when_endpoint_host_changes(isolated_env):
    application, client = isolated_env
    headers = {"X-Diglota-Request": "1"}

    first = client.post(
        "/api/settings",
        json={
            "llm_base_url": "https://provider-a.example/v1",
            "llm_api_key": "sk-secret-provider-a-1234",
            "llm_model": "model-a",
            "lookup_llm_base_url": "https://lookup-a.example/v1",
            "lookup_llm_api_key": "sk-secret-lookup-a-5678",
            "lookup_llm_model": "fast-a",
        },
        headers=headers,
    )
    assert first.status_code == 200
    assert first.json()["llm"]["key_set"] is True
    assert first.json()["lookup_llm"]["key_set"] is True

    # Same host with a different path keeps the existing key.
    same_host = client.post(
        "/api/settings",
        json={"llm_base_url": "https://provider-a.example/v2"},
        headers=headers,
    )
    assert same_host.status_code == 200
    assert same_host.json()["llm"]["key_set"] is True

    # Switching to a different host without supplying a new key clears the saved key.
    switched = client.post(
        "/api/settings",
        json={
            "llm_base_url": "https://provider-b.example/v1",
            "lookup_llm_base_url": "https://lookup-b.example/v1",
        },
        headers=headers,
    )
    assert switched.status_code == 200
    data = switched.json()
    assert data["llm"]["key_set"] is False
    assert data["lookup_llm"]["key_set"] is False
    assert application.settings.llm_api_key == ""
    assert application.settings.lookup_llm_api_key == ""
    assert "llm_api_key" not in application.settings.saved()
    assert "lookup_llm_api_key" not in application.settings.saved()


@pytest.mark.parametrize(
    "url",
    [
        "http://[::ffff:127.0.0.1]/",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://[::ffff:10.0.0.1]/",
        "http://2130706433/",
        "http://0x7f000001/",
        "http://0177.0.0.1/",
        "http://127.1/",
    ],
)
def test_ssrf_blocks_ipv4_mapped_ipv6_and_nonstandard_numeric_literals(url):
    with pytest.raises(fetch.FetchError):
        fetch._validate_public_url(url, resolve_dns=False)


def test_ssrf_allows_public_hostname_in_proxy_mode():
    parsed = fetch._validate_public_url("https://example.com/article", resolve_dns=False)
    assert parsed.hostname == "example.com"


def test_llm_client_handles_http_200_error_and_empty_choices(monkeypatch):
    def respond_with(payload: dict):
        def fake_urlopen(request, timeout=None):
            return io.BytesIO(json.dumps(payload).encode())

        monkeypatch.setattr("app.llm.urllib.request.urlopen", fake_urlopen)
        return LLMClient("https://example.invalid/v1", "k", "m", max_attempts=1)

    client_err = respond_with({"error": {"message": "upstream overloaded"}})
    with pytest.raises(LLMError, match="upstream overloaded"):
        client_err.complete("hello")

    client_empty = respond_with({"choices": []})
    with pytest.raises(LLMError, match="missing choices"):
        client_empty.complete("hello")


def test_job_manager_trim_prunes_evicted_rows_from_sqlite(tmp_path):
    store = Store(tmp_path / "jobs.db")
    mgr = JobManager(workers=1, store=store)
    try:
        total = HISTORY_LIMIT + 5
        ids: list[str] = []
        for idx in range(total):
            job = mgr.submit(kind="test", title=f"job-{idx}", work=lambda p, idx=idx: {"n": idx})
            ids.append(job.id)
            deadline = time.time() + 10.0
            while time.time() < deadline and mgr.get(job.id) is not None and mgr.get(job.id).status != DONE:
                time.sleep(0.005)
        mgr._trim()
        row_count = store.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        assert row_count <= HISTORY_LIMIT
    finally:
        mgr.stop()
        store.close()


def test_ingest_parallel_chunk_exception_raises_import_error(monkeypatch, tmp_path):
    class FakeTutor:
        client = types.SimpleNamespace(model="test-model", is_local=False, api_key="k")

    call_count = 0

    def flaky_weave(tutor, *, chunk, focus, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return ingest.WovenChunk(
                paragraphs=[
                    "El idioma es claro y la memoria ayuda. The language is clear and memory helps."
                ]
            )
        raise RuntimeError("socket reset mid-chunk")

    monkeypatch.setattr(ingest, "weave_chunk", flaky_weave)
    monkeypatch.setattr(
        ingest, "choose_focus_vocabulary", lambda *a, **k: [{"es": "idioma", "en": "language"}]
    )
    monkeypatch.setattr(ingest, "fetch_url", lambda *a, **k: ("<html></html>", "https://example.com/a"))
    long_para = "Reading extensively in two languages builds lasting fluency and comprehension. " * 45
    monkeypatch.setattr(
        ingest,
        "extract_article",
        lambda html: {
            "title": "Two Chunks",
            "byline": None,
            "blocks": [{"kind": "p", "text": long_para}, {"kind": "p", "text": long_para}],
            "words": 900,
            "dropped_citations": 0,
        },
    )

    settings = types.SimpleNamespace(proxy=None, library_dir=tmp_path, active_pair="en-es")
    with pytest.raises(ingest.ImportError_, match="weaving passage 2 failed"):
        ingest.import_article(url="https://example.com/a", settings=settings, tutor=FakeTutor())
    assert list(tmp_path.glob("*.md")) == []


def test_performance_invariants(isolated_env, monkeypatch):
    application, _ = isolated_env

    parse_calls = 0
    real_safe_parse = library_mod._safe_parse

    def counting_parse(path: Path):
        nonlocal parse_calls
        parse_calls += 1
        return real_safe_parse(path)

    monkeypatch.setattr(library_mod, "_safe_parse", counting_parse)
    application.library.refresh()
    assert parse_calls == 0, "warm refresh must not re-parse unchanged files"

    target_file = application.settings.corpus_dir / "memory-language.md"
    target_file.write_text(SAMPLE_ARTICLE + "\nExtra sentence in English.\n", encoding="utf-8")
    application.library.refresh()
    assert parse_calls == 1, "only the modified file should be re-parsed"

    application.store.add_word(term="memoria", lemma="memoria", gloss="memory")

    preview_calls = 0
    real_preview = srs.preview

    def counting_preview(state):
        nonlocal preview_calls
        preview_calls += 1
        return real_preview(state)

    monkeypatch.setattr(srs, "preview", counting_preview)
    fast_rows = application.store.list_words(include_preview=False)
    assert fast_rows and "preview" not in fast_rows[0]
    assert preview_calls == 0

    full_rows = application.store.list_words(include_preview=True)
    assert full_rows and "preview" in full_rows[0]
    assert preview_calls == len(full_rows)

    art = application.library.all()[0].article
    assert art.stats() == art.stats()
    assert art._stats_cache is not None
    assert art.focus_pairs() == art.focus_pairs()
    assert art._focus_pairs_cache is not None


def test_llm_error_handler_returns_502(isolated_env):
    application, client = isolated_env

    class FailingTutor:
        def explain(self, **_kwargs):
            raise LLMError("upstream gateway timed out")

    application.tutor = FailingTutor()
    resp = client.post(
        "/api/explain",
        json={"text": "el idioma", "sentence": "El idioma cambia."},
        headers={"X-Diglota-Request": "1"},
    )
    assert resp.status_code == 502
    assert "upstream gateway timed out" in resp.json()["detail"]


def test_schema_v4_to_v5_migration_preserves_core_data_and_drops_dead_tables(tmp_path: Path):
    import sqlite3

    from app.storage.schema import DEAD_V4_TABLES, SCHEMA_VERSION

    db_path = tmp_path / "v4.db"
    conn = sqlite3.connect(db_path)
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
        CREATE TABLE article_progress (
            language_pair TEXT NOT NULL DEFAULT 'en-es',
            slug TEXT NOT NULL,
            position REAL NOT NULL DEFAULT 0,
            completed_at TEXT,
            last_opened_at TEXT,
            seconds_spent INTEGER NOT NULL DEFAULT 0,
            credited_to REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (language_pair, slug)
        );
        CREATE TABLE events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            at TEXT NOT NULL,
            kind TEXT NOT NULL,
            slug TEXT,
            amount REAL NOT NULL DEFAULT 0,
            language_pair TEXT NOT NULL DEFAULT 'en-es'
        );
        CREATE TABLE cache (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            created_at TEXT NOT NULL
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
        CREATE TABLE jobs (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            status TEXT NOT NULL,
            step TEXT NOT NULL DEFAULT '',
            done INTEGER NOT NULL DEFAULT 0,
            total INTEGER NOT NULL DEFAULT 0,
            detail TEXT NOT NULL DEFAULT '',
            error TEXT,
            result TEXT,
            created_at TEXT NOT NULL,
            finished_at TEXT,
            language_pair TEXT NOT NULL DEFAULT 'en-es'
        );
        CREATE TABLE quiz_attempts (id INTEGER PRIMARY KEY);
        CREATE TABLE exposure (day TEXT NOT NULL);
        CREATE TABLE scaffolding (id INTEGER PRIMARY KEY);
        CREATE TABLE quotes (id INTEGER PRIMARY KEY);
        CREATE TABLE challenges (id INTEGER PRIMARY KEY);
        CREATE TABLE writings (id INTEGER PRIMARY KEY);
        CREATE TABLE revisions (id INTEGER PRIMARY KEY);

        INSERT INTO words (lemma, term, gloss, created_at, language_pair)
        VALUES ('idioma', 'el idioma', 'language', '2026-01-01T00:00:00+00:00', 'en-es');
        INSERT INTO cards (word_id, due_at) VALUES (1, '2026-01-01T00:00:00+00:00');
        INSERT INTO article_progress (language_pair, slug, position, completed_at, last_opened_at, seconds_spent, credited_to)
        VALUES ('en-es', 'memory-language', 1.0, '2026-01-02T00:00:00+00:00', '2026-01-02T00:00:00+00:00', 90, 1.0);
        INSERT INTO lookups (term, lemma, gloss, at, language_pair)
        VALUES ('cuestión', 'cuestión', 'question', '2026-01-02T00:00:00+00:00', 'en-es');
        PRAGMA user_version = 4;
        """
    )
    conn.commit()
    conn.close()

    store = Store(db_path)
    try:
        assert store.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        backups = list((tmp_path / "backups").glob("v4-legacy-v4-*.db"))
        assert len(backups) == 1

        tables = {
            row[0]
            for row in store.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert tables == {
            "words", "cards", "reviews", "article_progress",
            "events", "cache", "lookups", "lookup_stats", "jobs",
        }
        assert not (tables & set(DEAD_V4_TABLES))
        assert store.word_count(language_pair="en-es") == 1
        assert store.progress_for("memory-language")["completed_at"] == "2026-01-02T00:00:00+00:00"
        assert store.lookup_count("cuestión") == 1
    finally:
        store.close()

    reopened = Store(db_path)
    try:
        assert reopened.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert len(list((tmp_path / "backups").glob("v4-legacy-v4-*.db"))) == 1
        assert reopened.word_count(language_pair="en-es") == 1
    finally:
        reopened.close()


def test_lightweight_stats_endpoint_and_removed_routes(isolated_env):
    application, client = isolated_env
    headers = {"X-Diglota-Request": "1"}

    entries = application.library.all(pair_id="en-es")
    assert len(entries) == 2
    first_slug = entries[0].article.slug
    second_slug = entries[1].article.slug
    first_target_words = entries[0].article.stats()["target_words"]
    second_target_words = entries[1].article.stats()["target_words"]

    client.post(
        f"/api/article/{first_slug}/progress",
        json={"position": 1.0, "seconds": 60, "completed": True},
        headers=headers,
    )
    client.post(
        f"/api/article/{second_slug}/progress",
        json={"position": 0.5, "seconds": 30, "completed": False},
        headers=headers,
    )
    saved_word = client.post(
        "/api/word/save",
        json={"term": "idioma", "lemma": "idioma", "gloss": "language", "article_slug": first_slug},
        headers=headers,
    ).json()["word"]
    card_id = application.store.conn.execute(
        "SELECT id FROM cards WHERE word_id = ?", (saved_word["id"],)
    ).fetchone()[0]
    application.store.review_card(card_id, "good")
    with application.store.write() as conn:
        conn.execute(
            "UPDATE cards SET due_at = '2020-01-01T00:00:00+00:00' WHERE id = ?",
            (card_id,),
        )
    for _ in range(3):
        application.store.log_lookup(
            term="memoria", lemma="memoria", gloss="memory", article_slug=first_slug
        )

    resp = client.get("/api/stats")
    assert resp.status_code == 200
    data = resp.json()
    assert data["articles_total"] == 2
    assert data["articles_finished"] == 1
    assert data["articles_started"] == 1
    assert data["target_words_read"] == first_target_words + round(second_target_words * 0.5)
    assert data["words_saved"] == 1
    assert data["due_today"] == 1
    assert data["streak_days"] >= 1
    assert set(data["stages"]) == {"new", "learning", "young", "mature"}
    assert len(data["activity_30d"]) == 30
    assert data["activity_30d"][-1]["reads"] >= 2
    assert data["activity_30d"][-1]["reviews"] == 1
    assert [row["lemma"] for row in data["frequent_lookups"]] == ["memoria"]
    assert len(data["articles"]) == 2
    by_slug = {row["slug"]: row for row in data["articles"]}
    assert by_slug[first_slug]["completed"] is True
    assert by_slug[first_slug]["scroll_pct"] == 1.0
    assert by_slug[second_slug]["completed"] is False
    assert by_slug[second_slug]["scroll_pct"] == 0.5

    for removed_path in (
        "/api/writing",
        "/api/quotes",
        "/api/challenge",
        "/api/analytics/reading",
        "/api/registers",
        f"/api/article/{first_slug}/quiz",
        f"/api/article/{first_slug}/drills",
    ):
        assert client.get(removed_path).status_code == 404, removed_path


def test_words_defers_previews_past_search_and_honors_include_preview(isolated_env, monkeypatch):
    application, client = isolated_env
    slug = application.library.all()[0].article.slug
    application.store.add_word(term="idioma", lemma="idioma", gloss="language", article_slug=slug)
    application.store.add_word(term="memoria", lemma="memoria", gloss="memory", article_slug=slug)
    application.store.add_word(term="cuestión", lemma="cuestión", gloss="question", article_slug=slug)

    preview_calls = 0
    real_preview = srs.preview

    def counting_preview(state):
        nonlocal preview_calls
        preview_calls += 1
        return real_preview(state)

    monkeypatch.setattr(srs, "preview", counting_preview)

    # Default GET /api/words keeps the existing contract and computes previews for all returned rows.
    resp_all = client.get("/api/words")
    assert resp_all.status_code == 200
    all_rows = resp_all.json()["words"]
    assert len(all_rows) == 3
    assert all("preview" in row and set(row["preview"]) == {"again", "hard", "good", "easy"} for row in all_rows)
    assert preview_calls == 3

    # Filtered GET /api/words?search=... computes previews only for matched rows.
    preview_calls = 0
    resp_search = client.get("/api/words", params={"search": "cuestion"})
    assert resp_search.status_code == 200
    search_data = resp_search.json()
    assert search_data["matched"] == 1
    assert [row["term"] for row in search_data["words"]] == ["cuestión"]
    assert "preview" in search_data["words"][0]
    assert preview_calls == 1

    # Opting out via include_preview=false makes zero srs.preview calls.
    preview_calls = 0
    resp_no_preview = client.get("/api/words", params={"include_preview": "false"})
    assert resp_no_preview.status_code == 200
    no_preview_rows = resp_no_preview.json()["words"]
    assert len(no_preview_rows) == 3
    assert all("preview" not in row for row in no_preview_rows)
    assert preview_calls == 0

    # Combined search + include_preview=false filters normally with zero srs.preview calls.
    preview_calls = 0
    resp_search_no_preview = client.get(
        "/api/words", params={"search": "memoria", "include_preview": "false"}
    )
    assert resp_search_no_preview.status_code == 200
    search_no_preview_data = resp_search_no_preview.json()
    assert search_no_preview_data["matched"] == 1
    assert [row["term"] for row in search_no_preview_data["words"]] == ["memoria"]
    assert "preview" not in search_no_preview_data["words"][0]
    assert preview_calls == 0

    # Whitespace-only search skips filtering while still honoring include_preview.
    preview_calls = 0
    resp_blank_no_preview = client.get(
        "/api/words", params={"search": "   ", "include_preview": "false"}
    )
    assert resp_blank_no_preview.status_code == 200
    assert resp_blank_no_preview.json()["matched"] == 3
    assert preview_calls == 0

    preview_calls = 0
    resp_blank_default = client.get("/api/words", params={"search": "   "})
    assert resp_blank_default.status_code == 200
    assert resp_blank_default.json()["matched"] == 3
    assert all("preview" in row for row in resp_blank_default.json()["words"])
    assert preview_calls == 3


"""Regression tests for Wave 12C (Saved Words, Review & Weave UX)."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import ingest
from app.api import create_app
from app.config import Settings
from app.ingest import weave as weave_mod
from app.jobs import FAILED, RUNNING, Job, JobManager
from app.languages import get_pair
from app.levels import level_for, weave_for
from app.llm import LLMError
from app.runtime import App
from app.store import Store


@pytest.fixture()
def wave12c_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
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


# ---------------------------------------------------------------------------
# Spec 1: Server-side sort on GET /api/words across >100 rows
# ---------------------------------------------------------------------------


def test_words_server_side_sort_across_pages(wave12c_client):
    application, client = wave12c_client
    now = datetime.now(UTC)

    # Insert 105 words so page 1 (limit=100) cannot contain the entire deck.
    ids: list[int] = []
    for i in range(105):
        term = "aa_first" if i == 0 else ("zz_last" if i == 104 else f"mid_{i:03d}")
        saved = application.store.add_word(
            term=term,
            lemma=term,
            gloss=f"gloss {i}",
            pos="noun",
        )
        ids.append(saved["id"])

    earliest_due = (now - timedelta(days=10)).isoformat(timespec="seconds")
    mid_due = (now + timedelta(days=2)).isoformat(timespec="seconds")
    with application.store.write() as conn:
        conn.execute("UPDATE cards SET due_at = ?, lapses = 0", (mid_due,))
        conn.execute(
            "UPDATE cards SET due_at = ? WHERE word_id = ?",
            (earliest_due, ids[3]),
        )
        conn.execute(
            "UPDATE cards SET lapses = 9 WHERE word_id = ?",
            (ids[5],),
        )

    # Default / recent: newest id first (zz_last)
    r_recent = client.get("/api/words", params={"sort": "recent", "limit": 100, "offset": 0})
    assert r_recent.status_code == 200
    assert r_recent.json()["words"][0]["term"] == "zz_last"

    # Alpha: global A->Z across all 105 rows (aa_first on page 1)
    r_alpha = client.get("/api/words", params={"sort": "alpha", "limit": 100, "offset": 0})
    assert r_alpha.status_code == 200
    assert r_alpha.json()["words"][0]["term"] == "aa_first"

    # Due: earliest due_at first (ids[3] = mid_003)
    r_due = client.get("/api/words", params={"sort": "due", "limit": 100, "offset": 0})
    assert r_due.status_code == 200
    assert r_due.json()["words"][0]["id"] == ids[3]

    # Stuck: highest lapses first (ids[5] = mid_005)
    r_stuck = client.get("/api/words", params={"sort": "stuck", "limit": 100, "offset": 0})
    assert r_stuck.status_code == 200
    assert r_stuck.json()["words"][0]["id"] == ids[5]

    # Invalid sort is rejected with HTTP 422 by Literal query validation
    r_bad = client.get("/api/words", params={"sort": "DROP TABLE words;", "limit": 100, "offset": 0})
    assert r_bad.status_code == 422


# ---------------------------------------------------------------------------
# Spec 3: Persist and return structured bilingual context_runs
# ---------------------------------------------------------------------------


def test_word_save_and_review_persist_context_runs(wave12c_client):
    _application, client = wave12c_client
    runs = [
        {"role": "base", "text": "She greeted him with "},
        {"role": "target", "text": "buenos días"},
        {"role": "base", "text": " at the door."},
    ]
    r_save = client.post(
        "/api/word/save",
        json={
            "term": "buenos días",
            "gloss": "good morning",
            "context": "She greeted him with buenos días at the door.",
            "context_runs": runs,
        },
    )
    assert r_save.status_code == 200
    assert r_save.json()["word"]["context_runs"] == runs

    # Legacy word without context_runs returns None
    r_legacy = client.post(
        "/api/word/save",
        json={"term": "adiós", "gloss": "goodbye", "context": "He said adiós."},
    )
    assert r_legacy.status_code == 200
    assert r_legacy.json()["word"]["context_runs"] is None

    # GET /api/words includes context_runs
    r_words = client.get("/api/words")
    assert r_words.status_code == 200
    by_term = {w["term"]: w for w in r_words.json()["words"]}
    assert by_term["buenos días"]["context_runs"] == runs
    assert by_term["adiós"]["context_runs"] is None

    # GET /api/review includes context_runs on review cards
    r_review = client.get("/api/review")
    assert r_review.status_code == 200
    cards_by_term = {c["term"]: c for c in r_review.json()["cards"]}
    assert cards_by_term["buenos días"]["context_runs"] == runs
    assert cards_by_term["adiós"]["context_runs"] is None


# ---------------------------------------------------------------------------
# Spec 5: Weave retries, explicit language_pair, bounded HTML, LLMError metadata
# ---------------------------------------------------------------------------


def test_import_accepts_explicit_language_pair_and_rejects_unknown(wave12c_client, monkeypatch):
    application, client = wave12c_client
    assert application.active_pair.id == "en-es"

    # Mark weave_tutor available and capture job submission without running background thread.
    monkeypatch.setattr(App, "weave_tutor", property(lambda _self: object()))
    submitted: list[dict] = []

    def _capture_submit(**kw):
        submitted.append(kw)
        return Job(
            id="stubjob1",
            kind=kw["kind"],
            title=kw["title"],
            language_pair=kw.get("language_pair"),
            retry_params=kw.get("retry_params"),
        )

    monkeypatch.setattr(application.jobs, "submit", _capture_submit)

    r_ok = client.post(
        "/api/import",
        json={
            "text": "A sample article body with enough words to pass validation.",
            "title_hint": "Cross-pair retry",
            "language_pair": "en-fr",
        },
    )
    assert r_ok.status_code == 200
    assert submitted[-1]["language_pair"] == "en-fr"
    assert submitted[-1]["retry_params"]["language_pair"] == "en-fr"
    # Active pair must remain unchanged
    assert application.active_pair.id == "en-es"

    r_bad = client.post(
        "/api/import",
        json={
            "text": "Sample text",
            "language_pair": "xx-unknown",
        },
    )
    assert r_bad.status_code == 422


def test_import_bounded_html_retry_params(wave12c_client, monkeypatch):
    application, client = wave12c_client
    monkeypatch.setattr(App, "weave_tutor", property(lambda _self: object()))
    submitted: list[dict] = []

    def _capture_submit(**kw):
        submitted.append(kw)
        return Job(
            id="stubhtml",
            kind=kw["kind"],
            title=kw["title"],
            language_pair=kw.get("language_pair"),
            retry_params=kw.get("retry_params"),
        )

    monkeypatch.setattr(application.jobs, "submit", _capture_submit)

    small_html = "<article><p>Short captured page</p></article>"
    r_small = client.post(
        "/api/import",
        json={"html": small_html, "title_hint": "Small capture"},
    )
    assert r_small.status_code == 200
    assert submitted[-1]["retry_params"]["html"] == small_html

    large_html = "<article>" + ("x" * (600 * 1024)) + "</article>"
    r_large = client.post(
        "/api/import",
        json={"html": large_html, "title_hint": "Huge capture"},
    )
    assert r_large.status_code == 200
    rp = submitted[-1]["retry_params"]
    assert rp is None or "html" not in rp


def test_weave_preserves_llm_error_retryable_and_status_code():
    pair = get_pair("en-es")
    level = level_for("B1", pair=pair)
    grain = weave_for("phrases", pair=pair)

    with pytest.raises(ingest.ImportError_) as exc_transient:
        weave_mod._salvage_chunk_pieces(
            tutor=None,  # type: ignore[arg-type]
            wanted=["Hello world, this is a simple paragraph."],
            focus=[],
            target=0.35,
            level=level,
            grain=grain,
            resolved=pair,
            usage=None,
            progress=None,
            chunk_label="chunk 1/1",
            mature_words=(),
            review_words=(),
            cancel_event=None,
            report=lambda _msg: None,
            result=weave_mod.WovenChunk(paragraphs=[]),
            last_llm_error=LLMError("rate limited", status_code=429, fatal=False),
            consecutive_llm_errors=2,
        )
    assert exc_transient.value.retryable is True
    assert exc_transient.value.status_code == 429

    with pytest.raises(ingest.ImportError_) as exc_fatal:
        weave_mod._salvage_chunk_pieces(
            tutor=None,  # type: ignore[arg-type]
            wanted=["Hello world, this is a simple paragraph."],
            focus=[],
            target=0.35,
            level=level,
            grain=grain,
            resolved=pair,
            usage=None,
            progress=None,
            chunk_label="chunk 1/1",
            mature_words=(),
            review_words=(),
            cancel_event=None,
            report=lambda _msg: None,
            result=weave_mod.WovenChunk(paragraphs=[]),
            last_llm_error=LLMError("unauthorized", status_code=401, fatal=True),
            consecutive_llm_errors=2,
        )
    assert exc_fatal.value.retryable is False
    assert exc_fatal.value.status_code == 401


def test_interrupted_running_job_retryable_reflects_retry_params(tmp_path: Path):
    store = Store(tmp_path / "jobs.db")
    try:
        job_with = Job(
            id="j_with",
            kind="import",
            title="With params",
            status=RUNNING,
            retryable=False,
            retry_params={"url": "https://example.com"},
        )
        job_without = Job(
            id="j_without",
            kind="import",
            title="No params",
            status=RUNNING,
            retryable=True,
            retry_params=None,
        )
        store.save_job(job_with.to_dict(include_retry_params=True))
        store.save_job(job_without.to_dict(include_retry_params=True))

        mgr = JobManager(workers=1, store=store)
        try:
            with_params = mgr.get("j_with")
            without_params = mgr.get("j_without")
            assert with_params is not None
            assert with_params.status == FAILED
            assert with_params.retryable is True

            assert without_params is not None
            assert without_params.status == FAILED
            assert without_params.retryable is False
        finally:
            mgr.stop()
    finally:
        store.close()

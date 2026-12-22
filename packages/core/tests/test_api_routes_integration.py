"""FastAPI TestClient integration tests for backend HTTP routes.

Covers the 9 backend routes across jobs, vocabulary, exercises, and imports
using isolated temporary directories and stub tutor backends (zero network calls):
  - POST   /api/jobs/{job_id}/cancel
  - DELETE /api/jobs/{job_id}
  - DELETE /api/jobs
  - DELETE /api/word/{word_id}
  - GET    /api/lookups
  - GET    /api/vocabulary-index
  - POST   /api/translate
  - POST   /api/import/preview
  - GET    /api/transfer/export/{slug}
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import levels, transfer  # noqa: E402
from app.api import create_app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.jobs import CANCELLED, DONE, JobContext  # noqa: E402
from app.runtime import App  # noqa: E402

CSRF_HEADERS = {"X-Diglota-Request": "1"}

CORPUS_LESSON = """### Article Identification & Preview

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

1. **Present Tense:** Regular -ar verbs use -a for third-person singular.
- *Example:* "La memoria guarda cada palabra."
"""

IMPORTED_LESSON = """### Article Identification & Preview

- **Article Title:** Coastal Winds
- **Author:** Marco Silva
- **Direct URL:** https://example.com/coastal-winds
- **Preview:** A short imported reading about wind patterns.

# Coastal Winds

**By Marco Silva**

Near the bay, **la brisa** (*the breeze*) cools the afternoon air.
El viento cambia de dirección antes del anochecer.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **la brisa** (*the breeze*)
1. La brisa entra por la ventana.
"""


@pytest.fixture()
def route_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolated FastAPI TestClient backed by temp corpus/data dirs and no LLM env vars."""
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
    library_dir = data_dir / "library"
    corpus_dir.mkdir(parents=True)
    library_dir.mkdir(parents=True)

    (corpus_dir / "memory-language.md").write_text(CORPUS_LESSON, encoding="utf-8")
    (library_dir / "coastal-winds.md").write_text(IMPORTED_LESSON, encoding="utf-8")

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


def _wait_for_job_status(application: App, job_id: str, expected: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = application.jobs.get(job_id)
        if job is not None and job.status == expected:
            return
        time.sleep(0.01)
    job = application.jobs.get(job_id)
    actual = job.status if job is not None else None
    raise AssertionError(f"job {job_id} did not reach {expected!r} (status={actual!r})")


# ---------------------------------------------------------------------- jobs --


def test_job_cancel_active_finished_and_missing(route_env):
    application, client = route_env

    # Missing job -> 404
    missing = client.post("/api/jobs/does-not-exist/cancel", headers=CSRF_HEADERS)
    assert missing.status_code == 404

    # Active running job -> cancelled=True, cooperates and terminates as cancelled
    started = threading.Event()
    release = threading.Event()

    def cancellable_work(ctx: JobContext) -> dict[str, bool]:
        started.set()
        release.wait(timeout=5.0)
        ctx.check()
        return {"completed": True}

    active_job = application.jobs.submit(kind="import", title="active-job", work=cancellable_work)
    try:
        assert started.wait(timeout=5.0), "worker did not start active_job in time"
        cancel_active = client.post(f"/api/jobs/{active_job.id}/cancel", headers=CSRF_HEADERS)
        assert cancel_active.status_code == 200
        assert cancel_active.json() == {"cancelled": True}
    finally:
        release.set()

    _wait_for_job_status(application, active_job.id, CANCELLED)

    # Already finished job (done) -> cancelled=False
    done_job = application.jobs.submit(kind="import", title="done-job", work=lambda _ctx: {"ok": True})
    _wait_for_job_status(application, done_job.id, DONE)

    cancel_finished = client.post(f"/api/jobs/{done_job.id}/cancel", headers=CSRF_HEADERS)
    assert cancel_finished.status_code == 200
    assert cancel_finished.json() == {"cancelled": False}


def test_job_dismiss_finished_running_and_missing(route_env):
    application, client = route_env

    # Missing job -> 404
    missing = client.delete("/api/jobs/no-such-job", headers=CSRF_HEADERS)
    assert missing.status_code == 404

    # Running job -> 409 conflict
    started = threading.Event()
    release = threading.Event()

    def blocking_work(_ctx: JobContext) -> dict[str, bool]:
        started.set()
        release.wait(timeout=5.0)
        return {"ok": True}

    job = application.jobs.submit(kind="import", title="running-job", work=blocking_work)
    try:
        assert started.wait(timeout=5.0), "worker did not start running-job in time"
        conflict = client.delete(f"/api/jobs/{job.id}", headers=CSRF_HEADERS)
        assert conflict.status_code == 409
        assert "still running" in conflict.json()["detail"]
    finally:
        release.set()

    # Finished job -> 200 ok, then 404 on subsequent lookup
    _wait_for_job_status(application, job.id, DONE)
    dismissed = client.delete(f"/api/jobs/{job.id}", headers=CSRF_HEADERS)
    assert dismissed.status_code == 200
    assert dismissed.json() == {"ok": True}

    after = client.get(f"/api/jobs/{job.id}")
    assert after.status_code == 404


def test_job_clear_removes_finished_jobs_and_keeps_active_jobs(route_env):
    application, client = route_env

    done_job = application.jobs.submit(kind="import", title="finished-job", work=lambda _ctx: {"ok": True})
    _wait_for_job_status(application, done_job.id, DONE)

    started = threading.Event()
    release = threading.Event()

    def blocking_work(_ctx: JobContext) -> dict[str, bool]:
        started.set()
        release.wait(timeout=5.0)
        return {"ok": True}

    active_job = application.jobs.submit(kind="import", title="still-running-job", work=blocking_work)
    try:
        assert started.wait(timeout=5.0), "worker did not start still-running-job in time"

        cleared = client.delete("/api/jobs", headers=CSRF_HEADERS)
        assert cleared.status_code == 200
        assert cleared.json() == {"ok": True}

        listing = client.get("/api/jobs")
        assert listing.status_code == 200
        payload = listing.json()
        remaining_ids = {j["id"] for j in payload["jobs"]}
        assert active_job.id in remaining_ids
        assert done_job.id not in remaining_ids
        assert payload["active"] == 1
    finally:
        release.set()

    _wait_for_job_status(application, active_job.id, DONE)


# ---------------------------------------------------------------- vocabulary --


def test_delete_word_removes_word_from_deck_queries(route_env):
    _, client = route_env

    first = client.post(
        "/api/word/save",
        json={"term": "idioma", "lemma": "idioma", "gloss": "language", "article_slug": "memory-language"},
        headers=CSRF_HEADERS,
    )
    second = client.post(
        "/api/word/save",
        json={"term": "memoria", "lemma": "memoria", "gloss": "memory", "article_slug": "memory-language"},
        headers=CSRF_HEADERS,
    )
    assert first.status_code == 200 and second.status_code == 200
    first_id = first.json()["word"]["id"]

    before = client.get("/api/words")
    assert before.status_code == 200
    assert before.json()["total"] == 2

    deleted = client.delete(f"/api/word/{first_id}", headers=CSRF_HEADERS)
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}

    after = client.get("/api/words")
    assert after.status_code == 200
    after_data = after.json()
    assert after_data["total"] == 1
    assert [row["term"] for row in after_data["words"]] == ["memoria"]

    # Deleting a non-existent word ID is a clean no-op
    idempotent = client.delete("/api/word/999999", headers=CSRF_HEADERS)
    assert idempotent.status_code == 200
    assert idempotent.json() == {"ok": True}


def test_lookups_reports_frequent_non_stopword_lookups(route_env):
    application, client = route_env
    pair_id = application.active_pair.id

    for _ in range(3):
        application.store.log_lookup(
            term="cuestión", lemma="cuestión", gloss="question",
            article_slug="memory-language", language_pair=pair_id,
        )
    application.store.log_lookup(
        term="brisa", lemma="brisa", gloss="breeze",
        article_slug="coastal-winds", language_pair=pair_id,
    )
    # Stopword looked up frequently should be filtered out by pair.combined_stopwords.
    for _ in range(4):
        application.store.log_lookup(
            term="de", lemma="de", gloss="of",
            article_slug="memory-language", language_pair=pair_id,
        )

    default_resp = client.get("/api/lookups")
    assert default_resp.status_code == 200
    words = default_resp.json()["words"]
    assert [row["lemma"] for row in words] == ["cuestión"]
    assert words[0]["times"] == 3

    min_one = client.get("/api/lookups", params={"minimum": 1})
    assert min_one.status_code == 200
    lemmas_min_one = {row["lemma"] for row in min_one.json()["words"]}
    assert lemmas_min_one == {"cuestión", "brisa"}

    min_high = client.get("/api/lookups", params={"minimum": 5})
    assert min_high.status_code == 200
    assert min_high.json()["words"] == []


def test_vocabulary_index_maps_known_focus_terms_by_article(route_env):
    _, client = route_env

    # Empty deck -> empty mapping
    empty = client.get("/api/vocabulary-index")
    assert empty.status_code == 200
    assert empty.json() == {"by_article": {}}

    # Save a focus phrase present in memory-language and an unrelated word not in any article
    save_known = client.post(
        "/api/word/save",
        json={"term": "el idioma", "lemma": "el idioma", "gloss": "the language", "article_slug": "memory-language"},
        headers=CSRF_HEADERS,
    )
    save_unrelated = client.post(
        "/api/word/save",
        json={"term": "ventana", "lemma": "ventana", "gloss": "window"},
        headers=CSRF_HEADERS,
    )
    assert save_known.status_code == 200 and save_unrelated.status_code == 200

    resp = client.get("/api/vocabulary-index")
    assert resp.status_code == 200
    by_article = resp.json()["by_article"]
    assert "memory-language" in by_article
    assert "coastal-winds" not in by_article
    assert by_article["memory-language"] == [{"term": "el idioma", "gloss": "the language"}]


# ----------------------------------------------------------------- exercises --


def test_translate_validation_unconfigured_cache_and_truncation(route_env):
    application, client = route_env

    # Unconfigured tutor -> 503
    assert application.tutor is None
    unconfigured = client.post(
        "/api/translate",
        json={"text": "La memoria guarda cada palabra.", "target": "English"},
        headers=CSRF_HEADERS,
    )
    assert unconfigured.status_code == 503
    assert "tutor is not configured" in unconfigured.json()["detail"]

    # Attach stub tutor (no network calls)
    calls: list[tuple[str, str]] = []

    class _StubTutor:
        def sentence_translation(self, *, sentence: str, target: str) -> str:
            calls.append((sentence, target))
            return f"[{target}] {sentence[:32]}"

    application.tutor = _StubTutor()

    # Blank / whitespace-only text -> 400 with zero tutor calls
    blank = client.post(
        "/api/translate",
        json={"text": "   \t\n  ", "target": "English"},
        headers=CSRF_HEADERS,
    )
    assert blank.status_code == 400
    assert "text is required" in blank.json()["detail"]
    assert calls == []

    # Valid translation request -> 200
    first = client.post(
        "/api/translate",
        json={"text": "La memoria guarda cada palabra.", "target": "English"},
        headers=CSRF_HEADERS,
    )
    assert first.status_code == 200
    assert first.json()["translation"] == "[English] La memoria guarda cada palabra."
    assert len(calls) == 1
    assert calls[0] == ("La memoria guarda cada palabra.", "English")

    # Cache hit on repeated normalized text -> same result, no extra tutor call
    cached = client.post(
        "/api/translate",
        json={"text": "  la memoria guarda cada palabra.  ", "target": "English"},
        headers=CSRF_HEADERS,
    )
    assert cached.status_code == 200
    assert cached.json() == first.json()
    assert len(calls) == 1

    # Text longer than 1200 characters is truncated to 1200 characters before calling tutor
    long_text = "palabra " * 200  # 1600 chars
    assert len(long_text.strip()) > 1200
    truncated = client.post(
        "/api/translate",
        json={"text": long_text, "target": "Spanish"},
        headers=CSRF_HEADERS,
    )
    assert truncated.status_code == 200
    assert len(calls) == 2
    sent_sentence, sent_target = calls[1]
    assert sent_target == "Spanish"
    assert len(sent_sentence) == 1200
    assert sent_sentence == long_text.strip()[:1200]


# ------------------------------------------------------------------- imports --


def test_import_preview_defaults_explicit_options_and_ratio_clamping(route_env):
    _, client = route_env

    # Defaults when body fields are omitted
    default_resp = client.post("/api/import/preview", json={}, headers=CSRF_HEADERS)
    assert default_resp.status_code == 200
    default_data = default_resp.json()
    assert default_data["level"] == "auto"
    assert default_data["weave"] == "chunk"
    assert default_data["weave_name"]
    assert levels.MIN_RATIO <= default_data["ratio"] <= levels.MAX_RATIO
    assert "article" in default_data["description"]

    # Explicit subject with auto level is forwarded into the description
    subject_resp = client.post(
        "/api/import/preview",
        json={"subject": "essay"},
        headers=CSRF_HEADERS,
    )
    assert subject_resp.status_code == 200
    assert "essay" in subject_resp.json()["description"]

    # Explicit level, ratio, and weave
    custom_resp = client.post(
        "/api/import/preview",
        json={"level": "B2", "ratio": 0.5, "weave": "sentence", "subject": "essay"},
        headers=CSRF_HEADERS,
    )
    assert custom_resp.status_code == 200
    custom_data = custom_resp.json()
    assert custom_data["level"] == "B2"
    assert custom_data["ratio"] == 0.5
    assert custom_data["weave"] == "sentence"
    assert custom_data["weave_name"] == "Whole sentences only"
    assert "50%" in custom_data["description"]
    assert "Upper intermediate" in custom_data["description"]

    # Out-of-range ratios are clamped to [MIN_RATIO, MAX_RATIO]
    low_resp = client.post(
        "/api/import/preview",
        json={"level": "A1", "ratio": 0.01},
        headers=CSRF_HEADERS,
    )
    high_resp = client.post(
        "/api/import/preview",
        json={"level": "C1", "ratio": 0.99},
        headers=CSRF_HEADERS,
    )
    assert low_resp.status_code == 200 and low_resp.json()["ratio"] == levels.MIN_RATIO
    assert high_resp.status_code == 200 and high_resp.json()["ratio"] == levels.MAX_RATIO


def test_transfer_export_markdown_headers_origin_and_404(route_env):
    application, client = route_env

    # Unknown slug -> 404
    missing = client.get("/api/transfer/export/does-not-exist")
    assert missing.status_code == 404
    assert "no article" in missing.json()["detail"]

    # Corpus article -> markdown download with attachment header, intact digest, hand-made origin
    entry = application.library.get("memory-language")
    assert entry is not None
    expected_name = transfer.filename(entry.article)

    resp = client.get("/api/transfer/export/memory-language", params={"creator": "alice"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/markdown")
    assert resp.headers["content-disposition"] == f'attachment; filename="{expected_name}"'

    article, share, intact = transfer.verify(resp.text)
    assert article is not None
    assert intact is True
    assert share.creator == "alice"
    assert share.origin == "hand-made"

    # Imported article -> woven origin
    imported_resp = client.get("/api/transfer/export/coastal-winds", params={"creator": "bob"})
    assert imported_resp.status_code == 200
    assert imported_resp.headers["content-type"].startswith("text/markdown")
    imp_article, imp_share, imp_intact = transfer.verify(imported_resp.text)
    assert imp_article is not None
    assert imp_intact is True
    assert imp_share.creator == "bob"
    assert imp_share.origin.startswith("woven by")

"""Wave 5B backend tests: transfer.inspect language_pair, ImportError_ metadata,
Job persistence, /api/import/inspect lang, /api/import/pair extension allowlist,
and ingest result language_pair + target_ratio/spanish_ratio.
"""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from app import ingest, transfer
from app.api import create_app
from app.config import Settings
from app.fetch import FetchError
from app.jobs import CANCELLED, DONE, FAILED, JobCancelled, JobManager
from app.runtime import App
from app.store import Store


def _make_app(tmp_path: Path) -> App:
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    return App(Settings(corpus_dir=corpus_dir, data_dir=data_dir))


def _wait_for(predicate, timeout: float = 4.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_transfer_inspect_returns_language_pair():
    markdown = (
        "# Le Petit Prince\n\n"
        "## Article Identification\n\n"
        "- **Title:** Le Petit Prince\n"
        "- **Level:** B1\n"
        "- **Language Pair:** en-fr\n\n"
        "## Text\n\n"
        "Once upon a time there was a *petit prince* (little prince) who lived on a tiny planet.\n"
    )
    info = transfer.inspect(markdown)
    assert info["ok"] is True
    assert info["title"] == "Le Petit Prince"
    assert info["language_pair"] == "en-fr"


def test_import_error_from_fetch_error_preserves_metadata():
    ferr = FetchError(
        "The site blocked automated fetching (HTTP 403).",
        code="blocked",
        status_code=403,
        retryable=False,
        suggest_extension=True,
    )
    ierr = ingest.ImportError_.from_fetch_error(ferr)
    assert str(ierr) == str(ferr)
    assert ierr.code == "blocked"
    assert ierr.status_code == 403
    assert ierr.retryable is False
    assert ierr.suggest_extension is True


def test_job_metadata_persists_across_restart(tmp_path: Path):
    store = Store(tmp_path / "jobs.db")
    first = JobManager(workers=1, store=store)

    def _fail(_ctx):
        raise ingest.ImportError_(
            "HTTP 403 blocked",
            code="blocked",
            status_code=403,
            retryable=False,
            suggest_extension=True,
        )

    job = first.submit(
        kind="import",
        title="Blocked page",
        work=_fail,
        language_pair="en-fr",
        retry_params={"url": "https://example.com/article", "level": "B1"},
    )
    assert _wait_for(lambda: first.get(job.id).status == FAILED)
    first_dict = first.get(job.id).to_dict()
    assert first_dict["error_code"] == "blocked"
    assert first_dict["status_code"] == 403
    assert first_dict["retryable"] is False
    assert first_dict["suggest_extension"] is True
    assert first_dict["language_pair"] == "en-fr"
    assert first_dict["retry_params"] == {"url": "https://example.com/article", "level": "B1"}
    first.stop()

    second = JobManager(workers=1, store=store)
    try:
        reloaded = second.get(job.id)
        assert reloaded is not None
        assert reloaded.status == FAILED
        assert reloaded.error_code == "blocked"
        assert reloaded.status_code == 403
        assert reloaded.retryable is False
        assert reloaded.suggest_extension is True
        assert reloaded.language_pair == "en-fr"
        assert reloaded.retry_params == {"url": "https://example.com/article", "level": "B1"}
    finally:
        second.stop()
        store.close()


def test_api_import_inspect_returns_lang(tmp_path: Path):
    runtime = _make_app(tmp_path)
    try:
        app = create_app(runtime)
        client = TestClient(app)
        p1 = (
            "La lecture bilingue transforme chaque article ordinaire en une exposition régulière "
            "et calme à la langue cible. Quand la grammaire familière porte les mots nouveaux, "
            "le lecteur devine le sens par le contexte sans interrompre le rythme de sa pensée."
        )
        p2 = (
            "Des séances courtes mais quotidiennes donnent de meilleurs résultats que de rares "
            "marathons de révision, car la mémoire consolide les expressions naturelles entre "
            "deux lectures. Choisir des textes authentiques entretient la curiosité semaine après semaine."
        )
        p3 = (
            "Conserver la structure originale avec ses titres et ses paragraphes aide à naviguer "
            "dans les essais longs et à revenir facilement sur les passages importants pour les relire "
            "et renforcer son vocabulaire actif."
        )
        p4 = (
            "Au fil des semaines, les expressions rencontrées dans différents contextes deviennent "
            "immédiatement reconnaissables, et la compréhension progresse naturellement sans effort "
            "artificiel ni mémorisation isolée hors contexte."
        )
        html = (
            '<!doctype html><html lang="fr-CA"><head><title>Bonjour le monde</title></head>'
            f"<body><article><h1>Bonjour le monde</h1><p>{p1}</p><p>{p2}</p><p>{p3}</p><p>{p4}</p></article></body></html>"
        )
        resp = client.post(
            "/api/import/inspect",
            json={"html": html, "source_url": "https://example.fr/bonjour"},
            headers={"X-Diglota-Request": "1"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ok"] is True
        assert data["lang"] == "fr-CA"
    finally:
        runtime.jobs.stop()
        runtime.store.close()


def test_api_import_pair_extension_allowlist_and_settings_still_blocked(tmp_path: Path):
    runtime = _make_app(tmp_path)
    try:
        app = create_app(runtime)
        client = TestClient(app)
        ext_headers = {
            "Origin": "chrome-extension://abcdefghijklmnopabcdefghijklmnop",
            "X-Diglota-Request": "1",
        }

        # Narrow /api/import/pair is allowed for extension origins
        pair_resp = client.post(
            "/api/import/pair",
            json={"active_pair": "en-fr"},
            headers=ext_headers,
        )
        assert pair_resp.status_code == 200, pair_resp.text
        assert pair_resp.json()["active_pair"] == "en-fr"
        assert runtime.active_pair.id == "en-fr"

        # Full /api/settings remains blocked (403) for extension origins
        settings_resp = client.post(
            "/api/settings",
            json={"active_pair": "en-es"},
            headers=ext_headers,
        )
        assert settings_resp.status_code == 403
    finally:
        runtime.jobs.stop()
        runtime.store.close()


def test_ingest_import_article_returns_language_pair_and_target_ratio(tmp_path: Path):
    from app.languages import get_pair
    from app.llm import LLMResult

    pair = get_pair("en-fr")
    text = (
        "Sample Bilingual Lesson\n\n"
        + " ".join([
            "Reading in two languages turns every ordinary page into steady exposure.",
            "When familiar grammar carries unfamiliar words, learners infer meaning naturally.",
            "Short daily sessions outperform rare marathons because memory consolidates between reads.",
            "Articles chosen by genuine curiosity hold attention far longer than textbook dialogues.",
        ] * 4)
    )

    class _FakeSettings:
        proxy = None
        library_dir = tmp_path

    class _FakeClient:
        @staticmethod
        def complete_json(prompt, **kwargs):
            return {"items": [{"target": "le livre", "gloss": "the book", "kind": "noun"}]}, None

        @staticmethod
        def complete(*args, **kwargs):
            return LLMResult(
                text=(
                    "Reading in two languages turns *chaque page ordinaire* (every ordinary page) into steady exposure. "
                    "When familiar grammar carries *des mots nouveaux* (new words), learners infer meaning naturally. "
                    "Short daily sessions outperform rare marathons because *la mémoire consolide* (memory consolidates) between reads."
                )
            )

    class _FakeTutor:
        client = _FakeClient()

        def available(self):
            return True

    result = ingest.import_article(
        text=text,
        settings=_FakeSettings(),
        tutor=_FakeTutor(),
        pair=pair,
        level_code="B1",
        ratio=0.30,
    )
    assert result["language_pair"] == "en-fr"
    assert "target_ratio" in result
    assert "spanish_ratio" in result
    assert result["target_ratio"] == result["spanish_ratio"]


def test_job_retry_params_cleared_on_done_and_cancelled(tmp_path: Path):
    store = Store(tmp_path / "jobs_clear.db")
    mgr = JobManager(workers=1, store=store)
    try:
        done_job = mgr.submit(
            kind="import",
            title="Completed paste",
            work=lambda _ctx: {"slug": "completed-paste"},
            language_pair="en-es",
            retry_params={"text": "x" * 1000, "level": "B1"},
        )
        assert _wait_for(lambda: mgr.get(done_job.id).status == DONE)
        assert mgr.get(done_job.id).retry_params is None
        assert mgr.get(done_job.id).to_dict()["retry_params"] is None

        cancel_job = mgr.submit(
            kind="import",
            title="Cancelled paste",
            work=lambda _ctx: (_ for _ in ()).throw(JobCancelled("cancelled")),
            language_pair="en-es",
            retry_params={"text": "y" * 1000, "level": "B1"},
        )
        assert _wait_for(lambda: mgr.get(cancel_job.id).status == CANCELLED)
        assert mgr.get(cancel_job.id).retry_params is None
        assert mgr.get(cancel_job.id).to_dict()["retry_params"] is None
    finally:
        mgr.stop()

    reloaded_mgr = JobManager(workers=1, store=store)
    try:
        assert reloaded_mgr.get(done_job.id).retry_params is None
        assert reloaded_mgr.get(cancel_job.id).retry_params is None
    finally:
        reloaded_mgr.stop()
        store.close()

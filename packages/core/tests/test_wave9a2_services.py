"""Unit and boundary tests for Wave 9A-2 domain services and server facade decoupling."""

from __future__ import annotations

import ast
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import srs, transfer
from app.api import create_app, set_shutdown_hook
from app.config import Settings
from app.diglot import Article, Block, Span
from app.ingest import HtmlSource, TextSource, UrlSource
from app.languages import get_pair_or_default
from app.llm import LLMError
from app.runtime import App
from app.services import (
    ImportService,
    LibraryFileError,
    LibraryFilesService,
    LookupService,
)
from app.storage import vocabulary as vocab_storage
from app.storage.vocabulary import UndoReviewStatus
from app.tutor import cache_key

REPO_ROOT = Path(__file__).resolve().parents[3]
CSRF_HEADERS = {"X-Diglota-Request": "1"}


def _make_app(tmp_path: Path) -> App:
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(data_dir=tmp_path / "data", corpus_dir=corpus_dir)
    application = App(settings)
    application.library.refresh()
    return application


def _write_markdown_lesson(
    folder: Path,
    filename: str,
    *,
    title: str = "Sample Lesson",
    pair: str = "en-es",
) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    body = (
        f"### Article Identification & Preview\n\n"
        f"- **Article Title:** {title}\n"
        f"- **Author:** Tester\n"
        f"- **Source:** test fixture\n"
        f"- **Preview:** A short sample lesson.\n"
        f"- **Language Pair:** {pair}\n"
        f"- **Level:** A2\n\n"
        f"# {title}\n\n"
        f"Hello **mundo** (*world*) in the morning.\n\n"
        f"---\n\n"
        f"### POST-READING ANCHORS\n\n"
        f"**Recycled Vocabulary Box**\n\n"
        f"- **mundo** (*world*)\n"
        f"1. Hello mundo (*world*) in the morning.\n\n"
        f"**Grammar Breakdown**\n\n"
        f"1. **Ser vs Estar:**\n"
        f"- *Explanation:* permanent vs temporary.\n"
    )
    path = folder / filename
    path.write_text(body, encoding="utf-8")
    return path


# ------------------------------------------------------------------ static architectural checks --


def _python_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def test_no_app_server_imports_in_api_web_or_win() -> None:
    """Zero modules under packages/core/app/api/, packages/web/, or packages/win/ may import app.server."""
    targets = [
        REPO_ROOT / "packages" / "core" / "app" / "api",
        REPO_ROOT / "packages" / "web",
        REPO_ROOT / "packages" / "win" / "diglota_win",
    ]
    violations: list[str] = []
    for base in targets:
        for path in _python_files(base):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "app.server" or alias.name.startswith("app.server."):
                            violations.append(f"{path}:{node.lineno}: import {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    if mod == "app.server" or mod.startswith("app.server.") or mod == "server":
                        violations.append(f"{path}:{node.lineno}: from {mod} import ...")
                    elif mod in ("", "app") and any(a.name == "server" for a in node.names):
                        violations.append(f"{path}:{node.lineno}: from {mod or '.'} import server")
    assert violations == [], "Reverse app.server imports found:\n" + "\n".join(violations)


def test_routes_have_no_storage_fs_or_tts_monkeypatch_leaks() -> None:
    """Route handlers must not touch store.conn, path.unlink, transfer.write, or _tts_cache."""
    routes_dir = REPO_ROOT / "packages" / "core" / "app" / "api" / "routes"
    forbidden = ("store.conn", ".unlink(", "transfer.write(", "_tts_cache")
    violations: list[str] = []
    for path in _python_files(routes_dir):
        text = path.read_text(encoding="utf-8")
        for needle in forbidden:
            if needle in text:
                violations.append(f"{path.name}: contains {needle!r}")
    assert violations == [], "Boundary violations in routes:\n" + "\n".join(violations)


# ------------------------------------------------------------------ LookupService --


def test_lookup_service_single_flight_deduplicates_concurrent_tutor_calls(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    try:
        calls = 0
        started = threading.Event()
        release = threading.Event()
        pair = application.active_pair

        class FakeTutor:
            def __init__(self) -> None:
                self.pair = pair
                self.client = SimpleNamespace(model="fake-lookup-model")

            def gloss_word(self, *, word: str, sentence: str, article_title: str) -> dict[str, Any]:
                nonlocal calls
                calls += 1
                started.set()
                release.wait(timeout=5)
                return {"gloss": "sparkle", "lemma": "destellar", "pos": "verb"}

        tutor = FakeTutor()
        service = LookupService(
            store=application.store,
            library=application.library,
            lexicons=application.lexicons,
            get_active_pair=lambda: pair,
            get_lookup_tutor=lambda: tutor,  # type: ignore[arg-type]
            ensure_glossary=application.ensure_glossary,
        )

        results: list[dict[str, Any]] = []

        def worker(term: str) -> None:
            results.append(service.resolve_word(term, "Un destello.", None))

        t1 = threading.Thread(target=worker, args=("destello",))
        t2 = threading.Thread(target=worker, args=("Destello!",))
        t1.start()
        assert started.wait(timeout=3)
        t2.start()
        time.sleep(0.05)
        release.set()
        t1.join(timeout=5)
        t2.join(timeout=5)

        assert calls == 1
        assert len(results) == 2
        assert all(r["gloss"] == "sparkle" for r in results)

        # Subsequent lookup hits cache without invoking tutor again.
        cached = service.resolve_word("destello", "Un destello.", None)
        assert calls == 1
        assert cached["instant"] is True
        assert cached["model"] is False
        assert cached["gloss"] == "sparkle"
    finally:
        application.store.close()


def test_lookup_service_missing_tutor_and_failure_retry_behavior(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    try:
        pair = application.active_pair
        current_tutor: list[Any] = [None]

        service = LookupService(
            store=application.store,
            library=application.library,
            lexicons=application.lexicons,
            get_active_pair=lambda: pair,
            get_lookup_tutor=lambda: current_tutor[0],
            ensure_glossary=application.ensure_glossary,
        )

        # Unconfigured tutor returns clean error payload.
        missing = service.resolve_word("zumbido", "El zumbido.", None)
        assert missing["gloss"] is None
        assert "not configured" in missing["error"]

        # Failing tutor caches retryable failure; fresh=True bypasses cached failure.
        class FailingTutor:
            def __init__(self) -> None:
                self.pair = pair
                self.fail = True

            def gloss_word(self, *, word: str, sentence: str, article_title: str) -> dict[str, Any]:
                if self.fail:
                    raise LLMError("upstream timeout")
                return {"gloss": "buzz", "lemma": "zumbido"}

        tutor = FailingTutor()
        current_tutor[0] = tutor
        failed = service.resolve_word("zumbido", "El zumbido.", None)
        assert failed["retryable"] is True
        assert "upstream timeout" in failed["detail"]

        # Cached failure is returned when fresh=False.
        tutor.fail = False
        cached_fail = service.resolve_word("zumbido", "El zumbido.", None, fresh=False)
        assert cached_fail["retryable"] is True
        assert cached_fail["instant"] is True

        # fresh=True bypasses the cached failure and succeeds.
        recovered = service.resolve_word("zumbido", "El zumbido.", None, fresh=True)
        assert recovered["gloss"] == "buzz"
        assert recovered["model"] is True

        # deep=True failure preserves the good cached entry.
        tutor.fail = True
        deep_fail = service.resolve_word("zumbido", "El zumbido.", None, deep=True)
        assert deep_fail["retryable"] is True
        still_good = application.store.cache_get(cache_key("gloss", "zumbido", pair=pair))
        assert still_good is not None and still_good.get("gloss") == "buzz"
    finally:
        application.store.close()


def test_lookup_service_deep_failure_and_cached_errors_do_not_break_offline_sources(
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)
    try:
        pair = application.active_pair
        _write_markdown_lesson(
            application.settings.library_dir,
            "offline-lesson.md",
            title="Offline Lesson",
        )
        application.library.refresh()
        slug = application.library.all(pair_id=pair.id)[0].article.slug

        # Pick a word present in the bundled lexicon but not in the lesson glossary.
        lex_term = "casa"
        assert application.lexicons.lookup(lex_term, pair=pair) is not None

        class AlwaysFailingTutor:
            def __init__(self) -> None:
                self.pair = pair
                self.calls = 0

            def gloss_word(self, *, word: str, sentence: str, article_title: str) -> dict[str, Any]:
                self.calls += 1
                raise LLMError("upstream outage")

        tutor = AlwaysFailingTutor()
        service = LookupService(
            store=application.store,
            library=application.library,
            lexicons=application.lexicons,
            get_active_pair=lambda: pair,
            get_lookup_tutor=lambda: tutor,  # type: ignore[arg-type]
            ensure_glossary=application.ensure_glossary,
        )

        # 1. Failed deep=True lookup on a glossary word writes no failure marker into store.cache,
        # and subsequent deep=False lookup still returns the offline glossary entry.
        deep_glossary_err = service.resolve_word("mundo", "Hello mundo.", slug, deep=True)
        assert deep_glossary_err["retryable"] is True
        assert application.store.cache_get(cache_key("gloss", "mundo", pair=pair)) is None

        glossary_hit = service.resolve_word("mundo", "Hello mundo.", slug, deep=False)
        assert glossary_hit.get("error") is None
        assert glossary_hit["gloss"] == "world"
        assert glossary_hit["instant"] is True
        assert glossary_hit["model"] is False

        # 2. Failed deep=True lookup on a bundled lexicon word writes no failure marker,
        # and subsequent deep=False lookup still returns the offline lexicon entry.
        deep_lex_err = service.resolve_word(lex_term, "La casa.", None, deep=True)
        assert deep_lex_err["retryable"] is True
        assert application.store.cache_get(cache_key("gloss", lex_term, pair=pair)) is None

        lex_hit = service.resolve_word(lex_term, "La casa.", None, deep=False)
        assert lex_hit.get("error") is None
        assert lex_hit.get("gloss")
        assert lex_hit["instant"] is True
        assert lex_hit["model"] is False

        # 3. Even when a failure marker already exists in store.cache, offline glossary and
        # bundled lexicon entries take precedence over the cached error on deep=False lookups.
        application.store.cache_put(
            cache_key("gloss", "mundo", pair=pair),
            {"gloss": None, "failed": True, "detail": "stale outage"},
        )
        application.store.cache_put(
            cache_key("gloss", lex_term, pair=pair),
            {"gloss": None, "failed": True, "detail": "stale outage"},
        )

        glossary_over_err = service.resolve_word("mundo", "Hello mundo.", slug, deep=False)
        assert glossary_over_err.get("error") is None
        assert glossary_over_err["gloss"] == "world"
        assert glossary_over_err["instant"] is True
        assert glossary_over_err["model"] is False

        lex_over_err = service.resolve_word(lex_term, "La casa.", None, deep=False)
        assert lex_over_err.get("error") is None
        assert lex_over_err.get("gloss")
        assert lex_over_err["instant"] is True
        assert lex_over_err["model"] is False

        # 4. A word absent from all offline sources still caches a failure marker on deep=False,
        # returns the cached error on repeat deep=False, and calls the tutor again on fresh=True.
        calls_before = tutor.calls
        miss_first = service.resolve_word("zumbidoxxx", "El zumbidoxxx.", None, deep=False)
        assert miss_first["retryable"] is True
        assert miss_first["error"] == "the tutor could not be reached"
        assert tutor.calls == calls_before + 1
        assert application.store.cache_get(cache_key("gloss", "zumbidoxxx", pair=pair)) is not None

        miss_cached = service.resolve_word("zumbidoxxx", "El zumbidoxxx.", None, deep=False)
        assert miss_cached["retryable"] is True
        assert miss_cached["instant"] is True
        assert miss_cached["model"] is False
        assert miss_cached["error"] == "the tutor could not be reached"
        assert tutor.calls == calls_before + 1

        miss_fresh = service.resolve_word("zumbidoxxx", "El zumbidoxxx.", None, fresh=True)
        assert miss_fresh["retryable"] is True
        assert tutor.calls == calls_before + 2
    finally:
        application.store.close()


# ------------------------------------------------------------------ ImportService --


def test_import_service_already_taught_and_deck_weave_signals(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    try:
        _write_markdown_lesson(
            application.settings.library_dir,
            "lesson-one.md",
            title="Lesson One",
        )
        application.library.refresh()
        loaded = application.library.all(pair_id="en-es")
        assert len(loaded) == 1
        loaded_slug = loaded[0].article.slug

        application.store.add_word(term="camino", lemma="camino", gloss="path")
        taught = application.import_service.already_taught()
        assert "mundo" in taught["taught"]
        assert "camino" in taught["taught"]
        assert any("Ser vs Estar" in g for g in taught["explained"])

        excluded = application.import_service.already_taught(exclude=loaded_slug)
        assert "mundo" not in excluded["taught"]
        assert "camino" in excluded["taught"]

        now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
        past = (now - timedelta(hours=2)).isoformat()
        future = (now + timedelta(days=5)).isoformat()

        fake_rows = [
            {"lemma": "casa", "term": "casa", "stage": "mature", "lapses": 0, "reps": 6, "due_at": future},
            {"lemma": "perro", "term": "perro", "stage": "young", "lapses": 3, "reps": 4, "due_at": past},
            {"lemma": "gato", "term": "gato", "stage": "learning", "lapses": 1, "reps": 1, "due_at": future},
            {"lemma": "agua", "term": "agua", "stage": "young", "lapses": 0, "reps": 2, "due_at": past},
            {"lemma": "sol", "term": "sol", "stage": "young", "lapses": 0, "reps": 2, "due_at": future},
        ]

        class StubStore:
            def list_words(self, **_kwargs: Any) -> list[dict[str, Any]]:
                return fake_rows

        service = ImportService(
            settings=application.settings,
            store=StubStore(),  # type: ignore[arg-type]
            library=application.library,
            jobs=application.jobs,
            weave_cache=application.weave_cache,
            get_active_pair=lambda: application.active_pair,
            get_weave_tutor=lambda: None,
        )

        mature, review = service.deck_weave_signals(now=now)
        assert mature == ["casa"]
        # perro (lapses=3, due) ranks ahead of gato (lapses=1, learning) and agua (lapses=0, due).
        assert review == ["perro", "gato", "agua"]
        assert "sol" not in review
    finally:
        application.store.close()


def test_import_service_start_import_metadata_and_missing_tutor(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    try:
        with pytest.raises(LLMError):
            application.import_service.start_import("https://example.com/a", None)

        submitted: list[dict[str, Any]] = []

        class StubJobs:
            def submit(self, **kwargs: Any) -> Any:
                submitted.append(kwargs)
                return SimpleNamespace(id="job-1", status="queued", **kwargs)

        service = ImportService(
            settings=application.settings,
            store=application.store,
            library=application.library,
            jobs=StubJobs(),  # type: ignore[arg-type]
            weave_cache=application.weave_cache,
            get_active_pair=lambda: application.active_pair,
            get_weave_tutor=lambda: object(),  # type: ignore[arg-type]
        )

        service.start_import(
            None,
            None,
            level="B1",
            ratio=0.3,
            weave="phrase",
            source=UrlSource(url="https://example.com/news/my-story", title_hint=None),
        )
        assert submitted[-1]["title"].startswith("My Story, example.com.")
        assert submitted[-1]["retry_params"]["url"] == "https://example.com/news/my-story"

        service.start_import(
            None,
            None,
            source=HtmlSource(html="<p>hi</p>", source_url="https://example.com/p", title_hint="Page"),
        )
        assert submitted[-1]["title"].startswith("Page.")
        assert submitted[-1]["retry_params"]["source_url"] == "https://example.com/p"

        huge = "a" * 50_001
        service.start_import(
            None,
            "Big Paste",
            source=TextSource(text=huge, source_url=None, title_hint="Big Paste"),
        )
        assert submitted[-1]["retry_params"] is None
    finally:
        application.store.close()


# ------------------------------------------------------------------ LibraryFilesService --


def test_library_files_service_delete_slug_and_shared_write(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    try:
        corpus_file = _write_markdown_lesson(
            application.settings.corpus_dir,
            "user-corpus.md",
            title="User Corpus",
        )
        imported_file = _write_markdown_lesson(
            application.settings.library_dir,
            "imported-one.md",
            title="Imported One",
        )
        application.library.refresh()
        corpus_slug = next(e.article.slug for e in application.library.all() if not e.imported)
        imported_slug = next(e.article.slug for e in application.library.all() if e.imported)
        application.store.add_word(term="luz", lemma="luz", gloss="light")

        svc: LibraryFilesService = application.library_files

        # 404 for missing slug.
        with pytest.raises(LibraryFileError) as missing:
            svc.delete_article_file("does-not-exist", active_pair_id="en-es")
        assert missing.value.status_code == 404

        # 409 for user corpus file.
        with pytest.raises(LibraryFileError) as corpus_err:
            svc.delete_article_file(corpus_slug, active_pair_id="en-es")
        assert corpus_err.value.status_code == 409
        assert corpus_file.exists()

        # 200 delete for imported file.
        deleted = svc.delete_article_file(imported_slug, active_pair_id="en-es")
        assert deleted.slug == imported_slug
        assert deleted.removed == imported_file.resolve()
        assert not imported_file.exists()
        assert deleted.words_kept == 1
        assert application.library.get(imported_slug) is None

        # allocate_slug avoids collisions in library and on disk.
        art = Article(
            slug=corpus_slug,
            title="User Corpus",
            author="",
            url="",
            preview="",
            date="",
            day=None,
            source="",
            blocks=[Block(kind="p", spans=[Span(lang="en", text="Hello")])],
            vocab=[],
            grammar=[],
        )
        assert svc.allocate_slug(art, requested=corpus_slug) == f"{corpus_slug}-2"

        # write_shared_passage writes a verified shared passage and loads it into library.
        entry = application.library.get(corpus_slug)
        assert entry is not None
        exported = transfer.export_text(entry, creator="tester", origin="hand-made")
        verified_art, _share, _intact = transfer.verify(exported)
        assert verified_art is not None
        slug, written_path = svc.write_shared_passage(exported, verified_art, requested_slug="shared-copy")
        assert slug == "shared-copy"
        assert written_path.exists()
        assert application.library.get("shared-copy") is not None
    finally:
        application.store.close()


# ------------------------------------------------------------------ App.tts_cache --


def test_app_tts_cache_accessor_reuses_and_rebuilds_on_dir_change(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    try:
        cache1 = application.tts_cache
        cache2 = application.tts_cache
        assert cache1 is cache2
        assert cache1.cache_dir == application.settings.tts_cache_dir

        application.settings.data_dir = tmp_path / "other_data"
        cache3 = application.tts_cache
        assert cache3 is not cache1
        assert cache3.cache_dir == application.settings.tts_cache_dir
    finally:
        application.store.close()


# ------------------------------------------------------------------ typed undo_review + API 200/404/409 --


def test_typed_undo_review_and_api_status_mapping_without_server_import(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    fastapi_app = create_app(application)
    try:
        word = application.store.add_word(term="puente", lemma="puente", gloss="bridge")
        card_id = application.store.due_cards(language_pair="en-es")[0]["card_id"]
        assert word["term"] == "puente"

        r1 = application.store.review_card(card_id, "good")
        r2 = application.store.review_card(card_id, "easy")

        # Direct repository typed outcomes: NOT_FOUND and NOT_LATEST.
        not_found = application.store.reviews.undo_review(999_999, with_status=True)
        assert not_found.status is UndoReviewStatus.NOT_FOUND
        assert not_found.card is None

        not_latest = application.store.reviews.undo_review(r1["review_id"], with_status=True)
        assert not_latest.status is UndoReviewStatus.NOT_LATEST
        assert not_latest.card is None

        # Default untyped call remains backwards compatible (returns None).
        assert application.store.undo_review(r1["review_id"]) is None

        # HTTP API maps NOT_FOUND -> 404, NOT_LATEST -> 409, RESTORED -> 200.
        with TestClient(fastapi_app) as client:
            resp_404 = client.post("/api/review/undo", json={"review_id": 999_999}, headers=CSRF_HEADERS)
            assert resp_404.status_code == 404

            resp_409 = client.post("/api/review/undo", json={"review_id": r1["review_id"]}, headers=CSRF_HEADERS)
            assert resp_409.status_code == 409

            resp_200 = client.post("/api/review/undo", json={"review_id": r2["review_id"]}, headers=CSRF_HEADERS)
            assert resp_200.status_code == 200
            assert resp_200.json()["card"]["reps"] == r1["reps"]

            # Now r1 is latest and restores cleanly via typed repo call.
            restored = application.store.reviews.undo_review(r1["review_id"], with_status=True)
            assert restored.status is UndoReviewStatus.RESTORED
            assert restored.card is not None
            assert restored.card["reps"] == 0
    finally:
        application.store.close()


# ------------------------------------------------------------------ /api/quit via FastAPI state --


def test_quit_uses_fastapi_app_state_shutdown_hook_isolated_per_app(tmp_path: Path) -> None:
    app_a = _make_app(tmp_path / "a")
    app_b = _make_app(tmp_path / "b")
    fastapi_a = create_app(app_a)
    fastapi_b = create_app(app_b)
    called = threading.Event()
    set_shutdown_hook(fastapi_a, called.set)

    try:
        with TestClient(fastapi_b) as client_b:
            resp_b = client_b.post("/api/quit", headers=CSRF_HEADERS)
            assert resp_b.status_code == 501

        with TestClient(fastapi_a) as client_a:
            resp_a = client_a.post("/api/quit", headers=CSRF_HEADERS)
            assert resp_a.status_code == 200
            assert resp_a.json() == {"stopping": True}
            assert called.wait(timeout=3.0)
    finally:
        app_a.store.close()
        app_b.store.close()


# ------------------------------------------------------------------ shared FSRS stage constants --


def test_srs_and_vocabulary_sql_share_exact_stage_thresholds(tmp_path: Path) -> None:
    assert srs.MATURE_INTERVAL_DAYS == 21.0
    assert srs.YOUNG_INTERVAL_DAYS == 1.0
    assert f">= {srs.MATURE_INTERVAL_DAYS}" in vocab_storage._STAGE_CASE_SQL
    assert f">= {srs.YOUNG_INTERVAL_DAYS}" in vocab_storage._STAGE_CASE_SQL

    # Verify srs.stage() and SQL stage_counts() agree at exact boundaries.
    application = _make_app(tmp_path)
    try:
        cases = [
            ("w_new", 0, 0.0, srs.STATE_NEW, srs.NEW),
            ("w_learn", 1, 0.99, srs.STATE_LEARNING, srs.LEARNING),
            ("w_young_lo", 1, srs.YOUNG_INTERVAL_DAYS, srs.STATE_REVIEW, srs.YOUNG),
            ("w_young_hi", 3, srs.MATURE_INTERVAL_DAYS - 0.01, srs.STATE_REVIEW, srs.YOUNG),
            ("w_mature", 5, srs.MATURE_INTERVAL_DAYS, srs.STATE_REVIEW, srs.MATURE),
        ]
        pair_id = get_pair_or_default("en-es").id
        for term, reps, interval_days, state_name, expected_stage in cases:
            card_state = srs.CardState(
                reps=reps,
                interval_days=interval_days,
                state=state_name,
            )
            assert srs.stage(card_state) == expected_stage
            word = application.store.add_word(term=term, lemma=term, gloss=term, language_pair=pair_id)
            with application.store.write() as conn:
                conn.execute(
                    "UPDATE cards SET reps = ?, interval_days = ?, state = ? WHERE word_id = ?",
                    (reps, interval_days, state_name, word["id"]),
                )

        counts = application.store.stage_counts(language_pair=pair_id)
        assert counts == {
            srs.NEW: 1,
            srs.LEARNING: 1,
            srs.YOUNG: 2,
            srs.MATURE: 1,
        }
    finally:
        application.store.close()


def test_import_service_helpers_edge_cases_and_legacy_normalization(tmp_path: Path) -> None:
    from app.services import imports as imports_mod
    from app.services.imports import (
        _bounded_retry_html,
        _collect_weave_candidates,
        _is_card_due,
        _rank_review_lemmas,
        _source_job_metadata,
        job_title,
    )

    assert not hasattr(imports_mod, "_legacy_job_metadata")

    # _bounded_retry_html empty/whitespace and oversized
    assert _bounded_retry_html("") is None
    assert _bounded_retry_html("   ") is None
    assert _bounded_retry_html("x" * (512 * 1024 + 1)) is None

    # job_title malformed URL fallback
    assert job_title("http://[::1", None) == "http://[::1"

    # _is_card_due edge cases: missing due_at / zero reps, invalid ISO date, naive timestamp
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    assert _is_card_due({"reps": 0, "lapses": 0, "due_at": "2026-05-01T00:00:00+00:00"}, now) is False
    assert _is_card_due({"reps": 1, "lapses": 0, "due_at": "not-an-iso-date"}, now) is False
    assert _is_card_due({"reps": 1, "lapses": 0, "due_at": "2026-05-01T00:00:00"}, now) is True
    assert _is_card_due({"reps": 1, "lapses": 0, "due_at": "2026-07-01T00:00:00"}, now) is False

    # _collect_weave_candidates blank lemma skip & _rank_review_lemmas dedupe + limit
    mature, candidates, mature_seen = _collect_weave_candidates(
        [{"lemma": "   ", "term": "", "stage": "mature"}],
        now,
    )
    assert mature == []
    assert candidates == []
    assert mature_seen == set()

    ranked = _rank_review_lemmas(
        [(3, 2, "casa"), (2, 1, "CASA"), (1, 1, "perro"), (1, 0, "gato")],
        exclude_keys=set(),
        limit=2,
    )
    assert ranked == ["casa", "perro"]

    # _source_job_metadata oversized HTML falls back to source_url (or None if no source_url)
    oversized_html = "<p>" + ("a" * (512 * 1024 + 10)) + "</p>"
    base_params = {"level": "B1", "ratio": 0.25, "weave": "word", "language_pair": "en-es"}
    label_with_url, retry_with_url = _source_job_metadata(
        HtmlSource(html=oversized_html, source_url="https://example.com/big", title_hint="Big"),
        None,
        base_params,
    )
    assert label_with_url == "Big"
    assert retry_with_url == {"source_url": "https://example.com/big", "title_hint": "Big", **base_params}

    _, retry_no_url = _source_job_metadata(
        HtmlSource(html=oversized_html, source_url="", title_hint="Big"),
        None,
        base_params,
    )
    assert retry_no_url is None

    # Legacy keyword inputs to ImportService.start_import normalize through _source_job_metadata
    # and worker-time missing weave tutor raises LLMError.
    application = _make_app(tmp_path)
    try:
        submitted: list[dict[str, Any]] = []

        class StubJobs:
            def submit(self, **kwargs: Any) -> Any:
                submitted.append(kwargs)
                return SimpleNamespace(id="job-legacy", status="queued", **kwargs)

        tutor_holder: list[Any] = [object()]
        service = ImportService(
            settings=application.settings,
            store=application.store,
            library=application.library,
            jobs=StubJobs(),  # type: ignore[arg-type]
            weave_cache=application.weave_cache,
            get_active_pair=lambda: application.active_pair,
            get_weave_tutor=lambda: tutor_holder[0],
        )

        # Legacy html=
        service.start_import(None, "Captured", html="<p>hello</p>", source_url="https://example.com/h")
        assert submitted[-1]["retry_params"]["html"] == "<p>hello</p>"
        assert submitted[-1]["retry_params"]["source_url"] == "https://example.com/h"

        # Legacy text=
        service.start_import(None, None, text="My Pasted Heading\n\nBody text.")
        assert submitted[-1]["title"].startswith("My Pasted Heading, pasted text.")
        assert submitted[-1]["retry_params"]["text"] == "My Pasted Heading\n\nBody text."

        # Legacy url=
        service.start_import("https://example.com/legacy-article", None)
        assert submitted[-1]["retry_params"]["url"] == "https://example.com/legacy-article"

        # Worker-time missing tutor check
        work_fn = submitted[-1]["work"]
        tutor_holder[0] = None
        with pytest.raises(LLMError, match="weave model is not configured"):
            work_fn(lambda *_a, **_k: None)
    finally:
        application.store.close()


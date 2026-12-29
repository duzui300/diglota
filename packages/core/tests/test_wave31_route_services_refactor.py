"""Unit tests for Wave 31: extracted route services, transfer router split, and centralized redaction."""

from __future__ import annotations

import ast
import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app import server, services
from app.api.routes import ROUTERS
from app.api.routes import exercises as exercise_routes
from app.api.routes import transfer as transfer_routes
from app.api.routes import vocabulary as vocab_routes
from app.api.sse import cached_sse_stream, format_sse, redact_error_detail
from app.config import Settings
from app.ingest import HtmlSource, TextSource, UrlSource
from app.languages import get_pair
from app.llm import LLMError
from app.logging_setup import get_request_id, reset_request_id, set_request_id
from app.runtime import App
from app.services.imports import (
    ImportValidationError,
    build_import_preview,
    find_url_duplicate,
    inspect_import_source,
    make_excerpt,
    normalize_match_url,
    resolve_import_body,
    validate_source_url,
)
from app.services.library import build_reading_stats, pick_next_lesson
from app.services.vocabulary import (
    build_vocabulary_index,
    csv_safe,
    enrich_review_cards,
    format_vocabulary_csv,
    hydrate_card_context,
    hydrate_context_and_runs,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    event_name = "message"
    for line in text.splitlines():
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            events.append((event_name, json.loads(line[5:].strip())))
            event_name = "message"
    return events


# ------------------------------------------------------------------ static boundaries --


@pytest.mark.parametrize("rel_path", [
    "packages/core/app/services/imports.py",
    "packages/core/app/services/library.py",
    *(
        p.relative_to(REPO_ROOT).as_posix()
        for p in sorted((REPO_ROOT / "packages" / "core" / "app" / "services" / "vocabulary").glob("*.py"))
    ),
])
def test_extracted_services_have_no_fastapi_imports(rel_path: str) -> None:
    path = REPO_ROOT / rel_path
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("fastapi"), f"{rel_path} imports {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not mod.startswith("fastapi"), f"{rel_path} imports from {mod}"
            assert all(alias.name != "HTTPException" for alias in node.names)


def test_exercises_route_does_not_hardcode_secret_field_names() -> None:
    source = (REPO_ROOT / "packages" / "core" / "app" / "api" / "routes" / "exercises.py").read_text(
        encoding="utf-8"
    )
    for field_name in ("llm_api_key", "lookup_llm_api_key", "weave_llm_api_key", "tts_api_key"):
        assert field_name not in source


def test_transfer_router_registered_and_server_compatibility_exports_intact() -> None:
    assert transfer_routes.router in ROUTERS
    assert server._free_slug is transfer_routes._free_slug
    assert server._origin is transfer_routes._origin
    assert server.export_passage is transfer_routes.export_passage
    assert server.import_share is transfer_routes.import_share
    assert server.inspect_share is transfer_routes.inspect_share
    assert vocab_routes._csv_safe is csv_safe
    assert callable(exercise_routes._cached_sse_stream)
    assert services.pick_next_lesson is pick_next_lesson
    assert services.build_reading_stats is build_reading_stats


# ------------------------------------------------------------------ services/imports.py --


def test_validate_source_url_accepts_valid_and_rejects_invalid() -> None:
    assert validate_source_url(None) is None
    assert validate_source_url("   ") is None
    assert validate_source_url(" https://example.com/article?id=1 ") == "https://example.com/article?id=1"
    assert validate_source_url("http://example.com:8080/post") == "http://example.com:8080/post"

    for bad, expected in (
        ("https://example.com/\r\nX-Injected: 1", "invalid source_url"),
        ("ftp://example.com/file", "http:// or https://"),
        ("https:///no-host", "http:// or https://"),
        ("https://example.com:99999/bad-port", "invalid source_url"),
        ("https://example.com:0/zero-port", "invalid source_url"),
    ):
        with pytest.raises(ImportValidationError, match=expected):
            validate_source_url(bad)


def test_resolve_import_body_variants_and_errors() -> None:
    with pytest.raises(ImportValidationError, match="give a link"):
        resolve_import_body(url=None, html=None, text="   ", source_url=None, title_hint=None)

    with pytest.raises(ImportValidationError, match="give only one"):
        resolve_import_body(
            url="https://example.com",
            html="<p>hi</p>",
            text=None,
            source_url=None,
            title_hint=None,
        )

    with pytest.raises(ImportValidationError, match="http:// or https://"):
        resolve_import_body(
            url=None,
            html="<p>hi</p>",
            text=None,
            source_url="javascript:alert(1)",
            title_hint=None,
        )

    url_src = resolve_import_body(
        url=" https://example.com/a ",
        html=None,
        text=None,
        source_url=None,
        title_hint=" My Title ",
    )
    assert url_src == UrlSource(url="https://example.com/a", title_hint="My Title")

    html_src = resolve_import_body(
        url=None,
        html="<p>Hola</p>",
        text=None,
        source_url="https://example.com/page",
        title_hint=None,
    )
    assert html_src == HtmlSource(
        html="<p>Hola</p>",
        source_url="https://example.com/page",
        title_hint=None,
    )

    text_src = resolve_import_body(
        url=None,
        html=None,
        text="Hola mundo.",
        source_url="https://example.com/src",
        title_hint="Texto",
    )
    assert text_src == TextSource(
        text="Hola mundo.",
        source_url="https://example.com/src",
        title_hint="Texto",
    )


def test_make_excerpt_and_normalize_match_url() -> None:
    assert make_excerpt(["Hello   world.", "Second   line."], limit=280) == "Hello world. Second line."
    long_excerpt = make_excerpt(["word " * 100], limit=30)
    assert len(long_excerpt) <= 30 and long_excerpt.endswith("…")
    unbreakable = make_excerpt(["a" * 50], limit=10)
    assert unbreakable == "a" * 9 + "…"

    assert normalize_match_url(None) == ""
    assert normalize_match_url("  ") == ""
    assert normalize_match_url("HTTPS://Example.COM/path/to/page/#section") == "https://example.com/path/to/page"
    assert normalize_match_url("https://example.com/") == "https://example.com/"
    assert normalize_match_url("not-a-url") == "not-a-url"


def test_find_url_duplicate_and_inspect_import_source() -> None:
    entry = SimpleNamespace(
        article=SimpleNamespace(
            slug="coffee-story",
            title="Coffee Story",
            url="https://example.com/coffee/",
        )
    )

    class _StubLibrary:
        def all(self, *, pair_id: str | None = None) -> list[Any]:
            return [entry] if pair_id == "en-es" else []

    lib: Any = _StubLibrary()

    assert find_url_duplicate(lib, pair_id="en-es", source_urls=(None,)) is None
    assert find_url_duplicate(
        lib,
        pair_id="en-es",
        source_urls=("HTTPS://EXAMPLE.COM/coffee#top",),
    ) == {"slug": "coffee-story", "title": "Coffee Story", "match": "same source"}
    assert find_url_duplicate(
        lib,
        pair_id="en-es",
        source_urls=("https://other.example/redirect",),
        canonical_url="https://example.com/coffee",
    ) == {"slug": "coffee-story", "title": "Coffee Story", "match": "same canonical url"}
    assert find_url_duplicate(
        lib,
        pair_id="en-fr",
        source_urls=("https://example.com/coffee",),
    ) is None

    es_pair = get_pair("en-es")
    preview = build_import_preview(es_pair, level="B1", ratio=0.35, weave="chunk", subject="essay")
    assert preview["level"] == "B1"
    assert preview["weave"] == "chunk"
    assert "35%" in preview["description"] and "Spanish" in preview["description"]

    inspected = inspect_import_source(
        UrlSource(url="https://example.com/coffee", title_hint=None),
        library=lib,
        pair=es_pair,
        proxy="",
        source_urls=("https://example.com/coffee",),
        fetch_fn=lambda url, **kwargs: ("<html></html>", url),
        extract_fn=lambda _html, **kwargs: {
            "title": "Coffee",
            "byline": "Ada",
            "lang": "en",
            "canonical_url": "https://example.com/coffee",
            "words": 150,
            "blocks": [
                {"kind": "h", "text": "Intro"},
                {"kind": "p", "text": "First paragraph of text."},
            ],
            "warnings": [],
            "dropped_citations": 0,
        },
    )
    assert inspected["ok"] is True
    assert inspected["title"] == "Coffee"
    assert inspected["paragraphs"] == 1
    assert inspected["headings"] == 1
    assert inspected["duplicate"] == {
        "slug": "coffee-story",
        "title": "Coffee Story",
        "match": "same source",
    }


# ------------------------------------------------------------------ services/library.py --


def test_pick_next_lesson_precedence() -> None:
    entries = [
        SimpleNamespace(article=SimpleNamespace(slug="a", title="Lesson A")),
        SimpleNamespace(article=SimpleNamespace(slug="b", title="Lesson B")),
        SimpleNamespace(article=SimpleNamespace(slug="c", title="Lesson C")),
    ]
    progress = {
        "a": {"position": 0.5, "completed_at": None},
        "b": {"position": 0.01, "completed_at": None},
        "c": {"position": 0.4, "completed_at": None},
    }
    # Prefers in-progress (> 0.02) uncompleted lesson over barely-opened one
    assert pick_next_lesson(entries, progress, "a") == {"slug": "c", "title": "Lesson C"}

    # Falls back to first uncompleted lesson when none are > 0.02 in progress
    progress2 = {
        "a": {"position": 1.0, "completed_at": "2026-01-01T00:00:00Z"},
        "b": {"position": 0.0, "completed_at": None},
        "c": {"position": 1.0, "completed_at": "2026-01-02T00:00:00Z"},
    }
    assert pick_next_lesson(entries, progress2, "a") == {"slug": "b", "title": "Lesson B"}

    # Returns None when all other lessons are completed
    progress3 = {
        "a": {"position": 0.0, "completed_at": None},
        "b": {"position": 1.0, "completed_at": "2026-01-01T00:00:00Z"},
        "c": {"position": 1.0, "completed_at": "2026-01-02T00:00:00Z"},
    }
    assert pick_next_lesson(entries, progress3, "a") is None


def test_build_reading_stats_counts_proportional_words_and_sorting() -> None:
    def _entry(slug: str, title: str, target_words: int) -> Any:
        return SimpleNamespace(
            article=SimpleNamespace(
                slug=slug,
                title=title,
                stats=lambda: {"target_words": target_words},
            )
        )

    entries = [
        _entry("unopened", "Unopened", 100),
        _entry("zero-progress", "Zero", 100),
        _entry("started", "Started", 200),
        _entry("done-old", "Done Old", 150),
        _entry("done-new", "Done New", 300),
    ]
    progress_map = {
        "zero-progress": {"position": 0.0, "seconds_spent": 0, "completed_at": None},
        "started": {"position": 0.25, "seconds_spent": 40, "completed_at": None, "last_opened_at": "2026-03-05"},
        "done-old": {"position": 0.8, "seconds_spent": 120, "completed_at": "2026-03-01"},
        "done-new": {"position": 1.0, "seconds_spent": 180, "completed_at": "2026-03-10"},
    }
    base_stats = {
        "words": 12,
        "due": 3,
        "streak": {"current": 4, "best": 7},
        "activity": [{"day": "2026-03-10", "reads": 2, "reviews": 5}],
    }
    result = build_reading_stats(
        base_stats=base_stats,
        entries=entries,
        progress_map=progress_map,
        frequent_lookups=[{"term": "hola", "count": 3}],
    )
    assert result["articles_total"] == 5
    assert result["articles_finished"] == 2
    assert result["articles_started"] == 1
    assert result["target_words_read"] == 150 + 300 + round(200 * 0.25)
    assert result["words_saved"] == 12
    assert result["due_today"] == 3
    assert result["streak_days"] == 4
    assert result["activity_30d"] == [{"day": "2026-03-10", "reads": 2, "reviews": 5}]
    assert [item["slug"] for item in result["articles"]] == ["done-new", "done-old", "started"]
    assert result["articles"][0]["scroll_pct"] == 1.0
    assert result["articles"][2]["scroll_pct"] == 0.25


# ------------------------------------------------------------------ services/vocabulary.py --


def test_csv_safe_and_format_vocabulary_csv() -> None:
    assert csv_safe("=HYPERLINK()") == "'=HYPERLINK()"
    assert csv_safe("  +cmd") == "'  +cmd"
    assert csv_safe("\tfoo") == "'\tfoo"
    assert csv_safe("casa") == "casa"
    assert csv_safe(None) == ""

    csv_text = format_vocabulary_csv(
        [
            {
                "term": "=bad",
                "gloss": "house",
                "pos": "noun",
                "context": "La casa.",
                "article_slug": "story-1",
                "interval_days": 3.25,
                "stability": 4.5,
                "difficulty": 2.125,
                "ipa": "/ˈkasa/",
                "pronunciation_note": "",
                "reading": "",
                "hanja": "",
            }
        ],
        target_name="Spanish",
        base_name="English",
    )
    lines = csv_text.strip().splitlines()
    assert lines[0].startswith("Spanish,English,Part of speech,")
    assert "'=bad,house,noun,La casa.,story-1,3.2,4.50,2.12,/ˈkasa/,,," in lines[1]


def test_build_vocabulary_index_and_review_card_hydration() -> None:
    library_index = {
        "casa": {"term": "casa", "gloss": "house", "articles": [{"slug": "s1"}, {"slug": "s2"}]},
        "perro": {"term": "perro", "gloss": "dog", "articles": [{"slug": "s1"}]},
    }
    joined = build_vocabulary_index(library_index, {"casa"})
    assert joined == {
        "s1": [{"term": "casa", "gloss": "house"}],
        "s2": [{"term": "casa", "gloss": "house"}],
    }

    class _StubArticle:
        def context_with_runs_for(self, term: str) -> tuple[str, list[dict[str, str]]]:
            return f"Context for {term}.", [{"lang": "es", "text": term}]

        def context_runs_for(self, context: str) -> list[dict[str, str]]:
            return [{"lang": "es", "text": context}]

    class _StubLibrary:
        def get(self, slug: str) -> Any:
            return SimpleNamespace(article=_StubArticle()) if slug == "s1" else None

    lib = _StubLibrary()

    # Missing context -> derives both context and runs
    ctx, runs = hydrate_context_and_runs(lib, article_slug="s1", term="hola", context="", context_runs=None)
    assert ctx == "Context for hola."
    assert runs == [{"lang": "es", "text": "hola"}]

    # Existing context without runs -> derives runs only
    ctx2, runs2 = hydrate_context_and_runs(lib, article_slug="s1", term="hola", context="Hola.", context_runs=None)
    assert ctx2 == "Hola."
    assert runs2 == [{"lang": "es", "text": "Hola."}]

    # Missing article -> no-op
    assert hydrate_context_and_runs(lib, article_slug="missing", term="hola", context="", context_runs=None) == (
        "",
        None,
    )

    cards: list[dict[str, Any]] = [
        {"article_slug": "s1", "term": "casa", "context": "", "context_runs": None},
        {"article_slug": "s1", "term": "gato", "context": "El gato.", "context_runs": None},
    ]
    enrich_review_cards(cards, lib)
    assert cards[0]["context"] == "Context for casa."
    assert cards[0]["context_runs"] == [{"lang": "es", "text": "casa"}]
    assert cards[1]["context"] == "El gato."
    assert cards[1]["context_runs"] == [{"lang": "es", "text": "El gato."}]

    # Single card helper preserves existing context_runs
    card_done: dict[str, Any] = {
        "article_slug": "s1",
        "term": "sol",
        "context": "El sol.",
        "context_runs": [{"lang": "es", "text": "existing"}],
    }
    hydrate_card_context(card_done, lib)
    assert card_done["context_runs"] == [{"lang": "es", "text": "existing"}]


# ------------------------------------------------------------------ Settings & api/sse.py --


def test_settings_redact_secrets_covers_all_four_api_key_fields(tmp_path: Path) -> None:
    settings = Settings(
        corpus_dir=tmp_path / "corpus",
        data_dir=tmp_path / "data",
        llm_api_key="sk-default-1111",
        lookup_llm_api_key="sk-lookup-2222",
        weave_llm_api_key="sk-weave-3333",
        tts_api_key="sk-tts-4444",
    )
    assert set(settings.secret_values()) == {
        "sk-default-1111",
        "sk-lookup-2222",
        "sk-weave-3333",
        "sk-tts-4444",
    }
    msg = "leaked sk-default-1111 sk-lookup-2222 sk-weave-3333 sk-tts-4444 ok"
    redacted = settings.redact_secrets(msg)
    for secret in settings.secret_values():
        assert secret not in redacted
    assert redacted.count("***") == 4
    assert "ok" in redacted


def test_sse_helpers_cache_hit_redaction_and_generic_error(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert format_sse("delta", {"text": "hola"}) == 'event: delta\ndata: {"text": "hola"}\n\n'
    assert redact_error_detail("plain", SimpleNamespace(settings=None)) == "plain"

    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(
        corpus_dir=corpus_dir,
        data_dir=tmp_path / "data",
        tts_api_key="sk-tts-secret-9999",
    )
    application = App(settings)
    try:
        async def _collect(resp: Any) -> str:
            chunks: list[str] = []
            async for chunk in resp.body_iterator:
                chunks.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk))
            return "".join(chunks)

        # 1. Cache miss writes cache, subsequent call serves cache hit
        calls = 0

        def _gen() -> Any:
            nonlocal calls
            calls += 1
            yield "Hello "
            yield "world"

        resp1 = cached_sse_stream(
            application=application,
            key="sse-k1",
            field_name="explanation",
            stream_fn=_gen,
            finalize=lambda s: s,
            log_label="test_stream",
            log_context="pair=en-es",
            generic_error_detail="boom",
        )
        events1 = _parse_sse(asyncio.run(_collect(resp1)))
        assert events1[-1] == ("done", {"explanation": "Hello world", "cached": False})
        assert calls == 1

        resp2 = cached_sse_stream(
            application=application,
            key="sse-k1",
            field_name="explanation",
            stream_fn=_gen,
            finalize=lambda s: s,
            log_label="test_stream",
            log_context="pair=en-es",
            generic_error_detail="boom",
        )
        events2 = _parse_sse(asyncio.run(_collect(resp2)))
        assert events2 == [
            ("delta", {"text": "Hello world"}),
            ("done", {"explanation": "Hello world", "cached": True}),
        ]
        assert calls == 1

        # 2. LLMError redacts even tts_api_key via centralized Settings.redact_secrets
        def _leaky_llm() -> Any:
            raise LLMError("bad key sk-tts-secret-9999")
            yield ""  # pragma: no cover

        token = set_request_id("req-sse-redact")
        try:
            resp3 = cached_sse_stream(
                application=application,
                key="sse-k2",
                field_name="explanation",
                stream_fn=_leaky_llm,
                finalize=lambda s: s,
                log_label="test_stream",
                log_context="pair=en-es",
                generic_error_detail="boom",
            )
        finally:
            reset_request_id(token)
        events3 = _parse_sse(asyncio.run(_collect(resp3)))
        assert events3[0][0] == "error"
        assert "sk-tts-secret-9999" not in events3[0][1]["detail"]
        assert "***" in events3[0][1]["detail"]
        assert events3[0][1]["request_id"] == "req-sse-redact"

        # 3. Unexpected exception emits generic detail without leaking internals
        def _boom() -> Any:
            raise RuntimeError("secret internal failure")
            yield ""  # pragma: no cover

        with caplog.at_level(logging.ERROR, logger="diglot.sse"):
            resp4 = cached_sse_stream(
                application=application,
                key="sse-k3",
                field_name="explanation",
                stream_fn=_boom,
                finalize=lambda s: s,
                log_label="test_stream",
                log_context="pair=en-es",
                generic_error_detail="Generic failure.",
            )
            events4 = _parse_sse(asyncio.run(_collect(resp4)))
        assert events4[0][0] == "error"
        assert events4[0][1]["detail"] == "Generic failure."
        assert get_request_id() == "-"
    finally:
        application.jobs.stop()
        application.store.close()

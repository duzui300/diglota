"""Tests for preserving byline_hint, web progress copy, and URL retry fallback on TextSource."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api import create_app
from app.api.schemas.imports import ImportBody
from app.api.schemas.jobs import JobRetryParams
from app.config import Settings
from app.ingest import TextSource, import_article, resolve_import_source
from app.ingest.sources import _extract_text_source
from app.languages import get_pair
from app.llm import LLMClient, LLMResult
from app.runtime import App
from app.services.imports import _MAX_RETRY_TEXT_CHARS, _source_job_metadata, resolve_import_body
from app.tutor import Tutor


class _RecordingProgress:
    def __init__(self) -> None:
        self.steps: list[tuple[str, dict[str, Any]]] = []

    def step(self, name: str, **kwargs: Any) -> None:
        self.steps.append((name, kwargs))

    def check(self) -> None:
        pass


class _StubWeaveLLM(LLMClient):
    """Minimal LLM stub that returns deterministic focus, woven paragraphs, and anchors."""

    def __init__(self) -> None:
        super().__init__(base_url="http://localhost:9999/v1", api_key="test", model="stub-model")
        self.gate: threading.Event | None = None

    def complete(self, prompt: str, *args: Any, **kwargs: Any) -> LLMResult:
        if self.gate is not None:
            self.gate.wait(timeout=5.0)
        lower = prompt.lower()
        if "post-reading" in lower or "anchors" in lower or "grammar" in lower or "recycled" in lower:
            payload: dict[str, Any] = {
                "vocab": [{"term": "la ciudad", "gloss": "the city", "examples": ["La ciudad despierta temprano."]}],
                "grammar": [{"title": "Present tense", "example": "La ciudad despierta.", "explanation": "Regular verb."}],
            }
        elif "choosing the vocabulary" in lower or "vocabulary to teach" in lower:
            payload = {
                "inferred_level": "B1",
                "items": [{"target": "la ciudad", "base": "the city"}],
            }
        else:
            payload = {
                "paragraphs": [
                    "Every morning **la ciudad** (*the city*) wakes up with calm streets and bright cafes while readers enjoy their coffee and watch the sunlight cross the river.",
                    "Later in the afternoon **la ciudad** (*the city*) fills with music, conversation, and quiet bookshops where neighbors share stories about history and art.",
                ],
                "notes": [],
            }
        return LLMResult(text=json.dumps(payload), prompt_tokens=10, completion_tokens=10)


def test_import_body_and_job_retry_params_byline_hint_validation() -> None:
    # Backward-compatible when omitted
    omitted = ImportBody(text="hello world")
    assert omitted.byline_hint is None

    # Accepts up to 200 chars
    valid = ImportBody(text="hello world", byline_hint="  Elena Morales  ")
    assert valid.byline_hint == "  Elena Morales  "

    # Rejects > 200 chars
    with pytest.raises(ValidationError):
        ImportBody(text="hello world", byline_hint="A" * 201)

    # JobRetryParams accepts optional byline_hint
    rp = JobRetryParams(text="hello", source_url="https://example.com/a", byline_hint="Elena Morales")
    assert rp.byline_hint == "Elena Morales"
    assert JobRetryParams().byline_hint is None


def test_resolve_import_source_and_body_forward_and_strip_byline_hint() -> None:
    resolved = resolve_import_body(
        url=None,
        html=None,
        text="Article body text here.",
        source_url="https://example.com/story",
        title_hint="  My Story  ",
        byline_hint="  Jane Doe  ",
    )
    assert isinstance(resolved, TextSource)
    assert resolved.title_hint == "My Story"
    assert resolved.byline_hint == "Jane Doe"
    assert resolved.source_url == "https://example.com/story"

    blank_byline = resolve_import_source(
        text="Article body text here.",
        source_url="https://example.com/story",
        byline_hint="   ",
    )
    assert isinstance(blank_byline, TextSource)
    assert blank_byline.byline_hint is None

    # Passing an existing TextSource into resolve_import_source with a title_hint must preserve byline_hint
    preserved = resolve_import_source(
        source=TextSource(text="Body", source_url="https://example.com/s", byline_hint="Jane Doe"),
        title_hint="Added Title",
    )
    assert isinstance(preserved, TextSource)
    assert preserved.title_hint == "Added Title"
    assert preserved.byline_hint == "Jane Doe"


def test_extract_text_source_uses_web_progress_and_byline_hint_fallback() -> None:
    pair = get_pair("en-es")
    article_body = (
        "Morning light moves across the quiet harbor while boats prepare for the tide and local "
        "bakers open their doors along the stone promenade.\n\n"
        "Readers gather on the square to share essays, letters, and travel notes collected from "
        "coastal towns across the region."
    )

    # Link-reused TextSource with source_url and byline_hint -> "Reading the article" + byline preserved
    link_progress = _RecordingProgress()
    link_src = TextSource(
        text=article_body,
        source_url="https://example.com/harbor",
        title_hint="Harbor Morning",
        byline_hint="  Elena Morales  ",
    )
    link_extracted = _extract_text_source(
        link_src,
        resolved_pair=pair,
        min_words=10,
        effective_title_hint="Harbor Morning",
        progress=link_progress,
        blocks_fn=lambda text, **_: {"title": "Harbor Morning", "byline": None, "blocks": [{"kind": "p", "text": text}], "words": 40},
    )
    assert [step for step, _ in link_progress.steps] == ["Reading the article"]
    assert link_extracted.extracted["byline"] == "Elena Morales"
    assert link_extracted.final_url == "https://example.com/harbor"

    # When blocks_from_text already extracted a non-empty byline, keep it rather than overwriting
    kept_extracted = _extract_text_source(
        link_src,
        resolved_pair=pair,
        min_words=10,
        effective_title_hint="Harbor Morning",
        progress=None,
        blocks_fn=lambda text, **_: {"title": "Harbor Morning", "byline": "Detected Author", "blocks": [{"kind": "p", "text": text}], "words": 40},
    )
    assert kept_extracted.extracted["byline"] == "Detected Author"

    # Pasted text without source_url keeps "Reading what you pasted"
    paste_progress = _RecordingProgress()
    paste_src = TextSource(text=article_body, source_url=None, title_hint="My Paste")
    paste_extracted = _extract_text_source(
        paste_src,
        resolved_pair=pair,
        min_words=10,
        effective_title_hint="My Paste",
        progress=paste_progress,
        blocks_fn=lambda text, **_: {"title": "My Paste", "byline": None, "blocks": [{"kind": "p", "text": text}], "words": 40},
    )
    assert [step for step, _ in paste_progress.steps] == ["Reading what you pasted"]
    assert paste_extracted.extracted["byline"] is None
    assert paste_extracted.final_url == ""


def test_source_job_metadata_preserves_byline_and_url_retry_fallback() -> None:
    base_params = {"level": "B1", "ratio": 0.25, "weave": "word", "language_pair": "en-es"}

    # Short TextSource with byline_hint includes byline_hint in retry_params
    short_src = TextSource(
        text="Short article text.",
        source_url="https://example.com/short",
        title_hint="Short Story",
        byline_hint="Elena Morales",
    )
    label, retry = _source_job_metadata(short_src, None, base_params)
    assert label == "Short Story"
    assert retry == {
        "text": "Short article text.",
        "source_url": "https://example.com/short",
        "title_hint": "Short Story",
        "byline_hint": "Elena Morales",
        **base_params,
    }

    # Long TextSource (> 50,000 chars) WITH source_url falls back to URL retry params
    long_text = "word " * ((_MAX_RETRY_TEXT_CHARS // 5) + 50)
    assert len(long_text) > _MAX_RETRY_TEXT_CHARS
    long_link_src = TextSource(
        text=long_text,
        source_url="https://example.com/long-essay",
        title_hint="Long Essay",
        byline_hint="Elena Morales",
    )
    label_long, retry_long = _source_job_metadata(long_link_src, None, base_params)
    assert label_long == "Long Essay"
    assert retry_long == {
        "url": "https://example.com/long-essay",
        "title_hint": "Long Essay",
        **base_params,
    }
    assert "text" not in retry_long

    # Long pasted TextSource WITHOUT source_url still omits retry params
    long_paste_src = TextSource(text=long_text, source_url=None, title_hint="Long Paste")
    _, retry_paste = _source_job_metadata(long_paste_src, None, base_params)
    assert retry_paste is None


def test_post_api_import_writes_author_byline_and_long_text_url_retry(tmp_path: Path) -> None:
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)

    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir)
    application = App(settings)
    stub_llm = _StubWeaveLLM()
    application.tutor = Tutor(stub_llm)

    # 1. End-to-end import_article with TextSource(byline_hint=...) writes Author metadata + reader byline
    body_text = (
        "Every morning the city wakes up with calm streets and bright cafes while readers enjoy "
        "their coffee and watch the sunlight cross the river.\n\n"
        "Later in the afternoon the city fills with music, conversation, and quiet bookshops where "
        "neighbors share stories about history and art."
    )
    progress = _RecordingProgress()
    report = import_article(
        settings=settings,
        tutor=stub_llm,
        source=TextSource(
            text=body_text,
            source_url="https://example.com/city-morning",
            title_hint="City Morning",
            byline_hint="Elena Morales",
        ),
        progress=progress,
        min_words=20,
        pair=get_pair("en-es"),
    )
    saved_md = Path(report["path"]).read_text(encoding="utf-8")
    assert "- **Author:** Elena Morales" in saved_md
    assert "**By Elena Morales**" in saved_md
    assert any(step == "Reading the article" for step, _ in progress.steps)
    assert not any(step == "Reading what you pasted" for step, _ in progress.steps)

    # 2. POST /api/import forwards byline_hint on short Link text and exposes URL retry on long Link text
    fastapi_app = create_app(application)
    with TestClient(fastapi_app) as client:
        resp_short = client.post(
            "/api/import",
            json={
                "text": body_text,
                "source_url": "https://example.com/short-via-api",
                "title_hint": "API Short",
                "byline_hint": "  Clara Vega  ",
                "level": "B1",
                "ratio": 0.25,
                "weave": "chunk",
            },
        )
        assert resp_short.status_code == 200
        job_id = resp_short.json()["job_id"]

        # Wait for the short background job to settle to failed; failed jobs expose retry_params
        job_data: dict = {}
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            job_data = client.get(f"/api/jobs/{job_id}").json()
            if job_data["status"] in ("done", "failed", "cancelled"):
                break
            time.sleep(0.02)
        assert job_data["status"] == "failed"
        assert job_data["retry_params"]["byline_hint"] == "Clara Vega"
        assert job_data["retry_params"]["source_url"] == "https://example.com/short-via-api"

        long_body = ("This is a long web article sentence. " * 2000)
        assert _MAX_RETRY_TEXT_CHARS < len(long_body) <= 500_000
        gate = threading.Event()
        stub_llm.gate = gate
        try:
            resp_long = client.post(
                "/api/import",
                json={
                    "text": long_body,
                    "source_url": "https://example.com/long-via-api",
                    "title_hint": "API Long",
                    "byline_hint": "Clara Vega",
                    "level": "B1",
                    "ratio": 0.25,
                    "weave": "chunk",
                },
            )
            assert resp_long.status_code == 200
            long_job_id = resp_long.json()["job_id"]
            long_job = application.jobs.get(long_job_id)
            assert long_job is not None
            long_job_data = client.get(f"/api/jobs/{long_job_id}").json()
            assert long_job_data["status"] != "failed"
            assert long_job_data["retry_params"] is None
            assert long_job.retry_params == {
                "url": "https://example.com/long-via-api",
                "title_hint": "API Long",
                "level": "B1",
                "ratio": 0.25,
                "weave": "chunk",
                "language_pair": "en-es",
            }
        finally:
            gate.set()
            stub_llm.gate = None

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            status = client.get(f"/api/jobs/{long_job_id}").json()["status"]
            if status in ("done", "failed", "cancelled"):
                break
            time.sleep(0.02)

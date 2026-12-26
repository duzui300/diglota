"""Wave 23B backend tests: URL duplicate matching in /api/import/inspect and clearing stale context_runs."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import server as server_mod
from app.api.schemas.imports import InspectBody
from app.api.schemas.vocabulary import UpdateWordBody
from app.config import Settings
from app.server import App

SAMPLE_EN_ES_LESSON = """### Article Identification & Preview

- **Article Title:** Coffee in Madrid
- **Author:** Someone
- **URL:** https://example.com/articles/coffee-madrid/
- **Language Pair:** en-es

# Coffee in Madrid

I ordered **un café** (*a coffee*) at the corner shop this morning.
"""

SAMPLE_EN_FR_LESSON = """### Article Identification & Preview

- **Article Title:** Café à Paris
- **Author:** Someone
- **URL:** https://example.com/articles/paris-cafe
- **Language Pair:** en-fr

# Café à Paris

I ordered **un café** (*a coffee*) near the river this morning.
"""


def _sample_html(title: str, canonical: str | None = None) -> str:
    canonical_tag = f'<link rel="canonical" href="{canonical}">' if canonical else ""
    paras = [
        (
            f"Section {i}: Morning coffee in Madrid brings neighbors together around small marble tables "
            "while bakers slide trays of warm pastries across the counter and travelers plan "
            "their walk through the old plazas and shaded avenues before noon."
        )
        for i in range(1, 6)
    ]
    body = "".join(f"<p>{p}</p>" for p in paras)
    return f"<html><head><title>{title}</title>{canonical_tag}</head><body><article>{body}</article></body></html>"


@pytest.fixture()
def isolated_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> App:
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    data = tmp_path / "data"
    library_dir = data / "library"
    library_dir.mkdir(parents=True)

    (library_dir / "coffee-madrid.md").write_text(SAMPLE_EN_ES_LESSON, encoding="utf-8")
    (library_dir / "paris-cafe.md").write_text(SAMPLE_EN_FR_LESSON, encoding="utf-8")

    settings = Settings(data_dir=data, corpus_dir=corpus)
    application = App(settings=settings)
    monkeypatch.setattr(server_mod.app.state, "app", application, raising=False)
    return application


class TestImportInspectDuplicates:
    def test_matches_existing_source_url_in_active_pair(
        self,
        isolated_app: App,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        html = _sample_html("Coffee in Madrid")
        monkeypatch.setattr(
            "app.api.routes.imports.fetch_url",
            lambda url, **kwargs: (html, "https://Example.com/articles/coffee-madrid#top"),
        )
        res = server_mod.import_inspect(
            InspectBody(url="https://example.com/articles/coffee-madrid")
        )
        assert res["ok"] is True
        assert res["duplicate"] == {
            "slug": "coffee-madrid",
            "title": "Coffee in Madrid",
            "match": "same source",
        }

    def test_matches_existing_canonical_url_in_active_pair(
        self,
        isolated_app: App,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        html = _sample_html(
            "Coffee Redirect",
            canonical="https://example.com/articles/coffee-madrid/",
        )
        monkeypatch.setattr(
            "app.api.routes.imports.fetch_url",
            lambda url, **kwargs: (html, "https://short.example.org/c1"),
        )
        res = server_mod.import_inspect(InspectBody(url="https://short.example.org/c1"))
        assert res["ok"] is True
        assert res["duplicate"] == {
            "slug": "coffee-madrid",
            "title": "Coffee in Madrid",
            "match": "same canonical url",
        }

    def test_scopes_duplicate_matching_to_active_language_pair(
        self,
        isolated_app: App,
    ) -> None:
        text = " ".join(["A quiet walk along the river in Paris."] * 25)
        # Active pair is en-es; paris-cafe belongs to en-fr -> no duplicate
        res_es = server_mod.import_inspect(
            InspectBody(text=text, source_url="https://example.com/articles/paris-cafe")
        )
        assert res_es["ok"] is True
        assert res_es["duplicate"] is None

        # Switch active pair to en-fr -> duplicate detected
        isolated_app.settings.update_saved({"active_pair": "en-fr"})
        isolated_app.reload_models()
        res_fr = server_mod.import_inspect(
            InspectBody(text=text, source_url="https://example.com/articles/paris-cafe")
        )
        assert res_fr["ok"] is True
        assert res_fr["duplicate"] == {
            "slug": "paris-cafe",
            "title": "Café à Paris",
            "match": "same source",
        }


class TestVocabularyUpdateContextRuns:
    def test_preserves_context_runs_on_non_context_edits(
        self,
        isolated_app: App,
    ) -> None:
        runs = [
            {"role": "base", "text": "I ordered"},
            {"role": "target", "text": "un café"},
        ]
        saved = isolated_app.store.add_word(
            term="café",
            lemma="café",
            gloss="coffee",
            pos="noun",
            context="I ordered un café.",
            context_runs=runs,
            language_pair="en-es",
        )
        word_id = int(saved["id"])

        res = server_mod.update_word(
            word_id,
            UpdateWordBody(gloss="espresso", pos="noun", note="morning drink"),
        )
        assert res["word"]["gloss"] == "espresso"
        assert res["word"]["context"] == "I ordered un café."
        assert res["word"]["context_runs"] == runs

        # Passing the exact same context string also preserves context_runs
        res_same = server_mod.update_word(
            word_id,
            UpdateWordBody(context="I ordered un café."),
        )
        assert res_same["word"]["context_runs"] == runs

    def test_clears_context_runs_when_context_changes(
        self,
        isolated_app: App,
    ) -> None:
        runs = [
            {"role": "base", "text": "I ordered"},
            {"role": "target", "text": "un café"},
        ]
        saved = isolated_app.store.add_word(
            term="café",
            lemma="café",
            gloss="coffee",
            pos="noun",
            context="I ordered un café.",
            context_runs=runs,
            language_pair="en-es",
        )
        word_id = int(saved["id"])

        res = server_mod.update_word(
            word_id,
            UpdateWordBody(context="We drank café con leche."),
        )
        assert res["word"]["context"] == "We drank café con leche."
        assert res["word"]["context_runs"] is None

        stored = isolated_app.store.get_word(word_id, include_preview=False)
        assert stored is not None
        assert stored["context"] == "We drank café con leche."
        assert stored["context_runs"] is None

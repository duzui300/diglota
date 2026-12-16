"""End-to-end tests for multi-pair (en-es / en-fr) schema v3 isolation,
pair-aware domain modules, and live language-pair switching.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import diglot, ingest, levels, server, tutor  # noqa: E402
from app.config import Settings  # noqa: E402
from app.languages import EN_ES_PAIR, EN_FR_PAIR  # noqa: E402
from app.store import Store  # noqa: E402


_ES_ARTICLE = """### Article Identification & Preview

- **Article Title:** Spanish Painting
- **Author:** Lucia
- **Language Pair:** en-es

# Spanish Painting

The museum opened early. **La pintura moderna** (*modern painting*) sigue cambiando
cómo miramos el mundo, y cada generación descubre nuevas formas de expresión.
"""

_FR_ARTICLE = """### Article Identification & Preview

- **Article Title:** French Painting
- **Author:** Claire
- **Language Pair:** en-fr

# French Painting

The museum opened early. **La peinture moderne** (*modern painting*) continue de transformer
notre regard sur le monde, et chaque génération découvre une nouvelle manière de voir.
"""


def test_cognate_word_isolated_across_pairs_in_single_db(tmp_path):
    store = Store(tmp_path / "multi.db")
    try:
        es_word = store.add_word(term="animal", gloss="animal (es)", language_pair="en-es")
        fr_word = store.add_word(term="animal", gloss="animal (fr)", language_pair="en-fr")

        assert es_word["id"] != fr_word["id"]
        assert es_word["gloss"] == "animal (es)"
        assert fr_word["gloss"] == "animal (fr)"

        raw_count = store.conn.execute("SELECT COUNT(*) FROM words WHERE lemma = 'animal'").fetchone()[0]
        assert raw_count == 2

        assert store.word_count(language_pair="en-es") == 1
        assert store.word_count(language_pair="en-fr") == 1

        es_words = store.list_words(language_pair="en-es")
        fr_words = store.list_words(language_pair="en-fr")
        assert len(es_words) == 1 and es_words[0]["gloss"] == "animal (es)"
        assert len(fr_words) == 1 and fr_words[0]["gloss"] == "animal (fr)"

        es_cards = store.due_cards(language_pair="en-es")
        fr_cards = store.due_cards(language_pair="en-fr")
        assert len(es_cards) == 1 and es_cards[0]["language_pair"] == "en-es"
        assert len(fr_cards) == 1 and fr_cards[0]["language_pair"] == "en-fr"

        store.log_lookup(term="animal", lemma="animal", gloss="animal", language_pair="en-fr")
        store.log_lookup(term="animal", lemma="animal", gloss="animal", language_pair="en-fr")
        store.log_lookup(term="oiseau", lemma="oiseau", gloss="bird", language_pair="en-fr")
        store.log_lookup(term="oiseau", lemma="oiseau", gloss="bird", language_pair="en-fr")
        assert [r["lemma"] for r in store.frequent_lookups(minimum=2, language_pair="en-fr")] == ["oiseau"]
        assert store.frequent_lookups(minimum=2, language_pair="en-es") == []
    finally:
        store.close()


def test_progress_and_events_isolate_by_pair(tmp_path):
    store = Store(tmp_path / "iso.db")
    try:
        store.save_progress("shared-slug", position=0.8, seconds=120, completed=True, language_pair="en-es")
        store.save_progress("shared-slug", position=0.2, seconds=30, completed=False, language_pair="en-fr")
        assert store.progress_for("shared-slug", language_pair="en-es")["completed_at"] is not None
        assert store.progress_for("shared-slug", language_pair="en-fr")["completed_at"] is None
        assert store.progress_for("shared-slug", language_pair="en-fr")["position"] == 0.2

        store.log_event("read", slug="shared-slug", amount=120, language_pair="en-es")
        assert store.streak(language_pair="en-es")["current"] >= 1
        assert store.streak(language_pair="en-fr")["current"] == 0
    finally:
        store.close()


def test_hot_switching_active_pair_updates_all_api_surfaces_and_validates(tmp_path):
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir()
    (corpus_dir / "spanish-painting.md").write_text(_ES_ARTICLE, encoding="utf-8")
    (corpus_dir / "french-painting.md").write_text(_FR_ARTICLE, encoding="utf-8")

    settings = Settings(
        corpus_dir=corpus_dir,
        data_dir=data_dir,
        llm_base_url="",
        llm_api_key="",
        llm_model="",
    )
    application = server.App(settings)
    previous = getattr(server.app.state, "app", None)
    server.app.state.app = application
    try:
        client = TestClient(server.app, headers={"X-Diglota-Request": "1"})

        assert client.get("/api/status").json()["active_pair"] == "en-es"
        lib_es = client.get("/api/library").json()
        assert [a["slug"] for a in lib_es["articles"]] == ["spanish-painting"]

        client.post("/api/word/save", json={"term": "pintura", "gloss": "painting"})
        assert client.get("/api/words").json()["total"] == 1
        assert "w:pintura" in client.get("/api/glossary").json()["entries"]

        bad = client.post("/api/settings", json={"active_pair": "en-klingon"})
        assert bad.status_code == 400

        switched = client.post("/api/settings", json={"active_pair": "en-fr"})
        assert switched.status_code == 200
        assert switched.json()["active_pair"] == "en-fr"

        status_fr = client.get("/api/status").json()
        assert status_fr["active_pair"] == "en-fr"
        assert status_fr["language"]["id"] == "en-fr"
        assert status_fr["articles"] == 1
        assert status_fr["words"] == 0
        assert len(status_fr["languages"]) >= 2

        lib_fr = client.get("/api/library").json()
        assert [a["slug"] for a in lib_fr["articles"]] == ["french-painting"]
        assert client.get("/api/words").json()["total"] == 0
        assert client.get("/api/stats").json()["words"] == 0

        glossary_fr = client.get("/api/glossary").json()["entries"]
        assert "w:la peinture moderne" in glossary_fr
        assert "w:pintura" not in glossary_fr

        client.post("/api/word/save", json={"term": "peinture", "gloss": "painting"})
        assert client.get("/api/words").json()["total"] == 1
        assert client.get("/api/stats").json()["words"] == 1
        assert "w:peinture" in client.get("/api/glossary").json()["entries"]

        options_fr = client.get("/api/import/options").json()
        assert "French" in options_fr["levels"][0]["gloss_rate"]
    finally:
        application.jobs.stop()
        application.store.close()
        server.app.state.app = previous


def test_assemble_markdown_emits_language_pair_and_round_trips_en_fr():
    md = ingest.assemble_markdown(
        title="La Lumière",
        byline="Claire",
        url="https://example.com/lumiere",
        preview="A brief preview.",
        items=[("p", "The painter looked closely. **La lumière** (*the light*) change tout dans la pièce.")],
        vocab=[{"term": "la lumière", "gloss": "the light", "examples": ["La lumière change tout."]}],
        grammar=[{"title": "Present tense", "example": "La lumière change tout.", "explanation": "Simple present."}],
        focus=[{"es": "la lumière", "en": "the light"}],
        level="B1",
        target=0.4,
        requested_level=levels.resolve_level("B1"),
        pair=EN_FR_PAIR,
    )
    assert "- **Language Pair:** en-fr" in md
    assert "- **French:** about 40%" in md

    reparsed = diglot.parse_article(md, fallback_slug="la-lumiere")
    assert reparsed is not None
    assert reparsed.language_pair == "en-fr"
    assert reparsed.base_lang == "en"
    assert reparsed.target_lang == "fr"
    assert reparsed.stats()["target_words"] > 0


def test_tutor_and_levels_are_french_aware_and_cache_keys_separate_pairs():
    recorded_prompts: list[tuple[str, str]] = []

    class FakeResult:
        def __init__(self, text: str) -> None:
            self.text = text

    class FakeClient:
        model = "fake-model"
        is_local = False

        def complete(self, prompt: str, *, system: str = "", **kwargs: Any) -> FakeResult:
            recorded_prompts.append((system, prompt))
            return FakeResult("- **Means:** modern painting")

        def complete_json(self, prompt: str, *, system: str = "", **kwargs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
            recorded_prompts.append((system, prompt))
            return {"lemma": "peinture", "gloss": "painting"}, {}

    fr_tutor = tutor.Tutor(FakeClient(), pair=EN_FR_PAIR)
    fr_tutor.explain(text="la peinture", sentence="La peinture moderne change tout.")
    fr_tutor.gloss_word(word="peinture", sentence="La peinture moderne change tout.", article_title="Art")

    assert all("French" in sys_p and "Spanish" not in sys_p for sys_p, _ in recorded_prompts)
    assert any("French" in usr_p and "Spanish" not in usr_p for _, usr_p in recorded_prompts)

    desc = levels.describe(levels.resolve_level("A1"), 0.22, "chunk", pair=EN_FR_PAIR)
    assert "French" in desc and "Spanish" not in desc

    key_es = tutor.cache_key("explain", "animal", pair=EN_ES_PAIR)
    key_fr = tutor.cache_key("explain", "animal", pair=EN_FR_PAIR)
    assert key_es != key_fr
    assert ":en-fr:" in key_fr


def test_legacy_v2_db_is_backed_up_and_recreated_with_v5_indexes(tmp_path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE words (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lemma TEXT NOT NULL UNIQUE,
            term TEXT NOT NULL,
            created_at TEXT NOT NULL,
            language_pair TEXT NOT NULL DEFAULT 'en-es'
        );
        INSERT INTO words (lemma, term, created_at) VALUES ('casa', 'casa', '2026-01-01');
        PRAGMA user_version = 2;
    """)
    conn.commit()
    conn.close()

    store = Store(db_path)
    try:
        assert store.conn.execute("PRAGMA user_version").fetchone()[0] == 5
        backups = list((tmp_path / "backups").glob("legacy-legacy-v2-*.db"))
        assert len(backups) == 1

        indexes = {
            row[0]
            for row in store.conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
        }
        expected_indexes = {
            "idx_lookups_pair_at",
            "idx_words_pair_created",
            "idx_article_progress_pair_completed",
            "idx_events_at",
        }
        assert expected_indexes.issubset(indexes)
    finally:
        store.close()

"""Tests for SRS mastery stage mapping and adaptive reader article payloads."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import server, vocab  # noqa: E402
from app.config import Settings  # noqa: E402
from app.languages import EN_ES_PAIR, EN_FR_PAIR  # noqa: E402


_ES_ARTICLE = """### Article Identification & Preview

- **Article Title:** Memoria y Lectura
- **Author:** Elena Morales
- **Language Pair:** en-es

# Memoria y Lectura

Every reader notices that **el idioma** (*the language*) becomes clearer as **la cuestión**
(*the question*) repeats, and **vuelve** (*returns*) naturally in every chapter.
"""

_FR_ARTICLE = """### Article Identification & Preview

- **Article Title:** Peinture Moderne
- **Author:** Claire Martin
- **Language Pair:** en-fr

# Peinture Moderne

The museum opened early. **La peinture** (*the painting*) et **la lumière** (*the light*)
transforment notre regard sur l'art contemporain.
"""


def test_known_stage_map_stages_due_and_precedence_en_es():
    ref_now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    past = (ref_now - timedelta(hours=3)).isoformat(timespec="seconds")
    future = (ref_now + timedelta(days=5)).isoformat(timespec="seconds")

    deck = [
        {"term": "palabra", "lemma": "palabra", "stage": "new", "reps": 0, "lapses": 0, "due_at": past},
        {"term": "vuelve", "lemma": "volver", "stage": "learning", "reps": 0, "lapses": 1, "due_at": past},
        {"term": "el idioma", "lemma": "el idioma", "stage": "young", "reps": 2, "lapses": 0, "due_at": future},
        {"term": "la cuestión", "lemma": "la cuestión", "stage": "mature", "reps": 5, "lapses": 0, "due_at": future},
        {"term": "cuestiones", "lemma": "cuestión", "stage": "learning", "due": True},
    ]

    result = vocab.known_stage_map(deck, pair=EN_ES_PAIR, now=ref_now)

    assert result["lemmas"]["palabra"] == "new"
    assert "palabra" not in result["due_lemmas"]

    assert result["lemmas"]["volver"] == "learning"
    assert result["lemmas"]["vuelve"] == "learning"
    assert result["stems"][vocab.stem("vuelve", pair=EN_ES_PAIR)] == "learning"
    assert vocab.stem("volver", pair=EN_ES_PAIR) in result["due_stems"]
    assert "volver" in result["due_lemmas"]

    assert result["lemmas"]["el idioma"] == "young"
    assert result["lemmas"]["idioma"] == "young"
    assert result["stems"][vocab.stem("idioma", pair=EN_ES_PAIR)] == "young"
    assert "idioma" not in result["due_lemmas"]

    # Shared stem keeps mature mastery while due_stems still records the due card.
    assert result["lemmas"]["la cuestion"] == "mature"
    assert result["lemmas"]["cuestion"] == "mature"
    cuestion_stem = vocab.stem("cuestión", pair=EN_ES_PAIR)
    assert result["stems"][cuestion_stem] == "mature"
    assert cuestion_stem in result["due_stems"]
    assert "cuestiones" in result["due_lemmas"]


def test_known_stage_map_handles_french_inflections_and_elisions():
    deck = [
        {"term": "l'art", "lemma": "art", "stage": "mature", "due": False},
        {"term": "la peinture", "lemma": "peinture", "stage": "young", "due": True},
        {"term": "parlaient", "lemma": "parler", "stage": "mature", "due": False},
        {"term": "parlons", "lemma": "parler", "stage": "new", "due": False},
    ]

    result = vocab.known_stage_map(deck, pair=EN_FR_PAIR)

    assert result["lemmas"]["l'art"] == "mature"
    assert result["lemmas"]["art"] == "mature"
    assert result["lemmas"]["peinture"] == "young"
    assert "peinture" in result["due_lemmas"]
    assert vocab.stem("peintures", pair=EN_FR_PAIR) in result["due_stems"]

    parler_stem = vocab.stem("parler", pair=EN_FR_PAIR)
    assert parler_stem == vocab.stem("parlaient", pair=EN_FR_PAIR)
    assert result["stems"][parler_stem] == "mature"
    assert parler_stem not in result["due_stems"]


def test_article_endpoint_returns_pair_scoped_known_stages(tmp_path: Path):
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir()
    (corpus_dir / "memoria.md").write_text(_ES_ARTICLE, encoding="utf-8")
    (corpus_dir / "peinture.md").write_text(_FR_ARTICLE, encoding="utf-8")

    settings = Settings(
        corpus_dir=corpus_dir,
        data_dir=data_dir,
        llm_base_url="",
        llm_api_key="",
        llm_model="",
        typesafe_api_key="",
    )
    application = server.App(settings)
    previous = getattr(server.app.state, "app", None)
    server.app.state.app = application
    try:
        store = application.store
        w_mature = store.add_word(term="el idioma", lemma="idioma", gloss="language", language_pair="en-es")
        w_due = store.add_word(term="volver", lemma="volver", gloss="to return", language_pair="en-es")
        w_new = store.add_word(term="la cuestión", lemma="cuestión", gloss="question", language_pair="en-es")
        w_fr = store.add_word(term="peinture", lemma="peinture", gloss="painting", language_pair="en-fr")

        past_due = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
        future_due = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds")
        with store.write() as conn:
            conn.execute(
                "UPDATE cards SET interval_days = 25.0, reps = 4, lapses = 0, due_at = ? WHERE word_id = ?",
                (future_due, w_mature["id"]),
            )
            conn.execute(
                "UPDATE cards SET interval_days = 3.0, reps = 2, lapses = 0, due_at = ? WHERE word_id = ?",
                (past_due, w_due["id"]),
            )
            conn.execute(
                "UPDATE cards SET interval_days = 24.0, reps = 4, lapses = 0, due_at = ? WHERE word_id = ?",
                (future_due, w_fr["id"]),
            )

        assert w_new["id"] > 0

        client = TestClient(server.app, headers={"X-Diglota-Request": "1"})

        es_resp = client.get("/api/article/memoria")
        assert es_resp.status_code == 200
        es_stages = es_resp.json()["known_stages"]

        assert es_stages["lemmas"]["idioma"] == "mature"
        assert es_stages["stems"][vocab.stem("idioma", pair=EN_ES_PAIR)] == "mature"
        assert es_stages["lemmas"]["volver"] == "young"
        assert "volver" in es_stages["due_lemmas"]
        assert vocab.stem("vuelve", pair=EN_ES_PAIR) in es_stages["due_stems"]
        assert es_stages["lemmas"]["cuestion"] == "new"
        assert "cuestion" not in es_stages["due_lemmas"]
        assert "peinture" not in es_stages["lemmas"]

        switch = client.post("/api/settings", json={"active_pair": "en-fr"})
        assert switch.status_code == 200

        fr_resp = client.get("/api/article/peinture")
        assert fr_resp.status_code == 200
        fr_stages = fr_resp.json()["known_stages"]

        assert fr_stages["lemmas"]["peinture"] == "mature"
        assert fr_stages["stems"][vocab.stem("peinture", pair=EN_FR_PAIR)] == "mature"
        assert "idioma" not in fr_stages["lemmas"]
        assert "volver" not in fr_stages["lemmas"]
    finally:
        application.jobs.stop()
        application.store.close()
        server.app.state.app = previous

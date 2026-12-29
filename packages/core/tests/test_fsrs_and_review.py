"""Tests for pure-Python FSRS-5 scheduling, review undo, leech flags, and cloze API."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import srs
from app.api import create_app
from app.config import Settings
from app.runtime import App

NOW = datetime(2026, 10, 1, 12, 0, 0, tzinfo=UTC)


def test_fsrs_initial_stability_and_intervals_order():
    new_card = srs.CardState()
    again = srs.review(new_card, 1, NOW)
    hard = srs.review(new_card, 2, NOW)
    good = srs.review(new_card, 3, NOW)
    easy = srs.review(new_card, 4, NOW)

    assert again.stability == pytest.approx(srs.DEFAULT_WEIGHTS[0])
    assert hard.stability == pytest.approx(srs.DEFAULT_WEIGHTS[1])
    assert good.stability == pytest.approx(srs.DEFAULT_WEIGHTS[2])
    assert easy.stability == pytest.approx(srs.DEFAULT_WEIGHTS[3])

    assert again.state == srs.STATE_RELEARNING
    assert again.lapses == 1
    assert datetime.fromisoformat(again.due_at) == NOW + timedelta(minutes=srs.RELEARN_MINUTES)
    assert again.interval_days < hard.interval_days < good.interval_days < easy.interval_days


def test_fsrs_forgetting_curve_and_next_interval_identity():
    assert srs.forgetting_curve(0.0, 10.0) == pytest.approx(1.0)
    assert srs.forgetting_curve(10.0, 10.0) == pytest.approx(0.9)
    assert srs.next_interval(10.0, retention=0.9) == pytest.approx(10.0)
    assert srs.next_interval(10.0, retention=0.95) < srs.next_interval(10.0, retention=0.9)
    assert srs.next_interval(10.0, retention=0.8) > srs.next_interval(10.0, retention=0.9)


def test_fsrs_retrievability_decays_over_elapsed_time():
    assert srs.retrievability(srs.CardState(), NOW) == 0.0
    card = srs.review(srs.CardState(), 3, NOW)
    r0 = srs.retrievability(card, NOW)
    r_half = srs.retrievability(card, NOW + timedelta(days=card.stability / 2))
    r_full = srs.retrievability(card, NOW + timedelta(days=card.stability))
    assert r0 == pytest.approx(1.0)
    assert r_full == pytest.approx(0.9)
    assert r0 > r_half > r_full > 0.0


def test_fsrs_late_recall_grows_stability_more_than_early_recall():
    base = srs.review(srs.CardState(), 3, NOW)
    early = srs.review(base, 3, NOW + timedelta(days=1))
    on_time = srs.review(base, 3, NOW + timedelta(days=4))
    late = srs.review(base, 3, NOW + timedelta(days=8))
    assert early.stability < on_time.stability < late.stability
    assert early.interval_days < on_time.interval_days < late.interval_days


def test_fsrs_lapse_drops_stability_and_flags_leech_at_four_lapses():
    card = srs.review(srs.CardState(), 4, NOW)
    t = NOW + timedelta(days=14)
    lapsed = srs.review(card, 1, t)
    assert lapsed.stability < card.stability
    assert lapsed.lapses == 1
    assert lapsed.state == srs.STATE_RELEARNING
    assert srs.is_leech(lapsed) is False

    for step in range(2, 4):
        t += timedelta(days=1)
        lapsed = srs.review(lapsed, 1, t)
        assert lapsed.lapses == step
        assert srs.is_leech(lapsed) is False

    t += timedelta(days=1)
    lapsed = srs.review(lapsed, 1, t)
    assert lapsed.lapses == 4
    assert srs.is_leech(lapsed) is True


def test_fsrs_stage_thresholds():
    assert srs.stage(srs.CardState()) == "new"
    assert srs.stage(srs.CardState(state="relearning", reps=1, lapses=1, interval_days=0.007)) == "learning"
    assert srs.stage(srs.CardState(state="learning", reps=0, interval_days=0.0)) == "learning"
    assert srs.stage(srs.CardState(state="review", reps=1, interval_days=1.0)) == "young"
    assert srs.stage(srs.CardState(state="review", reps=3, interval_days=20.9)) == "young"
    assert srs.stage(srs.CardState(state="review", reps=4, interval_days=21.0)) == "mature"


def test_fsrs_preview_is_stable_and_unfuzzed():
    card = srs.review(srs.CardState(), 3, NOW)
    t = NOW + timedelta(days=4)
    first = srs.preview(card, t)
    for _ in range(10):
        assert srs.preview(card, t) == first
    assert set(first) == {1, 2, 3, 4}
    assert first[1] == "10m"


def test_fsrs_fuzz_is_bounded_and_only_applies_at_three_or_more_days():
    new_card = srs.CardState()
    exact_hard = srs.review(new_card, 2, NOW, fuzz=False)
    assert exact_hard.interval_days < 3.0
    for _ in range(20):
        fuzzed_hard = srs.review(new_card, 2, NOW, fuzz=True)
        assert fuzzed_hard.interval_days == pytest.approx(exact_hard.interval_days)

    exact_easy = srs.review(new_card, 4, NOW, fuzz=False)
    assert exact_easy.interval_days >= 3.0
    samples = [srs.review(new_card, 4, NOW, fuzz=True).interval_days for _ in range(40)]
    low = exact_easy.interval_days * (1.0 - srs.FUZZ_FRACTION)
    high = exact_easy.interval_days * (1.0 + srs.FUZZ_FRACTION)
    assert all(low <= value <= high for value in samples)
    assert len({round(v, 4) for v in samples}) > 1


def test_fsrs5_default_weights_count_and_same_day_new_card_requeue():
    assert len(srs.DEFAULT_WEIGHTS) == 19

    # New card graded Again, then previewed and graded at zero elapsed time.
    requeued = srs.review(srs.CardState(), srs.RATING_AGAIN, NOW)
    assert requeued.state == srs.STATE_RELEARNING
    assert requeued.stability == pytest.approx(srs.DEFAULT_WEIGHTS[0])

    again = srs.review(requeued, srs.RATING_AGAIN, NOW)
    hard = srs.review(requeued, srs.RATING_HARD, NOW)
    good = srs.review(requeued, srs.RATING_GOOD, NOW)
    easy = srs.review(requeued, srs.RATING_EASY, NOW)

    assert again.stability < hard.stability < good.stability < easy.stability
    assert again.interval_days < hard.interval_days < good.interval_days < easy.interval_days
    assert hard.interval_days < 1.0

    labels = srs.preview(requeued, NOW)
    assert labels[srs.RATING_AGAIN] == "10m"
    assert len({labels[code] for code in (1, 2, 3, 4)}) == 4


def test_fsrs5_same_day_mature_card_requeue_produces_distinct_intervals():
    mature = srs.CardState(
        stability=30.0,
        difficulty=5.0,
        state=srs.STATE_REVIEW,
        interval_days=30.0,
        reps=5,
        lapses=0,
        last_review=(NOW - timedelta(days=30)).isoformat(timespec="seconds"),
        due_at=NOW.isoformat(timespec="seconds"),
    )
    lapsed = srs.review(mature, srs.RATING_AGAIN, NOW)
    assert lapsed.state == srs.STATE_RELEARNING
    assert lapsed.stability < mature.stability

    requeue_time = NOW + timedelta(seconds=45)
    again = srs.review(lapsed, srs.RATING_AGAIN, requeue_time)
    hard = srs.review(lapsed, srs.RATING_HARD, requeue_time)
    good = srs.review(lapsed, srs.RATING_GOOD, requeue_time)
    easy = srs.review(lapsed, srs.RATING_EASY, requeue_time)

    assert again.stability < hard.stability < good.stability < easy.stability
    assert again.interval_days < hard.interval_days < good.interval_days < easy.interval_days

    labels = srs.preview(lapsed, requeue_time)
    assert labels[srs.RATING_AGAIN] == "10m"
    assert len({labels[code] for code in (2, 3, 4)}) == 3


def test_fsrs5_17_weight_sequence_remains_backward_compatible():
    legacy_weights = srs.DEFAULT_WEIGHTS[:17]
    requeued = srs.review(srs.CardState(), srs.RATING_AGAIN, NOW, weights=legacy_weights)
    hard = srs.review(requeued, srs.RATING_HARD, NOW + timedelta(minutes=2), weights=legacy_weights)
    good = srs.review(requeued, srs.RATING_GOOD, NOW + timedelta(minutes=2), weights=legacy_weights)
    easy = srs.review(requeued, srs.RATING_EASY, NOW + timedelta(minutes=2), weights=legacy_weights)
    assert hard.interval_days < good.interval_days < easy.interval_days


@pytest.fixture()
def review_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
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


def test_review_queue_returns_fsrs_fields_and_leech(review_client):
    application, client = review_client
    saved = application.store.add_word(
        term="vuelve",
        lemma="volver",
        gloss="returns",
        context="El otoño vuelve cada año.",
        article_slug="otono-en-madrid",
    )
    past = (datetime.now(UTC) - timedelta(hours=2)).isoformat(timespec="seconds")
    with application.store.write() as conn:
        conn.execute(
            """UPDATE cards
                  SET stability = 2.5, difficulty = 6.2, state = 'relearning',
                      interval_days = 0.01, reps = 6, lapses = 4,
                      last_review = ?, due_at = ?
                WHERE word_id = ?""",
            (past, past, saved["id"]),
        )

    resp = client.get("/api/review")
    assert resp.status_code == 200
    cards = resp.json()["cards"]
    assert len(cards) == 1
    card = cards[0]
    assert card["leech"] is True
    assert card["stability"] == pytest.approx(2.5)
    assert card["difficulty"] == pytest.approx(6.2)
    assert card["state"] == "relearning"
    assert card["article_slug"] == "otono-en-madrid"
    assert 0.0 < card["retrievability"] <= 1.0
    assert set(card["preview"]) == {"again", "hard", "good", "easy"}


def test_review_and_undo_restores_exact_prior_card_atomically(review_client):
    application, client = review_client
    application.store.add_word(
        term="cuestión",
        lemma="cuestión",
        gloss="question",
        context="La cuestión principal importa.",
        article_slug="demo-slug",
    )
    before = client.get("/api/review").json()["cards"][0]
    card_id = before["card_id"]

    reviewed = client.post(f"/api/review/{card_id}", json={"rating": "good", "elapsed_ms": 1200})
    assert reviewed.status_code == 200
    rev_data = reviewed.json()
    review_id = rev_data["review_id"]
    assert review_id >= 1
    assert rev_data["reps"] == 1
    assert rev_data["stability"] == pytest.approx(srs.DEFAULT_WEIGHTS[2], rel=1e-3)
    assert application.store.conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 1
    assert application.store.conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind = 'review'"
    ).fetchone()[0] == 1

    undone = client.post("/api/review/undo", json={"review_id": review_id})
    assert undone.status_code == 200
    restored = undone.json()["card"]
    assert restored["card_id"] == card_id
    assert restored["stability"] == pytest.approx(before["stability"])
    assert restored["difficulty"] == pytest.approx(before["difficulty"])
    assert restored["state"] == before["state"]
    assert restored["interval_days"] == pytest.approx(before["interval_days"])
    assert restored["reps"] == before["reps"]
    assert restored["lapses"] == before["lapses"]
    assert restored["last_review"] == before["last_review"]
    assert restored["due_at"] == before["due_at"]
    assert application.store.conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 0
    assert application.store.conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind = 'review'"
    ).fetchone()[0] == 0

    second_undo = client.post("/api/review/undo", json={"review_id": review_id})
    assert second_undo.status_code == 404


def test_review_card_again_returns_distinct_preview_labels_and_supports_undo(review_client):
    application, client = review_client
    new_word = application.store.add_word(
        term="esperanza",
        lemma="esperanza",
        gloss="hope",
        context="La esperanza nunca muere.",
        article_slug="demo-slug",
    )
    mature_word = application.store.add_word(
        term="madrugada",
        lemma="madrugada",
        gloss="dawn",
        context="Salimos de madrugada.",
        article_slug="demo-slug",
    )
    past = (datetime.now(UTC) - timedelta(days=30)).isoformat(timespec="seconds")
    with application.store.write() as conn:
        new_card_id = conn.execute(
            "SELECT id FROM cards WHERE word_id = ?", (new_word["id"],)
        ).fetchone()[0]
        mature_card_id = conn.execute(
            "SELECT id FROM cards WHERE word_id = ?", (mature_word["id"],)
        ).fetchone()[0]
        conn.execute(
            """UPDATE cards
                  SET stability = 30.0, difficulty = 5.0, state = 'review',
                      interval_days = 30.0, reps = 5, lapses = 0,
                      last_review = ?, due_at = ?
                WHERE id = ?""",
            (past, past, mature_card_id),
        )

    # New card rated Again: Hard, Good, Easy preview labels must not collapse.
    new_again = application.store.review_card(new_card_id, "again")
    new_preview = new_again["preview"]
    assert new_preview["again"] == "10m"
    assert len({new_preview["hard"], new_preview["good"], new_preview["easy"]}) == 3

    # Mature card rated Again: Hard, Good, Easy preview labels must not collapse.
    mature_again = application.store.review_card(mature_card_id, "again")
    mature_preview = mature_again["preview"]
    assert mature_preview["again"] == "10m"
    assert len({mature_preview["hard"], mature_preview["good"], mature_preview["easy"]}) == 3

    # Grading the requeued mature card Good and then undoing restores the lapsed state atomically.
    requeue_good = client.post(f"/api/review/{mature_card_id}", json={"rating": "good"})
    assert requeue_good.status_code == 200
    good_data = requeue_good.json()
    assert good_data["stability"] > mature_again["stability"]

    undone = client.post("/api/review/undo", json={"review_id": good_data["review_id"]})
    assert undone.status_code == 200
    restored = undone.json()["card"]
    assert restored["state"] == srs.STATE_RELEARNING
    assert restored["stability"] == pytest.approx(mature_again["stability"], rel=1e-3)
    assert restored["lapses"] == 1


def test_review_cloze_endpoint_uses_tutor_and_caches_result(review_client):
    application, client = review_client

    # No tutor configured -> graceful null sentence without error.
    no_tutor = client.post(
        "/api/review/cloze",
        json={"word": "ir", "sentence": "Ayer fui al mercado."},
    )
    assert no_tutor.status_code == 200
    assert no_tutor.json() == {"sentence": None, "surface": None, "cached": False}

    calls: list[tuple[str, str]] = []

    class StubTutor:
        def cloze_candidates(self, *, word: str, sentence: str) -> str | None:
            calls.append((word, sentence))
            return sentence.replace("fui", "_____", 1)

    application.tutor = StubTutor()

    first = client.post(
        "/api/review/cloze",
        json={"word": "ir", "sentence": "Ayer fui al mercado."},
    )
    assert first.status_code == 200
    assert first.json() == {"sentence": "Ayer _____ al mercado.", "surface": None, "cached": False}
    assert len(calls) == 1

    second = client.post(
        "/api/review/cloze",
        json={"word": "ir", "sentence": "Ayer fui al mercado."},
    )
    assert second.status_code == 200
    assert second.json() == {"sentence": "Ayer _____ al mercado.", "surface": None, "cached": True}
    assert len(calls) == 1


def test_languages_expose_accent_chars_and_export_uses_fsrs_columns(review_client):
    application, client = review_client
    langs = client.get("/api/languages").json()
    by_id = {pair["id"]: pair for pair in langs["pairs"]}
    assert "á" in by_id["en-es"]["target"]["accent_chars"]
    assert "ñ" in by_id["en-es"]["target"]["accent_chars"]
    assert "é" in by_id["en-fr"]["target"]["accent_chars"]
    assert "ç" in by_id["en-fr"]["target"]["accent_chars"]

    application.store.add_word(term="luz", lemma="luz", gloss="light")
    csv_resp = client.get("/api/export.csv")
    assert csv_resp.status_code == 200
    header = csv_resp.text.splitlines()[0]
    assert "Stability" in header and "Difficulty" in header

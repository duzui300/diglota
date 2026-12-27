"""Tests for cross-pair article glossary payloads and bilingual context runs / undo hydration."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api import create_app
from app.config import Settings
from app.diglot import Article, Block, Span, parse_article
from app.glossary import Entry
from app.languages import deterministic_ipa
from app.runtime import App

CORPUS_DIR = Path(__file__).resolve().parents[3] / "corpus"


def _make_app_client(tmp_path: Path) -> tuple[App, TestClient]:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(corpus_dir=CORPUS_DIR, data_dir=data_dir)
    application = App(settings)
    fastapi_app = create_app(application)
    client = TestClient(fastapi_app, headers={"X-Diglota-Request": "1"})
    return application, client


def _close_app_client(state: App, client: TestClient) -> None:
    client.close()
    state.jobs.stop()
    state.store.close()


# ---------------------------------------------------------------------------
# 1. Cross-pair article glossary payload
# ---------------------------------------------------------------------------


def test_cross_pair_article_glossary_includes_target_glossary_and_prioritizes_article_sense(
    tmp_path: Path,
) -> None:
    state, client = _make_app_client(tmp_path)
    try:
        assert state.active_pair.id == "en-es"

        fr_lessons = state.library.all(pair_id="en-fr")
        assert len(fr_lessons) >= 2
        fr_entry = fr_lessons[0]
        fr_slug = fr_entry.article.slug
        other_fr_slug = fr_lessons[1].article.slug
        fr_pair = state.pair_for_slug(fr_slug)
        fr_glossary = state.ensure_glossary(pair=fr_pair)

        # Pick a target token that is in the target-pair glossary AND appears in fr_slug.
        fr_tokens: set[str] = set()
        for block in fr_entry.article.blocks:
            for span in block.spans:
                if span.lang != fr_pair.target.code:
                    continue
                for tok in fr_pair.target.tokenize(span.text):
                    folded = fr_pair.target.fold(tok)
                    if folded:
                        fr_tokens.add(f"w:{folded}")

        shared_glossary_keys = fr_tokens & set(fr_glossary.compact_keys())
        assert shared_glossary_keys, "Expected French article to have glossary-covered target tokens"

        # Inject competing senses (another article + this article) on a known token in fr_slug
        # and an unrelated glossary word that does NOT appear in fr_slug.
        sample_key = sorted(shared_glossary_keys)[0]
        sample_term = sample_key[2:]
        fr_glossary.entries[sample_key] = [
            Entry(term=sample_term, gloss="other-article sense", source="focus", article=other_fr_slug),
            Entry(term=sample_term, gloss="this-article sense", source="article", article=fr_slug),
        ]
        fr_glossary.entries["w:zzznotinthearticle"] = [
            Entry(term="zzznotinthearticle", gloss="unrelated", source="focus", article=other_fr_slug),
        ]

        # Also test a glossary entry whose `ipa` is missing -> cross-pair ipa_map must fill it.
        ipa_test_key = next(
            (k for k in sorted(shared_glossary_keys) if k != sample_key and deterministic_ipa(k[2:], "fr")),
            None,
        )
        assert ipa_test_key is not None
        fr_glossary.entries[ipa_test_key] = [
            Entry(term=ipa_test_key[2:], gloss="no-ipa gloss", source="article", article=fr_slug, ipa=None),
        ]

        resp = client.get(f"/api/glossary/article/{fr_slug}")
        assert resp.status_code == 200
        body = resp.json()
        entries = body["entries"]
        ipa_map = body["ipa"]

        # Every glossary-covered word in the cross-pair article must be present in entries.
        for key in shared_glossary_keys:
            assert key in entries, f"Missing cross-pair glossary key {key} in {fr_slug}"

        # Article-specific sense must come first so frontend localEntry()[0] picks it.
        assert entries[sample_key][0]["article"] == fr_slug
        assert entries[sample_key][0]["gloss"] == "this-article sense"

        # Unrelated glossary words from other articles must NOT be included.
        assert "w:zzznotinthearticle" not in entries

        # Token whose merged entry lacked `ipa` must be covered in `ipa_map`.
        assert ipa_map.get(ipa_test_key) == deterministic_ipa(ipa_test_key[2:], "fr")

        # Count matches len(entries).
        assert body["count"] == len(entries)
    finally:
        _close_app_client(state, client)


def test_active_pair_article_glossary_still_excludes_global_glossary_keys(tmp_path: Path) -> None:
    state, client = _make_app_client(tmp_path)
    try:
        assert state.active_pair.id == "en-es"
        es_entry = state.library.all(pair_id="en-es")[0]
        es_slug = es_entry.article.slug
        es_glossary = state.ensure_glossary(pair=state.active_pair)
        compact_keys = es_glossary.compact_keys()

        resp = client.get(f"/api/glossary/article/{es_slug}")
        assert resp.status_code == 200
        entries = resp.json()["entries"]

        assert not (set(entries.keys()) & set(compact_keys)), (
            "Active-pair /api/glossary/article/{slug} must still exclude index.compact_keys()"
        )
    finally:
        _close_app_client(state, client)


def test_cross_pair_japanese_article_glossary_includes_target_glossary_entries(tmp_path: Path) -> None:
    state, client = _make_app_client(tmp_path)
    try:
        assert state.active_pair.id == "en-es"
        ja_entry = state.library.all(pair_id="en-ja")[0]
        ja_slug = ja_entry.article.slug
        ja_pair = state.pair_for_slug(ja_slug)
        ja_glossary = state.ensure_glossary(pair=ja_pair)

        ja_tokens: set[str] = set()
        for block in ja_entry.article.blocks:
            for span in block.spans:
                if span.lang != ja_pair.target.code:
                    continue
                for tok in ja_pair.target.tokenize(span.text):
                    folded = ja_pair.target.fold(tok)
                    if folded:
                        ja_tokens.add(f"w:{folded}")

        shared_keys = ja_tokens & set(ja_glossary.compact_keys())
        assert shared_keys

        resp = client.get(f"/api/glossary/article/{ja_slug}")
        assert resp.status_code == 200
        body = resp.json()
        for key in shared_keys:
            assert key in body["entries"]
        assert body["ipa"] == {}
    finally:
        _close_app_client(state, client)


# ---------------------------------------------------------------------------
# 2. Article bilingual context runs & save/review/undo hydration
# ---------------------------------------------------------------------------


def test_article_context_with_runs_extracts_mixed_and_target_only_sentences() -> None:
    mixed_article = Article(
        slug="mixed-test",
        title="Mixed Test",
        author=None,
        url=None,
        preview=None,
        date=None,
        day=None,
        blocks=[
            Block(
                kind="p",
                spans=[
                    Span(lang="en", text="We walked to "),
                    Span(lang="es", text="el mercado"),
                    Span(lang="en", text=" early and bought "),
                    Span(lang="es", text="pan fresco"),
                    Span(lang="en", text=". "),
                    Span(lang="es", text="La tarde estaba tranquila."),
                ],
            )
        ],
        vocab=[],
        grammar=[],
        source="test",
        language_pair="en-es",
        base_lang="en",
        target_lang="es",
    )

    ctx, runs = mixed_article.context_with_runs_for("mercado")
    assert ctx == "We walked to el mercado early and bought pan fresco."
    assert runs == [
        {"role": "base", "text": "We walked to"},
        {"role": "target", "text": "el mercado"},
        {"role": "base", "text": "early and bought"},
        {"role": "target", "text": "pan fresco."},
    ]

    ctx2, runs2 = mixed_article.context_with_runs_for("tranquila")
    assert ctx2 == "La tarde estaba tranquila."
    assert runs2 == [{"role": "target", "text": "La tarde estaba tranquila."}]

    # Matching by exact sentence or punctuation-normalized sentence returns the same runs.
    assert mixed_article.context_runs_for(ctx) == runs
    assert mixed_article.context_runs_for("We walked to el mercado early and bought pan fresco") == runs
    # Edited custom sentence not in the article returns None.
    assert mixed_article.context_runs_for("Mi propia oración inventada sobre el mercado.") is None


def test_word_save_hydrates_context_runs_for_focus_rail_and_library_stats(tmp_path: Path) -> None:
    state, client = _make_app_client(tmp_path)
    try:
        es_entry = state.library.all(pair_id="en-es")[0]
        article = es_entry.article
        focus_pairs = article.focus_pairs()
        assert len(focus_pairs) >= 2
        term_focus = focus_pairs[0].es
        term_lib = focus_pairs[1].es

        expected_ctx_1, expected_runs_1 = article.context_with_runs_for(term_focus)
        expected_ctx_2, expected_runs_2 = article.context_with_runs_for(term_lib)
        assert expected_ctx_1 and expected_runs_1
        assert expected_ctx_2 and expected_runs_2

        # Focus rail style: article_slug provided, context and context_runs omitted.
        r1 = client.post(
            "/api/word/save",
            json={"term": term_focus, "gloss": "focus gloss", "article_slug": article.slug},
        )
        assert r1.status_code == 200
        w1 = r1.json()["word"]
        assert w1["context"] == expected_ctx_1
        assert w1["context_runs"] == expected_runs_1

        # Library / Stats style: article_slug and context provided, context_runs omitted.
        r2 = client.post(
            "/api/word/save",
            json={
                "term": term_lib,
                "gloss": "lib gloss",
                "article_slug": article.slug,
                "context": expected_ctx_2,
            },
        )
        assert r2.status_code == 200
        w2 = r2.json()["word"]
        assert w2["context"] == expected_ctx_2
        assert w2["context_runs"] == expected_runs_2

        # Missing / deleted article_slug degrades cleanly without error.
        r3 = client.post(
            "/api/word/save",
            json={"term": "fantasma", "gloss": "ghost", "article_slug": "deleted-slug-404"},
        )
        assert r3.status_code == 200
        w3 = r3.json()["word"]
        assert w3["context"] is None
        assert w3["context_runs"] is None
    finally:
        _close_app_client(state, client)


def test_review_queue_and_undo_hydrate_context_and_runs_and_respect_edited_context(
    tmp_path: Path,
) -> None:
    state, client = _make_app_client(tmp_path)
    try:
        es_entry = state.library.all(pair_id="en-es")[0]
        article = es_entry.article
        focus_term = article.focus_pairs()[0].es
        expected_ctx, expected_runs = article.context_with_runs_for(focus_term)
        assert expected_ctx and expected_runs

        # Insert legacy card directly into SQLite with no context and no context_runs.
        saved = state.store.add_word(
            term=focus_term,
            gloss="legacy gloss",
            article_slug=article.slug,
            context=None,
            context_runs=None,
            language_pair="en-es",
        )

        # GET /api/review lazily backfills both context and context_runs.
        q_resp = client.get("/api/review")
        assert q_resp.status_code == 200
        cards = q_resp.json()["cards"]
        card = next(c for c in cards if c["word_id"] == saved["id"])
        assert card["context"] == expected_ctx
        assert card["context_runs"] == expected_runs

        # Submit a review, then undo -> POST /api/review/undo must also return hydrated context & runs.
        rev_resp = client.post(f"/api/review/{card['card_id']}", json={"rating": "good"})
        assert rev_resp.status_code == 200
        review_id = rev_resp.json()["review_id"]

        undo_resp = client.post("/api/review/undo", json={"review_id": review_id})
        assert undo_resp.status_code == 200
        restored = undo_resp.json()["card"]
        assert restored["context"] == expected_ctx
        assert restored["context_runs"] == expected_runs

        # Editing context to a custom sentence in #/cards clears context_runs and must stay None on review/undo.
        custom_sentence = "Una oración completamente personalizada."
        patch_resp = client.patch(f"/api/word/{saved['id']}", json={"context": custom_sentence})
        assert patch_resp.status_code == 200
        assert patch_resp.json()["word"]["context"] == custom_sentence
        assert patch_resp.json()["word"]["context_runs"] is None

        q_after = client.get("/api/review")
        assert q_after.status_code == 200
        card_after = next(c for c in q_after.json()["cards"] if c["word_id"] == saved["id"])
        assert card_after["context"] == custom_sentence
        assert card_after["context_runs"] is None

        # Card pointing at a deleted article degrades cleanly on review & undo.
        orphan = state.store.add_word(
            term="huérfano",
            gloss="orphan",
            article_slug="does-not-exist",
            context=None,
            context_runs=None,
            language_pair="en-es",
        )
        q_orphan = client.get("/api/review")
        assert q_orphan.status_code == 200
        orphan_card = next(c for c in q_orphan.json()["cards"] if c["word_id"] == orphan["id"])
        assert orphan_card["context"] is None
        assert orphan_card["context_runs"] is None
    finally:
        _close_app_client(state, client)


def test_parse_article_context_runs_for_real_markdown() -> None:
    md = (
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Bilingual Context Test\n\n"
        "Every morning I visit **el mercado** (*the market*) before work.\n"
    )
    article: Any = parse_article(md, fallback_slug="bilingual-context-test")
    assert article is not None
    ctx, runs = article.context_with_runs_for("mercado")
    assert ctx is not None and "mercado" in ctx
    assert runs is not None
    assert any(r["role"] == "target" and "mercado" in r["text"] for r in runs)
    assert any(r["role"] == "base" for r in runs)

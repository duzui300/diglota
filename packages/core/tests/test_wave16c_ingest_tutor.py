"""Tests for Wave 16C Part 3: script-aware text utilities, ingest metrics, tutor routes, and localized scaffolding."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app import diglot, server
from app.config import Settings
from app.ingest.assemble import assemble_markdown
from app.ingest.models import MIN_LENGTH_RATIO, WovenChunk
from app.ingest.pipeline import import_article
from app.ingest.prompts import build_anchors
from app.ingest.weave import (
    _evaluate_weave_attempt,
    _is_quote_heavy,
    _prose_word_count,
    _salvage_chunk_pieces,
)
from app.languages import (
    get_pair,
    is_quote_heavy,
    join_sentences,
    shorten_preview,
    strip_ruby_markup,
)
from app.levels import resolve_level, resolve_weave
from app.llm import LLMResult
from app.tutor import Tutor, _trim_answer


def test_strip_ruby_markup_and_prose_word_count_no_inflation() -> None:
    en_ja = get_pair("en-ja")
    plain = "We walked through the 商店街 and bought 新鮮な fruit at the 市場."
    ruby = "We walked through the {商店街|しょうてんがい} and bought {新鮮|しんせん}な fruit at the {市場|いちば}."

    assert strip_ruby_markup(ruby) == plain
    assert strip_ruby_markup("Malformed {単語|} and {|よみ} stay safe.") == "Malformed 単語 and  stay safe."
    assert _prose_word_count(ruby, pair=en_ja) == _prose_word_count(plain, pair=en_ja)

    # A weave that drops ~31.8% of source words must fail MIN_LENGTH_RATIO (0.72) even with ruby aids.
    source_words = 22
    truncated_ruby = " ".join(["{経済|けいざい}"] * 15)  # 15 / 22 = 0.6818 < 0.72
    ev = _evaluate_weave_attempt(
        truncated_ruby,
        attempt=1,
        wanted=["source paragraph"],
        source_words=source_words,
        target=0.5,
        ask=0.5,
        tolerance=0.25,
        spread_limit=0.8,
        grain=resolve_weave("chunk"),
        resolved=en_ja,
    )
    assert ev is not None
    assert _prose_word_count(truncated_ruby, pair=en_ja) / source_words < MIN_LENGTH_RATIO
    assert ev.accepted is False
    assert ev.score[0] == 0


def test_quote_detection_supports_english_japanese_and_french() -> None:
    en_quote = 'She said "this is a very long direct quotation from the interview" softly.'
    ja_quote = "彼は「これは非常に長い日本語の直接引用文であり、段落の大部分を占めています」と言った。"
    ja_double = "『これは二重鉤括弧で囲まれた非常に長い引用文です。』と記録されている。"
    fr_quote = "Il a déclaré « ceci est une très longue citation directe en français dans le texte » hier."
    plain = "This paragraph has no direct quotations at all and discusses market trends."

    assert _is_quote_heavy(en_quote) is True
    assert _is_quote_heavy(ja_quote) is True
    assert _is_quote_heavy(ja_double) is True
    assert _is_quote_heavy(fr_quote) is True
    assert _is_quote_heavy(plain) is False
    assert is_quote_heavy(ja_quote) is True


def test_join_sentences_and_salvage_chunk_pieces_for_japanese() -> None:
    assert join_sentences(["東京は大きい。", "大阪も大きい。"]) == "東京は大きい。大阪も大きい。"
    assert join_sentences(["Hello world.", "Next sentence."]) == "Hello world. Next sentence."
    assert join_sentences(["一文目", "二文目"], word_spaced=False) == "一文目二文目"

    ja_en = get_pair("ja-en")

    class _FakeClient:
        model = "fake"

        def complete(self, prompt: str, **_: Any) -> LLMResult:
            # Return the last line (the sentence itself) untouched.
            return LLMResult(text=prompt.splitlines()[-1])

    tutor = Tutor(_FakeClient(), pair=ja_en)  # type: ignore[arg-type]
    result = WovenChunk(paragraphs=[])
    _salvage_chunk_pieces(
        tutor,
        wanted=["東京は大きな都市です。大阪も大きな都市です。"],
        focus=[],
        target=0.38,
        level=resolve_level("B1"),
        grain=resolve_weave("chunk"),
        resolved=ja_en,
        usage=None,
        progress=None,
        chunk_label="chunk 1",
        mature_words=(),
        review_words=(),
        cancel_event=None,
        report=lambda _: None,
        result=result,
        last_llm_error=None,
        consecutive_llm_errors=0,
        single_slot_local=True,
    )
    assert result.paragraphs == ["東京は大きな都市です。大阪も大きな都市です。"]
    assert " " not in result.paragraphs[0]


def test_shorten_preview_and_import_article_unspaced_japanese(tmp_path: Path) -> None:
    ja_paragraph = "日本語の長い記事の導入段落です。" * 25  # 400 chars, no spaces
    assert len(ja_paragraph) > 350

    preview = shorten_preview(ja_paragraph, width=320, placeholder=" ...", word_spaced=False)
    assert preview != "..."
    assert preview.strip() != "..."
    assert preview.endswith("...")
    assert len(preview) <= 320
    assert "日本語の長い記事" in preview

    # Also safe even if word_spaced=True is passed with an unspaced CJK paragraph.
    preview_spaced_flag = shorten_preview(ja_paragraph, width=320, placeholder=" ...", word_spaced=True)
    assert preview_spaced_flag.strip() != "..."
    assert preview_spaced_flag.endswith("...")
    assert len(preview_spaced_flag) <= 320

    # End-to-end import_article with a 350+ char unspaced Japanese paragraph.
    ja_en = get_pair("ja-en")

    class _ImportFakeClient:
        model = "fake-model"
        is_local = False
        api_key = "k"

        def complete_json(self, prompt: str, **_: Any) -> tuple[dict[str, Any], LLMResult]:
            if '"vocab"' in prompt:
                return (
                    {
                        "vocab": [{"term": "market", "gloss": "市場", "examples": []}],
                        "grammar": [{"title": "Clause", "example": "The market opens.", "explanation": "説明です。"}],
                    },
                    LLMResult(text="{}"),
                )
            return (
                {"items": [{"target": "market", "gloss": "市場", "kind": "noun", "why": "key noun"}], "level": "B1"},
                LLMResult(text="{}"),
            )

        def complete(self, prompt: str, **_: Any) -> LLMResult:
            return LLMResult(
                text="日本語の記事です。The **market** (*市場*) opens early in the morning. 毎朝にぎわいます。"
            )

    settings = Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data")
    tutor = Tutor(_ImportFakeClient(), pair=ja_en)  # type: ignore[arg-type]
    report = import_article(
        text=ja_paragraph,
        title_hint="日本の朝市",
        settings=settings,
        tutor=tutor,
        min_words=5,
        pair=ja_en,
    )
    saved_md = Path(report["path"]).read_text(encoding="utf-8")
    parsed = diglot.parse_article(saved_md, fallback_slug=report["slug"], pair=ja_en)
    assert parsed is not None
    assert parsed.preview is not None
    assert parsed.preview.strip() != "..."
    assert parsed.preview.endswith("...")
    assert "日本語の長い記事" in parsed.preview


def test_translate_routes_resolve_omitted_target_to_active_pair(tmp_path: Path) -> None:
    app_state = server.App(Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data"))
    recorded_targets: list[str] = []

    class _FakeTranslateClient:
        model = "fake-translate"

        def complete(self, prompt: str, *, system: str = "", **_: Any) -> LLMResult:
            recorded_targets.append(prompt)
            return LLMResult(text="translated-text")

        def stream_chat(self, system: str, prompt: str, **_: Any):
            recorded_targets.append(prompt)
            yield "streamed-"
            yield "translation"

    client = TestClient(server.create_app(app_state))
    try:
        for pair_id, expected_target in (("en-ja", "Japanese"), ("fr-ja", "Japanese")):
            app_state.settings.update_saved({"active_pair": pair_id})
            app_state.tutor = Tutor(_FakeTranslateClient(), pair=app_state.active_pair)  # type: ignore[arg-type]

            res = client.post("/api/translate", json={"text": "Good morning."})
            assert res.status_code == 200
            assert f"into {expected_target}" in recorded_targets[-1]

            stream_res = client.post("/api/translate/stream", json={"text": "Good evening."})
            assert stream_res.status_code == 200
            done_line = [
                line for line in stream_res.text.splitlines() if line.startswith("data: ")
            ][-1]
            done_payload = json.loads(done_line.removeprefix("data: "))
            assert done_payload["target"] == expected_target
            assert f"into {expected_target}" in recorded_targets[-1]

        # Explicit target still works (code, English name, native name).
        res_explicit = client.post("/api/translate", json={"text": "Hello", "target": "es"})
        assert res_explicit.status_code == 200
        assert "into Spanish" in recorded_targets[-1]
    finally:
        app_state.store.close()


def test_explain_stream_trims_with_active_pair_matching_tutor_explain(tmp_path: Path) -> None:
    ja_en = get_pair("ja-en")
    long_ja_explanation = "。".join(f"これは日本語の文法説明の文番号{i}です" for i in range(1, 25)) + "。"

    class _FakeExplainClient:
        model = "fake-explain"

        def complete(self, prompt: str, **_: Any) -> LLMResult:
            return LLMResult(text=long_ja_explanation)

        def stream_chat(self, system: str, prompt: str, **_: Any):
            yield long_ja_explanation[:80]
            yield long_ja_explanation[80:]

    app_state = server.App(Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data"))
    app_state.settings.update_saved({"active_pair": "ja-en"})
    fake_tutor = Tutor(_FakeExplainClient(), pair=ja_en)  # type: ignore[arg-type]
    app_state.tutor = fake_tutor

    expected = fake_tutor.explain(text="market", sentence="The market opens.")
    assert expected == _trim_answer(long_ja_explanation, pair=ja_en)
    assert " " not in expected

    client = TestClient(server.create_app(app_state))
    try:
        res = client.post("/api/explain/stream", json={"text": "market", "sentence": "The market opens."})
        assert res.status_code == 200
        done_line = [line for line in res.text.splitlines() if line.startswith("data: ")][-1]
        done_payload = json.loads(done_line.removeprefix("data: "))
        assert done_payload["explanation"] == expected
    finally:
        app_state.store.close()


def test_localized_scaffolding_in_tutor_assemble_anchors_and_markdown_roundtrip() -> None:
    ja_en = get_pair("ja-en")
    fr_ja = get_pair("fr-ja")
    en_es = get_pair("en-es")

    class _CaptureClient:
        model = "capture"

        def __init__(self) -> None:
            self.last_prompt = ""

        def complete_json(self, prompt: str, **_: Any) -> tuple[dict[str, Any], LLMResult]:
            self.last_prompt = prompt
            return ({"vocab": [], "grammar": []}, LLMResult(text="{}"))

    cap = _CaptureClient()

    # 1. Tutor._explain_prompt localized headings
    ja_prompt = Tutor(cap, pair=ja_en)._explain_prompt(text="market", sentence="The market opens.")  # type: ignore[arg-type]
    assert "- **意味:**" in ja_prompt
    assert "- **文法:**" in ja_prompt
    assert "- **注意点:**" in ja_prompt
    assert "- **Means:**" not in ja_prompt

    fr_prompt = Tutor(cap, pair=fr_ja)._explain_prompt(text="市場", sentence="市場が開く。")  # type: ignore[arg-type]
    assert "- **Sens:**" in fr_prompt
    assert "- **Grammaire:**" in fr_prompt
    assert "- **Attention:**" in fr_prompt

    en_prompt = Tutor(cap, pair=en_es)._explain_prompt(text="mercado", sentence="El mercado abre.")  # type: ignore[arg-type]
    assert "- **Means:**" in en_prompt

    # 2. build_anchors neutral gloss placeholder (no hardcoded "to ...")
    build_anchors(
        Tutor(cap, pair=ja_en),  # type: ignore[arg-type]
        title="朝市",
        woven="The market opens.",
        focus=[{"target": "market", "gloss": "市場"}],
        pair=ja_en,
    )
    assert '"gloss": "to ..."' not in cap.last_prompt
    assert '"gloss": "short Japanese gloss"' in cap.last_prompt

    # 3. assemble_markdown localized byline + fallback vocab line + parse_article deduplication
    for pair, author, expected_byline_prefix, expected_fallback_fragment in (
        (ja_en, "山田太郎", "**著者: 山田太郎**", "レッスン内で **market** を探して"),
        (fr_ja, "Marie Curie", "**Par Marie Curie**", "Cherchez **市場** dans la leçon"),
        (en_es, "Jane Doe", "**By Jane Doe**", "Search the lesson for **mercado** and read it in place."),
    ):
        head = "market" if pair is ja_en else ("市場" if pair is fr_ja else "mercado")
        md = assemble_markdown(
            title="Test Lesson",
            byline=author,
            url="https://example.com/article",
            preview="Short preview.",
            items=[("p", f"Intro text with **{head}** in place.")],
            vocab=[{"term": head, "gloss": "gloss", "examples": []}],
            grammar=[],
            focus=[{"target": head, "gloss": "gloss"}],
            level="B1",
            pair=pair,
        )
        assert expected_byline_prefix in md
        assert expected_fallback_fragment in md

        parsed = diglot.parse_article(md, fallback_slug="test-lesson", pair=pair)
        assert parsed is not None
        assert parsed.author == author
        assert all(block.kind != "byline" for block in parsed.blocks)

"""Tests for the modular language-pair architecture, ja-ko (alias jp-kr),
1-call pair extensibility, and CJK / non-spaced script pipeline fixes.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import diglot, fetch, ingest, levels, server, vocab
from app.config import Settings
from app.glossary import build_glossary
from app.languages import (
    EN_ES_PAIR,
    ES_PROFILE,
    FR_PROFILE,
    JA_KO_PAIR,
    JA_PROFILE,
    KO_PROFILE,
    CrossScriptSegmenter,
    LanguageRegistry,
    SameScriptHMMSegmenter,
    build_pair,
    canonical_pair_id,
    get_pair,
    get_pair_or_default,
    get_registry,
    korean_stem,
    list_pairs,
    list_profiles,
    slugify_text,
)
from app.library import Library
from app.llm import LLMResult

CORPUS_DIR = Path(__file__).resolve().parents[3] / "corpus"


# ------------------------------------------- registration & alias resolution --


def test_builtin_pairs_profiles_and_jp_kr_alias():
    pair_ids = {p.id for p in list_pairs()}
    assert {"en-es", "en-fr", "ja-ko"}.issubset(pair_ids)

    profile_codes = {p.code for p in list_profiles()}
    assert {"en", "es", "fr", "ja", "ko"}.issubset(profile_codes)

    reg = get_registry()
    assert reg.has("ja-ko")
    assert reg.has("jp-kr")
    assert reg.has("JP-KR")
    assert get_pair("ja-ko") is JA_KO_PAIR
    assert get_pair("jp-kr") is JA_KO_PAIR
    assert get_pair_or_default("jp-kr") is JA_KO_PAIR
    assert canonical_pair_id("jp-kr") == "ja-ko"
    assert canonical_pair_id("JA-KO") == "ja-ko"

    serialized = JA_KO_PAIR.to_dict()
    assert serialized["id"] == "ja-ko"
    assert "jp-kr" in serialized["aliases"]
    assert "write_placeholder" not in serialized


def test_settings_canonicalizes_jp_kr_alias_and_languages_endpoint_exposes_profiles(tmp_path):
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir()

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

        langs = client.get("/api/languages").json()
        assert {p["id"] for p in langs["pairs"]} >= {"en-es", "en-fr", "ja-ko"}
        assert {p["code"] for p in langs["profiles"]} >= {"en", "es", "fr", "ja", "ko"}

        switched = client.post("/api/settings", json={"active_pair": "jp-kr"})
        assert switched.status_code == 200
        assert switched.json()["active_pair"] == "ja-ko"
        assert client.get("/api/status").json()["active_pair"] == "ja-ko"
    finally:
        application.jobs.stop()
        application.store.close()
        server.app.state.app = previous


# -------------------------------------------- 1-call modular extensibility --


def test_one_call_pair_composition_auto_selects_segmenter_and_neutral_templates():
    fr_es = build_pair(FR_PROFILE, ES_PROFILE)
    assert fr_es.id == "fr-es"
    assert isinstance(fr_es.segmenter, SameScriptHMMSegmenter)
    assert fr_es.segmenter.word_score("mañana") > 0
    assert fr_es.segmenter.word_score("toujours") < 0
    assert len(fr_es.shelves) == 4
    assert "French" in fr_es.shelves[0][3] and "Spanish" in fr_es.shelves[0][3]

    isolated_registry = LanguageRegistry()
    ko_ja = isolated_registry.create_pair("ko", "ja", aliases=("kr-jp",))
    assert ko_ja.id == "ko-ja"
    assert isinstance(ko_ja.segmenter, CrossScriptSegmenter)
    assert isolated_registry.get("kr-jp") is ko_ja

    spans = diglot.parse_spans("오늘 아침 **東京駅** (*도쿄역*)에서 만났다.", pair=ko_ja)
    ja_spans = [s for s in spans if s.lang == "ja"]
    assert ja_spans and ja_spans[0].text.strip() == "東京駅"
    assert ja_spans[0].gloss == "도쿄역"

    lvl_a1 = levels.level_for("A1", pair=ko_ja)
    assert "Japanese" in lvl_a1.gloss_rate
    assert "Spanish" not in lvl_a1.grammar and "Spanish" not in lvl_a1.gloss_rate

    weave_chunk = levels.weave_for("chunk", pair=ko_ja)
    assert "Korean" in weave_chunk.instruction and "Japanese" in weave_chunk.instruction
    assert "Spanish" not in weave_chunk.instruction and "English" not in weave_chunk.instruction


# ----------------------- ja-ko segmentation, stemming, sentences, and slugs --


def test_ja_ko_segmentation_jamo_kana_and_gloss_attachment():
    line = "土曜日の朝、**아침 시장** (*朝市*)で新鮮な果物と따뜻한 커피 (*温かいコーヒー*)を買った。"
    spans = diglot.parse_spans(line, pair=JA_KO_PAIR)

    ko_spans = [s for s in spans if s.lang == "ko"]
    ja_spans = [s for s in spans if s.lang == "ja"]
    assert len(ko_spans) == 2
    assert ko_spans[0].text == "아침 시장"
    assert ko_spans[0].target is True
    assert ko_spans[0].gloss == "朝市"
    assert ko_spans[1].text.strip() == "따뜻한 커피"
    assert ko_spans[1].gloss == "温かいコーヒー"
    assert any("土曜日の朝" in s.text for s in ja_spans)
    assert any("で新鮮な果物と" in s.text for s in ja_spans)

    # Compatibility Jamo and Japanese iteration / prolonged sound marks classify accurately.
    assert JA_KO_PAIR.segmenter.word_score("ㅋㅋㅋ") > 0
    assert JA_KO_PAIR.segmenter.word_score("人々コーヒー") < 0


def test_korean_particle_stemming_and_ja_word_matches():
    assert korean_stem("시장에서") == "시장"
    assert korean_stem("아침에는") == "아침"
    assert korean_stem("밤기차로") == "밤기차"
    assert korean_stem("도시가") == "도시"
    assert korean_stem("시장") == "시장"
    assert korean_stem("바다") == "바다"
    assert KO_PROFILE.is_inflection("시장에서", "시장") is True

    text = "土曜日の朝、ユナは市場へ向かった。"
    tokens = JA_PROFILE.tokenize(text)
    matches = JA_PROFILE.word_matches(text)
    assert [m.group(0) for m in matches] == tokens
    assert all(text[m.start():m.end()] == m.group(0) for m in matches)
    assert all(m.span() == (m.start(), m.end()) for m in matches)
    with pytest.raises(IndexError):
        matches[0].group(1)
    with pytest.raises(IndexError):
        matches[0].start(1)

    # Conjugation-safe で handling and 6-to-8-char okurigana tokenization.
    assert JA_PROFILE.tokenize("電車で行く") == ["電車", "で", "行く"]
    assert JA_PROFILE.tokenize("公園で歩く") == ["公園", "で", "歩く"]
    assert JA_PROFILE.tokenize("本を読んで泳いで飲んでいる") == ["本", "を", "読んで", "泳いで", "飲んでいる"]
    assert JA_PROFILE.tokenize("静かです") == ["静かです"]
    assert JA_PROFILE.tokenize("書きませんでした") == ["書きませんでした"]
    assert JA_PROFILE.tokenize("飲んでいました") == ["飲んでいました"]


def test_cjk_word_matches_does_not_evict_re_cache_and_zh_tokenizer_preserves_headwords(monkeypatch, tmp_path):
    import re
    import sqlite3

    from app.languages import ZH_PROFILE, chinese_tokenize

    # Sentinel compiled regex must survive 600 unique CJK tokens in JA & ZH word_matches.
    re.compile(r"__wave22c_cache_sentinel__")
    assert any(k[1] == r"__wave22c_cache_sentinel__" for k in re._cache)
    ja_unique = " ".join(f"漢字{chr(0x4e00 + i)}語" for i in range(600))
    zh_unique = " ".join(f"中{chr(0x4e00 + i)}文" for i in range(600))
    ja_matches = JA_PROFILE.word_matches(ja_unique)
    zh_matches = ZH_PROFILE.word_matches(zh_unique)
    assert len(ja_matches) == 600
    assert len(zh_matches) >= 600
    assert any(k[1] == r"__wave22c_cache_sentinel__" for k in re._cache)

    # All distinct headwords in lexicons/pivot.db terms_zh must stay intact without splitting.
    zh_db = CORPUS_DIR.parent / "lexicons" / "pivot.db"
    conn = sqlite3.connect(f"file:{zh_db}?mode=ro", uri=True)
    try:
        headwords = [r[0] for r in conn.execute("SELECT DISTINCT term FROM terms_zh").fetchall()]
    finally:
        conn.close()
    assert headwords
    assert [h for h in headwords if chinese_tokenize(h) != [h]] == []

    # Mixed Chinese + Latin spans produce exact non-overlapping offsets.
    mixed = "人们为了绿色能源和AI智能现在努力工作。"
    m_tokens = ZH_PROFILE.tokenize(mixed)
    m_matches = ZH_PROFILE.word_matches(mixed)
    assert [m.group(0) for m in m_matches] == m_tokens
    assert all(mixed[m.start():m.end()] == m.group(0) for m in m_matches)
    for tok in ("人们", "为了", "能源", "智能", "现在"):
        assert tok in m_tokens

    # Empty DIGLOT_LEXICONS falls back cleanly to built-in core vocabulary without error.
    monkeypatch.setenv("DIGLOT_LEXICONS", str(tmp_path))
    fallback_tokens = chinese_tokenize("人们现在为了能源和智能努力")
    assert "人们" in fallback_tokens
    assert "现在" in fallback_tokens
    assert "能源" in fallback_tokens


def test_sentence_splitting_cjk_and_latin_abbreviations():
    ja_text = "朝が来た。市場が開く！本当に？「そうだ。」次の文へ。"
    assert JA_PROFILE.split_sentences(ja_text) == [
        "朝が来た。",
        "市場が開く！",
        "本当に？",
        "「そうだ。」",
        "次の文へ。",
    ]

    mixed_ja_ko = "밤기차가 떠났다. ユナは窓を見た！다음 역에 도착했다. 静かな夜だ。"
    assert JA_KO_PAIR.split_sentences(mixed_ja_ko) == [
        "밤기차가 떠났다.",
        "ユナは窓を見た！",
        "다음 역에 도착했다.",
        "静かな夜だ。",
    ]

    mixed_en_es = "Dr. Smith read e.g. two papers. La Sra. López respondió."
    assert EN_ES_PAIR.split_sentences(mixed_en_es) == [
        "Dr. Smith read e.g. two papers.",
        "La Sra. López respondió.",
    ]


def test_unicode_safe_slugify_avoids_non_ascii_collisions():
    slug_a = slugify_text("朝の市場で交わすあいさつ")
    slug_b = slugify_text("海辺を走る夜行列車")
    assert slug_a != "article"
    assert slug_b != "article"
    assert slug_a != slug_b
    assert slug_a == slugify_text("朝の市場で交わすあいさつ")
    assert slug_a.isascii() and slug_b.isascii()
    assert slugify_text("   ") == "article"


def test_cjk_unit_counting_in_profile_fetch_and_ingest():
    ja_para = (
        "土曜日の朝、まだ街が静かなうちに、ユナは布のバッグを持って角の市場へ向かった。"
        "果物屋の店主は箱からオレンジを取り出しながら笑顔であいさつした。"
        "隣の屋台では温かいコーヒーが紙コップに注がれ、甘い香りが通りいっぱいに広がっている。"
        "週末だけはゆっくり歩きたいと思いながら、彼女は時計を見て小さな本屋へ寄る時間を確かめた。"
        "花屋の日よけの下には黄色い花が並び、涼しい朝の風が広場の木々を揺らしていた。"
    )
    assert len(ja_para) > 180
    units = JA_PROFILE.count_units(ja_para)
    assert 90 <= units <= 160

    # Unspaced Japanese paste passes MIN_SOURCE_WORDS when pair=JA_KO_PAIR and even when pair=None.
    long_ja = "朝の市場の記録\n\n" + ja_para + "\n\n" + ja_para
    extracted_with_pair = fetch.blocks_from_text(long_ja, pair=JA_KO_PAIR)
    assert extracted_with_pair["words"] >= fetch.MIN_SOURCE_WORDS
    assert extracted_with_pair["title"] == "朝の市場の記録"

    extracted_no_pair = fetch.blocks_from_text(long_ja)
    assert extracted_no_pair["words"] >= fetch.MIN_SOURCE_WORDS

    assert ingest._prose_word_count("土曜日の朝、**아침 시장** (*朝市*)へ行った。", pair=JA_KO_PAIR) > 5


# ------------------------------------ starter corpus lessons & pair isolation --


def test_ja_ko_starter_corpus_lessons_parse_shelf_and_isolate(tmp_path):
    market_path = CORPUS_DIR / "ja-ko-morning-market.md"
    train_path = CORPUS_DIR / "ja-ko-night-train.md"
    assert market_path.is_file() and train_path.is_file()

    market = diglot.parse_file(market_path)[0]
    train = diglot.parse_file(train_path)[0]

    assert market.language_pair == "ja-ko"
    assert train.language_pair == "ja-ko"
    assert market.base_lang == "ja" and market.target_lang == "ko"
    assert train.base_lang == "ja" and train.target_lang == "ko"

    market_ratio = market.stats()["target_ratio"]
    train_ratio = train.stats()["target_ratio"]
    assert JA_KO_PAIR.shelf_for(market_ratio)[0] == "gentle"
    assert JA_KO_PAIR.shelf_for(train_ratio)[0] == "steady"

    assert len(market.focus_pairs()) >= 8
    assert len(train.focus_pairs()) >= 8
    assert len(market.vocab) >= 6 and len(market.grammar) == 3
    assert len(train.vocab) >= 6 and len(train.grammar) == 3

    glossary = build_glossary(JA_KO_PAIR, [market, train], [])
    hit_exact = glossary.lookup("아침 시장", article=market.slug, pair=JA_KO_PAIR)
    hit_stemmed = glossary.lookup("시간에서", article=market.slug, pair=JA_KO_PAIR)
    assert hit_exact is not None and "朝市" in hit_exact.gloss
    assert hit_stemmed is not None and "時間" in hit_stemmed.gloss
    # Bold multi-word focus phrase must not collapse onto its final word.
    assert glossary.lookup("시장", article=market.slug, pair=JA_KO_PAIR) is None

    ctx = market.context_for("아침 시장")
    assert ctx is not None and "아침 시장" in ctx and ctx.endswith("。")

    cov = vocab.text_coverage(market, [{"term": "시장", "lemma": "시장"}], pair=JA_KO_PAIR)
    assert cov["tokens"] > 0 and cov["known_types"] >= 1

    lib = Library(CORPUS_DIR, tmp_path / "library")
    ja_ko_slugs = {e.article.slug for e in lib.all(pair_id="ja-ko")}
    en_es_slugs = {e.article.slug for e in lib.all(pair_id="en-es")}
    assert {"ja-ko-morning-market", "ja-ko-night-train"} <= ja_ko_slugs
    assert "ja-ko-morning-market" not in en_es_slugs


def test_parse_article_accepts_alias_and_warns_on_unknown_pair(caplog):
    alias_md = """### Article Identification & Preview

- **Article Title:** テスト記事
- **Language Pair:** jp-kr

# テスト記事

今日は **아침 시장** (*朝市*)へ行きました。
"""
    art = diglot.parse_article(alias_md, fallback_slug="alias-test")
    assert art is not None
    assert art.language_pair == "ja-ko"

    unknown_md = """### Article Identification & Preview

- **Article Title:** Mystery Lesson
- **Language Pair:** xx-yy

# Mystery Lesson

Hello world, esto es una prueba.
"""
    with caplog.at_level(logging.WARNING, logger="diglot.parser"):
        fallback_art = diglot.parse_article(unknown_md, fallback_slug="mystery")
    assert fallback_art is not None
    assert fallback_art.language_pair == "en-es"
    assert any("xx-yy" in record.message for record in caplog.records)


# --------------------- ingest: generic target/gloss keys & ratio drift note --


def test_choose_focus_vocabulary_uses_target_gloss_keys_and_accepts_legacy():
    prompts: list[str] = []

    class StubClient:
        def __init__(self, payload: dict[str, Any]) -> None:
            self.payload = payload

        def complete_json(self, prompt: str, **kwargs: Any):
            prompts.append(prompt)
            return self.payload, LLMResult(text="{}", prompt_tokens=10, completion_tokens=10)

    class StubTutor:
        def __init__(self, payload: dict[str, Any]) -> None:
            self.client = StubClient(payload)
            self.pair = JA_KO_PAIR

    # Generic target/gloss response
    items_generic = ingest.choose_focus_vocabulary(
        StubTutor({"items": [{"target": "아침 시장", "gloss": "朝市", "kind": "noun", "why": "key"}]}),
        title="朝の市場",
        text="土曜日の朝、市場へ出かけた。",
        pair=JA_KO_PAIR,
    )
    assert '"target"' in prompts[-1] and '"gloss"' in prompts[-1]
    assert items_generic[0]["target"] == "아침 시장"
    assert items_generic[0]["gloss"] == "朝市"

    # Legacy es/en response still accepted smoothly
    items_legacy = ingest.choose_focus_vocabulary(
        StubTutor({"items": [{"es": "el camino", "en": "the road"}]}),
        title="Road",
        text="The road is long.",
        pair=EN_ES_PAIR,
    )
    assert items_legacy[0]["target"] == "el camino"
    assert items_legacy[0]["gloss"] == "the road"


def test_import_article_saves_with_note_on_ratio_drift_and_rejects_zero_target(tmp_path):
    source_text = (
        "Quiet Morning Walk\n\n"
        + ("Walking quietly before sunrise gives the mind room to settle before the city wakes up. " * 14)
    )
    settings = Settings(corpus_dir=tmp_path / "c", data_dir=tmp_path / "d")

    class DriftClient:
        model = "test-model"
        is_local = False

        def __init__(self, woven_text: str) -> None:
            self.woven_text = woven_text

        def complete_json(self, prompt: str, **kwargs: Any):
            if '"items"' in prompt:
                return {"items": [{"target": "la mañana", "gloss": "the morning"}]}, LLMResult(text="{}")
            return {"vocab": [], "grammar": []}, LLMResult(text="{}")

        def complete(self, prompt: str, **kwargs: Any):
            return LLMResult(text=self.woven_text)

    class StubTutor:
        def __init__(self, woven_text: str) -> None:
            self.client = DriftClient(woven_text)
            self.pair = EN_ES_PAIR

    # Huge drift (requested 70% Spanish, model returns ~10% Spanish) -> saved with warning note.
    low_spanish = (
        "En **la mañana** (*the morning*) "
        + "walking quietly before sunrise gives the mind room to settle before the city wakes up. " * 12
    )
    report = ingest.import_article(
        text=source_text,
        settings=settings,
        tutor=StubTutor(low_spanish),
        level_code="B2",
        ratio=0.70,
        weave="chunk",
    )
    assert Path(report["path"]).is_file()
    assert any("saved anyway" in note for note in report["notes"])

    # Zero target language -> still raises ImportError_.
    pure_english = "Walking quietly before sunrise gives the mind room to settle before the city wakes up. " * 12
    with pytest.raises(ingest.ImportError_, match="no Spanish text"):
        ingest.import_article(
            text=source_text,
            settings=settings,
            tutor=StubTutor(pure_english),
            level_code="B1",
            ratio=0.40,
            weave="chunk",
        )

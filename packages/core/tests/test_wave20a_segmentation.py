"""Regression tests for Wave 20A: same-script boundary hardening and Han-overlap segmentation."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.diglot import parse_spans
from app.diglot.inline import _extract_inline_placeholders
from app.diglot.spans import _score_units, _soft_breaks, _split_units
from app.ingest.models import WovenChunk
from app.ingest.pipeline import _reassemble_woven_items
from app.ingest.scoring import _measure
from app.languages import (
    CrossScriptSegmenter,
    HanOverlapSegmenter,
    get_pair,
    is_pure_kana,
    script_predicate,
)
from app.languages.builder import SAME_SCRIPT_AMBIGUOUS_WORDS
from app.languages.segmenters import viterbi_decode
from app.levels import WEAVES

# ------------------------------------------------------------------ Solution 1 --


def test_viterbi_decode_equal_cost_ties_favor_base_state() -> None:
    """When from_base == stay_target, neutral tokens stay in base state 0."""
    # At index 0 (-1.2): cost = [-1.2, 1.2]
    # At index 1 (0.0):  cost = [-1.2, 0.6]
    # At index 2 (3.0):  stay_target (0.6) == from_base (-1.2 + 1.8 = 0.6) -> tie -> choose 0.
    labels = viterbi_decode([-1.2, 0.0, 3.0], switch_penalty=1.8)
    assert labels == [0, 0, 1]


def test_soft_breaks_marks_bold_placeholder_boundaries() -> None:
    units = ["opens", " ", "\x00B0\x00", " ", "and", " ", "smiles"]
    flags = _soft_breaks(units)
    assert flags[0] is False
    assert flags[2] is True  # at bold placeholder
    assert flags[4] is True  # non-whitespace immediately after bold placeholder
    assert flags[6] is False

    leading_bold = _soft_breaks(["\x00B0\x00", " ", "after"])
    assert leading_bold[0] is True
    assert leading_bold[2] is True


def test_bold_bridge_keeps_short_base_connector_in_base_lang() -> None:
    pair = get_pair("en-fr")
    spans = parse_spans("She looks at **la fenêtre** and **la rue** quietly.", pair=pair)
    connector = [s for s in spans if "and" in s.text.split()]
    assert connector and all(s.lang == "en" for s in connector), spans
    targets = [s for s in spans if s.bold and s.target]
    assert [s.text.strip() for s in targets] == ["la fenêtre", "la rue"]


def test_gloss_host_prior_does_not_flip_base_scored_token() -> None:
    pair = get_pair("en-fr")
    extracted = _extract_inline_placeholders("She reads the (*the*) book.", pair=pair)
    units = _split_units(extracted.text, pair)
    scores, _weights, _meta = _score_units(units, extracted, pair)
    the_idx = units.index("the")
    assert scores[the_idx] < 0.0


def test_camille_starter_lesson_excludes_leading_base_prose_from_glossed_span() -> None:
    pair = get_pair("en-fr")
    line = (
        "The gray clouds break right above the bakery, and Camille pushes open "
        "la porte du café (*the café door*) while shaking out her umbrella."
    )
    spans = parse_spans(line, pair=pair)
    glossed = [s for s in spans if s.gloss == "the café door"]
    assert len(glossed) == 1, spans
    assert glossed[0].lang == "fr"
    assert glossed[0].text.strip() == "la porte du café"
    assert "Camille" not in glossed[0].text
    assert "pushes" not in glossed[0].text
    assert "open" not in glossed[0].text


def test_same_script_ambiguous_words_include_de_es_and_de_fr() -> None:
    assert ("de", "es") in SAME_SCRIPT_AMBIGUOUS_WORDS
    assert ("de", "fr") in SAME_SCRIPT_AMBIGUOUS_WORDS
    assert "es" in SAME_SCRIPT_AMBIGUOUS_WORDS[("de", "es")]
    assert "plan" in SAME_SCRIPT_AMBIGUOUS_WORDS[("de", "es")]
    assert "des" in SAME_SCRIPT_AMBIGUOUS_WORDS[("de", "fr")]
    assert "hotel" in SAME_SCRIPT_AMBIGUOUS_WORDS[("de", "fr")]

    for pair_id, word in (("de-es", "es"), ("es-de", "plan"), ("de-fr", "des"), ("fr-de", "hotel")):
        assert get_pair(pair_id).segmenter.word_score(word) == 0.0


@pytest.mark.parametrize(
    ("pair_id", "text", "base_verb", "target_phrase"),
    [
        ("es-fr", "En la mañana ella abre **la porte du café** (*la puerta del café*) con calma.", "abre", "la porte du café"),
        ("de-en", "Am Morgen öffnet er **the front door** (*die Haustür*) ganz leise.", "öffnet", "the front door"),
        ("fr-de", "Le matin elle ouvre **die Haustür** (*la porte d'entrée*) doucement.", "ouvre", "die Haustür"),
        ("es-de", "En la mañana ella abre **die Haustür** (*la puerta principal*) con calma.", "abre", "die Haustür"),
        ("de-fr", "Am Morgen öffnet er **la porte d'entrée** (*die Haustür*) ganz leise.", "öffnet", "la porte d'entrée"),
        ("de-es", "Am Morgen öffnet er **la puerta principal** (*die Haustür*) ganz leise.", "öffnet", "la puerta principal"),
    ],
)
def test_composed_latin_pairs_keep_base_verb_in_base_span(
    pair_id: str,
    text: str,
    base_verb: str,
    target_phrase: str,
) -> None:
    pair = get_pair(pair_id)
    spans = parse_spans(text, pair=pair)
    base_spans = [s for s in spans if s.lang == pair.base.code]
    target_spans = [s for s in spans if s.bold and s.target and s.lang == pair.target.code]
    assert any(base_verb in s.text for s in base_spans), spans
    assert any(s.text.strip() == target_phrase and s.gloss for s in target_spans), spans


# ------------------------------------------------------------------ Solution 2 --


def test_is_pure_kana_preserves_is_kana_kanji_matching() -> None:
    assert is_pure_kana("あ") is True
    assert is_pure_kana("カ") is True
    assert is_pure_kana("ー") is True
    assert is_pure_kana("々") is True
    assert is_pure_kana("漢") is False
    assert is_pure_kana("電") is False

    # _is_kana via script_predicate("kana") must still match kanji for en-ja / fr-ja / ja-ko.
    is_kana = script_predicate("kana")
    assert is_kana("あ") is True
    assert is_kana("電") is True
    assert is_kana("漢") is True


def test_build_pair_selects_han_overlap_segmenter() -> None:
    assert isinstance(get_pair("zh-ja").segmenter, HanOverlapSegmenter)
    assert isinstance(get_pair("ja-zh").segmenter, HanOverlapSegmenter)
    assert isinstance(get_pair("en-ja").segmenter, CrossScriptSegmenter)
    assert isinstance(get_pair("en-zh").segmenter, CrossScriptSegmenter)
    assert isinstance(get_pair("ja-ko").segmenter, CrossScriptSegmenter)


@pytest.mark.parametrize(
    ("raw", "expected_text", "expected_gloss", "expect_ann"),
    [
        ("今天下午我去了**喫茶店** (*咖啡馆*)。", "喫茶店", "咖啡馆", False),
        ("明天早上我要坐**{電車|でんしゃ}** (*电车*)去市中心。", "電車", "电车", True),
        ("周末我们一起去**図書館** (*图书馆*)看书。", "図書館", "图书馆", False),
        ("他在**会社** (*公司*)工作了五年。", "会社", "公司", False),
        ("今天**天気** (*天气*)非常好。", "天気", "天气", False),
        ("这是我最喜欢的**日本語** (*日语*)小说。", "日本語", "日语", False),
        ("我们在**東京駅** (*东京站*)见面吧。", "東京駅", "东京站", False),
    ],
)
def test_zh_ja_bold_pure_kanji_samples_classify_as_ja_with_gloss(
    raw: str,
    expected_text: str,
    expected_gloss: str,
    expect_ann: bool,
) -> None:
    pair = get_pair("zh-ja")
    spans = parse_spans(raw, pair=pair)
    targets = [s for s in spans if s.lang == "ja" and s.bold and s.target]
    assert len(targets) == 1, spans
    assert targets[0].text.strip() == expected_text
    assert targets[0].gloss == expected_gloss
    if expect_ann:
        assert targets[0].annotations and targets[0].annotations[0]["aid"] == "でんしゃ"


def test_han_overlap_strong_base_bold_label_not_promoted() -> None:
    zh_ja = get_pair("zh-ja")
    zh_spans = parse_spans("**我们在公园里** これから歩き始めます。", pair=zh_ja)
    bold_zh = [s for s in zh_spans if s.bold]
    assert bold_zh and bold_zh[0].lang == "zh" and not bold_zh[0].target

    ja_zh = get_pair("ja-zh")
    ja_spans = parse_spans("**はじめに：** 我们在公园里散步。", pair=ja_zh)
    bold_ja = [s for s in ja_spans if s.bold]
    assert bold_ja and bold_ja[0].lang == "ja" and not bold_ja[0].target


def test_unbolded_ruby_aids_disambiguate_han_overlap_pairs() -> None:
    zh_ja = get_pair("zh-ja")
    spans_zh_ja = parse_spans("我每天坐{電車|でんしゃ}上班。", pair=zh_ja)
    ja_spans = [s for s in spans_zh_ja if s.lang == "ja"]
    assert len(ja_spans) == 1, spans_zh_ja
    assert ja_spans[0].text == "電車"
    assert ja_spans[0].annotations and ja_spans[0].annotations[0]["aid"] == "でんしゃ"
    assert any(s.lang == "zh" and "我每天坐" in s.text for s in spans_zh_ja)

    ja_zh = get_pair("ja-zh")
    spans_ja_zh = parse_spans("今日は{茶馆|cháguǎn}でお茶を飲みました。", pair=ja_zh)
    zh_spans = [s for s in spans_ja_zh if s.lang == "zh"]
    assert len(zh_spans) == 1, spans_ja_zh
    assert zh_spans[0].text == "茶馆"
    assert zh_spans[0].annotations and zh_spans[0].annotations[0]["aid"] == "cháguǎn"
    assert any(s.lang == "ja" and "今日は" in s.text for s in spans_ja_zh)


def test_mixed_multi_sentence_han_overlap_passages_separate_cleanly() -> None:
    zh_ja = get_pair("zh-ja")
    zh_ja_text = "今天天气很好。東京の喫茶店でお茶を飲みます。我们在那里聊了很久。"
    zh_ja_spans = [(s.lang, s.text) for s in parse_spans(zh_ja_text, pair=zh_ja)]
    assert zh_ja_spans == [
        ("zh", "今天天气很好。"),
        ("ja", "東京の喫茶店でお茶を飲みます。"),
        ("zh", "我们在那里聊了很久。"),
    ]

    ja_zh = get_pair("ja-zh")
    ja_zh_text = "今日はとてもいい天気です。我们在公园里散步，觉得非常开心。それから喫茶店でお茶を飲みました。"
    ja_zh_spans = [(s.lang, s.text) for s in parse_spans(ja_zh_text, pair=ja_zh)]
    assert ja_zh_spans == [
        ("ja", "今日はとてもいい天気です。"),
        ("zh", "我们在公园里散步，觉得非常开心。"),
        ("ja", "それから喫茶店でお茶を飲みました。"),
    ]


def test_ja_zh_measure_and_reassemble_woven_items_succeed() -> None:
    ja_zh = get_pair("ja-zh")
    woven_para = "今日はとてもいい天気です。我们在公园里散步，觉得非常开心。それから喫茶店でお茶を飲みました。"
    ratio = _measure(woven_para, pair=ja_zh)
    assert 0.15 < ratio < 0.85

    out_items, woven_text, _spread, retained, _notes = _reassemble_woven_items(
        groups=[[woven_para]],
        woven=[WovenChunk(paragraphs=[woven_para], ratio=ratio, spread=0.0, notes=[])],
        layout=[("g", 0)],
        whole=woven_para,
        target=0.4,
        grain=WEAVES[1],
        pair=ja_zh,
    )
    assert out_items == [("p", woven_para)]
    assert woven_text == woven_para
    assert retained > 0.8


def test_non_overlapping_cross_script_pairs_unchanged() -> None:
    en_ja = parse_spans("Morning sun warms **{電車|でんしゃ}** (*train*) at the station.", pair=get_pair("en-ja"))
    assert any(s.lang == "ja" and s.bold and s.target and s.gloss == "train" for s in en_ja)
    assert any(s.lang == "en" and "Morning sun" in s.text for s in en_ja)

    en_zh = parse_spans("We met at **{茶馆|cháguǎn}** (*teahouse*) before dusk.", pair=get_pair("en-zh"))
    assert any(s.lang == "zh" and s.bold and s.target and s.gloss == "teahouse" for s in en_zh)
    assert any(s.lang == "en" and "We met at" in s.text for s in en_zh)

    ja_ko = parse_spans("今朝は**커피숍** (*喫茶店*)で本を読みました。", pair=get_pair("ja-ko"))
    assert any(s.lang == "ko" and s.bold and s.target and s.gloss == "喫茶店" for s in ja_ko)
    assert any(s.lang == "ja" and "今朝は" in s.text for s in ja_ko)

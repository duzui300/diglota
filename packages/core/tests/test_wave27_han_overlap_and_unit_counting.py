"""Regression tests for Han-overlap scoring, unit counting, post-gloss transitions, and ES pronouns."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import diglot
from app.diglot import parse_spans
from app.diglot.spans import _base_returns
from app.ingest.models import _count_units
from app.languages import ES_PROFILE, JA_PROFILE, ZH_PROFILE, get_pair
from app.languages.segmenters import viterbi_decode


def test_ja_zh_pure_japanese_spans_stay_japanese() -> None:
    ja_zh = get_pair("ja-zh")
    for text in ("空気", "今日", "天気", "家族", "これは非常に重要な問題です。", "他の人", "平和的な解決"):
        spans = parse_spans(text, pair=ja_zh)
        assert spans and all(s.lang == "ja" for s in spans), (text, spans)


def test_ja_zh_en_ja_starter_lessons_exceed_98_percent_accuracy() -> None:
    corpus_dir = Path(__file__).resolve().parents[3] / "corpus"
    en_ja_files = sorted(corpus_dir.glob("*en-ja*.md"))
    assert len(en_ja_files) >= 5
    en_ja = get_pair("en-ja")
    ja_zh = get_pair("ja-zh")
    total = 0
    kept_ja = 0
    for path in en_ja_files:
        article = diglot.parse_article(path.read_text(encoding="utf-8"), fallback_slug=path.stem, pair=en_ja)
        for block in article.blocks:
            if block.kind != "p":
                continue
            for span in block.spans:
                if span.lang != "ja":
                    continue
                total += 1
                reparsed = parse_spans(span.text, pair=ja_zh)
                if all(r.lang == "ja" for r in reparsed):
                    kept_ja += 1
    assert total > 0
    assert (kept_ja / total) > 0.98, f"only {kept_ja}/{total} pure JA spans stayed ja under ja-zh"


@pytest.mark.parametrize(
    ("raw", "expected_zh", "expected_ja"),
    [
        ("我每天都散歩します。", "我每天都", "散歩します。"),
        ("我每天都食べます。", "我每天都", "食べます。"),
        ("今天我去散歩します。", "今天我去", "散歩します。"),
        ("我想吃ラーメン。", "我想吃", "ラーメン。"),
    ],
)
def test_zh_ja_unbolded_kanji_okurigana_preserves_japanese_word(
    raw: str,
    expected_zh: str,
    expected_ja: str,
) -> None:
    zh_ja = get_pair("zh-ja")
    spans = [(s.lang, s.text) for s in parse_spans(raw, pair=zh_ja)]
    assert spans == [("zh", expected_zh), ("ja", expected_ja)]


def test_count_units_eliminates_han_overlap_double_counting() -> None:
    ja_zh = get_pair("ja-zh")
    zh_ja = get_pair("zh-ja")

    ja_prose = "これは非常に重要な問題です。今日はとてもいい天気ですね。公園を散歩しました。"
    assert _count_units(ja_prose, ja_zh) == JA_PROFILE.count_units(ja_prose)

    zh_prose = "今天天气非常好，我们在公园里散步，觉得非常开心，然后去茶馆喝茶聊了很久。"
    assert _count_units(zh_prose, zh_ja) == ZH_PROFILE.count_units(zh_prose)

    mixed = "今日はとてもいい天気です。我们在公园里散步，觉得非常开心。それから喫茶店でお茶を飲みました。"
    ja_part = "今日はとてもいい天気です。"
    zh_part = "我们在公园里散步，觉得非常开心。"
    ja_part2 = "それから喫茶店でお茶を飲みました。"
    expected_mixed = (
        JA_PROFILE.count_units(ja_part)
        + ZH_PROFILE.count_units(zh_part)
        + JA_PROFILE.count_units(ja_part2)
    )
    assert _count_units(mixed, ja_zh) == expected_mixed
    assert _count_units(mixed, ja_zh) < JA_PROFILE.count_units(mixed) + ZH_PROFILE.count_units(mixed)


def test_viterbi_decode_base_return_releases_neutral_tail_to_base() -> None:
    assert viterbi_decode([3.0, 0.0, 0.0], switch_penalty=1.8) == [1, 1, 1]
    assert (
        viterbi_decode(
            [3.0, 0.0, 0.0],
            switch_penalty=1.8,
            base_return=[False, True, False],
        )
        == [1, 0, 0]
    )
    # Positive target evidence after base_return still stays in target state.
    assert (
        viterbi_decode(
            [3.0, 1.2, 0.0],
            switch_penalty=1.8,
            base_return=[False, True, False],
        )
        == [1, 1, 1]
    )


def test_base_returns_marks_post_bold_gloss_and_han_overlap_ruby() -> None:
    units = ["opens", " ", "\x00B0\x00", " ", "\x00G0\x00", " ", "quietly."]
    assert _base_returns(units) == [False, False, False, True, True, True, True]

    ruby_units = ["我每天坐", "\x00A0\x00", "上班。"]
    assert _base_returns(ruby_units, han_overlap=False) == [False, False, False]
    assert _base_returns(ruby_units, han_overlap=True) == [False, False, True]


@pytest.mark.parametrize(
    ("pair_id", "sentence", "expected_tail"),
    [
        ("en-fr", "She looks at **la fenêtre** and **la rue** quietly.", "quietly."),
        ("en-es", "They waited near **el puente** (*the bridge*) until dusk.", "until dusk."),
        ("en-de", "He closed **die Haustür** (*the front door*) softly.", "softly."),
        ("es-fr", "Ella caminaba hacia **la gare** (*la estación*) sin prisa.", "sin prisa."),
        ("es-de", "Ella miraba **das Fenster** (*la ventana*) despacio.", "despacio."),
        ("es-en", "Ella cruzaba **the bridge** (*el puente*) despacio.", "despacio."),
        ("fr-es", "Elle regardait **la ventana** (*la fenêtre*) lentement.", "lentement."),
        ("fr-de", "Elle ouvrait **die Tür** (*la porte*) doucement.", "doucement."),
        ("fr-en", "Elle attendait **the train** (*le train*) calmement.", "calmement."),
        ("de-es", "Er sah **la ventana** (*das Fenster*) schweigend.", "schweigend."),
        ("de-fr", "Er öffnete **la porte** (*die Tür*) vorsichtig.", "vorsichtig."),
        ("de-en", "Er wartete auf **the train** (*der Zug*) geduldig.", "geduldig."),
    ],
)
def test_same_script_post_gloss_and_post_bold_neutral_tails_return_to_base(
    pair_id: str,
    sentence: str,
    expected_tail: str,
) -> None:
    pair = get_pair(pair_id)
    spans = parse_spans(sentence, pair=pair)
    assert spans[-1].lang == pair.base.code, spans
    assert expected_tail in spans[-1].text, spans


def test_es_fr_tags_ella_caminaba_as_spanish() -> None:
    assert "ella" in ES_PROFILE.hmm_words
    es_fr = get_pair("es-fr")
    spans = parse_spans("Ella caminaba hacia **la gare** (*la estación*) sin prisa.", pair=es_fr)
    assert spans[0].lang == "es"
    assert "Ella caminaba" in spans[0].text

    plain_spans = parse_spans("Ella caminaba", pair=es_fr)
    assert plain_spans and all(s.lang == "es" for s in plain_spans), plain_spans

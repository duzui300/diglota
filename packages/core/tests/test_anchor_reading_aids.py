"""Tests for reading-aid prompt injection in build_anchors and VocabAnchor parsing."""

from __future__ import annotations

from app.diglot.anchors import _parse_vocab_item
from app.ingest.prompts import build_anchors
from app.languages import get_pair
from app.tutor import Tutor


class _CaptureClient:
    def __init__(self) -> None:
        self.last_prompt = ""
        self.last_system = ""

    def complete_json(self, prompt: str, *, system: str = "", **_kw: object) -> tuple[dict, object]:
        self.last_prompt = prompt
        self.last_system = system
        return {"vocab": [], "grammar": []}, None


def test_build_anchors_includes_reading_aid_rules_for_cjk_and_korean_pairs() -> None:
    cap = _CaptureClient()

    ja_pair = get_pair("en-ja")
    build_anchors(
        Tutor(cap, pair=ja_pair),  # type: ignore[arg-type]
        title="朝市",
        woven="{市場|いちば}が開く。",
        focus=[{"target": "市場", "gloss": "market"}],
        pair=ja_pair,
    )
    assert "{kanji|kana}" in cap.last_prompt
    assert "Reading aid rules" in cap.last_prompt

    zh_pair = get_pair("en-zh")
    build_anchors(
        Tutor(cap, pair=zh_pair),  # type: ignore[arg-type]
        title="茶馆",
        woven="{市场|shìchǎng}很热闹。",
        focus=[{"target": "市场", "gloss": "market"}],
        pair=zh_pair,
    )
    assert "{hanzi|pinyin}" in cap.last_prompt
    assert "Reading aid rules" in cap.last_prompt

    ko_pair = get_pair("en-ko")
    build_anchors(
        Tutor(cap, pair=ko_pair),  # type: ignore[arg-type]
        title="경제",
        woven="{경제|經濟}가 성장한다.",
        focus=[{"target": "경제", "gloss": "economy"}],
        pair=ko_pair,
    )
    assert "{hangul|hanja}" in cap.last_prompt
    assert "Reading aid rules" in cap.last_prompt

    ja_zh_pair = get_pair("ja-zh")
    build_anchors(
        Tutor(cap, pair=ja_zh_pair),  # type: ignore[arg-type]
        title="市場",
        woven="{市場|いちば}と{市场|shìchǎng}。",
        focus=[{"target": "市场", "gloss": "市場"}],
        pair=ja_zh_pair,
    )
    assert "{kanji|kana}" in cap.last_prompt
    assert "{hanzi|pinyin}" in cap.last_prompt


def test_build_anchors_omits_reading_aid_rules_for_non_ruby_pairs() -> None:
    cap = _CaptureClient()
    es_pair = get_pair("en-es")
    build_anchors(
        Tutor(cap, pair=es_pair),  # type: ignore[arg-type]
        title="El mercado",
        woven="El mercado abre temprano.",
        focus=[{"target": "mercado", "gloss": "market"}],
        pair=es_pair,
    )
    assert "Reading aid rules" not in cap.last_prompt
    assert "{kanji|kana}" not in cap.last_prompt


def test_parse_vocab_item_populates_reading_and_hanja_from_anchor_markup() -> None:
    ja_item = _parse_vocab_item("**{市場|いちば}** (market)", pair=get_pair("en-ja"))
    assert ja_item is not None
    assert ja_item.term == "市場"
    assert ja_item.reading == "いちば"
    assert ja_item.hanja is None

    zh_item = _parse_vocab_item("**{市场|shìchǎng}** (market)", pair=get_pair("en-zh"))
    assert zh_item is not None
    assert zh_item.term == "市场"
    assert zh_item.reading == "shìchǎng"
    assert zh_item.hanja is None

    ko_item = _parse_vocab_item("**{경제|經濟}** (economy)", pair=get_pair("en-ko"))
    assert ko_item is not None
    assert ko_item.term == "경제"
    assert ko_item.hanja == "經濟"
    assert ko_item.reading is None

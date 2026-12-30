"""Wave 23A tests: CJK/Korean lexicon reading-aid coverage, VocabAnchor aids, and glossary retention."""

from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import build_lexicons  # noqa: E402
from lexicon_seed_data import KOREAN_NATIVE_TERMS  # noqa: E402

from app import diglot  # noqa: E402
from app.diglot.anchors import _parse_vocab_item  # noqa: E402
from app.diglot.models import VocabAnchor  # noqa: E402
from app.glossary import build_glossary  # noqa: E402
from app.languages import get_pair_or_default  # noqa: E402

_KANJI_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf々]")


def test_verify_cjk_reading_aids_passes_on_all_18_rebuilt_databases() -> None:
    lexicons_dir = ROOT / "lexicons"
    errors = build_lexicons.verify_cjk_reading_aids(lexicons_dir)
    assert errors == [], f"Unexpected CJK reading-aid errors: {errors}"


def test_rebuilt_ja_and_zh_dbs_have_complete_readings_and_exclude_kana_only() -> None:
    pivot_path = ROOT / "lexicons" / "pivot.db"
    assert pivot_path.is_file()

    expected_ja_readings = {
        "上": "うえ",
        "下": "した",
        "熱": "ねつ",
        "二": "に",
        "組み": "くみ",
        "明確な": "めいかくな",
        "適切な": "てきせつな",
        "重要な": "じゅうような",
        "低下だけ": "ていかだけ",
        "小さな": "ちいさな",
        "歩ける": "あるける",
        "考えられてい": "かんがえられてい",
        "夕方頃": "ゆうがたごろ",
    }

    with sqlite3.connect(f"file:{pivot_path}?mode=ro", uri=True) as conn:
        ja_rows = conn.execute("SELECT term, reading FROM terms_ja").fetchall()
        ja_rows.extend(
            conn.execute(
                "SELECT term, reading FROM pair_overrides WHERE pair_id LIKE '%-ja'"
            ).fetchall()
        )
        zh_rows = conn.execute("SELECT term, reading FROM terms_zh").fetchall()

    reading_by_term = {t: r for t, r in ja_rows}
    missing_kanji = [t for t, r in ja_rows if _KANJI_RE.search(t) and not r]
    kana_only_forced = [t for t, r in ja_rows if not _KANJI_RE.search(t) and r]
    assert missing_kanji == [], f"pivot.db(ja) missing kanji reading: {missing_kanji[:5]}"
    assert kana_only_forced == [], f"pivot.db(ja) forced reading on kana-only terms: {kana_only_forced[:5]}"
    for term, expected in expected_ja_readings.items():
        if term in reading_by_term:
            assert reading_by_term[term] == expected, (
                f"pivot.db(ja) has wrong reading for {term}: {reading_by_term[term]!r} != {expected!r}"
            )
    for term in ("上", "下", "熱", "二"):
        assert reading_by_term.get(term) == expected_ja_readings[term]

    missing_hanzi = [t for t, r in zh_rows if _KANJI_RE.search(t) and not r]
    assert missing_hanzi == [], f"pivot.db(zh) missing hanzi reading: {missing_hanzi[:5]}"


def test_rebuilt_ko_dbs_share_hanja_and_exclude_native_korean() -> None:
    pivot_path = ROOT / "lexicons" / "pivot.db"
    assert pivot_path.is_file()

    with sqlite3.connect(f"file:{pivot_path}?mode=ro", uri=True) as conn:
        rows = conn.execute("SELECT term, lemma, hanja FROM terms_ko").fetchall()
    hanja_map = {t: h for t, _l, h in rows if h}
    assert len(hanja_map) >= 250, f"pivot.db(ko) has too few hanja entries: {len(hanja_map)}"
    assert hanja_map.get("시간") == "時間"
    assert hanja_map.get("도서관") == "圖書館"
    assert hanja_map.get("해안") == "海岸"
    native_leaks = [
        (term, hanja)
        for term, lemma, hanja in rows
        if hanja and (term in KOREAN_NATIVE_TERMS or lemma in KOREAN_NATIVE_TERMS)
    ]
    assert native_leaks == [], f"pivot.db(ko) assigned hanja to native Korean terms: {native_leaks[:5]}"


def test_resolve_reading_aids_derives_ja_ko_hanja_and_skips_native() -> None:
    # Derives from pure 2+ kanji gloss when not already in TERM_READING_AIDS
    _r, hanja, _ipa, _note = build_lexicons._resolve_reading_aids(
        "ko",
        "가상어",
        "가상어",
        "",
        "",
        "",
        "",
        gloss="仮想語",
        base_code="ja",
    )
    assert hanja == "仮想語"

    # Never assigns hanja to native Korean words even with a 2-kanji Japanese gloss
    _r2, native_hanja, _ipa2, _note2 = build_lexicons._resolve_reading_aids(
        "ko",
        "오늘",
        "오늘",
        "",
        "",
        "",
        "",
        gloss="今日",
        base_code="ja",
    )
    assert native_hanja == ""

    # Never assigns hanja when syllable length mismatches a 2-kanji gloss
    _r3, mismatch_hanja, _ipa3, _note3 = build_lexicons._resolve_reading_aids(
        "ko",
        "해마다",
        "해마다",
        "",
        "",
        "",
        "",
        gloss="毎年",
        base_code="ja",
    )
    assert mismatch_hanja == ""


def test_verify_cjk_reading_aids_flags_missing_entries(tmp_path: Path) -> None:
    ja_pair = build_lexicons._resolve_pair("en-ja")
    zh_pair = build_lexicons._resolve_pair("en-zh")
    jako_pair = build_lexicons._resolve_pair("ja-ko")

    build_lexicons.compile_lexicon_db(
        ja_pair,
        [("未知語テスト", "未知語テスト", "noun", "unknown test word", 1)],
        tmp_path / "en-ja.db",
    )
    build_lexicons.compile_lexicon_db(
        zh_pair,
        [("测试新词", "测试新词", "noun", "test new word", 1)],
        tmp_path / "en-zh.db",
    )
    # Manually clear hanja in ja-ko.db to confirm verify flags derivable pure-kanji glosses
    jako_db = tmp_path / "ja-ko.db"
    build_lexicons.compile_lexicon_db(
        jako_pair,
        [("가상어", "가상어", "noun", "仮想語", 1)],
        jako_db,
    )
    with sqlite3.connect(str(jako_db)) as conn:
        conn.execute("UPDATE entries SET hanja = ''")
        conn.commit()

    errors = build_lexicons.verify_cjk_reading_aids(tmp_path, ["en-ja", "en-zh", "ja-ko"])
    assert len(errors) == 3
    assert any("en-ja" in e for e in errors)
    assert any("en-zh" in e for e in errors)
    assert any("ja-ko" in e for e in errors)

    # Also verify trailing-kana mismatch detection on *-ja.db
    with sqlite3.connect(str(tmp_path / "en-ja.db")) as conn:
        conn.execute(
            "UPDATE entries SET term = '明確な', lemma = '明確', reading = 'めいかく'"
        )
        conn.commit()
    mismatch_errors = build_lexicons.verify_cjk_reading_aids(tmp_path, ["en-ja"])
    assert any("mismatched trailing kana" in e for e in mismatch_errors)


def test_vocab_anchor_extracts_and_serializes_reading_and_hanja() -> None:
    en_ja = get_pair_or_default("en-ja")
    ja_ko = get_pair_or_default("ja-ko")

    ja_anchor = _parse_vocab_item("**{図書館|としょかん}** (*library*)", pair=en_ja)
    assert ja_anchor == VocabAnchor(term="図書館", gloss="library", reading="としょかん", hanja=None)
    assert ja_anchor.to_dict() == {
        "term": "図書館",
        "gloss": "library",
        "examples": [],
        "reading": "としょかん",
    }

    ko_anchor = _parse_vocab_item("**{기차|汽車}** (*列車*)", pair=ja_ko)
    assert ko_anchor == VocabAnchor(term="기차", gloss="列車", reading=None, hanja="汽車")
    assert ko_anchor.to_dict() == {
        "term": "기차",
        "gloss": "列車",
        "examples": [],
        "hanja": "汽車",
    }

    # Standalone inference without explicit pair still distinguishes hanja vs reading
    inferred_ko = _parse_vocab_item("**{시간|時間}** (*time*)")
    assert inferred_ko is not None and inferred_ko.hanja == "時間" and inferred_ko.reading is None

    plain_anchor = _parse_vocab_item("**volver** (*to return*)")
    assert plain_anchor is not None
    assert plain_anchor.to_dict() == {"term": "volver", "gloss": "to return", "examples": []}


def test_glossary_absorb_article_retains_inline_and_vocab_box_aids() -> None:
    ja_ko = get_pair_or_default("ja-ko")
    md = """\
# Test Lesson

**Language Pair:** ja-ko

{토요일|土曜日}인데 일찍 나왔네요 (*土曜日なのに早く出てきたね*)。

## Post-Reading Anchors

### Recycled Vocabulary Box
- **{기차|汽車}** (*列車*)
- **{시간|時間}** (*時間*)
"""
    art = diglot.parse_article(md, fallback_slug="ja-ko-test", pair=ja_ko)
    assert art is not None
    assert len(art.vocab) == 2
    assert art.vocab[0].hanja == "汽車"
    assert art.vocab[1].hanja == "時間"

    glossary = build_glossary(ja_ko, [art], [])
    box_entry = glossary.lookup("기차", article=art.slug, pair=ja_ko)
    assert box_entry is not None
    assert box_entry.source == "vocabulary box"
    assert box_entry.hanja == "汽車"

    inline_entries = [
        entry
        for bucket in glossary.entries.values()
        for entry in bucket
        if entry.source == "article"
    ]
    assert any(entry.hanja and "土曜日" in entry.hanja for entry in inline_entries)


def test_glossary_absorb_article_preserves_hanja_on_ja_ko_starter_lessons() -> None:
    ja_ko = get_pair_or_default("ja-ko")
    articles = []
    for md_path in sorted((ROOT / "corpus").glob("ja-ko-*.md")):
        articles.extend(diglot.parse_file(md_path))
    assert len(articles) >= 5

    glossary = build_glossary(ja_ko, articles, [])
    article_entries_with_hanja = [
        entry
        for key, bucket in glossary.entries.items()
        if key.startswith("w:")
        for entry in bucket
        if entry.source == "article" and entry.hanja
    ]
    assert len(article_entries_with_hanja) > 0


def test_rebuilt_dbs_fix_ko_ja_fullwidth_hada_hanja_zh_de_and_fr_suis() -> None:
    from app.lexicon import LexiconManager

    lexicons_dir = ROOT / "lexicons"
    pivot_path = lexicons_dir / "pivot.db"

    # 1. ko-ja has none of the 8 corrupted fullwidth headwords and has all split entries
    with sqlite3.connect(f"file:{pivot_path}?mode=ro", uri=True) as conn:
        ko_ja_terms = {
            r[0]
            for r in conn.execute(
                "SELECT term FROM pair_overrides WHERE pair_id = 'ko-ja'"
            ).fetchall()
        } | {r[0] for r in conn.execute("SELECT term FROM terms_ja").fetchall()}
        en_ko_hanja = dict(conn.execute("SELECT term, hanja FROM terms_ko").fetchall())
        ja_ko_hanja = dict(
            conn.execute(
                "SELECT term, hanja FROM pair_overrides WHERE pair_id = 'ja-ko'"
            ).fetchall()
        )
        zh_de_rows = conn.execute(
            "SELECT term, pos, reading FROM terms_zh WHERE term = '地'"
        ).fetchall()

    for bad in ("少なくて；書いて", "時；詩", "時が；詩が", "注いで；従って", "目；雪", "個；犬", "閉じて；巻いて", "ミンス（人名）"):
        assert bad not in ko_ja_terms
    for good in ("少なくて", "書いて", "時", "詩", "時が", "詩が", "注いで", "従って", "目", "雪", "個", "犬", "閉じて", "巻いて", "ミンス"):
        assert good in ko_ja_terms

    # 2. Recoverable Sino-Korean -하다 verbs carry Hanja in terms_ko and ja-ko overrides
    assert en_ko_hanja.get("도착하다") == "到着"
    assert en_ko_hanja.get("시작하다") == "始作"
    assert en_ko_hanja.get("사용하다") == "使用"
    assert en_ko_hanja.get("계속하다") == "繼續"
    assert ja_ko_hanja.get("시작했다") == "始作"
    assert ja_ko_hanja.get("기록하는") == "記錄"

    # 3. Chinese particle 地 carries reading 'de' in terms_zh
    for _term, pos, reading in zh_de_rows:
        if pos == "part":
            assert reading == "de", f"pivot.db(zh): expected 地(part) -> 'de', got {reading!r}"

    # 4. fr-en maps 'i follow' to 'suivre' rather than 'être'
    mgr = LexiconManager(lexicons_dir)
    try:
        hit = mgr.lookup("i follow", pair=get_pair_or_default("fr-en"))
        assert hit is not None and hit.gloss == "suivre"
    finally:
        mgr.close()


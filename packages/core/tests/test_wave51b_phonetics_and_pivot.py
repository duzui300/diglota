"""Regression and unit tests for Wave 51B: localized phonetic cue catalog & English-pivot sense gating."""

from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import build_lexicons  # noqa: E402
import lexicon_qa  # noqa: E402

from app.languages import deterministic_pronunciation_note, get_pair  # noqa: E402
from app.languages.phonetics.cues import (  # noqa: E402
    CUE_CATALOG,
    CUES_EN,
    SUPPORTED_BASE_LANGS,
    format_localized_cues,
    localize_cue,
)
from app.lexicon import LexiconManager  # noqa: E402
from app.surface_aids import apply_surface_aids  # noqa: E402

_IPA_SLASH_RE = re.compile(r"/[^/\s]+/")
_TARGET_SAMPLES: dict[str, str] = {
    "ar": "الشمس",
    "de": "Straße",
    "en": "thought",
    "es": "niño",
    "fr": "bonjour",
    "it": "famiglia",
    "pt": "coração",
    "ru": "привет",
}


def test_cue_catalog_covers_all_11_base_languages_and_preserves_ipa() -> None:
    assert set(SUPPORTED_BASE_LANGS) == {"en", "es", "fr", "ja", "ko", "de", "zh", "it", "pt", "ru", "ar"}
    assert set(CUE_CATALOG.keys()) == set(SUPPORTED_BASE_LANGS)
    expected_ids = set(CUES_EN.keys())
    assert len(expected_ids) >= 138

    for base_code in SUPPORTED_BASE_LANGS:
        catalog = CUE_CATALOG[base_code]
        assert set(catalog.keys()) == expected_ids, f"Cue ID mismatch for {base_code}"
        for cue_id, en_text in CUES_EN.items():
            loc_text = catalog[cue_id]
            assert loc_text and loc_text.strip() == loc_text
            if base_code != "en":
                assert loc_text.lower() != en_text.lower(), (
                    f"{base_code}:{cue_id} was not translated: {loc_text!r}"
                )
            for ipa_tok in _IPA_SLASH_RE.findall(en_text):
                assert ipa_tok in loc_text, (
                    f"{base_code}:{cue_id} missing IPA token {ipa_tok!r} in {loc_text!r}"
                )
            assert len(loc_text.split()) <= 12, f"{base_code}:{cue_id} too many words: {loc_text!r}"


@pytest.mark.parametrize("target_code", sorted(_TARGET_SAMPLES))
def test_deterministic_pronunciation_note_localizes_all_11_base_languages(target_code: str) -> None:
    sample = _TARGET_SAMPLES[target_code]
    default_note = deterministic_pronunciation_note(sample, target_code)
    en_note = deterministic_pronunciation_note(sample, target_code, base_code="en")
    assert default_note is not None
    assert default_note == en_note
    assert deterministic_pronunciation_note(sample, target_code, base_code="unknown") == en_note

    for base_code in SUPPORTED_BASE_LANGS:
        note = deterministic_pronunciation_note(sample, target_code, base_code=base_code)
        assert note is not None, f"Missing note for {base_code}->{target_code} ({sample!r})"
        assert len(note.split()) <= 12, f"Too many words for {base_code}->{target_code}: {note!r}"
        if base_code != "en":
            assert note != en_note, f"{base_code}->{target_code} fell back to English: {note!r}"
        if base_code == "zh":
            assert len(note) <= 36
        elif base_code == "ja":
            assert len(note) <= 44


def test_cjk_and_arabic_punctuation_and_unsupported_targets() -> None:
    zh_note = format_localized_cues(["es.ny", "stress.penultimate"], base_code="zh")
    ja_note = format_localized_cues(["es.ny", "stress.penultimate"], base_code="ja")
    ar_note = format_localized_cues(["de.sch", "stress.first"], base_code="ar")
    en_note = format_localized_cues(["es.ny", "stress.penultimate"], base_code="en")

    assert zh_note is not None and "；" in zh_note and "; " not in zh_note
    assert ja_note is not None and "；" in ja_note and "; " not in ja_note
    assert ar_note is not None and "؛ " in ar_note
    assert en_note == "Ñ pronounced /ɲ/; penultimate-syllable stress"
    assert localize_cue("custom literal cue", "zh") == "custom literal cue"

    for cjk_target, word in (("ja", "時間"), ("ko", "시간"), ("zh", "时间")):
        assert deterministic_pronunciation_note(word, cjk_target, base_code="zh") is None


def test_apply_surface_aids_passes_base_code_to_pronunciation_note() -> None:
    zh_payload: dict[str, str] = {}
    apply_surface_aids(zh_payload, term="niño", target_code="es", base_code="zh")
    assert zh_payload["pronunciation_note"] == deterministic_pronunciation_note("niño", "es", base_code="zh")
    assert "；" in zh_payload["pronunciation_note"]

    en_payload: dict[str, str] = {}
    apply_surface_aids(en_payload, term="niño", target_code="es")
    assert en_payload["pronunciation_note"] == deterministic_pronunciation_note("niño", "es", base_code="en")


def test_extract_pivot_keys_retains_sense_qualifiers_and_strips_grammar_parens() -> None:
    assert build_lexicons._extract_pivot_keys("change (money)") == [("change", "money")]
    assert build_lexicons._extract_pivot_keys("the (fem./pl.)") == [("the", "")]
    assert build_lexicons._extract_pivot_keys("arrive (subj.)") == [("arrive", "")]
    assert build_lexicons._extract_pivot_keys("floor, story") == [("floor", ""), ("story", "")]


def test_compiled_lexicons_polysemous_pivot_and_localized_notes() -> None:
    lex_dir = REPO_ROOT / "lexicons"
    mgr = LexiconManager(lex_dir)
    try:
        zh_es = get_pair("zh-es")
        vez = mgr.lookup("vez", pair=zh_es)
        assert vez is not None and "次" in vez.gloss and "时间" not in vez.gloss
        madera = mgr.lookup("madera", pair=zh_es)
        assert madera is not None and "木头" in madera.gloss and "森林" not in madera.gloss
        piso = mgr.lookup("piso", pair=zh_es)
        assert piso is not None and ("楼层" in piso.gloss or "地板" in piso.gloss) and "故事" not in piso.gloss

        de_it = get_pair("de-it")
        resto = mgr.lookup("resto", pair=de_it)
        assert resto is not None and "Wandel" not in resto.gloss and (
            "Wechselgeld" in resto.gloss or "Rest" in resto.gloss
        )
    finally:
        mgr.close()

    # Spot-check non-English-base DBs have localized pronunciation notes
    for pair_id, term in (("ja-ru", "приве́т"), ("zh-es", "niño"), ("ar-de", "Zeit")):
        with sqlite3.connect(str(lex_dir / f"{pair_id}.db")) as conn:
            row = conn.execute(
                "SELECT pronunciation_note FROM entries WHERE term = ?",
                (term,),
            ).fetchone()
        assert row is not None and row[0]
        base_code, target_code = pair_id.split("-", 1)
        assert row[0] == deterministic_pronunciation_note(term, target_code, base_code=base_code)
        assert row[0] != deterministic_pronunciation_note(term, target_code, base_code="en")


def test_lexicon_qa_detects_english_note_leakage(tmp_path: Path) -> None:
    db_path = tmp_path / "zh-es.db"
    src_db = REPO_ROOT / "lexicons" / "zh-es.db"
    db_path.write_bytes(src_db.read_bytes())
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "UPDATE entries SET pronunciation_note = 'Ñ pronounced /ɲ/; penultimate-syllable stress' "
            "WHERE term = 'niño'"
        )
        conn.commit()

    # Run only the English-clause detection logic against the tampered DB
    en_only_clauses = {
        en_val.lower()
        for cue_id, en_val in CUES_EN.items()
        if CUE_CATALOG["zh"].get(cue_id, "").lower() != en_val.lower()
    }
    with sqlite3.connect(str(db_path)) as conn:
        bad = [
            term
            for term, note in conn.execute(
                "SELECT term, pronunciation_note FROM entries WHERE pronunciation_note != ''"
            ).fetchall()
            if any(
                c.strip().lower() in en_only_clauses
                for c in lexicon_qa._NOTE_CLAUSE_SPLIT_RE.split(note)
                if c.strip()
            )
        ]
    assert "niño" in bad

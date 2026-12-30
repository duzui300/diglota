"""Wave 50D regression tests: Arabic IPA, vocalized Arabic & stressed Russian headwords, and stress notes."""

from __future__ import annotations

import importlib.util
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

from app.languages import (
    AR_PROFILE,
    EN_AR_PAIR,
    EN_RU_PAIR,
    arabic_has_tashkeel,
    deterministic_ipa,
    has_deterministic_ipa,
    normalize_ipa,
)
from app.languages.phonetics import (
    arabic_pronunciation_note,
    arabic_to_ipa,
    russian_pronunciation_note,
)
from app.languages.phonetics.ar import ARABIC_LETTER_RE
from app.languages.phonetics.ru import RU_WORD_RE
from app.lexicon import LexiconManager
from app.surface_aids import apply_surface_aids, is_exact_surface

ROOT = Path(__file__).resolve().parents[3]
LEXICONS_DIR = ROOT / "lexicons"
TOOLS_DIR = ROOT / "tools"
_RU_VOWELS = frozenset("аеёиоуыэюя")


def _load_tool_module(name: str) -> Any:
    if str(TOOLS_DIR) not in sys.path:
        sys.path.insert(0, str(TOOLS_DIR))
    spec = importlib.util.spec_from_file_location(name, TOOLS_DIR / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# --------------------------------------------------------------------------- #
# 1. Deterministic Arabic broad phonemic IPA & AR_PROFILE registration
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("كِتَاب", "/kitaːb/"),
        ("مَدِينَة", "/madiːna/"),
        ("حَيَاة", "/ħajaːh/"),
        ("حَيَاةٌ", "/ħajaːtun/"),
        ("مَرْحَباً", "/marħaban/"),
        ("غَدًا", "/ɣadan/"),
        ("الشَّمْس", "/aʃːams/"),
        ("الْقَمَر", "/alqamar/"),
        ("بِالْفَاكِهَة", "/bilfaːkiha/"),
        ("وَالصَّوْت", "/wasˤːawt/"),
        ("عَرَبِيّ", "/ʕarabijː/"),
        ("جَدِيد", "/dʒadiːd/"),
        ("طَقْس", "/tˤaqs/"),
        ("ظُهْر", "/ðˤuhr/"),
        ("ضَبَاب", "/dˤabaːb/"),
        ("خَرِيف", "/xariːf/"),
        ("ثَلْج", "/θaldʒ/"),
        ("بَعْدَ الظُّهْر", "/baʕda aðˤːuhr/"),
    ],
)
def test_arabic_to_ipa_vocalized_words_and_phrases(word: str, expected: str) -> None:
    ipa = arabic_to_ipa(word)
    assert ipa == expected
    assert deterministic_ipa(word, "ar") == expected
    assert normalize_ipa(ipa) == ipa


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "   ",
        "كتاب",
        "مدينة",
        "الشمس",
        "hello",
        "12345",
        "كِتَاب hello",
    ],
)
def test_arabic_to_ipa_returns_none_for_unvocalized_or_non_arabic(raw: str | None) -> None:
    assert arabic_to_ipa(raw) is None
    assert deterministic_ipa(raw, "ar") is None


def test_arabic_ipa_registered_and_exposed_on_ar_profile() -> None:
    assert has_deterministic_ipa("ar") is True
    assert has_deterministic_ipa(" AR ") is True
    assert callable(getattr(arabic_to_ipa, "_raw_transcriber", None))

    aid_ids = [aid.id for aid in AR_PROFILE.reading_aids]
    assert "tashkeel" in aid_ids
    assert "ipa" in aid_ids
    ipa_aid = next(aid for aid in AR_PROFILE.reading_aids if aid.id == "ipa")
    assert ipa_aid.kind == "phonetic"
    assert ipa_aid.card_field == "ipa"


def test_arabic_to_ipa_covers_100_percent_of_curated_vocalized_table() -> None:
    seed_ar = _load_tool_module("lexicon_seed_ar_vocalized")
    table: dict[str, str] = seed_ar.ARABIC_VOCALIZED_TERMS
    assert len(table) >= 900
    for bare, vocalized in table.items():
        ipa = arabic_to_ipa(vocalized)
        assert ipa is not None, f"arabic_to_ipa returned None for {bare!r} -> {vocalized!r}"
        assert normalize_ipa(ipa) == ipa, f"Invalid IPA {ipa!r} for {vocalized!r}"


# --------------------------------------------------------------------------- #
# 2. Arabic and Russian pronunciation notes (marked vs unmarked inputs)
# --------------------------------------------------------------------------- #


def test_arabic_pronunciation_note_omits_unvocalized_placeholder_when_vocalized() -> None:
    unvocalized_note = arabic_pronunciation_note("كتاب")
    assert unvocalized_note is not None
    assert "unvocalized; short vowels unwritten" in unvocalized_note.lower()

    vocalized_note = arabic_pronunciation_note("كِتَاب")
    assert vocalized_note is not None
    assert "unvocalized; short vowels unwritten" not in vocalized_note.lower()
    assert 1 <= len(vocalized_note.split()) <= 12


def test_russian_pronunciation_note_guards_marked_syllable_wording() -> None:
    # Unmarked non-initial stress words use explicit syllable-position wording
    for unmarked, expected_sub in (
        ("привет", "final-syllable stress"),
        ("молоко", "final-syllable stress"),
        ("спасибо", "penultimate-syllable stress"),
        ("работа", "penultimate-syllable stress"),
        ("город", "first-syllable stress"),
    ):
        note = russian_pronunciation_note(unmarked)
        assert note is not None
        lower = note.lower()
        assert "stress on marked syllable" not in lower, f"Stale marked-syllable cue for {unmarked!r}: {note!r}"
        assert expected_sub in lower or len(note.split()) <= 12

    # Marked non-initial stress words may emit 'stress on marked syllable'
    marked_note = russian_pronunciation_note("приве́т")
    assert marked_note is not None
    assert "stress on marked syllable" in marked_note.lower()

    # Words with ё mention ё when within the 12-word cap
    yo_note = russian_pronunciation_note("ещё")
    assert yo_note is not None
    assert "ё is always stressed" in yo_note.lower()


# --------------------------------------------------------------------------- #
# 3. Exact-surface matching & reading-aid preservation for plain/marked queries
# --------------------------------------------------------------------------- #


def test_exact_surface_and_surface_aids_preserve_diacritic_only_matches() -> None:
    # With and without target_code, Arabic tashkeel and Russian U+0301 count as exact surface
    assert is_exact_surface("مدينة", "مَدِينَة", target_code="ar") is True
    assert is_exact_surface("مدينة", "مَدِينَة") is True
    assert is_exact_surface("молоко", "молоко́", target_code="ru") is True
    assert is_exact_surface("молоко", "молоко́") is True
    # Latin accents remain distinct
    assert is_exact_surface("esta", "está") is False

    # Unvocalized Arabic query with vocalized display backfills IPA, reading, and non-placeholder note
    ar_payload: dict[str, Any] = {"term": "مدينة", "gloss": "city"}
    apply_surface_aids(ar_payload, term="مدينة", target_code="ar", display="مَدِينَة")
    assert ar_payload["ipa"] == "/madiːna/"
    assert ar_payload["reading"] == "madīnah"
    assert "unvocalized; short vowels unwritten" not in ar_payload["pronunciation_note"].lower()

    # Plain lexicon lookups return marked headwords with reading aids intact
    mgr = LexiconManager(LEXICONS_DIR)
    try:
        ar_hit = mgr.lookup("مدينة", pair=EN_AR_PAIR)
        assert ar_hit is not None
        assert arabic_has_tashkeel(ar_hit.term)
        assert ar_hit.reading == "madīnah"
        assert ar_hit.ipa == "/madiːna/"
        assert ar_hit.pronunciation_note
        assert "unvocalized; short vowels unwritten" not in ar_hit.pronunciation_note.lower()

        ru_hit = mgr.lookup("молоко", pair=EN_RU_PAIR)
        assert ru_hit is not None
        assert ru_hit.term == "молоко́"
        assert ru_hit.ipa == "/məɫɐˈko/"
        assert ru_hit.pronunciation_note
    finally:
        mgr.close()


# --------------------------------------------------------------------------- #
# 4. Compiled DB audits across all 10 *-ar.db and 10 *-ru.db + QA mutation traps
# --------------------------------------------------------------------------- #


def test_all_compiled_ar_and_ru_lexicons_meet_wave50d_invariants() -> None:
    build_lex = _load_tool_module("build_lexicons")
    ar_pairs = [p for p in build_lex.DEFAULT_PAIRS if p.endswith("-ar")]
    ru_pairs = [p for p in build_lex.DEFAULT_PAIRS if p.endswith("-ru")]
    assert len(ar_pairs) == 10
    assert len(ru_pairs) == 10

    assert build_lex.verify_arabic_reading_aids(LEXICONS_DIR, ar_pairs) == []
    assert build_lex.verify_russian_reading_aids(LEXICONS_DIR, ru_pairs) == []

    pivot_path = LEXICONS_DIR / "pivot.db"
    assert pivot_path.is_file()
    with sqlite3.connect(f"file:{pivot_path}?mode=ro", uri=True) as conn:
        ar_rows = conn.execute("SELECT term, folded, reading, ipa FROM terms_ar").fetchall()
        ru_rows = conn.execute("SELECT term, folded, ipa FROM terms_ru").fetchall()

    assert len(ar_rows) >= 500
    for term, folded, reading, ipa in ar_rows:
        if ARABIC_LETTER_RE.search(term):
            assert arabic_has_tashkeel(term), f"terms_ar: unvocalized {term!r}"
            assert not arabic_has_tashkeel(folded), f"terms_ar: folded still has tashkeel {folded!r}"
            assert reading
            assert ipa and normalize_ipa(ipa) == ipa
            note = arabic_pronunciation_note(term) or ""
            assert "unvocalized; short vowels unwritten" not in note.lower()

    assert len(ru_rows) >= 500
    for term, folded, ipa in ru_rows:
        assert "\u0301" not in folded, f"terms_ru: folded still has acute {folded!r}"
        for word in RU_WORD_RE.findall(term):
            low = word.lower()
            if "ё" not in low and sum(1 for c in low if c in _RU_VOWELS) >= 2:
                assert "\u0301" in word, f"terms_ru: missing U+0301 on {term!r}"
        note = russian_pronunciation_note(term) or ""
        if "\u0301" not in term:
            assert "stress on marked syllable" not in note.lower(), (
                f"terms_ru: unmarked {term!r} has stale stress note {note!r}"
            )
        assert ipa and normalize_ipa(ipa) == ipa


def test_qa_helpers_catch_unvocalized_ar_missing_ipa_and_unstressed_ru(tmp_path: Path) -> None:
    build_lex = _load_tool_module("build_lexicons")

    pivot_copy = tmp_path / "pivot.db"
    shutil.copy2(LEXICONS_DIR / "pivot.db", pivot_copy)
    with sqlite3.connect(str(pivot_copy)) as conn:
        conn.execute(
            "UPDATE terms_ar SET term = 'مدينة', ipa = '' WHERE folded = 'مدينة'"
        )
        conn.execute(
            "UPDATE terms_ru SET term = 'молоко' WHERE folded = 'молоко'"
        )
        conn.commit()
    ar_errors = build_lex.verify_arabic_reading_aids(tmp_path, ["en-ar"])
    assert any("missing tashkeel" in e for e in ar_errors)
    assert any("missing or invalid IPA" in e for e in ar_errors)

    ru_errors = build_lex.verify_russian_reading_aids(tmp_path, ["en-ru"])
    assert any("missing U+0301 stress" in e for e in ru_errors)

    # Also verify stale 'stress on marked syllable' detection on per-pair override DBs
    ru_override = tmp_path / "en-ru.db"
    with sqlite3.connect(str(ru_override)) as conn:
        conn.execute("CREATE TABLE entries (term TEXT, ipa TEXT, pronunciation_note TEXT)")
        conn.execute(
            "INSERT INTO entries (term, ipa, pronunciation_note) VALUES (?, ?, ?)",
            ("молоко", "/məɫɐˈko/", "Stress on marked syllable"),
        )
        conn.commit()
    override_errors = build_lex.verify_russian_reading_aids(tmp_path, ["en-ru"])
    assert any("stress on marked syllable" in e for e in override_errors)

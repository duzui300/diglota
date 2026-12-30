"""Unit and corpus regression tests for Arabic transliteration, offline aids, lexicons, and TTS."""

from __future__ import annotations

import importlib.util
import re
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

from app import diglot
from app.glossary import Glossary, LayeredGlossary
from app.languages import (
    BUILTIN_PROFILES,
    EN_AR_PAIR,
    arabic_has_tashkeel,
    arabic_transliterate,
    get_pair_or_default,
)
from app.languages.phonetics.ar import ARABIC_LETTER_RE
from app.lexicon import LexiconManager
from app.library import Library
from app.services.lookup import LookupService
from app.services.vocabulary import article_glossary_entries, article_lexicon_entries
from app.store import Store
from app.tts.presets import SAMPLE_SENTENCES, sample_sentence_for

ROOT = Path(__file__).resolve().parents[3]
CORPUS_DIR = ROOT / "corpus"
LEXICONS_DIR = ROOT / "lexicons"
TOOLS_DIR = ROOT / "tools"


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
# 1. Fixed arabic_transliterate rules
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        # Definite article after single-letter proclitics (moon & sun letters)
        ("بِالْفَاكِهَة", "bi-l-fākihah"),
        ("بِالْفِعْل", "bi-l-fiʿl"),
        ("بِالْمِظَلَّات", "bi-l-miẓallāt"),
        ("وَالصَّوْت", "wa-ṣ-ṣawt"),
        ("وَالنَّصَائِح", "wa-n-naṣāʾiḥ"),
        ("وَالْخُضَار", "wa-l-khuḍār"),
        ("وَالْمُجْتَمَع", "wa-l-mujtamaʿ"),
        ("وَالْمُحَادَثَات", "wa-l-muḥādathāt"),
        ("فَالشَّمْس", "fa-sh-shams"),
        ("كَالْقَمَر", "ka-l-qamar"),
        ("وَبِالْكِتَاب", "wabi-l-kitāb"),
        # False-positive guard: vocalized lam is NOT definite article
        ("وَالِد", "wālid"),
        ("بَالِغ", "bāligh"),
        # Unvoweled ta marbuta after both short a and long ā
        ("حَيَاة", "ḥayāh"),
        ("صَلَاة", "ṣalāh"),
        ("قَنَاة", "qanāh"),
        ("مَدِينَة", "madīnah"),
        ("حَيَاةٌ", "ḥayātun"),
        # Word-initial and post-article bare alif (hamzat al-wasl)
        ("امْتَلَأَ", "amtalaʾa"),
        ("امْرَأَة", "amraʾah"),
        ("الْاحْتِيَاجَات", "al-aḥtiyājāt"),
        ("الْاثْنَيْن", "al-athnayn"),
    ],
)
def test_arabic_transliterate_fixed_rules(word: str, expected: str) -> None:
    assert arabic_transliterate(word) == expected


def test_arabic_transliterate_zero_defects_across_en_ar_starter_lessons() -> None:
    unique_vocalized: dict[str, str] = {}
    for md_path in sorted(CORPUS_DIR.glob("en-ar-*.md")):
        for article in diglot.parse_file(md_path):
            for block in article.blocks:
                for span in block.spans:
                    if span.lang != "ar":
                        continue
                    for token in EN_AR_PAIR.target.tokenize(span.text):
                        if arabic_has_tashkeel(token):
                            tr = arabic_transliterate(token)
                            assert tr, f"Empty transliteration for {token!r}"
                            unique_vocalized[token] = tr

    assert len(unique_vocalized) >= 200
    for token, tr in unique_vocalized.items():
        assert not re.search(r"(?:bi|wa|fa|ka)āl", tr), f"Proclitic article defect: {token} -> {tr}"
        assert not tr.endswith("āa"), f"Ta marbuta defect: {token} -> {tr}"
        assert not tr.startswith("ā"), f"Initial bare alif defect: {token} -> {tr}"
        assert "-ā" not in tr, f"Post-article bare alif defect: {token} -> {tr}"


# --------------------------------------------------------------------------- #
# 2. Offline Arabic surface-aid resolution in lookup.py & services/vocabulary/
# --------------------------------------------------------------------------- #


def test_en_ar_starter_lessons_offline_lookup_and_preloading_coverage(tmp_path: Path) -> None:
    store = Store(tmp_path / "app.db")
    lib = Library(CORPUS_DIR, tmp_path / "user_lib", pair_id="en-ar")
    lexicons = LexiconManager(LEXICONS_DIR)
    try:
        articles = [entry.article for entry in lib.all(pair_id="en-ar")]
        assert len(articles) == 5

        layered = LayeredGlossary(EN_AR_PAIR, lexicons=lexicons)
        layered.sync_corpus(articles)

        svc = LookupService(
            store=store,
            library=lib,
            lexicons=lexicons,
            get_active_pair=lambda: EN_AR_PAIR,
            get_lookup_tutor=lambda: None,
            ensure_glossary=lambda pair=None: layered.glossary,
        )

        preload_matched = 0
        lookup_matched = 0
        focus_matched = 0

        for article in articles:
            lex_hits = article_lexicon_entries(lib, lexicons, "en-ar", article.slug)
            for key, bucket in lex_hits.items():
                preload_matched += 1
                payload = bucket[0]
                assert payload.get("reading"), f"Missing reading in preload for {key}: {payload}"
                assert payload.get("pronunciation_note"), f"Missing note in preload for {key}: {payload}"

            seen_folded: set[str] = set()
            for block in article.blocks:
                for span in block.spans:
                    if span.lang != "ar":
                        continue
                    for tok in EN_AR_PAIR.target.tokenize(span.text):
                        folded = EN_AR_PAIR.target.fold(tok)
                        if not folded or folded in seen_folded:
                            continue
                        seen_folded.add(folded)
                        res = svc.resolve_word(tok, span.text, article.slug, pair="en-ar")
                        if res.get("gloss"):
                            lookup_matched += 1
                            assert res.get("reading"), f"Missing reading in lookup for {tok}: {res}"
                            assert res.get("pronunciation_note"), f"Missing note in lookup for {tok}: {res}"

            g_hits = article_glossary_entries(lib, article.slug, EN_AR_PAIR, layered.glossary.entries)
            for fp in article.focus_pairs():
                key = f"w:{EN_AR_PAIR.target.fold(fp.es)}"
                bucket = g_hits.get(key, [])
                assert bucket, f"Missing focus glossary entry for {fp.es!r}"
                focus_matched += 1
                assert bucket[0].get("reading"), f"Missing focus reading for {fp.es!r}"
                assert bucket[0].get("pronunciation_note"), f"Missing focus note for {fp.es!r}"

        assert preload_matched >= 200
        assert lookup_matched >= 200
        assert focus_matched >= 50
    finally:
        lexicons.close()
        store.close()


def test_unvocalized_arabic_lookup_uses_lexicon_reading_and_avoids_consonant_skeletons(
    tmp_path: Path,
) -> None:
    store = Store(tmp_path / "app.db")
    lib = Library(CORPUS_DIR, tmp_path / "user_lib", pair_id="en-ar")
    lexicons = LexiconManager(LEXICONS_DIR)
    try:
        empty_glossary = Glossary(pair=EN_AR_PAIR)
        svc = LookupService(
            store=store,
            library=lib,
            lexicons=lexicons,
            get_active_pair=lambda: EN_AR_PAIR,
            get_lookup_tutor=lambda: None,
            ensure_glossary=lambda pair=None: empty_glossary,
        )

        # Unvocalized exact headword receives curated lexicon reading & pronunciation note
        exact_res = svc.resolve_word("مدينة", "مدينة", None, pair="en-ar")
        assert exact_res.get("source") == "lexicon"
        assert exact_res.get("reading") == "madīnah"
        assert exact_res.get("pronunciation_note")

        # Unvocalized proclitic/inflected form (not exact headword, no tashkeel)
        # must NOT emit a vowel-less consonant skeleton, while still returning a note
        inflected_res = svc.resolve_word("بالمدينة", "بالمدينة", None, pair="en-ar")
        assert inflected_res.get("source") == "lexicon"
        assert "reading" not in inflected_res
        assert inflected_res.get("pronunciation_note")

        # Vocalized proclitic form computes exact surface transliteration & note
        vocalized_res = svc.resolve_word("بِالْفَاكِهَة", "بِالْفَاكِهَة", None, pair="en-ar")
        assert vocalized_res.get("source") == "lexicon"
        assert vocalized_res.get("reading") == "bi-l-fākihah"
        assert vocalized_res.get("pronunciation_note")
    finally:
        lexicons.close()
        store.close()


def test_unvocalized_arabic_article_preloading_behavior(tmp_path: Path) -> None:
    ar_corpus = tmp_path / "ar_corpus"
    ar_corpus.mkdir()
    (ar_corpus / "ar-news.md").write_text(
        "### Article Identification & Preview\n\n"
        "- **Language Pair:** en-ar\n\n"
        "# Unvocalized News\n\n"
        "We visited مدينة and walked بالمدينة today.\n",
        encoding="utf-8",
    )
    lib = Library(ar_corpus, tmp_path / "ar_user", pair_id="en-ar")
    lexicons = LexiconManager(LEXICONS_DIR)
    try:
        hits = article_lexicon_entries(lib, lexicons, "en-ar", "ar-news")
        assert hits["w:مدينة"][0]["reading"] == "madīnah"
        assert hits["w:مدينة"][0]["pronunciation_note"]
        if "w:بالمدينة" in hits:
            assert "reading" not in hits["w:بالمدينة"][0]
            assert hits["w:بالمدينة"][0]["pronunciation_note"]
    finally:
        lexicons.close()


# --------------------------------------------------------------------------- #
# 3. TTS SAMPLE_SENTENCES Arabic parity
# --------------------------------------------------------------------------- #


def test_tts_sample_sentences_includes_arabic_and_all_builtin_profiles() -> None:
    assert "ar" in SAMPLE_SENTENCES
    ar_sentence = sample_sentence_for("ar")
    assert ar_sentence == SAMPLE_SENTENCES["ar"]
    assert ar_sentence != SAMPLE_SENTENCES["en"]
    assert ARABIC_LETTER_RE.search(ar_sentence)
    assert sample_sentence_for("ar-SA") == SAMPLE_SENTENCES["ar"]

    for profile in BUILTIN_PROFILES:
        assert profile.code in SAMPLE_SENTENCES, f"Missing SAMPLE_SENTENCES entry for {profile.code}"


# --------------------------------------------------------------------------- #
# 4. Arabic lexicon reading-aid derivation & QA gate
# --------------------------------------------------------------------------- #


def test_build_lexicons_derives_arabic_reading_and_qa_catches_missing(tmp_path: Path) -> None:
    build_lex = _load_tool_module("build_lexicons")
    lex_qa = _load_tool_module("lexicon_qa")

    # _resolve_reading_aids derives Latin reading from curated vocalized table and direct tashkeel
    reading_from_table, _, _, note = build_lex._resolve_reading_aids(
        "ar", "مدينة", "مدينة", "", "", "", ""
    )
    assert reading_from_table == "madīnah"
    assert note

    reading_from_vocalized, _, _, _ = build_lex._resolve_reading_aids(
        "ar", "بِالْفَاكِهَة", "فَاكِهَة", "", "", "", ""
    )
    assert reading_from_vocalized == "bi-l-fākihah"

    # All 10 compiled *-ar.db databases pass verify_arabic_reading_aids
    ar_pairs = [p for p in build_lex.DEFAULT_PAIRS if p.endswith("-ar")]
    assert len(ar_pairs) == 10
    assert build_lex.verify_arabic_reading_aids(LEXICONS_DIR, ar_pairs) == []

    # Mutating a copy to clear reading triggers verify_arabic_reading_aids error
    db_copy = tmp_path / "pivot.db"
    shutil.copy2(LEXICONS_DIR / "pivot.db", db_copy)
    with sqlite3.connect(str(db_copy)) as conn:
        conn.execute("UPDATE terms_ar SET reading = '' WHERE folded = 'مدينة'")
        conn.commit()
    errors = build_lex.verify_arabic_reading_aids(tmp_path, ["en-ar"])
    assert any("en-ar: 1 Arabic entries missing reading" in err for err in errors)

    # Confirm en-ar pair metadata is intact
    assert get_pair_or_default("en-ar").target.code == "ar"
    assert lex_qa.MIN_PIVOTED_HIT_RATES["ar"] > 0

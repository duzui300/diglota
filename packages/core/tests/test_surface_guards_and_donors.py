"""Unit and corpus-wide regression tests for surface-guarded reading aids and lexicon donors."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app import diglot
from app.api import create_app
from app.config import Settings
from app.glossary import Entry, Glossary, LayeredGlossary, is_exact_surface
from app.glossary.cache import GlossaryCache
from app.languages import deterministic_ipa, get_pair_or_default
from app.lexicon import LexiconManager
from app.library import Library
from app.runtime import App
from app.services.lookup import LookupService
from app.services.vocabulary import _collect_uncovered_article_tokens, article_lexicon_entries
from app.store import Store

ROOT = Path(__file__).resolve().parents[3]
CORPUS_DIR = ROOT / "corpus"
LEXICONS_DIR = ROOT / "lexicons"


def _make_mini_lexicon_db(path: Path, rows: list[tuple[Any, ...]]) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            """
            CREATE TABLE entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                term TEXT NOT NULL,
                folded TEXT NOT NULL,
                lemma TEXT,
                lemma_folded TEXT,
                stem TEXT,
                pos TEXT,
                gloss TEXT NOT NULL,
                freq_rank INTEGER DEFAULT 100,
                reading TEXT,
                hanja TEXT,
                ipa TEXT,
                pronunciation_note TEXT
            )
            """
        )
        conn.executemany(
            """
            INSERT INTO entries (
                term, folded, lemma, lemma_folded, stem, pos, gloss, freq_rank,
                reading, hanja, ipa, pronunciation_note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.commit()
    finally:
        conn.close()


def test_is_exact_surface_handles_case_punctuation_apostrophes_and_diacritics() -> None:
    assert is_exact_surface("Abre", "abre") is True
    assert is_exact_surface("l’esprit", "l'esprit") is True
    assert is_exact_surface("「食べる」", "食べる") is True
    assert is_exact_surface("abre", "abrir") is False
    assert is_exact_surface("l'esprit", "esprit") is False
    assert is_exact_surface("esta", "está") is False
    assert is_exact_surface("Sätze", "Satz") is False
    assert is_exact_surface("食べた", "食べ物") is False
    assert is_exact_surface("시간이", "시간") is False
    assert is_exact_surface("", "abre") is False
    assert is_exact_surface(None, "abre") is False


def test_article_lexicon_entries_zero_lemma_ipa_leaks_across_18_latin_starter_articles(
    tmp_path: Path,
) -> None:
    lexicons = LexiconManager(LEXICONS_DIR)
    try:
        total_articles = 0
        non_exact_checked = 0
        for pair_id in ("en-es", "en-fr", "en-de"):
            pair = get_pair_or_default(pair_id)
            lib = Library(CORPUS_DIR, tmp_path / f"lib-{pair_id}", pair_id=pair_id)
            entries = lib.all(pair_id=pair_id)
            total_articles += len(entries)
            for lib_entry in entries:
                article = lib_entry.article
                _tokens, folded_to_token = _collect_uncovered_article_tokens(
                    article,
                    target=pair.target,
                    target_code=getattr(article, "target_lang", pair.target.code),
                )
                lex_map = article_lexicon_entries(lib, lexicons, pair_id, article.slug)
                for key, bucket in lex_map.items():
                    payload = bucket[0]
                    surface = folded_to_token.get(key[2:]) if key.startswith("w:") else None
                    if surface and not is_exact_surface(surface, payload["term"]):
                        non_exact_checked += 1
                        assert "pronunciation_note" not in payload, (
                            f"{pair_id}/{article.slug}: {surface!r} leaked note from {payload['term']!r}"
                        )
                        assert "reading" not in payload
                        assert "hanja" not in payload
                        expected_ipa = deterministic_ipa(surface, pair.target.code)
                        assert payload.get("ipa") == expected_ipa, (
                            f"{pair_id}/{article.slug}: {surface!r} got {payload.get('ipa')!r} "
                            f"instead of {expected_ipa!r} (entry {payload['term']!r})"
                        )
        assert total_articles >= 18
        assert non_exact_checked > 100
    finally:
        lexicons.close()


def test_article_lexicon_entries_strips_mismatched_cjk_reading_and_hanja(tmp_path: Path) -> None:
    ja_db = tmp_path / "en-ja.db"
    _make_mini_lexicon_db(
        ja_db,
        [
            ("食べ物", "食べ物", "食べ物", "食べ物", "食べ", "noun", "food", 1, "たべもの", None, None, None),
            ("食べる", "食べる", "食べる", "食べる", "食べ", "verb", "to eat", 2, "たべる", None, None, None),
        ],
    )
    ko_db = tmp_path / "en-ko.db"
    _make_mini_lexicon_db(
        ko_db,
        [
            ("시간", "시간", "시간", "시간", "시간", "noun", "time", 1, None, "時間", None, None),
        ],
    )
    lexicons = LexiconManager(tmp_path)
    try:
        ja_corpus = tmp_path / "ja_corpus"
        ja_corpus.mkdir()
        (ja_corpus / "ja-sample.md").write_text(
            "### Article Identification & Preview\n\n- **Language Pair:** en-ja\n\n"
            "# Sample\n\nWe saw 食べた and 食べる today.\n",
            encoding="utf-8",
        )
        ja_lib = Library(ja_corpus, tmp_path / "ja_user", pair_id="en-ja")
        ja_hits = article_lexicon_entries(ja_lib, lexicons, "en-ja", "ja-sample")
        if "w:食べた" in ja_hits:
            assert "reading" not in ja_hits["w:食べた"][0]
        assert ja_hits["w:食べる"][0]["reading"] == "たべる"

        ko_corpus = tmp_path / "ko_corpus"
        ko_corpus.mkdir()
        (ko_corpus / "ko-sample.md").write_text(
            "### Article Identification & Preview\n\n- **Language Pair:** en-ko\n\n"
            "# Sample\n\nWe saw 시간이 and 시간 today.\n",
            encoding="utf-8",
        )
        ko_lib = Library(ko_corpus, tmp_path / "ko_user", pair_id="en-ko")
        ko_hits = article_lexicon_entries(ko_lib, lexicons, "en-ko", "ko-sample")
        if "w:시간이" in ko_hits:
            assert "hanja" not in ko_hits["w:시간이"][0]
        assert ko_hits["w:시간"][0]["hanja"] == "時間"
    finally:
        lexicons.close()


def test_lookup_service_strips_non_exact_lexicon_aids_and_computes_surface_ipa(
    tmp_path: Path,
) -> None:
    store = Store(tmp_path / "app.db")
    lib = Library(CORPUS_DIR, tmp_path / "user_lib", pair_id="en-es")
    lexicons = LexiconManager(LEXICONS_DIR)
    try:
        empty_glossaries: dict[str, Glossary] = {}

        def _empty_glossary(pair: Any = None) -> Glossary:
            p = pair or get_pair_or_default("en-es")
            return empty_glossaries.setdefault(p.id, Glossary(pair=p))

        svc = LookupService(
            store=store,
            library=lib,
            lexicons=lexicons,
            get_active_pair=lambda: get_pair_or_default("en-es"),
            get_lookup_tutor=lambda: None,
            ensure_glossary=_empty_glossary,
        )

        # Stem/proclitic/inflected Latin hits must get surface-accurate IPA and no lemma note.
        cases = [
            ("en-es", "abre", "/ˈabɾe/"),
            ("en-fr", "chercheurs", "/ʃɛʁʃœʁ/"),
            ("en-fr", "l'esprit", "/lɛspʁi/"),
            ("en-de", "kann", "/kan/"),
            ("en-de", "Sätze", "/ˈzɛtsə/"),
        ]
        for pair_id, word, expected_ipa in cases:
            res = svc.resolve_word(word, word, None, pair=pair_id)
            assert res.get("source") == "lexicon", (pair_id, word, res)
            assert res.get("ipa") == expected_ipa, (pair_id, word, res)
            assert "pronunciation_note" not in res, (pair_id, word, res)

        # CJK stem hits must not leak mismatched lemma reading/hanja.
        ja_res = svc.resolve_word("食べた", "食べた", None, pair="en-ja")
        if ja_res.get("source") == "lexicon" and not is_exact_surface("食べた", ja_res.get("display") or ja_res.get("lemma")):
            assert "reading" not in ja_res
        ko_res = svc.resolve_word("시간이", "시간이", None, pair="en-ko")
        if ko_res.get("source") == "lexicon":
            assert "hanja" not in ko_res
    finally:
        lexicons.close()
        store.close()


def test_lookup_service_exact_glossary_hit_enriches_from_lexicon_donor(tmp_path: Path) -> None:
    store = Store(tmp_path / "app.db")
    lib = Library(CORPUS_DIR, tmp_path / "user_lib", pair_id="ja-ko")
    lexicons = LexiconManager(LEXICONS_DIR)
    try:
        ja_ko = get_pair_or_default("ja-ko")
        en_fr = get_pair_or_default("en-fr")
        glossaries: dict[str, Glossary] = {
            "ja-ko": Glossary(pair=ja_ko),
            "en-fr": Glossary(pair=en_fr),
        }
        # Populate unenriched glossary entries lacking hanja / pronunciation_note.
        glossaries["ja-ko"]._add(Entry(term="약속", gloss="約束", source="vocabulary box"), pair=ja_ko)
        glossaries["ja-ko"]._add(
            Entry(term="인지 부하", gloss="認知負荷", source="vocabulary box"), pair=ja_ko
        )
        glossaries["en-fr"]._add(Entry(term="silence", gloss="silence", source="article"), pair=en_fr)

        svc = LookupService(
            store=store,
            library=lib,
            lexicons=lexicons,
            get_active_pair=lambda: ja_ko,
            get_lookup_tutor=lambda: None,
            ensure_glossary=lambda pair=None: glossaries[(pair or ja_ko).id],
        )

        # Exact-match ja-ko glossary hit inherits missing hanja from ja-ko.db.
        ko_hit = svc.resolve_word("약속", "약속", None, pair="ja-ko")
        assert ko_hit["source"] == "vocabulary box"
        assert ko_hit["hanja"] == "約束"

        # Multi-word glossary hit must NOT inherit partial stem hanja from 인지.
        phrase_hit = svc.resolve_word("인지 부하", "인지 부하", None, pair="ja-ko")
        assert phrase_hit["source"] == "vocabulary box"
        assert "hanja" not in phrase_hit

        # Non-exact glossary hit must strip hanja rather than wrapping particle.
        particle_hit = svc.resolve_word("약속이", "약속이", None, pair="ja-ko")
        if particle_hit.get("source") == "vocabulary box":
            assert "hanja" not in particle_hit

        # Exact-match en-fr glossary hit inherits missing pronunciation_note from en-fr.db.
        fr_hit = svc.resolve_word("silence", "silence", None, pair="en-fr")
        assert fr_hit["source"] == "article"
        assert fr_hit.get("pronunciation_note")
    finally:
        lexicons.close()
        store.close()


def test_layered_glossary_and_api_glossary_restore_lexicon_donors_and_respect_rank(
    tmp_path: Path,
) -> None:
    lexicons = LexiconManager(LEXICONS_DIR)
    try:
        # 1. en-fr starter corpus restores missing pronunciation_notes via LayeredGlossary + LexiconManager.
        en_fr = get_pair_or_default("en-fr")
        fr_lib = Library(CORPUS_DIR, tmp_path / "fr_user", pair_id="en-fr")
        fr_articles = [e.article for e in fr_lib.all(pair_id="en-fr")]
        fr_plain = LayeredGlossary(en_fr)
        fr_plain.sync_corpus(fr_articles)
        fr_enriched = LayeredGlossary(en_fr, lexicons=lexicons)
        fr_enriched.sync_corpus(fr_articles)

        restored_notes = 0
        for key, bucket in fr_enriched.glossary.entries.items():
            if not key.startswith("w:"):
                continue
            plain_bucket = fr_plain.glossary.entries.get(key, [])
            for enriched_entry, plain_entry in zip(bucket, plain_bucket, strict=False):
                if not plain_entry.pronunciation_note and enriched_entry.pronunciation_note:
                    restored_notes += 1
        assert restored_notes >= 40
        silence_hit = fr_enriched.glossary.lookup("silence")
        assert silence_hit is not None
        assert silence_hit.pronunciation_note

        # Higher-ranked deck override wins over lexicon donor; deleting deck reverts to lexicon donor.
        custom_word = {
            "id": 99,
            "term": "silence",
            "lemma": "silence",
            "gloss": "quiet",
            "pronunciation_note": "custom learner note",
        }
        fr_enriched.apply_deck_deltas([{"op": "upsert", "word_id": 99, "word": custom_word}])
        overridden = fr_enriched.glossary.lookup("silence")
        assert overridden is not None
        assert overridden.pronunciation_note == "custom learner note"

        fr_enriched.apply_deck_deltas([{"op": "delete", "word_id": 99}])
        reverted = fr_enriched.glossary.lookup("silence")
        assert reverted is not None
        assert reverted.pronunciation_note == silence_hit.pronunciation_note

        # 2. ja-ko starter corpus restores exact-match vocabulary-box hanja via App + /api/glossary.
        settings = Settings(
            corpus_dir=CORPUS_DIR,
            data_dir=tmp_path / "jako_data",
            active_pair="ja-ko",
            lexicons_dir=LEXICONS_DIR,
        )
        application = App(settings)
        try:
            client = TestClient(create_app(application))
            resp = client.get("/api/glossary")
            assert resp.status_code == 200
            entries = resp.json()["entries"]
            for term, expected_hanja in (("약속", "約束"), ("기억", "記憶"), ("조절", "調節")):
                bucket = entries.get(f"w:{term}")
                assert bucket, f"Missing glossary bucket for {term}"
                assert bucket[0].get("hanja") == expected_hanja, (term, bucket[0])
            # Non-exact multi-word vocab-box items must not receive wrong single-word stem hanja.
            for phrase in ("인지 부하", "종단 조사"):
                bucket = entries.get(f"w:{phrase}")
                assert bucket
                assert "hanja" not in bucket[0], (phrase, bucket[0])
        finally:
            application.jobs.stop()
            application.lexicons.close()
            application.store.close()
    finally:
        lexicons.close()


def test_layered_glossary_collision_wave_for_accent_distinct_homographs(tmp_path: Path) -> None:
    es_db = tmp_path / "en-es.db"
    _make_mini_lexicon_db(
        es_db,
        [
            ("esta", "esta", "este", "este", "est", "det", "this (f.)", 1, None, None, "/ˈesta/", "No accent: stress on first syllable"),
            ("está", "esta", "estar", "estar", "est", "verb", "is", 2, None, None, "/esˈta/", "Acute accent: stress on final syllable"),
        ],
    )
    lexicons = LexiconManager(tmp_path)
    try:
        es_pair = get_pair_or_default("en-es")
        md = (
            "# Homographs\n\n"
            "### POST-READING ANCHORS\n\n"
            "**Recycled Vocabulary Box**\n\n"
            "- **esta** (*this*)\n"
            "- **está** (*is*)\n"
        )
        article = diglot.parse_article(md, fallback_slug="homographs", pair=es_pair)
        assert article is not None
        layered = LayeredGlossary(es_pair, lexicons=lexicons)
        layered.sync_corpus([article])
        esta_hit = layered.glossary.lookup("esta")
        esta_accent_hit = layered.glossary.lookup("está")
        assert esta_hit is not None
        assert esta_accent_hit is not None
        assert esta_hit.pronunciation_note == "No accent: stress on first syllable"
        assert esta_accent_hit.pronunciation_note == "Acute accent: stress on final syllable"
    finally:
        lexicons.close()


def test_glossary_cache_forwards_lexicons_to_layered_glossary(tmp_path: Path) -> None:
    store = Store(tmp_path / "cache.db")
    lib = Library(CORPUS_DIR, tmp_path / "cache_user", pair_id="en-fr")
    lexicons = LexiconManager(LEXICONS_DIR)
    try:
        en_fr = get_pair_or_default("en-fr")
        cache = GlossaryCache(
            store=store,
            library=lib,
            lexicons=lexicons,
            get_active_pair=lambda: en_fr,
        )
        glossary = cache.ensure(en_fr)
        hit = glossary.lookup("silence")
        assert hit is not None
        assert hit.pronunciation_note
    finally:
        lexicons.close()
        store.close()


def test_is_exact_surface_handles_arabic_and_cjk_trailing_punctuation() -> None:
    for punct in ("؟", "؛", "،"):
        assert is_exact_surface(f"كتاب{punct}", "كتاب") is True
        assert is_exact_surface(f"مدينة{punct}", "مدينة") is True
    for punct in ("！", "？", "、", "，"):
        assert is_exact_surface(f"時間{punct}", "時間") is True
        assert is_exact_surface(f"食べる{punct}", "食べる") is True


def test_surface_punctuation_single_source_of_truth_and_reexports() -> None:
    from app import glossary as glossary_pkg
    from app import surface_aids
    from app.glossary import models as glossary_models
    from app.lexicon import morphology as lex_morphology

    # No duplicate characters (including parentheses) in SURFACE_PUNCT_STRIP
    assert len(surface_aids.SURFACE_PUNCT_STRIP) == len(set(surface_aids.SURFACE_PUNCT_STRIP))
    for ch in ("؟", "؛", "،", "！", "？", "、", "，"):
        assert ch in surface_aids.SURFACE_PUNCT_STRIP

    # Backward-compatible re-exports from app.glossary and app.glossary.models
    for sym in (
        "SURFACE_AID_FIELDS",
        "strip_surface_punctuation",
        "normalize_surface_term",
        "is_exact_surface",
    ):
        assert getattr(glossary_models, sym) is getattr(surface_aids, sym)
        assert getattr(glossary_pkg, sym) is getattr(surface_aids, sym)

    # Lexicon cleaner shares the exact same Arabic & CJK punctuation stripping
    assert lex_morphology._clean_term("كتاب؟") == "كتاب"
    assert lex_morphology._clean_term("時間！") == "時間"
    assert lex_morphology._clean_term("時間、") == "時間"
    assert not hasattr(lex_morphology, "_PUNCT_STRIP")

    # No drifted punctuation literals or private _lexicon_enriched access in services/lookup.py
    lookup_src = (ROOT / "packages" / "core" / "app" / "services" / "lookup.py").read_text(encoding="utf-8")
    assert '"_lexicon_enriched"' not in lookup_src
    assert "._lexicon_enriched" not in lookup_src
    assert "glossary.is_lexicon_enriched" in lookup_src
    assert 'term.strip(" \\t\\r\\n' not in lookup_src


def test_lookup_service_preserves_aids_for_arabic_and_cjk_trailing_punctuation(tmp_path: Path) -> None:
    store = Store(tmp_path / "punct.db")
    lib = Library(CORPUS_DIR, tmp_path / "punct_lib", pair_id="en-ar")
    lexicons = LexiconManager(LEXICONS_DIR)
    try:
        empty_glossaries: dict[str, Glossary] = {}

        def _empty_glossary(pair: Any = None) -> Glossary:
            p = pair or get_pair_or_default("en-ar")
            return empty_glossaries.setdefault(p.id, Glossary(pair=p))

        svc = LookupService(
            store=store,
            library=lib,
            lexicons=lexicons,
            get_active_pair=lambda: get_pair_or_default("en-ar"),
            get_lookup_tutor=lambda: None,
            ensure_glossary=_empty_glossary,
        )

        # Arabic with trailing Arabic question mark retains exact-surface curated reading
        ar_res = svc.resolve_word("مدينة؟", "مدينة؟", None, pair="en-ar")
        assert ar_res.get("source") == "lexicon"
        assert ar_res.get("reading") == "madīnah"
        assert ar_res.get("pronunciation_note")

        # Japanese with trailing CJK exclamation mark retains exact-surface furigana reading
        ja_res = svc.resolve_word("時間！", "時間！", None, pair="en-ja")
        assert ja_res.get("source") == "lexicon"
        assert ja_res.get("reading")
    finally:
        lexicons.close()
        store.close()


def test_glossary_is_lexicon_enriched_public_property(tmp_path: Path) -> None:
    en_fr = get_pair_or_default("en-fr")
    plain = Glossary(pair=en_fr)
    assert plain.is_lexicon_enriched is False

    lexicons = LexiconManager(LEXICONS_DIR)
    try:
        layered_plain = LayeredGlossary(en_fr)
        assert layered_plain.glossary.is_lexicon_enriched is False

        layered_enriched = LayeredGlossary(en_fr, lexicons=lexicons)
        assert layered_enriched.glossary.is_lexicon_enriched is True

        target = Glossary(pair=en_fr)
        assert target.is_lexicon_enriched is False
        target.replace_from(layered_enriched.glossary)
        assert target.is_lexicon_enriched is True
    finally:
        lexicons.close()


def test_apply_surface_aids_and_tutor_arabic_tashkeel_and_include_ipa_guards() -> None:
    from app.surface_aids import apply_surface_aids, strip_surface_aids
    from app.tutor import Tutor

    # strip_surface_aids removes all four aid fields while preserving gloss/term
    payload: dict[str, Any] = {
        "term": "abre",
        "gloss": "opens",
        "reading": "r",
        "hanja": "h",
        "ipa": "/x/",
        "pronunciation_note": "n",
    }
    strip_surface_aids(payload)
    assert payload == {"term": "abre", "gloss": "opens"}

    # include_ipa=False suppresses IPA backfill (used by article_base_lexicon_entries)
    no_ipa: dict[str, Any] = {"term": "casa", "gloss": "house"}
    apply_surface_aids(no_ipa, term="casa", target_code="es", exact_surface=True, include_ipa=False)
    assert "ipa" not in no_ipa

    # Tutor.gloss_word guards unvocalized Arabic against consonant-skeleton transliteration
    class _StubClient:
        is_local = False

        def __init__(self, data: dict[str, Any]) -> None:
            self._data = data

        def complete_json(self, prompt: str, *, system: str = "", **_kwargs: Any) -> tuple[dict[str, Any], None]:
            return dict(self._data), None

    en_ar = get_pair_or_default("en-ar")

    # 1. Unvocalized surface + unvocalized display -> no reading guessed, but pronunciation_note backfilled
    unvoc = Tutor(
        _StubClient({"display": "مدينة", "lemma": "مدينة", "gloss": "city", "reading": ""}),  # type: ignore[arg-type]
        pair=en_ar,
    ).gloss_word(word="مدينة", sentence="مدينة جميلة", article_title="")
    assert not unvoc.get("reading")
    assert unvoc.get("pronunciation_note")

    # 2. Unvocalized surface + exact-surface vocalized display -> transliterates vocalized display
    voc_display = Tutor(
        _StubClient({"display": "مَدِينَة", "lemma": "مَدِينَة", "gloss": "city", "reading": ""}),  # type: ignore[arg-type]
        pair=en_ar,
    ).gloss_word(word="مدينة؟", sentence="مدينة؟", article_title="")
    assert voc_display.get("reading") == "madīnah"
    assert voc_display.get("pronunciation_note")

    # 3. Unvocalized inflected surface + mismatched vocalized lemma display -> no leaked lemma reading
    mismatched_display = Tutor(
        _StubClient({"display": "مَدِينَة", "lemma": "مَدِينَة", "gloss": "city", "reading": ""}),  # type: ignore[arg-type]
        pair=en_ar,
    ).gloss_word(word="بالمدينة", sentence="بالمدينة", article_title="")
    assert not mismatched_display.get("reading")
    assert mismatched_display.get("pronunciation_note")


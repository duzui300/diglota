"""Tests for bundled read-only SQLite offline lexicons, priority layering,
article-scoped preloading, missing-DB fallback, and tools/build_lexicons.py.
"""

from __future__ import annotations

import gzip
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[3]
CORE = ROOT / "packages" / "core"
TOOLS = ROOT / "tools"
for path in (CORE, TOOLS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import build_lexicons  # noqa: E402

from app import diglot  # noqa: E402
from app.api import create_app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.languages import BUILTIN_PAIRS, EN_ES_PAIR, EN_FR_PAIR, EN_PROFILE, KO_PROFILE, build_pair  # noqa: E402
from app.lexicon import LexiconManager, PairLexicon  # noqa: E402
from app.runtime import App  # noqa: E402
from app.tutor import cache_key  # noqa: E402


def _make_mini_lexicon(db_path: Path, pair, rows: list[tuple[str, str, str, str, int]]) -> Path:
    build_lexicons.compile_lexicon_db(pair, rows, db_path, source_label="test")
    return db_path


def test_pair_lexicon_opens_read_only_and_supports_folded_lemma_and_stem(tmp_path):
    db_path = _make_mini_lexicon(
        tmp_path / "en-es.db",
        EN_ES_PAIR,
        [
            ("plaza", "plaza", "noun", "square, plaza", 1),
            ("madera", "madera", "noun", "wood", 2),
            ("profundizar", "profundizar", "verb", "to deepen", 3),
        ],
    )

    lex = PairLexicon(db_path)
    try:
        # Exact folded match
        hit = lex.lookup("Plaza", pair=EN_ES_PAIR)
        assert hit is not None
        assert hit.gloss == "square, plaza"
        assert hit.source == "lexicon"
        assert hit.lemma == "plaza"
        assert hit.pos == "noun"

        # Inflected stem match
        inflected = lex.lookup("profundizando", pair=EN_ES_PAIR)
        assert inflected is not None
        assert inflected.gloss == "to deepen"

        # Derivation must NOT falsely match via shared stem
        assert lex.lookup("profundamente", pair=EN_ES_PAIR) is None

        # Verify read-only SQLite connection rejects writes
        with pytest.raises(sqlite3.OperationalError):
            lex._conn.execute("DELETE FROM entries")
    finally:
        lex.close()


def test_lexicon_manager_override_precedence_and_missing_or_corrupt_db(tmp_path):
    bundled = tmp_path / "bundled"
    override = tmp_path / "override"
    bundled.mkdir()
    override.mkdir()

    _make_mini_lexicon(
        bundled / "en-es.db",
        EN_ES_PAIR,
        [("plaza", "plaza", "noun", "bundled square", 1)],
    )

    mgr = LexiconManager(bundled, override)
    try:
        assert mgr.lookup("plaza", pair=EN_ES_PAIR).gloss == "bundled square"

        # User override takes precedence over bundled DB
        _make_mini_lexicon(
            override / "en-es.db",
            EN_ES_PAIR,
            [("plaza", "plaza", "noun", "custom user square", 1)],
        )
        assert mgr.lookup("plaza", pair=EN_ES_PAIR).gloss == "custom user square"

        # Missing pair DB gracefully returns None / {}
        assert mgr.lookup("lecture", pair=EN_FR_PAIR) is None
        assert mgr.lookup_many(["lecture", "mémoire"], pair=EN_FR_PAIR) == {}

        # Corrupt DB file degrades gracefully without raising
        (bundled / "en-fr.db").write_text("not a sqlite file", encoding="utf-8")
        assert mgr.lookup("lecture", pair=EN_FR_PAIR) is None
    finally:
        mgr.close()


def test_resolve_word_priority_order_and_offline_bundled_hits(tmp_path, monkeypatch):
    for var in (
        "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL",
        "LOOKUP_LLM_BASE_URL", "LOOKUP_LLM_API_KEY", "LOOKUP_LLM_MODEL",
    ):
        monkeypatch.delenv(var, raising=False)

    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    lex_dir = tmp_path / "lexicons"
    corpus_dir.mkdir()
    data_dir.mkdir()
    lex_dir.mkdir()

    lesson = """### Article Identification & Preview

- **Article Title:** Plaza Lesson
- **Language Pair:** en-es

# Plaza Lesson

Caminamos por la **plaza** (*town square*) con una mesa de madera vieja.
"""
    (corpus_dir / "plaza-lesson.md").write_text(lesson, encoding="utf-8")
    _make_mini_lexicon(
        lex_dir / "en-es.db",
        EN_ES_PAIR,
        [
            ("plaza", "plaza", "noun", "lexicon plaza", 1),
            ("madera", "madera", "noun", "wood", 2),
            ("mesa", "mesa", "noun", "table", 3),
        ],
    )

    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir, lexicons_dir=lex_dir)
    application = App(settings)
    try:
        assert application.tutor is None

        # 1. Active lesson focus entry wins over lexicon
        from_lesson = application.resolve_word("plaza", "", "plaza-lesson")
        assert from_lesson["gloss"] == "town square"
        assert from_lesson["source"] == "focus"

        # 2. Uncovered lesson word hits bundled lexicon offline
        from_lex = application.resolve_word("madera", "", "plaza-lesson")
        assert from_lex["gloss"] == "wood"
        assert from_lex["source"] == "lexicon"
        assert from_lex["instant"] is True
        assert from_lex["model"] is False

        # 3. Saved deck word wins over lexicon
        application.store.add_word(term="mesa", lemma="mesa", gloss="my study desk", language_pair="en-es")
        from_deck = application.resolve_word("mesa", "", "plaza-lesson")
        assert from_deck["gloss"] == "my study desk"
        assert from_deck["source"] == "your deck"

        # 4. Cached AI lookup wins over both lexicon and glossary
        application.store.cache_put(
            cache_key("gloss", "madera", pair=EN_ES_PAIR),
            {"gloss": "timber (AI)", "lemma": "madera", "pos": "noun"},
        )
        from_cache = application.resolve_word("madera", "", "plaza-lesson")
        assert from_cache["gloss"] == "timber (AI)"
        assert from_cache["instant"] is True

        # 5. Lexicon beats cached stem fallback
        application.store.cache_put(
            cache_key("gloss", "stem", EN_ES_PAIR.target.stem("mesa"), pair=EN_ES_PAIR),
            {"gloss": "stem fallback", "lemma": "mesa"},
        )
        # Clear deck word for mesa so lexicon is tested against cached stem
        for row in application.store.list_words(language_pair="en-es"):
            application.store.delete_word(row["id"])
        lex_over_stem = application.resolve_word("mesa", "", "plaza-lesson")
        assert lex_over_stem["gloss"] == "table"
        assert lex_over_stem["source"] == "lexicon"

        # 6. Completely unknown word still reports offline error cleanly
        missing = application.resolve_word("hipopótamo", "", "plaza-lesson")
        assert "not configured" in missing["error"]
    finally:
        application.lexicons.close()
        application.jobs.stop()
        application.store.close()


def test_zero_lesson_pair_with_lexicon_and_missing_lexicon_fallback(tmp_path, monkeypatch):
    for var in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)

    corpus_dir = tmp_path / "empty_corpus"
    data_dir = tmp_path / "data"
    lex_dir = tmp_path / "lexicons"
    corpus_dir.mkdir()
    data_dir.mkdir()
    lex_dir.mkdir()

    en_ko = build_pair(EN_PROFILE, KO_PROFILE)
    _make_mini_lexicon(
        lex_dir / "en-ko.db",
        en_ko,
        [("시장", "시장", "noun", "market", 1)],
    )

    mgr = LexiconManager(lex_dir)
    try:
        hit = mgr.lookup("시장에서", pair=en_ko)
        assert hit is not None
        assert hit.gloss == "market"
        assert hit.source == "lexicon"
    finally:
        mgr.close()

    # Pair with 0 lessons and NO lexicon DB degrades cleanly
    settings = Settings(
        corpus_dir=corpus_dir,
        data_dir=data_dir,
        lexicons_dir=tmp_path / "no_lexicons",
        active_pair="en-fr",
    )
    application = App(settings)
    try:
        res = application.resolve_word("lecture", "", None)
        assert "not configured" in res["error"]
    finally:
        application.lexicons.close()
        application.jobs.stop()
        application.store.close()


def test_article_scoped_glossary_preload_endpoints(tmp_path, monkeypatch):
    for var in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)

    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    lex_dir = tmp_path / "lexicons"
    corpus_dir.mkdir()
    data_dir.mkdir()
    lex_dir.mkdir()

    lesson = """### Article Identification & Preview

- **Article Title:** French Reading
- **Language Pair:** en-fr

# French Reading

La **mémoire** (*the memory*) travaille pendant la lecture tranquille.
"""
    (corpus_dir / "french-reading.md").write_text(lesson, encoding="utf-8")
    _make_mini_lexicon(
        lex_dir / "en-fr.db",
        EN_FR_PAIR,
        [
            ("mémoire", "mémoire", "noun", "lexicon memory", 1),
            ("lecture", "lecture", "noun", "reading", 2),
            ("tranquille", "tranquille", "adj", "quiet, calm", 3),
            ("montagne", "montagne", "noun", "mountain (not in article)", 4),
        ],
    )

    settings = Settings(
        corpus_dir=corpus_dir,
        data_dir=data_dir,
        lexicons_dir=lex_dir,
        active_pair="en-fr",
    )
    application = App(settings)
    fastapi_app = create_app(application)
    try:
        with TestClient(fastapi_app, headers={"X-Diglota-Request": "1"}) as client:
            # Base /api/glossary stays compact: no full lexicon dump
            base = client.get("/api/glossary").json()
            assert "w:memoire" in base["entries"]
            assert base["entries"]["w:memoire"][0]["source"] == "focus"
            assert "w:lecture" not in base["entries"]
            assert "w:montagne" not in base["entries"]

            # Article-scoped /api/glossary?slug=... includes uncovered article words only
            scoped = client.get("/api/glossary", params={"slug": "french-reading"}).json()
            assert scoped["entries"]["w:memoire"][0]["source"] == "focus"
            assert scoped["entries"]["w:lecture"][0]["gloss"] == "reading"
            assert scoped["entries"]["w:lecture"][0]["source"] == "lexicon"
            assert scoped["entries"]["w:tranquille"][0]["gloss"] == "quiet, calm"
            assert "w:montagne" not in scoped["entries"]

            # Dedicated /api/glossary/article/{slug} returns only uncovered lexicon entries
            art_only = client.get("/api/glossary/article/french-reading").json()
            assert art_only["slug"] == "french-reading"
            assert "w:lecture" in art_only["entries"]
            assert "w:tranquille" in art_only["entries"]
            assert "w:memoire" not in art_only["entries"]
            assert "w:montagne" not in art_only["entries"]
    finally:
        application.lexicons.close()
        application.jobs.stop()
        application.store.close()


def test_build_lexicons_supports_tsv_freedict_kaikki_and_max_entries(tmp_path):
    # 1. TSV input with max_entries cap
    tsv = tmp_path / "dict.tsv"
    tsv.write_text(
        "term\tgloss\tlemma\tpos\tfreq_rank\n"
        "plaza\tsquare\tplaza\tnoun\t1\n"
        "madera\twood\tmadera\tnoun\t2\n"
        "puente\tbridge\tpuente\tnoun\t3\n",
        encoding="utf-8",
    )
    tsv_db, count = build_lexicons.build_pair_lexicon(
        "en-es", tmp_path / "out_tsv", input_path=tsv, include_seed=False, max_entries=2
    )
    assert count == 2
    lex = PairLexicon(tsv_db)
    try:
        assert lex.lookup("plaza", pair=EN_ES_PAIR).gloss == "square"
        assert lex.lookup("madera", pair=EN_ES_PAIR).gloss == "wood"
        assert lex.lookup("puente", pair=EN_ES_PAIR) is None
    finally:
        lex.close()

    # 2. FreeDict TEI XML input
    tei = tmp_path / "fra-eng.tei"
    tei.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <text><body>
    <entry>
      <form><orth>lecture</orth></form>
      <gramGrp><pos>n</pos></gramGrp>
      <sense><cit type="trans"><quote>reading</quote></cit></sense>
    </entry>
  </body></text>
</TEI>
""",
        encoding="utf-8",
    )
    tei_db, tei_count = build_lexicons.build_pair_lexicon(
        "en-fr", tmp_path / "out_tei", input_path=tei, fmt="freedict", include_seed=False
    )
    assert tei_count == 1
    lex2 = PairLexicon(tei_db)
    try:
        hit = lex2.lookup("lecture", pair=EN_FR_PAIR)
        assert hit is not None and hit.gloss == "reading" and hit.pos == "noun"
    finally:
        lex2.close()

    # 3. Kaikki JSONL.gz input
    kaikki = tmp_path / "es.jsonl.gz"
    with gzip.open(kaikki, "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"word": "cerro", "pos": "noun", "senses": [{"glosses": ["hill"]}]}) + "\n")
    kaikki_db, k_count = build_lexicons.build_pair_lexicon(
        "en-es", tmp_path / "out_kaikki", input_path=kaikki, include_seed=False
    )
    assert k_count == 1
    lex3 = PairLexicon(kaikki_db)
    try:
        hit = lex3.lookup("cerro", pair=EN_ES_PAIR)
        assert hit is not None and hit.gloss == "hill" and hit.pos == "noun"
    finally:
        lex3.close()


def test_bundled_lexicons_resolve_audit_words_and_achieve_high_corpus_coverage():
    lexicons_dir = ROOT / "lexicons"
    corpus_dir = ROOT / "corpus"
    mgr = LexiconManager(lexicons_dir)
    try:
        # Acceptance criteria spot-checks
        assert mgr.lookup("plaza", pair=EN_ES_PAIR) is not None
        assert mgr.lookup("madera", pair=EN_ES_PAIR) is not None
        assert mgr.lookup("lecture", pair=EN_FR_PAIR) is not None
        assert mgr.lookup("mémoire", pair=EN_FR_PAIR) is not None
        from app.languages import EN_DE_PAIR

        assert mgr.lookup("Hauses", pair=EN_DE_PAIR) is not None
        assert mgr.lookup("gross", pair=EN_DE_PAIR) is not None
        assert mgr.lookup("heiss", pair=EN_DE_PAIR) is not None
        assert mgr.lookup("kleine", pair=EN_DE_PAIR) is not None

        # Verify >=85% standalone offline LexiconManager hit rate across built-in starter lessons
        articles_by_pair: dict[str, list] = {p.id: [] for p in BUILTIN_PAIRS}
        for md_path in sorted(corpus_dir.glob("*.md")):
            for art in diglot.parse_file(md_path):
                articles_by_pair.setdefault(art.language_pair, []).append(art)

        for pair in BUILTIN_PAIRS:
            arts = articles_by_pair[pair.id]
            unique_words: dict[str, str] = {}
            for art in arts:
                for blk in art.blocks:
                    for span in blk.spans:
                        if span.lang == pair.target.code:
                            for tok in pair.target.tokenize(span.text):
                                folded = pair.target.fold(tok)
                                if len(folded) < pair.target.min_word_length or folded in pair.combined_stopwords:
                                    continue
                                unique_words.setdefault(folded, tok)
            hits = sum(
                1
                for tok in unique_words.values()
                if mgr.lookup(tok, pair=pair) is not None
            )
            rate = hits / max(1, len(unique_words))
            assert rate >= 0.85, f"{pair.id} standalone lexicon hit rate {rate:.1%} below 85%"
    finally:
        mgr.close()


def test_all_110_compiled_lexicons_open_with_entries() -> None:
    from app.languages import BUILTIN_PROFILES, get_pair

    lexicons_dir = ROOT / "lexicons"
    mgr = LexiconManager(lexicons_dir)
    try:
        expected_pairs = [
            f"{b.code}-{t.code}"
            for b in BUILTIN_PROFILES
            for t in BUILTIN_PROFILES
            if b.code != t.code
        ]
        assert len(expected_pairs) == 110
        pivot_path = lexicons_dir / "pivot.db"
        assert pivot_path.is_file(), f"missing unified pivot lexicon {pivot_path}"
        total_bytes = pivot_path.stat().st_size
        with sqlite3.connect(str(pivot_path)) as conn:
            for profile in BUILTIN_PROFILES:
                count = conn.execute(f"SELECT COUNT(*) FROM terms_{profile.code}").fetchone()[0]
                assert count >= 500, f"pivot.db terms_{profile.code} has only {count} entries (expected >= 500)"
        for pid in expected_pairs:
            lex = mgr.get(pid)
            assert lex is not None, f"{pid} lexicon unavailable"
        assert total_bytes < 25 * 1024 * 1024, f"lexicons size {total_bytes} exceeds 25 MB"

        # Spot-check curated, reverse, and English-pivot lookups across all 11 languages
        assert mgr.lookup("時間", pair=get_pair("en-ja")) is not None
        assert mgr.lookup("시간", pair=get_pair("en-ko")) is not None
        assert mgr.lookup("Brot", pair=get_pair("en-de")) is not None
        assert mgr.lookup("时间", pair=get_pair("en-zh")) is not None
        assert mgr.lookup("pane", pair=get_pair("en-it")) is not None
        assert mgr.lookup("pão", pair=get_pair("en-pt")) is not None
        assert mgr.lookup("хлеб", pair=get_pair("en-ru")) is not None
        assert mgr.lookup("خُبْز", pair=get_pair("en-ar")) is not None
        assert mgr.lookup("wood", pair=get_pair("es-en")) is not None
        assert mgr.lookup("water", pair=get_pair("ja-en")) is not None
        assert mgr.lookup("bread", pair=get_pair("ru-en")) is not None
        assert mgr.lookup("bread", pair=get_pair("ar-en")) is not None
        assert mgr.lookup("temps", pair=get_pair("es-fr")) is not None
        assert mgr.lookup("時間", pair=get_pair("de-ja")) is not None
        assert mgr.lookup("хлеб", pair=get_pair("ar-ru")) is not None
        assert mgr.lookup("خبز", pair=get_pair("ru-ar")) is not None

        # Strict POS pivot regression checks (no cross-POS homonym bleed)
        herbst = mgr.lookup("Herbst", pair=get_pair("fr-de"))
        assert herbst is not None and herbst.pos == "noun"
        assert "automne" in herbst.gloss and "tomber" not in herbst.gloss

        arbeit = mgr.lookup("Arbeit", pair=get_pair("fr-de"))
        assert arbeit is not None and arbeit.pos == "noun"
        assert "travail" in arbeit.gloss and "travailler" not in arbeit.gloss

        unico = mgr.lookup("único", pair=get_pair("fr-es"))
        assert unico is not None and unico.pos == "adj"
        assert "unique" in unico.gloss and "uniquement" not in unico.gloss
    finally:
        mgr.close()


def test_lexicon_v2_reading_aids_and_v1_backward_compatibility(tmp_path: Path) -> None:
    from app.languages import EN_JA_PAIR, EN_ZH_PAIR, get_pair

    # 1. Legacy schema v1 DB (without reading, hanja, ipa, pronunciation_note columns)
    v1_db = tmp_path / "legacy-v1.db"
    conn = sqlite3.connect(str(v1_db))
    conn.executescript(
        """
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO meta (key, value) VALUES ('pair', 'en-es'), ('schema_version', '1');
        CREATE TABLE entries (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            term        TEXT NOT NULL,
            folded      TEXT NOT NULL,
            lemma       TEXT NOT NULL,
            stem        TEXT NOT NULL,
            pos         TEXT NOT NULL DEFAULT '',
            gloss       TEXT NOT NULL,
            freq_rank   INTEGER NOT NULL DEFAULT 100000
        );
        INSERT INTO entries (term, folded, lemma, stem, pos, gloss, freq_rank)
        VALUES ('plaza', 'plaza', 'plaza', 'plaz', 'noun', 'square', 1);
        """
    )
    conn.commit()
    conn.close()

    legacy_lex = PairLexicon(v1_db)
    try:
        hit = legacy_lex.lookup("plaza", pair=EN_ES_PAIR)
        assert hit is not None
        assert hit.gloss == "square"
        assert hit.reading is None
        assert hit.hanja is None
        assert hit.ipa is None
        assert hit.pronunciation_note is None
    finally:
        legacy_lex.close()

    # 2. Bundled pivot lexicon is schema v3 and exposes populated reading aids
    lexicons_dir = ROOT / "lexicons"
    pivot_path = lexicons_dir / "pivot.db"
    assert pivot_path.is_file()
    with sqlite3.connect(str(pivot_path)) as c:
        ver = c.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        assert ver is not None and ver[0] == "3", f"{pivot_path.name} expected schema_version=3, got {ver}"

    mgr = LexiconManager(lexicons_dir)
    try:
        es_hit = mgr.lookup("plaza", pair=EN_ES_PAIR)
        assert es_hit is not None and es_hit.ipa == "/ˈplasa/"

        fr_hit = mgr.lookup("mémoire", pair=EN_FR_PAIR)
        assert fr_hit is not None and fr_hit.ipa is not None and fr_hit.ipa.startswith("/")

        ja_hit = mgr.lookup("時間", pair=EN_JA_PAIR)
        assert ja_hit is not None and ja_hit.reading == "じかん"

        ko_hit = mgr.lookup("시간", pair=get_pair("en-ko"))
        assert ko_hit is not None and ko_hit.hanja == "時間"

        zh_hit = mgr.lookup("时间", pair=EN_ZH_PAIR)
        assert zh_hit is not None and zh_hit.reading == "shíjiān"
    finally:
        mgr.close()


def test_exact_surface_preference_beats_accent_folded_homographs_single_and_batch(
    tmp_path: Path,
) -> None:
    from app.languages import BUILTIN_PROFILES, get_pair

    # 1. Synthetic DB: accent-folded fallback still works when exact surface is absent
    db_path = _make_mini_lexicon(
        tmp_path / "en-fr.db",
        EN_FR_PAIR,
        [
            ("là", "là", "adv", "there", 1),
            ("la", "le", "det", "the (fem.)", 50),
            ("été", "été", "noun", "summer", 10),
        ],
    )
    lex = PairLexicon(db_path)
    try:
        hit_la = lex.lookup("la", pair=EN_FR_PAIR)
        assert hit_la is not None and hit_la.term == "la" and hit_la.pos == "det"
        hit_cap = lex.lookup("La", pair=EN_FR_PAIR)
        assert hit_cap is not None and hit_cap.term == "la" and hit_cap.pos == "det"
        hit_grave = lex.lookup("là", pair=EN_FR_PAIR)
        assert hit_grave is not None and hit_grave.term == "là" and hit_grave.pos == "adv"
        # Unaccented fallback when only accented form exists
        hit_ete = lex.lookup("ete", pair=EN_FR_PAIR)
        assert hit_ete is not None and hit_ete.term == "été"

        # Batch lookup_many preserves exact surface preference
        batch_la = lex.lookup_many(["la"], pair=EN_FR_PAIR)
        assert batch_la["w:la"].term == "la" and batch_la["w:la"].pos == "det"
        batch_grave = lex.lookup_many(["là"], pair=EN_FR_PAIR)
        assert batch_grave["w:la"].term == "là" and batch_grave["w:la"].pos == "adv"
    finally:
        lex.close()

    # 2. All 6 *-fr.db and 6 *-es.db bundled databases resolve homographs accurately
    compiled_codes = {"en", "es", "fr", "ja", "ko", "de", "zh"}
    mgr = LexiconManager(ROOT / "lexicons")
    try:
        for base in BUILTIN_PROFILES:
            if base.code not in compiled_codes:
                continue
            if base.code != "fr":
                pair = get_pair(f"{base.code}-fr")
                la = mgr.lookup("la", pair=pair)
                grave = mgr.lookup("là", pair=pair)
                assert la is not None and la.term == "la" and la.pos == "det", pair.id
                assert grave is not None and grave.term == "là" and grave.pos == "adv", pair.id
                batch_la = mgr.lookup_many(["la"], pair=pair)
                batch_grave = mgr.lookup_many(["là"], pair=pair)
                assert batch_la["w:la"].term == "la" and batch_la["w:la"].pos == "det", pair.id
                assert batch_grave["w:la"].term == "là" and batch_grave["w:la"].pos == "adv", pair.id

            if base.code != "es":
                pair = get_pair(f"{base.code}-es")
                te = mgr.lookup("te", pair=pair)
                tea = mgr.lookup("té", pair=pair)
                bajo = mgr.lookup("bajo", pair=pair)
                assert te is not None and te.term == "te" and te.pos == "pron", pair.id
                assert tea is not None and tea.term == "té" and tea.pos == "noun", pair.id
                assert bajo is not None and bajo.term == "bajo" and bajo.pos == "adj", pair.id
                batch_te = mgr.lookup_many(["te"], pair=pair)
                batch_tea = mgr.lookup_many(["té"], pair=pair)
                batch_bajo = mgr.lookup_many(["bajo"], pair=pair)
                assert batch_te["w:te"].term == "te" and batch_te["w:te"].pos == "pron", pair.id
                assert batch_tea["w:te"].term == "té" and batch_tea["w:te"].pos == "noun", pair.id
                assert batch_bajo["w:bajo"].term == "bajo" and batch_bajo["w:bajo"].pos == "adj", pair.id

        # en-es also distinguishes bajó (verb) from bajo (adj)
        bajo_verb = mgr.lookup("bajó", pair=EN_ES_PAIR)
        assert bajo_verb is not None and bajo_verb.term == "bajó" and bajo_verb.pos == "verb"
        batch_bajo_verb = mgr.lookup_many(["bajó"], pair=EN_ES_PAIR)
        assert batch_bajo_verb["w:bajo"].term == "bajó" and batch_bajo_verb["w:bajo"].pos == "verb"
    finally:
        mgr.close()


def test_regular_plurals_and_morphological_stem_ranking_single_and_batch() -> None:
    mgr = LexiconManager(ROOT / "lexicons")
    try:
        es_cases = {
            "libros": "libro",
            "manos": "mano",
            "suelos": "suelo",
            "veranos": "verano",
            "puertos": "puerto",
            "hermanas": "hermana",
            "hombros": "hombro",
            "sueños": "sueño",
            "miedos": "miedo",
            "luces": "luz",
            "voces": "voz",
            "finales": "final",
            "hospitales": "hospital",
            "trabajadores": "trabajador",
            "informaciones": "información",
            "sales": "sal",
        }
        for plural, expected in es_cases.items():
            hit = mgr.lookup(plural, pair=EN_ES_PAIR)
            assert hit is not None and hit.term == expected, f"es {plural} -> {hit}"

        es_batch = mgr.lookup_many(list(es_cases.keys()), pair=EN_ES_PAIR)
        for plural, expected in es_cases.items():
            key = f"w:{EN_ES_PAIR.target.fold(plural)}"
            assert key in es_batch and es_batch[key].term == expected, f"es batch {plural}"

        fr_cases = {
            "ports": "port",
            "mères": "mère",
            "verres": "verre",
            "étés": "été",
            "fins": "fin",
            "entrées": "entrée",
            "marchés": "marché",
            "boulangeries": "boulangerie",
            "cartes": "carte",
            "animaux": "animal",
            "eaux": "eau",
            "lieux": "lieu",
            "livres": "livre",
            "maisons": "maison",
        }
        for plural, expected in fr_cases.items():
            hit = mgr.lookup(plural, pair=EN_FR_PAIR)
            assert hit is not None and hit.term == expected, f"fr {plural} -> {hit}"

        fr_batch = mgr.lookup_many(list(fr_cases.keys()), pair=EN_FR_PAIR)
        for plural, expected in fr_cases.items():
            key = f"w:{EN_FR_PAIR.target.fold(plural)}"
            assert key in fr_batch and fr_batch[key].term == expected, f"fr batch {plural}"
    finally:
        mgr.close()


def test_bidirectional_is_inflection_german_case_and_false_positive_stem_rejection() -> None:
    from app.languages import DE_PROFILE, EN_DE_PAIR, ES_PROFILE, FR_PROFILE

    # Bidirectional derivational suffix rejection
    assert ES_PROFILE.is_inflection("libros", "librería") is False
    assert ES_PROFILE.is_inflection("librería", "libros") is False
    assert ES_PROFILE.is_inflection("hospitales", "hospitalidad") is False
    assert ES_PROFILE.is_inflection("hospitalidad", "hospital") is False
    assert FR_PROFILE.is_inflection("profondeur", "profond") is False
    # Regular inflections of derived headwords and irregular participles stay valid
    assert ES_PROFILE.is_inflection("librerías", "librería") is True
    assert ES_PROFILE.is_inflection("universidades", "universidad") is True
    assert ES_PROFILE.is_inflection("sencillas", "sencillo") is True
    assert ES_PROFILE.is_inflection("escritas", "escribir") is True
    assert FR_PROFILE.is_inflection("sûre", "sûr") is True

    # German case compatibility: lowercase verb forms must not match capitalized nouns
    assert DE_PROFILE.is_inflection("bildet", "Bild") is False
    assert DE_PROFILE.is_inflection("vertraute", "Vertrauen") is False
    assert DE_PROFILE.is_inflection("Hauses", "Haus") is True
    assert DE_PROFILE.is_inflection("Guten", "gut") is True

    # Rejected false-positive stems in bundled lexicons (single and batch)
    mgr = LexiconManager(ROOT / "lexicons")
    try:
        assert mgr.lookup("sala", pair=EN_ES_PAIR) is None
        assert mgr.lookup("distingue", pair=EN_ES_PAIR) is None
        assert mgr.lookup("bildet", pair=EN_DE_PAIR) is None
        assert mgr.lookup_many(["sala", "distingue"], pair=EN_ES_PAIR) == {}
        assert mgr.lookup_many(["bildet"], pair=EN_DE_PAIR) == {}
    finally:
        mgr.close()


def test_irregular_short_stems_exempt_while_heuristic_short_stems_rejected(tmp_path) -> None:
    from app.languages import get_pair

    ru_en = get_pair("ru-en")
    db_path = _make_mini_lexicon(
        tmp_path / "ru-en.db",
        ru_en,
        [
            ("be", "be", "verb", "быть", 1),
            ("do", "do", "verb", "делать", 2),
            ("go", "go", "verb", "идти", 3),
            ("zax", "zax", "noun", "dummy", 4),
        ],
    )
    # Point the unrelated headword's stem column to a 2-letter non-irregular stem
    # so we verify _batch_query_stems still enforces min_stem_length for non-irregulars.
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("UPDATE entries SET stem = 'za' WHERE folded = 'zax'")
        conn.commit()

    mgr = LexiconManager(tmp_path)
    try:
        expected = {
            "is": "be",
            "are": "be",
            "was": "be",
            "were": "be",
            "does": "do",
            "did": "do",
            "went": "go",
            "gone": "go",
        }
        for form, headword in expected.items():
            hit = mgr.lookup(form, pair=ru_en)
            assert hit is not None and hit.term == headword, f"{form!r} expected {headword!r}, got {hit}"

        # Unrelated 2-letter non-irregular stem must still be rejected by min_stem_length=3.
        assert mgr.lookup("za", pair=ru_en) is None
    finally:
        mgr.close()

    # Verify Italian ('av') and Portuguese ('ir') 2-letter irregular stems in bundled DBs.
    bundled_mgr = LexiconManager(ROOT / "lexicons")
    try:
        en_it = get_pair("en-it")
        for form in ("hai", "avevo", "avuto", "ebbi"):
            hit = bundled_mgr.lookup(form, pair=en_it)
            assert hit is not None and hit.gloss.strip(), f"en-it {form!r} failed to resolve"

        en_pt = get_pair("en-pt")
        for form in ("vou", "vamos", "vão", "ia", "iam"):
            hit = bundled_mgr.lookup(form, pair=en_pt)
            assert hit is not None and hit.term == "ir", f"en-pt {form!r} expected 'ir', got {hit}"
    finally:
        bundled_mgr.close()


def test_all_reverse_english_lexicons_resolve_25_core_function_words() -> None:
    import segment_qa

    from app.languages import get_pair

    core_words = segment_qa.CORE_EN_FUNCTION_WORDS
    assert len(core_words) == 25

    reverse_en_pairs = (
        "ar-en",
        "de-en",
        "es-en",
        "fr-en",
        "it-en",
        "ja-en",
        "ko-en",
        "pt-en",
        "ru-en",
        "zh-en",
    )
    mgr = LexiconManager(ROOT / "lexicons")
    try:
        for pair_id in reverse_en_pairs:
            pair = get_pair(pair_id)
            missing = [
                word
                for word in core_words
                if (hit := mgr.lookup(word, pair=pair)) is None or not (hit.gloss or "").strip()
            ]
            assert not missing, f"{pair_id} missing core English function words: {missing}"
    finally:
        mgr.close()


def test_derived_suffix_families_accept_inflections_and_reject_derivations_across_languages() -> None:
    from app.languages import (
        AR_PROFILE,
        DE_PROFILE,
        EN_PROFILE,
        ES_PROFILE,
        FR_PROFILE,
        IT_PROFILE,
        PT_PROFILE,
        RU_PROFILE,
        LanguageProfile,
    )

    accepted_cases = [
        # Arabic sound plurals, duals, and nisba inflections
        (AR_PROFILE, "المعلمون", "معلم"),
        (AR_PROFILE, "معلمين", "معلم"),
        (AR_PROFILE, "الكلمات", "كلمة"),
        (AR_PROFILE, "طالبان", "طالب"),
        (AR_PROFILE, "حريات", "حرية"),
        (AR_PROFILE, "عربيون", "عربية"),
        # Russian case, gender, and number inflections of derived words
        (RU_PROFILE, "совреме́нная", "современный"),
        (RU_PROFILE, "современного", "современный"),
        (RU_PROFILE, "современные", "современный"),
        (RU_PROFILE, "значе́нием", "значение"),
        (RU_PROFILE, "значений", "значение"),
        (RU_PROFILE, "развитие", "развитием"),
        (RU_PROFILE, "скоростью", "скорость"),
        (RU_PROFILE, "электрические", "электрический"),
        (RU_PROFILE, "учителя", "учитель"),
        (RU_PROFILE, "обществами", "общество"),
        # Portuguese plurals and gender inflections
        (PT_PROFILE, "informações", "informação"),
        (PT_PROFILE, "decisões", "decisão"),
        (PT_PROFILE, "movimentos", "movimento"),
        (PT_PROFILE, "possíveis", "possível"),
        (PT_PROFILE, "prováveis", "provável"),
        (PT_PROFILE, "perigosas", "perigoso"),
        (PT_PROFILE, "trabalhadoras", "trabalhador"),
        # Spanish plurals and gender inflections
        (ES_PROFILE, "movimientos", "movimiento"),
        (ES_PROFILE, "posibles", "posible"),
        (ES_PROFILE, "amables", "amable"),
        (ES_PROFILE, "hermosas", "hermoso"),
        (ES_PROFILE, "trabajadoras", "trabajador"),
        (ES_PROFILE, "informaciones", "información"),
        # Italian plurals and gender inflections (including overlapping -menti/-enti, -ista/-ta, -etta/-ta)
        (IT_PROFILE, "possibili", "possibile"),
        (IT_PROFILE, "informazioni", "informazione"),
        (IT_PROFILE, "appartamenti", "appartamento"),
        (IT_PROFILE, "artisti", "artista"),
        (IT_PROFILE, "casette", "casetta"),
        (IT_PROFILE, "scrittrice", "scrittore"),
        (IT_PROFILE, "pericolose", "pericoloso"),
        # French feminines and plurals (including shared -euse across -eur/-eux and -teur/-trice)
        (FR_PROFILE, "chanteuse", "chanteur"),
        (FR_PROFILE, "chanteuses", "chanteur"),
        (FR_PROFILE, "heureuse", "heureux"),
        (FR_PROFILE, "actrice", "acteur"),
        (FR_PROFILE, "informations", "information"),
        (FR_PROFILE, "possibles", "possible"),
        # German and English migrated declarative families
        (DE_PROFILE, "Wohnungen", "Wohnung"),
        (DE_PROFILE, "freundlichen", "freundlich"),
        (DE_PROFILE, "Universitäten", "Universität"),
        (DE_PROFILE, "Organismen", "Organismus"),
        (EN_PROFILE, "universities", "university"),
        (EN_PROFILE, "information", "informations"),
        (EN_PROFILE, "organized", "organize"),
    ]
    for profile, form, term in accepted_cases:
        assert profile.is_inflection(form, term) is True, f"{profile.code}: expected True for ({form!r}, {term!r})"
        assert profile.is_inflection(term, form) is True, f"{profile.code}: expected symmetric True for ({term!r}, {form!r})"

    rejected_cases = [
        # Arabic genuine nisba derivation
        (AR_PROFILE, "حرية", "حر"),
        (AR_PROFILE, "إنسانية", "إنسان"),
        # Russian genuine derivations
        (RU_PROFILE, "учитель", "учить"),
        (RU_PROFILE, "скорость", "скорый"),
        (RU_PROFILE, "движение", "двигать"),
        (RU_PROFILE, "современный", "современность"),
        # Portuguese, Spanish, Italian, French, German, English derivations
        (PT_PROFILE, "livraria", "livros"),
        (PT_PROFILE, "rapidamente", "rápido"),
        (ES_PROFILE, "librería", "libros"),
        (ES_PROFILE, "hospitalidad", "hospitales"),
        (IT_PROFILE, "libreria", "libri"),
        (IT_PROFILE, "velocemente", "veloce"),
        (FR_PROFILE, "profondeur", "profond"),
        (FR_PROFILE, "lentement", "lent"),
        (DE_PROFILE, "Freundlichkeit", "freundlich"),
        (DE_PROFILE, "Wohnung", "wohnen"),
        (EN_PROFILE, "happiness", "happy"),
        (EN_PROFILE, "movement", "move"),
    ]
    for profile, form, term in rejected_cases:
        assert profile.is_inflection(form, term) is False, f"{profile.code}: expected False for ({form!r}, {term!r})"
        assert profile.is_inflection(term, form) is False, f"{profile.code}: expected symmetric False for ({term!r}, {form!r})"

    # Backward compatibility: to_dict()["derived_suffixes"] stays a flat list[str]
    for profile in (AR_PROFILE, RU_PROFILE, PT_PROFILE, ES_PROFILE, IT_PROFILE, FR_PROFILE, DE_PROFILE, EN_PROFILE):
        exported = profile.to_dict()["derived_suffixes"]
        assert isinstance(exported, list) and exported and all(isinstance(item, str) for item in exported), profile.code
        assert profile.derived_suffix_families, profile.code

    # Custom profiles passing flat derived_suffixes continue to work
    custom = LanguageProfile(code="xx", name="Test", native_name="Test", derived_suffixes=("ness",))
    assert custom.derived_suffix_families == (("ness",),)
    assert custom.is_inflection("kindness", "kind") is False
    assert custom.is_inflection("kindness", "kindness") is True


def test_bundled_lexicon_lookup_accepts_arabic_russian_and_italian_inflections() -> None:
    from app.languages import get_pair

    mgr = LexiconManager(ROOT / "lexicons")
    try:
        cases = [
            ("en-ar", "المعلمون", "معلم"),
            ("en-ar", "الكلمات", "كلمة"),
            ("en-ru", "совреме́нная", "современный"),
            ("en-ru", "значе́нием", "значение"),
            ("en-it", "possibili", "possibile"),
        ]
        for pair_id, form, expected_term in cases:
            pair = get_pair(pair_id)
            hit = mgr.lookup(form, pair=pair)
            assert hit is not None and pair.target.fold(hit.term) == pair.target.fold(expected_term), (
                f"{pair_id} {form!r} -> {hit}"
            )
    finally:
        mgr.close()


def test_lookup_exact_many_parity_and_no_fallback_stages(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from app.glossary.models import normalize_surface_term
    from app.languages import get_pair

    test_pairs = ("en-es", "en-ko", "en-ja", "en-zh", "en-ar", "en-ru")
    lex_dir = ROOT / "lexicons"
    mgr = LexiconManager(lex_dir)
    try:
        for pair_id in test_pairs:
            pair = get_pair(pair_id)
            reader = mgr.get(pair_id)
            assert reader is not None
            with sqlite3.connect(str(lex_dir / "pivot.db")) as conn:
                sample_terms = [
                    r[0]
                    for r in conn.execute(
                        f"SELECT DISTINCT term FROM terms_{pair.target.code} LIMIT 40"
                    ).fetchall()
                ]
            queries = [*sample_terms, "zzznonexistent1", "zzznonexistent2"]
            query_surfaces = {normalize_surface_term(t) for t in queries}

            full_hits = reader.lookup_many(queries, pair=pair)
            expected_exact = {
                normalize_surface_term(entry.term): entry
                for entry in full_hits.values()
                if normalize_surface_term(entry.term) in query_surfaces
            }

            # Ensure fallback stages and lemma_folded are never invoked by lookup_exact_many.
            def _forbid(*_args, **_kwargs):
                raise AssertionError("fallback stage must not be called by lookup_exact_many")

            orig_batch_col = reader._batch_query_column

            def _only_folded(column: str, remaining, hits, _orig=orig_batch_col):
                assert column == "folded", f"unexpected column {column!r} in lookup_exact_many"
                return _orig(column, remaining, hits)

            with monkeypatch.context() as mp:
                mp.setattr(reader, "_batch_query_column", _only_folded)
                mp.setattr(reader, "_batch_query_proclitics", _forbid)
                mp.setattr(reader, "_batch_query_singulars", _forbid)
                mp.setattr(reader, "_batch_query_stems", _forbid)
                exact_hits = mgr.lookup_exact_many(queries, pair=pair)

            actual_exact = {
                normalize_surface_term(entry.term): entry
                for entry in exact_hits.values()
                if normalize_surface_term(entry.term) in query_surfaces
            }
            assert actual_exact == expected_exact, f"exact-surface mismatch for {pair_id}"
            assert reader.lookup_exact_many([], pair=pair) == {}

        # Missing DB and SQLite error handling in LexiconManager.lookup_exact_many
        empty_mgr = LexiconManager(tmp_path)
        try:
            assert empty_mgr.lookup_exact_many(["plaza"], pair=EN_ES_PAIR) == {}
        finally:
            empty_mgr.close()

        es_reader = mgr.get("en-es")
        assert es_reader is not None

        def _raise_sqlite(*_args, **_kwargs):
            raise sqlite3.OperationalError("simulated read error")

        monkeypatch.setattr(es_reader, "lookup_exact_many", _raise_sqlite)
        assert mgr.lookup_exact_many(["plaza"], pair=EN_ES_PAIR) == {}
    finally:
        mgr.close()







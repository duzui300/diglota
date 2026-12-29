"""Tests for Wave 3B-1: Capability-driven script reading aids (furigana, hanja, IPA)."""

from __future__ import annotations

import csv
import io
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from app import diglot, glossary, ingest, server, transfer, tutor
from app.config import Settings
from app.languages import ReadingAid, get_pair, get_profile
from app.storage.schema import SCHEMA_VERSION
from app.store import Store

# --------------------------------------------------------------------------- #
# 1. Capability-driven ReadingAid schema on LanguageProfile & LanguagePair
# --------------------------------------------------------------------------- #


def test_reading_aids_profiles_and_pairs() -> None:
    ja = get_profile("ja")
    ko = get_profile("ko")
    es = get_profile("es")
    fr = get_profile("fr")
    en = get_profile("en")

    assert any(a.id == "furigana" and a.kind == "ruby" and a.default_mode == "adaptive" for a in ja.reading_aids)
    assert any(
        a.id == "hanja"
        and a.kind == "ruby"
        and a.default_mode == "off"
        and a.modes == ("adaptive", "all", "off")
        for a in ko.reading_aids
    )
    assert any(a.id == "ipa" and a.kind == "phonetic" and a.default_mode == "off" for a in es.reading_aids)
    assert any(a.id == "ipa" and a.kind == "phonetic" and a.default_mode == "off" for a in fr.reading_aids)
    assert any(a.id == "ipa" and a.kind == "phonetic" and a.default_mode == "off" for a in en.reading_aids)

    # Pair-level active_reading_aids()
    en_ja = get_pair("en-ja")
    assert [a["id"] for a in en_ja.to_dict()["reading_aids"]] == ["furigana"]

    en_ko = get_pair("en-ko")
    assert [a["id"] for a in en_ko.to_dict()["reading_aids"]] == ["romanization", "hanja"]

    ja_ko = get_pair("ja-ko")
    ja_ko_aids = ja_ko.to_dict()["reading_aids"]
    assert [(a["id"], a["lang"], a["role"]) for a in ja_ko_aids] == [
        ("furigana", "ja", "base"),
        ("romanization", "ko", "target"),
        ("hanja", "ko", "target"),
    ]

    en_es = get_pair("en-es")
    assert [a["id"] for a in en_es.to_dict()["reading_aids"]] == ["ipa"]

    en_fr = get_pair("en-fr")
    assert [a["id"] for a in en_fr.to_dict()["reading_aids"]] == ["ipa"]

    es_en = get_pair("es-en")
    assert [a["id"] for a in es_en.to_dict()["reading_aids"]] == ["ipa"]
    assert isinstance(ja.reading_aids[0], ReadingAid)


# --------------------------------------------------------------------------- #
# 2. Pre-segmentation {base|aid} parsing & diglot/1 round-trip
# --------------------------------------------------------------------------- #


def test_parse_ruby_annotations_japanese_and_bold_focus() -> None:
    md = (
        "---\n"
        "title: Morning Market\n"
        "language_pair: en-ja\n"
        "---\n\n"
        "We walked through the **{商店街|しょうてんがい}** (*shopping street*) "
        "and bought {新鮮|しんせん}な fruit.\n"
    )
    article = diglot.parse_article(md, fallback_slug="morning-market", pair=get_pair("en-ja"))
    para = next(b for b in article.blocks if b.kind == "p")

    # No raw {|} delimiters should leak into rendered span text.
    joined = "".join(s.text for s in para.spans)
    assert "{" not in joined and "}" not in joined and "|" not in joined
    assert "商店街" in joined
    assert "新鮮" in joined

    annotated_spans = [s for s in para.spans if s.annotations]
    assert len(annotated_spans) >= 2

    focus_span = next(s for s in annotated_spans if "商店街" in s.text)
    assert focus_span.bold is True
    assert focus_span.target is True
    assert focus_span.gloss == "shopping street"
    ann = focus_span.annotations[0]
    assert focus_span.text[ann["start"]:ann["end"]] == "商店街"
    assert ann["aid"] == "しょうてんがい"

    # focus_pairs exposes reading
    focus = article.focus_pairs()
    assert len(focus) == 1
    assert focus[0].es == "商店街"
    assert focus[0].en == "shopping street"
    assert focus[0].reading == "しょうてんがい"


def test_parse_ruby_annotations_korean_and_malformed_degrades() -> None:
    md = (
        "---\n"
        "title: Economy Note\n"
        "language_pair: en-ko\n"
        "---\n\n"
        "Modern {경제|經濟} (*economy*) policy and malformed {단어|} or {|漢} stay safe.\n"
    )
    article = diglot.parse_article(md, fallback_slug="economy", pair=get_pair("en-ko"))
    para = next(b for b in article.blocks if b.kind == "p")
    joined = "".join(s.text for s in para.spans)
    assert "경제" in joined
    assert "단어" in joined
    assert "{" not in joined and "}" not in joined

    ko_span = next(s for s in para.spans if s.annotations)
    ann = ko_span.annotations[0]
    assert ko_span.text[ann["start"]:ann["end"]] == "경제"
    assert ann["aid"] == "經濟"


def test_transfer_roundtrip_preserves_annotations() -> None:
    md = (
        "---\n"
        "title: Roundtrip Test\n"
        "language_pair: en-ja\n"
        "---\n\n"
        "The **{図書館|としょかん}** (*library*) opens at {午前|ごぜん} nine.\n"
    )
    article = diglot.parse_article(md, fallback_slug="rt-test", pair=get_pair("en-ja"))
    exported = transfer.lesson_markdown(article)
    assert "{図書館|としょかん}" in exported
    assert "{午前|ごぜん}" in exported

    reimported = diglot.parse_article(exported, fallback_slug="rt-test", pair=get_pair("en-ja"))
    para = next(b for b in reimported.blocks if b.kind == "p")
    aids = [ann["aid"] for span in para.spans for ann in (span.annotations or ())]
    assert "としょかん" in aids
    assert "ごぜん" in aids


# --------------------------------------------------------------------------- #
# 3. SQLite v5 -> v6 migration & vocabulary/glossary persistence
# --------------------------------------------------------------------------- #


def test_schema_v5_to_v6_migration_preserves_words_and_cards(tmp_path: Path) -> None:
    db_path = tmp_path / "v5.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE words (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            lemma         TEXT NOT NULL,
            term          TEXT NOT NULL,
            gloss         TEXT,
            pos           TEXT,
            note          TEXT,
            article_slug  TEXT,
            context       TEXT,
            created_at    TEXT NOT NULL,
            language_pair TEXT NOT NULL DEFAULT 'en-es',
            UNIQUE (language_pair, lemma)
        );
        CREATE TABLE cards (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            word_id       INTEGER NOT NULL REFERENCES words(id) ON DELETE CASCADE,
            kind          TEXT NOT NULL DEFAULT 'recall',
            stability     REAL NOT NULL DEFAULT 0.0,
            difficulty    REAL NOT NULL DEFAULT 0.0,
            state         TEXT NOT NULL DEFAULT 'new',
            interval_days REAL NOT NULL DEFAULT 0.0,
            reps          INTEGER NOT NULL DEFAULT 0,
            lapses        INTEGER NOT NULL DEFAULT 0,
            last_review   TEXT,
            due_at        TEXT NOT NULL,
            UNIQUE (word_id, kind)
        );
        INSERT INTO words (lemma, term, gloss, created_at, language_pair)
        VALUES ('casa', 'casa', 'house', '2026-01-01T00:00:00Z', 'en-es');
        INSERT INTO cards (word_id, kind, stability, difficulty, state, interval_days, reps, lapses, due_at)
        VALUES (1, 'recall', 4.5, 5.0, 'review', 7.0, 3, 0, '2026-01-08T00:00:00Z');
        PRAGMA user_version = 5;
    """)
    conn.commit()
    conn.close()

    store = Store(db_path)
    try:
        assert store.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 6
        cols = {row[1] for row in store.conn.execute("PRAGMA table_info(words)")}
        assert {"reading", "hanja", "ipa", "pronunciation_note"}.issubset(cols)

        words = store.list_words(language_pair="en-es")
        assert len(words) == 1
        assert words[0]["term"] == "casa"
        assert words[0]["reps"] == 3
        assert words[0]["reading"] is None
        assert words[0]["ipa"] is None

        # Now save a word with reading aids
        saved = store.add_word(
            term="商店街",
            lemma="商店街",
            gloss="shopping street",
            reading="しょうてんがい",
            ipa="/ɕoːteŋɡai/",
            pronunciation_note="Long initial o sound",
            language_pair="en-ja",
        )
        assert saved["reading"] == "しょうてんがい"
        assert saved["ipa"] == "/ɕoːteŋɡai/"
        assert saved["pronunciation_note"] == "Long initial o sound"

        cards = store.due_cards(language_pair="en-ja")
        assert len(cards) == 1
        assert cards[0]["reading"] == "しょうてんがい"
        assert cards[0]["ipa"] == "/ɕoːteŋɡai/"
        assert cards[0]["pronunciation_note"] == "Long initial o sound"

        # Glossary absorbs reading aids from deck rows
        g = glossary.build_glossary(get_pair("en-ja"), [], store.list_words(language_pair="en-ja"))
        entry = g.lookup("商店街")
        assert entry is not None
        assert entry.reading == "しょうてんがい"
        assert entry.ipa == "/ɕoːteŋɡai/"
        assert entry.pronunciation_note == "Long initial o sound"
    finally:
        store.close()


# --------------------------------------------------------------------------- #
# 4. API save, review, words, and CSV export with formula sanitization
# --------------------------------------------------------------------------- #


def test_api_save_review_and_csv_export_with_reading_aids(tmp_path: Path) -> None:
    app_state = server.App(Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data"))
    fastapi_app = server.create_app(app_state)
    client = TestClient(fastapi_app)

    try:
        res = client.post(
            "/api/word/save",
            json={
                "term": "oiseau",
                "lemma": "oiseau",
                "gloss": "bird",
                "pos": "noun",
                "ipa": "/wa.zo/",
                "pronunciation_note": "=Silent final -x in plural; 'oi' is /wa/",
                "reading": "+wa-zo",
                "hanja": "@bird",
                "context": "Un bel oiseau chante.",
            },
        )
        assert res.status_code == 200
        word = res.json()["word"]
        assert word["ipa"] == "/wa.zo/"
        assert word["pronunciation_note"].startswith("=Silent")

        review_res = client.get("/api/review")
        assert review_res.status_code == 200
        cards = review_res.json()["cards"]
        assert len(cards) == 1
        assert cards[0]["ipa"] == "/wa.zo/"
        assert cards[0]["pronunciation_note"].startswith("=Silent")

        csv_res = client.get("/api/export.csv")
        assert csv_res.status_code == 200
        rows = list(csv.reader(io.StringIO(csv_res.text)))
        header = rows[0]
        assert header[0:4] == ["Spanish", "English", "Part of speech", "Context"]
        assert header[8:12] == ["IPA", "Pronunciation note", "Reading", "Hanja"]

        data_row = rows[1]
        assert data_row[0] == "oiseau"
        assert data_row[1] == "bird"
        assert data_row[8] == "/wa.zo/"
        assert data_row[9].startswith("'=Silent")
        assert data_row[10] == "'+wa-zo"
        assert data_row[11] == "'@bird"
    finally:
        app_state.store.close()


# --------------------------------------------------------------------------- #
# 5. Prompt versions and capability-driven weave/gloss prompt guidance
# --------------------------------------------------------------------------- #


def test_prompts_reflect_pair_reading_aids() -> None:
    assert tutor.PROMPT_VERSION["gloss"] >= 2
    assert tutor.PROMPT_VERSION["weave"] >= 5

    ja_prompt = ingest._weave_prompt(
        chunk="Sample text.", focus=[], target=0.3, level=ingest.level_for("B1"), pair=get_pair("en-ja")
    )
    assert "{kanji|kana}" in ja_prompt and "{商店街|しょうてんがい}" in ja_prompt

    ko_prompt = ingest._weave_prompt(
        chunk="Sample text.", focus=[], target=0.3, level=ingest.level_for("B1"), pair=get_pair("en-ko")
    )
    assert "{경제|經濟}" in ko_prompt

    es_prompt = ingest._weave_prompt(
        chunk="Sample text.", focus=[], target=0.3, level=ingest.level_for("B1"), pair=get_pair("en-es")
    )
    assert "{漢字|かんじ}" not in es_prompt
    assert "{경제|經濟}" not in es_prompt

    assert "ipa" in tutor._GLOSS_SYSTEM_TEMPLATE
    assert "pronunciation_note" in tutor._GLOSS_SYSTEM_TEMPLATE
    assert "reading" in tutor._GLOSS_SYSTEM_TEMPLATE
    assert "hanja" in tutor._GLOSS_SYSTEM_TEMPLATE


# --------------------------------------------------------------------------- #
# 6. Wave 11B: Ruby span merging, Korean Hanja routing, and non-body {base|aid}
# --------------------------------------------------------------------------- #


def test_ruby_okurigana_merging_preserves_offsets_gloss_and_roundtrip() -> None:
    en_ja = get_pair("en-ja")
    samples = [
        ("I like to {食|た}べる (*eat*) here.", "食べる", "eat", [("食", "た", 0, 1)]),
        ("Drink お{茶|ちゃ} (*tea*) daily.", "お茶", "tea", [("茶", "ちゃ", 1, 2)]),
        (
            "Good {食|た}べ{物|もの} (*food*) is nice.",
            "食べ物",
            "food",
            [("食", "た", 0, 1), ("物", "もの", 2, 3)],
        ),
    ]
    for raw, expected_text, expected_gloss, expected_anns in samples:
        spans = diglot.parse_spans(raw, pair=en_ja)
        ja_spans = [s for s in spans if s.lang == "ja"]
        assert len(ja_spans) == 1, f"expected 1 merged ja span for {raw!r}, got {ja_spans}"
        ja = ja_spans[0]
        assert ja.text.strip() == expected_text
        assert ja.gloss == expected_gloss
        assert ja.annotations is not None
        assert [
            (a["base"], a["aid"], a["start"], a["end"]) for a in ja.annotations
        ] == expected_anns
        for ann in ja.annotations:
            assert ja.text[ann["start"] : ann["end"]] == ann["base"]

    md = (
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Ruby Okurigana\n"
        "- **Language Pair:** en-ja\n\n"
        "# Ruby Okurigana\n\n"
        "We like {食|た}べる (*eat*) and お{茶|ちゃ} (*tea*) with {食|た}べ{物|もの} (*food*).\n"
    )
    art = diglot.parse_article(md, fallback_slug="ruby-okurigana", pair=en_ja)
    assert art is not None
    exported = transfer.lesson_markdown(art)
    assert "{食|た}べる" in exported
    assert "お{茶|ちゃ}" in exported
    assert "{食|た}べ{物|もの}" in exported


def test_korean_hanja_routed_to_hanja_in_focus_pairs_glossary_and_api(tmp_path: Path) -> None:
    md = (
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Korean Economy\n"
        "- **Language Pair:** en-ko\n"
        "- **Register:** essay\n"
        "- **Level:** B1\n"
        "- **Weave:** Mixed\n\n"
        "# Korean Economy\n\n"
        "Modern **{경제|經濟}** (*economy*) policy shapes **{사회|社會}** (*society*).\n"
    )
    en_ko = get_pair("en-ko")
    article = diglot.parse_article(md, fallback_slug="ko-econ", pair=en_ko)
    assert article is not None

    focus = article.focus_pairs()
    assert len(focus) == 2
    by_term = {f.es: f for f in focus}
    assert by_term["경제"].hanja == "經濟"
    assert by_term["경제"].reading is None
    assert by_term["경제"].to_dict().get("hanja") == "經濟"
    assert "reading" not in by_term["경제"].to_dict()

    g = glossary.build_glossary(en_ko, [article], [])
    entry = g.lookup("경제")
    assert entry is not None
    assert entry.hanja == "經濟"
    assert entry.reading is None

    app_state = server.App(Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data"))
    client = TestClient(server.create_app(app_state))
    try:
        assert client.post("/api/settings", json={"active_pair": "en-ko"}).status_code == 200
        res = client.post(
            "/api/word/save",
            json={
                "term": "경제",
                "gloss": "economy",
                "hanja": "經濟",
                "article_slug": "ko-econ",
            },
        )
        assert res.status_code == 200
        word = res.json()["word"]
        assert word["hanja"] == "經濟"
        assert word["reading"] is None
    finally:
        app_state.store.close()


def test_non_body_ruby_stripping_heading_annotations_and_malformed_cleanup() -> None:
    md = (
        "### Article Identification & Preview\n\n"
        "- **Article Title:** {東京|とうきょう} Morning\n"
        "- **Language Pair:** en-ja\n\n"
        "# {東京|とうきょう} Morning\n\n"
        "## {商店街|しょうてんがい} Walk\n\n"
        "We visited **{商店街|しょうてんがい}** (*shopping street*).\n\n"
        "---\n\n"
        "### POST-READING ANCHORS\n\n"
        "**Recycled Vocabulary Box**\n\n"
        "- **{新鮮|しんせん}** (*fresh*)\n"
        "1. {新鮮|しんせん}な {魚|} and {|かな} market.\n\n"
        "**Grammar Breakdown**\n\n"
        "1. **{丁寧|ていねい}な {形|}:** Polite form.\n"
        "- *Example:* {食|た}べる {例|} and {|だめ}\n"
        "- *Explanation:* Uses {形|} cleanly.\n"
    )
    en_ja = get_pair("en-ja")
    article = diglot.parse_article(md, fallback_slug="tokyo-morning", pair=en_ja)
    assert article is not None
    assert article.title == "東京 Morning"
    assert "{" not in article.title and "|" not in article.title
    assert "{" not in article.slug and "|" not in article.slug

    headings = [b for b in article.blocks if b.kind == "h"]
    assert len(headings) == 1
    assert headings[0].plain == "商店街 Walk"
    h_span = headings[0].spans[0]
    assert h_span.annotations == [{"base": "商店街", "aid": "しょうてんがい", "start": 0, "end": 3}]

    assert len(article.vocab) == 1
    assert article.vocab[0].term == "新鮮"
    assert "{" not in article.vocab[0].term
    assert article.vocab[0].examples == ["{新鮮|しんせん}な 魚 and  market."]

    assert len(article.grammar) == 1
    assert "{形|}" not in article.grammar[0].title
    assert "{丁寧|ていねい}" in article.grammar[0].title
    assert "{例|}" not in (article.grammar[0].example or "")
    assert "{|だめ}" not in (article.grammar[0].example or "")
    assert "{食|た}べる" in (article.grammar[0].example or "")
    assert "{形|}" not in (article.grammar[0].explanation or "")


# --------------------------------------------------------------------------- #
# 5. Wave 16C: Duplicate-save backfill, resolve_surface_ipa, pronunciation_note
#    search/migration, and multi-pair reset counts
# --------------------------------------------------------------------------- #


def test_duplicate_save_backfills_empty_reading_aids_and_updates_search_and_revisions(tmp_path: Path) -> None:
    store = Store(tmp_path / "backfill.db")
    try:
        first = store.add_word(
            term="商店街",
            lemma="商店街",
            gloss="shopping street",
            reading=None,
            hanja=None,
            ipa="   ",
            pronunciation_note="",
            language_pair="en-ja",
        )
        rev_after_insert = store.deck_revision("en-ja")
        vocab_rev_after_insert = store.vocab_revision("en-ja")

        # Duplicate save with no new reading aids must NOT bump revisions.
        unchanged = store.add_word(
            term="商店街",
            lemma="商店街",
            gloss="ignored gloss",
            reading=None,
            ipa="  ",
            language_pair="en-ja",
        )
        assert unchanged["id"] == first["id"]
        assert store.deck_revision("en-ja") == rev_after_insert
        assert store.vocab_revision("en-ja") == vocab_rev_after_insert

        # Duplicate save with new reading aids backfills empty/blank columns only.
        updated = store.add_word(
            term="商店街",
            lemma="商店街",
            reading="しょうてんがい",
            ipa="/ɕoːteŋɡai/",
            pronunciation_note="long initial o sound",
            language_pair="en-ja",
        )
        assert updated["id"] == first["id"]
        assert updated["reading"] == "しょうてんがい"
        assert updated["ipa"] == "/ɕoːteŋɡai/"
        assert updated["pronunciation_note"] == "long initial o sound"
        assert store.deck_revision("en-ja") > rev_after_insert
        assert store.vocab_revision("en-ja") > vocab_rev_after_insert

        # Existing non-empty aids must NOT be overwritten by a subsequent duplicate save.
        rev_before_noop = store.deck_revision("en-ja")
        kept = store.add_word(
            term="商店街",
            lemma="商店街",
            reading="べつのよみ",
            ipa="/other/",
            pronunciation_note="different note",
            language_pair="en-ja",
        )
        assert kept["reading"] == "しょうてんがい"
        assert kept["ipa"] == "/ɕoːteŋɡai/"
        assert kept["pronunciation_note"] == "long initial o sound"
        assert store.deck_revision("en-ja") == rev_before_noop

        # Search finds the word by backfilled reading AND pronunciation_note.
        by_reading = store.list_words(search="しょうてんがい", language_pair="en-ja")
        assert [w["id"] for w in by_reading] == [first["id"]]
        by_pron = store.list_words(search="long initial", language_pair="en-ja")
        assert [w["id"] for w in by_pron] == [first["id"]]
    finally:
        store.close()


def test_pronunciation_note_search_migration_backfills_existing_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_search.db"
    store = Store(db_path)
    try:
        saved = store.add_word(
            term="beaucoup",
            lemma="beaucoup",
            gloss="a lot",
            ipa="/boku/",
            pronunciation_note="silent final p",
            language_pair="en-fr",
        )
        # Simulate pre-Wave-16C search_text (10 columns = 9 unit separators, omitting pronunciation_note).
        old_search_text = "\x1f".join(["beaucoup", "beaucoup", "a lot", "", "", "", "", "/boku/", "", ""])
        with store.write() as conn:
            conn.execute("UPDATE words SET search_text = ? WHERE id = ?", (old_search_text, saved["id"]))
        assert store.list_words(search="silent final", language_pair="en-fr") == []
    finally:
        store.close()

    # Re-opening runs migrate() -> _ensure_word_search_text() and backfills search_text.
    reopened = Store(db_path)
    try:
        hits = reopened.list_words(search="silent final", language_pair="en-fr")
        assert len(hits) == 1
        assert hits[0]["term"] == "beaucoup"
    finally:
        reopened.close()


def test_resolve_surface_ipa_and_vocabulary_write_routes(tmp_path: Path) -> None:
    from app.languages import resolve_surface_ipa

    assert resolve_surface_ipa("aˈβlaɾ", term="hablar", target_code="es") == "/aˈβlaɾ/"
    assert resolve_surface_ipa("ah-BLAR", term="hablar", target_code="es") == "/aˈblaɾ/"
    assert resolve_surface_ipa(None, term="hablar", target_code="es", allow_fallback=True) == "/aˈblaɾ/"
    assert resolve_surface_ipa(None, term="hablar", target_code="es", allow_fallback=False) is None
    assert resolve_surface_ipa("not-ipa", term="商店街", target_code="ja") is None

    app_state = server.App(Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data"))
    client = TestClient(server.create_app(app_state))
    try:
        # POST /api/word/save normalizes invalid IPA and falls back to Spanish IPA on en-es.
        res = client.post(
            "/api/word/save",
            json={"term": "hablar", "lemma": "hablar", "gloss": "to speak", "ipa": "ah-BLAR"},
        )
        assert res.status_code == 200
        word = res.json()["word"]
        assert word["ipa"] == "/aˈblaɾ/"
        word_id = word["id"]

        # PATCH with bare valid IPA normalizes to /.../.
        patch_valid = client.patch(f"/api/word/{word_id}", json={"ipa": "aˈβlaɾ"})
        assert patch_valid.status_code == 200
        assert patch_valid.json()["word"]["ipa"] == "/aˈβlaɾ/"

        # PATCH with empty string clears IPA to None without Spanish fallback restoring it.
        patch_clear = client.patch(f"/api/word/{word_id}", json={"ipa": ""})
        assert patch_clear.status_code == 200
        assert patch_clear.json()["word"]["ipa"] is None

        # PATCH with non-empty invalid IPA falls back to Spanish IPA.
        patch_invalid = client.patch(f"/api/word/{word_id}", json={"ipa": "WRONG-IPA"})
        assert patch_invalid.status_code == 200
        assert patch_invalid.json()["word"]["ipa"] == "/aˈblaɾ/"
    finally:
        app_state.store.close()


def test_reset_progress_reports_multi_pair_word_and_review_counts(tmp_path: Path) -> None:
    app_state = server.App(Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data"))
    client = TestClient(server.create_app(app_state))
    try:
        app_state.store.add_word(term="商店街", lemma="商店街", gloss="shopping street", language_pair="en-ja")
        app_state.store.add_word(term="경제", lemma="경제", gloss="economy", language_pair="en-ko")
        ja_cards = app_state.store.due_cards(language_pair="en-ja")
        ko_cards = app_state.store.due_cards(language_pair="en-ko")
        app_state.store.review_card(ja_cards[0]["card_id"], "good")
        app_state.store.review_card(ko_cards[0]["card_id"], "good")

        # Active pair is still en-es (0 words), so /api/status remains pair-scoped.
        status = client.get("/api/status").json()
        assert status["words"] == 0

        # /api/reset wipes all pairs and reports accurate cross-pair totals.
        res = client.post("/api/reset")
        assert res.status_code == 200
        cleared = res.json()["cleared"]
        assert cleared["words"] == 2
        assert cleared["reviews"] == 2
        assert app_state.store.word_count(language_pair=None) == 0
        assert app_state.store.review_count(language_pair=None) == 0
    finally:
        app_state.store.close()



"""Regression tests for Hangul/Kana fold_text search accuracy and legacy DB backfill."""

from __future__ import annotations

import sys
import unicodedata
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.languages import fold_text
from app.services.vocabulary.deck import list_deck_words
from app.storage.migrations import migrate
from app.storage.search_text import _SEARCH_COLS, _SEARCH_DELIM
from app.store import Store


def _legacy_nfd_fold(text: str) -> str:
    """Reproduce the legacy NFD-only fold_text behavior for migration tests."""
    raw = text or ""
    if raw.isascii():
        return raw.lower()
    decomposed = unicodedata.normalize("NFD", raw.lower())
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _legacy_search_text(row: dict[str, str | None]) -> str:
    return _SEARCH_DELIM.join(_legacy_nfd_fold(str(row.get(col) or "")) for col in _SEARCH_COLS)


class _StubLibrary:
    def __init__(self, titles_by_pair: dict[str, dict[str, str]]) -> None:
        self._titles = titles_by_pair

    def all(self, *, pair_id: str | None = None) -> list[SimpleNamespace]:
        mapping = self._titles.get(pair_id or "", {})
        return [
            SimpleNamespace(article=SimpleNamespace(slug=slug, title=title))
            for slug, title in mapping.items()
        ]

    def get(self, slug: str) -> SimpleNamespace | None:
        for mapping in self._titles.values():
            if slug in mapping:
                return SimpleNamespace(article=SimpleNamespace(slug=slug, title=mapping[slug]))
        return None


def test_korean_deck_search_excludes_batchim_variants_and_counts_accurately(tmp_path: Path) -> None:
    store = Store(tmp_path / "korean.db")
    try:
        for term, gloss in (
            ("가족", "family"),
            ("강", "river"),
            ("감", "persimmon"),
            ("각", "angle"),
            ("간", "liver"),
            ("갈", "reed"),
            ("갑", "armor"),
            ("하다", "to do"),
            ("학교", "school"),
            ("한국", "Korea"),
            ("할머니", "grandmother"),
            ("함께", "together"),
        ):
            store.add_word(term=term, lemma=term, gloss=gloss, language_pair="en-ko")

        lib = _StubLibrary({"en-ko": {}})
        ga_deck = list_deck_words(
            store, lib, pair_id="en-ko", search="가", limit=50, max_limit=100, include_preview=False
        )
        assert [w["term"] for w in ga_deck["words"]] == ["가족"]
        assert ga_deck["matched"] == 1
        assert ga_deck["stages"] == {"new": 1, "learning": 0, "young": 0, "mature": 0}
        assert store.stage_counts(search="가", language_pair="en-ko") == ga_deck["stages"]

        ha_deck = list_deck_words(
            store, lib, pair_id="en-ko", search="하", limit=50, max_limit=100, include_preview=False
        )
        assert [w["term"] for w in ha_deck["words"]] == ["하다"]
        assert ha_deck["matched"] == 1
        assert ha_deck["stages"] == {"new": 1, "learning": 0, "young": 0, "mature": 0}
        assert store.stage_counts(search="하", language_pair="en-ko") == ha_deck["stages"]
    finally:
        store.close()


def test_japanese_deck_search_preserves_kana_voicing_marks(tmp_path: Path) -> None:
    store = Store(tmp_path / "japanese.db")
    try:
        for term, gloss in (
            ("かさ", "umbrella"),
            ("が", "moth"),
            ("がき", "brat"),
            ("はな", "flower"),
            ("ばなな", "banana"),
            ("ぱん", "bread"),
        ):
            store.add_word(term=term, lemma=term, gloss=gloss, language_pair="en-ja")

        lib = _StubLibrary({"en-ja": {}})
        ka_deck = list_deck_words(
            store, lib, pair_id="en-ja", search="か", limit=50, max_limit=100, include_preview=False
        )
        assert [w["term"] for w in ka_deck["words"]] == ["かさ"]
        assert ka_deck["matched"] == 1

        ga_deck = list_deck_words(
            store, lib, pair_id="en-ja", search="が", limit=50, max_limit=100, include_preview=False
        )
        assert {w["term"] for w in ga_deck["words"]} == {"が", "がき"}
        assert ga_deck["matched"] == 2

        ha_deck = list_deck_words(
            store, lib, pair_id="en-ja", search="は", limit=50, max_limit=100, include_preview=False
        )
        assert [w["term"] for w in ha_deck["words"]] == ["はな"]
        assert ha_deck["matched"] == 1
    finally:
        store.close()


def test_mixed_script_cards_match_unaccented_latin_and_article_titles(tmp_path: Path) -> None:
    store = Store(tmp_path / "mixed.db")
    try:
        store.add_word(
            term="가족",
            lemma="가족",
            gloss="atención a la familia",
            article_slug="ko-family-story",
            language_pair="en-ko",
        )
        store.add_word(
            term="학교",
            lemma="학교",
            gloss="school",
            article_slug="ko-school-story",
            language_pair="en-ko",
        )
        store.add_word(
            term="がき",
            lemma="がき",
            gloss="café kid",
            article_slug="ja-voiced-story",
            language_pair="en-ja",
        )
        # Also test the diglot_fold fallback path when search_text IS NULL.
        with store.write() as conn:
            conn.execute(
                """INSERT INTO words (lemma, term, gloss, created_at, language_pair, search_text, term_folded)
                   VALUES ('카페', '카페', 'café', '2026-01-02T00:00:00+00:00', 'en-ko', NULL, '카페')"""
            )

        lib = _StubLibrary(
            {
                "en-ko": {
                    "ko-family-story": "가을 가족 이야기",
                    "ko-school-story": "강변 학교",
                },
                "en-ja": {
                    "ja-voiced-story": "がっこうの日記",
                },
            }
        )

        # Unaccented Latin searches match both pre-folded search_text and diglot_fold fallback.
        latin_hits = list_deck_words(
            store, lib, pair_id="en-ko", search="atencion", limit=50, max_limit=100, include_preview=False
        )
        assert [w["term"] for w in latin_hits["words"]] == ["가족"]

        cafe_fallback_hits = store.list_words(search="cafe", language_pair="en-ko", include_preview=False)
        assert [w["term"] for w in cafe_fallback_hits] == ["카페"]

        ja_cafe_hits = list_deck_words(
            store, lib, pair_id="en-ja", search="cafe", limit=50, max_limit=100, include_preview=False
        )
        assert [w["term"] for w in ja_cafe_hits["words"]] == ["がき"]

        # Korean article title matching excludes batchim false positives ('강변 학교' must not match '가').
        title_hits = list_deck_words(
            store, lib, pair_id="en-ko", search="가을", limit=50, max_limit=100, include_preview=False
        )
        assert [w["term"] for w in title_hits["words"]] == ["가족"]

        # Japanese article title matching does not falsely match unvoiced 'か' against 'がっこう'.
        ja_title_miss = list_deck_words(
            store, lib, pair_id="en-ja", search="かっ", limit=50, max_limit=100, include_preview=False
        )
        assert ja_title_miss["words"] == []
    finally:
        store.close()


def test_legacy_nfd_database_backfills_idempotently_on_startup(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_nfd.db"
    store = Store(db_path)
    try:
        saved_rows = [
            store.add_word(term="가족", lemma="가족", gloss="family", language_pair="en-ko"),
            store.add_word(term="강", lemma="강", gloss="river", language_pair="en-ko"),
            store.add_word(term="がき", lemma="がき", gloss="brat", language_pair="en-ja"),
            store.add_word(term="かさ", lemma="かさ", gloss="umbrella", language_pair="en-ja"),
            store.add_word(term="atención", lemma="atención", gloss="attention", language_pair="en-es"),
        ]
        # Overwrite search_text and term_folded with legacy NFD-folded output.
        with store.write() as conn:
            for row in saved_rows:
                legacy_st = _legacy_search_text(row)
                legacy_tf = _legacy_nfd_fold(row["term"])
                conn.execute(
                    "UPDATE words SET search_text = ?, term_folded = ? WHERE id = ?",
                    (legacy_st, legacy_tf, row["id"]),
                )
        # Confirm the corrupted legacy state reproduces the false positives before migration.
        assert {w["term"] for w in store.list_words(search="가", language_pair="en-ko", include_preview=False)} == set()
        assert {w["term"] for w in store.list_words(search="か", language_pair="en-ja", include_preview=False)} == {
            "がき",
            "かさ",
        }
    finally:
        store.close()

    # Re-opening runs migrate() and automatically backfills legacy rows.
    reopened = Store(db_path)
    try:
        ko_hits = reopened.list_words(search="가", language_pair="en-ko", include_preview=False)
        assert [w["term"] for w in ko_hits] == ["가족"]

        ja_ka_hits = reopened.list_words(search="か", language_pair="en-ja", include_preview=False)
        assert [w["term"] for w in ja_ka_hits] == ["かさ"]

        ja_ga_hits = reopened.list_words(search="が", language_pair="en-ja", include_preview=False)
        assert [w["term"] for w in ja_ga_hits] == ["がき"]

        es_hits = reopened.list_words(search="atencion", language_pair="en-es", include_preview=False)
        assert [w["term"] for w in es_hits] == ["atención"]

        term_folded_rows = reopened.conn.execute("SELECT term, term_folded FROM words").fetchall()
        assert all(row["term_folded"] == fold_text(row["term"]) for row in term_folded_rows)

        # Running migrate() again on an already-migrated DB must perform zero row rewrites.
        changes_before = reopened.conn.total_changes
        migrate(reopened.conn, db_path)
        assert reopened.conn.total_changes == changes_before
    finally:
        reopened.close()

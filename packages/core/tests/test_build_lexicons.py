"""Fast, deterministic cross-platform unit tests for tools/build_lexicons.py."""

from __future__ import annotations

import gzip
import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import build_lexicons  # noqa: E402


def test_unpack_raw_entry_handles_five_and_nine_tuples() -> None:
    assert build_lexicons._unpack_raw_entry(("casa", "casa", "noun", "house", 1)) == (
        "casa",
        "casa",
        "noun",
        "house",
        1,
        "",
        "",
        "",
        "",
    )
    full = ("学校", "学校", "noun", "school", 2, "がっこう", "", "ɡakkoː", "geminate")
    assert build_lexicons._unpack_raw_entry(full) == full


def test_resolve_pair_builtin_dynamic_and_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    builtin = build_lexicons._resolve_pair("en-es")
    assert builtin.id == "en-es"

    dynamic = build_lexicons._resolve_pair("es-fr")
    assert dynamic.id == "es-fr"

    with pytest.raises(KeyError, match="unsupported language pair"):
        build_lexicons._resolve_pair("invalidpair")

    # Fallback path when get_pair returns None
    monkeypatch.setattr(build_lexicons, "get_pair", lambda _pair_id: None)
    assert build_lexicons._resolve_pair("es-fr").id == "es-fr"
    with pytest.raises(ValueError, match="unknown language pair"):
        build_lexicons._resolve_pair("invalidpair")


def test_clean_gloss_collapses_whitespace_and_truncates() -> None:
    assert build_lexicons._clean_gloss("  hello   world \n ") == "hello world"
    long_text = "alpha, beta, gamma, delta"
    truncated = build_lexicons._clean_gloss(long_text, max_len=14)
    assert truncated == "alpha, beta…"
    assert len(truncated) <= 14


def test_iter_tsv_entries_parses_headers_comments_and_ranks(tmp_path: Path) -> None:
    tsv = tmp_path / "sample.tsv"
    tsv.write_text(
        "\n".join(
            [
                "term\tgloss\tlemma\tpos\tfreq_rank",
                "# comment line",
                "",
                "only_one_column",
                "\tempty_term",
                "empty_gloss\t   ",
                "casas\thouses\tcasa\tnoun\t10",
                "luz\tlight\t\tnoun\tnot-an-int",
                "sol\tsun",
            ]
        ),
        encoding="utf-8",
    )

    rows = list(build_lexicons.iter_tsv_entries(tsv))
    assert rows == [
        ("casas", "casa", "noun", "houses", 10),
        ("luz", "luz", "noun", "light", 2),
        ("sol", "sol", "", "sun", 3),
    ]


def test_iter_freedict_entries_handles_namespaced_and_plain_xml(tmp_path: Path) -> None:
    tei = tmp_path / "spa-eng.tei"
    tei.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <text>
    <body>
      <entry>
        <form><orth>libro</orth></form>
        <gramGrp><pos>N</pos><pos>IGNORED</pos></gramGrp>
        <sense>
          <cit type="trans"><quote>book</quote></cit>
          <cit type="trans"><quote>volume</quote></cit>
          <cit type="trans"><quote>tome</quote></cit>
        </sense>
      </entry>
      <entry>
        <form><orth>agua</orth></form>
        <sense>
          <cit type="trans"><quote>water</quote></cit>
          <cit type="trans"><quote>water</quote></cit>
        </sense>
      </entry>
      <entry>
        <form><orth>   </orth></form>
        <sense><cit type="trans"><quote>blank orth</quote></cit></sense>
      </entry>
      <entry>
        <form><orth>noquote</orth></form>
      </entry>
    </body>
  </text>
</TEI>
""",
        encoding="utf-8",
    )

    rows = list(build_lexicons.iter_freedict_entries(tei))
    assert rows == [
        ("libro", "libro", "noun", "book, volume", 1),
        ("agua", "agua", "", "water", 2),
    ]


def test_iter_kaikki_entries_supports_plain_and_gzip_jsonl(tmp_path: Path) -> None:
    lines = [
        "",
        "{invalid json",
        json.dumps({"word": "", "senses": [{"glosses": ["missing word"]}]}),
        json.dumps({"word": "vacío", "pos": "ADJ", "senses": ["not-a-dict", {"glosses": []}]}),
        json.dumps({"word": "gato", "pos": "NOUN", "senses": [{"glosses": ["cat"]}]}),
        json.dumps({"word": "perro", "pos": "Noun", "senses": [{"raw_glosses": ["dog"]}]}),
    ]
    payload = "\n".join(lines) + "\n"

    plain = tmp_path / "kaikki.jsonl"
    plain.write_text(payload, encoding="utf-8")
    gz = tmp_path / "kaikki.jsonl.gz"
    with gzip.open(gz, "wt", encoding="utf-8") as fh:
        fh.write(payload)

    expected = [
        ("gato", "gato", "noun", "cat", 1),
        ("perro", "perro", "noun", "dog", 2),
    ]
    assert list(build_lexicons.iter_kaikki_entries(plain)) == expected
    assert list(build_lexicons.iter_kaikki_entries(gz)) == expected


def test_detect_format_and_iter_external_entries(tmp_path: Path) -> None:
    assert build_lexicons.detect_format(Path("a.tei"), "auto") == "freedict"
    assert build_lexicons.detect_format(Path("a.XML"), "auto") == "freedict"
    assert build_lexicons.detect_format(Path("a.jsonl"), "auto") == "kaikki"
    assert build_lexicons.detect_format(Path("a.jsonl.gz"), "auto") == "kaikki"
    assert build_lexicons.detect_format(Path("a.json"), "auto") == "kaikki"
    assert build_lexicons.detect_format(Path("a.tsv"), "auto") == "tsv"
    assert build_lexicons.detect_format(Path("a.txt"), "kaikki") == "kaikki"

    tsv = tmp_path / "dict.tsv"
    tsv.write_text("agua\twater\n", encoding="utf-8")
    assert list(build_lexicons.iter_external_entries(tsv)) == [("agua", "agua", "", "water", 1)]

    with pytest.raises(ValueError, match="unsupported dictionary format"):
        list(build_lexicons.iter_external_entries(tsv, fmt="unknown"))


def test_extract_gloss_keys_filters_and_normalizes() -> None:
    assert build_lexicons._extract_gloss_keys("   ", english=True) == []
    assert build_lexicons._extract_gloss_keys(
        "to run (fast), run, a/b, wait..., very very long english phrase, 123, big house",
        english=True,
    ) == ["run", "big house"]
    assert build_lexicons._extract_gloss_keys(
        "本 (book)、本; 〜する; a b c; 123456789012345678901; 辞書",
        english=False,
    ) == ["本", "辞書"]


def test_synthesize_reverse_entries_merges_and_ranks(monkeypatch: pytest.MonkeyPatch) -> None:
    synthetic = {
        "en-es": [
            ("casa", "casa", "", "house, home"),
            ("hogar", "hogar", "noun", "home"),
            ("vivienda", "vivienda", "noun", "home"),
            ("morada", "morada", "noun", "home"),
            ("", "", "noun", "ignored"),
        ]
    }
    monkeypatch.setattr(build_lexicons, "SEED_LEXICONS", synthetic)

    assert build_lexicons._synthesize_reverse_entries("en-zz", target_is_english=True) == []

    rows = build_lexicons._synthesize_reverse_entries("en-es", target_is_english=True)
    by_term = {row[0]: row for row in rows}
    assert by_term["house"] == ("house", "house", "", "casa", 1)
    # Up to 3 unique translations merged; missing POS backfilled from later entry.
    assert by_term["home"] == ("home", "home", "noun", "casa, hogar, vivienda", 1)


def test_normalize_pos_canonicalizes_aliases_and_drops_unknown() -> None:
    assert build_lexicons.normalize_pos("N") == "noun"
    assert build_lexicons.normalize_pos("v.") == "verb"
    assert build_lexicons.normalize_pos("Adjective") == "adj"
    assert build_lexicons.normalize_pos("adverb") == "adv"
    assert build_lexicons.normalize_pos("preposition") == "prep"
    assert build_lexicons.normalize_pos("conjunction") == "conj"
    assert build_lexicons.normalize_pos("art") == "det"
    assert build_lexicons.normalize_pos("pronoun") == "pron"
    assert build_lexicons.normalize_pos("number") == "num"
    assert build_lexicons.normalize_pos("particle") == "part"
    assert build_lexicons.normalize_pos("interjection") == "intj"
    assert build_lexicons.normalize_pos("phrase") == ""
    assert build_lexicons.normalize_pos("") == ""


def test_synthesize_english_pivot_entries_enforces_strict_pos_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    synthetic = {
        "en-es": [
            ("luz_adj", "luz_adj", "adj", "light"),
            ("luz", "luz", "noun", "light"),
            ("fuego", "fuego", "noun", "fire"),
            ("trabajar", "trabajar", "verb", "work"),
            ("sin_pos", "sin_pos", "", "blank"),
        ],
        "en-fr": [
            ("lumière", "lumière", "noun", "light"),
            ("feu", "feu", "noun", "fire"),
            ("travail", "travail", "noun", "work"),
            ("vide_pos", "vide_pos", "", "blank"),
            ("vide", "vide", "adj", "unmatched"),
            ("skip", "skip", "noun", "a/b"),
        ],
    }
    monkeypatch.setattr(build_lexicons, "SEED_LEXICONS", synthetic)

    assert build_lexicons._synthesize_english_pivot_entries("es", "zz") == []

    rows = build_lexicons._synthesize_english_pivot_entries("es", "fr")
    by_term = {row[0]: row for row in rows}
    # Cross-POS-only ("travail" noun vs "trabajar" verb) and empty-POS ("vide_pos") are excluded.
    assert set(by_term) == {"lumière", "feu"}
    # Only matching POS ("noun" -> "luz") is included; "luz_adj" (adj) is rejected.
    assert by_term["lumière"][3] == "luz"
    assert by_term["feu"][3] == "fuego"


def test_iter_seed_entries_and_source_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    synthetic = {
        "en-es": [("casa", "casa", "noun", "house"), ("agua", "agua", "noun", "water")],
        "en-fr": [("maison", "maison", "noun", "house")],
        "ja-ko": [("물", "물", "noun", "水")],
        "en-ja": [("水", "水", "noun", "water"), ("家", "家", "noun", "house")],
        "en-ko": [("물", "물", "noun", "water"), ("집", "집", "noun", "house")],
    }
    monkeypatch.setattr(build_lexicons, "SEED_LEXICONS", synthetic)
    monkeypatch.setattr(build_lexicons, "COMPOSED_SEED_LEXICONS", {})

    # Direct seed
    assert build_lexicons._seed_source_label("en-es") == "diglota-core-seed"
    direct = list(build_lexicons.iter_seed_entries("en-es"))
    assert [row[0] for row in direct] == ["casa", "agua"]

    # Invalid pair without hyphen
    assert build_lexicons._seed_source_label("invalid") == "diglota-core-seed"
    assert list(build_lexicons.iter_seed_entries("invalid")) == []

    # Reverse English pair (es-en from en-es)
    assert build_lexicons._seed_source_label("es-en") == "diglota-reverse-seed:en-es"
    rev_en = list(build_lexicons.iter_seed_entries("es-en"))
    assert [row[0] for row in rev_en] == ["house", "water"]

    # Reverse + English pivot non-English pair (ko-ja from ja-ko + en-ko/en-ja)
    assert build_lexicons._seed_source_label("ko-ja") == "diglota-reverse-pivot-seed:ja-ko"
    ko_ja = list(build_lexicons.iter_seed_entries("ko-ja"))
    # "水" comes from reverse ja-ko and is deduplicated when pivot also produces it; "家" comes from pivot.
    assert [row[0] for row in ko_ja] == ["水", "家"]

    # Direct composed seed overrides take priority over reverse/pivot synthesis
    monkeypatch.setattr(
        build_lexicons,
        "COMPOSED_SEED_LEXICONS",
        {"ko-ja": [("が", "が", "part", "주격 조사"), ("水", "水", "noun", "물 (직접)")]},
    )
    ko_ja_override = list(build_lexicons.iter_seed_entries("ko-ja"))
    assert [row[0] for row in ko_ja_override] == ["が", "水", "家"]
    assert ko_ja_override[1][3] == "물 (직접)"

    # Pivot-only non-English pair (es-fr from en-es + en-fr)
    assert build_lexicons._seed_source_label("es-fr") == "diglota-pivot-seed:en"
    pivot_only = list(build_lexicons.iter_seed_entries("es-fr"))
    assert [row[0] for row in pivot_only] == ["maison"]


def test_resolve_reading_aids_populates_hanja_reading_and_ipa(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        build_lexicons,
        "TERM_READING_AIDS",
        {
            "ko": {"학교": "學校"},
            "ja": {"食べる": "たべる"},
        },
    )
    monkeypatch.setattr(build_lexicons, "deterministic_ipa", lambda term, code: f"ipa:{code}:{term}")

    # Korean fills hanja if empty, keeps existing hanja
    assert build_lexicons._resolve_reading_aids("ko", "학교", "학교", "", "", "", "note") == (
        "",
        "學校",
        "ipa:ko:학교",
        "note",
    )
    assert build_lexicons._resolve_reading_aids("ko", "학교", "학교", "", "CUSTOM", "custom-ipa", "") == (
        "",
        "CUSTOM",
        "custom-ipa",
        "",
    )

    # Japanese falls back to lemma lookup when inflected term is absent
    assert build_lexicons._resolve_reading_aids("ja", "食べた", "食べる", "", "", "", "") == (
        "たべる",
        "",
        "ipa:ja:食べた",
        "",
    )
    # Preserves explicit reading
    assert build_lexicons._resolve_reading_aids("ja", "食べる", "食べる", "custom", "", "", "") == (
        "custom",
        "",
        "ipa:ja:食べる",
        "",
    )


def test_compile_lexicon_db_deduplicates_ranks_and_writes_atomically(tmp_path: Path) -> None:
    pair = build_lexicons._resolve_pair("en-es")
    out_db = tmp_path / "nested" / "en-es.db"
    entries: list[build_lexicons.RawEntry] = [
        ("", "", "noun", "ignored", 1),
        ("casa", "casa", "noun", "house (worse rank)", 20),
        ("Casa", "casa", "noun", "house (best rank)", 5),
        ("libro", "libro", "noun", "book", 2, "", "", "ˈliβɾo", "note"),
        ("agua", "agua", "noun", "water", 10),
    ]

    count = build_lexicons.compile_lexicon_db(
        pair,
        entries,
        out_db,
        max_entries=2,
        source_label="test-source",
    )

    assert count == 2
    assert out_db.is_file()
    assert not out_db.with_suffix(".db.tmp").exists()

    conn = sqlite3.connect(str(out_db))
    try:
        rows = conn.execute(
            "SELECT term, gloss, freq_rank, ipa, pronunciation_note FROM entries ORDER BY freq_rank"
        ).fetchall()
        assert rows == [
            ("libro", "book", 2, "ˈliβɾo", "note"),
            ("Casa", "house (best rank)", 5, rows[1][3], "Penultimate-syllable stress"),
        ]
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        assert meta["schema_version"] == build_lexicons.SCHEMA_VERSION
        assert meta["pair_id"] == "en-es"
        assert meta["entry_count"] == "2"
        assert meta["source"] == "test-source"
        assert meta["built_at"]

        indexes = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'").fetchall()
        }
        assert {"idx_entries_folded", "idx_entries_lemma_folded", "idx_entries_stem"} <= indexes
    finally:
        conn.close()


def test_build_pair_lexicon_combines_seed_and_external(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        build_lexicons,
        "SEED_LEXICONS",
        {"en-es": [("casa", "casa", "noun", "house")]},
    )
    ext = tmp_path / "extra.tsv"
    ext.write_text("sol\tsun\n", encoding="utf-8")

    db_path, count = build_lexicons.build_pair_lexicon(
        "en-es",
        tmp_path / "out",
        input_path=ext,
        include_seed=True,
    )
    assert db_path == tmp_path / "out" / "en-es.db"
    assert count == 2

    conn = sqlite3.connect(str(db_path))
    try:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        assert meta["source"] == "diglota-core-seed+extra.tsv"
        ranks = dict(conn.execute("SELECT term, freq_rank FROM entries").fetchall())
        assert ranks == {"casa": 1, "sol": 2}
    finally:
        conn.close()

    # Empty build when --no-seed and no --input
    empty_db, empty_count = build_lexicons.build_pair_lexicon(
        "en-es",
        tmp_path / "empty",
        include_seed=False,
    )
    assert empty_count == 0
    conn = sqlite3.connect(str(empty_db))
    try:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        assert meta["source"] == "empty"
    finally:
        conn.close()


def test_main_cli_builds_pair_and_rejects_multi_pair_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tsv = tmp_path / "vocab.tsv"
    tsv.write_text("mesa\ttable\tmesa\tnoun\t1\n", encoding="utf-8")

    rc = build_lexicons.main(
        [
            "--pairs",
            "en-es",
            "--output-dir",
            str(tmp_path / "lex"),
            "--input",
            str(tsv),
            "--format",
            "tsv",
            "--no-seed",
            "--max-entries",
            "10",
        ]
    )
    assert rc == 0
    assert (tmp_path / "lex" / "en-es.db").is_file()
    assert "1 entries" in capsys.readouterr().out

    with pytest.raises(SystemExit) as exc:
        build_lexicons.main(
            [
                "--pairs",
                "en-es,en-fr",
                "--output-dir",
                str(tmp_path / "lex"),
                "--input",
                str(tsv),
            ]
        )
    assert exc.value.code == 2


def test_extract_gloss_keys_strips_fullwidth_parens_and_splits_fullwidth_semicolon() -> None:
    assert build_lexicons._extract_gloss_keys("少なくて；書いて", english=False) == ["少なくて", "書いて"]
    assert build_lexicons._extract_gloss_keys("時；詩", english=False) == ["時", "詩"]
    assert build_lexicons._extract_gloss_keys("ミンス（人名）", english=False) == ["ミンス"]
    assert build_lexicons._extract_gloss_keys("閉じて；巻いて（注）", english=False) == ["閉じて", "巻いて"]


def test_synthesize_english_pivot_matches_synonyms_and_inflected_lemma_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    synthetic = {
        "en-es": [
            ("plaza", "plaza", "noun", "plaza"),
            ("empezar", "empezar", "verb", "to start"),
            ("leer", "leer", "verb", "to read"),
        ],
        "en-fr": [
            ("place", "place", "noun", "square"),
            ("commencer", "commencer", "verb", "to begin"),
            ("lire", "lire", "verb", "to read"),
            ("lisaient", "lire", "verb", "they were reading"),
            ("début", "début", "noun", "start"),  # wrong POS vs empezar (verb)
        ],
    }
    monkeypatch.setattr(build_lexicons, "SEED_LEXICONS", synthetic)

    rows = build_lexicons._synthesize_english_pivot_entries("es", "fr")
    by_term = {row[0]: row for row in rows}
    assert by_term["place"][3] == "plaza"
    assert by_term["commencer"][3] == "empezar"
    assert by_term["lisaient"][3] == "leer"
    assert "début" not in by_term


def test_resolve_reading_aids_pos_aware_zh_and_korean_hada_root_stripping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        build_lexicons,
        "TERM_READING_AIDS",
        {
            "zh": {"地": "dì"},
            "ko": {"도착": "到着", "시작": "始作"},
        },
    )
    monkeypatch.setattr(
        build_lexicons,
        "TERM_READING_AIDS_BY_POS",
        {"zh": {("地", "part"): "de", ("地", "noun"): "dì"}},
    )
    monkeypatch.setattr(build_lexicons, "deterministic_ipa", lambda _term, _code: "")
    monkeypatch.setattr(build_lexicons, "deterministic_pronunciation_note", lambda _term, _code, **_kw: "")

    assert build_lexicons._resolve_reading_aids("zh", "地", "地", "", "", "", "", pos="part")[0] == "de"
    assert build_lexicons._resolve_reading_aids("zh", "地", "地", "", "", "", "", pos="noun")[0] == "dì"

    # Korean -하다 verb and conjugated 하- form resolve Hanja from noun root
    assert build_lexicons._resolve_reading_aids("ko", "도착하다", "도착하다", "", "", "", "")[1] == "到着"
    assert build_lexicons._resolve_reading_aids("ko", "시작했다", "시작하다", "", "", "", "")[1] == "始作"
    # Native Korean terms never receive derived Hanja
    assert build_lexicons._resolve_reading_aids("ko", "사랑하다", "사랑하다", "", "", "", "")[1] == ""


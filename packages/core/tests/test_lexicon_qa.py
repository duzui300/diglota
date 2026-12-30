"""CI tests for tools/lexicon_qa.py offline lexicon QA gate using synthetic fixtures."""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CORE = ROOT / "packages" / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from app.languages import get_pair, list_pairs  # noqa: E402


def _load_lexicon_qa():
    spec = importlib.util.spec_from_file_location("lexicon_qa", ROOT / "tools" / "lexicon_qa.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["lexicon_qa"] = mod
    spec.loader.exec_module(mod)
    return mod


def _write_synthetic_db(
    db_path: Path,
    entries: list[dict[str, str | int]],
    *,
    schema_version: str = "2",
) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """
            CREATE TABLE meta (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE entries (
                id                 INTEGER PRIMARY KEY,
                term               TEXT NOT NULL,
                folded             TEXT NOT NULL,
                lemma              TEXT NOT NULL,
                lemma_folded       TEXT NOT NULL,
                stem               TEXT NOT NULL,
                gloss              TEXT NOT NULL,
                pos                TEXT NOT NULL DEFAULT '',
                freq_rank          INTEGER NOT NULL DEFAULT 999999,
                reading            TEXT NOT NULL DEFAULT '',
                hanja              TEXT NOT NULL DEFAULT '',
                ipa                TEXT NOT NULL DEFAULT '',
                pronunciation_note TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn.execute("CREATE INDEX idx_entries_folded ON entries(folded, freq_rank)")
        conn.execute("CREATE INDEX idx_entries_lemma_folded ON entries(lemma_folded, freq_rank)")
        conn.execute("CREATE INDEX idx_entries_stem ON entries(stem, freq_rank)")
        conn.execute("INSERT INTO meta (key, value) VALUES ('schema_version', ?)", (schema_version,))
        for idx, row in enumerate(entries, start=1):
            term = str(row["term"])
            folded = str(row.get("folded", term.lower()))
            lemma = str(row.get("lemma", term))
            lemma_folded = str(row.get("lemma_folded", lemma.lower()))
            stem = str(row.get("stem", folded))
            conn.execute(
                """
                INSERT INTO entries (
                    id, term, folded, lemma, lemma_folded, stem,
                    gloss, pos, freq_rank, reading, hanja, ipa, pronunciation_note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    idx,
                    term,
                    folded,
                    lemma,
                    lemma_folded,
                    stem,
                    str(row["gloss"]),
                    str(row.get("pos", "noun")),
                    int(row.get("freq_rank", idx)),
                    str(row.get("reading", "")),
                    str(row.get("hanja", "")),
                    str(row.get("ipa", "/test/")),
                    str(row.get("pronunciation_note", "")),
                ),
            )
        conn.commit()


def _write_synthetic_en_es_corpus(corpus_path: Path) -> None:
    corpus_path.mkdir(parents=True, exist_ok=True)
    lesson = (
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Synthetic Lesson\n"
        "- **Language Pair:** en-es\n"
        "- **Level:** A1\n\n"
        "# Synthetic Lesson\n\n"
        "Today I read a **libro** (*book*) inside the **casa** (*house*) "
        "near a **perro** (*dog*) and a **gato** (*cat*).\n"
    )
    (corpus_path / "synthetic.md").write_text(lesson, encoding="utf-8")


def test_lexicon_qa_passes_on_valid_synthetic_lexicons(tmp_path: Path, monkeypatch) -> None:
    qa = _load_lexicon_qa()
    lex_dir = tmp_path / "lexicons"
    corp_dir = tmp_path / "corpus"
    _write_synthetic_en_es_corpus(corp_dir)

    en_es_entries = [
        {"term": "libro", "gloss": "book", "pos": "noun", "ipa": "/ˈliβɾo/"},
        {"term": "casa", "gloss": "house", "pos": "noun", "ipa": "/ˈkasa/"},
        {"term": "perro", "gloss": "dog", "pos": "noun", "ipa": "/ˈpero/"},
        {"term": "gato", "gloss": "cat", "pos": "noun", "ipa": "/ˈɡato/"},
        {"term": "te", "gloss": "you", "pos": "pron", "ipa": "/te/"},
        {"term": "té", "folded": "te", "gloss": "tea", "pos": "noun", "ipa": "/te/"},
        {"term": "bajo", "gloss": "low", "pos": "adj", "ipa": "/ˈbaxo/"},
        {"term": "bajó", "folded": "bajo", "gloss": "went down", "pos": "verb", "ipa": "/baˈxo/"},
        {"term": "mano", "gloss": "hand", "pos": "noun", "ipa": "/ˈmano/"},
        {"term": "suelo", "gloss": "floor", "pos": "noun", "ipa": "/ˈswelo/"},
        {"term": "verano", "gloss": "summer", "pos": "noun", "ipa": "/beˈɾano/"},
    ]
    _write_synthetic_db(lex_dir / "en-es.db", en_es_entries)
    _write_synthetic_db(
        lex_dir / "fr-de.db",
        [
            {"term": "Herbst", "gloss": "automne", "pos": "noun", "ipa": "/hɛʁpst/"},
            {"term": "Buch", "gloss": "livre", "pos": "noun", "ipa": "/buːx/"},
        ],
    )

    monkeypatch.setattr(qa.build_lexicons, "DEFAULT_PAIRS", ("en-es", "fr-de"))
    monkeypatch.setattr(qa, "BUILTIN_PAIRS", (get_pair("en-es"),))

    pairs_before = [p.id for p in list_pairs()]
    report = qa.run_lexicon_qa(lex_dir, corp_dir, strict=False, min_entries=2, check_sync=False)
    assert [p.id for p in list_pairs()] == pairs_before
    assert report.errors == [], "Synthetic lexicon QA failed:\n" + "\n".join(report.errors)
    assert report.db_count == 2
    assert report.wrong_pos_entries == []
    assert report.hit_rates["en-es"][2] == 1.0
    assert qa.main(["--lexicons", str(lex_dir), "--corpus", str(corp_dir)]) == 0


def test_lexicon_qa_catches_wrong_pos_pivoted_entry(tmp_path: Path, monkeypatch) -> None:
    qa = _load_lexicon_qa()
    lex_dir = tmp_path / "lexicons"
    corp_dir = tmp_path / "corpus"
    corp_dir.mkdir(parents=True, exist_ok=True)

    # Inject a classic cross-POS homonym error into fr-de.db: Herbst (noun) -> tomber (verb)
    _write_synthetic_db(
        lex_dir / "fr-de.db",
        [{"term": "Herbst", "gloss": "tomber", "pos": "noun", "ipa": "/hɛʁpst/"}],
    )

    monkeypatch.setattr(qa.build_lexicons, "DEFAULT_PAIRS", ("fr-de",))
    monkeypatch.setattr(qa, "BUILTIN_PAIRS", ())

    report = qa.run_lexicon_qa(lex_dir, corp_dir, strict=False, min_entries=1, check_sync=False)
    assert any(pid == "fr-de" and term == "Herbst" for pid, term, _pos, _gloss in report.wrong_pos_entries)
    assert any("wrong-POS-only pivoted entries" in err for err in report.errors)


def test_lexicon_qa_catches_small_db_non_canonical_pos_and_low_hit_rate(tmp_path: Path, monkeypatch) -> None:
    qa = _load_lexicon_qa()
    lex_dir = tmp_path / "lexicons"
    corp_dir = tmp_path / "corpus"
    _write_synthetic_en_es_corpus(corp_dir)

    # Minimal 1-entry en-es.db with a non-canonical POS tag that misses corpus words
    _write_synthetic_db(
        lex_dir / "en-es.db",
        [{"term": "sol", "gloss": "sun", "pos": "adjective", "ipa": "/sol/"}],
    )

    monkeypatch.setattr(qa.build_lexicons, "DEFAULT_PAIRS", ("en-es",))
    monkeypatch.setattr(qa, "BUILTIN_PAIRS", (get_pair("en-es"),))

    report = qa.run_lexicon_qa(lex_dir, corp_dir, strict=True, check_sync=False)
    assert any("en-es: entry count" in err for err in report.errors)
    assert any("en-es: non-canonical POS tag(s): adjective" in err for err in report.errors)
    assert any("en-es: standalone LexiconManager hit rate" in err for err in report.errors)


def test_lexicon_qa_catches_schema_fullwidth_missing_ipa_and_untranslated_notes(
    tmp_path: Path,
    monkeypatch,
) -> None:
    qa = _load_lexicon_qa()
    lex_dir = tmp_path / "lexicons"
    corp_dir = tmp_path / "corpus"
    corp_dir.mkdir(parents=True, exist_ok=True)

    en_cue = next(iter(qa.CUES_EN.values()))
    _write_synthetic_db(
        lex_dir / "fr-es.db",
        [
            {
                "term": "casa（test）",
                "gloss": "maison",
                "pos": "noun",
                "ipa": "",
                "pronunciation_note": en_cue,
            }
        ],
        schema_version="1",
    )

    monkeypatch.setattr(qa.build_lexicons, "DEFAULT_PAIRS", ("fr-es", "en-fr"))
    monkeypatch.setattr(qa, "BUILTIN_PAIRS", ())

    report = qa.run_lexicon_qa(
        lex_dir,
        corp_dir,
        strict=False,
        min_entries=1,
        max_total_bytes=1,
        check_sync=False,
    )
    assert any("en-fr: missing compiled lexicon database" in err for err in report.errors)
    assert any("fr-es: expected schema_version=" in err for err in report.errors)
    assert any("fullwidth delimiters" in err for err in report.errors)
    assert any("Latin-target entry(ies) missing IPA" in err for err in report.errors)
    assert any("untranslated English pronunciation_note prose" in err for err in report.errors)
    assert any("exceeds limit" in err for err in report.errors)
    assert qa.main(["--strict", "--lexicons", str(lex_dir), "--corpus", str(corp_dir)]) == 1

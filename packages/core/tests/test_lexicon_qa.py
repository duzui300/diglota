"""CI tests for tools/lexicon_qa.py offline lexicon QA gate."""

from __future__ import annotations

import importlib.util
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CORE = ROOT / "packages" / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from app.config import corpus_dir  # noqa: E402
from app.languages import list_pairs  # noqa: E402


def _load_lexicon_qa():
    spec = importlib.util.spec_from_file_location("lexicon_qa", ROOT / "tools" / "lexicon_qa.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["lexicon_qa"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_repo_lexicons_pass_strict_lexicon_qa() -> None:
    qa = _load_lexicon_qa()
    pairs_before = [p.id for p in list_pairs()]
    report = qa.run_lexicon_qa(ROOT / "lexicons", corpus_dir(), strict=True)
    assert [p.id for p in list_pairs()] == pairs_before
    assert report.errors == [], "Strict lexicon QA failed:\n" + "\n".join(report.errors)
    assert report.db_count == 110
    assert len(report.all_pair_hit_rates) == 110
    assert report.wrong_pos_entries == []
    assert report.total_bytes < qa.MAX_TOTAL_BYTES
    assert min(report.entry_counts.values()) >= qa.MIN_ENTRIES_PER_DB
    for pair_id, (_hits, _total, rate) in report.hit_rates.items():
        assert rate >= qa.MIN_STARTER_HIT_RATE, f"{pair_id} hit rate {rate:.1%} below 85%"


def test_lexicon_qa_catches_wrong_pos_pivoted_entry(tmp_path: Path) -> None:
    qa = _load_lexicon_qa()
    lex_dir = tmp_path / "lexicons"
    shutil.copytree(ROOT / "lexicons", lex_dir)

    # Inject a classic cross-POS homonym error into fr-de.db: Herbst (noun) -> tomber (verb)
    fr_de_db = lex_dir / "fr-de.db"
    with sqlite3.connect(str(fr_de_db)) as conn:
        conn.execute(
            "UPDATE entries SET gloss = 'tomber' WHERE folded = 'herbst' AND pos = 'noun'"
        )
        conn.commit()

    report = qa.run_lexicon_qa(lex_dir, corpus_dir(), strict=False, check_sync=False)
    assert any(pid == "fr-de" and term == "Herbst" for pid, term, _pos, _gloss in report.wrong_pos_entries)
    assert any("wrong-POS-only pivoted entries" in err for err in report.errors)


def test_lexicon_qa_catches_small_db_non_canonical_pos_and_low_hit_rate(tmp_path: Path) -> None:
    qa = _load_lexicon_qa()
    lex_dir = tmp_path / "lexicons"
    shutil.copytree(ROOT / "lexicons", lex_dir)

    # Trim en-es.db down to 1 entry with a non-canonical POS tag
    en_es_db = lex_dir / "en-es.db"
    with sqlite3.connect(str(en_es_db)) as conn:
        conn.execute("DELETE FROM entries WHERE id > 1")
        conn.execute("UPDATE entries SET pos = 'adjective'")
        conn.commit()

    report = qa.run_lexicon_qa(lex_dir, corpus_dir(), strict=True, check_sync=False)
    assert any("en-es: entry count" in err for err in report.errors)
    assert any("en-es: non-canonical POS tag(s): adjective" in err for err in report.errors)
    assert any("en-es: standalone LexiconManager hit rate" in err for err in report.errors)

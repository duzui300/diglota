"""Offline lexicon quality assurance and CI gate.

Validates the compiled concept-pivot ``lexicons/pivot.db`` database (or
optional legacy per-pair ``lexicons/<pair>.db`` overrides) across all 110
directed pairs for:
- Presence, SQLite schema v3 (or v2 for per-pair overrides), and minimum entry count (>= 500 per pair)
- Total ``lexicons/`` size under 25 MB
- Canonical POS tag compliance across all entries
- Zero wrong-POS-only entries across all English-pivoted databases
- Standalone ``LexiconManager.lookup`` content-token hit rate >= 85% on
  starter lessons across all ``BUILTIN_PAIRS``
- Seed-to-database build synchronization

Pass ``--strict`` in CI to fail with exit code 1 on any violation.
"""

from __future__ import annotations

import argparse
import io
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "packages" / "core"
TOOLS = Path(__file__).resolve().parent
for _p in (CORE, TOOLS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_lexicons  # noqa: E402
from lexicon_seed_data import SEED_LEXICONS  # noqa: E402

from app import diglot  # noqa: E402
from app.config import corpus_dir  # noqa: E402
from app.languages import BUILTIN_PAIRS, get_pair, list_profiles  # noqa: E402
from app.languages.phonetics import deterministic_pronunciation_note  # noqa: E402
from app.languages.phonetics.cues import CUE_CATALOG, CUES_EN  # noqa: E402
from app.lexicon import LexiconManager  # noqa: E402

DEFAULT_LEXICONS_DIR = ROOT / "lexicons"
DEFAULT_CORPUS_DIR = corpus_dir()
MIN_ENTRIES_PER_DB = 500
MIN_STARTER_HIT_RATE = 0.85
MIN_REVERSED_EN_HIT_RATE = 0.45
MIN_PIVOTED_HIT_RATES: dict[str, float] = {
    "es": 0.60,
    "fr": 0.58,
    "de": 0.60,
    "zh": 0.60,
    "ja": 0.40,
    "ko": 0.42,
    "it": 0.55,
    "pt": 0.55,
    "ru": 0.50,
    "ar": 0.45,
}
LATIN_TARGET_LANGS: frozenset[str] = frozenset({"en", "es", "fr", "de", "it", "pt"})
PRONUNCIATION_NOTE_TARGET_LANGS: frozenset[str] = frozenset({"ar", "de", "en", "es", "fr", "it", "pt", "ru"})
_NOTE_CLAUSE_SPLIT_RE = re.compile(r"[;；؛]+")
_FULLWIDTH_DELIM_RE = re.compile(r"[（）；]")
MAX_TOTAL_BYTES = 25 * 1024 * 1024  # 25 MB across all 110 directed pair DBs


@dataclass
class LexiconQAReport:
    db_count: int = 0
    total_bytes: int = 0
    entry_counts: dict[str, int] = field(default_factory=dict)
    hit_rates: dict[str, tuple[int, int, float]] = field(default_factory=dict)
    all_pair_hit_rates: dict[str, tuple[int, int, float]] = field(default_factory=dict)
    wrong_pos_entries: list[tuple[str, str, str, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _pivoted_pair_ids() -> list[str]:
    """Return the 29 non-English pairs that rely on English-pivot synthesis."""
    return [
        pair_id
        for pair_id in build_lexicons.DEFAULT_PAIRS
        if not pair_id.startswith("en-")
        and not pair_id.endswith("-en")
        and pair_id not in SEED_LEXICONS
    ]


def _base_pos_by_display(base_code: str) -> dict[str, set[str]]:
    """Map base-language display term (lowercased) to all canonical POS tags it has in en-<base>."""
    mapping: dict[str, set[str]] = {}
    for term, lemma, raw_pos, _gloss in SEED_LEXICONS.get(f"en-{base_code}", ()):
        pos = build_lexicons.normalize_pos(raw_pos)
        if not pos:
            continue
        display = (lemma or term).strip().lower()
        if display:
            mapping.setdefault(display, set()).add(pos)
    return mapping


def _reverse_seed_terms(pair_id: str) -> set[str]:
    """Return lowercased terms supplied by direct reverse inversion (e.g. ko-ja from ja-ko)."""
    base_code, target_code = pair_id.split("-", 1)
    reverse_id = f"{target_code}-{base_code}"
    if reverse_id not in SEED_LEXICONS:
        return set()
    return {
        build_lexicons._unpack_raw_entry(row)[0].lower()
        for row in build_lexicons._synthesize_reverse_entries(reverse_id, target_is_english=False)
    }


def _audit_pivoted_db_pos(
    pair_id: str,
    db_path: Path,
    base_pos_cache: dict[str, dict[str, set[str]]],
) -> list[tuple[str, str, str, str]]:
    """Return ``(pair_id, term, pos, gloss)`` for any wrong-POS-only entry in a pivoted DB."""
    base_code, _target_code = pair_id.split("-", 1)
    if base_code not in base_pos_cache:
        base_pos_cache[base_code] = _base_pos_by_display(base_code)
    base_pos_map = base_pos_cache[base_code]
    reverse_terms = _reverse_seed_terms(pair_id)

    offenders: list[tuple[str, str, str, str]] = []
    with sqlite3.connect(str(db_path)) as conn:
        rows = conn.execute("SELECT term, pos, gloss FROM entries").fetchall()
    for term, raw_pos, gloss in rows:
        if term.lower() in reverse_terms:
            continue
        t_pos = build_lexicons.normalize_pos(raw_pos or "")
        gloss_parts = [p.strip().lower() for p in (gloss or "").split(",") if p.strip()]
        if not gloss_parts:
            continue
        known_any = False
        has_same_pos = False
        for part in gloss_parts:
            b_poses = base_pos_map.get(part)
            if b_poses:
                known_any = True
                if t_pos and t_pos in b_poses:
                    has_same_pos = True
                    break
        if known_any and not has_same_pos:
            offenders.append((pair_id, term, t_pos, gloss))
    return offenders


def _expected_seed_snapshot(pair_id: str) -> dict[tuple[str, str], tuple[str, str]]:
    """Compute the expected ``(folded, lemma_folded) -> (pos, gloss)`` map for a pair."""
    pair = build_lexicons._resolve_pair(pair_id)
    target = pair.target
    deduped: dict[tuple[str, str], tuple[int, str, str]] = {}
    for raw_row in build_lexicons.iter_seed_entries(pair.id):
        term, lemma, pos, gloss, freq_rank, *_ = build_lexicons._unpack_raw_entry(raw_row)
        clean_term = (term or "").strip()
        clean_lemma = (lemma or clean_term).strip()
        clean_gloss = build_lexicons._clean_gloss(gloss)
        if not clean_term or not clean_gloss:
            continue
        folded = target.fold(clean_term)
        lemma_folded = target.fold(clean_lemma)
        if not folded:
            continue
        key = (folded, lemma_folded)
        existing = deduped.get(key)
        if existing is None or freq_rank < existing[0]:
            deduped[key] = (int(freq_rank), build_lexicons.normalize_pos(pos or ""), clean_gloss)
    return {k: (v[1], v[2]) for k, v in deduped.items()}


def _audit_lookup_regressions(
    mgr: LexiconManager,
    report: LexiconQAReport,
    *,
    min_entries: int,
) -> None:
    """Verify accent-minimal homographs, regular plurals, and rejected false-positive stems."""
    for pair_id, count in report.entry_counts.items():
        if count < min_entries:
            continue
        if pair_id.endswith("-fr"):
            pair = get_pair(pair_id)
            for query, expected_term, expected_pos in (("la", "la", "det"), ("là", "là", "adv")):
                hit = mgr.lookup(query, pair=pair)
                if hit is None or hit.term != expected_term or hit.pos != expected_pos:
                    got = f"{hit.term}({hit.pos})" if hit else "None"
                    report.errors.append(
                        f"{pair_id}: homograph {query!r} expected {expected_term}({expected_pos}), got {got}"
                    )
        elif pair_id.endswith("-es"):
            pair = get_pair(pair_id)
            checks = [("te", "te", "pron"), ("té", "té", "noun"), ("bajo", "bajo", "adj")]
            if pair_id == "en-es":
                checks.append(("bajó", "bajó", "verb"))
            for query, expected_term, expected_pos in checks:
                hit = mgr.lookup(query, pair=pair)
                if hit is None or hit.term != expected_term or hit.pos != expected_pos:
                    got = f"{hit.term}({hit.pos})" if hit else "None"
                    report.errors.append(
                        f"{pair_id}: homograph {query!r} expected {expected_term}({expected_pos}), got {got}"
                    )

    plural_checks: dict[str, tuple[tuple[str, str], ...]] = {
        "en-es": (
            ("libros", "libro"),
            ("manos", "mano"),
            ("suelos", "suelo"),
            ("veranos", "verano"),
        ),
        "en-fr": (
            ("ports", "port"),
            ("mères", "mère"),
            ("verres", "verre"),
        ),
    }
    for pair_id, cases in plural_checks.items():
        if report.entry_counts.get(pair_id, 0) < min_entries:
            continue
        pair = get_pair(pair_id)
        for plural, expected_term in cases:
            hit = mgr.lookup(plural, pair=pair)
            if hit is None or hit.term != expected_term:
                got = hit.term if hit else "None"
                report.errors.append(
                    f"{pair_id}: plural {plural!r} expected {expected_term!r}, got {got!r}"
                )

    rejected_stems: dict[str, tuple[str, ...]] = {
        "en-es": ("sala", "distingue"),
        "en-de": ("bildet",),
    }
    for pair_id, words in rejected_stems.items():
        if report.entry_counts.get(pair_id, 0) < min_entries:
            continue
        pair = get_pair(pair_id)
        for word in words:
            hit = mgr.lookup(word, pair=pair)
            if hit is not None:
                report.errors.append(
                    f"{pair_id}: false-positive stem {word!r} expected None, got {hit.term!r}"
                )

    if report.entry_counts.get("fr-en", 0) >= min_entries:
        fr_en = get_pair("fr-en")
        hit = mgr.lookup("i follow", pair=fr_en)
        if hit is None or hit.gloss != "suivre":
            got = f"{hit.term}->{hit.gloss}" if hit else "None"
            report.errors.append(f"fr-en: 'i follow' expected gloss 'suivre', got {got}")

    for pair_id, proper_noun in (("ko-en", "busan"), ("zh-en", "hangzhou")):
        if report.entry_counts.get(pair_id, 0) < min_entries:
            continue
        hit = mgr.lookup(proper_noun, pair=get_pair(pair_id))
        if hit is None or not hit.ipa:
            got = f"{hit.term}(ipa={hit.ipa!r})" if hit else "None"
            report.errors.append(f"{pair_id}: proper noun {proper_noun!r} missing IPA, got {got}")

    # Polysemous English-pivot regression assertions
    pivot_checks: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...]], ...] = (
        ("zh-es", "vez", ("次",), ("时间",)),
        ("zh-es", "madera", ("木头",), ("森林",)),
        ("zh-es", "piso", ("楼层", "地板"), ("故事",)),
        ("de-it", "resto", ("Wechselgeld", "Rest"), ("Wandel",)),
    )
    for pair_id, query, expected_any, forbidden in pivot_checks:
        if report.entry_counts.get(pair_id, 0) < min_entries:
            continue
        hit = mgr.lookup(query, pair=get_pair(pair_id))
        gloss = hit.gloss if hit is not None else ""
        if hit is None or not any(tok in gloss for tok in expected_any):
            report.errors.append(
                f"{pair_id}: polysemous pivot {query!r} expected one of {expected_any}, got {gloss!r}"
            )
        for bad in forbidden:
            if bad in gloss:
                report.errors.append(
                    f"{pair_id}: polysemous pivot {query!r} must not contain {bad!r}, got {gloss!r}"
                )


def _audit_pivot_db(
    pivot_path: Path,
    report: LexiconQAReport,
    *,
    strict: bool,
    min_entries: int,
    check_sync: bool,
) -> dict[str, int]:
    """Audit the shared concept-pivot SQLite database and return per-language term counts."""
    lang_counts: dict[str, int] = {}
    report.total_bytes += pivot_path.stat().st_size
    expected_langs = [p.code for p in list_profiles()]

    try:
        with sqlite3.connect(str(pivot_path)) as conn:
            ver_row = conn.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()
            if ver_row is None or ver_row[0] != build_lexicons.PIVOT_SCHEMA_VERSION:
                report.errors.append(
                    f"{pivot_path.name}: expected schema_version={build_lexicons.PIVOT_SCHEMA_VERSION}, "
                    f"got {ver_row}"
                )

            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            for lang in expected_langs:
                table = f"terms_{lang}"
                if table not in tables:
                    report.errors.append(f"{pivot_path.name}: missing table {table}")
                    continue
                count = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                lang_counts[lang] = count
                if count < min_entries:
                    report.errors.append(
                        f"{pivot_path.name}({lang}): entry count {count} is below minimum {min_entries}"
                    )

                bad_pos = [
                    row[0]
                    for row in conn.execute(
                        f"SELECT DISTINCT pos FROM {table} WHERE pos != ''"
                    ).fetchall()
                    if row[0] not in build_lexicons.CANONICAL_POS_TAGS
                ]
                if bad_pos:
                    report.errors.append(
                        f"{pivot_path.name}({lang}): non-canonical POS tag(s): {', '.join(sorted(bad_pos))}"
                    )

                fw_bad = [
                    row[0]
                    for row in conn.execute(f"SELECT term FROM {table}").fetchall()
                    if _FULLWIDTH_DELIM_RE.search(row[0])
                ]
                if fw_bad:
                    report.errors.append(
                        f"{pivot_path.name}({lang}): {len(fw_bad)} headword(s) contain fullwidth delimiters "
                        f"(sample: {', '.join(fw_bad[:5])})"
                    )

                if lang in LATIN_TARGET_LANGS:
                    empty_ipa = [
                        row[0]
                        for row in conn.execute(
                            f"SELECT term FROM {table} WHERE ipa = ''"
                        ).fetchall()
                    ]
                    if empty_ipa:
                        report.errors.append(
                            f"{pivot_path.name}({lang}): {len(empty_ipa)} Latin-target entry(ies) missing IPA "
                            f"(sample: {', '.join(empty_ipa[:5])})"
                        )

                if strict and check_sync:
                    actual_rows = {
                        (r[0], r[1]): (r[2], r[3])
                        for r in conn.execute(
                            f"SELECT folded, lemma_folded, pos, en_gloss FROM {table}"
                        ).fetchall()
                    }
                    if lang == "en":
                        exp_list, _ = build_lexicons._collect_pivot_en_rows(expected_langs)
                    else:
                        exp_list, _ = build_lexicons._collect_pivot_lang_rows(lang)
                    expected_rows = {
                        (r[2], r[4]): (r[6], r[11]) for r in exp_list
                    }
                    if actual_rows != expected_rows:
                        report.errors.append(
                            f"{pivot_path.name}({lang}): compiled pivot table is out of sync with seed data "
                            f"(actual={len(actual_rows)}, expected={len(expected_rows)}); "
                            "run `python tools/build_lexicons.py`"
                        )

            if "pair_overrides" in tables:
                bad_po_pos = [
                    row[0]
                    for row in conn.execute(
                        "SELECT DISTINCT pos FROM pair_overrides WHERE pos != ''"
                    ).fetchall()
                    if row[0] not in build_lexicons.CANONICAL_POS_TAGS
                ]
                if bad_po_pos:
                    report.errors.append(
                        f"{pivot_path.name}(pair_overrides): non-canonical POS tag(s): {', '.join(sorted(bad_po_pos))}"
                    )
                fw_po_bad = [
                    row[0]
                    for row in conn.execute("SELECT term FROM pair_overrides").fetchall()
                    if _FULLWIDTH_DELIM_RE.search(row[0])
                ]
                if fw_po_bad:
                    report.errors.append(
                        f"{pivot_path.name}(pair_overrides): {len(fw_po_bad)} headword(s) contain fullwidth delimiters "
                        f"(sample: {', '.join(fw_po_bad[:5])})"
                    )
                if strict and check_sync:
                    actual_po = {
                        (r[0], r[1], r[2]): (r[3], r[4])
                        for r in conn.execute(
                            "SELECT pair_id, folded, lemma_folded, pos, gloss FROM pair_overrides"
                        ).fetchall()
                    }
                    exp_po_list = build_lexicons._collect_pivot_pair_overrides(frozenset(expected_langs))
                    expected_po = {
                        (r[0], r[2], r[4]): (r[7], r[6]) for r in exp_po_list
                    }
                    if actual_po != expected_po:
                        report.errors.append(
                            f"{pivot_path.name}(pair_overrides): out of sync with seed data "
                            f"(actual={len(actual_po)}, expected={len(expected_po)}); "
                            "run `python tools/build_lexicons.py`"
                        )

            # Verify localized pronunciation notes for non-English bases have no untranslated English prose.
            for lang in expected_langs:
                if lang not in PRONUNCIATION_NOTE_TARGET_LANGS or f"terms_{lang}" not in tables:
                    continue
                sample_terms = [
                    row[0] for row in conn.execute(f"SELECT term FROM terms_{lang}").fetchall()
                ]
                for base_code in expected_langs:
                    if base_code == "en" or base_code == lang:
                        continue
                    base_catalog = CUE_CATALOG.get(base_code, {})
                    en_only_clauses = {
                        en_val.lower()
                        for cue_id, en_val in CUES_EN.items()
                        if base_catalog.get(cue_id, "").lower() != en_val.lower()
                    }
                    en_note_bad: list[str] = []
                    for term in sample_terms:
                        note = deterministic_pronunciation_note(term, lang, base_code=base_code) or ""
                        if not note:
                            continue
                        clauses = [
                            c.strip().lower()
                            for c in _NOTE_CLAUSE_SPLIT_RE.split(note)
                            if c.strip()
                        ]
                        if any(clause in en_only_clauses for clause in clauses):
                            en_note_bad.append(f"{term}->{note}")
                    if en_note_bad:
                        report.errors.append(
                            f"{base_code}-{lang}: {len(en_note_bad)} entry(ies) have untranslated English "
                            f"pronunciation_note prose (sample: {', '.join(en_note_bad[:3])})"
                        )
    except sqlite3.DatabaseError as exc:
        report.errors.append(f"{pivot_path.name}: SQLite error reading pivot DB: {exc}")

    return lang_counts


def run_lexicon_qa(
    lexicons_dir: Path | None = None,
    corpus_path: Path | None = None,
    *,
    strict: bool = False,
    min_entries: int = MIN_ENTRIES_PER_DB,
    min_hit_rate: float = MIN_STARTER_HIT_RATE,
    max_total_bytes: int = MAX_TOTAL_BYTES,
    check_sync: bool = True,
) -> LexiconQAReport:
    """Run lexicon QA checks across compiled databases (pivot.db or per-pair DBs) and starter corpus."""
    lex_dir = Path(lexicons_dir) if lexicons_dir is not None else DEFAULT_LEXICONS_DIR
    corp_dir = Path(corpus_path) if corpus_path is not None else DEFAULT_CORPUS_DIR
    report = LexiconQAReport()

    expected_pairs = list(build_lexicons.DEFAULT_PAIRS)
    pivoted_set = set(_pivoted_pair_ids())
    base_pos_cache: dict[str, dict[str, set[str]]] = {}

    pivot_path = lex_dir / build_lexicons.PIVOT_DB_FILENAME
    pivot_lang_counts: dict[str, int] = {}
    if pivot_path.is_file():
        pivot_lang_counts = _audit_pivot_db(
            pivot_path,
            report,
            strict=strict,
            min_entries=min_entries,
            check_sync=check_sync,
        )

    for pair_id in expected_pairs:
        db_path = lex_dir / f"{pair_id}.db"
        if not db_path.is_file():
            base_code, target_code = pair_id.split("-", 1)
            if base_code in pivot_lang_counts and target_code in pivot_lang_counts:
                report.db_count += 1
                report.entry_counts[pair_id] = pivot_lang_counts[target_code]
                continue
            report.errors.append(f"{pair_id}: missing compiled lexicon database {db_path.name}")
            continue

        report.db_count += 1
        report.total_bytes += db_path.stat().st_size

        try:
            with sqlite3.connect(str(db_path)) as conn:
                ver_row = conn.execute(
                    "SELECT value FROM meta WHERE key = 'schema_version'"
                ).fetchone()
                if ver_row is None or ver_row[0] != build_lexicons.SCHEMA_VERSION:
                    report.errors.append(
                        f"{pair_id}: expected schema_version={build_lexicons.SCHEMA_VERSION}, got {ver_row}"
                    )

                count = int(conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0])
                report.entry_counts[pair_id] = count
                if count < min_entries:
                    report.errors.append(
                        f"{pair_id}: entry count {count} is below minimum {min_entries}"
                    )

                bad_pos = [
                    row[0]
                    for row in conn.execute("SELECT DISTINCT pos FROM entries WHERE pos != ''").fetchall()
                    if row[0] not in build_lexicons.CANONICAL_POS_TAGS
                ]
                if bad_pos:
                    report.errors.append(
                        f"{pair_id}: non-canonical POS tag(s): {', '.join(sorted(bad_pos))}"
                    )

                fw_bad = [
                    row[0]
                    for row in conn.execute("SELECT term FROM entries").fetchall()
                    if _FULLWIDTH_DELIM_RE.search(row[0])
                ]
                if fw_bad:
                    report.errors.append(
                        f"{pair_id}: {len(fw_bad)} headword(s) contain fullwidth delimiters "
                        f"(sample: {', '.join(fw_bad[:5])})"
                    )

                base_code, target_code = pair_id.split("-", 1)
                if target_code in LATIN_TARGET_LANGS:
                    empty_ipa = [
                        row[0]
                        for row in conn.execute("SELECT term FROM entries WHERE ipa = ''").fetchall()
                    ]
                    if empty_ipa:
                        report.errors.append(
                            f"{pair_id}: {len(empty_ipa)} Latin-target entry(ies) missing IPA "
                            f"(sample: {', '.join(empty_ipa[:5])})"
                        )

                if base_code != "en" and target_code in PRONUNCIATION_NOTE_TARGET_LANGS:
                    base_catalog = CUE_CATALOG.get(base_code, {})
                    en_only_clauses = {
                        en_val.lower()
                        for cue_id, en_val in CUES_EN.items()
                        if base_catalog.get(cue_id, "").lower() != en_val.lower()
                    }
                    en_note_bad: list[str] = []
                    for term, note in conn.execute(
                        "SELECT term, pronunciation_note FROM entries WHERE pronunciation_note != ''"
                    ).fetchall():
                        clauses = [
                            c.strip().lower()
                            for c in _NOTE_CLAUSE_SPLIT_RE.split(note)
                            if c.strip()
                        ]
                        if any(clause in en_only_clauses for clause in clauses):
                            en_note_bad.append(f"{term}->{note}")
                    if en_note_bad:
                        report.errors.append(
                            f"{pair_id}: {len(en_note_bad)} entry(ies) have untranslated English "
                            f"pronunciation_note prose (sample: {', '.join(en_note_bad[:3])})"
                        )

                if strict and check_sync:
                    actual_rows = {
                        (r[0], r[1]): (r[2], r[3])
                        for r in conn.execute(
                            "SELECT folded, lemma_folded, pos, gloss FROM entries"
                        ).fetchall()
                    }
                    expected_rows = _expected_seed_snapshot(pair_id)
                    if actual_rows != expected_rows:
                        report.errors.append(
                            f"{pair_id}: compiled DB is out of sync with seed data "
                            f"(actual={len(actual_rows)}, expected={len(expected_rows)}); "
                            "run `python tools/build_lexicons.py`"
                        )
        except sqlite3.DatabaseError as exc:
            report.errors.append(f"{pair_id}: SQLite error reading {db_path.name}: {exc}")
            continue

        if pair_id in pivoted_set:
            offenders = _audit_pivoted_db_pos(pair_id, db_path, base_pos_cache)
            report.wrong_pos_entries.extend(offenders)

    cjk_pairs = [
        pid
        for pid in expected_pairs
        if pid.endswith(("-ja", "-zh", "-ko")) and report.entry_counts.get(pid, 0) >= min_entries
    ]
    if cjk_pairs:
        report.errors.extend(build_lexicons.verify_cjk_reading_aids(lex_dir, cjk_pairs))

    ar_pairs = [
        pid
        for pid in expected_pairs
        if pid.endswith("-ar") and report.entry_counts.get(pid, 0) >= min_entries
    ]
    if ar_pairs:
        report.errors.extend(build_lexicons.verify_arabic_reading_aids(lex_dir, ar_pairs))

    ru_pairs = [
        pid
        for pid in expected_pairs
        if pid.endswith("-ru") and report.entry_counts.get(pid, 0) >= min_entries
    ]
    if ru_pairs:
        report.errors.extend(build_lexicons.verify_russian_reading_aids(lex_dir, ru_pairs))

    if report.wrong_pos_entries:
        sample = ", ".join(
            f"{pid}:{term}({pos})->{gloss}"
            for pid, term, pos, gloss in report.wrong_pos_entries[:5]
        )
        report.errors.append(
            f"found {len(report.wrong_pos_entries)} wrong-POS-only pivoted entries "
            f"(sample: {sample})"
        )

    if report.total_bytes >= max_total_bytes:
        report.errors.append(
            f"total lexicons size {report.total_bytes / (1024 * 1024):.2f} MB "
            f"exceeds limit {max_total_bytes / (1024 * 1024):.1f} MB"
        )

    # Standalone LexiconManager.lookup hit rate across starter lessons for all 42 pairs
    articles_by_pair: dict[str, list[diglot.Article]] = {p.id: [] for p in BUILTIN_PAIRS}
    starter_words_by_lang: dict[str, dict[str, str]] = {}
    fallback_base_words_by_lang: dict[str, dict[str, str]] = {}
    for md_path in sorted(corp_dir.glob("*.md")):
        for art in diglot.parse_file(md_path):
            articles_by_pair.setdefault(art.language_pair, []).append(art)
            art_pair = get_pair(art.language_pair)
            if art_pair is None:
                continue
            for blk in art.blocks:
                for span in blk.spans:
                    if span.lang == art_pair.target.code:
                        prof = art_pair.target
                        bucket = starter_words_by_lang.setdefault(prof.code, {})
                    elif span.lang == art_pair.base.code:
                        prof = art_pair.base
                        bucket = fallback_base_words_by_lang.setdefault(prof.code, {})
                    else:
                        continue
                    for tok in prof.tokenize(span.text):
                        folded = prof.fold(tok)
                        if len(folded) < prof.min_word_length or folded in prof.stopwords:
                            continue
                        bucket.setdefault(folded, tok)
    for lang_code, base_words in fallback_base_words_by_lang.items():
        if not starter_words_by_lang.get(lang_code):
            starter_words_by_lang[lang_code] = base_words

    mgr = LexiconManager(lex_dir)
    try:
        for pair in BUILTIN_PAIRS:
            arts = articles_by_pair.get(pair.id, [])
            unique_words: dict[str, str] = {}
            for art in arts:
                for blk in art.blocks:
                    for span in blk.spans:
                        if span.lang == pair.target.code:
                            for tok in pair.target.tokenize(span.text):
                                folded = pair.target.fold(tok)
                                if (
                                    len(folded) < pair.target.min_word_length
                                    or folded in pair.combined_stopwords
                                ):
                                    continue
                                unique_words.setdefault(folded, tok)
            total = len(unique_words)
            hits = sum(
                1
                for tok in unique_words.values()
                if mgr.lookup(tok, pair=pair) is not None
            )
            rate = hits / max(1, total)
            report.hit_rates[pair.id] = (hits, total, rate)
            report.all_pair_hit_rates[pair.id] = (hits, total, rate)
            if total > 0 and rate < min_hit_rate:
                report.errors.append(
                    f"{pair.id}: standalone LexiconManager hit rate {hits}/{total} "
                    f"({rate:.1%}) is below {min_hit_rate:.0%}"
                )

        builtin_ids = {p.id for p in BUILTIN_PAIRS}
        for pair_id in expected_pairs:
            if pair_id in builtin_ids or report.entry_counts.get(pair_id, 0) < min_entries:
                continue
            _base_c, target_c = pair_id.split("-", 1)
            lang_words = starter_words_by_lang.get(target_c, {})
            if not lang_words:
                continue
            pair = get_pair(pair_id)
            total = len(lang_words)
            hits = sum(1 for tok in lang_words.values() if mgr.lookup(tok, pair=pair) is not None)
            rate = hits / max(1, total)
            report.all_pair_hit_rates[pair_id] = (hits, total, rate)
            threshold = (
                MIN_REVERSED_EN_HIT_RATE
                if target_c == "en"
                else MIN_PIVOTED_HIT_RATES.get(target_c, 0.0)
            )
            if threshold > 0 and rate < threshold:
                report.errors.append(
                    f"{pair_id}: starter-lesson hit rate {hits}/{total} "
                    f"({rate:.1%}) is below {threshold:.0%}"
                )
        _audit_lookup_regressions(mgr, report, min_entries=min_entries)
    finally:
        mgr.close()

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Diglota offline lexicon QA & CI gate")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Enforce seed-to-DB sync and exit non-zero on any QA failure.",
    )
    parser.add_argument(
        "--lexicons",
        type=Path,
        default=DEFAULT_LEXICONS_DIR,
        help="Path to compiled lexicons directory (default: repository lexicons/).",
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=DEFAULT_CORPUS_DIR,
        help="Path to starter corpus directory (default: repository corpus/).",
    )
    args = parser.parse_args(argv)

    report = run_lexicon_qa(args.lexicons, args.corpus, strict=args.strict)

    min_count = min(report.entry_counts.values()) if report.entry_counts else 0
    max_count = max(report.entry_counts.values()) if report.entry_counts else 0
    expected_total = len(build_lexicons.DEFAULT_PAIRS)
    print(
        f"LEXICONS: {report.db_count}/{expected_total} DBs, "
        f"entries min={min_count} max={max_count}, "
        f"total size={report.total_bytes / (1024 * 1024):.2f} MB, "
        f"wrong-POS pivoted={len(report.wrong_pos_entries)}"
    )
    print()
    print("Standalone LexiconManager starter-lesson hit rates:")
    for pair_id, (hits, total, rate) in sorted(report.hit_rates.items()):
        print(f"  [{pair_id:<5}] {hits:>4}/{total:<4} ({rate:.1%})")

    if args.strict:
        print()
        if report.errors:
            print(f"STRICT LEXICON QA FAILED ({len(report.errors)} issue(s)):")
            for err in report.errors:
                print(f"  - {err}")
            return 1
        print(
            f"STRICT LEXICON QA PASSED: all {expected_total} DBs, POS parity, "
            "hit rates, and build sync are valid."
        )
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    raise SystemExit(main())

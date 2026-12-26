"""Compile compact read-only SQLite offline lexicons per language pair.

Supports multiple open-licensed dictionary formats plus Diglota's built-in core
seed vocabulary:

* **Built-in core seed** (default when ``--input`` is omitted): compiles the
  curated high-frequency seed tables in ``tools/lexicon_seed_data.py``.
* **TSV / CSV** (``--format tsv``): ``term<TAB>gloss[<TAB>lemma[<TAB>pos[<TAB>freq_rank]]]``
  (lines starting with ``#`` and header rows are ignored).
* **FreeDict TEI XML** (``--format freedict``): parses ``<entry>`` elements with
  ``<form><orth>``, ``<gramGrp><pos>``, and ``<sense><cit type="trans"><quote>``.
* **Kaikki / Wiktextract JSONL** (``--format kaikki``): parses ``.jsonl`` or
  ``.jsonl.gz`` records with ``word``, ``pos``, and ``senses[].glosses``.

Usage examples::

    python tools/build_lexicons.py
    python tools/build_lexicons.py --pairs en-es,en-fr,ja-ko --output-dir lexicons
    python tools/build_lexicons.py --pairs en-es --input spa-eng.tei --format freedict --max-entries 20000
    python tools/build_lexicons.py --pairs en-ko --input kaikki-ko.jsonl.gz --no-seed
"""

from __future__ import annotations

import argparse
import functools
import gzip
import json
import re
import sqlite3
import sys
from collections.abc import Iterable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

from defusedxml import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "packages" / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from lexicon_seed_data import KOREAN_NATIVE_TERMS, SEED_LEXICONS, TERM_READING_AIDS  # noqa: E402

from app.languages import (  # noqa: E402
    BUILTIN_PROFILES,
    LanguagePair,
    canonical_pair_id,
    create_pair,
    deterministic_ipa,
    deterministic_pronunciation_note,
    get_pair,
)

SCHEMA_VERSION = "2"
CANONICAL_POS_TAGS: frozenset[str] = frozenset(
    {"noun", "verb", "adj", "adv", "prep", "conj", "det", "pron", "num", "part", "intj"}
)
_POS_ALIASES: dict[str, str] = {
    "n": "noun",
    "nn": "noun",
    "noun": "noun",
    "subst": "noun",
    "substantive": "noun",
    "proper noun": "noun",
    "propn": "noun",
    "v": "verb",
    "vb": "verb",
    "verb": "verb",
    "vi": "verb",
    "vt": "verb",
    "aux": "verb",
    "auxiliary": "verb",
    "a": "adj",
    "adj": "adj",
    "adjective": "adj",
    "adv": "adv",
    "adverb": "adv",
    "prep": "prep",
    "preposition": "prep",
    "adp": "prep",
    "postp": "prep",
    "conj": "conj",
    "conjunction": "conj",
    "cconj": "conj",
    "sconj": "conj",
    "det": "det",
    "determiner": "det",
    "art": "det",
    "article": "det",
    "pron": "pron",
    "pronoun": "pron",
    "num": "num",
    "number": "num",
    "numeral": "num",
    "card": "num",
    "part": "part",
    "particle": "part",
    "prt": "part",
    "intj": "intj",
    "interj": "intj",
    "interjection": "intj",
    "excl": "intj",
    "exclamation": "intj",
}


def normalize_pos(pos: str) -> str:
    """Normalize a raw part-of-speech tag into ``CANONICAL_POS_TAGS`` (or ``''``)."""
    raw = " ".join((pos or "").strip().lower().replace(".", "").split())
    if not raw:
        return ""
    if raw in CANONICAL_POS_TAGS:
        return raw
    if raw in _POS_ALIASES:
        return _POS_ALIASES[raw]
    # Handle compound tags like "n, pl" or "verb/noun" by taking the leading token
    head = re.split(r"[,;/|]", raw, maxsplit=1)[0].strip()
    return _POS_ALIASES.get(head, "")


DEFAULT_PAIRS: tuple[str, ...] = tuple(
    f"{base.code}-{target.code}"
    for base in BUILTIN_PROFILES
    for target in BUILTIN_PROFILES
    if base.code != target.code
)

RawEntry = (
    tuple[str, str, str, str, int]
    | tuple[str, str, str, str, int, str, str, str, str]
)  # (term, lemma, pos, gloss, freq_rank[, reading, hanja, ipa, pronunciation_note])


def _unpack_raw_entry(
    entry: RawEntry,
) -> tuple[str, str, str, str, int, str, str, str, str]:
    match entry:
        case (term, lemma, pos, gloss, rank, reading, hanja, ipa, pron_note):
            return (term, lemma, pos, gloss, rank, reading, hanja, ipa, pron_note)
        case (term, lemma, pos, gloss, rank):
            return (term, lemma, pos, gloss, rank, "", "", "", "")


def _resolve_pair(pair_id: str) -> LanguagePair:
    canonical = canonical_pair_id(pair_id)
    pair = get_pair(canonical)
    if pair is not None:
        return pair
    if "-" in canonical:
        base_code, target_code = canonical.split("-", 1)
        return create_pair(base_code, target_code)
    raise ValueError(f"unknown language pair: {pair_id!r}")


def _clean_gloss(text: str, *, max_len: int = 120) -> str:
    cleaned = " ".join((text or "").strip().split())
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip(" ,;:") + "…"
    return cleaned


def iter_tsv_entries(path: Path) -> Iterator[RawEntry]:
    """Yield entries from a TSV file: term, gloss[, lemma[, pos[, freq_rank]]]."""
    with path.open("r", encoding="utf-8") as fh:
        rank = 0
        for line_no, raw in enumerate(fh, start=1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            term = parts[0].strip()
            gloss = _clean_gloss(parts[1])
            if line_no == 1 and term.lower() in ("term", "word", "headword"):
                continue
            if not term or not gloss:
                continue
            lemma = parts[2].strip() if len(parts) >= 3 and parts[2].strip() else term
            pos = normalize_pos(parts[3]) if len(parts) >= 4 else ""
            rank += 1
            freq_rank = rank
            if len(parts) >= 5 and parts[4].strip():
                try:
                    freq_rank = int(parts[4].strip())
                except ValueError:
                    freq_rank = rank
            yield (term, lemma, pos, gloss, freq_rank)


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def iter_freedict_entries(path: Path) -> Iterator[RawEntry]:
    """Yield entries from a FreeDict TEI XML file."""
    rank = 0
    for _event, elem in ET.iterparse(path, events=("end",)):
        if _local_tag(elem.tag) != "entry":
            continue
        orths: list[str] = []
        pos = ""
        quotes: list[str] = []
        for child in elem.iter():
            tag = _local_tag(child.tag)
            text = (child.text or "").strip()
            if not text:
                continue
            if tag == "orth":
                orths.append(text)
            elif tag == "pos" and not pos:
                pos = normalize_pos(text)
            elif tag == "quote":
                quotes.append(text)
        if orths and quotes:
            term = orths[0]
            gloss = _clean_gloss(", ".join(dict.fromkeys(quotes[:2])))
            if term and gloss:
                rank += 1
                yield (term, term, pos, gloss, rank)
        elem.clear()


def iter_kaikki_entries(path: Path) -> Iterator[RawEntry]:
    """Yield entries from a Kaikki / Wiktextract JSONL (or .jsonl.gz) dump."""
    opener = gzip.open if path.suffix == ".gz" else open
    rank = 0
    with opener(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            term = str(record.get("word") or "").strip()
            if not term:
                continue
            pos = normalize_pos(str(record.get("pos") or ""))
            senses = record.get("senses") or []
            gloss = ""
            for sense in senses:
                if not isinstance(sense, dict):
                    continue
                glosses = sense.get("glosses") or sense.get("raw_glosses") or []
                if glosses:
                    gloss = _clean_gloss(str(glosses[0]))
                    if gloss:
                        break
            if not gloss:
                continue
            rank += 1
            yield (term, term, pos, gloss, rank)


def detect_format(path: Path, explicit: str) -> str:
    if explicit != "auto":
        return explicit
    name = path.name.lower()
    if name.endswith(".tei") or name.endswith(".xml"):
        return "freedict"
    if name.endswith(".jsonl") or name.endswith(".jsonl.gz") or name.endswith(".json"):
        return "kaikki"
    return "tsv"


def iter_external_entries(path: Path, fmt: str = "auto") -> Iterator[RawEntry]:
    resolved = detect_format(path, fmt)
    if resolved == "freedict":
        yield from iter_freedict_entries(path)
    elif resolved == "kaikki":
        yield from iter_kaikki_entries(path)
    elif resolved == "tsv":
        yield from iter_tsv_entries(path)
    else:
        raise ValueError(f"unsupported dictionary format: {resolved!r}")


_PAREN_RE = re.compile(r"\s*\([^)]*\)")
_SPLIT_GLOSS_RE = re.compile(r"[,;、]+")
_CLEAN_EN_HEADWORD_RE = re.compile(r"^[A-Za-z][A-Za-z' -]*$")


def _extract_gloss_keys(gloss: str, *, english: bool = False) -> list[str]:
    """Split a gloss into clean, unambiguous candidate headwords or pivot keys."""
    stripped = _PAREN_RE.sub("", gloss or "").strip()
    if not stripped:
        return []
    keys: list[str] = []
    seen: set[str] = set()
    for part in _SPLIT_GLOSS_RE.split(stripped):
        cand = " ".join(part.strip().split())
        if not cand or "..." in cand or "…" in cand or "/" in cand or "〜" in cand:
            continue
        if english:
            if cand.lower().startswith("to ") and len(cand) > 3:
                cand = cand[3:].strip()
            if not cand or len(cand) > 24 or len(cand.split()) > 2:
                continue
            if not _CLEAN_EN_HEADWORD_RE.match(cand):
                continue
            norm = cand.lower()
            if norm not in seen:
                seen.add(norm)
                keys.append(norm)
        else:
            if len(cand) > 20 or len(cand.split()) > 2:
                continue
            if cand not in seen:
                seen.add(cand)
                keys.append(cand)
    return keys


def _synthesize_reverse_entries(source_pair_id: str, *, target_is_english: bool) -> list[RawEntry]:
    """Invert a curated seed lexicon (e.g. en-X -> X-en or ja-ko -> ko-ja)."""
    rows = SEED_LEXICONS.get(source_pair_id, ())
    if not rows:
        return []
    grouped: dict[str, tuple[str, list[str], int]] = {}
    for rank, (term, lemma, raw_pos, gloss) in enumerate(rows, start=1):
        pos = normalize_pos(raw_pos)
        display_gloss = lemma or term
        if not display_gloss:
            continue
        for head in _extract_gloss_keys(gloss, english=target_is_english):
            if head not in grouped:
                grouped[head] = (pos, [display_gloss], rank)
            else:
                g_pos, translations, g_rank = grouped[head]
                if display_gloss not in translations and len(translations) < 3:
                    translations.append(display_gloss)
                if not g_pos and pos:
                    grouped[head] = (pos, translations, g_rank)
    out: list[RawEntry] = []
    for head, (pos, translations, rank) in sorted(grouped.items(), key=lambda kv: (kv[1][2], kv[0])):
        out.append((head, head, pos, _clean_gloss(", ".join(translations)), rank))
    return out


def _synthesize_english_pivot_entries(base_code: str, target_code: str) -> list[RawEntry]:
    """Synthesize base-target entries by pivoting through shared English glosses with strict POS parity."""
    base_rows = SEED_LEXICONS.get(f"en-{base_code}", ())
    target_rows = SEED_LEXICONS.get(f"en-{target_code}", ())
    if not base_rows or not target_rows:
        return []

    # Map (normalized English key, canonical POS) -> list of (base_display, rank)
    en_to_base: dict[tuple[str, str], list[tuple[str, int]]] = {}
    for rank, (term, lemma, raw_pos, gloss) in enumerate(base_rows, start=1):
        b_pos = normalize_pos(raw_pos)
        if not b_pos:
            continue
        display = lemma or term
        if not display:
            continue
        for en_key in _extract_gloss_keys(gloss, english=True):
            bucket = en_to_base.setdefault((en_key, b_pos), [])
            if all(existing[0] != display for existing in bucket):
                bucket.append((display, rank))

    synthesized: list[RawEntry] = []
    for t_rank, (t_term, t_lemma, raw_t_pos, t_gloss) in enumerate(target_rows, start=1):
        t_pos = normalize_pos(raw_t_pos)
        if not t_pos:
            continue
        en_keys = _extract_gloss_keys(t_gloss, english=True)
        if not en_keys:
            continue
        matches: list[tuple[int, str]] = []  # (b_rank, base_display)
        seen_base: set[str] = set()
        for en_key in en_keys:
            for b_display, b_rank in en_to_base.get((en_key, t_pos), ()):
                if b_display in seen_base:
                    continue
                seen_base.add(b_display)
                matches.append((b_rank, b_display))
        if not matches:
            continue
        matches.sort(key=lambda item: (item[0], item[1]))
        top_glosses = [m[1] for m in matches[:3]]
        best_rank = t_rank + matches[0][0]
        synthesized.append((t_term, t_lemma or t_term, t_pos, _clean_gloss(", ".join(top_glosses)), best_rank))
    synthesized.sort(key=lambda row: (row[4], row[0]))
    return synthesized


def iter_seed_entries(pair_id: str) -> Iterator[RawEntry]:
    canonical = canonical_pair_id(pair_id)
    if canonical in SEED_LEXICONS:
        for idx, (term, lemma, raw_pos, gloss) in enumerate(SEED_LEXICONS[canonical], start=1):
            yield (term, lemma or term, normalize_pos(raw_pos), _clean_gloss(gloss), idx)
        return

    if "-" not in canonical:
        return
    base_code, target_code = canonical.split("-", 1)
    reverse_id = f"{target_code}-{base_code}"

    seen_terms: set[str] = set()
    rank_counter = 0

    if reverse_id in SEED_LEXICONS:
        for raw_entry in _synthesize_reverse_entries(
            reverse_id, target_is_english=(target_code == "en")
        ):
            term, lemma, pos, gloss, _rank, reading, hanja, ipa, pron_note = _unpack_raw_entry(raw_entry)
            rank_counter += 1
            seen_terms.add(term.lower())
            if reading or hanja or ipa or pron_note:
                yield (term, lemma, pos, gloss, rank_counter, reading, hanja, ipa, pron_note)
            else:
                yield (term, lemma, pos, gloss, rank_counter)

    if base_code != "en" and target_code != "en":
        for raw_entry in _synthesize_english_pivot_entries(base_code, target_code):
            term, lemma, pos, gloss, _rank, reading, hanja, ipa, pron_note = _unpack_raw_entry(raw_entry)
            if term.lower() in seen_terms:
                continue
            rank_counter += 1
            seen_terms.add(term.lower())
            if reading or hanja or ipa or pron_note:
                yield (term, lemma, pos, gloss, rank_counter, reading, hanja, ipa, pron_note)
            else:
                yield (term, lemma, pos, gloss, rank_counter)


def _seed_source_label(pair_id: str) -> str:
    canonical = canonical_pair_id(pair_id)
    if canonical in SEED_LEXICONS:
        return "diglota-core-seed"
    if "-" not in canonical:
        return "diglota-core-seed"
    base_code, target_code = canonical.split("-", 1)
    reverse_id = f"{target_code}-{base_code}"
    if reverse_id in SEED_LEXICONS and (base_code == "en" or target_code == "en"):
        return f"diglota-reverse-seed:{reverse_id}"
    if reverse_id in SEED_LEXICONS:
        return f"diglota-reverse-pivot-seed:{reverse_id}"
    return "diglota-pivot-seed:en"


_KANJI_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf々]")
_PURE_KANJI_2PLUS_RE = re.compile(r"^[\u4e00-\u9fff\u3400-\u4dbf々]{2,}$")


def _is_native_korean(term: str, lemma: str) -> bool:
    return term in KOREAN_NATIVE_TERMS or lemma in KOREAN_NATIVE_TERMS


def _derive_ja_ko_hanja_from_gloss(term: str, lemma: str, gloss: str) -> str:
    """Derive Korean hanja from a pure 2+ kanji Japanese gloss for Sino-Korean terms."""
    clean_gloss = (gloss or "").strip()
    if not clean_gloss or not _PURE_KANJI_2PLUS_RE.match(clean_gloss):
        return ""
    if _is_native_korean(term, lemma):
        return ""
    # Sino-Korean words map 1:1 from Hangul syllables to Hanja characters.
    if len(clean_gloss) not in (len(term), len(lemma)):
        return ""
    return clean_gloss


@functools.lru_cache(maxsize=1)
def _propagated_ko_hanja_map() -> dict[str, str]:
    """Build a Korean hanja lookup propagated from ja-ko seed entries."""
    propagated: dict[str, str] = {}
    ko_map = TERM_READING_AIDS.get("ko") or {}
    for raw_entry in iter_seed_entries("ja-ko"):
        term, lemma, _pos, gloss, _rank, _reading, hanja, _ipa, _pron = _unpack_raw_entry(raw_entry)
        clean_term = (term or "").strip()
        clean_lemma = (lemma or clean_term).strip()
        if not clean_term or _is_native_korean(clean_term, clean_lemma):
            continue
        resolved = (
            hanja
            or ko_map.get(clean_term)
            or ko_map.get(clean_lemma)
            or _derive_ja_ko_hanja_from_gloss(clean_term, clean_lemma, gloss)
        )
        if resolved:
            propagated.setdefault(clean_term, resolved)
            if clean_lemma:
                propagated.setdefault(clean_lemma, resolved)
    return propagated


def _resolve_reading_aids(
    target_code: str,
    term: str,
    lemma: str,
    reading: str,
    hanja: str,
    ipa: str,
    pronunciation_note: str,
    *,
    gloss: str = "",
    base_code: str = "",
) -> tuple[str, str, str, str]:
    """Fill missing reading-aid fields from curated term maps, gloss derivation, and IPA."""
    code = (target_code or "").strip().lower()
    base = (base_code or "").strip().lower()
    lang_map = TERM_READING_AIDS.get(code)
    if lang_map:
        if code == "ja" and not _KANJI_RE.search(term):
            aid_val = ""
        else:
            aid_val = lang_map.get(term) or lang_map.get(lemma) or ""
        if aid_val:
            if code == "ko":
                if not hanja:
                    hanja = aid_val
            elif not reading:
                reading = aid_val
    if code == "ko" and not hanja and not _is_native_korean(term, lemma):
        if base in ("ja", "") and gloss:
            hanja = _derive_ja_ko_hanja_from_gloss(term, lemma, gloss)
        if not hanja:
            prop_map = _propagated_ko_hanja_map()
            hanja = prop_map.get(term) or prop_map.get(lemma) or ""
    if not ipa:
        ipa = deterministic_ipa(term, code) or ""
    if not pronunciation_note:
        pronunciation_note = deterministic_pronunciation_note(term, code) or ""
    return reading.strip(), hanja.strip(), ipa.strip(), pronunciation_note.strip()


def compile_lexicon_db(
    pair: LanguagePair,
    entries: Iterable[RawEntry],
    output_path: Path,
    *,
    max_entries: int = 20000,
    source_label: str = "diglota-core-seed",
) -> int:
    """Compile normalized, frequency-ranked entries into a compact SQLite DB."""
    target = pair.target
    deduped: dict[
        tuple[str, str],
        tuple[str, str, str, str, str, str, str, int, str, str, str, str],
    ] = {}

    for raw_row in entries:
        term, lemma, pos, gloss, freq_rank, reading, hanja, ipa, pron_note = _unpack_raw_entry(raw_row)
        clean_term = (term or "").strip()
        clean_lemma = (lemma or clean_term).strip()
        clean_gloss = _clean_gloss(gloss)
        if not clean_term or not clean_gloss:
            continue
        folded = target.fold(clean_term)
        lemma_folded = target.fold(clean_lemma)
        if not folded:
            continue
        stem = target.stem(clean_term)
        clean_reading, clean_hanja, clean_ipa, clean_pron = _resolve_reading_aids(
            target.code,
            clean_term,
            clean_lemma,
            reading or "",
            hanja or "",
            ipa or "",
            pron_note or "",
            gloss=clean_gloss,
            base_code=pair.base.code,
        )
        key = (folded, lemma_folded)
        existing = deduped.get(key)
        if existing is None or freq_rank < existing[7]:
            deduped[key] = (
                clean_term,
                folded,
                clean_lemma,
                lemma_folded,
                stem,
                clean_gloss,
                normalize_pos(pos or ""),
                int(freq_rank),
                clean_reading,
                clean_hanja,
                clean_ipa,
                clean_pron,
            )

    ranked = sorted(deduped.values(), key=lambda row: (row[7], row[1], row[3]))
    if max_entries > 0:
        ranked = ranked[:max_entries]

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".db.tmp")
    tmp_path.unlink(missing_ok=True)

    conn = sqlite3.connect(str(tmp_path))
    try:
        conn.executescript(
            """
            PRAGMA journal_mode = OFF;
            PRAGMA synchronous = OFF;
            CREATE TABLE meta (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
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
            );
            """
        )
        conn.executemany(
            """
            INSERT INTO entries (
                term, folded, lemma, lemma_folded, stem, gloss, pos, freq_rank,
                reading, hanja, ipa, pronunciation_note
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ranked,
        )
        conn.executescript(
            """
            CREATE INDEX idx_entries_folded ON entries(folded, freq_rank);
            CREATE INDEX idx_entries_lemma_folded ON entries(lemma_folded, freq_rank);
            CREATE INDEX idx_entries_stem ON entries(stem, freq_rank);
            """
        )
        now = datetime.now(UTC).isoformat()
        conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            [
                ("schema_version", SCHEMA_VERSION),
                ("pair_id", pair.id),
                ("entry_count", str(len(ranked))),
                ("source", source_label),
                ("built_at", now),
            ],
        )
        conn.commit()
        conn.execute("ANALYZE")
        conn.execute("VACUUM")
        conn.commit()
    finally:
        conn.close()

    tmp_path.replace(output_path)
    return len(ranked)


def build_pair_lexicon(
    pair_id: str,
    output_dir: Path,
    *,
    input_path: Path | None = None,
    fmt: str = "auto",
    include_seed: bool = True,
    max_entries: int = 20000,
) -> tuple[Path, int]:
    """Build a single pair's SQLite lexicon database and return ``(path, count)``."""
    pair = _resolve_pair(pair_id)
    combined: list[RawEntry] = []
    sources: list[str] = []

    if include_seed:
        seed_rows = list(iter_seed_entries(pair.id))
        if seed_rows:
            combined.extend(seed_rows)
            sources.append(_seed_source_label(pair.id))

    if input_path is not None:
        offset = len(combined)
        ext_rows: list[RawEntry] = []
        for raw_entry in iter_external_entries(input_path, fmt=fmt):
            term, lemma, pos, gloss, rank, reading, hanja, ipa, pron_note = _unpack_raw_entry(raw_entry)
            if reading or hanja or ipa or pron_note:
                ext_rows.append((term, lemma, pos, gloss, rank + offset, reading, hanja, ipa, pron_note))
            else:
                ext_rows.append((term, lemma, pos, gloss, rank + offset))
        combined.extend(ext_rows)
        sources.append(input_path.name)

    output_path = Path(output_dir) / f"{pair.id}.db"
    count = compile_lexicon_db(
        pair,
        combined,
        output_path,
        max_entries=max_entries,
        source_label="+".join(sources) or "empty",
    )
    return output_path, count


def verify_cjk_reading_aids(
    lexicons_dir: Path,
    pairs: Sequence[str] | None = None,
) -> list[str]:
    """Verify CJK/Korean compiled DBs have no missing kanji/hanzi readings or derivable ja-ko hanja."""
    target_pairs = list(pairs) if pairs is not None else [
        p for p in DEFAULT_PAIRS if p.endswith(("-ja", "-zh", "-ko"))
    ]
    errors: list[str] = []
    for pair_id in target_pairs:
        db_path = Path(lexicons_dir) / f"{pair_id}.db"
        if not db_path.is_file():
            errors.append(f"{pair_id}: missing database {db_path}")
            continue
        with sqlite3.connect(str(db_path)) as conn:
            rows = conn.execute(
                "SELECT term, lemma, gloss, reading, hanja FROM entries"
            ).fetchall()
        if pair_id.endswith("-ja"):
            missing = [t for t, _l, _g, r, _h in rows if _KANJI_RE.search(t) and not r]
            if missing:
                errors.append(
                    f"{pair_id}: {len(missing)} kanji entries missing reading "
                    f"(sample: {', '.join(missing[:5])})"
                )
            suffix_mismatches = []
            for t, _l, _g, r, _h in rows:
                if not r:
                    continue
                m = re.search(r"([ぁ-んァ-ヶー]+)$", t)
                if m:
                    suf = "".join(
                        chr(ord(c) - 0x60) if 0x30A1 <= ord(c) <= 0x30F6 else c
                        for c in m.group(1)
                    )
                    norm_r = "".join(
                        chr(ord(c) - 0x60) if 0x30A1 <= ord(c) <= 0x30F6 else c
                        for c in r
                    )
                    if not norm_r.endswith(suf):
                        suffix_mismatches.append(f"{t}->{r}")
            if suffix_mismatches:
                errors.append(
                    f"{pair_id}: {len(suffix_mismatches)} entries have mismatched trailing kana reading "
                    f"(sample: {', '.join(suffix_mismatches[:5])})"
                )
        elif pair_id.endswith("-zh"):
            missing = [t for t, _l, _g, r, _h in rows if _KANJI_RE.search(t) and not r]
            if missing:
                errors.append(
                    f"{pair_id}: {len(missing)} hanzi entries missing reading "
                    f"(sample: {', '.join(missing[:5])})"
                )
        elif pair_id == "ja-ko":
            missing_derivable = [
                f"{term}({gloss})"
                for term, lemma, gloss, _r, hanja in rows
                if not hanja and _derive_ja_ko_hanja_from_gloss(term, lemma, gloss)
            ]
            if missing_derivable:
                errors.append(
                    f"{pair_id}: {len(missing_derivable)} derivable pure-kanji gloss entries "
                    f"missing hanja (sample: {', '.join(missing_derivable[:5])})"
                )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compile compact read-only SQLite offline lexicons per language pair."
    )
    parser.add_argument(
        "--pairs",
        default=",".join(DEFAULT_PAIRS),
        help="Comma-separated language pair IDs to build (default: all ordered built-in profile pairs).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "lexicons",
        help="Destination directory for <pair>.db files (default: lexicons/).",
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        help="Optional external dictionary file (TSV, FreeDict TEI XML, or Kaikki JSONL/.gz).",
    )
    parser.add_argument(
        "--format",
        choices=("auto", "tsv", "freedict", "kaikki"),
        default="auto",
        help="Format of --input file (default: auto).",
    )
    parser.add_argument(
        "--max-entries",
        type=int,
        default=20000,
        help="Maximum frequency-ranked entries per pair database (default: 20000).",
    )
    parser.add_argument(
        "--no-seed",
        action="store_true",
        help="Do not include built-in core seed entries when compiling --input.",
    )
    parser.add_argument(
        "--verify-aids",
        action="store_true",
        help="Verify built CJK/Korean lexicons have complete kanji/hanzi readings and ja-ko hanja.",
    )
    args = parser.parse_args(argv)

    pair_ids = [p.strip() for p in args.pairs.split(",") if p.strip()]
    if args.input is not None and len(pair_ids) != 1:
        parser.error("--input requires a single pair in --pairs")

    for pair_id in pair_ids:
        db_path, count = build_pair_lexicon(
            pair_id,
            args.output_dir,
            input_path=args.input,
            fmt=args.format,
            include_seed=not args.no_seed,
            max_entries=args.max_entries,
        )
        size_kb = db_path.stat().st_size / 1024
        print(f"built {db_path} ({count} entries, {size_kb:.1f} KB)")

    if args.verify_aids:
        cjk_pairs = [p for p in pair_ids if p.endswith(("-ja", "-zh", "-ko"))]
        aid_errors = verify_cjk_reading_aids(args.output_dir, cjk_pairs)
        if aid_errors:
            for err in aid_errors:
                print(f"ERROR: {err}", file=sys.stderr)
            return 1
        print(f"verified CJK/Korean reading aids across {len(cjk_pairs)} database(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

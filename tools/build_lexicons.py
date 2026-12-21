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
import gzip
import json
import sqlite3
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "packages" / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.languages import LanguagePair, canonical_pair_id, create_pair, get_pair  # noqa: E402
from lexicon_seed_data import SEED_LEXICONS  # noqa: E402

SCHEMA_VERSION = "1"
DEFAULT_PAIRS = ("en-es", "en-fr", "ja-ko")

RawEntry = tuple[str, str, str, str, int]  # (term, lemma, pos, gloss, freq_rank)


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
            pos = parts[3].strip() if len(parts) >= 4 else ""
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
                pos = text.lower()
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
            pos = str(record.get("pos") or "").strip().lower()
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


def iter_seed_entries(pair_id: str) -> Iterator[RawEntry]:
    canonical = canonical_pair_id(pair_id)
    for idx, (term, lemma, pos, gloss) in enumerate(SEED_LEXICONS.get(canonical, ()), start=1):
        yield (term, lemma or term, pos, _clean_gloss(gloss), idx)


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
    deduped: dict[tuple[str, str], tuple[str, str, str, str, str, str, str, int]] = {}

    for term, lemma, pos, gloss, freq_rank in entries:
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
                (pos or "").strip(),
                int(freq_rank),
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
                id           INTEGER PRIMARY KEY,
                term         TEXT NOT NULL,
                folded       TEXT NOT NULL,
                lemma        TEXT NOT NULL,
                lemma_folded TEXT NOT NULL,
                stem         TEXT NOT NULL,
                gloss        TEXT NOT NULL,
                pos          TEXT NOT NULL DEFAULT '',
                freq_rank    INTEGER NOT NULL DEFAULT 999999
            );
            """
        )
        conn.executemany(
            """
            INSERT INTO entries (term, folded, lemma, lemma_folded, stem, gloss, pos, freq_rank)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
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
        now = datetime.now(timezone.utc).isoformat()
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
            sources.append("diglota-core-seed")

    if input_path is not None:
        offset = len(combined)
        ext_rows = [
            (term, lemma, pos, gloss, rank + offset)
            for term, lemma, pos, gloss, rank in iter_external_entries(input_path, fmt=fmt)
        ]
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compile compact read-only SQLite offline lexicons per language pair."
    )
    parser.add_argument(
        "--pairs",
        default=",".join(DEFAULT_PAIRS),
        help="Comma-separated language pair IDs to build (default: en-es,en-fr,ja-ko).",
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

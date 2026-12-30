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

from lexicon_seed_concepts import (  # noqa: E402
    build_backbone_term_concepts,
    iter_aligned_backbone_concepts,
    normalize_en_concept_key,
)
from lexicon_seed_data import (  # noqa: E402
    COMPOSED_SEED_LEXICONS,
    CONCEPT_BACKBONE,
    KOREAN_NATIVE_TERMS,
    SEED_LEXICONS,
    TERM_READING_AIDS,
    TERM_READING_AIDS_BY_POS,
)

from app.languages import (  # noqa: E402
    BUILTIN_PROFILES,
    LanguagePair,
    arabic_has_tashkeel,
    arabic_transliterate,
    canonical_pair_id,
    create_pair,
    deterministic_ipa,
    deterministic_pronunciation_note,
    get_pair,
    get_profile,
    normalize_ipa,
)
from app.languages.phonetics.ar import ARABIC_LETTER_RE  # noqa: E402
from app.languages.phonetics.ru import RU_WORD_RE, russian_stress_aid  # noqa: E402

SCHEMA_VERSION = "2"
PIVOT_DB_FILENAME = "pivot.db"
PIVOT_SCHEMA_VERSION = "3"
_VALID_LANG_CODE_RE = re.compile(r"^[a-z]{2,3}$")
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


SEED_PROFILE_CODES: frozenset[str] = frozenset(
    code for pair_id in SEED_LEXICONS for code in pair_id.split("-", 1)
)
DEFAULT_PAIRS: tuple[str, ...] = tuple(
    f"{base.code}-{target.code}"
    for base in BUILTIN_PROFILES
    for target in BUILTIN_PROFILES
    if base.code != target.code
    and base.code in SEED_PROFILE_CODES
    and target.code in SEED_PROFILE_CODES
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
        return create_pair(base_code, target_code, register=False)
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


_PAREN_RE = re.compile(r"\s*(?:\([^)]*\)|（[^）]*）)")
_PAREN_CAPTURE_RE = re.compile(r"(?:\(([^)]*)\)|（([^）]*)）)")
_GRAMMATICAL_PAREN_RE = re.compile(
    r"^(?:fem|masc|neut|pl|sg|acc|dat|gen|nom|prep\.|subj|inf|imp|past|pres|fut|"
    r"1st|2nd|3rd|formal|informal|lit|fig|coll|pol|hon|hum|particle|topic)[./\s\w]*$",
    re.I,
)
_SPLIT_GLOSS_RE = re.compile(r"[,;、；]+")
_CLEAN_EN_HEADWORD_RE = re.compile(r"^[A-Za-z][A-Za-z' -]*$")

# Ambiguous polysemous English keys that must not pivot-match without a matching
# parenthetical sense qualifier or secondary gloss key agreement.
_POLYSEMOUS_PIVOT_KEYS: frozenset[tuple[str, str]] = frozenset({
    ("time", "noun"),
    ("story", "noun"),
    ("wood", "noun"),
    ("change", "noun"),
    ("rest", "noun"),
    ("light", "noun"),
    ("light", "adj"),
    ("right", "noun"),
    ("right", "adj"),
    ("spring", "noun"),
    ("bank", "noun"),
    ("letter", "noun"),
    ("play", "noun"),
    ("match", "noun"),
    ("state", "noun"),
    ("glass", "noun"),
    ("table", "noun"),
    ("line", "noun"),
    ("point", "noun"),
    ("order", "noun"),
    ("figure", "noun"),
    ("ground", "noun"),
    ("course", "noun"),
    ("case", "noun"),
    ("kind", "noun"),
    ("kind", "adj"),
    ("well", "noun"),
    ("bill", "noun"),
    ("note", "noun"),
    ("space", "noun"),
    ("date", "noun"),
    ("train", "noun"),
    ("bat", "noun"),
    ("bark", "noun"),
    ("ring", "noun"),
    ("tie", "noun"),
    ("watch", "noun"),
    ("party", "noun"),
    ("plant", "noun"),
    ("seal", "noun"),
    ("board", "noun"),
    ("club", "noun"),
    ("second", "noun"),
    ("second", "adj"),
    ("mean", "adj"),
    ("fair", "adj"),
    ("fine", "adj"),
    ("flat", "noun"),
    ("flat", "adj"),
    ("race", "noun"),
    ("rock", "noun"),
    ("scale", "noun"),
    ("suit", "noun"),
    ("wave", "noun"),
})


def _extract_pivot_keys(gloss: str) -> list[tuple[str, str]]:
    """Extract ``(bare_en_key, sense_qualifier)`` pairs, retaining non-grammatical parens."""
    if not gloss:
        return []
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for raw_part in _SPLIT_GLOSS_RE.split(gloss):
        quals: list[str] = []
        for g1, g2 in _PAREN_CAPTURE_RE.findall(raw_part):
            q = " ".join((g1 or g2 or "").strip().lower().split())
            if q and not _GRAMMATICAL_PAREN_RE.match(q):
                quals.append(q)
        stripped = _PAREN_RE.sub("", raw_part).strip()
        cand = " ".join(stripped.split())
        if not cand or "..." in cand or "…" in cand or "/" in cand or "〜" in cand:
            continue
        if cand.lower().startswith("to ") and len(cand) > 3:
            cand = cand[3:].strip()
        if not cand or len(cand) > 24 or len(cand.split()) > 2:
            continue
        if not _CLEAN_EN_HEADWORD_RE.match(cand):
            continue
        item = (cand.lower(), " ".join(quals))
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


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
    term_rank_pos: dict[tuple[str, str], tuple[str, int]] = {}
    for rank, (term, lemma, raw_pos, gloss) in enumerate(rows, start=1):
        pos = normalize_pos(raw_pos)
        display_gloss = lemma or term
        if not display_gloss:
            continue
        if pos:
            term_rank_pos.setdefault((display_gloss.lower(), pos), (display_gloss, rank))
            if term:
                term_rank_pos.setdefault((term.lower(), pos), (display_gloss, rank))
        for head in _extract_gloss_keys(gloss, english=target_is_english):
            if head not in grouped:
                grouped[head] = (pos, [display_gloss], rank)
            else:
                g_pos, translations, g_rank = grouped[head]
                if display_gloss not in translations and len(translations) < 3:
                    translations.append(display_gloss)
                if not g_pos and pos:
                    grouped[head] = (pos, translations, g_rank)

    # Recover aligned English headwords from concept backbone entries whose source term
    # is present in the seed table (e.g. multi-sense terms deduplicated during seed merge).
    if target_is_english and source_pair_id.startswith("en-"):
        src_lang = source_pair_id.split("-", 1)[1]
        for _cid, pos, terms in iter_aligned_backbone_concepts(CONCEPT_BACKBONE):
            src_term = terms.get(src_lang, "").strip()
            if not src_term:
                continue
            hit = term_rank_pos.get((src_term.lower(), pos))
            if hit is None:
                continue
            display_gloss, rank = hit
            for head in _extract_gloss_keys(terms.get("en", ""), english=True):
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
    """Synthesize base-target entries via canonical concept IDs and normalized English keys with strict POS parity."""
    base_rows = SEED_LEXICONS.get(f"en-{base_code}", ())
    target_rows = SEED_LEXICONS.get(f"en-{target_code}", ())
    if not base_rows or not target_rows:
        return []

    base_allowed: dict[tuple[str, str], tuple[str, int]] = {}
    en_qual_to_base: dict[tuple[str, str], list[tuple[str, int]]] = {}
    en_exact_to_base: dict[tuple[str, str], list[tuple[str, int]]] = {}
    en_norm_to_base: dict[tuple[str, str], list[tuple[str, int]]] = {}
    base_gloss_keys: dict[tuple[str, str], set[str]] = {}
    for rank, (term, lemma, raw_pos, gloss) in enumerate(base_rows, start=1):
        b_pos = normalize_pos(raw_pos)
        if not b_pos:
            continue
        display = lemma or term
        if not display:
            continue
        base_allowed.setdefault((display.lower(), b_pos), (display, rank))
        if term:
            base_allowed.setdefault((term.lower(), b_pos), (display, rank))
        b_key_set = base_gloss_keys.setdefault((display, b_pos), set())
        for en_key, qual in _extract_pivot_keys(gloss):
            if qual:
                qual_key = f"{en_key} ({qual})"
                qual_bucket = en_qual_to_base.setdefault((qual_key, b_pos), [])
                if all(existing[0] != display for existing in qual_bucket):
                    qual_bucket.append((display, rank))
                b_key_set.add(qual_key)
                continue
            b_key_set.add(en_key)
            exact_bucket = en_exact_to_base.setdefault((en_key, b_pos), [])
            if all(existing[0] != display for existing in exact_bucket):
                exact_bucket.append((display, rank))
            norm_key = normalize_en_concept_key(en_key, b_pos)
            if norm_key:
                b_key_set.add(norm_key)
                norm_bucket = en_norm_to_base.setdefault((norm_key, b_pos), [])
                if all(existing[0] != display for existing in norm_bucket):
                    norm_bucket.append((display, rank))

    _base_term_cids, base_cid_to_terms = build_backbone_term_concepts(
        CONCEPT_BACKBONE, base_code, base_allowed
    )
    cid_to_base: dict[tuple[str, str], list[tuple[str, int]]] = {}
    for (cid, b_pos), terms in base_cid_to_terms.items():
        bucket = cid_to_base.setdefault((cid, b_pos), [])
        for b_term in terms:
            hit = base_allowed.get((b_term.lower(), b_pos))
            if hit is None:
                continue
            display, rank = hit
            if all(existing[0] != display for existing in bucket):
                bucket.append((display, rank))

    # Index target-language rows for backbone concept lookup and lemma fallback.
    target_allowed: dict[tuple[str, str], bool] = {}
    target_lemma_keys: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for t_term, t_lemma, raw_t_pos, t_gloss in target_rows:
        t_pos = normalize_pos(raw_t_pos)
        if not t_pos:
            continue
        clean_lemma = t_lemma or t_term
        if t_term:
            target_allowed[(t_term.lower(), t_pos)] = True
        if clean_lemma:
            target_allowed[(clean_lemma.lower(), t_pos)] = True
            if t_term == clean_lemma:
                keys = _extract_pivot_keys(t_gloss)
                if keys:
                    target_lemma_keys.setdefault((clean_lemma.lower(), t_pos), []).extend(keys)

    target_term_cids, _target_cid_terms = build_backbone_term_concepts(
        CONCEPT_BACKBONE, target_code, target_allowed
    )

    def _collect_matches(
        cids: Sequence[str],
        pivot_keys: Sequence[tuple[str, str]],
        t_pos: str,
    ) -> list[tuple[int, int, str]]:
        matches: list[tuple[int, int, str]] = []  # (tier, b_rank, base_display)
        seen_base: set[str] = set()
        for cid in cids:
            for b_display, b_rank in cid_to_base.get((cid, t_pos), ()):
                if b_display not in seen_base:
                    seen_base.add(b_display)
                    matches.append((0, b_rank, b_display))
        if matches:
            return matches

        target_key_set: set[str] = set()
        for bare, qual in pivot_keys:
            if qual:
                target_key_set.add(f"{bare} ({qual})")
            else:
                target_key_set.add(bare)
                norm = normalize_en_concept_key(bare, t_pos)
                if norm:
                    target_key_set.add(norm)

        def _is_sense_safe(bare: str, norm: str, b_display: str) -> bool:
            if (bare, t_pos) not in _POLYSEMOUS_PIVOT_KEYS and (
                not norm or (norm, t_pos) not in _POLYSEMOUS_PIVOT_KEYS
            ):
                return True
            b_keys = base_gloss_keys.get((b_display, t_pos), set())
            shared_other = (target_key_set & b_keys) - {bare, norm}
            return bool(shared_other)

        for bare, qual in pivot_keys:
            if qual:
                for b_display, b_rank in en_qual_to_base.get((f"{bare} ({qual})", t_pos), ()):
                    if b_display not in seen_base:
                        seen_base.add(b_display)
                        matches.append((1, b_rank, b_display))
                continue
            norm = normalize_en_concept_key(bare, t_pos)
            for b_display, b_rank in en_exact_to_base.get((bare, t_pos), ()):
                if b_display not in seen_base and _is_sense_safe(bare, norm, b_display):
                    seen_base.add(b_display)
                    matches.append((1, b_rank, b_display))
        for bare, qual in pivot_keys:
            if qual:
                continue
            norm_key = normalize_en_concept_key(bare, t_pos)
            if not norm_key:
                continue
            for b_display, b_rank in en_norm_to_base.get((norm_key, t_pos), ()):
                if b_display not in seen_base and _is_sense_safe(bare, norm_key, b_display):
                    seen_base.add(b_display)
                    matches.append((2, b_rank, b_display))
        return matches

    synthesized: list[RawEntry] = []
    for t_rank, (t_term, t_lemma, raw_t_pos, t_gloss) in enumerate(target_rows, start=1):
        t_pos = normalize_pos(raw_t_pos)
        if not t_pos:
            continue
        clean_lemma = t_lemma or t_term
        pivot_keys = _extract_pivot_keys(t_gloss)
        cids = list(target_term_cids.get((t_term.lower(), t_pos), ()))
        if clean_lemma and clean_lemma.lower() != t_term.lower():
            for cid in target_term_cids.get((clean_lemma.lower(), t_pos), ()):
                if cid not in cids:
                    cids.append(cid)

        matches = _collect_matches(cids, pivot_keys, t_pos)
        if not matches and clean_lemma and clean_lemma.lower() != t_term.lower():
            lemma_keys = target_lemma_keys.get((clean_lemma.lower(), t_pos), ())
            if lemma_keys:
                matches = _collect_matches((), lemma_keys, t_pos)
        if not matches:
            continue
        matches.sort(key=lambda item: (item[0], item[1], item[2]))
        top_glosses = [m[2] for m in matches[:3]]
        best_rank = t_rank + matches[0][1]
        synthesized.append((t_term, clean_lemma, t_pos, _clean_gloss(", ".join(top_glosses)), best_rank))
    synthesized.sort(key=lambda row: (row[4], row[0]))
    return synthesized


_PRIORITY_SEED_ENTRIES: dict[str, tuple[tuple[str, str, str, str], ...]] = {
    "en-fr": (("pouvoir", "pouvoir", "verb", "can, to be able to; power"),),
    "en-pt": (("poder", "poder", "verb", "can, to be able to; power"),),
    "en-de": (("aufmachen", "aufmachen", "verb", "to open"),),
}


def iter_seed_entries(pair_id: str) -> Iterator[RawEntry]:
    canonical = canonical_pair_id(pair_id)
    if canonical in SEED_LEXICONS:
        priority = _PRIORITY_SEED_ENTRIES.get(canonical, ())
        rank = 0
        for term, lemma, raw_pos, gloss in priority:
            rank += 1
            yield (term, lemma or term, normalize_pos(raw_pos), _clean_gloss(gloss), rank)
        for term, lemma, raw_pos, gloss in SEED_LEXICONS[canonical]:
            rank += 1
            yield (term, lemma or term, normalize_pos(raw_pos), _clean_gloss(gloss), rank)
        return

    if "-" not in canonical:
        return
    base_code, target_code = canonical.split("-", 1)
    reverse_id = f"{target_code}-{base_code}"

    seen_terms: set[str] = set()
    rank_counter = 0

    for term, lemma, raw_pos, gloss in COMPOSED_SEED_LEXICONS.get(canonical, ()):
        clean_term = (term or "").strip()
        clean_gloss = _clean_gloss(gloss)
        if not clean_term or not clean_gloss:
            continue
        rank_counter += 1
        seen_terms.add(clean_term.lower())
        yield (clean_term, lemma or clean_term, normalize_pos(raw_pos), clean_gloss, rank_counter)

    if reverse_id in SEED_LEXICONS:
        for raw_entry in _synthesize_reverse_entries(
            reverse_id, target_is_english=(target_code == "en")
        ):
            term, lemma, pos, gloss, _rank, reading, hanja, ipa, pron_note = _unpack_raw_entry(raw_entry)
            if term.lower() in seen_terms:
                continue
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


_KO_HADA_CONJ_RE = re.compile(
    r"^([가-힣]{2,})(?:하다|하는|한다|한다는|하는지|한|할|해|해서|했다|했다고|해야|하며|하고|하면|하니까|하니까요|하듯|하게|하지만|하면서도|합니다|합시다|해요|했어요|했어|했을|하네요|하셨어요|하세요)$"
)


def _extract_korean_hada_roots(term: str, lemma: str) -> list[str]:
    """Extract candidate 2+ syllable Sino-Korean noun roots from -하다 or conjugated 하- forms."""
    roots: list[str] = []
    seen: set[str] = set()
    for form in (lemma, term):
        clean = (form or "").strip()
        if not clean or " " in clean:
            continue
        if clean.endswith("하다") and len(clean) >= 4:
            root = clean[:-2]
            if root not in seen and root not in KOREAN_NATIVE_TERMS:
                seen.add(root)
                roots.append(root)
        m = _KO_HADA_CONJ_RE.match(clean)
        if m:
            root = m.group(1)
            if root not in seen and root not in KOREAN_NATIVE_TERMS:
                seen.add(root)
                roots.append(root)
    return roots


def _resolve_korean_hada_hanja(term: str, lemma: str) -> str:
    """Resolve Hanja for a Korean -하다 verb/adjective from its Sino-Korean noun root."""
    if _is_native_korean(term, lemma):
        return ""
    ko_map = TERM_READING_AIDS.get("ko") or {}
    prop_map = _propagated_ko_hanja_map()
    for root in _extract_korean_hada_roots(term, lemma):
        resolved = ko_map.get(root) or prop_map.get(root) or ""
        if resolved:
            return resolved
    return ""


_RU_VOWELS: frozenset[str] = frozenset("аеёиоуыэюя")


def _promote_headword(target_code: str, text: str) -> str:
    """Promote Arabic/Russian headwords to vocalized or stressed citation forms."""
    code = (target_code or "").strip().lower()
    if code == "ar" and text and not arabic_has_tashkeel(text):
        ar_map = TERM_READING_AIDS.get("ar")
        if ar_map:
            return ar_map.get(text) or text
    elif code == "ru" and text and "\u0301" not in text:
        return russian_stress_aid(text) or text
    return text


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
    pos: str = "",
) -> tuple[str, str, str, str]:
    """Fill missing reading-aid fields from POS-aware maps, -하다 root stripping, gloss derivation, and IPA."""
    code = (target_code or "").strip().lower()
    base = (base_code or "").strip().lower()
    norm_pos = normalize_pos(pos or "")
    pos_map = TERM_READING_AIDS_BY_POS.get(code)
    if pos_map and norm_pos:
        pos_aid = pos_map.get((term, norm_pos)) or pos_map.get((lemma, norm_pos)) or ""
        if pos_aid:
            if code == "ko":
                if not hanja:
                    hanja = pos_aid
            elif not reading:
                reading = pos_aid

    effective_term = term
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
            elif code == "ar":
                if not arabic_has_tashkeel(effective_term):
                    effective_term = aid_val
                if not reading:
                    reading = arabic_transliterate(aid_val) or ""
            elif not reading:
                reading = aid_val
    if code == "ar" and not reading and arabic_has_tashkeel(effective_term):
        reading = arabic_transliterate(effective_term) or ""
    if code == "ko" and not hanja and not _is_native_korean(term, lemma):
        if base in ("ja", "") and gloss:
            hanja = _derive_ja_ko_hanja_from_gloss(term, lemma, gloss)
        if not hanja:
            prop_map = _propagated_ko_hanja_map()
            hanja = prop_map.get(term) or prop_map.get(lemma) or ""
        if not hanja:
            hanja = _resolve_korean_hada_hanja(term, lemma)
    if not ipa:
        ipa = deterministic_ipa(effective_term, code) or ""
    if not pronunciation_note:
        pronunciation_note = (
            deterministic_pronunciation_note(effective_term, code, base_code=base or "en") or ""
        )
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
        clean_term = _promote_headword(target.code, (term or "").strip())
        clean_lemma = _promote_headword(target.code, (lemma or term or "").strip())
        clean_gloss = _clean_gloss(gloss)
        if not clean_term or not clean_gloss:
            continue
        folded = target.fold(clean_term)
        lemma_folded = target.fold(clean_lemma)
        if not folded:
            continue
        stem = target.stem(clean_term)
        norm_pos = normalize_pos(pos or "")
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
            pos=norm_pos,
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
                norm_pos,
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


def _collect_pivot_lang_rows(
    lang: str,
) -> tuple[
    list[tuple[int, str, str, str, str, str, str, int, str, str, str, str, str]],
    list[tuple[str, int, str, str, int, int, str]],
]:
    """Build normalized ``terms_<lang>`` rows and ``term_concepts`` links for a non-English language."""
    profile = get_profile(lang)
    seed_rows = list(iter_seed_entries(f"en-{lang}"))
    if not seed_rows:
        return [], []

    allowed: dict[tuple[str, str], bool] = {}
    lemma_keys: dict[tuple[str, str], list[tuple[str, str]]] = {}
    deduped: dict[
        tuple[str, str],
        tuple[str, str, str, str, str, str, str, int, str, str, str, str, str],
    ] = {}
    extra_senses: dict[tuple[str, str], list[tuple[str, str, int, str, str]]] = {}

    for raw_row in seed_rows:
        raw_term, raw_lemma, raw_pos, raw_gloss, freq_rank, reading, hanja, ipa, pron_note = (
            _unpack_raw_entry(raw_row)
        )
        orig_term = (raw_term or "").strip()
        orig_lemma = (raw_lemma or raw_term or "").strip()
        clean_term = _promote_headword(lang, orig_term)
        clean_lemma = _promote_headword(lang, orig_lemma)
        clean_gloss = _clean_gloss(raw_gloss)
        if not clean_term or not clean_gloss:
            continue
        folded = profile.fold(clean_term)
        lemma_folded = profile.fold(clean_lemma)
        if not folded:
            continue
        norm_pos = normalize_pos(raw_pos or "")
        if norm_pos:
            allowed[(orig_term.lower(), norm_pos)] = True
            allowed[(orig_lemma.lower(), norm_pos)] = True
            allowed[(clean_term.lower(), norm_pos)] = True
            allowed[(clean_lemma.lower(), norm_pos)] = True
            if orig_term == orig_lemma:
                keys = _extract_pivot_keys(clean_gloss)
                if keys:
                    lemma_keys.setdefault((orig_lemma.lower(), norm_pos), []).extend(keys)

        stem = profile.stem(clean_term)
        clean_reading, clean_hanja, clean_ipa, _clean_pron = _resolve_reading_aids(
            lang,
            clean_term,
            clean_lemma,
            reading or "",
            hanja or "",
            ipa or "",
            pron_note or "",
            gloss=clean_gloss,
            base_code="en",
            pos=norm_pos,
        )
        key = (folded, lemma_folded)
        extra_senses.setdefault(key, []).append(
            (norm_pos, clean_gloss, int(freq_rank), orig_term, orig_lemma)
        )
        existing = deduped.get(key)
        if existing is None or int(freq_rank) < existing[7]:
            deduped[key] = (
                clean_term,
                folded,
                clean_lemma,
                lemma_folded,
                stem,
                norm_pos,
                clean_gloss,
                int(freq_rank),
                clean_reading,
                clean_hanja,
                clean_ipa,
                orig_term,
                orig_lemma,
            )

    term_cids, _cid_terms = build_backbone_term_concepts(CONCEPT_BACKBONE, lang, allowed)
    backbone_en_by_cid: dict[tuple[str, str], list[str]] = {}
    for cid, b_pos, terms in iter_aligned_backbone_concepts(CONCEPT_BACKBONE):
        en_heads = _extract_gloss_keys(terms.get("en", ""), english=True)
        if en_heads:
            backbone_en_by_cid[(cid, b_pos)] = en_heads

    ranked = sorted(deduped.values(), key=lambda r: (r[7], r[1], r[3]))
    term_rows: list[tuple[int, str, str, str, str, str, str, int, str, str, str, str, str]] = []
    concept_links: list[tuple[str, int, str, str, int, int, str]] = []

    for term_id, row in enumerate(ranked, start=1):
        (
            clean_term,
            folded,
            clean_lemma,
            lemma_folded,
            stem,
            norm_pos,
            clean_gloss,
            freq_rank,
            clean_reading,
            clean_hanja,
            clean_ipa,
            orig_term,
            orig_lemma,
        ) = row
        display = clean_lemma or clean_term
        seen_links: set[tuple[str, str]] = set()
        primary_cid = ""

        def _emit(
            cid: str,
            link_pos: str,
            tier: int,
            link_rank: int,
            *,
            _term_id: int = term_id,
            _display: str = display,
            _seen: set[tuple[str, str]] = seen_links,
        ) -> None:
            nonlocal primary_cid
            if not cid:
                return
            if not primary_cid and link_pos:
                primary_cid = cid
            lk = (cid, link_pos)
            if lk not in _seen:
                _seen.add(lk)
                concept_links.append((lang, _term_id, cid, link_pos, tier, link_rank, _display))

        senses = sorted(extra_senses.get((folded, lemma_folded), ()), key=lambda s: s[2])
        for s_pos, s_gloss, s_rank, s_orig_term, s_orig_lemma in senses:
            if s_pos:
                cids: list[str] = []
                for probe in (
                    s_orig_term.lower(),
                    s_orig_lemma.lower(),
                    clean_term.lower(),
                    clean_lemma.lower(),
                ):
                    for cid in term_cids.get((probe, s_pos), ()):
                        if cid not in cids:
                            cids.append(cid)
                for cid in cids:
                    _emit(f"b:{cid}", s_pos, 0, s_rank)
                    for en_head in backbone_en_by_cid.get((cid, s_pos), ()):
                        _emit(f"r:{en_head}", "", 1, s_rank)

                pivot_keys = _extract_pivot_keys(s_gloss)
                if not pivot_keys and not cids and s_orig_lemma.lower() != s_orig_term.lower():
                    pivot_keys = list(lemma_keys.get((s_orig_lemma.lower(), s_pos), ()))

                for bare, qual in pivot_keys:
                    if qual:
                        _emit(f"q:{bare} ({qual})", s_pos, 1, s_rank)
                        continue
                    if (bare, s_pos) not in _POLYSEMOUS_PIVOT_KEYS:
                        _emit(f"e:{bare}", s_pos, 1, s_rank)
                    norm_key = normalize_en_concept_key(bare, s_pos)
                    if norm_key and (norm_key, s_pos) not in _POLYSEMOUS_PIVOT_KEYS:
                        _emit(f"n:{norm_key}", s_pos, 2, s_rank)

            for en_head in _extract_gloss_keys(s_gloss, english=True):
                _emit(f"r:{en_head}", "", 1, s_rank)

        term_rows.append(
            (
                term_id,
                clean_term,
                folded,
                clean_lemma,
                lemma_folded,
                stem,
                norm_pos,
                freq_rank,
                clean_reading,
                clean_hanja,
                clean_ipa,
                clean_gloss,
                primary_cid,
            )
        )

    return term_rows, concept_links


def _collect_pivot_en_rows(
    languages: Sequence[str],
) -> tuple[
    list[tuple[int, str, str, str, str, str, str, int, str, str, str, str, str]],
    list[tuple[str, int, str, str, int, int, str]],
]:
    """Build ``terms_en`` rows and ``term_concepts`` reverse-English links."""
    en_profile = get_profile("en")
    grouped: dict[str, tuple[str, int]] = {}

    for lang in sorted(languages):
        if lang == "en":
            continue
        for rank, (_t, _l, raw_pos, gloss) in enumerate(SEED_LEXICONS.get(f"en-{lang}", ()), start=1):
            pos = normalize_pos(raw_pos)
            for head in _extract_gloss_keys(gloss, english=True):
                existing = grouped.get(head)
                if existing is None or rank < existing[1]:
                    grouped[head] = (pos or (existing[0] if existing else ""), rank)
                elif not existing[0] and pos:
                    grouped[head] = (pos, existing[1])

    for _cid, b_pos, terms in iter_aligned_backbone_concepts(CONCEPT_BACKBONE):
        for head in _extract_gloss_keys(terms.get("en", ""), english=True):
            if head not in grouped:
                grouped[head] = (b_pos, 50000)

    term_rows: list[tuple[int, str, str, str, str, str, str, int, str, str, str, str, str]] = []
    concept_links: list[tuple[str, int, str, str, int, int, str]] = []

    for term_id, (head, (pos, rank)) in enumerate(
        sorted(grouped.items(), key=lambda kv: (kv[1][1], kv[0])), start=1
    ):
        folded = en_profile.fold(head)
        if not folded:
            continue
        stem = en_profile.stem(head)
        ipa = deterministic_ipa(head, "en") or ""
        cid = f"r:{head}"
        term_rows.append(
            (term_id, head, folded, head, folded, stem, pos, rank, "", "", ipa, "", cid)
        )
        concept_links.append(("en", term_id, cid, "", 1, rank, head))

    return term_rows, concept_links


def _collect_pivot_pair_overrides(
    languages: frozenset[str],
) -> list[tuple[str, str, str, str, str, str, str, str, int, str, str, str]]:
    """Collect curated composed-pair and direct non-English seed overrides."""
    override_sources: dict[str, list[RawEntry]] = {}
    for pair_id, rows in COMPOSED_SEED_LEXICONS.items():
        if "-" not in pair_id:
            continue
        base_code, target_code = pair_id.split("-", 1)
        if base_code not in languages or target_code not in languages:
            continue
        bucket = override_sources.setdefault(pair_id, [])
        for idx, (term, lemma, raw_pos, gloss) in enumerate(rows, start=1):
            bucket.append((term, lemma or term, normalize_pos(raw_pos), _clean_gloss(gloss), idx))

    for pair_id, rows in SEED_LEXICONS.items():
        if "-" not in pair_id:
            continue
        base_code, target_code = pair_id.split("-", 1)
        if base_code == "en" or target_code == "en":
            continue
        if base_code not in languages or target_code not in languages:
            continue
        bucket = override_sources.setdefault(pair_id, [])
        offset = len(bucket)
        for idx, (term, lemma, raw_pos, gloss) in enumerate(rows, start=1):
            bucket.append((term, lemma or term, normalize_pos(raw_pos), _clean_gloss(gloss), offset + idx))

        rev_id = f"{target_code}-{base_code}"
        rev_bucket = override_sources.setdefault(rev_id, [])
        rev_offset = len(rev_bucket)
        for rev_entry in _synthesize_reverse_entries(pair_id, target_is_english=False):
            t, lemma_str, p, g, r, *_ = _unpack_raw_entry(rev_entry)
            rev_bucket.append((t, lemma_str, p, g, rev_offset + r))

    out: list[tuple[str, str, str, str, str, str, str, str, int, str, str, str]] = []
    for pair_id in sorted(override_sources):
        base_code, target_code = pair_id.split("-", 1)
        target_profile = get_profile(target_code)
        deduped: dict[
            tuple[str, str],
            tuple[str, str, str, str, str, str, str, str, int, str, str, str],
        ] = {}
        for raw_row in override_sources[pair_id]:
            term, lemma, pos, gloss, freq_rank, reading, hanja, ipa, pron_note = _unpack_raw_entry(raw_row)
            clean_term = _promote_headword(target_code, (term or "").strip())
            clean_lemma = _promote_headword(target_code, (lemma or term or "").strip())
            clean_gloss = _clean_gloss(gloss)
            if not clean_term or not clean_gloss:
                continue
            folded = target_profile.fold(clean_term)
            lemma_folded = target_profile.fold(clean_lemma)
            if not folded:
                continue
            stem = target_profile.stem(clean_term)
            norm_pos = normalize_pos(pos or "")
            clean_reading, clean_hanja, clean_ipa, _ = _resolve_reading_aids(
                target_code,
                clean_term,
                clean_lemma,
                reading or "",
                hanja or "",
                ipa or "",
                pron_note or "",
                gloss=clean_gloss,
                base_code=base_code,
                pos=norm_pos,
            )
            key = (folded, lemma_folded)
            existing = deduped.get(key)
            if existing is None or int(freq_rank) < existing[8]:
                deduped[key] = (
                    pair_id,
                    clean_term,
                    folded,
                    clean_lemma,
                    lemma_folded,
                    stem,
                    clean_gloss,
                    norm_pos,
                    int(freq_rank),
                    clean_reading,
                    clean_hanja,
                    clean_ipa,
                )
        out.extend(sorted(deduped.values(), key=lambda r: (r[8], r[2], r[4])))
    return out


def build_pivot_lexicon(
    output_path: Path,
    *,
    languages: Sequence[str] | None = None,
) -> tuple[Path, dict[str, int]]:
    """Compile a single linear-scaling concept-pivot SQLite lexicon database."""
    lang_list = sorted(
        {
            code.strip().lower()
            for code in (languages if languages is not None else SEED_PROFILE_CODES)
            if code.strip()
        }
    )
    for lang in lang_list:
        if not _VALID_LANG_CODE_RE.match(lang):
            raise ValueError(f"invalid language code for pivot lexicon: {lang!r}")

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".db.tmp")
    tmp_path.unlink(missing_ok=True)

    counts_by_lang: dict[str, int] = {}
    all_links: list[tuple[str, int, str, str, int, int, str]] = []
    lang_set = frozenset(lang_list)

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
            CREATE TABLE term_concepts (
                lang       TEXT NOT NULL,
                term_id    INTEGER NOT NULL,
                concept_id TEXT NOT NULL,
                pos        TEXT NOT NULL DEFAULT '',
                tier       INTEGER NOT NULL DEFAULT 1,
                freq_rank  INTEGER NOT NULL DEFAULT 999999,
                display    TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE pair_overrides (
                id           INTEGER PRIMARY KEY,
                pair_id      TEXT NOT NULL,
                term         TEXT NOT NULL,
                folded       TEXT NOT NULL,
                lemma        TEXT NOT NULL,
                lemma_folded TEXT NOT NULL,
                stem         TEXT NOT NULL,
                gloss        TEXT NOT NULL,
                pos          TEXT NOT NULL DEFAULT '',
                freq_rank    INTEGER NOT NULL DEFAULT 999999,
                reading      TEXT NOT NULL DEFAULT '',
                hanja        TEXT NOT NULL DEFAULT '',
                ipa          TEXT NOT NULL DEFAULT ''
            );
            """
        )

        for lang in lang_list:
            table = f"terms_{lang}"
            conn.executescript(
                f"""
                CREATE TABLE {table} (
                    id           INTEGER PRIMARY KEY,
                    term         TEXT NOT NULL,
                    folded       TEXT NOT NULL,
                    lemma        TEXT NOT NULL,
                    lemma_folded TEXT NOT NULL,
                    stem         TEXT NOT NULL,
                    pos          TEXT NOT NULL DEFAULT '',
                    freq_rank    INTEGER NOT NULL DEFAULT 999999,
                    reading      TEXT NOT NULL DEFAULT '',
                    hanja        TEXT NOT NULL DEFAULT '',
                    ipa          TEXT NOT NULL DEFAULT '',
                    en_gloss     TEXT NOT NULL DEFAULT '',
                    concept_id   TEXT NOT NULL DEFAULT ''
                );
                """
            )
            if lang == "en":
                rows, links = _collect_pivot_en_rows(lang_list)
            else:
                rows, links = _collect_pivot_lang_rows(lang)
            conn.executemany(
                f"""
                INSERT INTO {table} (
                    id, term, folded, lemma, lemma_folded, stem, pos, freq_rank,
                    reading, hanja, ipa, en_gloss, concept_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            conn.executescript(
                f"""
                CREATE INDEX idx_{table}_folded ON {table}(folded, freq_rank);
                CREATE INDEX idx_{table}_lemma_folded ON {table}(lemma_folded, freq_rank);
                CREATE INDEX idx_{table}_stem ON {table}(stem, freq_rank);
                CREATE INDEX idx_{table}_concept_pos ON {table}(concept_id, pos, freq_rank);
                """
            )
            counts_by_lang[lang] = len(rows)
            all_links.extend(links)

        conn.executemany(
            """
            INSERT INTO term_concepts (lang, term_id, concept_id, pos, tier, freq_rank, display)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            all_links,
        )

        overrides = _collect_pivot_pair_overrides(lang_set)
        conn.executemany(
            """
            INSERT INTO pair_overrides (
                pair_id, term, folded, lemma, lemma_folded, stem, gloss, pos,
                freq_rank, reading, hanja, ipa
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            overrides,
        )

        conn.executescript(
            """
            CREATE INDEX idx_tc_lang_term ON term_concepts(lang, term_id);
            CREATE INDEX idx_tc_lang_concept_pos ON term_concepts(lang, concept_id, pos, tier, freq_rank);
            CREATE INDEX idx_po_pair_folded ON pair_overrides(pair_id, folded, freq_rank);
            CREATE INDEX idx_po_pair_lemma ON pair_overrides(pair_id, lemma_folded, freq_rank);
            CREATE INDEX idx_po_pair_stem ON pair_overrides(pair_id, stem, freq_rank);
            """
        )

        now = datetime.now(UTC).isoformat()
        conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            [
                ("schema_version", PIVOT_SCHEMA_VERSION),
                ("format", "concept-pivot"),
                ("languages", ",".join(lang_list)),
                ("override_count", str(len(overrides))),
                ("source", "diglota-concept-pivot"),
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
    return output_path, counts_by_lang


def _load_aid_rows_for_pair(
    lexicons_dir: Path,
    pair_id: str,
    columns: str,
) -> list[tuple[str, ...]] | None:
    db_path = Path(lexicons_dir) / f"{pair_id}.db"
    if db_path.is_file():
        with sqlite3.connect(str(db_path)) as conn:
            return [tuple(str(v or "") for v in row) for row in conn.execute(f"SELECT {columns} FROM entries").fetchall()]
    pivot_path = Path(lexicons_dir) / PIVOT_DB_FILENAME
    if not pivot_path.is_file() or "-" not in pair_id:
        return None
    base_code, target_code = pair_id.split("-", 1)
    if not _VALID_LANG_CODE_RE.match(target_code):
        return None
    table = f"terms_{target_code}"
    col_list = [c.strip() for c in columns.split(",")]
    need_note = "pronunciation_note" in col_list
    need_gloss = "gloss" in col_list
    sql_cols = [
        "en_gloss" if c == "gloss" else ("''" if c == "pronunciation_note" else c)
        for c in col_list
    ]
    with sqlite3.connect(str(pivot_path)) as conn:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone()
        if not exists:
            return None
        rows = conn.execute(f"SELECT {', '.join(sql_cols)} FROM {table}").fetchall()
        po_rows = conn.execute(
            f"SELECT {', '.join('gloss' if c == 'gloss' else ('\'\'' if c == 'pronunciation_note' else c) for c in col_list)} "
            "FROM pair_overrides WHERE pair_id = ?",
            (pair_id,),
        ).fetchall()
    out: list[tuple[str, ...]] = []
    term_idx = col_list.index("term") if "term" in col_list else -1
    note_idx = col_list.index("pronunciation_note") if need_note else -1
    for raw in (*po_rows, *rows):
        vals = [str(v or "") for v in raw]
        if need_note and term_idx >= 0 and note_idx >= 0:
            vals[note_idx] = deterministic_pronunciation_note(vals[term_idx], target_code, base_code=base_code) or ""
        if need_gloss and base_code == "ja" and target_code == "ko" and raw in rows:
            # Non-override rows have en_gloss in gloss slot; skip ja-ko kanji gloss derivation on en_gloss.
            gloss_idx = col_list.index("gloss")
            vals[gloss_idx] = ""
        out.append(tuple(vals))
    return out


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
        rows = _load_aid_rows_for_pair(lexicons_dir, pair_id, "term, lemma, pos, gloss, reading, hanja")
        if rows is None:
            errors.append(f"{pair_id}: missing database in {lexicons_dir}")
            continue
        if pair_id.endswith("-ja"):
            missing = [t for t, _l, _p, _g, r, _h in rows if _KANJI_RE.search(t) and not r]
            if missing:
                errors.append(
                    f"{pair_id}: {len(missing)} kanji entries missing reading "
                    f"(sample: {', '.join(missing[:5])})"
                )
            suffix_mismatches = []
            for t, _l, _p, _g, r, _h in rows:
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
            missing = [t for t, _l, _p, _g, r, _h in rows if _KANJI_RE.search(t) and not r]
            if missing:
                errors.append(
                    f"{pair_id}: {len(missing)} hanzi entries missing reading "
                    f"(sample: {', '.join(missing[:5])})"
                )
            bad_de = [
                f"{t}({p})->{r}"
                for t, _l, p, _g, r, _h in rows
                if t == "地" and p == "part" and r != "de"
            ]
            if bad_de:
                errors.append(f"{pair_id}: particle 地 expected reading 'de', got {', '.join(bad_de)}")
        elif pair_id.endswith("-ko"):
            if pair_id == "ja-ko":
                missing_derivable = [
                    f"{term}({gloss})"
                    for term, lemma, _p, gloss, _r, hanja in rows
                    if not hanja and _derive_ja_ko_hanja_from_gloss(term, lemma, gloss)
                ]
                if missing_derivable:
                    errors.append(
                        f"{pair_id}: {len(missing_derivable)} derivable pure-kanji gloss entries "
                        f"missing hanja (sample: {', '.join(missing_derivable[:5])})"
                    )
            missing_hada = [
                f"{term}({lemma})"
                for term, lemma, _p, _g, _r, hanja in rows
                if not hanja and _resolve_korean_hada_hanja(term, lemma)
            ]
            if missing_hada:
                errors.append(
                    f"{pair_id}: {len(missing_hada)} recoverable -하다 entries missing hanja "
                    f"(sample: {', '.join(missing_hada[:5])})"
                )
    return errors


def verify_arabic_reading_aids(
    lexicons_dir: Path,
    pairs: Sequence[str] | None = None,
) -> list[str]:
    """Verify compiled ``*-ar.db`` lexicons have tashkeel, Latin readings, valid IPA, and concrete notes."""
    target_pairs = list(pairs) if pairs is not None else [
        p for p in DEFAULT_PAIRS if p.endswith("-ar")
    ]
    errors: list[str] = []
    for pair_id in target_pairs:
        rows = _load_aid_rows_for_pair(lexicons_dir, pair_id, "term, reading, ipa, pronunciation_note")
        if rows is None:
            errors.append(f"{pair_id}: missing database in {lexicons_dir}")
            continue
        missing_tashkeel = [
            t for t, _r, _i, _n in rows if ARABIC_LETTER_RE.search(t) and not arabic_has_tashkeel(t)
        ]
        if missing_tashkeel:
            errors.append(
                f"{pair_id}: {len(missing_tashkeel)} Arabic headwords missing tashkeel "
                f"(sample: {', '.join(missing_tashkeel[:5])})"
            )
        missing_reading = [
            t for t, r, _i, _n in rows if ARABIC_LETTER_RE.search(t) and not (r or "").strip()
        ]
        if missing_reading:
            errors.append(
                f"{pair_id}: {len(missing_reading)} Arabic entries missing reading "
                f"(sample: {', '.join(missing_reading[:5])})"
            )
        arabic_in_reading = [
            f"{t}->{r}" for t, r, _i, _n in rows if r and ARABIC_LETTER_RE.search(r)
        ]
        if arabic_in_reading:
            errors.append(
                f"{pair_id}: {len(arabic_in_reading)} Arabic entries have non-Latin reading "
                f"(sample: {', '.join(arabic_in_reading[:5])})"
            )
        bad_ipa = [
            f"{t}->{i}"
            for t, _r, i, _n in rows
            if ARABIC_LETTER_RE.search(t) and (not (i or "").strip() or normalize_ipa(i) != i)
        ]
        if bad_ipa:
            errors.append(
                f"{pair_id}: {len(bad_ipa)} Arabic entries missing or invalid IPA "
                f"(sample: {', '.join(bad_ipa[:5])})"
            )
        missing_note = [
            t for t, _r, _i, n in rows if ARABIC_LETTER_RE.search(t) and not (n or "").strip()
        ]
        if missing_note:
            errors.append(
                f"{pair_id}: {len(missing_note)} Arabic entries missing pronunciation_note "
                f"(sample: {', '.join(missing_note[:5])})"
            )
        placeholder_note = [
            t
            for t, _r, _i, n in rows
            if arabic_has_tashkeel(t) and "unvocalized; short vowels unwritten" in (n or "").lower()
        ]
        if placeholder_note:
            errors.append(
                f"{pair_id}: {len(placeholder_note)} vocalized Arabic entries have unvocalized placeholder note "
                f"(sample: {', '.join(placeholder_note[:5])})"
            )
    return errors


def _ru_word_needs_stress(word: str) -> bool:
    lower = word.lower()
    if "ё" in lower:
        return False
    return sum(1 for ch in lower if ch in _RU_VOWELS) >= 2


def verify_russian_reading_aids(
    lexicons_dir: Path,
    pairs: Sequence[str] | None = None,
) -> list[str]:
    """Verify compiled ``*-ru.db`` lexicons have headword stress marks, valid IPA, and accurate stress notes."""
    target_pairs = list(pairs) if pairs is not None else [
        p for p in DEFAULT_PAIRS if p.endswith("-ru")
    ]
    errors: list[str] = []
    for pair_id in target_pairs:
        rows = _load_aid_rows_for_pair(lexicons_dir, pair_id, "term, ipa, pronunciation_note")
        if rows is None:
            errors.append(f"{pair_id}: missing database in {lexicons_dir}")
            continue
        missing_stress = [
            t
            for t, _i, _n in rows
            if any(_ru_word_needs_stress(w) and "\u0301" not in w for w in RU_WORD_RE.findall(t))
        ]
        if missing_stress:
            errors.append(
                f"{pair_id}: {len(missing_stress)} polysyllabic Russian headwords missing U+0301 stress "
                f"(sample: {', '.join(missing_stress[:5])})"
            )
        bad_ipa = [
            f"{t}->{i}"
            for t, i, _n in rows
            if RU_WORD_RE.search(t) and (not (i or "").strip() or normalize_ipa(i) != i)
        ]
        if bad_ipa:
            errors.append(
                f"{pair_id}: {len(bad_ipa)} Russian entries missing or invalid IPA "
                f"(sample: {', '.join(bad_ipa[:5])})"
            )
        stale_stress_note = [
            f"{t}->{n}"
            for t, _i, n in rows
            if "\u0301" not in t and "stress on marked syllable" in (n or "").lower()
        ]
        if stale_stress_note:
            errors.append(
                f"{pair_id}: {len(stale_stress_note)} unmarked Russian entries have 'stress on marked syllable' note "
                f"(sample: {', '.join(stale_stress_note[:5])})"
            )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compile compact read-only SQLite offline lexicons per language pair."
    )
    parser.add_argument(
        "--pairs",
        default=None,
        help="Comma-separated language pair IDs to build as per-pair override DBs (implies --pair-dbs).",
    )
    parser.add_argument(
        "--pair-dbs",
        action="store_true",
        help="Build legacy per-pair <pair>.db files instead of the shared pivot.db database.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "lexicons",
        help="Destination directory for pivot.db or <pair>.db files (default: lexicons/).",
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
        help="Verify built CJK/Korean, Arabic, and Russian reading aids.",
    )
    args = parser.parse_args(argv)

    build_per_pair = bool(args.pair_dbs or args.pairs is not None or args.input is not None)
    pair_ids = (
        [p.strip() for p in (args.pairs or ",".join(DEFAULT_PAIRS)).split(",") if p.strip()]
    )

    if build_per_pair:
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
    else:
        pivot_path, counts = build_pivot_lexicon(args.output_dir / PIVOT_DB_FILENAME)
        size_kb = pivot_path.stat().st_size / 1024
        total_terms = sum(counts.values())
        print(
            f"built {pivot_path} ({len(counts)} languages, {total_terms} total terms, {size_kb:.1f} KB)"
        )

    if args.verify_aids:
        cjk_pairs = [p for p in pair_ids if p.endswith(("-ja", "-zh", "-ko"))]
        ar_pairs = [p for p in pair_ids if p.endswith("-ar")]
        ru_pairs = [p for p in pair_ids if p.endswith("-ru")]
        aid_errors = verify_cjk_reading_aids(args.output_dir, cjk_pairs)
        aid_errors.extend(verify_arabic_reading_aids(args.output_dir, ar_pairs))
        aid_errors.extend(verify_russian_reading_aids(args.output_dir, ru_pairs))
        if aid_errors:
            for err in aid_errors:
                print(f"ERROR: {err}", file=sys.stderr)
            return 1
        print(
            f"verified reading aids across {len(cjk_pairs)} CJK/Korean, "
            f"{len(ar_pairs)} Arabic, and {len(ru_pairs)} Russian database(s)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

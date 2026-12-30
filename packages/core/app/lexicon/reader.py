"""Thread-safe read-only SQLite pair lexicon reader and 5-stage lookup engine."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any

from ..glossary.models import Entry
from ..languages import LanguagePair, LanguageProfile
from .morphology import (
    _best_stem_candidate,
    _clean_term,
    _normalize_lookup_terms,
    _select_surface_row,
    _singular_candidates,
    _strip_proclitic,
)

_SQLITE_IN_BATCH = 400
_OPTIONAL_ENTRY_COLS = ("reading", "hanja", "ipa", "pronunciation_note")


def _row_to_entry(
    row: sqlite3.Row,
    available_optional: tuple[str, ...] = (),
    *,
    gloss_override: str | None = None,
    pronunciation_note_override: str | None = None,
) -> Entry:
    kwargs: dict[str, str | None] = {col: (str(row[col]) if row[col] else None) for col in available_optional}
    if pronunciation_note_override is not None:
        kwargs["pronunciation_note"] = pronunciation_note_override or None
    return Entry(
        term=str(row["term"]),
        gloss=gloss_override if gloss_override is not None else str(row["gloss"]),
        source="lexicon",
        lemma=str(row["lemma"]) if row["lemma"] else None,
        pos=str(row["pos"]) if row["pos"] else None,
        reading=kwargs.get("reading"),
        hanja=kwargs.get("hanja"),
        ipa=kwargs.get("ipa"),
        pronunciation_note=kwargs.get("pronunciation_note"),
    )


def _collect_singular_candidates(
    remaining: dict[str, str], target: LanguageProfile
) -> tuple[dict[str, list[tuple[str, str]]], dict[str, str]]:
    per_orig: dict[str, list[tuple[str, str]]] = {}
    all_sing_surfaces: dict[str, str] = {}
    for folded, raw in remaining.items():
        bare = _strip_proclitic(raw, target)
        surfaces = (raw, bare) if bare else (raw,)
        cands = [cand for surf in surfaces for cand in _singular_candidates(surf, target)]
        if cands:
            per_orig[folded] = cands
            for sing_folded, sing_surface in cands:
                all_sing_surfaces.setdefault(sing_folded, sing_surface)
    return per_orig, all_sing_surfaces


def _build_stem_map(
    remaining: dict[str, str], target: LanguageProfile
) -> dict[str, list[tuple[str, str]]]:
    raw_irregulars = (target.stem_rules or {}).get("irregulars")
    irregulars = raw_irregulars if isinstance(raw_irregulars, dict) else None
    stem_map: dict[str, list[tuple[str, str]]] = {}
    for folded, raw in remaining.items():
        stem = target.stem(raw)
        is_irregular = bool(stem) and irregulars is not None and irregulars.get(folded) == stem
        if len(stem) >= target.min_stem_length or is_irregular:
            stem_map.setdefault(stem, []).append((folded, raw))
    return stem_map


def _has_unmatched(forms: list[tuple[str, str]], hits: dict[str, Entry]) -> bool:
    return any(f"w:{folded}" not in hits for folded, _raw in forms)


class PairLexicon:
    """Thread-safe read-only SQLite reader for a single language-pair lexicon."""

    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        self._lock = threading.RLock()
        uri = f"{self.path.as_uri()}?mode=ro"
        self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA query_only = ON")
        table_cols = {str(row["name"]) for row in self._conn.execute("PRAGMA table_info(entries)").fetchall()}
        self._optional_cols: tuple[str, ...] = tuple(col for col in _OPTIONAL_ENTRY_COLS if col in table_cols)
        self._select_cols: str = ", ".join(("term", "gloss", "lemma", "pos", *self._optional_cols))

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    def lookup(self, term: str, *, pair: LanguagePair) -> Entry | None:
        """Resolve a single term through the shared 5-stage lexicon lookup pipeline."""
        cleaned = _clean_term(term)
        folded = pair.target.fold(cleaned) if cleaned else ""
        return self.lookup_many((cleaned,), pair=pair).get(f"w:{folded}") if folded else None

    def lookup_exact_many(self, terms: Iterable[str], *, pair: LanguagePair) -> dict[str, Entry]:
        """Batch-resolve exact folded surface matches (Stage 1 only) for donor enrichment."""
        folded_to_raw = _normalize_lookup_terms(terms, pair.target)
        if not folded_to_raw:
            return {}
        hits: dict[str, Entry] = {}
        with self._lock:
            self._batch_query_column("folded", dict(folded_to_raw), hits)
        return hits

    def lookup_many(self, terms: Iterable[str], *, pair: LanguagePair) -> dict[str, Entry]:
        """Batch-resolve terms for article-scoped browser preloading."""
        target = pair.target
        folded_to_raw = _normalize_lookup_terms(terms, target)
        if not folded_to_raw:
            return {}
        hits: dict[str, Entry] = {}
        remaining = dict(folded_to_raw)
        with self._lock:
            self._batch_query_column("folded", remaining, hits)
            if remaining:
                self._batch_query_column("lemma_folded", remaining, hits)
            if remaining:
                self._batch_query_proclitics(remaining, hits, target)
            if remaining:
                self._batch_query_singulars(remaining, hits, target)
            if remaining:
                self._batch_query_stems(remaining, hits, target)
        return hits

    def _iter_chunked_rows(
        self, column: str, keys: Sequence[str]
    ) -> Iterator[tuple[Sequence[str], dict[str, list[sqlite3.Row]]]]:
        for start in range(0, len(keys), _SQLITE_IN_BATCH):
            chunk = keys[start : start + _SQLITE_IN_BATCH]
            placeholders = ",".join("?" for _ in chunk)
            rows = self._conn.execute(
                f"SELECT {self._select_cols}, {column} AS match_key FROM entries "
                f"WHERE {column} IN ({placeholders}) ORDER BY freq_rank ASC, id ASC",
                chunk,
            ).fetchall()
            by_key: dict[str, list[sqlite3.Row]] = {}
            for row in rows:
                by_key.setdefault(str(row["match_key"]), []).append(row)
            yield chunk, by_key

    def _batch_query_proclitics(
        self, remaining: dict[str, str], hits: dict[str, Entry], target: LanguageProfile
    ) -> None:
        bare_to_originals: dict[str, list[str]] = {}
        bare_remaining: dict[str, str] = {}
        for folded, raw in remaining.items():
            bare_surface = _strip_proclitic(raw, target)
            if not bare_surface:
                continue
            bare_folded = target.fold(bare_surface)
            if bare_folded:
                bare_to_originals.setdefault(bare_folded, []).append(folded)
                bare_remaining.setdefault(bare_folded, bare_surface)
        if not bare_to_originals:
            return

        bare_hits: dict[str, Entry] = {}
        self._batch_query_column("folded", bare_remaining, bare_hits)
        if bare_remaining:
            self._batch_query_column("lemma_folded", bare_remaining, bare_hits)
        for bare_key, entry in bare_hits.items():
            for orig_folded in bare_to_originals.get(bare_key[2:], ()):
                if orig_folded in remaining:
                    hits[f"w:{orig_folded}"] = entry
                    remaining.pop(orig_folded, None)

    def _batch_query_singulars(
        self, remaining: dict[str, str], hits: dict[str, Entry], target: LanguageProfile
    ) -> None:
        per_orig, all_sing_surfaces = _collect_singular_candidates(remaining, target)
        if not all_sing_surfaces:
            return

        sing_remaining = dict(all_sing_surfaces)
        sing_hits: dict[str, Entry] = {}
        self._batch_query_column("folded", sing_remaining, sing_hits)
        if sing_remaining:
            self._batch_query_column("lemma_folded", sing_remaining, sing_hits)

        for orig_folded, cands in per_orig.items():
            if orig_folded not in remaining:
                continue
            for sing_folded, _sing_surface in cands:
                hit = sing_hits.get(f"w:{sing_folded}")
                if hit is not None:
                    hits[f"w:{orig_folded}"] = hit
                    remaining.pop(orig_folded, None)
                    break

    def _batch_query_stems(
        self, remaining: dict[str, str], hits: dict[str, Entry], target: LanguageProfile
    ) -> None:
        stem_map = _build_stem_map(remaining, target)
        stems = list(stem_map.keys())
        for col in ("folded", "lemma_folded", "stem"):
            active_stems = [s for s in stems if _has_unmatched(stem_map[s], hits)]
            if not active_stems:
                break
            for chunk, by_key in self._iter_chunked_rows(col, active_stems):
                for stem_key in chunk:
                    candidates = by_key.get(stem_key)
                    if candidates:
                        self._match_stem_candidates(stem_map[stem_key], candidates, target, hits)

    def _make_entry(self, row: Any) -> Entry:
        return _row_to_entry(row, self._optional_cols)

    def _match_stem_candidates(
        self,
        forms: list[tuple[str, str]],
        candidates: list[Any],
        target: LanguageProfile,
        hits: dict[str, Entry],
    ) -> None:
        for folded, raw in forms:
            key = f"w:{folded}"
            if key in hits:
                continue
            best = _best_stem_candidate(raw, candidates, target)
            if best is not None:
                hits[key] = self._make_entry(best)

    def _batch_query_column(
        self, column: str, remaining: dict[str, str], hits: dict[str, Entry]
    ) -> None:
        keys = list(remaining.keys())
        for _chunk, by_key in self._iter_chunked_rows(column, keys):
            for match_key, group in by_key.items():
                surface = remaining.get(match_key)
                if surface is not None:
                    best = _select_surface_row(group, surface, column=column)
                    hits[f"w:{match_key}"] = self._make_entry(best)
                    remaining.pop(match_key, None)

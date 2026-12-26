"""Read-only SQLite offline lexicon reader per language pair.

Provides instant, zero-dependency offline dictionary lookups using Python's
standard library ``sqlite3`` module. Each language pair maps to an optional
compact SQLite database (e.g. ``lexicons/en-es.db``) opened in read-only URI
mode (``?mode=ro``) so concurrent requests never lock or mutate files inside
PyInstaller's ``sys._MEIPASS`` extraction directory.

Lookup order inside a pair lexicon:
1. Exact folded surface form (``folded``)
2. Exact folded lemma (``lemma_folded``)
3. Inflection-guarded stem match (``stem`` + ``LanguageProfile.is_inflection``)

If no database file exists for a language pair, lookups gracefully return
``None`` without raising errors.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Iterable
from pathlib import Path

from .glossary import Entry
from .languages import LanguagePair, LanguageProfile, canonical_pair_id

log = logging.getLogger("diglot.lexicon")

_PUNCT_STRIP = " \t\r\n.,;:!?\"'“”‘’()[]¿¡—–-«»「」『』()。"
_SQLITE_IN_BATCH = 400


def _clean_term(term: str) -> str:
    stripped = (term or "").strip()
    cleaned = stripped.strip(_PUNCT_STRIP)
    return cleaned or stripped


def _normalize_lookup_terms(terms: Iterable[str], target: LanguageProfile) -> dict[str, str]:
    folded_to_raw: dict[str, str] = {}
    for raw in terms:
        cleaned = _clean_term(raw)
        if not cleaned:
            continue
        folded = target.fold(cleaned)
        if folded and folded not in folded_to_raw:
            folded_to_raw[folded] = cleaned
    return folded_to_raw


def _matches_inflection(raw: str, candidate: sqlite3.Row, target: LanguageProfile) -> bool:
    if target.is_inflection(raw, str(candidate["term"])):
        return True
    lemma = candidate["lemma"]
    return bool(lemma and target.is_inflection(raw, str(lemma)))


def _strip_proclitic(folded: str, target: LanguageProfile) -> str | None:
    """Strip a profile-configured leading proclitic (e.g. French ``l'``, ``d'``)."""
    proclitics = (getattr(target, "stem_rules", None) or {}).get("strip_proclitics")
    if not proclitics:
        return None
    normalized = folded.replace("’", "'")
    for prefix in proclitics:
        if prefix and normalized.startswith(prefix) and len(normalized) > len(prefix):
            return normalized[len(prefix) :]
    return None


_OPTIONAL_ENTRY_COLS = ("reading", "hanja", "ipa", "pronunciation_note")


def _row_to_entry(row: sqlite3.Row, available_optional: tuple[str, ...] = ()) -> Entry:
    kwargs: dict[str, str | None] = {}
    for col in available_optional:
        val = row[col]
        kwargs[col] = str(val) if val else None
    return Entry(
        term=str(row["term"]),
        gloss=str(row["gloss"]),
        source="lexicon",
        lemma=str(row["lemma"]) if row["lemma"] else None,
        pos=str(row["pos"]) if row["pos"] else None,
        reading=kwargs.get("reading"),
        hanja=kwargs.get("hanja"),
        ipa=kwargs.get("ipa"),
        pronunciation_note=kwargs.get("pronunciation_note"),
    )


class PairLexicon:
    """Thread-safe read-only SQLite reader for a single language-pair lexicon."""

    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        self._lock = threading.RLock()
        uri = f"{self.path.as_uri()}?mode=ro"
        self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA query_only = ON")
        table_cols = {
            str(row["name"])
            for row in self._conn.execute("PRAGMA table_info(entries)").fetchall()
        }
        self._optional_cols: tuple[str, ...] = tuple(
            col for col in _OPTIONAL_ENTRY_COLS if col in table_cols
        )
        self._select_cols: str = ", ".join(("term", "gloss", "lemma", "pos", *self._optional_cols))

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    def lookup(self, term: str, *, pair: LanguagePair) -> Entry | None:
        """Resolve a single term against folded form, lemma, and guarded stem."""
        cleaned = _clean_term(term)
        if not cleaned:
            return None
        target = pair.target
        folded = target.fold(cleaned)
        if not folded:
            return None

        bare = _strip_proclitic(folded, target)

        with self._lock:
            for candidate_key in (folded, bare) if bare else (folded,):
                row = self._conn.execute(
                    f"SELECT {self._select_cols} FROM entries "
                    "WHERE folded = ? ORDER BY freq_rank ASC, id ASC LIMIT 1",
                    (candidate_key,),
                ).fetchone()
                if row is not None:
                    return _row_to_entry(row, self._optional_cols)

            for candidate_key in (folded, bare) if bare else (folded,):
                row = self._conn.execute(
                    f"SELECT {self._select_cols} FROM entries "
                    "WHERE lemma_folded = ? ORDER BY freq_rank ASC, id ASC LIMIT 1",
                    (candidate_key,),
                ).fetchone()
                if row is not None:
                    return _row_to_entry(row, self._optional_cols)

            stem = target.stem(cleaned)
            if len(stem) >= target.min_stem_length:
                rows = self._conn.execute(
                    f"SELECT {self._select_cols} FROM entries "
                    "WHERE stem = ? ORDER BY freq_rank ASC, id ASC LIMIT 12",
                    (stem,),
                ).fetchall()
                for candidate in rows:
                    if target.is_inflection(cleaned, str(candidate["term"])) or (
                        candidate["lemma"] and target.is_inflection(cleaned, str(candidate["lemma"]))
                    ):
                        return _row_to_entry(candidate, self._optional_cols)
        return None

    def lookup_many(self, terms: Iterable[str], *, pair: LanguagePair) -> dict[str, Entry]:
        """Batch-resolve terms for article-scoped browser preloading.

        Returns a mapping of ``"w:<folded>"`` -> :class:`Entry` for every term
        that matched the lexicon.
        """
        target = pair.target
        folded_to_raw = _normalize_lookup_terms(terms, target)
        if not folded_to_raw:
            return {}

        hits: dict[str, Entry] = {}
        remaining = dict(folded_to_raw)

        with self._lock:
            # 1. Exact folded surface form
            self._batch_query_column("folded", remaining, hits)
            # 2. Exact folded lemma
            if remaining:
                self._batch_query_column("lemma_folded", remaining, hits)
            # 2b. Proclitic-stripped folded surface/lemma (e.g. French l'eau, d'été)
            if remaining:
                self._batch_query_proclitics(remaining, hits, target)
            # 3. Inflection-guarded stem matches
            if remaining:
                self._batch_query_stems(remaining, hits, target)
        return hits

    def _batch_query_proclitics(
        self,
        remaining: dict[str, str],
        hits: dict[str, Entry],
        target: LanguageProfile,
    ) -> None:
        bare_to_originals: dict[str, list[str]] = {}
        for folded in remaining:
            bare = _strip_proclitic(folded, target)
            if bare:
                bare_to_originals.setdefault(bare, []).append(folded)
        if not bare_to_originals:
            return

        bare_remaining = {bare: bare for bare in bare_to_originals}
        bare_hits: dict[str, Entry] = {}
        self._batch_query_column("folded", bare_remaining, bare_hits)
        if bare_remaining:
            self._batch_query_column("lemma_folded", bare_remaining, bare_hits)
        for bare_key, entry in bare_hits.items():
            for orig_folded in bare_to_originals.get(bare_key[2:], ()):
                if orig_folded in remaining:
                    hits[f"w:{orig_folded}"] = entry
                    remaining.pop(orig_folded, None)

    def _batch_query_stems(
        self,
        remaining: dict[str, str],
        hits: dict[str, Entry],
        target: LanguageProfile,
    ) -> None:
        stem_map: dict[str, list[tuple[str, str]]] = {}
        for folded, raw in remaining.items():
            stem = target.stem(raw)
            if len(stem) >= target.min_stem_length:
                stem_map.setdefault(stem, []).append((folded, raw))

        stems = list(stem_map.keys())
        for start in range(0, len(stems), _SQLITE_IN_BATCH):
            chunk = stems[start : start + _SQLITE_IN_BATCH]
            placeholders = ",".join("?" for _ in chunk)
            rows = self._conn.execute(
                f"SELECT {self._select_cols}, stem FROM entries "
                f"WHERE stem IN ({placeholders}) ORDER BY freq_rank ASC, id ASC",
                chunk,
            ).fetchall()
            by_stem: dict[str, list[sqlite3.Row]] = {}
            for row in rows:
                by_stem.setdefault(str(row["stem"]), []).append(row)
            for stem_key in chunk:
                candidates = by_stem.get(stem_key)
                if candidates:
                    self._match_stem_candidates(stem_map[stem_key], candidates, target, hits)

    def _match_stem_candidates(
        self,
        forms: list[tuple[str, str]],
        candidates: list[sqlite3.Row],
        target: LanguageProfile,
        hits: dict[str, Entry],
    ) -> None:
        for folded, raw in forms:
            key = f"w:{folded}"
            if key in hits:
                continue
            for candidate in candidates:
                if _matches_inflection(raw, candidate, target):
                    hits[key] = _row_to_entry(candidate, self._optional_cols)
                    break

    def _batch_query_column(
        self,
        column: str,
        remaining: dict[str, str],
        hits: dict[str, Entry],
    ) -> None:
        keys = list(remaining.keys())
        for start in range(0, len(keys), _SQLITE_IN_BATCH):
            chunk = keys[start : start + _SQLITE_IN_BATCH]
            placeholders = ",".join("?" for _ in chunk)
            rows = self._conn.execute(
                f"SELECT {self._select_cols}, {column} AS match_key FROM entries "
                f"WHERE {column} IN ({placeholders}) ORDER BY freq_rank ASC, id ASC",
                chunk,
            ).fetchall()
            for row in rows:
                match_key = str(row["match_key"])
                if match_key in remaining:
                    hits[f"w:{match_key}"] = _row_to_entry(row, self._optional_cols)
                    remaining.pop(match_key, None)


class LexiconManager:
    """Resolves per-pair SQLite lexicons from override and bundled directories."""

    def __init__(self, bundled_dir: Path, override_dir: Path | None = None) -> None:
        self.bundled_dir = Path(bundled_dir)
        self.override_dir = Path(override_dir) if override_dir is not None else None
        self._lock = threading.RLock()
        self._readers: dict[str, tuple[Path, int, PairLexicon]] = {}

    def db_path_for(self, pair_id: str) -> Path | None:
        """Return the highest-priority existing ``.db`` path for ``pair_id``."""
        canonical = canonical_pair_id(pair_id)
        candidates: list[Path] = []
        if self.override_dir is not None:
            candidates.append(self.override_dir / f"{canonical}.db")
        candidates.append(self.bundled_dir / f"{canonical}.db")
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        return None

    def get(self, pair_id: str) -> PairLexicon | None:
        """Return a cached read-only :class:`PairLexicon`, or ``None`` if absent."""
        canonical = canonical_pair_id(pair_id)
        path = self.db_path_for(canonical)
        if path is None:
            with self._lock:
                old = self._readers.pop(canonical, None)
                if old is not None:
                    old[2].close()
            return None

        try:
            resolved = path.resolve()
            mtime_ns = resolved.stat().st_mtime_ns
        except OSError:
            return None

        with self._lock:
            cached = self._readers.get(canonical)
            if cached is not None and cached[0] == resolved and cached[1] == mtime_ns:
                return cached[2]
            if cached is not None:
                cached[2].close()
                self._readers.pop(canonical, None)
            try:
                reader = PairLexicon(resolved)
            except sqlite3.Error as exc:
                log.warning("unable to open lexicon %s: %s", resolved, exc)
                return None
            self._readers[canonical] = (resolved, mtime_ns, reader)
            return reader

    def lookup(self, term: str, *, pair: LanguagePair) -> Entry | None:
        """Look up ``term`` in the pair's lexicon, returning ``None`` on miss or missing DB."""
        reader = self.get(pair.id)
        if reader is None:
            return None
        try:
            return reader.lookup(term, pair=pair)
        except sqlite3.Error as exc:
            log.warning("lexicon lookup failed for %s (%r): %s", pair.id, term, exc)
            return None

    def lookup_many(self, terms: Iterable[str], *, pair: LanguagePair) -> dict[str, Entry]:
        """Batch-resolve ``terms`` for ``pair``; returns ``{}`` when no DB is present."""
        reader = self.get(pair.id)
        if reader is None:
            return {}
        try:
            return reader.lookup_many(terms, pair=pair)
        except sqlite3.Error as exc:
            log.warning("lexicon batch lookup failed for %s: %s", pair.id, exc)
            return {}

    def close(self) -> None:
        with self._lock:
            for _, _, reader in self._readers.values():
                reader.close()
            self._readers.clear()

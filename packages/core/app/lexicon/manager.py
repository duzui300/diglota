"""Per-pair SQLite lexicon directory resolver and mtime-invalidated reader cache."""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Iterable
from pathlib import Path

from ..glossary.models import Entry
from ..languages import LanguagePair, canonical_pair_id
from .reader import PairLexicon

log = logging.getLogger("diglot.lexicon")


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

    def _evict(self, canonical: str) -> None:
        with self._lock:
            old = self._readers.pop(canonical, None)
            if old is not None:
                old[2].close()

    def _get_or_open(self, canonical: str, resolved: Path, mtime_ns: int) -> PairLexicon | None:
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

    def get(self, pair_id: str) -> PairLexicon | None:
        """Return a cached read-only :class:`PairLexicon`, or ``None`` if absent."""
        canonical = canonical_pair_id(pair_id)
        path = self.db_path_for(canonical)
        if path is None:
            self._evict(canonical)
            return None

        try:
            resolved = path.resolve()
            mtime_ns = resolved.stat().st_mtime_ns
        except OSError:
            return None

        return self._get_or_open(canonical, resolved, mtime_ns)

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

    def lookup_exact_many(self, terms: Iterable[str], *, pair: LanguagePair) -> dict[str, Entry]:
        """Batch-resolve exact folded surface matches for ``pair``; returns ``{}`` when no DB is present."""
        reader = self.get(pair.id)
        if reader is None:
            return {}
        try:
            return reader.lookup_exact_many(terms, pair=pair)
        except sqlite3.Error as exc:
            log.warning("lexicon exact batch lookup failed for %s: %s", pair.id, exc)
            return {}

    def close(self) -> None:
        with self._lock:
            for _, _, reader in self._readers.values():
                reader.close()
            self._readers.clear()

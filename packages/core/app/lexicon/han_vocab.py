"""SQLite-backed Han vocabulary loading and LRU caching for CJK segmentation."""

from __future__ import annotations

import functools
import logging
import sqlite3
from pathlib import Path

from ..languages.segmenters import (
    HanVocabProvider,
    HanVocabSet,
    build_han_vocab_with_fallbacks,
    is_pure_han_compound,
)

log = logging.getLogger("diglot.lexicon")


def _read_han_db_terms(db_path: Path, bucket: set[str], *, table: str = "entries") -> None:
    try:
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as conn:
            for term, lemma in conn.execute(f"SELECT term, lemma FROM {table}"):
                for cand in (term, lemma):
                    if cand and is_pure_han_compound(cand):
                        bucket.add(cand)
    except sqlite3.Error as exc:
        log.warning("unable to load Han vocabulary from %s (%s): %s", db_path, table, exc)


@functools.lru_cache(maxsize=8)
def _load_han_vocab_cached(lexicons_dir: str) -> HanVocabSet:
    base = Path(lexicons_dir)
    loaded: dict[str, set[str]] = {
        "*-zh.db": set(),
        "*-ja.db": set(),
    }
    if base.is_dir():
        pivot_path = base / "pivot.db"
        if pivot_path.is_file():
            _read_han_db_terms(pivot_path, loaded["*-zh.db"], table="terms_zh")
            _read_han_db_terms(pivot_path, loaded["*-ja.db"], table="terms_ja")
        for pattern, bucket in loaded.items():
            for db_path in sorted(base.glob(pattern)):
                _read_han_db_terms(db_path, bucket)
    return build_han_vocab_with_fallbacks(loaded["*-zh.db"], loaded["*-ja.db"])


def load_han_vocab_set(lexicons_dir: Path | str) -> HanVocabSet:
    """Load Chinese and Japanese Han compounds from ``lexicons_dir`` into a :class:`HanVocabSet`."""
    return _load_han_vocab_cached(str(Path(lexicons_dir).resolve()))


def make_han_vocab_provider(lexicons_dir: Path | str) -> HanVocabProvider:
    """Return a cached :class:`HanVocabProvider` backed by SQLite lexicons in ``lexicons_dir``."""
    resolved = str(Path(lexicons_dir).resolve())

    def _provide() -> HanVocabSet:
        return _load_han_vocab_cached(resolved)

    return _provide

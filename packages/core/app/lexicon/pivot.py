"""Shared concept-pivot SQLite lexicon reader and per-pair read-only views."""

from __future__ import annotations

import re
import sqlite3
import threading
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from ..glossary.models import Entry
from ..languages.phonetics import deterministic_pronunciation_note
from .reader import _SQLITE_IN_BATCH, PairLexicon, _row_to_entry

_PIVOT_LANG_RE = re.compile(r"^[a-z]{2,3}$")


def _pivot_row_dict(row: sqlite3.Row, gloss: str) -> dict[str, Any]:
    return {
        "term": row["term"],
        "gloss": gloss,
        "lemma": row["lemma"],
        "pos": row["pos"],
        "reading": row["reading"],
        "hanja": row["hanja"],
        "ipa": row["ipa"],
        "match_key": row["match_key"],
    }


def _resolve_sql(target_code: str, placeholders: str) -> str:
    if target_code == "en":
        return (
            "SELECT t.term_id, b.display, "
            "CASE WHEN t.tier = 0 AND b.tier = 0 THEN 0 "
            "WHEN t.tier <= 1 AND b.tier <= 1 THEN 1 ELSE 2 END AS match_tier, "
            "b.freq_rank "
            "FROM term_concepts t "
            "JOIN term_concepts b ON b.lang = ? AND b.concept_id = t.concept_id AND b.pos = '' "
            f"WHERE t.lang = 'en' AND t.pos = '' AND t.term_id IN ({placeholders}) "
            "ORDER BY t.term_id ASC, match_tier ASC, b.freq_rank ASC, b.display ASC"
        )
    return (
        "SELECT t.term_id, b.display, "
        "CASE WHEN t.tier = 0 AND b.tier = 0 THEN 0 "
        "WHEN t.tier <= 1 AND b.tier <= 1 THEN 1 ELSE 2 END AS match_tier, "
        "b.freq_rank "
        "FROM term_concepts t "
        "JOIN term_concepts b ON b.lang = ? AND b.concept_id = t.concept_id AND b.pos = t.pos "
        f"WHERE t.lang = ? AND t.pos != '' AND t.term_id IN ({placeholders}) "
        "ORDER BY t.term_id ASC, match_tier ASC, b.freq_rank ASC, b.display ASC"
    )


class PivotLexicon:
    """Thread-safe read-only SQLite reader for a shared concept-pivot lexicon database."""

    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        self._lock = threading.RLock()
        uri = f"{self.path.as_uri()}?mode=ro"
        self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA query_only = ON")
        tables = {
            str(row["name"])
            for row in self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        self._languages: frozenset[str] = frozenset(
            name[6:]
            for name in tables
            if name.startswith("terms_") and _PIVOT_LANG_RE.match(name[6:])
        )
        self._has_term_concepts: bool = "term_concepts" in tables
        self._has_pair_overrides: bool = "pair_overrides" in tables
        self._override_pairs: frozenset[str] = self._load_override_pairs()

    def _load_override_pairs(self) -> frozenset[str]:
        if not self._has_pair_overrides:
            return frozenset()
        rows = self._conn.execute("SELECT DISTINCT pair_id FROM pair_overrides").fetchall()
        return frozenset(str(row[0]) for row in rows)

    @property
    def languages(self) -> frozenset[str]:
        return self._languages

    def supports_pair(self, base_code: str, target_code: str) -> bool:
        base = (base_code or "").strip().lower()
        target = (target_code or "").strip().lower()
        if not base or not target or base == target:
            return False
        return (base in self._languages and target in self._languages) or (
            f"{base}-{target}" in self._override_pairs
        )

    def pair_view(self, base_code: str, target_code: str) -> PivotPairView:
        return PivotPairView(self, base_code, target_code)

    def _collect_gloss_chunk(
        self,
        *,
        base_code: str,
        target_code: str,
        chunk: Sequence[int],
        by_term: dict[int, list[str]],
    ) -> None:
        placeholders = ",".join("?" for _ in chunk)
        sql = _resolve_sql(target_code, placeholders)
        params: list[Any] = (
            [base_code, *chunk] if target_code == "en" else [base_code, target_code, *chunk]
        )
        for row in self._conn.execute(sql, params).fetchall():
            tid = int(row["term_id"])
            display = str(row["display"])
            bucket = by_term.setdefault(tid, [])
            if display and display not in bucket and len(bucket) < 3:
                bucket.append(display)

    def resolve_glosses(
        self,
        *,
        base_code: str,
        target_code: str,
        term_ids: Sequence[int],
    ) -> dict[int, str]:
        """Batch-resolve target ``term_id``s into comma-joined ``base_code`` glosses."""
        if not term_ids or not self._has_term_concepts:
            return {}
        by_term: dict[int, list[str]] = {}
        for start in range(0, len(term_ids), _SQLITE_IN_BATCH):
            self._collect_gloss_chunk(
                base_code=base_code,
                target_code=target_code,
                chunk=term_ids[start : start + _SQLITE_IN_BATCH],
                by_term=by_term,
            )
        return {tid: ", ".join(items) for tid, items in by_term.items() if items}

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass


class PivotPairView(PairLexicon):
    """Per-pair read-only view over a shared :class:`PivotLexicon`."""

    def __init__(self, pivot: PivotLexicon, base_code: str, target_code: str) -> None:
        self.pivot = pivot
        self.path = pivot.path
        self.base_code = base_code.strip().lower()
        self.target_code = target_code.strip().lower()
        self.pair_id = f"{self.base_code}-{self.target_code}"
        self._lock = pivot._lock
        self._conn = pivot._conn
        self._optional_cols: tuple[str, ...] = ("reading", "hanja", "ipa")
        self._has_overrides = self.pair_id in pivot._override_pairs
        self._has_target_table = self.target_code in pivot._languages

    def close(self) -> None:
        return

    def _make_entry(self, row: Any) -> Entry:
        term = str(row["term"])
        pron_note = (
            deterministic_pronunciation_note(term, self.target_code, base_code=self.base_code)
            or ""
        )
        return _row_to_entry(
            row,
            self._optional_cols,
            pronunciation_note_override=pron_note,
        )

    def _append_override_rows(
        self,
        column: str,
        chunk: Sequence[str],
        placeholders: str,
        by_key: dict[str, list[dict[str, Any]]],
    ) -> None:
        if not self._has_overrides:
            return
        rows = self._conn.execute(
            f"SELECT term, gloss, lemma, pos, reading, hanja, ipa, {column} AS match_key "
            f"FROM pair_overrides WHERE pair_id = ? AND {column} IN ({placeholders}) "
            "ORDER BY freq_rank ASC, id ASC",
            [self.pair_id, *chunk],
        ).fetchall()
        for row in rows:
            by_key.setdefault(str(row["match_key"]), []).append(dict(row))

    def _append_target_rows(
        self,
        column: str,
        chunk: Sequence[str],
        placeholders: str,
        by_key: dict[str, list[dict[str, Any]]],
    ) -> None:
        if not self._has_target_table:
            return
        table = f"terms_{self.target_code}"
        raw_rows = self._conn.execute(
            f"SELECT id, term, lemma, pos, reading, hanja, ipa, en_gloss, {column} AS match_key "
            f"FROM {table} WHERE {column} IN ({placeholders}) "
            "ORDER BY freq_rank ASC, id ASC",
            chunk,
        ).fetchall()
        if not raw_rows:
            return
        gloss_map = (
            None
            if self.base_code == "en"
            else self.pivot.resolve_glosses(
                base_code=self.base_code,
                target_code=self.target_code,
                term_ids=[int(r["id"]) for r in raw_rows],
            )
        )
        for row in raw_rows:
            gloss = str(row["en_gloss"] or "") if gloss_map is None else gloss_map.get(int(row["id"]), "")
            if gloss:
                by_key.setdefault(str(row["match_key"]), []).append(_pivot_row_dict(row, gloss))

    def _iter_chunked_rows(
        self, column: str, keys: Sequence[str]
    ) -> Iterator[tuple[Sequence[str], dict[str, list[Any]]]]:
        for start in range(0, len(keys), _SQLITE_IN_BATCH):
            chunk = keys[start : start + _SQLITE_IN_BATCH]
            placeholders = ",".join("?" for _ in chunk)
            by_key: dict[str, list[dict[str, Any]]] = {}
            self._append_override_rows(column, chunk, placeholders, by_key)
            self._append_target_rows(column, chunk, placeholders, by_key)
            yield chunk, by_key

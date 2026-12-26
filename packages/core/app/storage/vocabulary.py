"""Vocabulary deck CRUD, search filtering, stage counts, glossary, and export queries."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence
from typing import Any, Literal, overload

from .. import srs
from ..languages import DEFAULT_PAIR_ID, fold_text
from .db import Database, now_iso
from .reviews import (
    ReviewRepo,
    UndoReviewResult,
    UndoReviewStatus,
    _preview_names,
    _state_from_dict,
)
from .search_text import (
    _SEARCH_COLS,
    _SEARCH_DELIM,
    _deserialize_context_runs,
    _serialize_context_runs,
    build_word_search_text,
)

_VALID_STAGES = frozenset({srs.NEW, srs.LEARNING, srs.YOUNG, srs.MATURE})
_BACKFILL_AID_COLS = ("reading", "hanja", "ipa", "pronunciation_note")

_STAGE_CASE_SQL = f"""CASE
    WHEN COALESCE(c.interval_days, 0.0) >= {srs.MATURE_INTERVAL_DAYS} THEN '{srs.MATURE}'
    WHEN COALESCE(c.reps, 0) >= 1 AND COALESCE(c.interval_days, 0.0) >= {srs.YOUNG_INTERVAL_DAYS} THEN '{srs.YOUNG}'
    WHEN COALESCE(c.reps, 0) >= 1 OR COALESCE(c.state, '{srs.STATE_NEW}') IN ('{srs.STATE_LEARNING}', '{srs.STATE_RELEARNING}') THEN '{srs.LEARNING}'
    ELSE '{srs.NEW}'
END"""

_WORD_SORT_ORDER_SQL: dict[str, str] = {
    "recent": "w.created_at DESC, w.id DESC",
    "alpha": "w.term_folded ASC, w.id DESC",
    "due": f"CASE WHEN ({_STAGE_CASE_SQL}) = '{srs.NEW}' THEN 1 ELSE 0 END ASC, COALESCE(c.due_at, '9999') ASC, w.id DESC",
    "stuck": "COALESCE(c.lapses, 0) DESC, COALESCE(c.interval_days, 0.0) ASC, w.id DESC",
}

_CARDS_SORT_ORDER_SQL: dict[str, str] = {
    "due": (
        f"(CASE WHEN c.interval_days < {srs.MATURE_INTERVAL_DAYS} AND c.reps = 0 "
        f"AND c.state NOT IN ('{srs.STATE_LEARNING}', '{srs.STATE_RELEARNING}') "
        "THEN 1 ELSE 0 END) ASC, c.due_at ASC, c.word_id DESC"
    ),
    "stuck": "c.lapses DESC, c.interval_days ASC, c.word_id DESC",
}

_GLOSSARY_WORD_FIELDS = (
    "id",
    "term",
    "lemma",
    "gloss",
    "pos",
    "reading",
    "hanja",
    "ipa",
    "pronunciation_note",
    "language_pair",
)


def _glossary_word_payload(data: dict[str, Any]) -> dict[str, Any]:
    return {field: data.get(field) for field in _GLOSSARY_WORD_FIELDS}


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _stage_filter_clause(stage: str | None) -> tuple[str | None, list[Any]]:
    stage_key = (stage or "").strip().lower()
    if not stage_key or stage_key == "all":
        return None, []
    if stage_key not in _VALID_STAGES:
        return "1 = 0", []
    return f"({_STAGE_CASE_SQL}) = ?", [stage_key]


def _search_filter_clause(
    search: str | None,
    article_slugs: Sequence[str] | None,
) -> tuple[str | None, list[Any]]:
    query = fold_text((search or "").strip())
    if not query:
        return None, []
    params: list[Any] = []
    pattern = f"%{ _escape_like(query) }%"
    fallback_parts = [
        f"diglot_fold(COALESCE(w.{col}, '')) LIKE ? ESCAPE '\\'"
        for col in _SEARCH_COLS
    ]
    fallback_sql = "(" + " OR ".join(fallback_parts) + ")"
    if _SEARCH_DELIM in query:
        or_parts = [fallback_sql]
        params.extend([pattern] * len(_SEARCH_COLS))
    else:
        or_parts = [
            f"(CASE WHEN w.search_text IS NOT NULL THEN instr(w.search_text, ?) > 0 ELSE {fallback_sql} END)"
        ]
        params.append(query)
        params.extend([pattern] * len(_SEARCH_COLS))
    slugs = [s for s in (article_slugs or ()) if s]
    if slugs:
        placeholders = ", ".join("?" for _ in slugs)
        or_parts.append(f"w.article_slug IN ({placeholders})")
        params.extend(slugs)
    return "(" + " OR ".join(or_parts) + ")", params


class VocabularyRepo:
    def __init__(
        self,
        db: Database,
        *,
        on_change: Callable[[str | None], Any] | None = None,
        on_vocab_change: Callable[[str | None], Any] | None = None,
        on_vocab_delta: Callable[[str | None, dict[str, Any] | None], Any] | None = None,
    ) -> None:
        self._db = db
        self._on_change = on_change
        self._on_vocab_change = on_vocab_change
        self._on_vocab_delta = on_vocab_delta

    def _notify_change(self, language_pair: str | None = None) -> None:
        if self._on_change is not None:
            self._on_change(language_pair)

    def _notify_vocab_change(
        self,
        language_pair: str | None = None,
        *,
        delta: dict[str, Any] | None = None,
    ) -> None:
        if self._on_vocab_delta is not None:
            self._on_vocab_delta(language_pair, delta)
        elif self._on_vocab_change is not None:
            self._on_vocab_change(language_pair)
        self._notify_change(language_pair)

    def add_word(
        self,
        *,
        term: str,
        gloss: str | None = None,
        lemma: str | None = None,
        pos: str | None = None,
        note: str | None = None,
        reading: str | None = None,
        hanja: str | None = None,
        ipa: str | None = None,
        pronunciation_note: str | None = None,
        article_slug: str | None = None,
        context: str | None = None,
        context_runs: Sequence[dict[str, Any]] | None = None,
        language_pair: str = DEFAULT_PAIR_ID,
    ) -> dict[str, Any]:
        """Save a word and create its recall card (idempotent and race-safe)."""
        key = (lemma or term).strip().lower()
        clean_term = term.strip()
        term_folded = fold_text(clean_term)
        stamp = now_iso()
        serialized_runs = _serialize_context_runs(context_runs)
        search_text = build_word_search_text(
            term=clean_term,
            lemma=key,
            gloss=gloss,
            pos=pos,
            note=note,
            reading=reading,
            hanja=hanja,
            ipa=ipa,
            pronunciation_note=pronunciation_note,
            context=context,
            article_slug=article_slug,
        )
        incoming_aids = {
            "reading": reading,
            "hanja": hanja,
            "ipa": ipa,
            "pronunciation_note": pronunciation_note,
        }
        backfilled = False
        with self._db.write() as conn:
            existing = conn.execute(
                "SELECT * FROM words WHERE language_pair = ? AND lemma = ?",
                (language_pair, key),
            ).fetchone()
            if existing:
                backfill_updates: dict[str, Any] = {}
                for col in _BACKFILL_AID_COLS:
                    current_val = existing[col]
                    incoming_val = incoming_aids[col]
                    if (
                        (current_val is None or not str(current_val).strip())
                        and isinstance(incoming_val, str)
                        and incoming_val.strip()
                    ):
                        backfill_updates[col] = incoming_val.strip()
                if backfill_updates:
                    merged = {col: existing[col] for col in _SEARCH_COLS}
                    merged.update(backfill_updates)
                    updates_with_search = {
                        **backfill_updates,
                        "search_text": build_word_search_text(merged),
                    }
                    clause = ", ".join(f"{col} = ?" for col in updates_with_search)
                    conn.execute(
                        f"UPDATE words SET {clause} WHERE id = ?",
                        (*updates_with_search.values(), existing["id"]),
                    )
                    existing = conn.execute(
                        "SELECT * FROM words WHERE id = ?", (existing["id"],)
                    ).fetchone()
                    backfilled = True
                data = dict(existing)
                data.pop("search_text", None)
                data.pop("term_folded", None)
                data["context_runs"] = _deserialize_context_runs(data.get("context_runs"))
            else:
                cursor = conn.execute(
                    """INSERT INTO words (
                           lemma, term, gloss, pos, note,
                           reading, hanja, ipa, pronunciation_note,
                           article_slug, context, context_runs, created_at,
                           language_pair, search_text, term_folded
                       )
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        key, clean_term, gloss, pos, note,
                        reading, hanja, ipa, pronunciation_note,
                        article_slug, context, serialized_runs, stamp,
                        language_pair, search_text, term_folded,
                    ),
                )
                word_id = cursor.lastrowid
                conn.execute(
                    "INSERT INTO cards (word_id, kind, state, due_at, language_pair) VALUES (?, 'recall', 'new', ?, ?)",
                    (word_id, stamp, language_pair),
                )
                row = conn.execute("SELECT * FROM words WHERE id = ?", (word_id,)).fetchone()
                data = dict(row)
                data.pop("search_text", None)
                data.pop("term_folded", None)
                data["context_runs"] = _deserialize_context_runs(data.get("context_runs"))
        if existing is None or backfilled:
            self._notify_vocab_change(
                language_pair,
                delta={
                    "op": "upsert",
                    "word_id": int(data["id"]),
                    "word": _glossary_word_payload(data),
                },
            )
        return data

    @staticmethod
    def _escape_like(text: str) -> str:
        return _escape_like(text)

    def _word_filter_clause(
        self,
        *,
        language_pair: str | None = DEFAULT_PAIR_ID,
        search: str | None = None,
        article_slugs: Sequence[str] | None = None,
        stage: str | None = None,
    ) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if language_pair:
            clauses.append("w.language_pair = ?")
            params.append(language_pair)
        stage_sql, stage_params = _stage_filter_clause(stage)
        if stage_sql:
            clauses.append(stage_sql)
            params.extend(stage_params)
        search_sql, search_params = _search_filter_clause(search, article_slugs)
        if search_sql:
            clauses.append(search_sql)
            params.extend(search_params)
        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        return where_sql, params

    def _all_words_have_recall_cards(self, language_pair: str) -> bool:
        word_cnt = int(
            self._db.conn.execute(
                "SELECT COUNT(*) FROM words WHERE language_pair = ?",
                (language_pair,),
            ).fetchone()[0]
        )
        card_cnt = int(
            self._db.conn.execute(
                "SELECT COUNT(*) FROM cards WHERE language_pair = ? AND kind = 'recall'",
                (language_pair,),
            ).fetchone()[0]
        )
        return word_cnt == card_cnt

    def list_words(
        self, *, limit: int = 500, offset: int = 0, search: str | None = None,
        article_slugs: Sequence[str] | None = None, stage: str | None = None,
        sort: str | None = None,
        language_pair: str | None = DEFAULT_PAIR_ID, include_preview: bool = True,
    ) -> list[dict[str, Any]]:
        sort_key = (sort or "").strip().lower()
        stage_key = (stage or "").strip().lower()
        has_stage_filter = bool(stage_key and stage_key != "all")
        has_search_filter = bool((search or "").strip()) or bool(
            [s for s in (article_slugs or ()) if s]
        )
        bounded_limit = max(1, int(limit))
        bounded_offset = max(0, int(offset))

        if (
            language_pair
            and sort_key in _CARDS_SORT_ORDER_SQL
            and not has_stage_filter
            and not has_search_filter
            and self._all_words_have_recall_cards(language_pair)
        ):
            cards_order = _CARDS_SORT_ORDER_SQL[sort_key]
            sql = f"""
                SELECT w.*, c.stability, c.difficulty, c.state, c.interval_days,
                       c.reps, c.lapses, c.last_review, c.due_at
                  FROM cards c
                  JOIN words w ON w.id = c.word_id
                 WHERE c.language_pair = ? AND c.kind = 'recall'
                 ORDER BY {cards_order} LIMIT ? OFFSET ?
            """
            return [
                self._word_row(row, include_preview=include_preview)
                for row in self._db.conn.execute(
                    sql, (language_pair, bounded_limit, bounded_offset)
                )
            ]

        where_sql, params = self._word_filter_clause(
            language_pair=language_pair, search=search, article_slugs=article_slugs, stage=stage
        )
        order_sql = _WORD_SORT_ORDER_SQL.get(sort_key, _WORD_SORT_ORDER_SQL["recent"])
        sql = f"""
            SELECT w.*, c.stability, c.difficulty, c.state, c.interval_days,
                   c.reps, c.lapses, c.last_review, c.due_at
              FROM words w LEFT JOIN cards c ON c.word_id = w.id AND c.kind = 'recall'
            {where_sql}
             ORDER BY {order_sql} LIMIT ? OFFSET ?
        """
        params.extend([bounded_limit, bounded_offset])
        return [
            self._word_row(row, include_preview=include_preview)
            for row in self._db.conn.execute(sql, params)
        ]

    def list_deck_terms(
        self,
        *,
        limit: int = 2000,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> list[dict[str, Any]]:
        """Return lightweight ``(term, lemma)`` rows for coverage and taught-word checks."""
        where_sql = " WHERE language_pair = ?" if language_pair else ""
        params: list[Any] = [language_pair] if language_pair else []
        params.append(max(1, int(limit)))
        sql = f"""
            SELECT term, lemma
              FROM words
            {where_sql}
             ORDER BY created_at DESC, id DESC LIMIT ?
        """
        return [
            {"term": row[0], "lemma": row[1]}
            for row in self._db.conn.execute(sql, params)
        ]

    def list_deck_stages(
        self,
        *,
        limit: int = 2000,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> list[dict[str, Any]]:
        """Return lightweight 6-column stage rows for article deck views and weave signals."""
        where_sql = " WHERE w.language_pair = ?" if language_pair else ""
        params: list[Any] = [language_pair] if language_pair else []
        params.append(max(1, int(limit)))
        sql = f"""
            SELECT w.term, w.lemma, ({_STAGE_CASE_SQL}) AS stage,
                   COALESCE(c.reps, 0) AS reps,
                   COALESCE(c.lapses, 0) AS lapses,
                   c.due_at
              FROM words w LEFT JOIN cards c ON c.word_id = w.id AND c.kind = 'recall'
            {where_sql}
             ORDER BY w.created_at DESC, w.id DESC LIMIT ?
        """
        return [
            {
                "term": row[0],
                "lemma": row[1],
                "stage": row[2],
                "reps": row[3],
                "lapses": row[4],
                "due_at": row[5],
            }
            for row in self._db.conn.execute(sql, params)
        ]

    def list_glossary_words(
        self,
        *,
        limit: int = 5000,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> list[dict[str, Any]]:
        """Return lightweight word-only rows for glossary building without joining cards."""
        where_sql = " WHERE language_pair = ?" if language_pair else ""
        params: list[Any] = [language_pair] if language_pair else []
        params.append(max(1, int(limit)))
        sql = f"""
            SELECT id, term, lemma, gloss, pos, reading, hanja, ipa,
                   pronunciation_note, language_pair
              FROM words
            {where_sql}
             ORDER BY created_at DESC, id DESC LIMIT ?
        """
        return [dict(row) for row in self._db.conn.execute(sql, params)]

    def count_words(
        self, *, search: str | None = None, article_slugs: Sequence[str] | None = None,
        stage: str | None = None, language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> int:
        where_sql, params = self._word_filter_clause(
            language_pair=language_pair, search=search, article_slugs=article_slugs, stage=stage
        )
        stage_key = (stage or "").strip().lower()
        join_sql = (
            " LEFT JOIN cards c ON c.word_id = w.id AND c.kind = 'recall'"
            if stage_key and stage_key != "all"
            else ""
        )
        return int(
            self._db.conn.execute(
                f"SELECT COUNT(*) FROM words w{join_sql}{where_sql}", params
            ).fetchone()[0]
        )

    def stage_counts(
        self, *, search: str | None = None, article_slugs: Sequence[str] | None = None,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> dict[str, int]:
        has_search = bool((search or "").strip()) or bool(
            [s for s in (article_slugs or ()) if s]
        )
        if not has_search:
            params: list[Any] = []
            where_cards = "WHERE kind = 'recall'"
            if language_pair:
                where_cards = "WHERE language_pair = ? AND kind = 'recall'"
                params.append(language_pair)
            sql = f"""
                SELECT
                    COALESCE(SUM(CASE WHEN interval_days >= {srs.MATURE_INTERVAL_DAYS} THEN 1 ELSE 0 END), 0),
                    COALESCE(SUM(CASE WHEN interval_days < {srs.MATURE_INTERVAL_DAYS} AND reps >= 1 AND interval_days >= {srs.YOUNG_INTERVAL_DAYS} THEN 1 ELSE 0 END), 0),
                    COALESCE(SUM(CASE WHEN interval_days < {srs.MATURE_INTERVAL_DAYS} AND NOT (reps >= 1 AND interval_days >= {srs.YOUNG_INTERVAL_DAYS}) AND (reps >= 1 OR state IN ('{srs.STATE_LEARNING}', '{srs.STATE_RELEARNING}')) THEN 1 ELSE 0 END), 0),
                    COALESCE(SUM(CASE WHEN interval_days < {srs.MATURE_INTERVAL_DAYS} AND reps = 0 AND state NOT IN ('{srs.STATE_LEARNING}', '{srs.STATE_RELEARNING}') THEN 1 ELSE 0 END), 0)
                  FROM cards
                {where_cards}
            """
            mature, young, learning, new_cards = (
                int(v) for v in self._db.conn.execute(sql, params).fetchone()
            )
            total_words = self.word_count(language_pair=language_pair)
            orphans = max(0, total_words - (mature + young + learning + new_cards))
            return {
                srs.NEW: new_cards + orphans,
                srs.LEARNING: learning,
                srs.YOUNG: young,
                srs.MATURE: mature,
            }

        where_sql, params = self._word_filter_clause(
            language_pair=language_pair, search=search, article_slugs=article_slugs
        )
        counts = {srs.NEW: 0, srs.LEARNING: 0, srs.YOUNG: 0, srs.MATURE: 0}
        sql = f"""
            SELECT ({_STAGE_CASE_SQL}) AS stage, COUNT(*)
              FROM words w LEFT JOIN cards c ON c.word_id = w.id AND c.kind = 'recall'
            {where_sql}
             GROUP BY stage
        """
        for stage_name, count in self._db.conn.execute(sql, params):
            if stage_name in counts:
                counts[stage_name] = int(count)
        return counts

    def get_word(self, word_id: int, *, include_preview: bool = False) -> dict[str, Any] | None:
        row = self._db.conn.execute(
            """SELECT w.*, c.stability, c.difficulty, c.state, c.interval_days,
                      c.reps, c.lapses, c.last_review, c.due_at
                 FROM words w LEFT JOIN cards c ON c.word_id = w.id AND c.kind = 'recall'
                WHERE w.id = ?""",
            (word_id,),
        ).fetchone()
        if row is None:
            return None
        return self._word_row(row, include_preview=include_preview)

    def word_count(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> int:
        if language_pair:
            return int(
                self._db.conn.execute(
                    "SELECT COUNT(*) FROM words WHERE language_pair = ?", (language_pair,)
                ).fetchone()[0]
            )
        return int(self._db.conn.execute("SELECT COUNT(*) FROM words").fetchone()[0])

    def review_count(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> int:
        return ReviewRepo(self._db, on_change=self._on_change).review_count(
            language_pair=language_pair
        )

    def known_terms(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> set[str]:
        if language_pair:
            return {
                row[0]
                for row in self._db.conn.execute(
                    "SELECT lemma FROM words WHERE language_pair = ?", (language_pair,)
                )
            }
        return {row[0] for row in self._db.conn.execute("SELECT lemma FROM words")}

    def delete_word(self, word_id: int) -> bool:
        pair_id: str | None = None
        deleted = False
        with self._db.write() as conn:
            row = conn.execute(
                "SELECT language_pair FROM words WHERE id = ?", (word_id,)
            ).fetchone()
            if row is not None:
                pair_id = row["language_pair"]
            cursor = conn.execute("DELETE FROM words WHERE id = ?", (word_id,))
            deleted = cursor.rowcount > 0
        if deleted:
            self._notify_vocab_change(
                pair_id,
                delta={"op": "delete", "word_id": int(word_id)},
            )
        return deleted

    def update_word(self, word_id: int, **fields: Any) -> bool:
        allowed = {"gloss", "pos", "context", "note", "reading", "hanja", "ipa", "pronunciation_note"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return False
        pair_id: str | None = None
        updated = False
        updated_payload: dict[str, Any] | None = None
        select_cols = ", ".join(("language_pair", *_SEARCH_COLS))
        with self._db.write() as conn:
            row = conn.execute(
                f"SELECT {select_cols} FROM words WHERE id = ?", (word_id,)
            ).fetchone()
            if row is None:
                return False
            pair_id = row["language_pair"]
            merged = {col: row[col] for col in _SEARCH_COLS}
            for k, v in updates.items():
                if k in merged:
                    merged[k] = v
            updates_with_search: dict[str, Any] = {
                **updates,
                "search_text": build_word_search_text(merged),
            }
            if "context" in updates and (updates["context"] or "") != (row["context"] or ""):
                updates_with_search["context_runs"] = None
            clause = ", ".join(f"{k} = ?" for k in updates_with_search)
            cursor = conn.execute(
                f"UPDATE words SET {clause} WHERE id = ?",
                (*updates_with_search.values(), word_id),
            )
            updated = cursor.rowcount > 0
            if updated:
                updated_payload = _glossary_word_payload(
                    {**merged, "id": int(word_id), "language_pair": pair_id}
                )
        if updated:
            self._notify_vocab_change(
                pair_id,
                delta={
                    "op": "upsert",
                    "word_id": int(word_id),
                    "word": updated_payload,
                }
                if updated_payload is not None
                else None,
            )
        return updated

    @staticmethod
    def attach_previews(rows: Sequence[dict[str, Any]]) -> Sequence[dict[str, Any]]:
        for row in rows:
            row["preview"] = _preview_names(_state_from_dict(row))
        return rows

    @staticmethod
    def _word_row(row: sqlite3.Row, *, include_preview: bool = True) -> dict[str, Any]:
        data = dict(row)
        data.pop("search_text", None)
        data.pop("term_folded", None)
        data["context_runs"] = _deserialize_context_runs(data.get("context_runs"))
        state = _state_from_dict(data)
        data["stability"] = round(state.stability, 4)
        data["difficulty"] = round(state.difficulty, 4)
        data["state"] = state.state
        data["retrievability"] = round(srs.retrievability(state), 4)
        data["stage"] = srs.stage(state)
        data["leech"] = srs.is_leech(state)
        if include_preview:
            data["preview"] = _preview_names(state)
        return data

    @overload
    def undo_review(
        self, review_id: int, *, with_status: Literal[False] = False
    ) -> dict[str, Any] | None: ...

    @overload
    def undo_review(
        self, review_id: int, *, with_status: Literal[True]
    ) -> UndoReviewResult: ...

    def undo_review(
        self, review_id: int, *, with_status: bool = False
    ) -> dict[str, Any] | UndoReviewResult | None:
        """Backwards-compatible shim delegating to :class:`ReviewRepo`."""
        repo = ReviewRepo(self._db, on_change=self._on_change)
        if with_status:
            return repo.undo_review(review_id, with_status=True)
        return repo.undo_review(review_id, with_status=False)

    def export_rows(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> Sequence[sqlite3.Row]:
        sql = """SELECT w.term, w.gloss, w.pos, w.context, w.article_slug,
                        c.interval_days, c.stability, c.difficulty, c.state,
                        w.created_at, c.due_at,
                        w.ipa, w.pronunciation_note, w.reading, w.hanja
                   FROM words w LEFT JOIN cards c ON c.word_id = w.id AND c.kind = 'recall'"""
        params: list[Any] = []
        if language_pair:
            sql += " WHERE w.language_pair = ?"
            params.append(language_pair)
        sql += " ORDER BY w.created_at"
        return self._db.conn.execute(sql, params).fetchall()


__all__ = [
    "UndoReviewResult",
    "UndoReviewStatus",
    "VocabularyRepo",
    "build_word_search_text",
]

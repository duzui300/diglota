"""Vocabulary read queries, filtering, projections, stage counts, and exports."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Any

from .. import srs
from ..languages import DEFAULT_PAIR_ID, fold_text
from .db import Database
from .reviews import _preview_names, _state_from_dict
from .search_text import _SEARCH_COLS, _SEARCH_DELIM, _deserialize_context_runs
from .stage_sql import is_new_card_expr, stage_case_sql, stage_sum_columns_sql

_VALID_STAGES = frozenset({srs.NEW, srs.LEARNING, srs.YOUNG, srs.MATURE})
_STAGE_CASE_SQL = stage_case_sql(alias="c", coalesce=True)
_CARDS_STAGE_CASE_SQL = stage_case_sql(alias="c", coalesce=False)

_WORD_SORT_ORDER_SQL: dict[str, str] = {
    "recent": "w.created_at DESC, w.id DESC",
    "alpha": "w.term_folded ASC, w.id DESC",
    "due": f"CASE WHEN ({_STAGE_CASE_SQL}) = '{srs.NEW}' THEN 1 ELSE 0 END ASC, COALESCE(c.due_at, '9999') ASC, w.id DESC",
    "stuck": "COALESCE(c.lapses, 0) DESC, COALESCE(c.interval_days, 0.0) ASC, w.id DESC",
}

_CARDS_SORT_ORDER_SQL: dict[str, str] = {
    "due": f"{is_new_card_expr(alias='c')} ASC, c.due_at ASC, c.word_id DESC",
    "stuck": "c.lapses DESC, c.interval_days ASC, c.word_id DESC",
}

_CARDS_STAGE_SORT_ORDER_SQL: dict[str, str] = {
    "due": "c.due_at ASC, c.word_id DESC",
    "stuck": "c.lapses DESC, c.interval_days ASC, c.word_id DESC",
}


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
    pattern = f"%{_escape_like(query)}%"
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


def _word_filter_clause(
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


def hydrate_word_row(row: sqlite3.Row, *, include_preview: bool = True) -> dict[str, Any]:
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


def attach_previews(rows: Sequence[dict[str, Any]]) -> Sequence[dict[str, Any]]:
    for row in rows:
        row["preview"] = _preview_names(_state_from_dict(row))
    return rows


def _has_search_filter(
    search: str | None,
    article_slugs: Sequence[str] | None,
) -> bool:
    return bool((search or "").strip()) or bool([s for s in (article_slugs or ()) if s])


class VocabularyQueries:
    """Read/projection collaborator for :class:`VocabularyRepo`."""

    def __init__(self, db: Database) -> None:
        self._db = db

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

    def _can_use_cards_fast_path(
        self,
        *,
        language_pair: str | None,
        sort_key: str,
        stage: str | None,
        search: str | None,
        article_slugs: Sequence[str] | None,
    ) -> bool:
        stage_key = (stage or "").strip().lower()
        has_stage_filter = bool(stage_key and stage_key != "all")
        if has_stage_filter and stage_key not in _VALID_STAGES:
            return False
        return bool(
            language_pair
            and sort_key in _CARDS_SORT_ORDER_SQL
            and not _has_search_filter(search, article_slugs)
            and self._all_words_have_recall_cards(language_pair)
        )

    def _list_words_via_cards(
        self,
        *,
        language_pair: str,
        sort_key: str,
        limit: int,
        offset: int,
        include_preview: bool,
        stage: str | None = None,
    ) -> list[dict[str, Any]]:
        stage_key = (stage or "").strip().lower()
        if stage_key in _VALID_STAGES:
            cards_order = _CARDS_STAGE_SORT_ORDER_SQL[sort_key]
            stage_clause = f" AND ({_CARDS_STAGE_CASE_SQL}) = ?"
            params: tuple[Any, ...] = (language_pair, stage_key, limit, offset)
        else:
            cards_order = _CARDS_SORT_ORDER_SQL[sort_key]
            stage_clause = ""
            params = (language_pair, limit, offset)
        sql = f"""
            SELECT w.*, c.stability, c.difficulty, c.state, c.interval_days,
                   c.reps, c.lapses, c.last_review, c.due_at
              FROM cards c
              JOIN words w ON w.id = c.word_id
             WHERE c.language_pair = ? AND c.kind = 'recall'{stage_clause}
             ORDER BY {cards_order} LIMIT ? OFFSET ?
        """
        return [
            hydrate_word_row(row, include_preview=include_preview)
            for row in self._db.conn.execute(sql, params)
        ]

    def _list_words_joined(
        self,
        *,
        language_pair: str | None,
        search: str | None,
        article_slugs: Sequence[str] | None,
        stage: str | None,
        sort_key: str,
        limit: int,
        offset: int,
        include_preview: bool,
    ) -> list[dict[str, Any]]:
        where_sql, params = _word_filter_clause(
            language_pair=language_pair,
            search=search,
            article_slugs=article_slugs,
            stage=stage,
        )
        order_sql = _WORD_SORT_ORDER_SQL.get(sort_key, _WORD_SORT_ORDER_SQL["recent"])
        sql = f"""
            SELECT w.*, c.stability, c.difficulty, c.state, c.interval_days,
                   c.reps, c.lapses, c.last_review, c.due_at
              FROM words w LEFT JOIN cards c ON c.word_id = w.id AND c.kind = 'recall'
            {where_sql}
             ORDER BY {order_sql} LIMIT ? OFFSET ?
        """
        params.extend([limit, offset])
        return [
            hydrate_word_row(row, include_preview=include_preview)
            for row in self._db.conn.execute(sql, params)
        ]

    def list_words(
        self,
        *,
        limit: int = 500,
        offset: int = 0,
        search: str | None = None,
        article_slugs: Sequence[str] | None = None,
        stage: str | None = None,
        sort: str | None = None,
        language_pair: str | None = DEFAULT_PAIR_ID,
        include_preview: bool = True,
    ) -> list[dict[str, Any]]:
        sort_key = (sort or "").strip().lower()
        bounded_limit = max(1, int(limit))
        bounded_offset = max(0, int(offset))
        if language_pair and self._can_use_cards_fast_path(
            language_pair=language_pair,
            sort_key=sort_key,
            stage=stage,
            search=search,
            article_slugs=article_slugs,
        ):
            return self._list_words_via_cards(
                language_pair=language_pair,
                sort_key=sort_key,
                limit=bounded_limit,
                offset=bounded_offset,
                include_preview=include_preview,
                stage=stage,
            )
        return self._list_words_joined(
            language_pair=language_pair,
            search=search,
            article_slugs=article_slugs,
            stage=stage,
            sort_key=sort_key,
            limit=bounded_limit,
            offset=bounded_offset,
            include_preview=include_preview,
        )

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
        self,
        *,
        search: str | None = None,
        article_slugs: Sequence[str] | None = None,
        stage: str | None = None,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> int:
        where_sql, params = _word_filter_clause(
            language_pair=language_pair,
            search=search,
            article_slugs=article_slugs,
            stage=stage,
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

    def _unfiltered_stage_counts(self, language_pair: str | None) -> dict[str, int]:
        params: list[Any] = []
        where_cards = "WHERE kind = 'recall'"
        if language_pair:
            where_cards = "WHERE language_pair = ? AND kind = 'recall'"
            params.append(language_pair)
        sql = f"""
            SELECT
                {stage_sum_columns_sql()}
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

    def _filtered_stage_counts(
        self,
        *,
        search: str | None,
        article_slugs: Sequence[str] | None,
        language_pair: str | None,
    ) -> dict[str, int]:
        where_sql, params = _word_filter_clause(
            language_pair=language_pair,
            search=search,
            article_slugs=article_slugs,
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

    def stage_counts(
        self,
        *,
        search: str | None = None,
        article_slugs: Sequence[str] | None = None,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> dict[str, int]:
        if not _has_search_filter(search, article_slugs):
            return self._unfiltered_stage_counts(language_pair)
        return self._filtered_stage_counts(
            search=search,
            article_slugs=article_slugs,
            language_pair=language_pair,
        )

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
        return hydrate_word_row(row, include_preview=include_preview)

    def word_count(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> int:
        if language_pair:
            return int(
                self._db.conn.execute(
                    "SELECT COUNT(*) FROM words WHERE language_pair = ?", (language_pair,)
                ).fetchone()[0]
            )
        return int(self._db.conn.execute("SELECT COUNT(*) FROM words").fetchone()[0])

    def known_terms(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> set[str]:
        if language_pair:
            return {
                row[0]
                for row in self._db.conn.execute(
                    "SELECT lemma FROM words WHERE language_pair = ?", (language_pair,)
                )
            }
        return {row[0] for row in self._db.conn.execute("SELECT lemma FROM words")}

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
    "_CARDS_SORT_ORDER_SQL",
    "_STAGE_CASE_SQL",
    "_WORD_SORT_ORDER_SQL",
    "VocabularyQueries",
    "_escape_like",
    "attach_previews",
    "hydrate_word_row",
]

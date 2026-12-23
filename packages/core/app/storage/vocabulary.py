"""Vocabulary deck, FSRS-4.5 cards, and review persistence."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any, Literal, overload

from .. import srs
from ..languages import DEFAULT_PAIR_ID, fold_text
from .db import Database, now_iso

_CARD_SELECT = """
    SELECT c.id AS card_id, c.due_at, c.stability, c.difficulty, c.state,
           c.interval_days, c.reps, c.lapses, c.last_review,
           w.id AS word_id, w.term, w.lemma, w.gloss, w.pos, w.note,
           w.reading, w.hanja, w.ipa, w.pronunciation_note,
           w.context, w.context_runs, w.article_slug, w.language_pair
      FROM cards c JOIN words w ON w.id = c.word_id
"""

_VALID_STAGES = frozenset({srs.NEW, srs.LEARNING, srs.YOUNG, srs.MATURE})
_SEARCH_COLS = (
    "term",
    "lemma",
    "gloss",
    "pos",
    "note",
    "reading",
    "hanja",
    "ipa",
    "pronunciation_note",
    "context",
    "article_slug",
)
_BACKFILL_AID_COLS = ("reading", "hanja", "ipa", "pronunciation_note")
_SEARCH_DELIM = "\x1f"


def build_word_search_text(values: Any = None, **fields: Any) -> str:
    """Pre-fold the searchable columns of a word row joined by ASCII unit separator."""
    if values is None:
        return _SEARCH_DELIM.join(fold_text(str(fields.get(col) or "")) for col in _SEARCH_COLS)
    if isinstance(values, sqlite3.Row):
        keys = set(values.keys())
        return _SEARCH_DELIM.join(
            fold_text(str(values[col] or "")) if col in keys else ""
            for col in _SEARCH_COLS
        )
    return _SEARCH_DELIM.join(fold_text(str(values.get(col) or "")) for col in _SEARCH_COLS)
_STAGE_CASE_SQL = f"""CASE
    WHEN COALESCE(c.interval_days, 0.0) >= {srs.MATURE_INTERVAL_DAYS} THEN '{srs.MATURE}'
    WHEN COALESCE(c.reps, 0) >= 1 AND COALESCE(c.interval_days, 0.0) >= {srs.YOUNG_INTERVAL_DAYS} THEN '{srs.YOUNG}'
    WHEN COALESCE(c.reps, 0) >= 1 OR COALESCE(c.state, '{srs.STATE_NEW}') IN ('{srs.STATE_LEARNING}', '{srs.STATE_RELEARNING}') THEN '{srs.LEARNING}'
    ELSE '{srs.NEW}'
END"""

_WORD_SORT_ORDER_SQL: dict[str, str] = {
    "recent": "w.created_at DESC, w.id DESC",
    "alpha": "diglot_fold(COALESCE(w.term, '')) ASC, w.id DESC",
    "due": f"CASE WHEN ({_STAGE_CASE_SQL}) = '{srs.NEW}' THEN 1 ELSE 0 END ASC, COALESCE(c.due_at, '9999') ASC, w.id DESC",
    "stuck": "COALESCE(c.lapses, 0) DESC, COALESCE(c.interval_days, 0.0) ASC, w.id DESC",
}


def _serialize_context_runs(runs: Sequence[dict[str, Any]] | None) -> str | None:
    if not runs:
        return None
    cleaned: list[dict[str, str]] = []
    for item in runs:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        text = str(item.get("text") or "")
        if role in ("base", "target") and text:
            cleaned.append({"role": role, "text": text})
    return json.dumps(cleaned, ensure_ascii=False) if cleaned else None


def _deserialize_context_runs(raw: Any) -> list[dict[str, str]] | None:
    if not raw:
        return None
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        if isinstance(parsed, list):
            cleaned = [
                {"role": str(item["role"]), "text": str(item["text"])}
                for item in parsed
                if isinstance(item, dict)
                and item.get("role") in ("base", "target")
                and isinstance(item.get("text"), str)
                and item.get("text")
            ]
            return cleaned or None
    return None


class UndoReviewStatus(Enum):
    """Typed outcome for :meth:`VocabularyRepo.undo_review`."""

    RESTORED = "restored"
    NOT_FOUND = "not_found"
    NOT_LATEST = "not_latest"


@dataclass(frozen=True)
class UndoReviewResult:
    """Result of attempting to undo a single card review."""

    status: UndoReviewStatus
    card: dict[str, Any] | None = None


def _state_from_dict(data: dict[str, Any]) -> srs.CardState:
    return srs.CardState(
        stability=float(data.get("stability") or 0.0),
        difficulty=float(data.get("difficulty") or 0.0),
        state=str(data.get("state") or srs.STATE_NEW),
        interval_days=float(data.get("interval_days") or 0.0),
        reps=int(data.get("reps") or 0),
        lapses=int(data.get("lapses") or 0),
        last_review=data.get("last_review"),
        due_at=data.get("due_at"),
    )


def _preview_names(state: srs.CardState) -> dict[str, str]:
    raw = srs.preview(state)
    return {srs.RATING_NAMES[code]: label for code, label in raw.items()}


class VocabularyRepo:
    def __init__(
        self,
        db: Database,
        *,
        on_change: Callable[[str | None], Any] | None = None,
        on_vocab_change: Callable[[str | None], Any] | None = None,
    ) -> None:
        self._db = db
        self._on_change = on_change
        self._on_vocab_change = on_vocab_change

    def _notify_change(self, language_pair: str | None = None) -> None:
        if self._on_change is not None:
            self._on_change(language_pair)

    def _notify_vocab_change(self, language_pair: str | None = None) -> None:
        if self._on_vocab_change is not None:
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
                data["context_runs"] = _deserialize_context_runs(data.get("context_runs"))
            else:
                cursor = conn.execute(
                    """INSERT INTO words (
                           lemma, term, gloss, pos, note,
                           reading, hanja, ipa, pronunciation_note,
                           article_slug, context, context_runs, created_at, language_pair, search_text
                       )
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        key, clean_term, gloss, pos, note,
                        reading, hanja, ipa, pronunciation_note,
                        article_slug, context, serialized_runs, stamp, language_pair, search_text,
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
                data["context_runs"] = _deserialize_context_runs(data.get("context_runs"))
        if existing is None or backfilled:
            self._notify_vocab_change(language_pair)
        return data

    @staticmethod
    def _escape_like(text: str) -> str:
        return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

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
        stage_key = (stage or "").strip().lower()
        if stage_key and stage_key != "all":
            if stage_key not in _VALID_STAGES:
                clauses.append("1 = 0")
            else:
                clauses.append(f"({_STAGE_CASE_SQL}) = ?")
                params.append(stage_key)
        query = fold_text((search or "").strip())
        if query:
            pattern = f"%{self._escape_like(query)}%"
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
            clauses.append("(" + " OR ".join(or_parts) + ")")
        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        return where_sql, params

    def list_words(
        self, *, limit: int = 500, offset: int = 0, search: str | None = None,
        article_slugs: Sequence[str] | None = None, stage: str | None = None,
        sort: str | None = None,
        language_pair: str | None = DEFAULT_PAIR_ID, include_preview: bool = True,
    ) -> list[dict[str, Any]]:
        where_sql, params = self._word_filter_clause(
            language_pair=language_pair, search=search, article_slugs=article_slugs, stage=stage
        )
        sort_key = (sort or "").strip().lower()
        order_sql = _WORD_SORT_ORDER_SQL.get(sort_key, _WORD_SORT_ORDER_SQL["recent"])
        sql = f"""
            SELECT w.*, c.stability, c.difficulty, c.state, c.interval_days,
                   c.reps, c.lapses, c.last_review, c.due_at
              FROM words w LEFT JOIN cards c ON c.word_id = w.id AND c.kind = 'recall'
            {where_sql}
             ORDER BY {order_sql} LIMIT ? OFFSET ?
        """
        params.extend([max(1, int(limit)), max(0, int(offset))])
        return [
            self._word_row(row, include_preview=include_preview)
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
            SELECT term, lemma, gloss, pos, reading, hanja, ipa,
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
        if language_pair:
            return int(
                self._db.conn.execute(
                    "SELECT COUNT(*) FROM reviews WHERE language_pair = ?", (language_pair,)
                ).fetchone()[0]
            )
        return int(self._db.conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0])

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
            self._notify_vocab_change(pair_id)
        return deleted

    def update_word(self, word_id: int, **fields: Any) -> bool:
        allowed = {"gloss", "pos", "context", "note", "reading", "hanja", "ipa", "pronunciation_note"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return False
        pair_id: str | None = None
        updated = False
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
            updates_with_search = {**updates, "search_text": build_word_search_text(merged)}
            clause = ", ".join(f"{k} = ?" for k in updates_with_search)
            cursor = conn.execute(
                f"UPDATE words SET {clause} WHERE id = ?",
                (*updates_with_search.values(), word_id),
            )
            updated = cursor.rowcount > 0
        if updated:
            self._notify_vocab_change(pair_id)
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

    # -- review queue ----------------------------------------------------- #

    def due_cards(
        self, *, limit: int = 40, include_new: int = 12,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> list[dict[str, Any]]:
        stamp = now_iso()
        pair_clause = " AND c.language_pair = ?" if language_pair else ""
        due_params: list[Any] = [stamp]
        if language_pair:
            due_params.append(language_pair)
        due_params.append(limit)
        due = self._db.conn.execute(
            f"""{_CARD_SELECT}
                 WHERE c.due_at IS NOT NULL AND c.due_at <= ?
                   AND NOT (c.reps = 0 AND c.lapses = 0){pair_clause}
                 ORDER BY c.due_at ASC LIMIT ?""",
            due_params,
        ).fetchall()
        rows = [self._card_row(r) for r in due]

        if include_new and len(rows) < limit:
            fresh_params: list[Any] = []
            if language_pair:
                fresh_params.append(language_pair)
            fresh_params.append(min(include_new, limit - len(rows)))
            fresh = self._db.conn.execute(
                f"""{_CARD_SELECT}
                     WHERE c.reps = 0 AND c.lapses = 0{pair_clause}
                     ORDER BY w.created_at DESC LIMIT ?""",
                fresh_params,
            ).fetchall()
            seen = {r["card_id"] for r in rows}
            rows += [self._card_row(r) for r in fresh if r["card_id"] not in seen]
        return rows

    @staticmethod
    def _card_row(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["context_runs"] = _deserialize_context_runs(data.get("context_runs"))
        state = _state_from_dict(data)
        data["stability"] = round(state.stability, 4)
        data["difficulty"] = round(state.difficulty, 4)
        data["state"] = state.state
        data["retrievability"] = round(srs.retrievability(state), 4)
        data["stage"] = srs.stage(state)
        data["leech"] = srs.is_leech(state)
        data["preview"] = _preview_names(state)
        return data

    def review_card(self, card_id: int, rating: int | str, *, elapsed_ms: int = 0) -> dict[str, Any]:
        rating_code = srs.normalize_rating(rating)
        rating_name = srs.RATING_NAMES[rating_code]
        with self._db.write() as conn:
            row = conn.execute(
                """SELECT c.*, w.language_pair
                     FROM cards c JOIN words w ON w.id = c.word_id
                    WHERE c.id = ?""",
                (card_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"no card {card_id}")

            prev_state = _state_from_dict(dict(row))
            new_state = srs.review(prev_state, rating_code, fuzz=True)
            stamp = new_state.last_review or now_iso()

            event_cur = conn.execute(
                "INSERT INTO events (at, kind, slug, amount, language_pair) VALUES (?, 'review', NULL, 1, ?)",
                (stamp, row["language_pair"]),
            )
            snapshot = json.dumps({
                "stability": prev_state.stability,
                "difficulty": prev_state.difficulty,
                "state": prev_state.state,
                "interval_days": prev_state.interval_days,
                "reps": prev_state.reps,
                "lapses": prev_state.lapses,
                "last_review": prev_state.last_review,
                "due_at": prev_state.due_at,
                "event_id": event_cur.lastrowid,
            })

            conn.execute(
                """UPDATE cards
                      SET stability = ?, difficulty = ?, state = ?, interval_days = ?,
                          reps = ?, lapses = ?, last_review = ?, due_at = ?
                    WHERE id = ?""",
                (
                    new_state.stability,
                    new_state.difficulty,
                    new_state.state,
                    new_state.interval_days,
                    new_state.reps,
                    new_state.lapses,
                    new_state.last_review,
                    new_state.due_at,
                    card_id,
                ),
            )
            rev_cur = conn.execute(
                "INSERT INTO reviews (card_id, rating, reviewed_at, elapsed_ms, prev_state, language_pair) VALUES (?, ?, ?, ?, ?, ?)",
                (card_id, rating_name, stamp, elapsed_ms, snapshot, row["language_pair"]),
            )
            if rev_cur.lastrowid is None:
                raise RuntimeError("INSERT INTO reviews did not return a rowid")
            review_id = int(rev_cur.lastrowid)
            pair_id = row["language_pair"]

        self._notify_change(pair_id)
        return {
            "review_id": review_id,
            "card_id": card_id,
            "due_at": new_state.due_at,
            "last_review": new_state.last_review,
            "interval_days": new_state.interval_days,
            "stability": round(new_state.stability, 4),
            "difficulty": round(new_state.difficulty, 4),
            "state": new_state.state,
            "reps": new_state.reps,
            "lapses": new_state.lapses,
            "retrievability": round(srs.retrievability(new_state), 4),
            "leech": srs.is_leech(new_state),
            "stage": srs.stage(new_state),
            "preview": _preview_names(new_state),
        }

    record_review = review_card

    def _undo_review_result(self, review_id: int) -> UndoReviewResult:
        """Atomically delete ``review_id`` and restore the card's exact prior state."""
        with self._db.write() as conn:
            rev = conn.execute(
                "SELECT id, card_id, reviewed_at, prev_state FROM reviews WHERE id = ?",
                (review_id,),
            ).fetchone()
            if rev is None:
                return UndoReviewResult(status=UndoReviewStatus.NOT_FOUND)
            card_id = int(rev["card_id"])
            latest = conn.execute(
                "SELECT MAX(id) FROM reviews WHERE card_id = ?",
                (card_id,),
            ).fetchone()
            if latest is None or int(latest[0]) != int(rev["id"]):
                return UndoReviewResult(status=UndoReviewStatus.NOT_LATEST)
            if not rev["prev_state"]:
                return UndoReviewResult(status=UndoReviewStatus.NOT_FOUND)
            try:
                prev = json.loads(rev["prev_state"])
            except (TypeError, ValueError):
                return UndoReviewResult(status=UndoReviewStatus.NOT_FOUND)
            if not isinstance(prev, dict):
                return UndoReviewResult(status=UndoReviewStatus.NOT_FOUND)

            conn.execute(
                """UPDATE cards
                      SET stability = ?, difficulty = ?, state = ?, interval_days = ?,
                          reps = ?, lapses = ?, last_review = ?, due_at = ?
                    WHERE id = ?""",
                (
                    float(prev.get("stability") or 0.0),
                    float(prev.get("difficulty") or 0.0),
                    str(prev.get("state") or srs.STATE_NEW),
                    float(prev.get("interval_days") or 0.0),
                    int(prev.get("reps") or 0),
                    int(prev.get("lapses") or 0),
                    prev.get("last_review"),
                    prev.get("due_at") or now_iso(),
                    card_id,
                ),
            )
            conn.execute("DELETE FROM reviews WHERE id = ?", (review_id,))
            event_id = prev.get("event_id")
            if isinstance(event_id, int):
                conn.execute("DELETE FROM events WHERE id = ? AND kind = 'review'", (event_id,))
            else:
                conn.execute(
                    """DELETE FROM events
                        WHERE id = (
                            SELECT id FROM events
                             WHERE kind = 'review' AND at = ?
                             ORDER BY id DESC LIMIT 1
                        )""",
                    (rev["reviewed_at"],),
                )
            restored = conn.execute(
                f"{_CARD_SELECT} WHERE c.id = ?",
                (card_id,),
            ).fetchone()
        if restored is None:
            return UndoReviewResult(status=UndoReviewStatus.NOT_FOUND)
        self._notify_change(restored["language_pair"])
        return UndoReviewResult(
            status=UndoReviewStatus.RESTORED,
            card=self._card_row(restored),
        )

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
        """Undo ``review_id`` and return either the restored card or a typed :class:`UndoReviewResult`."""
        result = self._undo_review_result(review_id)
        if with_status:
            return result
        return result.card

    def due_count(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> int:
        if language_pair:
            return int(
                self._db.conn.execute(
                    """SELECT COUNT(*) FROM cards
                        WHERE language_pair = ?
                          AND due_at IS NOT NULL AND due_at <= ?
                          AND NOT (reps = 0 AND lapses = 0)""",
                    (language_pair, now_iso()),
                ).fetchone()[0]
            )
        return int(
            self._db.conn.execute(
                """SELECT COUNT(*) FROM cards
                    WHERE due_at IS NOT NULL AND due_at <= ?
                      AND NOT (reps = 0 AND lapses = 0)""",
                (now_iso(),),
            ).fetchone()[0]
        )

    def new_ready_count(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> int:
        if language_pair:
            return int(
                self._db.conn.execute(
                    """SELECT COUNT(*) FROM cards
                        WHERE language_pair = ? AND reps = 0 AND lapses = 0""",
                    (language_pair,),
                ).fetchone()[0]
            )
        return int(
            self._db.conn.execute(
                "SELECT COUNT(*) FROM cards WHERE reps = 0 AND lapses = 0"
            ).fetchone()[0]
        )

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

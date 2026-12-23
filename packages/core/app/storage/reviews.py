"""FSRS-4.5 review queue, review recording, and atomic undo persistence."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any, Literal, overload

from .. import srs
from ..languages import DEFAULT_PAIR_ID
from .db import Database, now_iso
from .search_text import _deserialize_context_runs

_CARD_SELECT = """
    SELECT c.id AS card_id, c.due_at, c.stability, c.difficulty, c.state,
           c.interval_days, c.reps, c.lapses, c.last_review,
           w.id AS word_id, w.term, w.lemma, w.gloss, w.pos, w.note,
           w.reading, w.hanja, w.ipa, w.pronunciation_note,
           w.context, w.context_runs, w.article_slug, w.language_pair
      FROM cards c JOIN words w ON w.id = c.word_id
"""


class UndoReviewStatus(Enum):
    """Typed outcome for :meth:`ReviewRepo.undo_review`."""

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


class ReviewRepo:
    def __init__(
        self,
        db: Database,
        *,
        on_change: Callable[[str | None], Any] | None = None,
    ) -> None:
        self._db = db
        self._on_change = on_change

    def _notify_change(self, language_pair: str | None = None) -> None:
        if self._on_change is not None:
            self._on_change(language_pair)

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

    def due_cards(
        self,
        *,
        limit: int = 40,
        include_new: int = 12,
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

    def review_count(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> int:
        if language_pair:
            return int(
                self._db.conn.execute(
                    "SELECT COUNT(*) FROM reviews WHERE language_pair = ?", (language_pair,)
                ).fetchone()[0]
            )
        return int(self._db.conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0])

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

"""Vocabulary write operations (add, backfill, update, delete) and delta notifications."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence
from typing import Any

from .. import srs
from ..languages import DEFAULT_PAIR_ID, fold_text
from .db import Database, now_iso
from .search_text import (
    _SEARCH_COLS,
    _deserialize_context_runs,
    _serialize_context_runs,
    build_word_search_text,
)

_BACKFILL_AID_COLS = ("reading", "hanja", "ipa", "pronunciation_note")
_UPDATABLE_WORD_FIELDS = frozenset(
    {"gloss", "pos", "context", "note", "reading", "hanja", "ipa", "pronunciation_note"}
)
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


def _normalize_word_row(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data.pop("search_text", None)
    data.pop("term_folded", None)
    data["context_runs"] = _deserialize_context_runs(data.get("context_runs"))
    return data


def _compute_aid_backfill(
    existing: sqlite3.Row,
    incoming_aids: dict[str, str | None],
) -> dict[str, str]:
    backfill: dict[str, str] = {}
    for col in _BACKFILL_AID_COLS:
        current_val = existing[col]
        incoming_val = incoming_aids[col]
        if (
            (current_val is None or not str(current_val).strip())
            and isinstance(incoming_val, str)
            and incoming_val.strip()
        ):
            backfill[col] = incoming_val.strip()
    return backfill


def _backfill_existing_word(
    conn: sqlite3.Connection,
    existing: sqlite3.Row,
    incoming_aids: dict[str, str | None],
) -> tuple[dict[str, Any], bool]:
    backfill_updates = _compute_aid_backfill(existing, incoming_aids)
    if not backfill_updates:
        return _normalize_word_row(existing), False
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
    refreshed = conn.execute(
        "SELECT * FROM words WHERE id = ?", (existing["id"],)
    ).fetchone()
    return _normalize_word_row(refreshed), True


def _insert_word_and_card(
    conn: sqlite3.Connection,
    *,
    key: str,
    clean_term: str,
    gloss: str | None,
    pos: str | None,
    note: str | None,
    reading: str | None,
    hanja: str | None,
    ipa: str | None,
    pronunciation_note: str | None,
    article_slug: str | None,
    context: str | None,
    serialized_runs: str | None,
    stamp: str,
    language_pair: str,
    search_text: str,
    term_folded: str,
) -> dict[str, Any]:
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
        "INSERT INTO cards (word_id, kind, state, due_at, language_pair) VALUES (?, 'recall', ?, ?, ?)",
        (word_id, srs.STATE_NEW, stamp, language_pair),
    )
    row = conn.execute("SELECT * FROM words WHERE id = ?", (word_id,)).fetchone()
    return _normalize_word_row(row)


def _build_update_payload(
    row: sqlite3.Row,
    updates: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    merged = {col: row[col] for col in _SEARCH_COLS}
    for col, val in updates.items():
        if col in merged:
            merged[col] = val
    updates_with_search: dict[str, Any] = {
        **updates,
        "search_text": build_word_search_text(merged),
    }
    if "context" in updates and (updates["context"] or "") != (row["context"] or ""):
        updates_with_search["context_runs"] = None
    return updates_with_search, merged


class VocabularyWrites:
    """Write-side collaborator for :class:`VocabularyRepo`."""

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
            if existing is not None:
                data, backfilled = _backfill_existing_word(conn, existing, incoming_aids)
            else:
                data = _insert_word_and_card(
                    conn,
                    key=key,
                    clean_term=clean_term,
                    gloss=gloss,
                    pos=pos,
                    note=note,
                    reading=reading,
                    hanja=hanja,
                    ipa=ipa,
                    pronunciation_note=pronunciation_note,
                    article_slug=article_slug,
                    context=context,
                    serialized_runs=serialized_runs,
                    stamp=stamp,
                    language_pair=language_pair,
                    search_text=search_text,
                    term_folded=term_folded,
                )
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
        updates = {k: v for k, v in fields.items() if k in _UPDATABLE_WORD_FIELDS}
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
            updates_with_search, merged = _build_update_payload(row, updates)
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


__all__ = ["VocabularyWrites"]

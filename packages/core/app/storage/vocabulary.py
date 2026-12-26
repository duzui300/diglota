"""Backwards-compatible facade composing vocabulary write and query collaborators."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence
from typing import Any

from ..languages import DEFAULT_PAIR_ID
from .db import Database
from .reviews import UndoReviewResult, UndoReviewStatus
from .search_text import build_word_search_text
from .vocabulary_queries import (
    _STAGE_CASE_SQL,
    VocabularyQueries,
    _escape_like,
    attach_previews,
    hydrate_word_row,
)
from .vocabulary_writes import VocabularyWrites


class VocabularyRepo:
    """Facade delegating vocabulary writes and queries to focused collaborators."""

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
        self._writes = VocabularyWrites(
            db,
            on_change=on_change,
            on_vocab_change=on_vocab_change,
            on_vocab_delta=on_vocab_delta,
        )
        self._queries = VocabularyQueries(db)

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
        return self._writes.add_word(
            term=term,
            gloss=gloss,
            lemma=lemma,
            pos=pos,
            note=note,
            reading=reading,
            hanja=hanja,
            ipa=ipa,
            pronunciation_note=pronunciation_note,
            article_slug=article_slug,
            context=context,
            context_runs=context_runs,
            language_pair=language_pair,
        )

    def delete_word(self, word_id: int) -> bool:
        return self._writes.delete_word(word_id)

    def update_word(self, word_id: int, **fields: Any) -> bool:
        return self._writes.update_word(word_id, **fields)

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
        return self._queries.list_words(
            limit=limit,
            offset=offset,
            search=search,
            article_slugs=article_slugs,
            stage=stage,
            sort=sort,
            language_pair=language_pair,
            include_preview=include_preview,
        )

    def list_deck_terms(
        self,
        *,
        limit: int = 2000,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> list[dict[str, Any]]:
        return self._queries.list_deck_terms(limit=limit, language_pair=language_pair)

    def list_deck_stages(
        self,
        *,
        limit: int = 2000,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> list[dict[str, Any]]:
        return self._queries.list_deck_stages(limit=limit, language_pair=language_pair)

    def list_glossary_words(
        self,
        *,
        limit: int = 5000,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> list[dict[str, Any]]:
        return self._queries.list_glossary_words(limit=limit, language_pair=language_pair)

    def count_words(
        self,
        *,
        search: str | None = None,
        article_slugs: Sequence[str] | None = None,
        stage: str | None = None,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> int:
        return self._queries.count_words(
            search=search,
            article_slugs=article_slugs,
            stage=stage,
            language_pair=language_pair,
        )

    def stage_counts(
        self,
        *,
        search: str | None = None,
        article_slugs: Sequence[str] | None = None,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> dict[str, int]:
        return self._queries.stage_counts(
            search=search,
            article_slugs=article_slugs,
            language_pair=language_pair,
        )

    def get_word(self, word_id: int, *, include_preview: bool = False) -> dict[str, Any] | None:
        return self._queries.get_word(word_id, include_preview=include_preview)

    def word_count(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> int:
        return self._queries.word_count(language_pair=language_pair)

    def known_terms(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> set[str]:
        return self._queries.known_terms(language_pair=language_pair)

    def export_rows(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> Sequence[sqlite3.Row]:
        return self._queries.export_rows(language_pair=language_pair)

    @staticmethod
    def attach_previews(rows: Sequence[dict[str, Any]]) -> Sequence[dict[str, Any]]:
        return attach_previews(rows)

    @staticmethod
    def _escape_like(text: str) -> str:
        return _escape_like(text)

    @staticmethod
    def _word_row(row: sqlite3.Row, *, include_preview: bool = True) -> dict[str, Any]:
        return hydrate_word_row(row, include_preview=include_preview)


__all__ = [
    "_STAGE_CASE_SQL",
    "UndoReviewResult",
    "UndoReviewStatus",
    "VocabularyRepo",
    "build_word_search_text",
]

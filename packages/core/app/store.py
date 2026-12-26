"""SQLite persistence facade composing domain repositories under :mod:`app.storage`."""

from __future__ import annotations

import sqlite3
import threading
from collections import deque
from collections.abc import Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Literal, overload

from .languages import DEFAULT_PAIR_ID
from .storage import (
    SCHEMA,
    Database,
    OpsRepo,
    ReadingRepo,
    ReviewRepo,
    UndoReviewResult,
    VocabularyRepo,
    now_iso,
    parse_iso,
)
from .storage import days_ago as _days_ago


class Store:
    """High-level SQLite store backed by domain repositories."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.db = Database(self.path)
        self._rev_lock = threading.Lock()
        self._deck_rev_seq = 0
        self._deck_global_rev = 0
        self._deck_revisions: dict[str, int] = {}
        self._vocab_rev_seq = 0
        self._vocab_global_rev = 0
        self._vocab_revisions: dict[str, int] = {}
        # Bounded per-pair vocabulary mutation log: pair_id -> deque[(prev_pair_rev, new_pair_rev, delta)].
        self._vocab_deltas: dict[str, deque[tuple[int, int, dict[str, Any]]]] = {}
        self.vocab = VocabularyRepo(
            self.db,
            on_change=self._bump_deck_revision,
            on_vocab_change=self._bump_vocab_revision,
            on_vocab_delta=self._record_vocab_delta,
        )
        self.reviews = ReviewRepo(self.db, on_change=self._bump_deck_revision)
        self.reading = ReadingRepo(self.db)
        self.ops = OpsRepo(self.db)

    def _bump_deck_revision(self, language_pair: str | None = None) -> int:
        with self._rev_lock:
            self._deck_rev_seq += 1
            rev = self._deck_rev_seq
            if language_pair:
                self._deck_revisions[language_pair] = rev
            else:
                self._deck_global_rev = rev
                self._deck_revisions.clear()
            return rev

    def _bump_vocab_revision(self, language_pair: str | None = None) -> int:
        return self._record_vocab_delta(language_pair, None)

    def _record_vocab_delta(
        self,
        language_pair: str | None = None,
        delta: dict[str, Any] | None = None,
    ) -> int:
        with self._rev_lock:
            self._vocab_rev_seq += 1
            rev = self._vocab_rev_seq
            if language_pair:
                prev_rev = max(
                    self._vocab_revisions.get(language_pair, 0),
                    self._vocab_global_rev,
                )
                self._vocab_revisions[language_pair] = rev
                if delta is not None:
                    buf = self._vocab_deltas.get(language_pair)
                    if buf is None:
                        buf = deque(maxlen=256)
                        self._vocab_deltas[language_pair] = buf
                    buf.append((prev_rev, rev, delta))
                else:
                    self._vocab_deltas.pop(language_pair, None)
            else:
                self._vocab_global_rev = rev
                self._vocab_revisions.clear()
                self._vocab_deltas.clear()
            return rev

    def vocab_deltas_since(
        self,
        language_pair: str,
        since_rev: int,
    ) -> tuple[int, list[dict[str, Any]] | None]:
        """Return ``(current_rev, deltas)`` since ``since_rev``, or ``None`` if a full resync is required."""
        with self._rev_lock:
            current_rev = max(
                self._vocab_revisions.get(language_pair, 0),
                self._vocab_global_rev,
            )
            if since_rev == current_rev:
                return current_rev, []
            if since_rev < self._vocab_global_rev or since_rev > current_rev:
                return current_rev, None
            buf = self._vocab_deltas.get(language_pair)
            if not buf:
                return current_rev, None
            deltas: list[dict[str, Any]] = []
            cursor = since_rev
            for prev_rev, new_rev, payload in buf:
                if new_rev <= since_rev:
                    continue
                if prev_rev != cursor:
                    return current_rev, None
                deltas.append(payload)
                cursor = new_rev
            if cursor != current_rev:
                return current_rev, None
            return current_rev, deltas

    def deck_revision(self, language_pair: str | None = DEFAULT_PAIR_ID) -> int:
        """Return the monotonic in-process deck revision for ``language_pair``."""
        with self._rev_lock:
            if language_pair:
                return max(self._deck_revisions.get(language_pair, 0), self._deck_global_rev)
            return self._deck_rev_seq

    def vocab_revision(self, language_pair: str | None = DEFAULT_PAIR_ID) -> int:
        """Return the monotonic in-process vocabulary content revision for ``language_pair``."""
        with self._rev_lock:
            if language_pair:
                return max(self._vocab_revisions.get(language_pair, 0), self._vocab_global_rev)
            return self._vocab_rev_seq

    @property
    def conn(self) -> sqlite3.Connection:
        return self.db.conn

    def write(self) -> AbstractContextManager[sqlite3.Connection]:
        return self.db.write()

    def close(self) -> None:
        self.db.close()

    def add_word(
        self, *, term: str, gloss: str | None = None, lemma: str | None = None,
        pos: str | None = None, note: str | None = None,
        reading: str | None = None, hanja: str | None = None,
        ipa: str | None = None, pronunciation_note: str | None = None,
        article_slug: str | None = None, context: str | None = None,
        context_runs: Sequence[dict[str, Any]] | None = None,
        language_pair: str = DEFAULT_PAIR_ID,
    ) -> dict[str, Any]:
        return self.vocab.add_word(
            term=term, gloss=gloss, lemma=lemma, pos=pos, note=note,
            reading=reading, hanja=hanja, ipa=ipa, pronunciation_note=pronunciation_note,
            article_slug=article_slug, context=context, context_runs=context_runs,
            language_pair=language_pair,
        )

    def list_words(
        self, *, limit: int = 500, offset: int = 0, search: str | None = None,
        article_slugs: Sequence[str] | None = None, stage: str | None = None,
        sort: str | None = None,
        language_pair: str | None = DEFAULT_PAIR_ID, include_preview: bool = True,
    ) -> list[dict[str, Any]]:
        return self.vocab.list_words(
            limit=limit, offset=offset, search=search, article_slugs=article_slugs,
            stage=stage, sort=sort, language_pair=language_pair, include_preview=include_preview,
        )

    def list_deck_terms(
        self,
        *,
        limit: int = 2000,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> list[dict[str, Any]]:
        return self.vocab.list_deck_terms(limit=limit, language_pair=language_pair)

    def list_deck_stages(
        self,
        *,
        limit: int = 2000,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> list[dict[str, Any]]:
        return self.vocab.list_deck_stages(limit=limit, language_pair=language_pair)

    def list_glossary_words(
        self,
        *,
        limit: int = 5000,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> list[dict[str, Any]]:
        return self.vocab.list_glossary_words(limit=limit, language_pair=language_pair)

    def count_words(
        self, *, search: str | None = None, article_slugs: Sequence[str] | None = None,
        stage: str | None = None, language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> int:
        return self.vocab.count_words(
            search=search, article_slugs=article_slugs, stage=stage, language_pair=language_pair
        )

    def stage_counts(
        self, *, search: str | None = None, article_slugs: Sequence[str] | None = None,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> dict[str, int]:
        return self.vocab.stage_counts(
            search=search, article_slugs=article_slugs, language_pair=language_pair
        )

    def get_word(self, word_id: int, *, include_preview: bool = False) -> dict[str, Any] | None:
        return self.vocab.get_word(word_id, include_preview=include_preview)

    def attach_previews(self, rows: Sequence[dict[str, Any]]) -> Sequence[dict[str, Any]]:
        return self.vocab.attach_previews(rows)

    def word_count(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> int:
        return self.vocab.word_count(language_pair=language_pair)

    def review_count(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> int:
        return self.reviews.review_count(language_pair=language_pair)

    def known_terms(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> set[str]:
        return self.vocab.known_terms(language_pair=language_pair)

    def delete_word(self, word_id: int) -> bool:
        return self.vocab.delete_word(word_id)

    def update_word(self, word_id: int, **fields: Any) -> bool:
        return self.vocab.update_word(word_id, **fields)

    def due_cards(
        self, *, limit: int = 40, include_new: int = 12,
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> list[dict[str, Any]]:
        return self.reviews.due_cards(limit=limit, include_new=include_new, language_pair=language_pair)

    def review_card(self, card_id: int, rating: int | str, *, elapsed_ms: int = 0) -> dict[str, Any]:
        return self.reviews.review_card(card_id, rating, elapsed_ms=elapsed_ms)

    def record_review(self, card_id: int, rating: int | str, *, elapsed_ms: int = 0) -> dict[str, Any]:
        return self.reviews.record_review(card_id, rating, elapsed_ms=elapsed_ms)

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
        if with_status:
            return self.reviews.undo_review(review_id, with_status=True)
        return self.reviews.undo_review(review_id, with_status=False)

    def due_count(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> int:
        return self.reviews.due_count(language_pair=language_pair)

    def new_ready_count(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> int:
        return self.reviews.new_ready_count(language_pair=language_pair)

    def export_rows(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> Sequence[sqlite3.Row]:
        return self.vocab.export_rows(language_pair=language_pair)

    def log_lookup(
        self, *, term: str, lemma: str | None = None, gloss: str | None = None,
        article_slug: str | None = None, context: str | None = None,
        language_pair: str = DEFAULT_PAIR_ID,
    ) -> None:
        self.reading.log_lookup(
            term=term, lemma=lemma, gloss=gloss, article_slug=article_slug,
            context=context, language_pair=language_pair,
        )

    def frequent_lookups(
        self, *, minimum: int = 2, limit: int = 12,
        skip: frozenset[str] | set[str] = frozenset(),
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> list[dict[str, Any]]:
        return self.reading.frequent_lookups(
            minimum=minimum, limit=limit, skip=skip, language_pair=language_pair
        )

    def lookup_count(self, lemma: str, *, language_pair: str = DEFAULT_PAIR_ID) -> int:
        return self.reading.lookup_count(lemma, language_pair=language_pair)

    def progress_for(self, slug: str, *, language_pair: str = DEFAULT_PAIR_ID) -> dict[str, Any]:
        return self.reading.progress_for(slug, language_pair=language_pair)

    def all_progress(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> dict[str, dict[str, Any]]:
        return self.reading.all_progress(language_pair=language_pair)

    def save_progress(
        self, slug: str, *, position: float | None = None,
        seconds: int = 0, completed: bool = False,
        language_pair: str = DEFAULT_PAIR_ID,
    ) -> None:
        self.reading.save_progress(
            slug, position=position, seconds=seconds, completed=completed,
            language_pair=language_pair,
        )

    def log_event(
        self, kind: str, *, slug: str | None = None, amount: float = 0.0,
        language_pair: str = DEFAULT_PAIR_ID,
    ) -> None:
        self.reading.log_event(kind, slug=slug, amount=amount, language_pair=language_pair)

    def activity(self, days: int = 30, *, language_pair: str = DEFAULT_PAIR_ID) -> list[dict[str, Any]]:
        return self.reading.activity(days=days, language_pair=language_pair)

    def streak(self, *, language_pair: str = DEFAULT_PAIR_ID) -> dict[str, int]:
        return self.reading.streak(language_pair=language_pair)

    def stats(self, *, language_pair: str = DEFAULT_PAIR_ID) -> dict[str, Any]:
        return self.reading.stats(
            word_count=self.word_count(language_pair=language_pair),
            due_count=self.due_count(language_pair=language_pair),
            language_pair=language_pair,
        )

    def cache_get(self, key: str, *, max_age_seconds: int | None = None) -> Any | None:
        return self.ops.cache_get(key, max_age_seconds=max_age_seconds)

    def cache_put(self, key: str, value: Any) -> None:
        self.ops.cache_put(key, value)

    def cache_put_many(self, items: Sequence[tuple[str, Any]]) -> None:
        self.ops.cache_put_many(items)

    def cache_forget(self, key: str) -> None:
        self.ops.cache_forget(key)

    def save_job(self, job: dict[str, Any]) -> None:
        self.ops.save_job(job)

    def list_jobs(self, limit: int = 30, *, language_pair: str | None = None) -> list[dict[str, Any]]:
        return self.ops.list_jobs(limit=limit, language_pair=language_pair)

    def delete_job(self, job_id: str) -> None:
        self.ops.delete_job(job_id)

    def clear_finished_jobs(self) -> int:
        return self.ops.clear_finished_jobs()

    def reset(self, keep_words: bool = False) -> None:
        self.db.reset(keep_words=keep_words)
        self._bump_deck_revision(None)
        if not keep_words:
            self._bump_vocab_revision(None)

    def backup(self, folder: Path) -> Path:
        return self.db.backup(folder)

    def forget_article(self, slug: str, *, language_pair: str | None = None) -> None:
        self.db.forget_article(slug, language_pair=language_pair)


__all__ = ["SCHEMA", "Store", "_days_ago", "now_iso", "parse_iso"]

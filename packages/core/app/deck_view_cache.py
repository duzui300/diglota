"""Thread-safe per-pair cache for article deck views keyed by deck revision and expiry."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime
from typing import Any

from . import vocab
from .languages import get_pair_or_default
from .store import Store


class DeckViewCache:
    """Per-pair cache of ``(known_terms, stage_map)`` invalidated by deck revision or due expiry."""

    def __init__(self, store: Store, *, deck_page_limit: int = 5000) -> None:
        self._store = store
        self._deck_page_limit = deck_page_limit
        self._lock = threading.Lock()
        # Bounded per-pair cache: pair_id -> (deck_rev, known_terms, stage_map, next_due_at).
        self._cache: dict[
            str, tuple[int, list[str], dict[str, Any], datetime | None]
        ] = {}

    def get(
        self,
        pair_id: str,
        *,
        deck_rev: int | None = None,
        deck_provider: Callable[[], list[dict[str, Any]]] | None = None,
        now: datetime | None = None,
    ) -> tuple[list[str], dict[str, Any]]:
        """Return cached ``(known, known_stages)`` for ``pair_id`` keyed by deck revision."""
        ref_now = now or vocab._utcnow()
        rev = self._store.deck_revision(pair_id) if deck_rev is None else deck_rev
        with self._lock:
            cached = self._cache.get(pair_id)
            if (
                cached is not None
                and cached[0] == rev
                and (cached[3] is None or ref_now < cached[3])
            ):
                return cached[1], cached[2]

        deck = (
            deck_provider()
            if deck_provider is not None
            else self._store.list_words(
                limit=self._deck_page_limit, include_preview=False, language_pair=pair_id
            )
        )
        known_set = {w.get("lemma") or "" for w in deck} | {w.get("term") or "" for w in deck}
        known = sorted(term for term in known_set if term)
        stage_map, next_due_at = vocab.known_stage_map_with_next_due(
            deck, pair=get_pair_or_default(pair_id), now=ref_now
        )

        with self._lock:
            if self._store.deck_revision(pair_id) == rev:
                self._cache[pair_id] = (rev, known, stage_map, next_due_at)
        return known, stage_map

    def invalidate(self, pair_id: str | None = None) -> None:
        """Clear cached deck views for ``pair_id``, or for all pairs when ``pair_id`` is ``None``."""
        with self._lock:
            if pair_id is None:
                self._cache.clear()
            else:
                self._cache.pop(pair_id, None)

    def is_cached(self, pair_id: str) -> bool:
        """Return whether ``pair_id`` currently has a cached deck view."""
        with self._lock:
            return pair_id in self._cache


__all__ = ["DeckViewCache"]

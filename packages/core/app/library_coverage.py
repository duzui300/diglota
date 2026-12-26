"""Thread-safe article coverage cache and batch stem-memoized resolution."""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterable
from typing import Any

from . import vocab
from .diglot import Article
from .languages import DEFAULT_PAIR, get_pair_or_default

DEFAULT_MAX_ENTRIES = 512


def _normalise_term(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _normalise_deck(deck: Iterable[dict[str, Any]]) -> set[str]:
    known_norm = {_normalise_term(w.get("term") or "") for w in deck}
    known_norm |= {_normalise_term(w.get("lemma") or "") for w in deck}
    known_norm.discard("")
    return known_norm


def _default_deck_signature(deck: Iterable[dict[str, Any]]) -> int:
    return hash(
        tuple(
            sorted(
                (
                    str(word.get("term") or ""),
                    str(word.get("lemma") or ""),
                    str(word.get("gloss") or ""),
                )
                for word in deck
            )
        )
    )


class CoverageCache:
    """Thread-safe bounded cache for per-article vocabulary coverage results."""

    def __init__(
        self,
        *,
        default_pair_id: str = DEFAULT_PAIR.id,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        signature_fn: Callable[[Iterable[dict[str, Any]]], int] | None = None,
    ) -> None:
        self._default_pair_id = default_pair_id
        self._max_entries = max(1, int(max_entries))
        self._signature_fn = signature_fn or _default_deck_signature
        self._lock = threading.Lock()
        self._entries: dict[tuple[int, tuple[Any, ...], str], dict[str, Any]] = {}

    def clear(self) -> None:
        """Drop all cached coverage entries."""
        with self._lock:
            self._entries.clear()

    def _resolve_pair_id(
        self,
        article: Article,
        *,
        pair_id: str | None = None,
        default_pair_id: str | None = None,
    ) -> str:
        return (
            getattr(article, "language_pair", None)
            or pair_id
            or default_pair_id
            or self._default_pair_id
        )

    def _deck_key_for(
        self,
        art_pair_id: str,
        deck: list[dict[str, Any]] | None,
        *,
        sig: int | None,
        deck_rev: int | None,
        deck_provider: Callable[[], list[dict[str, Any]]] | None,
    ) -> tuple[tuple[Any, ...], list[dict[str, Any]] | None]:
        if deck_rev is not None:
            return ("rev", art_pair_id, deck_rev), deck
        if sig is not None:
            return ("sig", sig), deck
        resolved_deck = deck if deck is not None else (deck_provider() if deck_provider is not None else [])
        return ("sig", self._signature_fn(resolved_deck)), resolved_deck

    def _prune_locked(
        self,
        *,
        revision: int,
        art_pair_id: str,
        deck_rev: int | None,
        deck_key: tuple[Any, ...],
    ) -> None:
        if deck_rev is not None:
            self._entries = {
                k: v
                for k, v in self._entries.items()
                if not (
                    len(k[1]) == 3
                    and k[1][0] == "rev"
                    and k[1][1] == art_pair_id
                    and k[1][2] != deck_rev
                )
            }
        if len(self._entries) >= self._max_entries:
            self._entries = {
                k: v
                for k, v in self._entries.items()
                if k[0] == revision and k[1] == deck_key
            }

    def get_or_compute(
        self,
        article: Article,
        *,
        revision: int,
        measure: Callable[..., dict[str, Any]],
        deck: list[dict[str, Any]] | None = None,
        sig: int | None = None,
        deck_rev: int | None = None,
        deck_provider: Callable[[], list[dict[str, Any]]] | None = None,
        known_stems: set[str] | None = None,
        known_norm: set[str] | None = None,
        pair_id: str | None = None,
        default_pair_id: str | None = None,
        cache_key: str | None = None,
    ) -> dict[str, Any]:
        """Return cached coverage for ``article`` or compute and store it."""
        art_pair_id = self._resolve_pair_id(
            article, pair_id=pair_id, default_pair_id=default_pair_id
        )
        deck_key, resolved_deck = self._deck_key_for(
            art_pair_id,
            deck,
            sig=sig,
            deck_rev=deck_rev,
            deck_provider=deck_provider,
        )
        entry_key = cache_key if cache_key is not None else article.slug
        full_cache_key = (revision, deck_key, entry_key)
        with self._lock:
            hit = self._entries.get(full_cache_key)
        if hit is not None:
            return hit

        if resolved_deck is None:
            resolved_deck = deck_provider() if deck_provider is not None else []
        result = measure(
            article,
            resolved_deck,
            known_stems=known_stems,
            known_norm=known_norm,
        )
        with self._lock:
            self._prune_locked(
                revision=revision,
                art_pair_id=art_pair_id,
                deck_rev=deck_rev,
                deck_key=deck_key,
            )
            self._entries[full_cache_key] = result
        return result

    def resolve_batch(
        self,
        articles: Iterable[Article],
        *,
        revision: int,
        measure: Callable[..., dict[str, Any]],
        deck: list[dict[str, Any]] | None = None,
        sig: int | None = None,
        deck_rev: int | None = None,
        deck_provider: Callable[[], list[dict[str, Any]]] | None = None,
        pair_id: str | None = None,
        default_pair_id: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Resolve coverage for multiple articles, memoizing stems once per language pair."""
        article_list = list(articles)
        if not article_list:
            return {}

        resolved_deck = deck
        fallback_sig = sig
        if deck_rev is None and fallback_sig is None:
            if resolved_deck is None:
                resolved_deck = deck_provider() if deck_provider is not None else []
            fallback_sig = self._signature_fn(resolved_deck)

        stems_by_pair: dict[str, set[str]] = {}
        known_norm: set[str] | None = None
        results: dict[str, dict[str, Any]] = {}

        for art in article_list:
            art_pair_id = self._resolve_pair_id(
                art, pair_id=pair_id, default_pair_id=default_pair_id
            )
            deck_key: tuple[Any, ...] = (
                ("rev", art_pair_id, deck_rev) if deck_rev is not None else ("sig", fallback_sig)
            )
            with self._lock:
                hit = self._entries.get((revision, deck_key, art.slug))
            if hit is not None:
                results[art.slug] = hit
                continue

            if resolved_deck is None:
                resolved_deck = deck_provider() if deck_provider is not None else []
            pair = get_pair_or_default(getattr(art, "language_pair", None))
            if pair.id not in stems_by_pair:
                stems_by_pair[pair.id] = vocab.known_stems(resolved_deck, pair=pair)
            if known_norm is None:
                known_norm = _normalise_deck(resolved_deck)

            results[art.slug] = self.get_or_compute(
                art,
                revision=revision,
                measure=measure,
                deck=resolved_deck,
                sig=fallback_sig if deck_rev is None else None,
                deck_rev=deck_rev,
                known_stems=stems_by_pair[pair.id],
                known_norm=known_norm,
                pair_id=pair_id,
                default_pair_id=default_pair_id,
            )
        return results

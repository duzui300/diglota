"""Thread-safe per-pair glossary cache with single-flight rebuild coordination."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from .glossary import Glossary, LayeredGlossary
from .languages import LanguagePair, get_pair_or_default
from .library import Library
from .store import Store

log = logging.getLogger("diglot")

_FlightKey = tuple[str, int, int, int]
_UNPATCHED_GLOSSARY_BUILD = Glossary.build


@dataclass
class _GlossaryFlight:
    """Single-flight coordination state for a concurrent glossary rebuild."""

    event: threading.Event = field(default_factory=threading.Event)
    result: Glossary | None = None
    error: BaseException | None = None
    stale: bool = False


class GlossaryCache:
    """Unified per-pair glossary cache with single-flight rebuild and invalidation safety."""

    def __init__(
        self,
        *,
        store: Store,
        library: Library,
        get_active_pair: Callable[[], LanguagePair],
        resolve_pair: Callable[[LanguagePair | str | None], LanguagePair] | None = None,
    ) -> None:
        self._store = store
        self._library = library
        self._get_active_pair = get_active_pair
        self._resolve_pair_fn = resolve_pair
        self._lock = threading.Lock()
        self._epoch = 0
        # Unified per-pair cache: pair_id -> (lib_rev, vocab_rev, Glossary).
        self._entries: dict[str, tuple[int, int, Glossary]] = {}
        # Incremental per-pair layered state: pair_id -> (lib_rev, vocab_rev, LayeredGlossary).
        self._pair_states: dict[str, tuple[int, int, LayeredGlossary]] = {}
        self._pair_locks: dict[str, threading.Lock] = {}
        # Single-flight rebuild table: (pair_id, epoch, lib_rev, vocab_rev) -> flight.
        self._inflight: dict[_FlightKey, _GlossaryFlight] = {}
        self._active_fallback = Glossary(pair=get_active_pair())

    def _resolve_pair(self, pair: LanguagePair | str | None) -> LanguagePair:
        if self._resolve_pair_fn is not None:
            return self._resolve_pair_fn(pair)
        if pair is None:
            return self._get_active_pair()
        if isinstance(pair, LanguagePair):
            return pair
        if isinstance(pair, str) and pair.strip():
            return get_pair_or_default(pair.strip())
        return self._get_active_pair()

    @property
    def active_glossary(self) -> Glossary:
        """Return the cached glossary for the active pair, or an empty fallback."""
        active = self._get_active_pair()
        with self._lock:
            cached = self._entries.get(active.id)
            if cached is not None:
                return cached[2]
            if self._active_fallback.pair.id != active.id:
                self._active_fallback = Glossary(pair=active)
            return self._active_fallback

    @active_glossary.setter
    def active_glossary(self, value: Glossary) -> None:
        with self._lock:
            self._active_fallback = value
            self._entries.pop(value.pair.id, None)
            self._pair_states.pop(value.pair.id, None)

    def is_cached(self, pair_id: str) -> bool:
        """Return whether ``pair_id`` currently has a cached glossary entry."""
        with self._lock:
            return pair_id in self._entries

    def cached_revisions(self, pair_id: str) -> tuple[int, int] | None:
        """Return ``(lib_rev, vocab_rev)`` for ``pair_id``, or ``None`` if not cached."""
        with self._lock:
            cached = self._entries.get(pair_id)
            if cached is None:
                return None
            return cached[0], cached[1]

    def is_lock_free(self, *, timeout: float = 0.5) -> bool:
        """Check that the internal cache lock can be acquired without blocking."""
        acquired = self._lock.acquire(timeout=timeout)
        if acquired:
            self._lock.release()
        return acquired

    def invalidate(self) -> None:
        """Clear all cached glossaries and mark in-flight builds stale."""
        active = self._get_active_pair()
        with self._lock:
            self._epoch += 1
            self._entries.clear()
            self._pair_states.clear()
            self._pair_locks.clear()
            self._active_fallback = Glossary(pair=active)
            inflight = list(self._inflight.values())
            self._inflight.clear()
            for flight in inflight:
                flight.stale = True
                flight.event.set()

    def _acquire_or_join_flight(
        self,
        pair_id: str,
        lib_rev: int,
        vocab_rev: int,
    ) -> tuple[Glossary | None, _GlossaryFlight | None, _FlightKey | None, int, bool]:
        with self._lock:
            cached = self._entries.get(pair_id)
            if cached is not None and cached[0] == lib_rev and cached[1] == vocab_rev:
                return cached[2], None, None, self._epoch, False
            epoch = self._epoch
            flight_key: _FlightKey = (pair_id, epoch, lib_rev, vocab_rev)
            flight = self._inflight.get(flight_key)
            if flight is None:
                flight = _GlossaryFlight()
                self._inflight[flight_key] = flight
                return None, flight, flight_key, epoch, True
            return None, flight, flight_key, epoch, False

    def _pair_build_lock(self, pair_id: str) -> threading.Lock:
        with self._lock:
            lock = self._pair_locks.get(pair_id)
            if lock is None:
                lock = threading.Lock()
                self._pair_locks[pair_id] = lock
            return lock

    def _build_glossary(
        self, pair: LanguagePair
    ) -> tuple[int, int, Glossary, LayeredGlossary | None]:
        # Snapshot library and vocabulary revisions before reading articles and rows so
        # any concurrent mutation triggers a refresh on the next call.
        pair_id = pair.id
        if Glossary.build is not _UNPATCHED_GLOSSARY_BUILD:
            snapshot_lib_rev = self._library.revision
            snapshot_vocab_rev = self._store.vocab_revision(pair_id)
            articles = [entry.article for entry in self._library.all(pair_id=pair_id)]
            deck = self._store.list_glossary_words(limit=5000, language_pair=pair_id)
            rebuilt = Glossary(pair=pair).build(articles, deck)
            return snapshot_lib_rev, snapshot_vocab_rev, rebuilt, None

        pair_lock = self._pair_build_lock(pair_id)
        with pair_lock:
            with self._lock:
                state_entry = self._pair_states.get(pair_id)

            snapshot_lib_rev = self._library.revision
            if state_entry is None:
                snapshot_vocab_rev = self._store.vocab_revision(pair_id)
                articles = [entry.article for entry in self._library.all(pair_id=pair_id)]
                deck = self._store.list_glossary_words(limit=5000, language_pair=pair_id)
                layered = LayeredGlossary(pair=pair)
                layered.sync_corpus(articles)
                layered.rebuild_deck(deck)
                return snapshot_lib_rev, snapshot_vocab_rev, layered.glossary, layered

            state_lib_rev, state_vocab_rev, layered = state_entry
            if snapshot_lib_rev != state_lib_rev:
                articles = [entry.article for entry in self._library.all(pair_id=pair_id)]
                layered.sync_corpus(articles)

            snapshot_vocab_rev, deltas = self._store.vocab_deltas_since(pair_id, state_vocab_rev)
            if deltas is None:
                deck = self._store.list_glossary_words(limit=5000, language_pair=pair_id)
                layered.rebuild_deck(deck)
            elif deltas:
                layered.apply_deck_deltas(deltas)
            return snapshot_lib_rev, snapshot_vocab_rev, layered.glossary, layered

    def _fail_flight(self, flight_key: _FlightKey, flight: _GlossaryFlight, exc: BaseException) -> None:
        with self._lock:
            if self._inflight.get(flight_key) is flight:
                self._inflight.pop(flight_key, None)
            flight.error = exc
            flight.event.set()

    def _complete_flight(
        self,
        pair_id: str,
        flight_key: _FlightKey,
        flight: _GlossaryFlight,
        epoch: int,
        snapshot_lib_rev: int,
        snapshot_vocab_rev: int,
        rebuilt: Glossary,
        layered: LayeredGlossary | None = None,
    ) -> Glossary:
        with self._lock:
            if self._inflight.get(flight_key) is flight:
                self._inflight.pop(flight_key, None)
            if self._epoch != epoch:
                result = rebuilt
            else:
                cached = self._entries.get(pair_id)
                if cached is not None and (
                    snapshot_lib_rev < cached[0]
                    or snapshot_vocab_rev < cached[1]
                    or (snapshot_lib_rev == cached[0] and snapshot_vocab_rev == cached[1])
                ):
                    result = cached[2]
                else:
                    self._entries[pair_id] = (snapshot_lib_rev, snapshot_vocab_rev, rebuilt)
                    if layered is not None:
                        self._pair_states[pair_id] = (snapshot_lib_rev, snapshot_vocab_rev, layered)
                    else:
                        self._pair_states.pop(pair_id, None)
                    log.info("glossary rebuilt (%s): %d entries", pair_id, len(rebuilt))
                    result = rebuilt
            flight.result = result
            flight.event.set()
            return result

    def ensure(self, pair: LanguagePair | str | None = None) -> Glossary:
        """Build or return a cached glossary for ``pair`` (defaulting to the active pair)."""
        resolved = self._resolve_pair(pair)
        pair_id = resolved.id
        vocab_rev = self._store.vocab_revision(pair_id)
        lib_rev = self._library.revision
        cached, flight, flight_key, epoch, leader = self._acquire_or_join_flight(
            pair_id, lib_rev, vocab_rev
        )
        if cached is not None:
            return cached
        assert flight is not None and flight_key is not None

        if not leader:
            flight.event.wait()
            if flight.error is not None:
                raise flight.error
            if flight.result is not None:
                return flight.result
            # Woken by invalidate() before leader published a result: return any
            # newly cached glossary for the requested pair or an empty glossary
            # for that pair—never falling back to the active pair's glossary.
            with self._lock:
                cached_after = self._entries.get(pair_id)
                if cached_after is not None:
                    return cached_after[2]
            return Glossary(pair=resolved)

        try:
            snapshot_lib_rev, snapshot_vocab_rev, rebuilt, layered = self._build_glossary(resolved)
        except BaseException as exc:
            self._fail_flight(flight_key, flight, exc)
            raise

        return self._complete_flight(
            pair_id,
            flight_key,
            flight,
            epoch,
            snapshot_lib_rev,
            snapshot_vocab_rev,
            rebuilt,
            layered,
        )


__all__ = ["GlossaryCache"]

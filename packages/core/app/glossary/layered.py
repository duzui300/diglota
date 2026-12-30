"""Incremental corpus/deck layers, donor enrichment, and layered glossary builder."""

from __future__ import annotations

import sys
from collections.abc import Iterable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from ..languages import LanguagePair
from .extract import _mine_article, _mine_deck_word
from .index import _SOURCE_RANK, Glossary
from .models import _DONOR_FIELDS, Entry, normalize_surface_term

if TYPE_CHECKING:
    from ..diglot import Article
    from ..lexicon import LexiconManager


def _extract_fn(name: str, default: Any) -> Any:
    return getattr(sys.modules.get(f"{__package__}.extract"), name, default)


def _target_donor_fields(pair: LanguagePair) -> tuple[str, ...]:
    applicable = {
        aid.card_field
        for aid in pair.target.reading_aids
        if aid.card_field and aid.card_field in _DONOR_FIELDS
    }
    applicable.add("pronunciation_note")
    return tuple(field for field in _DONOR_FIELDS if field in applicable)


def _group_donor_fields(group: list[Entry]) -> dict[str, Any]:
    return {
        name: donor
        for name in _DONOR_FIELDS
        if (donor := next((getattr(item, name) for item in group if getattr(item, name)), None))
    }


def _compute_donor_overrides(
    bucket: list[Entry], extra_donors: Iterable[Entry] | None = None
) -> dict[int, Entry]:
    """Compute non-mutating donor-enriched clones for same-surface entries in a ``w:`` bucket."""
    overrides: dict[int, Entry] = {}
    by_surface: dict[str, list[Entry]] = {}
    real_by_surface: dict[str, list[Entry]] = {}
    for item in bucket:
        surface = normalize_surface_term(item.term)
        by_surface.setdefault(surface, []).append(item)
        real_by_surface.setdefault(surface, []).append(item)
    if extra_donors:
        for donor in extra_donors:
            surface = normalize_surface_term(donor.term)
            if surface in real_by_surface:
                by_surface[surface].append(donor)
    for surface, real_items in real_by_surface.items():
        group = by_surface[surface]
        if len(group) <= 1:
            continue
        donors = _group_donor_fields(group)
        if not donors:
            continue
        for item in real_items:
            missing = {k: v for k, v in donors.items() if not getattr(item, k)}
            if missing:
                overrides[id(item)] = replace(item, **missing)
    return overrides


class _LayerIndex[OwnerT]:
    """Shared per-owner bucket storage, removal, compaction, and entry-key tracking."""

    def __init__(self) -> None:
        self._by_owner: dict[OwnerT, dict[str, list[Entry]]] = {}
        self.entries: dict[str, list[Entry]] = {}
        self._entry_keys: dict[int, list[str]] = {}
        self._entry_order: dict[int, int] = {}

    def add(
        self,
        owner: OwnerT,
        per_owner: dict[str, list[Entry]],
        *,
        order: int | None = None,
        sort: bool = True,
    ) -> set[str]:
        if not per_owner:
            return set()
        self._by_owner[owner] = per_owner
        affected: set[str] = set()
        for key, new_entries in per_owner.items():
            bucket = self.entries.setdefault(key, [])
            bucket.extend(new_entries)
            for entry in new_entries:
                eid = id(entry)
                self._entry_keys.setdefault(eid, []).append(key)
                if order is not None:
                    self._entry_order[eid] = order
            if sort and order is not None and len(bucket) > 1:
                bucket.sort(key=lambda item: -self._entry_order[id(item)])
            affected.add(key)
        return affected

    def sort_buckets(self, keys: Iterable[str]) -> None:
        unique_keys = keys if isinstance(keys, (set, frozenset)) else set(keys)
        for key in unique_keys:
            bucket = self.entries.get(key)
            if bucket is not None and len(bucket) > 1:
                bucket.sort(key=lambda item: -self._entry_order[id(item)])

    def remove(self, owner: OwnerT) -> set[str]:
        old = self._by_owner.pop(owner, None)
        if old is None:
            return set()
        affected: set[str] = set()
        for key, old_entries in old.items():
            old_ids = {id(entry) for entry in old_entries}
            for oid in old_ids:
                self._entry_keys.pop(oid, None)
                self._entry_order.pop(oid, None)
            bucket = self.entries.get(key)
            if bucket is not None:
                kept = [entry for entry in bucket if id(entry) not in old_ids]
                if kept:
                    self.entries[key] = kept
                else:
                    self.entries.pop(key, None)
            affected.add(key)
        return affected

    def clear(self) -> set[str]:
        affected = set(self.entries.keys())
        self._by_owner.clear()
        self.entries.clear()
        self._entry_keys.clear()
        self._entry_order.clear()
        return affected

    def keys_for_entry(self, entry_id: int) -> list[str] | None:
        return self._entry_keys.get(entry_id)


class _CorpusLayer:
    """Per-article cached glossary entries, re-mining only added or changed articles."""

    def __init__(self, pair: LanguagePair) -> None:
        self.pair = pair
        self._articles: dict[str, Article] = {}
        self._index: _LayerIndex[str] = _LayerIndex()

    @property
    def entries(self) -> dict[str, list[Entry]]:
        return self._index.entries

    def keys_for_entry(self, entry_id: int) -> list[str] | None:
        return self._index.keys_for_entry(entry_id)

    def _remove_slug(self, slug: str) -> set[str]:
        self._articles.pop(slug, None)
        return self._index.remove(slug)

    def sync(self, articles: Iterable[Article]) -> set[str]:
        article_list = list(articles)
        incoming = {article.slug: article for article in article_list}
        affected: set[str] = set()
        for slug in list(self._articles):
            if slug not in incoming:
                affected |= self._remove_slug(slug)
        for article in article_list:
            prev = self._articles.get(article.slug)
            if prev is article:
                continue
            if prev is not None:
                affected |= self._remove_slug(article.slug)
            per_article = _extract_fn("_mine_article", _mine_article)(article, self.pair)
            self._articles[article.slug] = article
            affected |= self._index.add(article.slug, per_article)
        return affected


class _DeckLayer:
    """Per-word-id cached deck entries supporting O(1) incremental upsert/delete."""

    def __init__(self, pair: LanguagePair) -> None:
        self.pair = pair
        self._index: _LayerIndex[int] = _LayerIndex()

    @property
    def entries(self) -> dict[str, list[Entry]]:
        return self._index.entries

    def keys_for_entry(self, entry_id: int) -> list[str] | None:
        return self._index.keys_for_entry(entry_id)

    def rebuild(self, deck: Iterable[dict[str, Any]]) -> set[str]:
        affected = self._index.clear()
        inserted_keys: set[str] = set()
        seen: dict[str, set[tuple[str, str, str | None]]] = {}
        mine_deck_word = _extract_fn("_mine_deck_word", _mine_deck_word)
        for idx, word in enumerate(deck):
            raw_id = word.get("id")
            word_id = int(raw_id) if raw_id is not None else (-1 - idx)
            per_word = mine_deck_word(word, self.pair, seen=seen)
            added = self._index.add(word_id, per_word, order=word_id, sort=False)
            inserted_keys |= added
            affected |= added
        self._index.sort_buckets(inserted_keys)
        return affected

    def apply_deltas(self, deltas: Iterable[dict[str, Any]]) -> set[str]:
        affected: set[str] = set()
        inserted_keys: set[str] = set()
        for delta in deltas:
            op = delta.get("op")
            word_id = int(delta["word_id"])
            affected |= self._index.remove(word_id)
            if op == "upsert":
                word = delta.get("word")
                if not word:
                    continue
                per_word = _extract_fn("_mine_deck_word", _mine_deck_word)(word, self.pair)
                added = self._index.add(word_id, per_word, order=word_id, sort=False)
                inserted_keys |= added
                affected |= added
        self._index.sort_buckets(inserted_keys)
        return affected


class LayeredGlossary:
    """Maintains separate corpus and deck layers and incrementally updates a unified Glossary."""

    def __init__(self, pair: LanguagePair, *, lexicons: LexiconManager | None = None) -> None:
        self.pair = pair
        self._lexicons = lexicons
        self.corpus = _CorpusLayer(pair)
        self.deck = _DeckLayer(pair)
        self.glossary = Glossary(pair=pair)
        self.glossary.is_lexicon_enriched = lexicons is not None
        self._donor_fields = _target_donor_fields(pair)
        self._donor_overrides: dict[int, Entry] = {}
        self._w_key_raw_ids: dict[str, set[int]] = {}

    def _raw_bucket(self, key: str) -> list[Entry]:
        corpus_items = self.corpus.entries.get(key)
        deck_items = self.deck.entries.get(key)
        if not corpus_items and not deck_items:
            return []
        merged: list[Entry] = []
        seen: set[tuple[str, str, str | None]] = set()
        for source_items in (corpus_items, deck_items):
            if not source_items:
                continue
            for item in source_items:
                dedup = (item.term, item.gloss, item.article)
                if dedup not in seen:
                    seen.add(dedup)
                    merged.append(item)
        if len(merged) > 1:
            merged.sort(key=lambda item: _SOURCE_RANK.get(item.source, 9))
        return merged

    def _keys_for_raw_entry(self, raw_id: int) -> list[str]:
        keys = self.corpus.keys_for_entry(raw_id)
        return keys if keys is not None else (self.deck.keys_for_entry(raw_id) or [])

    def _collect_donor_query_terms(
        self, raw_buckets: dict[str, list[Entry]]
    ) -> tuple[list[str], set[str]]:
        terms_to_query: list[str] = []
        seen_surfaces: set[str] = set()
        for bucket in raw_buckets.values():
            for item in bucket:
                if all(getattr(item, f) for f in self._donor_fields):
                    continue
                surface = normalize_surface_term(item.term)
                if surface and surface not in seen_surfaces:
                    seen_surfaces.add(surface)
                    terms_to_query.append(item.term)
        return terms_to_query, seen_surfaces

    def _lexicon_donors_by_surface(self, raw_buckets: dict[str, list[Entry]]) -> dict[str, Entry]:
        if self._lexicons is None:
            return {}
        pending, seen_surfaces = self._collect_donor_query_terms(raw_buckets)
        donors_by_surface: dict[str, Entry] = {}
        while pending:
            wave, overflow, wave_folded = list[str](), list[str](), set[str]()
            for term in pending:
                folded = self.pair.target.fold(term)
                if not folded:
                    continue
                (overflow if folded in wave_folded else wave).append(term)
                wave_folded.add(folded)
            if not wave:
                break
            for entry in self._lexicons.lookup_exact_many(wave, pair=self.pair).values():
                surface = normalize_surface_term(entry.term)
                if surface in seen_surfaces and surface not in donors_by_surface:
                    donors_by_surface[surface] = entry
            pending = overflow
        return donors_by_surface

    def _update_w_key_overrides(
        self, w_key: str, raw_bucket: list[Entry], *, extra_donors: list[Entry] | None = None
    ) -> set[str]:
        extra_keys: set[str] = set()
        new_raw_ids = {id(item) for item in raw_bucket}
        old_raw_ids = self._w_key_raw_ids.get(w_key, set())
        new_overrides = (
            _compute_donor_overrides(raw_bucket, extra_donors=extra_donors)
            if (len(raw_bucket) > 1 or extra_donors) else {}
        )
        for raw_id in old_raw_ids | new_raw_ids:
            prev_override = self._donor_overrides.get(raw_id)
            next_override = new_overrides.get(raw_id)
            if next_override is None and prev_override is not None:
                self._donor_overrides.pop(raw_id, None)
                extra_keys.update(self._keys_for_raw_entry(raw_id))
            elif next_override is not None and prev_override != next_override:
                self._donor_overrides[raw_id] = next_override
                extra_keys.update(self._keys_for_raw_entry(raw_id))
        if new_raw_ids:
            self._w_key_raw_ids[w_key] = new_raw_ids
        else:
            self._w_key_raw_ids.pop(w_key, None)
        return extra_keys

    def _reconcile_donor_overrides(
        self, affected_keys: set[str]
    ) -> tuple[dict[str, list[Entry]], set[str]]:
        raw_buckets_cache = {
            k: self._raw_bucket(k) for k in affected_keys if k.startswith("w:")
        }
        extra_keys: set[str] = set()
        donors_by_surface = self._lexicon_donors_by_surface(raw_buckets_cache)
        for w_key, raw_bucket in raw_buckets_cache.items():
            extra_donors: list[Entry] = []
            if donors_by_surface and raw_bucket:
                seen_donor_surfaces: set[str] = set()
                for item in raw_bucket:
                    surface = normalize_surface_term(item.term)
                    if surface not in seen_donor_surfaces and (donor := donors_by_surface.get(surface)) is not None:
                        seen_donor_surfaces.add(surface)
                        extra_donors.append(donor)
            extra_keys |= self._update_w_key_overrides(w_key, raw_bucket, extra_donors=extra_donors or None)
        return raw_buckets_cache, extra_keys

    def _assemble_buckets(
        self, keys_to_update: set[str], raw_buckets_cache: dict[str, list[Entry]]
    ) -> dict[str, list[Entry]]:
        return {
            key: [
                self._donor_overrides.get(id(item), item)
                for item in (raw_buckets_cache[key] if key in raw_buckets_cache else self._raw_bucket(key))
            ]
            for key in keys_to_update
        }

    def _reconcile_keys(self, affected_keys: set[str]) -> None:
        if not affected_keys:
            return
        raw_buckets_cache, extra_keys = self._reconcile_donor_overrides(affected_keys)
        new_buckets = self._assemble_buckets(affected_keys | extra_keys, raw_buckets_cache)
        self.glossary.apply_bucket_updates(new_buckets)

    def sync_corpus(self, articles: Iterable[Article]) -> None:
        self._reconcile_keys(self.corpus.sync(articles))

    def rebuild_deck(self, deck: Iterable[dict[str, Any]]) -> None:
        self._reconcile_keys(self.deck.rebuild(deck))

    def apply_deck_deltas(self, deltas: Iterable[dict[str, Any]]) -> None:
        self._reconcile_keys(self.deck.apply_deltas(deltas))


def build_glossary(
    pair: LanguagePair, articles: Iterable[Article], deck: Iterable[dict[str, Any]],
    *, lexicons: LexiconManager | None = None,
) -> Glossary:
    """Build a fresh :class:`Glossary` via :class:`LayeredGlossary`."""
    layered = LayeredGlossary(pair, lexicons=lexicons)
    layered.sync_corpus(articles)
    layered.rebuild_deck(deck)
    return layered.glossary

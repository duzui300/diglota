"""A local glossary, mined from the corpus the app already reads.

A word lookup was one model call per click: several seconds of latency to
answer a question the corpus had often already answered in print. Every diglot
article carries the author's own translations -- inline glosses
(``los anales (*annals*)``), bolded focus phrases with their meanings, and a
post-reading vocabulary box that is effectively a morphology table
(``volverse / se vuelva, se volverá`` ``(*to become*)``). All of it is parsed on
every startup and then thrown away.

This keeps it. The result answers most clicks with no network at all, which is
both faster and more trustworthy than a model's guess: these are the
translations the lesson intended to teach.

Three properties make it work in practice:

*   **Inflections hit.** Entries are indexed by folded form, by head word and by
    stem, so clicking ``vuelve`` finds the ``volverse`` entry.
*   **The learner's own deck is included.** A word already saved is one they are
    most likely to click again, and their gloss is the one they chose.
*   **Every entry says where it came from**, so the UI can present a real
    dictionary entry differently from the article's in-passing translation.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Protocol

from .diglot import Article
from .diglot.models import Span, _reading_from_span
from .languages import DEFAULT_PAIR, LanguagePair, deterministic_ipa, fold_text, get_pair_or_default

if TYPE_CHECKING:
    from .lexicon import LexiconManager

SURFACE_AID_FIELDS = ("reading", "hanja", "ipa", "pronunciation_note")
_DONOR_FIELDS = SURFACE_AID_FIELDS
_SURFACE_PUNCT_STRIP = " \t\r\n.,;:!?\"'“”‘’()[]¿¡—–-«»「」『』()。"


def normalize_surface_term(term: str | None) -> str:
    """Normalize a surface token for exact-surface reading-aid matching."""
    stripped = (term or "").strip()
    if not stripped:
        return ""
    cleaned = stripped.strip(_SURFACE_PUNCT_STRIP)
    return (cleaned or stripped).replace("’", "'").lower()


def is_exact_surface(surface: str | None, entry_term: str | None) -> bool:
    """Return True when ``entry_term`` matches the requested ``surface`` form."""
    norm_surface = normalize_surface_term(surface)
    norm_entry = normalize_surface_term(entry_term)
    return bool(norm_surface and norm_entry and norm_surface == norm_entry)

# Words too common to be worth an entry: auto-folded in ``app.languages``.
_STOP = DEFAULT_PAIR.target.folded_function_words
_DERIVED_SUFFIXES = DEFAULT_PAIR.target.derived_suffixes
STOPWORDS = DEFAULT_PAIR.combined_stopwords

_MIN_WORD = 2
_VOCAB_SPLIT_RE = re.compile(r"[/,;]")

# Where an entry came from, in the order we prefer to show it. A curated phrase
# beats an inline gloss, which beats the learner's own note, which beats the
# bundled offline lexicon.
_SOURCE_RANK = {"focus": 0, "vocabulary box": 1, "article": 2, "your deck": 3, "lexicon": 4}


@dataclass
class Entry:
    term: str                      # the form as the article wrote it
    gloss: str
    source: str = "article"        # focus | vocabulary box | article | your deck
    article: str | None = None     # slug, when it came from an article
    article_title: str | None = None
    lemma: str | None = None
    pos: str | None = None
    reading: str | None = None
    hanja: str | None = None
    ipa: str | None = None
    pronunciation_note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = {"term": self.term, "gloss": self.gloss, "source": self.source}
        for key in (
            "article", "article_title", "lemma", "pos",
            "reading", "hanja", "ipa", "pronunciation_note",
        ):
            value = getattr(self, key)
            if value:
                data[key] = value
        return data


class _EntrySink(Protocol):
    """Minimal protocol satisfied by Glossary and lightweight bucket collectors."""

    pair: LanguagePair

    def _add(self, entry: Entry, *, pair: LanguagePair | None = None) -> None: ...


@dataclass
class Glossary:
    """A lookup index over the corpus and the learner's deck."""

    # key -> every entry that claims it, best-sourced first.
    #
    # A key can have more than one answer, and for the whole-word keys that matters:
    # two lessons gloss the same form differently -- ``se vuelve`` is *becomes* in one
    # and part of ``se vuelve a estudiar`` in another -- so a click in the second
    # lesson used to be answered with the first lesson's sense. Keeping the candidates
    # and ranking them at read time lets the lesson being read win, which is the same
    # argument as the inflection check: the lookup has to be right about *this* word in
    # *this* passage, or the reader learns to distrust it.
    entries: dict[str, list[Entry]] = field(default_factory=dict)
    pair: LanguagePair = field(default=DEFAULT_PAIR, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _compact_keys_cache: frozenset[str] | None = field(default=None, init=False, repr=False, compare=False)
    _entry_count_cache: int | None = field(default=None, init=False, repr=False, compare=False)
    _entry_refcounts: dict[int, int] = field(default_factory=dict, init=False, repr=False, compare=False)
    _lexicon_enriched: bool = field(default=False, init=False, repr=False, compare=False)

    # -- indexing --------------------------------------------------------- #

    @staticmethod
    def keys_for(term: str, *, pair: LanguagePair | None = None) -> list[str]:
        """Every key a term should be findable under, best first."""
        resolved = pair or DEFAULT_PAIR
        target = resolved.target
        term = term.strip()
        if not term:
            return []
        folded_term = target.fold(term)
        keys = [f"w:{folded_term}"]
        head = target.head_word(term)
        folded_head: str | None = None
        if head:
            folded_head = folded_term if head == term else target.fold(head)
            if folded_head != folded_term and folded_head not in resolved.combined_stopwords:
                keys.append(f"w:{folded_head}")
        content = target.content_word(term)
        if content:
            if content == term:
                folded_content = folded_term
            elif content == head and folded_head is not None:
                folded_content = folded_head
            else:
                folded_content = target.fold(content)
            keys.append(f"c:{folded_content}")
        seen_pieces: set[str] = set()
        for piece in (term, head, content):
            if not piece or piece in seen_pieces:
                continue
            seen_pieces.add(piece)
            candidate = target.stem(piece)
            if len(candidate) >= target.min_stem_length:
                keys.append(f"s:{candidate}")
        return list(dict.fromkeys(keys))

    def _add(self, entry: Entry, *, pair: LanguagePair | None = None) -> None:
        if not entry.gloss or not entry.term:
            return
        resolved_pair = pair or self.pair
        mutated = False
        with self._lock:
            for key in self.keys_for(entry.term, pair=resolved_pair):
                bucket = self.entries.setdefault(key, [])
                if any(
                    same.term == entry.term
                    and same.gloss == entry.gloss
                    and same.article == entry.article
                    for same in bucket
                ):
                    continue
                bucket.append(entry)
                bucket.sort(key=lambda item: _SOURCE_RANK.get(item.source, 9))
                mutated = True
            if mutated:
                if not entry.ipa:
                    entry.ipa = deterministic_ipa(entry.term, resolved_pair.target.code)
                self._compact_keys_cache = None
                self._entry_count_cache = None

    def _rebuild_refcounts(self) -> None:
        refcounts: dict[int, int] = {}
        for bucket in self.entries.values():
            for item in bucket:
                oid = id(item)
                refcounts[oid] = refcounts.get(oid, 0) + 1
        self._entry_refcounts = refcounts

    def _adjust_refcounts(self, bucket: list[Entry], delta: int) -> None:
        for item in bucket:
            oid = id(item)
            updated = self._entry_refcounts.get(oid, 0) + delta
            if updated <= 0:
                self._entry_refcounts.pop(oid, None)
            else:
                self._entry_refcounts[oid] = updated

    def apply_bucket_updates(self, updates: dict[str, list[Entry]]) -> None:
        """Atomically apply key -> bucket replacements (empty list removes key)."""
        if not updates:
            return
        with self._lock:
            if self._entry_count_cache is None:
                self._rebuild_refcounts()
            compact_keys_changed = False
            for key, bucket in updates.items():
                old_bucket = self.entries.get(key)
                if old_bucket:
                    self._adjust_refcounts(old_bucket, -1)
                if bucket:
                    self.entries[key] = bucket
                    self._adjust_refcounts(bucket, 1)
                    if key.startswith("w:") and old_bucket is None:
                        compact_keys_changed = True
                elif self.entries.pop(key, None) is not None and key.startswith("w:"):
                    compact_keys_changed = True
            self._entry_count_cache = len(self._entry_refcounts)
            if compact_keys_changed:
                self._compact_keys_cache = None

    def replace_from(self, other: Glossary) -> None:
        """Atomically replace this glossary's index and caches with another glossary's state."""
        with other._lock:
            new_entries = dict(other.entries)
            new_refcounts = dict(other._entry_refcounts)
            new_count = other._entry_count_cache
            new_compact = other._compact_keys_cache
            new_lexicon_enriched = other._lexicon_enriched
        with self._lock:
            self.entries = new_entries
            self._entry_refcounts = new_refcounts
            self._entry_count_cache = new_count
            self._compact_keys_cache = new_compact
            self._lexicon_enriched = new_lexicon_enriched

    # -- building --------------------------------------------------------- #

    def build(
        self,
        articles: Iterable[Article],
        deck: Iterable[dict[str, Any]],
        *,
        lexicons: LexiconManager | None = None,
    ) -> Glossary:
        layered = LayeredGlossary(self.pair, lexicons=lexicons)
        layered.sync_corpus(articles)
        layered.rebuild_deck(deck)
        self.replace_from(layered.glossary)
        return self

    def _absorb_article(self: _EntrySink, article: Article) -> None:
        pair = _resolve_pair(getattr(article, "language_pair", None), self.pair)
        for entry in _extract_article_entries(article, pair):
            self._add(entry, pair=pair)

    def _absorb_deck_word(self: _EntrySink, word: dict[str, Any]) -> None:
        pair = _resolve_pair(word.get("language_pair"), self.pair)
        for entry in _extract_deck_word_entries(word, pair):
            self._add(entry, pair=pair)

    # -- lookup ----------------------------------------------------------- #

    def lookup(self, term: str, *, article: str | None = None,
               pair: LanguagePair | None = None) -> Entry | None:
        resolved = pair or self.pair
        term_lower = term.strip().lower()
        with self._lock:
            for key in self.keys_for(term, pair=resolved):
                bucket = self.entries.get(key)
                if not bucket:
                    continue
                if key.startswith("s:"):
                    bucket = [entry for entry in bucket if is_inflection(term, entry.term, pair=resolved)]
                    if not bucket:
                        continue
                elif key.startswith("w:"):
                    exact = [entry for entry in bucket if entry.term.strip().lower() == term_lower]
                    if exact:
                        bucket = exact
                if article:
                    here = [entry for entry in bucket if entry.article == article]
                    if here:
                        return here[0]
                return bucket[0]
        return None

    def __len__(self) -> int:
        with self._lock:
            if self._entry_count_cache is None:
                self._rebuild_refcounts()
                self._entry_count_cache = len(self._entry_refcounts)
            return self._entry_count_cache

    def compact_keys(self) -> frozenset[str]:
        """Return cached whole-word (``w:``) keys without serializing entries."""
        with self._lock:
            if self._compact_keys_cache is None:
                self._compact_keys_cache = frozenset(
                    key for key in self.entries if key.startswith("w:")
                )
            return self._compact_keys_cache

    def compact(self) -> dict[str, list[dict[str, Any]]]:
        """The index in a form the browser can search, for instant local lookups.

        Only whole-word keys are sent. Stem keys would be dead weight: the
        browser cannot compute a Spanish stem, so it could never look one up --
        and a reader only ever clicks a word as the article wrote it. The server
        still consults stems, so a click that misses locally costs one very fast
        round trip rather than a model call.

        Each key carries *every* entry that claims it, not just the best one, so the
        browser can prefer the lesson being read exactly as the server does. Two
        lessons rarely disagree about a word, and when they do the reader is looking at
        one of them.
        """
        with self._lock:
            return {
                key: [entry.to_dict() for entry in bucket]
                for key, bucket in self.entries.items()
                if key.startswith("w:")
            }


def _resolve_pair(pair_id: str | None, default_pair: LanguagePair) -> LanguagePair:
    if pair_id and pair_id == default_pair.id:
        return default_pair
    return get_pair_or_default(pair_id)


def _extract_focus_entries(article: Article) -> list[Entry]:
    return [
        Entry(
            term=item.es,
            gloss=item.en,
            source="focus",
            article=article.slug,
            article_title=article.title,
            reading=item.reading,
            hanja=item.hanja,
        )
        for item in article.focus_pairs()
        if item.en
    ]


def _extract_vocab_box_entries(article: Article, pair: LanguagePair) -> list[Entry]:
    min_word_len = pair.target.min_word_length
    entries: list[Entry] = []
    for anchor in article.vocab:
        if not anchor.gloss:
            continue
        for raw_form in _VOCAB_SPLIT_RE.split(anchor.term):
            form = raw_form.strip().strip("*").strip()
            if len(form) < min_word_len:
                continue
            entries.append(
                Entry(
                    term=form,
                    gloss=anchor.gloss,
                    source="vocabulary box",
                    article=article.slug,
                    article_title=article.title,
                    reading=anchor.reading,
                    hanja=anchor.hanja,
                )
            )
    return entries


def _extract_inline_span_entry(
    article: Article,
    pair: LanguagePair,
    span: Any,
    *,
    joiner: str,
    uses_hanja: bool,
) -> Entry | None:
    words = pair.target.tokenize(span.text)
    gloss_units = pair.base.count_units(span.gloss)
    if not words or gloss_units <= 0:
        return None
    term = _select_inline_span_term(words, span.gloss, gloss_units, pair=pair, joiner=joiner)
    if term is None:
        return None
    aid_val = _reading_for_inline_term(span, term)
    return Entry(
        term=term,
        gloss=span.gloss,
        source="article",
        article=article.slug,
        article_title=article.title,
        reading=None if uses_hanja else aid_val,
        hanja=aid_val if uses_hanja else None,
    )


def _extract_inline_span_entries(article: Article, pair: LanguagePair) -> list[Entry]:
    target = pair.target
    target_code = getattr(article, "target_lang", target.code)
    joiner = " " if target.word_spaced else ""
    uses_hanja = any(aid.id == "hanja" for aid in target.reading_aids)
    entries: list[Entry] = []
    for block in article.blocks:
        for span in block.spans:
            if span.lang != target_code or not span.gloss or span.target:
                continue
            entry = _extract_inline_span_entry(
                article, pair, span, joiner=joiner, uses_hanja=uses_hanja
            )
            if entry is not None:
                entries.append(entry)
    return entries


def _extract_article_entries(article: Article, pair: LanguagePair) -> list[Entry]:
    return [
        *_extract_focus_entries(article),
        *_extract_vocab_box_entries(article, pair),
        *_extract_inline_span_entries(article, pair),
    ]


def _extract_deck_word_entries(word: dict[str, Any], pair: LanguagePair) -> list[Entry]:
    gloss = (word.get("gloss") or "").strip()
    term = (word.get("term") or "").strip()
    if not gloss or not term:
        return []
    reading = word.get("reading") or None
    hanja = word.get("hanja") or None
    ipa = word.get("ipa") or None
    pronunciation_note = word.get("pronunciation_note") or None
    pos = word.get("pos") or None
    entry = Entry(
        term=term,
        gloss=gloss,
        source="your deck",
        lemma=(word.get("lemma") or None),
        pos=pos,
        reading=reading,
        hanja=hanja,
        ipa=ipa,
        pronunciation_note=pronunciation_note,
    )
    entries = [entry]
    lemma = (word.get("lemma") or "").strip()
    if lemma and lemma != term and pair.target.fold(lemma) != pair.target.fold(term):
        entries.append(
            Entry(
                term=lemma,
                gloss=gloss,
                source="your deck",
                pos=pos,
                reading=reading,
                hanja=hanja,
            )
        )
    return entries


class _EntryBucketCollector:
    """Lightweight stateless-mining collector implementing ``_EntrySink`` without Glossary locks."""

    __slots__ = ("_seen", "buckets", "pair")

    def __init__(
        self,
        pair: LanguagePair,
        *,
        seen: dict[str, set[tuple[str, str, str | None]]] | None = None,
    ) -> None:
        self.pair = pair
        self.buckets: dict[str, list[Entry]] = {}
        self._seen: dict[str, set[tuple[str, str, str | None]]] = (
            seen if seen is not None else {}
        )

    def _add(self, entry: Entry, *, pair: LanguagePair | None = None) -> None:
        if not entry.gloss or not entry.term:
            return
        resolved_pair = pair or self.pair
        dedup_key = (entry.term, entry.gloss, entry.article)
        mutated = False
        for key in Glossary.keys_for(entry.term, pair=resolved_pair):
            seen = self._seen.setdefault(key, set())
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            self.buckets.setdefault(key, []).append(entry)
            mutated = True
        if mutated and not entry.ipa:
            entry.ipa = deterministic_ipa(entry.term, resolved_pair.target.code)


def _mine_article(article: Article, pair: LanguagePair) -> dict[str, list[Entry]]:
    collector = _EntryBucketCollector(pair)
    Glossary._absorb_article(collector, article)
    return collector.buckets


def _mine_deck_word(
    word: dict[str, Any],
    pair: LanguagePair,
    *,
    seen: dict[str, set[tuple[str, str, str | None]]] | None = None,
) -> dict[str, list[Entry]]:
    collector = _EntryBucketCollector(pair, seen=seen)
    Glossary._absorb_deck_word(collector, word)
    return collector.buckets


def _group_donor_fields(group: list[Entry]) -> dict[str, Any]:
    donors: dict[str, Any] = {}
    for field_name in _DONOR_FIELDS:
        donor = next((getattr(item, field_name) for item in group if getattr(item, field_name)), None)
        if donor:
            donors[field_name] = donor
    return donors


def _compute_donor_overrides(
    bucket: list[Entry],
    extra_donors: Iterable[Entry] | None = None,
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
            missing = {
                field_name: value
                for field_name, value in donors.items()
                if not getattr(item, field_name)
            }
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
            if order is not None and len(bucket) > 1:
                bucket.sort(key=lambda item: -self._entry_order[id(item)])
            affected.add(key)
        return affected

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
            per_article = _mine_article(article, self.pair)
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
        seen: dict[str, set[tuple[str, str, str | None]]] = {}
        for idx, word in enumerate(deck):
            raw_id = word.get("id")
            word_id = int(raw_id) if raw_id is not None else (-1 - idx)
            per_word = _mine_deck_word(word, self.pair, seen=seen)
            affected |= self._index.add(word_id, per_word, order=word_id)
        return affected

    def apply_deltas(self, deltas: Iterable[dict[str, Any]]) -> set[str]:
        affected: set[str] = set()
        for delta in deltas:
            op = delta.get("op")
            word_id = int(delta["word_id"])
            affected |= self._index.remove(word_id)
            if op == "upsert":
                word = delta.get("word")
                if not word:
                    continue
                per_word = _mine_deck_word(word, self.pair)
                affected |= self._index.add(word_id, per_word, order=word_id)
        return affected


class LayeredGlossary:
    """Maintains separate corpus and deck layers and incrementally updates a unified Glossary."""

    def __init__(
        self,
        pair: LanguagePair,
        *,
        lexicons: LexiconManager | None = None,
    ) -> None:
        self.pair = pair
        self._lexicons = lexicons
        self.corpus = _CorpusLayer(pair)
        self.deck = _DeckLayer(pair)
        self.glossary = Glossary(pair=pair)
        self.glossary._lexicon_enriched = lexicons is not None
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
        if keys is not None:
            return keys
        return self.deck.keys_for_entry(raw_id) or []

    def _lexicon_donors_by_surface(
        self, raw_buckets: dict[str, list[Entry]]
    ) -> dict[str, Entry]:
        if self._lexicons is None:
            return {}
        terms_to_query: list[str] = []
        seen_surfaces: set[str] = set()
        for bucket in raw_buckets.values():
            for item in bucket:
                if not any(not getattr(item, field_name) for field_name in _DONOR_FIELDS):
                    continue
                surface = normalize_surface_term(item.term)
                if surface and surface not in seen_surfaces:
                    seen_surfaces.add(surface)
                    terms_to_query.append(item.term)
        if not terms_to_query:
            return {}

        donors_by_surface: dict[str, Entry] = {}
        pending = terms_to_query
        while pending:
            wave: list[str] = []
            overflow: list[str] = []
            wave_folded: set[str] = set()
            for term in pending:
                folded = self.pair.target.fold(term)
                if not folded:
                    continue
                if folded in wave_folded:
                    overflow.append(term)
                else:
                    wave_folded.add(folded)
                    wave.append(term)
            if not wave:
                break
            hits = self._lexicons.lookup_many(wave, pair=self.pair)
            for entry in hits.values():
                surface = normalize_surface_term(entry.term)
                if surface in seen_surfaces and surface not in donors_by_surface:
                    donors_by_surface[surface] = entry
            pending = overflow
        return donors_by_surface

    def _update_w_key_overrides(
        self,
        w_key: str,
        raw_bucket: list[Entry],
        *,
        extra_donors: list[Entry] | None = None,
    ) -> set[str]:
        extra_keys: set[str] = set()
        new_raw_ids = {id(item) for item in raw_bucket}
        old_raw_ids = self._w_key_raw_ids.get(w_key, set())
        new_overrides = (
            _compute_donor_overrides(raw_bucket, extra_donors=extra_donors)
            if (len(raw_bucket) > 1 or extra_donors)
            else {}
        )

        for raw_id in old_raw_ids | new_raw_ids:
            prev_override = self._donor_overrides.get(raw_id)
            next_override = new_overrides.get(raw_id)
            if next_override is None:
                if prev_override is not None:
                    self._donor_overrides.pop(raw_id, None)
                    extra_keys.update(self._keys_for_raw_entry(raw_id))
            elif prev_override != next_override:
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
        raw_buckets_cache: dict[str, list[Entry]] = {}
        extra_keys: set[str] = set()
        for w_key in affected_keys:
            if not w_key.startswith("w:"):
                continue
            raw_buckets_cache[w_key] = self._raw_bucket(w_key)

        donors_by_surface = self._lexicon_donors_by_surface(raw_buckets_cache)
        for w_key, raw_bucket in raw_buckets_cache.items():
            extra_donors: list[Entry] = []
            if donors_by_surface and raw_bucket:
                seen_donor_surfaces: set[str] = set()
                for item in raw_bucket:
                    surface = normalize_surface_term(item.term)
                    if surface in seen_donor_surfaces:
                        continue
                    donor = donors_by_surface.get(surface)
                    if donor is not None:
                        seen_donor_surfaces.add(surface)
                        extra_donors.append(donor)
            extra_keys |= self._update_w_key_overrides(
                w_key, raw_bucket, extra_donors=extra_donors or None
            )
        return raw_buckets_cache, extra_keys

    def _assemble_buckets(
        self,
        keys_to_update: set[str],
        raw_buckets_cache: dict[str, list[Entry]],
    ) -> dict[str, list[Entry]]:
        new_buckets: dict[str, list[Entry]] = {}
        for key in keys_to_update:
            cached_raw = raw_buckets_cache.get(key)
            key_raw = cached_raw if cached_raw is not None else self._raw_bucket(key)
            new_buckets[key] = [
                self._donor_overrides.get(id(item), item) for item in key_raw
            ]
        return new_buckets

    def _reconcile_keys(self, affected_keys: set[str]) -> None:
        if not affected_keys:
            return
        raw_buckets_cache, extra_keys = self._reconcile_donor_overrides(affected_keys)
        new_buckets = self._assemble_buckets(affected_keys | extra_keys, raw_buckets_cache)
        self.glossary.apply_bucket_updates(new_buckets)

    def sync_corpus(self, articles: Iterable[Article]) -> None:
        affected = self.corpus.sync(articles)
        self._reconcile_keys(affected)

    def rebuild_deck(self, deck: Iterable[dict[str, Any]]) -> None:
        affected = self.deck.rebuild(deck)
        self._reconcile_keys(affected)

    def apply_deck_deltas(self, deltas: Iterable[dict[str, Any]]) -> None:
        affected = self.deck.apply_deltas(deltas)
        self._reconcile_keys(affected)


def _reading_for_inline_term(span: Any, term: str) -> str | None:
    """Extract a reading aid for ``term`` from an annotated inline ``span``."""
    anns = getattr(span, "annotations", None)
    if not anns:
        return None
    text = getattr(span, "text", "") or ""
    if term == text.strip():
        return _reading_from_span(span)
    idx = text.rfind(term)
    if idx < 0:
        return _reading_from_span(span)
    end_idx = idx + len(term)
    sliced: list[dict[str, Any]] = []
    for ann in anns:
        a_start = int(ann.get("start", 0))
        a_end = int(ann.get("end", a_start))
        if a_end <= idx or a_start >= end_idx:
            continue
        rel_start = max(0, a_start - idx)
        rel_end = min(len(term), a_end - idx)
        if rel_end > rel_start:
            sliced.append({**ann, "start": rel_start, "end": rel_end})
    if not sliced:
        return None
    return _reading_from_span(Span(lang=getattr(span, "lang", ""), text=term, annotations=sliced))


def _is_usable_single_word(word: str, target: Any) -> bool:
    return len(word) >= target.min_word_length and target.fold(word) not in target.folded_function_words


def _select_inline_span_term(
    words: list[str],
    gloss: str,
    gloss_units: int,
    *,
    pair: LanguagePair,
    joiner: str,
) -> str | None:
    """Choose the target-language word or phrase an inline gloss binds to."""
    target = pair.target
    if len(words) == 1:
        if gloss_units <= 2 and _is_usable_single_word(words[0], target):
            return words[0]
        return None

    if not pair.base.word_spaced:
        return joiner.join(words) if len(words) <= 4 and gloss_units <= 4 else None

    gloss_tokens = pair.base.tokenize(gloss)
    bind_last = gloss_units == 1 or (
        gloss_units == 2 and bool(gloss_tokens) and pair.base.is_function_word(gloss_tokens[0])
    )
    if bind_last:
        return words[-1] if _is_usable_single_word(words[-1], target) else None
    if 2 <= gloss_units <= 4 and len(words) >= gloss_units:
        return joiner.join(words[-gloss_units:])
    return None


def normalise(text: str) -> str:
    """Lowercase and strip accents -- exposed for callers doing their own keys."""
    return fold_text(text)


def is_inflection(form: str, term: str, *, pair: LanguagePair | None = None) -> bool:
    """Whether a stem match is the same word in another form."""
    return (pair or DEFAULT_PAIR).target.is_inflection(form, term)

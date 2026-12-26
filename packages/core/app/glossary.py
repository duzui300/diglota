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
from typing import Any

from .diglot import Article
from .diglot.models import Span, _reading_from_span
from .languages import DEFAULT_PAIR, LanguagePair, deterministic_ipa, fold_text, get_pair_or_default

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
    _build_seen: dict[str, set[tuple[str, str, str | None]]] | None = field(
        default=None, init=False, repr=False, compare=False
    )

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
        dedup_key = (entry.term, entry.gloss, entry.article)
        build_seen = getattr(self, "_build_seen", None)
        mutated = False
        for key in self.keys_for(entry.term, pair=resolved_pair):
            bucket = self.entries.setdefault(key, [])
            if build_seen is not None:
                seen = build_seen.setdefault(key, set())
                if dedup_key in seen:
                    continue
                seen.add(dedup_key)
                bucket.append(entry)
                mutated = True
            else:
                if any(same.term == entry.term and same.gloss == entry.gloss
                       and same.article == entry.article for same in bucket):
                    continue
                bucket.append(entry)
                bucket.sort(key=lambda item: _SOURCE_RANK.get(item.source, 9))
                mutated = True
        if mutated:
            if not entry.ipa:
                entry.ipa = deterministic_ipa(entry.term, resolved_pair.target.code)
            self._compact_keys_cache = None
            self._entry_count_cache = None

    # -- building --------------------------------------------------------- #

    def build(self, articles: Iterable[Article], deck: Iterable[dict]) -> Glossary:
        fresh = Glossary(pair=self.pair)
        fresh._build_seen = {}
        for article in articles:
            fresh._absorb_article(article)
        for word in deck:
            fresh._absorb_deck_word(word)
        for key, bucket in fresh.entries.items():
            if len(bucket) > 1:
                bucket.sort(key=lambda item: _SOURCE_RANK.get(item.source, 9))
                if key.startswith("w:"):
                    _propagate_phonetic_donors(bucket)
        fresh._build_seen = None
        compact_keys = frozenset(key for key in fresh.entries if key.startswith("w:"))
        entry_count = len({id(entry) for bucket in fresh.entries.values() for entry in bucket})
        with self._lock:
            self.entries = fresh.entries
            self._compact_keys_cache = compact_keys
            self._entry_count_cache = entry_count
        return self

    def _resolve_article_pair(self, article: Article) -> LanguagePair:
        article_pair_id = getattr(article, "language_pair", None)
        if article_pair_id and article_pair_id == self.pair.id:
            return self.pair
        return get_pair_or_default(article_pair_id)

    def _absorb_article(self, article: Article) -> None:
        pair = self._resolve_article_pair(article)
        self._absorb_focus_pairs(article, pair)
        self._absorb_vocab_box(article, pair)
        self._absorb_inline_spans(article, pair)

    def _absorb_focus_pairs(self, article: Article, pair: LanguagePair) -> None:
        for item in article.focus_pairs():
            if item.en:
                self._add(
                    Entry(
                        term=item.es,
                        gloss=item.en,
                        source="focus",
                        article=article.slug,
                        article_title=article.title,
                        reading=item.reading,
                        hanja=item.hanja,
                    ),
                    pair=pair,
                )

    def _absorb_vocab_box(self, article: Article, pair: LanguagePair) -> None:
        min_word_len = pair.target.min_word_length
        for anchor in article.vocab:
            if not anchor.gloss:
                continue
            for form in _VOCAB_SPLIT_RE.split(anchor.term):
                form = form.strip().strip("*").strip()
                if len(form) < min_word_len:
                    continue
                self._add(
                    Entry(
                        term=form,
                        gloss=anchor.gloss,
                        source="vocabulary box",
                        article=article.slug,
                        article_title=article.title,
                        reading=anchor.reading,
                        hanja=anchor.hanja,
                    ),
                    pair=pair,
                )

    def _absorb_inline_spans(self, article: Article, pair: LanguagePair) -> None:
        target = pair.target
        target_code = getattr(article, "target_lang", target.code)
        joiner = " " if target.word_spaced else ""
        for block in article.blocks:
            for span in block.spans:
                if span.lang != target_code or not span.gloss or span.target:
                    continue
                self._bind_inline_span(article, pair, span, joiner=joiner)

    def _bind_inline_span(
        self,
        article: Article,
        pair: LanguagePair,
        span: Any,
        *,
        joiner: str,
    ) -> None:
        target = pair.target
        words = target.tokenize(span.text)
        gloss_units = pair.base.count_units(span.gloss)
        if not words or gloss_units <= 0:
            return
        term = _select_inline_span_term(words, span.gloss, gloss_units, pair=pair, joiner=joiner)
        if term is not None:
            aid_val = _reading_for_inline_term(span, term)
            uses_hanja = any(aid.id == "hanja" for aid in pair.target.reading_aids)
            self._add(
                Entry(
                    term=term,
                    gloss=span.gloss,
                    source="article",
                    article=article.slug,
                    article_title=article.title,
                    reading=None if uses_hanja else aid_val,
                    hanja=aid_val if uses_hanja else None,
                ),
                pair=pair,
            )

    def _absorb_deck_word(self, word: dict) -> None:
        gloss = (word.get("gloss") or "").strip()
        if not gloss:
            return
        term = (word.get("term") or "").strip()
        if not term:
            return
        word_pair_id = word.get("language_pair")
        if word_pair_id and word_pair_id == self.pair.id:
            pair = self.pair
        else:
            pair = get_pair_or_default(word_pair_id)
        reading = (word.get("reading") or None)
        hanja = (word.get("hanja") or None)
        ipa = word.get("ipa") or None
        pronunciation_note = (word.get("pronunciation_note") or None)
        entry = Entry(
            term=term, gloss=gloss, source="your deck",
            lemma=(word.get("lemma") or None), pos=(word.get("pos") or None),
            reading=reading, hanja=hanja, ipa=ipa,
            pronunciation_note=pronunciation_note,
        )
        self._add(entry, pair=pair)
        lemma = (word.get("lemma") or "").strip()
        if lemma and lemma != term and pair.target.fold(lemma) != pair.target.fold(term):
            self._add(
                Entry(
                    term=lemma, gloss=gloss, source="your deck", pos=entry.pos,
                    reading=reading, hanja=hanja,
                ),
                pair=pair,
            )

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
                self._entry_count_cache = len(
                    {id(entry) for bucket in self.entries.values() for entry in bucket}
                )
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


def _propagate_phonetic_donors(bucket: list[Entry]) -> None:
    """Backfill missing phonetic fields across same-surface entries in a ``w:`` bucket."""
    by_surface: dict[str, list[Entry]] = {}
    for item in bucket:
        by_surface.setdefault(item.term.strip().lower(), []).append(item)
    for group in by_surface.values():
        if len(group) <= 1:
            continue
        for field_name in ("reading", "hanja", "ipa", "pronunciation_note"):
            donor = next((getattr(item, field_name) for item in group if getattr(item, field_name)), None)
            if not donor:
                continue
            for item in group:
                if not getattr(item, field_name):
                    setattr(item, field_name, donor)


_DONOR_FIELDS = ("reading", "hanja", "ipa", "pronunciation_note")


def _compute_donor_overrides(bucket: list[Entry]) -> dict[int, Entry]:
    """Compute non-mutating donor-enriched clones for same-surface entries in a ``w:`` bucket."""
    overrides: dict[int, Entry] = {}
    by_surface: dict[str, list[Entry]] = {}
    for item in bucket:
        by_surface.setdefault(item.term.strip().lower(), []).append(item)
    for group in by_surface.values():
        if len(group) <= 1:
            continue
        donors: dict[str, Any] = {}
        for field_name in _DONOR_FIELDS:
            donor = next((getattr(item, field_name) for item in group if getattr(item, field_name)), None)
            if donor:
                donors[field_name] = donor
        if not donors:
            continue
        for item in group:
            missing = {
                field_name: value
                for field_name, value in donors.items()
                if not getattr(item, field_name)
            }
            if missing:
                overrides[id(item)] = replace(item, **missing)
    return overrides


class _CorpusLayer:
    """Per-article cached glossary entries, re-mining only added or changed articles."""

    def __init__(self, pair: LanguagePair) -> None:
        self.pair = pair
        self._articles: dict[str, tuple[Article, dict[str, list[Entry]]]] = {}
        self.entries: dict[str, list[Entry]] = {}
        self._entry_keys: dict[int, list[str]] = {}

    def _remove_slug(self, slug: str) -> set[str]:
        removed = self._articles.pop(slug, None)
        if removed is None:
            return set()
        _article, per_article = removed
        affected: set[str] = set()
        for key, old_entries in per_article.items():
            old_ids = {id(e) for e in old_entries}
            for oid in old_ids:
                self._entry_keys.pop(oid, None)
            bucket = self.entries.get(key)
            if bucket is not None:
                kept = [e for e in bucket if id(e) not in old_ids]
                if kept:
                    self.entries[key] = kept
                else:
                    self.entries.pop(key, None)
            affected.add(key)
        return affected

    def sync(self, articles: Iterable[Article]) -> set[str]:
        article_list = list(articles)
        incoming = {a.slug: a for a in article_list}
        affected: set[str] = set()

        for slug in list(self._articles):
            if slug not in incoming:
                affected |= self._remove_slug(slug)

        scratch: Glossary | None = None
        for article in article_list:
            prev = self._articles.get(article.slug)
            if prev is not None and prev[0] is article:
                continue
            if prev is not None:
                affected |= self._remove_slug(article.slug)
            if scratch is None:
                scratch = Glossary(pair=self.pair)
            scratch.entries = {}
            scratch._build_seen = {}
            scratch._absorb_article(article)
            scratch._build_seen = None
            per_article = scratch.entries
            self._articles[article.slug] = (article, per_article)
            for key, new_entries in per_article.items():
                self.entries.setdefault(key, []).extend(new_entries)
                for entry in new_entries:
                    self._entry_keys.setdefault(id(entry), []).append(key)
                affected.add(key)
        return affected


class _DeckLayer:
    """Per-word-id cached deck entries supporting O(1) incremental upsert/delete."""

    def __init__(self, pair: LanguagePair) -> None:
        self.pair = pair
        self._by_word_id: dict[int, dict[str, list[Entry]]] = {}
        self.entries: dict[str, list[Entry]] = {}
        self._entry_keys: dict[int, list[str]] = {}

    def _remove_word_id(self, word_id: int) -> set[str]:
        old = self._by_word_id.pop(word_id, None)
        if old is None:
            return set()
        affected: set[str] = set()
        for key, old_entries in old.items():
            old_ids = {id(e) for e in old_entries}
            for oid in old_ids:
                self._entry_keys.pop(oid, None)
            bucket = self.entries.get(key)
            if bucket is not None:
                kept = [e for e in bucket if id(e) not in old_ids]
                if kept:
                    self.entries[key] = kept
                else:
                    self.entries.pop(key, None)
            affected.add(key)
        return affected

    def rebuild(self, deck: Iterable[dict[str, Any]]) -> set[str]:
        affected: set[str] = set(self.entries.keys())
        self._by_word_id.clear()
        self.entries.clear()
        self._entry_keys.clear()
        scratch = Glossary(pair=self.pair)
        for idx, word in enumerate(deck):
            raw_id = word.get("id")
            word_id = int(raw_id) if raw_id is not None else (-1 - idx)
            scratch.entries = {}
            scratch._build_seen = {}
            scratch._absorb_deck_word(word)
            scratch._build_seen = None
            per_word = scratch.entries
            if not per_word:
                continue
            self._by_word_id[word_id] = per_word
            for key, new_entries in per_word.items():
                self.entries.setdefault(key, []).extend(new_entries)
                for entry in new_entries:
                    self._entry_keys.setdefault(id(entry), []).append(key)
                affected.add(key)
        return affected

    def apply_deltas(self, deltas: Iterable[dict[str, Any]]) -> set[str]:
        affected: set[str] = set()
        scratch: Glossary | None = None
        for delta in deltas:
            op = delta.get("op")
            word_id = int(delta["word_id"])
            affected |= self._remove_word_id(word_id)
            if op == "upsert":
                word = delta.get("word")
                if not word:
                    continue
                if scratch is None:
                    scratch = Glossary(pair=self.pair)
                scratch.entries = {}
                scratch._build_seen = {}
                scratch._absorb_deck_word(word)
                scratch._build_seen = None
                per_word = scratch.entries
                if not per_word:
                    continue
                self._by_word_id[word_id] = per_word
                for key, new_entries in per_word.items():
                    bucket = self.entries.setdefault(key, [])
                    bucket[0:0] = new_entries
                    for entry in new_entries:
                        self._entry_keys.setdefault(id(entry), []).append(key)
                    affected.add(key)
        return affected


class LayeredGlossary:
    """Maintains separate corpus and deck layers and incrementally updates a unified Glossary."""

    def __init__(self, pair: LanguagePair) -> None:
        self.pair = pair
        self.corpus = _CorpusLayer(pair)
        self.deck = _DeckLayer(pair)
        self.glossary = Glossary(pair=pair)
        self._donor_overrides: dict[int, Entry] = {}
        self._w_key_raw_ids: dict[str, set[int]] = {}
        self._entry_refcounts: dict[int, int] = {}
        self._compact_keys_set: set[str] = set()

    def _raw_bucket(self, key: str) -> list[Entry]:
        corpus_items = self.corpus.entries.get(key)
        deck_items = self.deck.entries.get(key)
        if not corpus_items and not deck_items:
            return []
        merged: list[Entry] = []
        seen: set[tuple[str, str, str | None]] = set()
        if corpus_items:
            for item in corpus_items:
                dedup = (item.term, item.gloss, item.article)
                if dedup not in seen:
                    seen.add(dedup)
                    merged.append(item)
        if deck_items:
            for item in deck_items:
                dedup = (item.term, item.gloss, item.article)
                if dedup not in seen:
                    seen.add(dedup)
                    merged.append(item)
        if len(merged) > 1:
            merged.sort(key=lambda item: _SOURCE_RANK.get(item.source, 9))
        return merged

    def _keys_for_raw_entry(self, raw_id: int) -> list[str]:
        keys = self.corpus._entry_keys.get(raw_id)
        if keys is not None:
            return keys
        return self.deck._entry_keys.get(raw_id, [])

    def _reconcile_keys(self, affected_keys: set[str]) -> None:
        if not affected_keys:
            return
        keys_to_update = set(affected_keys)
        w_keys = [k for k in affected_keys if k.startswith("w:")]
        raw_buckets_cache: dict[str, list[Entry]] = {}

        for w_key in w_keys:
            raw_bucket = self._raw_bucket(w_key)
            raw_buckets_cache[w_key] = raw_bucket
            new_raw_ids = {id(item) for item in raw_bucket}
            old_raw_ids = self._w_key_raw_ids.get(w_key, set())
            new_overrides = _compute_donor_overrides(raw_bucket) if len(raw_bucket) > 1 else {}

            # Update or clear overrides for entries currently or previously in this w: bucket.
            for raw_id in old_raw_ids | new_raw_ids:
                prev_override = self._donor_overrides.get(raw_id)
                next_override = new_overrides.get(raw_id)
                if next_override is None:
                    if prev_override is not None:
                        self._donor_overrides.pop(raw_id, None)
                        keys_to_update.update(self._keys_for_raw_entry(raw_id))
                elif prev_override != next_override:
                    self._donor_overrides[raw_id] = next_override
                    keys_to_update.update(self._keys_for_raw_entry(raw_id))

            if new_raw_ids:
                self._w_key_raw_ids[w_key] = new_raw_ids
            else:
                self._w_key_raw_ids.pop(w_key, None)

        new_buckets: dict[str, list[Entry]] = {}
        for key in keys_to_update:
            cached_raw = raw_buckets_cache.get(key)
            key_raw = cached_raw if cached_raw is not None else self._raw_bucket(key)
            if key_raw:
                new_buckets[key] = [
                    self._donor_overrides.get(id(item), item) for item in key_raw
                ]
            else:
                new_buckets[key] = []

        compact_keys_changed = False
        with self.glossary._lock:
            for key, bucket in new_buckets.items():
                old_bucket = self.glossary.entries.get(key)
                if old_bucket:
                    for old_entry in old_bucket:
                        oid = id(old_entry)
                        remaining = self._entry_refcounts.get(oid, 0) - 1
                        if remaining <= 0:
                            self._entry_refcounts.pop(oid, None)
                        else:
                            self._entry_refcounts[oid] = remaining
                if bucket:
                    self.glossary.entries[key] = bucket
                    for new_entry in bucket:
                        nid = id(new_entry)
                        self._entry_refcounts[nid] = self._entry_refcounts.get(nid, 0) + 1
                    if key.startswith("w:") and key not in self._compact_keys_set:
                        self._compact_keys_set.add(key)
                        compact_keys_changed = True
                else:
                    self.glossary.entries.pop(key, None)
                    if key.startswith("w:") and key in self._compact_keys_set:
                        self._compact_keys_set.discard(key)
                        compact_keys_changed = True
            self.glossary._entry_count_cache = len(self._entry_refcounts)
            if compact_keys_changed:
                self.glossary._compact_keys_cache = None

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

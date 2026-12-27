"""Core glossary data types, surface normalization, shared insertion, and lookup index."""

from __future__ import annotations

import sys
import threading
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..languages import DEFAULT_PAIR, LanguagePair, deterministic_ipa, fold_text

if TYPE_CHECKING:
    from ..diglot import Article
    from ..lexicon import LexiconManager

SURFACE_AID_FIELDS = ("reading", "hanja", "ipa", "pronunciation_note")
_DONOR_FIELDS = SURFACE_AID_FIELDS
_SURFACE_PUNCT_STRIP = " \t\r\n.,;:!?\"'“”‘’()[]¿¡—–-«»「」『』()。"

# Words too common to be worth an entry: auto-folded in ``app.languages``.
_STOP = DEFAULT_PAIR.target.folded_function_words
_DERIVED_SUFFIXES = DEFAULT_PAIR.target.derived_suffixes
STOPWORDS = DEFAULT_PAIR.combined_stopwords

_MIN_WORD = 2

# Where an entry came from, in the order we prefer to show it. A curated phrase
# beats an inline gloss, which beats the learner's own note, which beats the
# bundled offline lexicon.
_SOURCE_RANK = {"focus": 0, "vocabulary box": 1, "article": 2, "your deck": 3, "lexicon": 4}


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


def normalise(text: str) -> str:
    """Lowercase and strip accents -- exposed for callers doing their own keys."""
    return fold_text(text)


def is_inflection(form: str, term: str, *, pair: LanguagePair | None = None) -> bool:
    """Whether a stem match is the same word in another form."""
    return (pair or DEFAULT_PAIR).target.is_inflection(form, term)


def _deterministic_ipa(term: str, target_code: str) -> str | None:
    """Resolve ``deterministic_ipa`` via ``app.glossary`` so package-level monkeypatches apply."""
    pkg = sys.modules.get(__package__ or "")
    fn = getattr(pkg, "deterministic_ipa", deterministic_ipa) if pkg is not None else deterministic_ipa
    result: str | None = fn(term, target_code)
    return result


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


def insert_entry(
    entry: Entry,
    buckets: dict[str, list[Entry]],
    pair: LanguagePair,
    *,
    seen: dict[str, set[tuple[str, str, str | None]]] | None = None,
    sort_buckets: bool = True,
) -> bool:
    """Insert ``entry`` across all index keys, deduplicating and backfilling IPA."""
    if not entry.gloss or not entry.term:
        return False
    dedup_key = (entry.term, entry.gloss, entry.article)
    mutated = False
    for key in Glossary.keys_for(entry.term, pair=pair):
        if seen is not None:
            key_seen = seen.setdefault(key, set())
            if dedup_key in key_seen:
                continue
            key_seen.add(dedup_key)
            bucket = buckets.setdefault(key, [])
        else:
            bucket = buckets.setdefault(key, [])
            if any(
                same.term == entry.term
                and same.gloss == entry.gloss
                and same.article == entry.article
                for same in bucket
            ):
                continue
        bucket.append(entry)
        if sort_buckets:
            bucket.sort(key=lambda item: _SOURCE_RANK.get(item.source, 9))
        mutated = True
    if mutated and not entry.ipa:
        entry.ipa = _deterministic_ipa(entry.term, pair.target.code)
    return mutated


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
        resolved_pair = pair or self.pair
        with self._lock:
            if insert_entry(entry, self.entries, resolved_pair, sort_buckets=True):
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
        from .layered import build_glossary

        self.replace_from(build_glossary(self.pair, articles, deck, lexicons=lexicons))
        return self

    # -- lookup ----------------------------------------------------------- #

    def lookup(
        self,
        term: str,
        *,
        article: str | None = None,
        pair: LanguagePair | None = None,
    ) -> Entry | None:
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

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
from dataclasses import dataclass, field
from typing import Any

from .diglot import Article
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
            self._add(
                Entry(
                    term=term,
                    gloss=span.gloss,
                    source="article",
                    article=article.slug,
                    article_title=article.title,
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

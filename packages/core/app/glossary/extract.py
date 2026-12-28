"""Article and deck glossary extraction, inline span heuristics, and stateless mining."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from ..diglot.models import Span, _reading_from_span
from ..languages import LanguagePair, get_pair_or_default
from .index import insert_entry
from .models import Entry

if TYPE_CHECKING:
    from ..diglot import Article

_VOCAB_SPLIT_RE = re.compile(r"[/,;]")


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
    """Lightweight stateless-mining collector without Glossary locks."""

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
        insert_entry(
            entry,
            self.buckets,
            pair or self.pair,
            seen=self._seen,
            sort_buckets=False,
        )


def _mine_article(article: Article, pair: LanguagePair) -> dict[str, list[Entry]]:
    collector = _EntryBucketCollector(pair)
    resolved_pair = _resolve_pair(getattr(article, "language_pair", None), pair)
    for entry in _extract_article_entries(article, resolved_pair):
        collector._add(entry, pair=resolved_pair)
    return collector.buckets


def _mine_deck_word(
    word: dict[str, Any],
    pair: LanguagePair,
    *,
    seen: dict[str, set[tuple[str, str, str | None]]] | None = None,
) -> dict[str, list[Entry]]:
    collector = _EntryBucketCollector(pair, seen=seen)
    resolved_pair = _resolve_pair(word.get("language_pair"), pair)
    for entry in _extract_deck_word_entries(word, resolved_pair):
        collector._add(entry, pair=resolved_pair)
    return collector.buckets

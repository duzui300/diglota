"""Domain models for parsed diglot articles, blocks, spans, and anchors."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from ..languages import (
    DEFAULT_PAIR,
    DEFAULT_PAIR_ID,
    EN_ES_PAIR,
    LanguagePair,
    get_pair_or_default,
)


def _focus_key(term: str, *, pair: LanguagePair = EN_ES_PAIR) -> str:
    """A dedup key for a focus phrase."""
    words = [w for w in pair.target.tokenize(term) if w]
    if not words:
        return pair.target.fold(term.strip())
    longest = max(words, key=len)
    folded = pair.target.fold(longest)
    if not pair.target.word_spaced:
        return folded
    return folded[:5] if len(folded) >= 5 else folded


def _reading_from_span(span: Span) -> str | None:
    """Build a compact reading string from a span's inline annotations."""
    if not span.annotations:
        return None
    parts: list[str] = []
    cursor = 0
    text = span.text
    for ann in sorted(span.annotations, key=lambda a: int(a.get("start", 0))):
        start = int(ann.get("start", 0))
        end = int(ann.get("end", start))
        if start < cursor or end > len(text):
            continue
        if start > cursor:
            parts.append(text[cursor:start])
        parts.append(str(ann.get("aid") or ""))
        cursor = end
    if cursor < len(text):
        parts.append(text[cursor:])
    reading = "".join(parts).strip()
    return reading if reading and reading != text.strip() else None


def _legacy_stats_aliases(
    *, target_words: int, base_words: int, target_ratio: float
) -> dict[str, Any]:
    """Legacy EN-ES stat keys retained for API/UI/extension backwards compatibility."""
    return {
        "es_words": target_words,
        "en_words": base_words,
        "spanish_ratio": target_ratio,
    }


@dataclass
class Span:
    """A run of text in one language, with optional gloss, emphasis, and reading aids."""

    lang: str
    text: str
    gloss: str | None = None
    bold: bool = False
    # True when the span was bolded in the source, i.e. it is a focus word of
    # the lesson rather than incidental target-language prose.
    target: bool = False
    annotations: list[dict[str, Any]] | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"lang": self.lang, "text": self.text}
        if self.gloss:
            out["gloss"] = self.gloss
        if self.bold:
            out["bold"] = True
        if self.target:
            out["target"] = True
        if self.annotations:
            out["annotations"] = [dict(a) for a in self.annotations]
        return out


@dataclass
class Block:
    """One paragraph, heading, byline, date, quote or reference line."""

    kind: Literal["p", "h", "byline", "date", "quote", "ref"]
    spans: list[Span] = field(default_factory=list)
    level: int = 0

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "spans": [s.to_dict() for s in self.spans]}
        if self.kind == "h":
            out["level"] = self.level
        return out

    @property
    def plain(self) -> str:
        return "".join(s.text for s in self.spans)


@dataclass
class VocabAnchor:
    """An entry in the post-reading Recycled Vocabulary Box."""

    term: str
    gloss: str | None = None
    examples: list[str] = field(default_factory=list)
    reading: str | None = None
    hanja: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"term": self.term, "gloss": self.gloss, "examples": self.examples}
        if self.reading:
            out["reading"] = self.reading
        if self.hanja:
            out["hanja"] = self.hanja
        return out


@dataclass
class GrammarNote:
    """An entry in the post-reading Grammar Breakdown."""

    title: str
    example: str | None = None
    explanation: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"title": self.title, "example": self.example, "explanation": self.explanation}


@dataclass
class VocabPair:
    """A focus word and its base-language gloss, harvested from the body text."""

    es: str
    en: str | None = None
    count: int = 1
    reading: str | None = None
    hanja: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"es": self.es, "en": self.en, "count": self.count}
        if self.reading:
            out["reading"] = self.reading
        if self.hanja:
            out["hanja"] = self.hanja
        return out


@dataclass
class Article:
    slug: str
    title: str
    author: str | None
    url: str | None
    preview: str | None
    date: str | None
    day: str | None
    blocks: list[Block]
    vocab: list[VocabAnchor]
    grammar: list[GrammarNote]
    source: str
    level: str | None = None
    weave: str | None = None
    register: str | None = None
    language_pair: str = DEFAULT_PAIR_ID
    base_lang: str = DEFAULT_PAIR.base.code
    target_lang: str = DEFAULT_PAIR.target.code
    _stats_cache: dict[str, Any] | None = field(default=None, init=False, compare=False, repr=False)
    _focus_pairs_cache: tuple[VocabPair, ...] | None = field(
        default=None, init=False, compare=False, repr=False
    )
    _vocab_profile_cache: dict[str, Any] | None = field(
        default=None, init=False, compare=False, repr=False
    )
    _content_fingerprint_cache: str | None = field(
        default=None, init=False, compare=False, repr=False
    )
    _context_sentences_cache: tuple[tuple[str, str], ...] | None = field(
        default=None, init=False, compare=False, repr=False
    )

    def to_dict(self, *, with_blocks: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "slug": self.slug,
            "title": self.title,
            "author": self.author,
            "url": self.url,
            "preview": self.preview,
            "date": self.date,
            "day": self.day,
            "level": self.level,
            "weave": self.weave,
            "register": self.register,
            "language_pair": self.language_pair,
            "base_lang": self.base_lang,
            "target_lang": self.target_lang,
            "source": self.source,
            "stats": self.stats(),
        }
        if with_blocks:
            data["vocab"] = [v.to_dict() for v in self.vocab]
            data["grammar"] = [g.to_dict() for g in self.grammar]
            data["blocks"] = [b.to_dict() for b in self.blocks]
        return data

    def focus_pairs(self) -> list[VocabPair]:
        """Bold target-language spans paired with the gloss that follows them."""
        if self._focus_pairs_cache is not None:
            return list(self._focus_pairs_cache)
        pair = get_pair_or_default(self.language_pair)
        uses_hanja = any(aid.id == "hanja" for aid in pair.target.reading_aids)
        found: dict[str, VocabPair] = {}
        for block in self.blocks:
            for span in block.spans:
                if span.lang != self.target_lang or not span.target:
                    continue
                key = _focus_key(span.text, pair=pair)
                if not key:
                    continue
                aid_val = _reading_from_span(span) if span.annotations else None
                if key in found:
                    found[key].count += 1
                    if found[key].en is None and span.gloss:
                        found[key].en = span.gloss
                    if aid_val:
                        if uses_hanja:
                            if found[key].hanja is None:
                                found[key].hanja = aid_val
                        elif found[key].reading is None:
                            found[key].reading = aid_val
                else:
                    found[key] = VocabPair(
                        es=span.text.strip(),
                        en=span.gloss,
                        reading=None if uses_hanja else aid_val,
                        hanja=aid_val if uses_hanja else None,
                    )
        self._focus_pairs_cache = tuple(found.values())
        return list(self._focus_pairs_cache)

    def stats(self) -> dict[str, Any]:
        if self._stats_cache is not None:
            return dict(self._stats_cache)
        pair = get_pair_or_default(self.language_pair)
        target_words = base_words = 0
        for block in self.blocks:
            for span in block.spans:
                if span.lang == self.target_lang:
                    target_words += pair.target.count_units(span.text)
                else:
                    base_words += pair.base.count_units(span.text)
        total = target_words + base_words
        ratio = round(target_words / total, 3) if total else 0.0
        self._stats_cache = {
            **_legacy_stats_aliases(
                target_words=target_words,
                base_words=base_words,
                target_ratio=ratio,
            ),
            "words": total,
            "target_words": target_words,
            "base_words": base_words,
            "target_ratio": ratio,
            "language_pair": self.language_pair,
            "base_lang": self.base_lang,
            "target_lang": self.target_lang,
            "paragraphs": sum(1 for b in self.blocks if b.kind == "p"),
        }
        return dict(self._stats_cache)

    def context_for(self, term: str) -> str | None:
        """The sentence a term appears in -- shown on the back of its card."""
        pair = get_pair_or_default(self.language_pair)
        needle = pair.target.fold(term)
        sentences = self._context_sentences_cache
        if sentences is None:
            built: list[tuple[str, str]] = []
            for block in self.blocks:
                if block.kind != "p":
                    continue
                for sentence in pair.split_sentences(block.plain):
                    built.append((pair.target.fold(sentence), sentence.strip()))
            sentences = tuple(built)
            self._context_sentences_cache = sentences
        for folded, stripped in sentences:
            if needle in folded:
                return stripped
        return None

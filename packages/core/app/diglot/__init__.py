"""Parser for the "diglot weave" article format.

Compatibility facade over the focused submodules:

- :mod:`app.diglot.models` — ``Article``, ``Block``, ``Span``, ``VocabAnchor``,
  ``GrammarNote``, ``VocabPair``.
- :mod:`app.diglot.spans` — inline Markdown cleaning, unit splitting, scoring,
  and :func:`parse_spans`.
- :mod:`app.diglot.markdown` — front-matter, body block, and anchor parsing
  (:func:`parse_article`).
- :mod:`app.diglot.corpus` — multi-lesson chunking, file/corpus loading, and
  fingerprinting.
"""

from __future__ import annotations

from .corpus import article_chunks, content_fingerprint, parse_corpus, parse_file
from .markdown import _looks_like_heading_line, parse_article
from .models import Article, Block, GrammarNote, Span, VocabAnchor, VocabPair
from .spans import (
    _ACCENTS,
    _AMBIGUOUS,
    _EN_SUFFIXES,
    _EN_WORDS,
    _ES_SUFFIXES,
    _ES_WORDS,
    _WORD_RE,
    _clean_gloss,
    _fold,
    _has_target_language,
    parse_spans,
    segment,
    word_score,
)

__all__ = [
    "_ACCENTS",
    "_AMBIGUOUS",
    "_EN_SUFFIXES",
    "_EN_WORDS",
    "_ES_SUFFIXES",
    "_ES_WORDS",
    "_WORD_RE",
    "Article",
    "Block",
    "GrammarNote",
    "Span",
    "VocabAnchor",
    "VocabPair",
    "_clean_gloss",
    "_fold",
    "_has_target_language",
    "_looks_like_heading_line",
    "article_chunks",
    "content_fingerprint",
    "parse_article",
    "parse_corpus",
    "parse_file",
    "parse_spans",
    "segment",
    "word_score",
]

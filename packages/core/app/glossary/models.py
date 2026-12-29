"""Leaf glossary data types and surface-normalization helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..surface_aids import (
    SURFACE_AID_FIELDS,
    SURFACE_PUNCT_STRIP,
    is_exact_surface,
    normalize_surface_term,
    strip_surface_punctuation,
)

_DONOR_FIELDS = SURFACE_AID_FIELDS
_SURFACE_PUNCT_STRIP = SURFACE_PUNCT_STRIP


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


__all__ = [
    "SURFACE_AID_FIELDS",
    "_DONOR_FIELDS",
    "_SURFACE_PUNCT_STRIP",
    "Entry",
    "is_exact_surface",
    "normalize_surface_term",
    "strip_surface_punctuation",
]

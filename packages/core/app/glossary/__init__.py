"""A local glossary, mined from the corpus the app already reads.

Compatibility facade over the focused submodules:

- :mod:`app.glossary.models` — ``Entry`` and surface-aid normalization helpers.
- :mod:`app.glossary.index` — ``Glossary``, shared entry insertion, ``STOPWORDS``,
  ``normalise``, and ``is_inflection``.
- :mod:`app.glossary.extract` — article/deck extraction, inline span heuristics,
  and stateless bucket mining.
- :mod:`app.glossary.layered` — incremental corpus/deck layers, donor enrichment,
  ``LayeredGlossary``, and :func:`build_glossary`.
- :mod:`app.glossary.cache` — thread-safe per-pair :class:`GlossaryCache` with
  single-flight rebuild coordination.
"""

from __future__ import annotations

from ..languages import deterministic_ipa
from .cache import GlossaryCache
from .index import (
    _SOURCE_RANK,
    STOPWORDS,
    Glossary,
    is_inflection,
    normalise,
)
from .layered import LayeredGlossary, build_glossary
from .models import (
    SURFACE_AID_FIELDS,
    Entry,
    is_exact_surface,
    normalize_surface_term,
    strip_surface_punctuation,
)

__all__ = [
    "STOPWORDS",
    "SURFACE_AID_FIELDS",
    "_SOURCE_RANK",
    "Entry",
    "Glossary",
    "GlossaryCache",
    "LayeredGlossary",
    "build_glossary",
    "deterministic_ipa",
    "is_exact_surface",
    "is_inflection",
    "normalise",
    "normalize_surface_term",
    "strip_surface_punctuation",
]

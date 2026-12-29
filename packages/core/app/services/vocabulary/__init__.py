"""Vocabulary deck query orchestration, article IPA/lexicon helpers, and cloze resolution.

Compatibility facade over the focused submodules:

- :mod:`app.services.vocabulary.csv_export` — formula-safe CSV serialization.
- :mod:`app.services.vocabulary.article_glossary` — article-scoped glossary,
  offline lexicon, base-ruby, and IPA assembly.
- :mod:`app.services.vocabulary.review_cloze` — review card context hydration
  and LLM cloze caching.
- :mod:`app.services.vocabulary.deck` — vocabulary index joining, paginated
  deck queries, and word save/update orchestration.
"""

from __future__ import annotations

from .article_glossary import (
    _collect_uncovered_article_tokens,
    article_base_lexicon_entries,
    article_glossary_entries,
    article_ipa_map,
    article_lexicon_entries,
    build_article_glossary_payload,
)
from .csv_export import csv_safe, format_vocabulary_csv
from .deck import (
    _VALID_SORT_MODES,
    build_vocabulary_index,
    list_deck_words,
    save_vocabulary_word,
    update_vocabulary_word,
)
from .review_cloze import (
    _CLOZE_MISS_TTL_SECONDS,
    enrich_review_cards,
    hydrate_card_context,
    hydrate_context_and_runs,
    resolve_review_cloze,
)

__all__ = [
    "_CLOZE_MISS_TTL_SECONDS",
    "_VALID_SORT_MODES",
    "_collect_uncovered_article_tokens",
    "article_base_lexicon_entries",
    "article_glossary_entries",
    "article_ipa_map",
    "article_lexicon_entries",
    "build_article_glossary_payload",
    "build_vocabulary_index",
    "csv_safe",
    "enrich_review_cards",
    "format_vocabulary_csv",
    "hydrate_card_context",
    "hydrate_context_and_runs",
    "list_deck_words",
    "resolve_review_cloze",
    "save_vocabulary_word",
    "update_vocabulary_word",
]

"""Domain services extracted from :mod:`app.runtime` and HTTP route handlers."""

from __future__ import annotations

from .imports import (
    ImportService,
    ImportValidationError,
    build_import_preview,
    find_url_duplicate,
    inspect_import_source,
    make_excerpt,
    normalize_match_url,
    resolve_import_body,
    validate_source_url,
)
from .library import build_reading_stats, pick_next_lesson
from .library_files import DeleteArticleResult, LibraryFileError, LibraryFilesService
from .lookup import LookupService
from .vocabulary import (
    article_ipa_map,
    article_lexicon_entries,
    build_article_glossary_payload,
    build_vocabulary_index,
    csv_safe,
    enrich_review_cards,
    format_vocabulary_csv,
    hydrate_card_context,
    hydrate_context_and_runs,
    list_deck_words,
    resolve_review_cloze,
    save_vocabulary_word,
    update_vocabulary_word,
)

__all__ = [
    "DeleteArticleResult",
    "ImportService",
    "ImportValidationError",
    "LibraryFileError",
    "LibraryFilesService",
    "LookupService",
    "article_ipa_map",
    "article_lexicon_entries",
    "build_article_glossary_payload",
    "build_import_preview",
    "build_reading_stats",
    "build_vocabulary_index",
    "csv_safe",
    "enrich_review_cards",
    "find_url_duplicate",
    "format_vocabulary_csv",
    "hydrate_card_context",
    "hydrate_context_and_runs",
    "inspect_import_source",
    "list_deck_words",
    "make_excerpt",
    "normalize_match_url",
    "pick_next_lesson",
    "resolve_import_body",
    "resolve_review_cloze",
    "save_vocabulary_word",
    "update_vocabulary_word",
    "validate_source_url",
]

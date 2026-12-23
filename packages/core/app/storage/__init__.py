"""Modular SQLite persistence package for Diglota."""

from .db import Database, days_ago, now_iso, parse_iso
from .ops import OpsRepo
from .reading import ReadingRepo
from .reviews import ReviewRepo, UndoReviewResult, UndoReviewStatus
from .schema import DEAD_V4_TABLES, SCHEMA, SCHEMA_VERSION, migrate
from .search_text import build_word_search_text
from .vocabulary import VocabularyRepo

__all__ = [
    "DEAD_V4_TABLES",
    "SCHEMA",
    "SCHEMA_VERSION",
    "Database",
    "OpsRepo",
    "ReadingRepo",
    "ReviewRepo",
    "UndoReviewResult",
    "UndoReviewStatus",
    "VocabularyRepo",
    "build_word_search_text",
    "days_ago",
    "migrate",
    "now_iso",
    "parse_iso",
]

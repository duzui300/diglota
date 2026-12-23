"""SQLite schema DDL and migration re-exports for Diglota."""

from __future__ import annotations

from .migrations import migrate
from .schema_ddl import (
    _V5_COMPOSITE_INDEXES,
    _V6_LOOKUP_STATS_DDL,
    _V6_PERF_INDEXES,
    _V6_PERF_TRIGGERS,
    _V6_WORD_COLUMNS,
    DEAD_V4_TABLES,
    SCHEMA,
    SCHEMA_VERSION,
)

__all__ = [
    "DEAD_V4_TABLES",
    "SCHEMA",
    "SCHEMA_VERSION",
    "_V5_COMPOSITE_INDEXES",
    "_V6_LOOKUP_STATS_DDL",
    "_V6_PERF_INDEXES",
    "_V6_PERF_TRIGGERS",
    "_V6_WORD_COLUMNS",
    "migrate",
]

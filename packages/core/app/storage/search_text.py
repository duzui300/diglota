"""Leaf search-text folding and context-run JSON helpers for vocabulary storage."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from typing import Any

from ..languages import fold_text

_SEARCH_COLS = (
    "term",
    "lemma",
    "gloss",
    "pos",
    "note",
    "reading",
    "hanja",
    "ipa",
    "pronunciation_note",
    "context",
    "article_slug",
)
_SEARCH_DELIM = "\x1f"


def build_word_search_text(values: Any = None, **fields: Any) -> str:
    """Pre-fold the searchable columns of a word row joined by ASCII unit separator."""
    if values is None:
        return _SEARCH_DELIM.join(fold_text(str(fields.get(col) or "")) for col in _SEARCH_COLS)
    if isinstance(values, sqlite3.Row):
        keys = set(values.keys())
        return _SEARCH_DELIM.join(
            fold_text(str(values[col] or "")) if col in keys else ""
            for col in _SEARCH_COLS
        )
    return _SEARCH_DELIM.join(fold_text(str(values.get(col) or "")) for col in _SEARCH_COLS)


def _serialize_context_runs(runs: Sequence[dict[str, Any]] | None) -> str | None:
    if not runs:
        return None
    cleaned: list[dict[str, str]] = []
    for item in runs:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        text = str(item.get("text") or "")
        if role in ("base", "target") and text:
            cleaned.append({"role": role, "text": text})
    return json.dumps(cleaned, ensure_ascii=False) if cleaned else None


def _deserialize_context_runs(raw: Any) -> list[dict[str, str]] | None:
    if not raw:
        return None
    if isinstance(raw, list):
        return raw
    if not isinstance(raw, str):
        return None
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, list):
        return None
    cleaned = [
        {"role": str(item["role"]), "text": str(item["text"])}
        for item in parsed
        if isinstance(item, dict)
        and item.get("role") in ("base", "target")
        and isinstance(item.get("text"), str)
        and item.get("text")
    ]
    return cleaned or None

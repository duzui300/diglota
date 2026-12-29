"""Formula-safe CSV serialization for exported vocabulary decks."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from typing import Any

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")
_CSV_FORMULA_TRIGGERS = ("=", "+", "-", "@")


def csv_safe(value: Any) -> str:
    """Neutralize spreadsheet formula prefixes (CSV injection defense)."""
    text = str(value or "")
    if text and (
        text[0] in _CSV_FORMULA_PREFIXES
        or text.lstrip().startswith(_CSV_FORMULA_TRIGGERS)
    ):
        return "'" + text
    return text


def format_vocabulary_csv(
    rows: Iterable[Any],
    *,
    target_name: str,
    base_name: str,
) -> str:
    """Serialize exported vocabulary rows into a formula-safe CSV string."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        target_name, base_name, "Part of speech",
        "Context", "Article", "Interval (days)", "Stability", "Difficulty",
        "IPA", "Pronunciation note", "Reading", "Hanja",
    ])
    for row in rows:
        writer.writerow([
            csv_safe(row["term"]),
            csv_safe(row["gloss"]),
            csv_safe(row["pos"]),
            csv_safe(row["context"]),
            csv_safe(row["article_slug"]),
            f"{row['interval_days'] or 0:.1f}",
            f"{row['stability'] or 0:.2f}",
            f"{row['difficulty'] or 0:.2f}",
            csv_safe(row["ipa"]),
            csv_safe(row["pronunciation_note"]),
            csv_safe(row["reading"]),
            csv_safe(row["hanja"]),
        ])
    return buffer.getvalue()

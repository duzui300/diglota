"""Paragraph parsing, redistribution, and block chunking for article weaving."""

from __future__ import annotations

import json
import re
from typing import Any

from ..languages import DEFAULT_PAIR, LanguagePair
from ..llm import _strip_thinking
from .models import CHUNK_WORDS, PARAGRAPH_MARK, _count_units, _join_sentences


def _parse_json_paragraphs(text: str) -> list[str] | None:
    """Extract a ``paragraphs`` list when the model responds with a JSON object."""
    if not (text.startswith("{") and text.endswith("}")):
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("paragraphs"), list):
        return None
    items = [re.sub(r"\s+", " ", str(p)).strip() for p in parsed["paragraphs"] if str(p).strip()]
    return items or None


def _split_paragraphs(text: str) -> list[str]:
    """Split a model's woven response into normalized paragraphs."""
    cleaned = _strip_thinking(text or "")
    cleaned = re.sub(r"^\s*```[a-z]*\s*$", "", cleaned, flags=re.M).strip()
    json_items = _parse_json_paragraphs(cleaned)
    if json_items is not None:
        return json_items
    if PARAGRAPH_MARK in cleaned:
        parts = [p.strip() for p in cleaned.split(PARAGRAPH_MARK)]
    else:
        parts = [p.strip() for p in re.split(r"\n\s*\n", cleaned)]
    return [re.sub(r"\s+", " ", p) for p in parts if p.strip()]


def _redistribute(
    paragraphs: list[str],
    wanted: list[str],
    *,
    pair: LanguagePair | None = None,
) -> list[str]:
    """Re-split a merged weave back into the source's paragraph structure."""
    resolved = pair or DEFAULT_PAIR
    text = _join_sentences([p.strip() for p in paragraphs if p.strip()], pair=resolved)
    sentences = resolved.split_sentences(text)
    if len(sentences) < len(wanted):
        return paragraphs

    weights = [max(_count_units(w, pair=pair), 1) for w in wanted]
    total = sum(weights)
    out: list[str] = []
    index = 0
    for position, weight in enumerate(weights):
        remaining_paragraphs = len(weights) - position - 1
        if remaining_paragraphs == 0:
            take = len(sentences) - index
        else:
            share = weight / total
            take = max(1, round(len(sentences) * share))
            take = min(take, len(sentences) - index - remaining_paragraphs)
        if take <= 0:
            continue
        out.append(_join_sentences(sentences[index : index + take], pair=resolved))
        index += take
    return out if len(out) == len(wanted) else paragraphs


def _chunk_paragraphs(
    paragraphs: list[str],
    max_words: int = CHUNK_WORDS,
    *,
    pair: LanguagePair | None = None,
) -> list[list[str]]:
    chunks: list[list[str]] = []
    current: list[str] = []
    count = 0
    for paragraph in paragraphs:
        words = _count_units(paragraph, pair=pair)
        if current and count + words > max_words:
            chunks.append(current)
            current, count = [], 0
        current.append(paragraph)
        count += words
    if current:
        chunks.append(current)
    return chunks


def _chunk_pieces(
    pieces: list[tuple[str, str]],
    max_words: int = CHUNK_WORDS,
    *,
    pair: LanguagePair | None = None,
) -> tuple[list[list[str]], list[tuple[str, Any]]]:
    """Split an ordered block list into weavable groups, plus a layout to reassemble."""
    groups: list[list[str]] = []
    layout: list[tuple[str, Any]] = []
    current: list[str] = []
    words = 0

    def close_group() -> None:
        nonlocal current, words
        if current:
            groups.append(current)
            layout.append(("g", len(groups) - 1))
            current, words = [], 0

    for kind, text in pieces:
        if kind == "h":
            close_group()
            layout.append(("h", text))
            continue
        size = _count_units(text, pair=pair)
        if current and words + size > max_words:
            close_group()
        current.append(text)
        words += size
    close_group()
    return groups, layout

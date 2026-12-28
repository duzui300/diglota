"""Plain-text block parsing, citation filtering, and shared block normalization."""

from __future__ import annotations

import re
from typing import Any

from ..languages import LanguagePair
from .dom import _clean_text, _count_source_units
from .http import MIN_SOURCE_WORDS, FetchError
from .lang_detect import detect_blocks_language

MAX_HEADING_CHARS = 120

_CITATION_RE = re.compile(
    r"[A-Z][\w'’-]+,\s*(?:[A-Z]\.\s*){1,3}(?:et al\.?)?\s*[,(]?\s*(?:19|20)\d{2}"
)
_FULLNAME_CITE_RE = re.compile(
    r"[A-Z][\w'’-]+,\s*[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s*(?:[;(]|\d)"
)
_QUOTED_TITLE_RE = re.compile(r"\((?:19|20)\d{2}[a-z]?\),?\s*[\"“]")
_YEAR_PAREN_RE = re.compile(r"\((?:19|20)\d{2}[a-z]?\)")
_DOI_RE = re.compile(r"\bdoi:\s*10\.\d{4,}/|\bhttps?://doi\.org/")
_JOURNAL_RE = re.compile(r"\(\d{4}\)\s*\d+\s*\(\d+\)\s*:\s*\d+")
_MD_HEADING_RE = re.compile(r"^#{1,6}\s+(.*?)\s*#*$")
_NUMBERED_REF_RUN_RE = re.compile(r"^\s*(?:\d{1,3}\s+){3,}")


def _looks_like_citation(text: str) -> bool:
    """Detect bibliographies, reference lists, and further-reading entries."""
    if len(text) > 700:
        return False
    if _DOI_RE.search(text) or _JOURNAL_RE.search(text):
        return True
    citations = len(_CITATION_RE.findall(text)) + len(_FULLNAME_CITE_RE.findall(text))
    if citations >= 2:
        return True
    if citations == 1 and _QUOTED_TITLE_RE.search(text):
        return True
    if citations == 1 and len(_YEAR_PAREN_RE.findall(text)) >= 1 and len(text.split()) < 45:
        return True
    return bool(_NUMBERED_REF_RUN_RE.match(text))


def _clean_and_filter_blocks(
    blocks: list[dict[str, str]],
    *,
    drop_citations: bool,
    dedupe: bool,
) -> tuple[list[dict[str, str]], int]:
    cleaned: list[dict[str, str]] = []
    seen: set[str] = set()
    dropped_citations = 0

    for block in blocks:
        kind = "h" if block.get("kind") == "h" else "p"
        text = _clean_text(block.get("text", ""))
        if not text:
            continue
        if dedupe and text in seen:
            continue
        if drop_citations and kind == "p" and _looks_like_citation(text):
            dropped_citations += 1
            continue
        if kind == "h" and len(text) > MAX_HEADING_CHARS:
            kind = "p"
        seen.add(text)
        cleaned.append({"kind": kind, "text": text})

    return cleaned, dropped_citations


def _trim_edge_headings(
    cleaned: list[dict[str, str]],
    title: str | None,
) -> str | None:
    resolved_title = title
    while cleaned and cleaned[0]["kind"] == "h":
        resolved_title = resolved_title or cleaned[0]["text"]
        cleaned.pop(0)
    while cleaned and cleaned[-1]["kind"] == "h":
        cleaned.pop()
    return resolved_title


def normalize_blocks(
    blocks: list[dict[str, str]],
    *,
    title: str | None,
    byline: str | None,
    min_words: int = MIN_SOURCE_WORDS,
    pair: LanguagePair | None = None,
    drop_citations: bool = False,
    dedupe: bool = False,
) -> dict[str, Any]:
    """Apply shared post-extraction normalization across URL, HTML, EPUB, and plain-text sources."""
    cleaned, dropped_citations = _clean_and_filter_blocks(
        blocks,
        drop_citations=drop_citations,
        dedupe=dedupe,
    )
    resolved_title = _trim_edge_headings(cleaned, title)
    words = sum(
        _count_source_units(block["text"], pair=pair)
        for block in cleaned
        if block["kind"] == "p"
    )

    return {
        "title": resolved_title,
        "byline": byline,
        "blocks": cleaned,
        "words": words,
        "dropped_citations": dropped_citations,
        "meets_min_words": words >= min_words,
    }


def split_paragraphs(text: str) -> list[str]:
    """Split plain text on blank lines, falling back to single newlines when none exist."""
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    chunks = [c for c in re.split(r"\n[ \t]*\n", raw) if c.strip()]
    if len(chunks) <= 1:
        lines = [line for line in raw.split("\n") if line.strip()]
        if len(lines) > 1:
            chunks = lines
    return chunks


def _looks_like_headline(line: str) -> bool:
    stripped = line.strip()
    return 3 < len(stripped) <= MAX_HEADING_CHARS and not stripped.endswith(
        (".", "!", "?", ":", ",", ";", "。", "！", "？", "؟", "؛")
    )


def _extract_markdown_heading(lines: list[str]) -> str | None:
    if len(lines) != 1:
        return None
    heading = _MD_HEADING_RE.match(lines[0])
    if not heading:
        return None
    return _clean_text(heading.group(1))


def _matches_leading_title(
    lines: list[str],
    joined: str,
    *,
    hint_clean: str,
    strip_headline: bool,
) -> bool:
    if len(lines) != 1:
        return False
    if hint_clean:
        return joined.casefold() == hint_clean.casefold()
    return strip_headline and _looks_like_headline(lines[0])


def _parse_text_chunks(
    chunks: list[str],
    *,
    strip_headline: bool,
    hint_clean: str,
) -> tuple[list[dict[str, str]], str | None, str | None]:
    blocks: list[dict[str, str]] = []
    title: str | None = None
    byline: str | None = None

    for chunk in chunks:
        lines = [line.strip() for line in chunk.split("\n") if line.strip()]
        if not lines:
            continue
        heading_text = _extract_markdown_heading(lines)
        if heading_text is not None:
            if heading_text:
                blocks.append({"kind": "h", "text": heading_text})
            continue
        joined = _clean_text(" ".join(lines))
        if byline is None and not blocks and joined.lower().startswith("by ") and len(joined) < 90:
            byline = joined[3:].strip()
            continue
        if title is None and not blocks and _matches_leading_title(
            lines, joined, hint_clean=hint_clean, strip_headline=strip_headline
        ):
            title = joined
            continue
        if joined:
            blocks.append({"kind": "p", "text": joined})

    return blocks, title, byline


def blocks_from_text(
    text: str,
    *,
    min_words: int = MIN_SOURCE_WORDS,
    pair: LanguagePair | None = None,
    strip_headline: bool = True,
    title_hint: str | None = None,
) -> dict[str, Any]:
    """Build normalized article blocks from plain text pasted by the reader."""
    chunks = split_paragraphs(text)
    blocks, title, byline = _parse_text_chunks(
        chunks,
        strip_headline=strip_headline,
        hint_clean=(title_hint or "").strip(),
    )

    normalized = normalize_blocks(
        blocks,
        title=title,
        byline=byline,
        min_words=min_words,
        pair=pair,
        drop_citations=False,
        dedupe=False,
    )

    if not normalized["meets_min_words"]:
        raise FetchError(
            f"only {normalized['words']} words of text, and weaving a lesson needs at least {min_words} -- "
            "a headline or a summary is not enough to build one from",
            code="too_short",
        )

    detected = detect_blocks_language(normalized["blocks"], title=normalized["title"])

    return {
        "title": normalized["title"],
        "byline": normalized["byline"],
        "blocks": normalized["blocks"],
        "words": normalized["words"],
        "dropped_citations": 0,
        "lang": detected.lang if detected is not None else None,
    }

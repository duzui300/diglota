"""Corpus discovery, multi-lesson chunking, file parsing, and content fingerprinting."""

from __future__ import annotations

import hashlib
import logging
import re
from pathlib import Path

from ..languages import LanguagePair
from .markdown import _slugify, parse_article
from .models import Article

log = logging.getLogger("diglot.parser")

_DAY_RE = re.compile(r"^#{1,6}\s+(Day\s+\d+)\s*$", re.IGNORECASE | re.MULTILINE)


def article_chunks(text: str) -> list[tuple[str | None, str]]:
    """Split a file's text into one chunk per lesson, as ``(day, text)`` pairs.

    Most files hold a single lesson and come back whole, with ``None`` for the
    day. A compilation like ``diglot.md`` separates its lessons with ``### Day N``
    headings and each chunk then carries its own front matter.
    """
    marks = list(_DAY_RE.finditer(text))
    if len(marks) < 2:
        return [(None, text)]
    out: list[tuple[str | None, str]] = []
    for index, mark in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
        out.append((mark.group(1), text[mark.end() : end]))
    return out


def parse_file(path: Path, *, pair: LanguagePair | str | None = None) -> list[Article]:
    """Parse a diglot Markdown file into one or more articles.

    Front-matter ``- **Language Pair:**`` always takes precedence over ``pair``.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    stem = path.stem
    # ``foo-2026-09-05T11-41-35.md.md`` -> ``foo``
    stem = re.sub(r"\.md$", "", stem)
    stem = re.sub(r"[-_]?\d{4}-\d{2}-\d{2}T[\d-]+$", "", stem).strip("-")

    chunks = article_chunks(text)
    if chunks[0][0] is not None:
        articles: list[Article] = []
        for day, chunk in chunks:
            label = (day or "Day").title()
            article = parse_article(
                chunk, fallback_slug=f"{stem}-{_slugify(label, 'day')}", day=label, pair=pair
            )
            if article:
                article.slug = f"{stem}-{article.slug}"
                articles.append(article)
        if articles:
            return articles

    article = parse_article(text, fallback_slug=stem, pair=pair)
    if article is None:
        return []
    # The filename is the article's identity, not its title.
    article.slug = stem
    return [article]


def parse_corpus(directory: Path) -> list[Article]:
    """Parse every ``*.md`` in a directory, newest-first ordering applied later."""
    articles: list[Article] = []
    for path in sorted(directory.glob("*.md")):
        if path.name.lower().startswith("readme"):
            continue
        try:
            articles.extend(parse_file(path))
        except Exception as exc:  # a malformed file must not sink the library
            log.warning("failed to parse %s: %s: %s", path.name, type(exc).__name__, exc)
    return articles


def content_fingerprint(article: Article) -> str:
    """Stable hash of an article's text, used to invalidate cached AI output."""
    cached = getattr(article, "_content_fingerprint_cache", None)
    if isinstance(cached, str):
        return cached
    digest = hashlib.sha256()
    digest.update(article.title.encode("utf-8"))
    for block in article.blocks:
        digest.update(block.plain.encode("utf-8"))
    fp = digest.hexdigest()[:16]
    article._content_fingerprint_cache = fp
    return fp

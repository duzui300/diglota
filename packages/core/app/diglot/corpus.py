"""Corpus discovery, multi-lesson chunking, file parsing, and content fingerprinting."""

from __future__ import annotations

import hashlib
import io
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from ..languages import LanguagePair, get_pair_or_default
from .anchors import _strip_ruby
from .markdown import (
    _ANCHOR_HEADINGS,
    _FIELD_RE,
    _FRONT_MATTER_HEADINGS,
    _HEADING_RE,
    _HR_RE,
    _SIMPLE_FRONT_FIELDS,
    _slugify,
    parse_article,
    resolve_front_matter_pair,
)
from .models import Article
from .spans import _BOLD_RE, _clean

log = logging.getLogger("diglot.parser")

_DAY_RE = re.compile(r"^#{1,6}\s+(Day\s+\d+)\s*$", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class IndexedArticleMeta:
    """Lightweight slug and language-pair metadata extracted without full body parsing."""

    slug: str
    language_pair: str


@dataclass(frozen=True)
class FileIndexResult:
    """Outcome of a fast frontmatter scan of one markdown file."""

    entries: tuple[IndexedArticleMeta, ...]
    ambiguous: bool = False


def _file_stem(path: Path) -> str:
    stem = path.stem
    # ``foo-2026-09-05T11-41-35.md.md`` -> ``foo``
    stem = re.sub(r"\.md$", "", stem)
    return re.sub(r"[-_]?\d{4}-\d{2}-\d{2}T[\d-]+$", "", stem).strip("-")


def _is_known_front_matter_key(key: str) -> bool:
    if (
        key.startswith(("article title", "author"))
        or key in ("title", "languages")
        or any(token in key for token in ("weave", "grain", "register", "language pair"))
    ):
        return True
    return any(any(token in key for token in keywords) for keywords, _ in _SIMPLE_FRONT_FIELDS)


def _classify_header_heading(
    heading_text: str,
    *,
    day: str | None,
    title: str | None,
) -> tuple[str, str | None]:
    """Classify a heading during header scan: returns (action, updated_title)."""
    low = heading_text.lower()
    if any(h in low for h in _FRONT_MATTER_HEADINGS):
        return "front", title
    if any(h in low for h in _ANCHOR_HEADINGS):
        return "anchors", title
    if day and day.lower() in low:
        return "day", title
    resolved_title = title if title is not None else _strip_ruby(_BOLD_RE.sub(r"\1", heading_text)).strip()
    return "body", resolved_title


def _apply_header_field(
    key: str,
    raw_value: str,
    *,
    fallback_slug: str,
    in_front: bool,
    title: str | None,
    resolved_pair: LanguagePair,
) -> tuple[bool, str | None, LanguagePair]:
    """Apply a frontmatter field line during header scan: returns (consumed, title, pair)."""
    if key.startswith("article title") or key == "title":
        return True, _strip_ruby(_BOLD_RE.sub(r"\1", _clean(raw_value).strip())).strip(), resolved_pair
    if "language pair" in key or key == "languages":
        return True, title, resolve_front_matter_pair(_clean(raw_value).strip(), fallback_slug=fallback_slug)
    if in_front or _is_known_front_matter_key(key):
        return True, title, resolved_pair
    return False, title, resolved_pair


def _scan_chunk_header(
    source: str,
    *,
    fallback_slug: str,
    day: str | None = None,
    pair: LanguagePair | str | None = None,
) -> tuple[str | None, str, bool]:
    """Scan frontmatter and first body line of a chunk, returning ``(title, pair_id, has_body)``."""
    resolved_pair: LanguagePair = pair if isinstance(pair, LanguagePair) else get_pair_or_default(pair)
    title: str | None = None
    in_front = False
    for raw_line in io.StringIO(source):
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("```") or _HR_RE.match(line):
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            action, title = _classify_header_heading(heading.group(2).strip(), day=day, title=title)
            if action == "front":
                in_front = True
                continue
            if action == "day":
                in_front = False
                continue
            return title, resolved_pair.id, action == "body"
        field_match = _FIELD_RE.match(line)
        if field_match:
            key = field_match.group(1).strip().lower().rstrip(":")
            consumed, title, resolved_pair = _apply_header_field(
                key,
                field_match.group(2),
                fallback_slug=fallback_slug,
                in_front=in_front,
                title=title,
                resolved_pair=resolved_pair,
            )
            if consumed:
                in_front = True
                continue
        return title, resolved_pair.id, True
    return title, resolved_pair.id, False


def _scan_multi_chunk_index(
    stem: str,
    chunks: list[tuple[str | None, str]],
    *,
    pair: LanguagePair | str | None = None,
) -> FileIndexResult:
    metas: list[IndexedArticleMeta] = []
    for day, chunk in chunks:
        label = (day or "Day").title()
        fallback = f"{stem}-{_slugify(label, 'day')}"
        title, pair_id, has_body = _scan_chunk_header(chunk, fallback_slug=fallback, day=label, pair=pair)
        if not has_body:
            continue
        if title is None:
            return FileIndexResult(entries=(), ambiguous=True)
        chunk_slug = f"{stem}-{_slugify(title, fallback)}"
        metas.append(IndexedArticleMeta(slug=chunk_slug, language_pair=pair_id))
    if not metas:
        return FileIndexResult(entries=(), ambiguous=True)
    return FileIndexResult(entries=tuple(metas))


def scan_file_index(path: Path, *, pair: LanguagePair | str | None = None) -> FileIndexResult:
    """Extract article slugs and language pairs from frontmatter without full body parsing."""
    text = path.read_text(encoding="utf-8", errors="replace")
    stem = _file_stem(path)
    chunks = article_chunks(text)
    if chunks[0][0] is not None:
        return _scan_multi_chunk_index(stem, chunks, pair=pair)
    title, pair_id, has_body = _scan_chunk_header(text, fallback_slug=stem, pair=pair)
    if not has_body:
        return FileIndexResult(entries=())
    if title is None:
        return FileIndexResult(entries=(), ambiguous=True)
    return FileIndexResult(entries=(IndexedArticleMeta(slug=stem, language_pair=pair_id),))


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
    stem = _file_stem(path)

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

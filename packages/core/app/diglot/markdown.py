"""Markdown structure, front-matter, body block, and anchor parsing for diglot lessons."""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from ..languages import (
    DEFAULT_PAIR,
    DEFAULT_PAIR_ID,
    EN_ES_PAIR,
    LanguagePair,
    get_pair_or_default,
    get_registry,
    slugify_text,
)
from .models import Article, Block, GrammarNote, Span, VocabAnchor
from .spans import _BOLD_RE, _ITALIC_RE, _clean, _clean_gloss, _has_target_language, parse_spans

log = logging.getLogger("diglot.parser")

_HR_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMBERED_RE = re.compile(r"^\s*(\d+)[.)]\s+(.*)$")
_FIELD_RE = re.compile(r"^\s*[-*+]?\s*\*\*(.+?):?\*\*\s*:?\s*(.*)$")
_ITALIC_DATE_RE = re.compile(r"^[A-Z][a-z]+ \d{1,2},? \d{4}$")

_FRONT_MATTER_HEADINGS = ("article identification", "article confirmation", "article preview", "article info")
_ANCHOR_HEADINGS = ("post-reading anchors", "post reading anchors", "anchors")
_REFERENCE_RE = re.compile(r"^\s*(?:\[\d+\]|\[\w+\]|\d+\.\s+[A-Z][a-z]+,)|https?://\S+\s*$")
_FURNITURE_RE = re.compile(
    r"^(posted|published|updated|revised|reviewed|edited|written|last\s+update)\b"
    r"|\breviewed by\b|\bfact[- ]checked\b|\bmin(ute)? read\b",
    re.IGNORECASE,
)
_DATE_ONLY_RE = re.compile(
    r"^\s*(?:\d{1,2}\s+)?"
    r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
    r"\s+\d{1,2},?\s+\d{4}\s*$"
    r"|^\s*\d{1,2}\s+[a-z]+\s+\d{4}\s*$"
    r"|^\s*\d{4}-\d{2}-\d{2}\s*$",
    re.IGNORECASE,
)


def _looks_like_reference(text: str) -> bool:
    """Bibliography and footnote lines set apart and muted rather than woven into prose."""
    return bool(_REFERENCE_RE.search(text))


def _is_page_furniture(plain: str) -> bool:
    """Whether a heading-shaped line is the page's furniture rather than a title."""
    return "|" in plain or bool(_FURNITURE_RE.search(plain)) or bool(_DATE_ONLY_RE.match(plain))


def _looks_like_heading_line(text: str, *, pair: LanguagePair | None = None) -> bool:
    """Detect unmarked subheadings (short, no closing punctuation, no target-language text)."""
    resolved = pair or EN_ES_PAIR
    plain = _ITALIC_RE.sub(r"\1", _BOLD_RE.sub(r"\1", text)).strip()
    if not plain or len(plain) > 64:
        return False
    if resolved.base.count_units(plain) > 9 or len(resolved.target.word_re.findall(plain)) > 9:
        return False
    if plain[-1] in ".,;:—–-。！？、」』":
        return False
    return not _has_target_language(plain, pair=resolved) and not _is_page_furniture(plain)


def _item_body(line: str) -> tuple[bool, str] | None:
    """Split a list item into ``(is_numbered, content)``, or ``None``."""
    numbered = _NUMBERED_RE.match(line)
    if numbered:
        return True, numbered.group(2)
    bullet = _BULLET_RE.match(line)
    if bullet:
        return False, bullet.group(1)
    return None


def _looks_like_example(text: str) -> bool:
    """Numbered sub-items under a term are usage examples, not new terms."""
    return text.lstrip().startswith(("“", '"', "'", "*“", "...", "…"))


def _parse_vocab_item(content: str) -> VocabAnchor | None:
    cleaned = _clean(content).strip()
    term_part, sep, gloss_part = cleaned.partition("(")
    term = re.sub(r"\s+", " ", _BOLD_RE.sub(r"\1", term_part.strip()).strip()).strip(" ,;:/*")
    gloss = _clean_gloss(gloss_part.split(")", 1)[0]) if sep else None
    return VocabAnchor(term=term, gloss=gloss or None) if term else None


def _parse_vocab_box(lines: Sequence[str]) -> list[VocabAnchor]:
    anchors: list[VocabAnchor] = []
    current: VocabAnchor | None = None
    for line in lines:
        if not line.strip():
            continue
        item = _item_body(line)
        if item is not None:
            is_numbered, content = item
            if current is not None and (is_numbered or _looks_like_example(content)):
                example = _clean(content).strip()
                if example:
                    current.examples.append(example)
                continue
            anchor = _parse_vocab_item(content)
            if anchor is not None:
                current = anchor
                anchors.append(current)
            continue

        if current is not None:
            extra = _clean(line.strip())
            if not current.gloss and "(" in extra:
                current.gloss = extra.split("(", 1)[1].rstrip(")").strip()
            elif current.examples:
                current.examples[-1] += " " + extra
            else:
                current.examples.append(extra)
    return anchors


def _start_grammar_note(content: str) -> GrammarNote:
    title = _clean(content).strip()
    bold = _BOLD_RE.match(title)
    if bold:
        note = GrammarNote(title=bold.group(1).rstrip(":").strip())
        rest = title[bold.end() :].strip()
        if rest:
            note.explanation = rest
        return note
    return GrammarNote(title=title.rstrip(":").strip())


def _append_grammar_bullet(current: GrammarNote, content: str) -> None:
    cleaned = _clean(content).strip()
    label, sep, value = cleaned.partition(":")
    label_clean = label.strip().strip("*").lower()
    if sep and label.count("*") % 2 == 1 and value.lstrip().startswith("*"):
        value = value.lstrip()[1:]
    value = value.strip()
    if sep and label_clean in ("example", "examples"):
        current.example = f"{current.example} {value}".strip() if current.example else value
    elif sep and label_clean in ("explanation", "why", "note", "grammar concept", "concept", "pattern"):
        current.explanation = f"{current.explanation} {value}".strip() if current.explanation else value
    else:
        current.explanation = f"{current.explanation or ''} {cleaned}".strip()


def _parse_grammar(lines: Sequence[str]) -> list[GrammarNote]:
    notes: list[GrammarNote] = []
    current: GrammarNote | None = None
    for line in lines:
        if not line.strip():
            continue
        item = _item_body(line)
        if item is not None:
            is_numbered, content = item
            if is_numbered:
                current = _start_grammar_note(content)
                notes.append(current)
            elif current is not None:
                _append_grammar_bullet(current, content)
            continue
        if current is not None:
            current.explanation = f"{current.explanation or ''} {_clean(line.strip())}".strip()
    return notes


def _slugify(text: str, fallback: str) -> str:
    return slugify_text(text, fallback, max_length=60)


def _normalise(text: str) -> str:
    return re.sub(r"[^\w]+", " ", unicodedata.normalize("NFKC", text).lower()).strip()


def _drop_repeated_front_matter(blocks: list[Block], title: str | None, author: str | None) -> list[Block]:
    """Remove the title, byline, and date the body repeats from the front matter."""
    out = list(blocks)
    if out and out[0].kind == "h" and title and _normalise(out[0].plain) == _normalise(title):
        out.pop(0)
    if out and out[0].kind == "byline" and author:
        byline = _normalise(re.sub(r"^by\s+", "", out[0].plain, flags=re.I))
        if byline and (_normalise(author).startswith(byline) or byline.startswith(_normalise(author))):
            out.pop(0)
    if out and out[0].kind == "date":
        out.pop(0)
    return out


@dataclass
class _ArticleParseState:
    resolved_pair: LanguagePair
    fallback_slug: str
    day: str | None = None
    title: str | None = None
    author: str | None = None
    url: str | None = None
    preview: str | None = None
    date: str | None = None
    level: str | None = None
    weave: str | None = None
    register: str | None = None
    body: list[Block] = field(default_factory=list)
    vocab_lines: list[str] = field(default_factory=list)
    grammar_lines: list[str] = field(default_factory=list)
    section: Literal["front", "body", "anchors", "vocab", "grammar"] = "body"
    paragraph: list[str] = field(default_factory=list)
    in_anchors: bool = False
    saw_vocab: bool = False


def _flush_paragraph(state: _ArticleParseState) -> None:
    if not state.paragraph:
        return
    raw = " ".join(state.paragraph).strip()
    state.paragraph = []
    if not raw or _HR_RE.match(raw):
        return
    spans = parse_spans(raw, pair=state.resolved_pair)
    if spans:
        state.body.append(Block(kind="p", spans=spans))


def _resolve_front_matter_pair(state: _ArticleParseState, raw_value: str) -> None:
    raw_pair = raw_value.strip().lower()
    registry = get_registry()
    if registry.has(raw_pair):
        state.resolved_pair = registry.get(raw_pair)
        return
    log.warning("unrecognized language pair %r in %s; falling back to %s", raw_pair, state.fallback_slug, DEFAULT_PAIR_ID)
    state.resolved_pair = DEFAULT_PAIR


_SIMPLE_FRONT_FIELDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("url", "link"), "url"),
    (("preview", "summary"), "preview"),
    (("level", "cefr"), "level"),
    (("date",), "date"),
)


def _apply_front_matter_field(state: _ArticleParseState, key: str, value: str) -> None:
    if key.startswith("article title") or key == "title":
        state.title = _BOLD_RE.sub(r"\1", value).strip()
    elif key.startswith("author"):
        state.author = value
    elif "weave" in key or "grain" in key:
        state.weave = value.strip().lower()
    elif "register" in key:
        state.register = value.strip().lower() or None
    elif "language pair" in key or key == "languages":
        _resolve_front_matter_pair(state, value)
    else:
        for keywords, attr in _SIMPLE_FRONT_FIELDS:
            if any(token in key for token in keywords):
                setattr(state, attr, value)
                return


def _handle_heading(state: _ArticleParseState, depth: int, text: str) -> None:
    _flush_paragraph(state)
    low = text.lower()
    if any(h in low for h in _ANCHOR_HEADINGS):
        state.in_anchors = True
        state.section = "anchors"
        return
    if any(h in low for h in _FRONT_MATTER_HEADINGS):
        state.section = "front"
        return
    if state.in_anchors:
        if "vocab" in low:
            state.section = "vocab"
            state.saw_vocab = True
        elif "grammar" in low:
            state.section = "grammar"
        else:
            state.section = "anchors"
        return
    state.section = "body"
    if state.day and state.day.lower() in low:
        return
    state.body.append(
        Block(kind="h", level=depth, spans=[Span(lang=state.resolved_pair.base.code, text=_clean(text))])
    )


def _handle_anchor_line(state: _ArticleParseState, line: str, stripped: str) -> None:
    low = stripped.lower()
    if any(k in low for k in ("recycled vocabulary", "vocabulary box")):
        state.section = "vocab"
        state.saw_vocab = True
        return
    if "grammar breakdown" in low:
        state.section = "grammar"
        return
    if state.section == "grammar":
        state.grammar_lines.append(line)
    else:
        state.vocab_lines.append(line)


def _handle_front_matter_line(state: _ArticleParseState, line: str, stripped: str) -> bool:
    """Consume a front-matter line; return False to fall through into body parsing."""
    field_match = _FIELD_RE.match(line)
    if field_match:
        key = field_match.group(1).strip().lower().rstrip(":")
        _apply_front_matter_field(state, key, _clean(field_match.group(2)).strip())
        return True
    if not stripped:
        return True
    state.section = "body"
    return False


def _handle_bold_body_line(state: _ArticleParseState, inner: str) -> bool:
    """Classify a full-line ``**...**`` directive in the body; return True if consumed."""
    base_code = state.resolved_pair.base.code
    if inner.lower().startswith("by "):
        _flush_paragraph(state)
        state.body.append(Block(kind="byline", spans=[Span(lang=base_code, text=inner)]))
        return True

    label = inner.strip().lower().rstrip(":")
    if "recycled vocabulary" in label or "grammar breakdown" in label:
        _flush_paragraph(state)
        state.in_anchors = True
        if "vocab" in label:
            state.section = "vocab"
            state.saw_vocab = True
        else:
            state.section = "grammar"
        return True

    if not _has_target_language(inner, pair=state.resolved_pair) and not state.paragraph:
        _flush_paragraph(state)
        state.body.append(Block(kind="h", level=3, spans=[Span(lang=base_code, text=_clean(inner).strip())]))
        return True
    return False


def _handle_body_line(state: _ArticleParseState, stripped: str) -> None:
    if not stripped:
        _flush_paragraph(state)
        return
    byline = _BOLD_RE.fullmatch(stripped)
    if byline and _handle_bold_body_line(state, byline.group(1)):
        return
    base_code = state.resolved_pair.base.code
    if stripped.startswith("*") and stripped.endswith("*") and len(stripped) > 4 and not stripped.startswith("**"):
        inner = stripped.strip("*").strip()
        if _ITALIC_DATE_RE.match(inner):
            _flush_paragraph(state)
            state.body.append(Block(kind="date", spans=[Span(lang=base_code, text=inner)]))
            return
    if not state.paragraph and _looks_like_heading_line(stripped, pair=state.resolved_pair):
        _flush_paragraph(state)
        state.body.append(Block(kind="h", level=3, spans=[Span(lang=base_code, text=_clean(stripped).strip())]))
        return
    if _looks_like_reference(stripped):
        _flush_paragraph(state)
        state.body.append(Block(kind="ref", spans=[Span(lang=base_code, text=_clean(stripped).strip())]))
        return
    state.paragraph.append(stripped)


def _process_line(state: _ArticleParseState, raw_line: str) -> None:
    line = raw_line.rstrip()
    stripped = line.strip()
    if stripped.startswith("```"):
        return
    heading = _HEADING_RE.match(line)
    if heading:
        _handle_heading(state, len(heading.group(1)), heading.group(2).strip())
        return
    if _HR_RE.match(line):
        _flush_paragraph(state)
        return
    if state.in_anchors:
        _handle_anchor_line(state, line, stripped)
        return
    if state.section == "front" and _handle_front_matter_line(state, line, stripped):
        return
    _handle_body_line(state, stripped)


def _resolve_title(state: _ArticleParseState) -> str | None:
    if state.title is not None:
        return state.title
    return next((block.plain for block in state.body if block.kind == "h"), None)


def _finalize_anchors(state: _ArticleParseState) -> tuple[list[VocabAnchor], list[GrammarNote]]:
    grammar_lines, vocab_lines = state.grammar_lines, state.vocab_lines
    if state.section == "grammar" and not grammar_lines and vocab_lines and not state.saw_vocab:
        grammar_lines, vocab_lines = vocab_lines, []
    return _parse_vocab_box(vocab_lines), _parse_grammar(grammar_lines)


def parse_article(
    source: str,
    *,
    fallback_slug: str,
    day: str | None = None,
    pair: LanguagePair | str | None = None,
) -> Article | None:
    """Parse one article section (a whole file, or one ``### Day N`` chunk)."""
    resolved_pair: LanguagePair = pair if isinstance(pair, LanguagePair) else get_pair_or_default(pair)
    state = _ArticleParseState(resolved_pair=resolved_pair, fallback_slug=fallback_slug, day=day)
    for raw_line in source.splitlines():
        _process_line(state, raw_line)
    _flush_paragraph(state)

    title = _resolve_title(state)
    if not state.body or title is None:
        return None
    vocab, grammar = _finalize_anchors(state)
    body = _drop_repeated_front_matter(state.body, title, state.author)
    return Article(
        slug=_slugify(title, fallback_slug),
        title=title,
        author=state.author,
        url=state.url,
        preview=state.preview,
        date=state.date,
        day=day,
        blocks=body,
        vocab=vocab,
        grammar=grammar,
        source=fallback_slug,
        level=state.level,
        weave=state.weave,
        register=state.register,
        language_pair=state.resolved_pair.id,
        base_lang=state.resolved_pair.base.code,
        target_lang=state.resolved_pair.target.code,
    )

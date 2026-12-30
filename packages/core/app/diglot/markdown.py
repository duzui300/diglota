"""Markdown structure, front-matter, body block, and anchor parsing for diglot lessons."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Literal

from ..languages import (
    DEFAULT_PAIR,
    DEFAULT_PAIR_ID,
    EN_ES_PAIR,
    LanguagePair,
    get_pair_or_default,
    get_registry,
    list_profiles,
    slugify_text,
)
from .anchors import _parse_grammar, _parse_vocab_box, _strip_ruby
from .models import Article, Block, GrammarNote, Span, VocabAnchor
from .spans import (
    _BOLD_RE,
    _ITALIC_RE,
    _clean,
    _extract_annotations,
    _has_target_language,
    parse_spans,
)

log = logging.getLogger("diglot.parser")

_HR_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_FIELD_RE = re.compile(r"^\s*[-*+]?\s*\*\*(.+?):?\*\*\s*:?\s*(.*)$")
_ITALIC_DATE_RE = re.compile(r"^[A-Z][a-z]+ \d{1,2},? \d{4}$")

_FRONT_MATTER_HEADINGS = ("article identification", "article confirmation", "article preview", "article info")
_ANCHOR_HEADINGS = ("post-reading anchors", "post reading anchors", "anchors")
_REFERENCE_RE = re.compile(
    r"^\s*(?:\[\d+\]|\[\w+\])"
    r"|^\s*\d+\.\s+[A-Z][a-z]+,.*(?:\b(?:19|20)\d{2}\b|\bet\s+al\.|https?://|\bdoi:|\bpp?\.\s*\d)"
    r"|https?://\S+\s*$"
)
_BLOCKQUOTE_RE = re.compile(r"^\s*>")
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)")
_HEADING_REJECT_START = "\"'“‘«「『—–―>"
_HEADING_END_PUNCT = ".,;:!?؟—–-。！？、」』"
_CLOSING_QUOTES = "\"'”’»」』"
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
    if _BOLD_RE.search(text):
        return False
    return bool(_REFERENCE_RE.search(text))


def _is_page_furniture(plain: str) -> bool:
    """Whether a heading-shaped line is the page's furniture rather than a title."""
    return "|" in plain or bool(_FURNITURE_RE.search(plain)) or bool(_DATE_ONLY_RE.match(plain))


def _looks_like_heading_line(text: str, *, pair: LanguagePair | None = None) -> bool:
    """Detect unmarked subheadings (short, no closing punctuation, no target-language text)."""
    resolved = pair or EN_ES_PAIR
    raw = text.lstrip()
    if not raw or _BLOCKQUOTE_RE.match(raw) or _LIST_ITEM_RE.match(raw):
        return False
    plain = _strip_ruby(_ITALIC_RE.sub(r"\1", _BOLD_RE.sub(r"\1", text))).strip()
    if not plain or len(plain) > 64 or plain[0] in _HEADING_REJECT_START:
        return False
    if resolved.base.count_units(plain) > 9 or len(resolved.target.word_re.findall(plain)) > 9:
        return False
    if plain[-1] in _HEADING_END_PUNCT:
        return False
    if len(plain) >= 2 and plain[-1] in _CLOSING_QUOTES and plain[-2] in _HEADING_END_PUNCT:
        return False
    return not _has_target_language(plain, pair=resolved) and not _is_page_furniture(plain)


def _slugify(text: str, fallback: str) -> str:
    return slugify_text(text, fallback, max_length=60)


def _normalise(text: str) -> str:
    return re.sub(r"[^\w]+", " ", unicodedata.normalize("NFKC", text).lower()).strip()


def _strip_byline_prefix(text: str, pair: LanguagePair | None = None) -> str | None:
    """Strip a recognized byline prefix (English or localized) and return the author text."""
    stripped = (text or "").strip()
    if not stripped:
        return None
    prefixes: list[str] = []
    if pair is not None and pair.base.byline_prefix:
        prefixes.append(pair.base.byline_prefix)
    for profile in list_profiles():
        if profile.byline_prefix:
            prefixes.append(profile.byline_prefix)
    prefixes.append("By ")
    seen: set[str] = set()
    low = stripped.lower()
    for raw_prefix in prefixes:
        key = raw_prefix.lower()
        if not key or key in seen:
            continue
        seen.add(key)
        if low.startswith(key):
            rest = stripped[len(raw_prefix) :].strip()
            if rest:
                return rest
        trimmed_prefix = raw_prefix.strip()
        if trimmed_prefix and trimmed_prefix[-1] in ":：" and low.startswith(trimmed_prefix.lower()):
            rest = stripped[len(trimmed_prefix) :].strip()
            if rest:
                return rest
    return None


def _drop_repeated_front_matter(
    blocks: list[Block],
    title: str | None,
    author: str | None,
    *,
    pair: LanguagePair | None = None,
) -> list[Block]:
    """Remove the title, byline, and date the body repeats from the front matter."""
    out = list(blocks)
    if out and out[0].kind == "h" and title and _normalise(out[0].plain) == _normalise(title):
        out.pop(0)
    if out and out[0].kind == "byline" and author:
        stripped = _strip_byline_prefix(out[0].plain, pair)
        byline = _normalise(stripped if stripped is not None else re.sub(r"^by\s+", "", out[0].plain, flags=re.I))
        norm_author = _normalise(author)
        if byline and (norm_author.startswith(byline) or byline.startswith(norm_author)):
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
    quote: list[str] = field(default_factory=list)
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


def _flush_quote(state: _ArticleParseState) -> None:
    if not state.quote:
        return
    raw = " ".join(state.quote).strip()
    state.quote = []
    if not raw:
        return
    spans = parse_spans(raw, pair=state.resolved_pair)
    if spans:
        state.body.append(Block(kind="quote", spans=spans))


def _flush_open_blocks(state: _ArticleParseState) -> None:
    _flush_paragraph(state)
    _flush_quote(state)


def resolve_front_matter_pair(raw_value: str, *, fallback_slug: str) -> LanguagePair:
    raw_pair = raw_value.strip().lower()
    registry = get_registry()
    if registry.has(raw_pair):
        return registry.get(raw_pair)
    log.warning("unrecognized language pair %r in %s; falling back to %s", raw_pair, fallback_slug, DEFAULT_PAIR_ID)
    return DEFAULT_PAIR


_SIMPLE_FRONT_FIELDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("url", "link"), "url"),
    (("preview", "summary"), "preview"),
    (("level", "cefr"), "level"),
    (("date",), "date"),
)


def _apply_front_matter_field(state: _ArticleParseState, key: str, value: str) -> bool:
    if key.startswith("article title") or key == "title":
        state.title = _strip_ruby(_BOLD_RE.sub(r"\1", value)).strip()
    elif key.startswith("author"):
        state.author = value
    elif "weave" in key or "grain" in key:
        state.weave = value.strip().lower()
    elif "register" in key:
        state.register = value.strip().lower() or None
    elif "language pair" in key or key == "languages":
        state.resolved_pair = resolve_front_matter_pair(value, fallback_slug=state.fallback_slug)
    else:
        for keywords, attr in _SIMPLE_FRONT_FIELDS:
            if any(token in key for token in keywords):
                setattr(state, attr, value)
                return True
        return False
    return True


def _handle_heading(state: _ArticleParseState, depth: int, text: str) -> None:
    _flush_open_blocks(state)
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
    spans = parse_spans(text.strip(), pair=state.resolved_pair)
    if spans:
        state.body.append(Block(kind="h", level=depth, spans=spans))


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
        matched = _apply_front_matter_field(state, key, _clean(field_match.group(2)).strip())
        if state.section == "front" or matched:
            state.section = "front"
            return True
        return False
    if state.section == "front" and not stripped:
        return True
    state.section = "body"
    return False


def _handle_bold_body_line(state: _ArticleParseState, inner: str) -> bool:
    """Classify a full-line ``**...**`` directive in the body; return True if consumed."""
    base_code = state.resolved_pair.base.code
    if _strip_byline_prefix(inner, state.resolved_pair) is not None:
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

    if not _has_target_language(_strip_ruby(inner), pair=state.resolved_pair) and not state.paragraph:
        _flush_paragraph(state)
        heading_text, heading_anns = _extract_annotations(_clean(inner).strip())
        state.body.append(
            Block(kind="h", level=3, spans=[Span(lang=base_code, text=heading_text, annotations=heading_anns)])
        )
        return True
    return False


def _handle_body_line(state: _ArticleParseState, stripped: str) -> None:
    if not stripped:
        _flush_open_blocks(state)
        return
    if _BLOCKQUOTE_RE.match(stripped):
        _flush_paragraph(state)
        inner = re.sub(r"^>+\s*", "", stripped).strip()
        if inner:
            state.quote.append(inner)
        return
    _flush_quote(state)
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
    if _looks_like_reference(stripped):
        _flush_paragraph(state)
        state.body.append(Block(kind="ref", spans=[Span(lang=base_code, text=_clean(stripped).strip())]))
        return
    if _LIST_ITEM_RE.match(stripped):
        _flush_paragraph(state)
        spans = parse_spans(stripped, pair=state.resolved_pair)
        if spans:
            state.body.append(Block(kind="p", spans=spans))
        return
    if not state.paragraph and _looks_like_heading_line(stripped, pair=state.resolved_pair):
        _flush_paragraph(state)
        heading_text, heading_anns = _extract_annotations(_clean(stripped).strip())
        state.body.append(
            Block(kind="h", level=3, spans=[Span(lang=base_code, text=heading_text, annotations=heading_anns)])
        )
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
        _flush_open_blocks(state)
        return
    if state.in_anchors:
        _handle_anchor_line(state, line, stripped)
        return
    if (state.section == "front" or not (state.body or state.paragraph or state.quote)) and _handle_front_matter_line(
        state, line, stripped
    ):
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
    return _parse_vocab_box(vocab_lines, pair=state.resolved_pair), _parse_grammar(grammar_lines)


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
    _flush_open_blocks(state)

    title = _resolve_title(state)
    if not state.body or title is None:
        return None
    vocab, grammar = _finalize_anchors(state)
    body = _drop_repeated_front_matter(state.body, title, state.author, pair=state.resolved_pair)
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

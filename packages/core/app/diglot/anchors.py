"""Post-reading vocabulary box and grammar breakdown parsers."""

from __future__ import annotations

import re
from collections.abc import Sequence

from ..languages import LanguagePair
from .inline import _BOLD_RE, _MALFORMED_RUBY_RE, _clean, _clean_gloss, _extract_annotations
from .models import GrammarNote, Span, VocabAnchor, _reading_from_span

_BULLET_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMBERED_RE = re.compile(r"^\s*(\d+)[.)]\s+(.*)$")
_HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")
_CJK_IDEOGRAPH_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")


def _uses_hanja_aid(base_text: str, aid_text: str, pair: LanguagePair | None) -> bool:
    if pair is not None:
        return any(aid.id == "hanja" for aid in pair.target.reading_aids)
    return bool(_HANGUL_RE.search(base_text) and _CJK_IDEOGRAPH_RE.search(aid_text))


def _strip_ruby(text: str) -> str:
    """Strip ``{base|aid}`` and malformed ruby tokens down to plain base text."""
    return _extract_annotations(text)[0]


def _clean_malformed_ruby(text: str) -> str:
    """Remove malformed ``{base|}`` and ``{|aid}`` tokens while keeping valid ``{base|aid}``."""
    return _MALFORMED_RUBY_RE.sub(lambda m: (m.group(1) or "").strip(), text)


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


def _parse_vocab_item(content: str, *, pair: LanguagePair | None = None) -> VocabAnchor | None:
    cleaned = _clean(content).strip()
    term_part, sep, gloss_part = cleaned.partition("(")
    term_plain, anns = _extract_annotations(_BOLD_RE.sub(r"\1", term_part.strip()))
    term = re.sub(r"\s+", " ", term_plain.strip()).strip(" ,;:/*")
    gloss = _clean_gloss(_clean_malformed_ruby(gloss_part.split(")", 1)[0])) if sep else None
    if not term:
        return None
    reading: str | None = None
    hanja: str | None = None
    if anns:
        raw_aid = _reading_from_span(Span(lang="", text=term_plain, annotations=anns))
        aid_val = re.sub(r"\s+", " ", raw_aid).strip(" ,;:/*") if raw_aid else None
        if aid_val and aid_val != term:
            if _uses_hanja_aid(term, aid_val, pair):
                hanja = aid_val
            else:
                reading = aid_val
    return VocabAnchor(term=term, gloss=gloss or None, reading=reading, hanja=hanja)


def _parse_vocab_box(lines: Sequence[str], *, pair: LanguagePair | None = None) -> list[VocabAnchor]:
    anchors: list[VocabAnchor] = []
    current: VocabAnchor | None = None
    for line in lines:
        if not line.strip():
            continue
        item = _item_body(line)
        if item is not None:
            is_numbered, content = item
            if current is not None and (is_numbered or _looks_like_example(content)):
                example = _clean_malformed_ruby(_clean(content)).strip()
                if example:
                    current.examples.append(example)
                continue
            anchor = _parse_vocab_item(content, pair=pair)
            if anchor is not None:
                current = anchor
                anchors.append(current)
            continue

        if current is not None:
            extra = _clean_malformed_ruby(_clean(line.strip()))
            if not current.gloss and "(" in extra:
                current.gloss = extra.split("(", 1)[1].rstrip(")").strip()
            elif current.examples:
                current.examples[-1] += " " + extra
            else:
                current.examples.append(extra)
    return anchors


def _start_grammar_note(content: str) -> GrammarNote:
    title = _clean_malformed_ruby(_clean(content)).strip()
    bold = _BOLD_RE.match(title)
    if bold:
        note = GrammarNote(title=bold.group(1).rstrip(":").strip())
        rest = title[bold.end() :].strip()
        if rest:
            note.explanation = rest
        return note
    return GrammarNote(title=title.rstrip(":").strip())


def _append_grammar_bullet(current: GrammarNote, content: str) -> None:
    cleaned = _clean_malformed_ruby(_clean(content)).strip()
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
            current.explanation = f"{current.explanation or ''} {_clean_malformed_ruby(_clean(line.strip()))}".strip()
    return notes

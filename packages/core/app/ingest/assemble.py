"""Lesson slug generation, corpus Markdown assembly, and atomic disk persistence."""

from __future__ import annotations

import hashlib
import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

from ..languages import DEFAULT_PAIR, LanguagePair, slugify_text
from ..levels import Level, Weave, resolve_weave
from .models import _focus_target


def slugify(title: str, url: str) -> str:
    stem = slugify_text(title, fallback="imported", max_length=48)
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:6]
    return f"{stem}-{digest}"


def assemble_markdown(
    *,
    title: str,
    byline: str | None,
    url: str,
    preview: str,
    items: list[tuple[str, str]],
    vocab: list[dict],
    grammar: list[dict],
    focus: list[dict],
    level: str | None,
    weave: Weave | str | None = None,
    target: float | None = None,
    requested_level: Level | None = None,
    source_note: str | None = None,
    pair: LanguagePair | None = None,
) -> str:
    """Write the lesson out in the corpus's own Markdown dialect."""
    resolved = pair or DEFAULT_PAIR
    lines: list[str] = [
        "### Article Identification & Preview",
        "",
        f"- **Article Title:** {title}",
    ]
    if byline:
        lines.append(f"- **Author:** {byline}")
    lines += [
        f"- **Direct URL:** {url}" if url else f"- **Source:** {source_note or 'pasted text'}",
        f"- **Preview:** {preview}",
        f"- **Imported:** {datetime.now(UTC).date().isoformat()}",
        f"- **Language Pair:** {resolved.id}",
    ]
    if level:
        lines.append(f"- **Level:** {level}")
    if target is not None:
        asked = requested_level.name if requested_level and requested_level.code != "auto" else "auto level"
        lines.append(f"- **{resolved.target.name}:** about {round(target * 100)}% ({asked})")
        lines.append(f"- **Weave:** {resolve_weave(weave).name}")
    lines += ["", f"# {title}", ""]
    if byline:
        lines += [f"**{resolved.base.byline_prefix}{byline}**", ""]

    for kind, text in items:
        lines += [f"### {text}" if kind == "h" else text, ""]
    lines += ["---", "", "### POST-READING ANCHORS", "", "**Recycled Vocabulary Box**", ""]

    by_term = {_focus_target(item).lower(): item for item in focus if _focus_target(item)}
    for entry in vocab:
        term = str(entry.get("term", "")).strip()
        gloss = str(entry.get("gloss", "")).strip()
        lines.append(f"- **{term}** (*{gloss}*)")
        matched = by_term.get(term.lower())
        head = _focus_target(matched) if matched else term.split("/")[0].strip().lower()
        for index, example in enumerate(entry.get("examples") or [], start=1):
            lines.append(f"{index}. {example}")
        if not entry.get("examples"):
            lines.append(f"1. {resolved.base.fallback_vocab_example.format(term=head)}")
    lines += ["", "---", "", "**Grammar Breakdown**", ""]
    for index, note in enumerate(grammar, start=1):
        lines.append(f"{index}. **{str(note.get('title', '')).rstrip(':')}:**")
        if note.get("example"):
            lines.append(f"- *Example:* \"{note['example']}\"")
        if note.get("explanation"):
            lines.append(f"- *Explanation:* {note['explanation']}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def write_lesson_atomic(library_dir: Path, base_slug: str, markdown: str) -> tuple[str, Path]:
    """Persist ``markdown`` under ``library_dir`` without overwriting existing lessons."""
    library_dir.mkdir(parents=True, exist_ok=True)
    path = library_dir / f"{base_slug}.md"
    counter = 2
    while path.exists():
        path = library_dir / f"{base_slug}-{counter}.md"
        counter += 1
    slug = path.stem
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(markdown, encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return slug, path

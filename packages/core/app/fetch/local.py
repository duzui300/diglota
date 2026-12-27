"""Local EPUB, TXT, and Markdown document extraction with zip-bomb and traversal guards."""

from __future__ import annotations

import io
import posixpath
import re
import textwrap
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as SafeET

from ..languages import LanguagePair
from .blocks import normalize_blocks
from .dom import _clean_text, _count_source_units, _Node, _TreeBuilder, _walk_blocks
from .http import FetchError

MAX_LOCAL_FILE_BYTES = 10 * 1024 * 1024
MAX_EPUB_UNCOMPRESSED_BYTES = 20 * 1024 * 1024
MAX_EPUB_CHAPTERS = 200
MAX_CHAPTER_CHARS = 450_000
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:")

_DIGLOT_MARKER_RE = re.compile(
    r"(?:diglot/1|###\s+Article\s+(?:Identification|Confirmation|Info|Preview)|^##\s+Read\b)",
    re.I | re.M,
)


def _decode_text_bytes(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", "replace")
    if raw.startswith(b"\xff\xfe\x00\x00"):
        return raw[4:].decode("utf-32-le", "replace")
    if raw.startswith(b"\x00\x00\xfe\xff"):
        return raw[4:].decode("utf-32-be", "replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _title_from_filename(filename: str) -> str:
    stem = Path(filename or "document").stem
    cleaned = re.sub(r"[_\-]+", " ", stem).strip()
    return cleaned or "Untitled"


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _safe_zip_path(name: str) -> str:
    raw = (name or "").replace("\\", "/")
    if not raw or raw.startswith("/") or raw.startswith("~") or _WIN_DRIVE_RE.match(raw):
        raise FetchError("EPUB contains an unsafe path", code="invalid_file")
    clean = posixpath.normpath(raw)
    if (
        clean in ("", ".", "..")
        or clean.startswith("../")
        or clean.startswith("/")
        or _WIN_DRIVE_RE.match(clean)
    ):
        raise FetchError("EPUB contains a path traversal entry", code="invalid_file")
    return clean


def _read_zip_member_bounded(
    zf: zipfile.ZipFile, member_name: str, remaining_budget: int
) -> bytes:
    if remaining_budget <= 0:
        raise FetchError("EPUB exceeds the 20 MiB uncompressed size limit", code="too_large")
    try:
        info = zf.getinfo(member_name)
    except KeyError as exc:
        raise FetchError(f"EPUB is missing expected entry: {member_name}", code="invalid_file") from exc
    if info.file_size > remaining_budget:
        raise FetchError("EPUB exceeds the 20 MiB uncompressed size limit", code="too_large")
    chunks: list[bytes] = []
    total = 0
    with zf.open(info, "r") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > remaining_budget:
                raise FetchError("EPUB exceeds the 20 MiB uncompressed size limit", code="too_large")
            chunks.append(chunk)
    return b"".join(chunks)


def _parse_epub_xhtml(xhtml_text: str) -> _TreeBuilder:
    builder = _TreeBuilder()
    try:
        builder.feed(xhtml_text)
        builder.close()
    except Exception as exc:
        raise FetchError(f"could not parse EPUB chapter markup: {exc}", code="parse_error") from None
    return builder


def _find_epub_heading_title(body: _Node, title_text: str | None) -> str | None:
    for htag in ("h1", "h2", "h3"):
        found = next(iter(body.find_all({htag})), None)
        if found is not None:
            candidate = _clean_text(found.all_text())
            if candidate and len(candidate) <= 180:
                return candidate
    if title_text:
        candidate = _clean_text(title_text)
        if candidate and len(candidate) <= 180:
            return candidate
    return None


def _extract_epub_xhtml(
    xhtml_text: str, *, pair: LanguagePair | None = None
) -> tuple[str | None, str, int]:
    builder = _parse_epub_xhtml(xhtml_text)
    root = builder.root
    body = next(iter(root.find_all({"body"})), root)
    heading_title = _find_epub_heading_title(body, builder.title_text)

    raw_blocks = [
        {
            "kind": "h" if node.tag in {"h1", "h2", "h3", "h4"} else "p",
            "text": node.all_text(),
        }
        for node in _walk_blocks(body, inside_main=True)
    ]
    normalized = normalize_blocks(
        raw_blocks,
        title=heading_title,
        byline=None,
        min_words=0,
        pair=pair,
        drop_citations=False,
        dedupe=True,
    )
    parts = [
        f"## {block['text']}" if block["kind"] == "h" else block["text"]
        for block in normalized["blocks"]
    ]
    if not parts:
        fallback = _clean_text(body.all_text())
        if fallback:
            parts.append(fallback)

    joined = "\n\n".join(parts)
    words = _count_source_units(joined, pair=pair)
    return heading_title, joined, words


def _validate_epub_archive(zf: zipfile.ZipFile) -> dict[str, str]:
    """Validate all ZIP paths and declared uncompressed sizes, returning a normalized member map."""
    total_declared = 0
    member_lookup: dict[str, str] = {}
    for info in zf.infolist():
        clean_name = _safe_zip_path(info.filename)
        total_declared += max(0, int(info.file_size))
        if total_declared > MAX_EPUB_UNCOMPRESSED_BYTES:
            raise FetchError("EPUB exceeds the 20 MiB uncompressed size limit", code="too_large")
        member_lookup[clean_name] = info.filename
        member_lookup[clean_name.lower()] = info.filename
    return member_lookup


def _locate_opf_path(read_entry: Callable[[str], bytes]) -> str:
    container_xml = read_entry("META-INF/container.xml")
    try:
        container_root = SafeET.fromstring(container_xml)
    except (ET.ParseError, DefusedXmlException):
        raise FetchError("EPUB META-INF/container.xml is malformed", code="invalid_file") from None

    for elem in container_root.iter():
        if _local_tag(elem.tag) == "rootfile":
            opf_path = (elem.attrib.get("full-path") or "").strip()
            if opf_path:
                return _safe_zip_path(urllib.parse.unquote(opf_path))
    raise FetchError("EPUB container.xml does not specify a package OPF file", code="invalid_file")


def _parse_opf_xml(opf_xml: bytes) -> ET.Element:
    try:
        root: ET.Element = SafeET.fromstring(opf_xml)
        return root
    except (ET.ParseError, DefusedXmlException):
        raise FetchError("EPUB package OPF XML is malformed", code="invalid_file") from None


def _parse_opf_manifest_item(elem: ET.Element, opf_dir: str) -> tuple[str, tuple[str, str]] | None:
    item_id = (elem.attrib.get("id") or "").strip()
    href = urllib.parse.unquote((elem.attrib.get("href") or "").strip())
    if not item_id or not href:
        return None
    media_type = (elem.attrib.get("media-type") or "").strip().lower()
    joined = posixpath.join(opf_dir, href) if opf_dir else href
    return item_id, (_safe_zip_path(joined), media_type)


def _parse_epub_opf(
    read_entry: Callable[[str], bytes],
    filename: str,
) -> tuple[str, dict[str, tuple[str, str]], list[str]]:
    """Read META-INF/container.xml and the package OPF to extract title, manifest, and spine."""
    opf_path = _locate_opf_path(read_entry)
    opf_dir = posixpath.dirname(opf_path)
    opf_root = _parse_opf_xml(read_entry(opf_path))

    book_title = ""
    manifest: dict[str, tuple[str, str]] = {}
    spine_ids: list[str] = []

    for elem in opf_root.iter():
        tag = _local_tag(elem.tag)
        if tag == "title" and not book_title and (elem.text or "").strip():
            book_title = _clean_text(elem.text or "")
        elif tag == "item":
            parsed_item = _parse_opf_manifest_item(elem, opf_dir)
            if parsed_item is not None:
                manifest[parsed_item[0]] = parsed_item[1]
        elif tag == "itemref":
            idref = (elem.attrib.get("idref") or "").strip()
            if idref:
                spine_ids.append(idref)

    return book_title or _title_from_filename(filename), manifest, spine_ids


def _is_html_manifest_entry(href: str, media_type: str) -> bool:
    return "html" in media_type or href.lower().endswith((".xhtml", ".html", ".htm"))


def _read_epub_chapter_bytes(read_entry: Callable[[str], bytes], href: str) -> bytes | None:
    try:
        return read_entry(href)
    except FetchError as exc:
        msg = str(exc).lower()
        if "size limit" in msg or "traversal" in msg or "unsafe" in msg:
            raise
        return None


def _find_split_point(text: str, max_chars: int) -> int:
    floor = max_chars // 2
    best = -1
    for marker in (". ", "! ", "? ", "。", "！", "？"):
        pos = text.rfind(marker, floor, max_chars)
        if pos != -1:
            best = max(best, pos + len(marker))
    if best > floor:
        return best
    for ws in (" ", "\t"):
        pos = text.rfind(ws, floor, max_chars)
        if pos != -1:
            best = max(best, pos + 1)
    return best if best > floor else max_chars


def _split_oversized_segment(segment: str, max_chars: int) -> list[str]:
    parts: list[str] = []
    remaining = segment.strip()
    while len(remaining) > max_chars:
        cut = _find_split_point(remaining, max_chars)
        head = remaining[:cut].strip()
        if head:
            parts.append(head)
        remaining = remaining[cut:].lstrip()
    if remaining:
        parts.append(remaining)
    return parts


def _pack_units(units: list[str], sep: str, max_chars: int) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    sep_len = len(sep)
    for raw_unit in units:
        unit = raw_unit.strip()
        if not unit:
            continue
        added = len(unit) if not current else current_len + sep_len + len(unit)
        if current and added > max_chars:
            chunks.append(sep.join(current))
            current = [unit]
            current_len = len(unit)
        else:
            current.append(unit)
            current_len = added
    if current:
        chunks.append(sep.join(current))
    return chunks


def _split_oversized_paragraph(paragraph: str, max_chars: int) -> list[str]:
    if len(paragraph) <= max_chars:
        return [paragraph]
    if "\n" not in paragraph:
        return _split_oversized_segment(paragraph, max_chars)
    line_units: list[str] = []
    for line in paragraph.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        if len(stripped) > max_chars:
            line_units.extend(_split_oversized_segment(stripped, max_chars))
        else:
            line_units.append(stripped)
    return _pack_units(line_units, "\n", max_chars)


def _split_chapter_text(text: str, max_chars: int = MAX_CHAPTER_CHARS) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    units: list[str] = []
    for para in paragraphs:
        units.extend(_split_oversized_paragraph(para, max_chars))
    return _pack_units(units, "\n\n", max_chars)


def _build_epub_chapter_record(
    index: int, ch_heading: str | None, ch_text: str, words: int
) -> dict[str, Any]:
    preview = textwrap.shorten(
        " ".join(ch_text.replace("## ", "").split()), width=180, placeholder=" ..."
    )
    return {
        "index": index,
        "title": ch_heading or f"Chapter {index + 1}",
        "words": words,
        "preview": preview,
        "text": ch_text,
    }


def _build_epub_chapter_records(
    start_index: int,
    ch_heading: str | None,
    ch_text: str,
    words: int,
    *,
    pair: LanguagePair | None,
    max_records: int,
) -> list[dict[str, Any]]:
    if len(ch_text) <= MAX_CHAPTER_CHARS:
        return [_build_epub_chapter_record(start_index, ch_heading, ch_text, words)]
    parts = _split_chapter_text(ch_text, MAX_CHAPTER_CHARS)[:max_records]
    base_title = ch_heading or f"Chapter {start_index + 1}"
    return [
        _build_epub_chapter_record(
            start_index + offset,
            f"{base_title} (Part {offset + 1})",
            part_text,
            _count_source_units(part_text, pair=pair),
        )
        for offset, part_text in enumerate(parts)
    ]


def _extract_epub_chapters(
    read_entry: Callable[[str], bytes],
    manifest: dict[str, tuple[str, str]],
    spine_ids: list[str],
    *,
    pair: LanguagePair | None,
) -> list[dict[str, Any]]:
    """Extract readable XHTML chapters from the EPUB spine in order."""
    chapters: list[dict[str, Any]] = []
    fallback_chapters: list[dict[str, Any]] = []

    for idref in spine_ids:
        remaining = MAX_EPUB_CHAPTERS - len(chapters)
        if remaining <= 0:
            break
        entry = manifest.get(idref)
        if not entry or not _is_html_manifest_entry(entry[0], entry[1]):
            continue
        chapter_bytes = _read_epub_chapter_bytes(read_entry, entry[0])
        if chapter_bytes is None:
            continue
        ch_heading, ch_text, words = _extract_epub_xhtml(_decode_text_bytes(chapter_bytes), pair=pair)
        if words == 0:
            continue
        records = _build_epub_chapter_records(
            len(chapters), ch_heading, ch_text, words, pair=pair, max_records=remaining
        )
        if words >= 20:
            chapters.extend(records)
        else:
            fallback_chapters.extend(records)

    if not chapters and fallback_chapters:
        chapters = [
            {**item, "index": idx}
            for idx, item in enumerate(fallback_chapters[:MAX_EPUB_CHAPTERS])
        ]
    if not chapters:
        raise FetchError("no readable chapters found in this EPUB", code="too_short")
    return chapters


def _extract_epub(
    filename: str, raw: bytes, *, pair: LanguagePair | None = None
) -> dict[str, Any]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise FetchError("this file is not a valid EPUB archive", code="invalid_file") from None

    with zf:
        member_lookup = _validate_epub_archive(zf)
        budget = MAX_EPUB_UNCOMPRESSED_BYTES

        def read_entry(path: str) -> bytes:
            nonlocal budget
            clean = _safe_zip_path(path)
            actual = member_lookup.get(clean) or member_lookup.get(clean.lower())
            if actual is None:
                raise FetchError(f"EPUB is missing {clean}", code="invalid_file")
            data = _read_zip_member_bounded(zf, actual, budget)
            budget -= len(data)
            return data

        book_title, manifest, spine_ids = _parse_epub_opf(read_entry, filename)
        chapters = _extract_epub_chapters(read_entry, manifest, spine_ids, pair=pair)

    return {
        "title": book_title,
        "kind": "epub",
        "is_diglot": False,
        "chapters": chapters,
    }


def _find_markdown_title(text: str) -> str | None:
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        heading = re.match(r"^#\s+(.*?)\s*#*$", stripped)
        if heading:
            return _clean_text(heading.group(1))
        art_title = re.match(r"^[-*]\s*\*\*Article Title:?\*\*:?\s*(.+)$", stripped, re.I)
        if art_title:
            return _clean_text(art_title.group(1))
    return None


def _extract_plain_text_document(
    filename: str, raw: bytes, ext: str, *, pair: LanguagePair | None
) -> dict[str, Any]:
    text = _decode_text_bytes(raw).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise FetchError("the file contains no readable text", code="too_short")
    title = _find_markdown_title(text) or _title_from_filename(filename)
    is_diglot = ext in (".md", ".markdown") and bool(_DIGLOT_MARKER_RE.search(text))
    parts = [text] if is_diglot else _split_chapter_text(text, MAX_CHAPTER_CHARS)[:MAX_EPUB_CHAPTERS]
    chapters = [
        {
            "index": idx,
            "title": title if len(parts) == 1 else f"Part {idx + 1}",
            "words": _count_source_units(part, pair=pair),
            "preview": textwrap.shorten(" ".join(part.split()), width=180, placeholder=" ..."),
            "text": part,
        }
        for idx, part in enumerate(parts)
    ]
    return {
        "title": title,
        "kind": "md" if ext in (".md", ".markdown") else "txt",
        "is_diglot": is_diglot,
        "chapters": chapters,
    }


def extract_local_document(
    filename: str, raw: bytes, *, pair: LanguagePair | None = None
) -> dict[str, Any]:
    """Extract readable text and chapters from a local ``.epub``, ``.txt``, or ``.md`` file."""
    if not raw:
        raise FetchError("the uploaded file is empty", code="invalid_file")
    if len(raw) > MAX_LOCAL_FILE_BYTES:
        raise FetchError(
            f"file is too large ({len(raw) // (1024 * 1024)} MiB; limit is {MAX_LOCAL_FILE_BYTES // (1024 * 1024)} MiB)",
            code="too_large",
        )

    ext = Path(filename or "").suffix.lower()
    if ext == ".epub":
        return _extract_epub(filename, raw, pair=pair)
    if ext in (".txt", ".md", ".markdown"):
        return _extract_plain_text_document(filename, raw, ext, pair=pair)

    raise FetchError("unsupported file type; choose a .epub, .txt, or .md file", code="unsupported_type")

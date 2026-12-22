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

from ..languages import LanguagePair
from .dom import _clean_text, _count_source_units, _TreeBuilder, _walk_blocks
from .http import FetchError

MAX_LOCAL_FILE_BYTES = 10 * 1024 * 1024
MAX_EPUB_UNCOMPRESSED_BYTES = 20 * 1024 * 1024
MAX_EPUB_CHAPTERS = 200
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


def _extract_epub_xhtml(
    xhtml_text: str, *, pair: LanguagePair | None = None
) -> tuple[str | None, str, int]:
    builder = _TreeBuilder()
    try:
        builder.feed(xhtml_text)
        builder.close()
    except Exception as exc:
        raise FetchError(f"could not parse EPUB chapter markup: {exc}", code="parse_error") from None

    root = builder.root
    body = next(iter(root.find_all({"body"})), root)

    heading_title: str | None = None
    for htag in ("h1", "h2", "h3"):
        found = next(iter(body.find_all({htag})), None)
        if found is not None:
            candidate = _clean_text(found.all_text())
            if candidate and len(candidate) <= 180:
                heading_title = candidate
                break
    if not heading_title and builder.title_text:
        candidate = _clean_text(builder.title_text)
        if candidate and len(candidate) <= 180:
            heading_title = candidate

    parts: list[str] = []
    seen: set[str] = set()
    for node in _walk_blocks(body, inside_main=True):
        text = _clean_text(node.all_text())
        if not text or text in seen:
            continue
        seen.add(text)
        if node.tag in {"h1", "h2", "h3", "h4"} and len(text) <= 140:
            if heading_title and text == heading_title and not parts:
                continue
            parts.append(f"## {text}")
        else:
            parts.append(text)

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
        container_root = ET.fromstring(container_xml)
    except ET.ParseError:
        raise FetchError("EPUB META-INF/container.xml is malformed", code="invalid_file") from None

    for elem in container_root.iter():
        if _local_tag(elem.tag) == "rootfile":
            opf_path = (elem.attrib.get("full-path") or "").strip()
            if opf_path:
                return _safe_zip_path(urllib.parse.unquote(opf_path))
    raise FetchError("EPUB container.xml does not specify a package OPF file", code="invalid_file")


def _parse_epub_opf(
    read_entry: Callable[[str], bytes],
    filename: str,
) -> tuple[str, dict[str, tuple[str, str]], list[str]]:
    """Read META-INF/container.xml and the package OPF to extract title, manifest, and spine."""
    opf_path = _locate_opf_path(read_entry)
    opf_dir = posixpath.dirname(opf_path)

    opf_xml = read_entry(opf_path)
    try:
        opf_root = ET.fromstring(opf_xml)
    except ET.ParseError:
        raise FetchError("EPUB package OPF XML is malformed", code="invalid_file") from None

    book_title = ""
    manifest: dict[str, tuple[str, str]] = {}
    spine_ids: list[str] = []

    for elem in opf_root.iter():
        tag = _local_tag(elem.tag)
        if tag == "title" and not book_title and (elem.text or "").strip():
            book_title = _clean_text(elem.text or "")
        elif tag == "item":
            item_id = (elem.attrib.get("id") or "").strip()
            href = urllib.parse.unquote((elem.attrib.get("href") or "").strip())
            media_type = (elem.attrib.get("media-type") or "").strip().lower()
            if item_id and href:
                joined = posixpath.join(opf_dir, href) if opf_dir else href
                manifest[item_id] = (_safe_zip_path(joined), media_type)
        elif tag == "itemref":
            idref = (elem.attrib.get("idref") or "").strip()
            if idref:
                spine_ids.append(idref)

    return book_title or _title_from_filename(filename), manifest, spine_ids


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
        if len(chapters) >= MAX_EPUB_CHAPTERS:
            break
        entry = manifest.get(idref)
        if not entry:
            continue
        href, media_type = entry
        is_html = "html" in media_type or href.lower().endswith((".xhtml", ".html", ".htm"))
        if not is_html:
            continue
        try:
            chapter_bytes = read_entry(href)
        except FetchError as exc:
            if "size limit" in str(exc).lower() or "traversal" in str(exc).lower() or "unsafe" in str(exc).lower():
                raise
            continue
        xhtml = _decode_text_bytes(chapter_bytes)
        ch_heading, ch_text, words = _extract_epub_xhtml(xhtml, pair=pair)
        if words == 0:
            continue
        ch_title = ch_heading or f"Chapter {len(chapters) + 1}"
        preview = textwrap.shorten(
            " ".join(ch_text.replace("## ", "").split()), width=180, placeholder=" ..."
        )
        record = {
            "index": len(chapters),
            "title": ch_title,
            "words": words,
            "preview": preview,
            "text": ch_text,
        }
        if words >= 20:
            chapters.append(record)
        else:
            fallback_chapters.append(record)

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
        text = _decode_text_bytes(raw).replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            raise FetchError("the file contains no readable text", code="too_short")
        title: str | None = None
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            heading = re.match(r"^#\s+(.*?)\s*#*$", stripped)
            if heading:
                title = _clean_text(heading.group(1))
                break
            art_title = re.match(r"^[-*]\s*\*\*Article Title:?\*\*:?\s*(.+)$", stripped, re.I)
            if art_title:
                title = _clean_text(art_title.group(1))
                break
        title = title or _title_from_filename(filename)
        words = _count_source_units(text, pair=pair)
        preview = textwrap.shorten(" ".join(text.split()), width=180, placeholder=" ...")
        is_diglot = ext in (".md", ".markdown") and bool(_DIGLOT_MARKER_RE.search(text))
        return {
            "title": title,
            "kind": "md" if ext in (".md", ".markdown") else "txt",
            "is_diglot": is_diglot,
            "chapters": [
                {
                    "index": 0,
                    "title": title,
                    "words": words,
                    "preview": preview,
                    "text": text,
                }
            ],
        }

    raise FetchError("unsupported file type; choose a .epub, .txt, or .md file", code="unsupported_type")

"""Tests for splitting oversized local .txt, .md, and .epub chapters under the API cap."""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.schemas.imports import ImportBody
from app.fetch import local
from app.fetch.local import MAX_CHAPTER_CHARS, MAX_EPUB_CHAPTERS, extract_local_document


def _build_epub(chapters: list[tuple[str, str]], *, book_title: str = "Big Book") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>""",
        )
        manifest_items: list[str] = []
        spine_refs: list[str] = []
        for idx, (ch_title, body_html) in enumerate(chapters, start=1):
            item_id = f"ch{idx}"
            href = f"chapter{idx}.xhtml"
            manifest_items.append(
                f'<item id="{item_id}" href="{href}" media-type="application/xhtml+xml"/>'
            )
            spine_refs.append(f'<itemref idref="{item_id}"/>')
            zf.writestr(
                f"OEBPS/{href}",
                f"""<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <head><title>{ch_title}</title></head>
  <body>
    <h1>{ch_title}</h1>
    {body_html}
  </body>
</html>""",
            )
        zf.writestr(
            "OEBPS/content.opf",
            f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>{book_title}</dc:title>
  </metadata>
  <manifest>{"".join(manifest_items)}</manifest>
  <spine>{"".join(spine_refs)}</spine>
</package>""",
        )
    return buf.getvalue()


def test_normal_plain_text_and_epub_stay_single_chapter() -> None:
    txt_raw = b"Short Story\n\n" + (b"Reading builds vocabulary every day. " * 20)
    txt_doc = extract_local_document("short_story.txt", txt_raw)
    assert len(txt_doc["chapters"]) == 1
    assert txt_doc["chapters"][0]["title"] == "short story"

    epub_bytes = _build_epub(
        [("Opening", "<p>" + ("Morning light crept across the quiet valley. " * 10) + "</p>")],
        book_title="Small Book",
    )
    epub_doc = extract_local_document("small.epub", epub_bytes)
    assert len(epub_doc["chapters"]) == 1
    assert epub_doc["chapters"][0]["title"] == "Opening"


def test_oversized_txt_splits_into_numbered_parts_passing_import_body() -> None:
    para = (
        "Extensive reading across many chapters builds natural vocabulary and grammar intuition "
        "without constant dictionary lookups. "
    ) * 8  # ~1,000 chars
    text = "\n\n".join(f"Paragraph {i}. {para}" for i in range(600))
    assert len(text) > 500_000

    doc = extract_local_document("long_novel.txt", text.encode("utf-8"))
    assert doc["kind"] == "txt"
    assert doc["is_diglot"] is False
    chapters = doc["chapters"]
    assert len(chapters) >= 2
    for idx, ch in enumerate(chapters):
        assert ch["index"] == idx
        assert ch["title"] == f"Part {idx + 1}"
        assert 0 < len(ch["text"]) <= MAX_CHAPTER_CHARS
        assert ch["words"] > 0
        validated = ImportBody(text=ch["text"], title_hint=f"{doc['title']}: {ch['title']}")
        assert validated.text == ch["text"]


def test_oversized_markdown_splits_into_bounded_parts() -> None:
    para = "Learning through stories keeps motivation high over months of practice. " * 12
    body = "# Long Essay\n\n" + "\n\n".join(f"Section {i}. {para}" for i in range(700))
    assert len(body) > 500_000

    doc = extract_local_document("long-essay.md", body.encode("utf-8"))
    assert doc["kind"] == "md"
    assert doc["is_diglot"] is False
    assert doc["title"] == "Long Essay"
    assert len(doc["chapters"]) >= 2
    for idx, ch in enumerate(doc["chapters"]):
        assert ch["title"] == f"Part {idx + 1}"
        assert len(ch["text"]) <= MAX_CHAPTER_CHARS
        ImportBody(text=ch["text"], title_hint=f"{doc['title']}: {ch['title']}")


def test_oversized_epub_spine_item_splits_into_numbered_parts() -> None:
    sentence = "The ship sailed steadily past rocky islands and fog-covered lighthouses. " * 12
    big_body = "".join(f"<p>Log entry {i}: {sentence}</p>" for i in range(650))
    epub_bytes = _build_epub(
        [("The Long Voyage", big_body), ("Epilogue", "<p>" + ("Quiet harbor at dawn. " * 10) + "</p>")],
        book_title="Sea Tales",
    )

    doc = extract_local_document("sea-tales.epub", epub_bytes)
    assert doc["kind"] == "epub"
    chapters = doc["chapters"]
    assert len(chapters) >= 3
    assert chapters[0]["title"] == "The Long Voyage (Part 1)"
    assert chapters[1]["title"] == "The Long Voyage (Part 2)"
    assert chapters[-1]["title"] == "Epilogue"
    for idx, ch in enumerate(chapters):
        assert ch["index"] == idx
        assert len(ch["text"]) <= MAX_CHAPTER_CHARS
        ImportBody(text=ch["text"], title_hint=f"{doc['title']}: {ch['title']}")


def test_single_huge_paragraph_falls_back_to_line_sentence_and_char_boundaries() -> None:
    # 1) Single-newline separated lines (no blank lines)
    lines_text = "\n".join(f"Line {i}: Reading daily builds fluency steadily." for i in range(13_000))
    assert len(lines_text) > 500_000
    line_parts = local._split_chapter_text(lines_text, MAX_CHAPTER_CHARS)
    assert len(line_parts) >= 2
    assert all(0 < len(p) <= MAX_CHAPTER_CHARS for p in line_parts)

    # 2) Single giant paragraph with sentences, no newlines
    sentence_text = ("This sentence ends cleanly with punctuation. " * 12_000).strip()
    assert len(sentence_text) > 500_000
    sent_parts = local._split_chapter_text(sentence_text, MAX_CHAPTER_CHARS)
    assert len(sent_parts) >= 2
    assert all(0 < len(p) <= MAX_CHAPTER_CHARS for p in sent_parts)
    assert sent_parts[0].endswith(".")

    # 3) Continuous string with no whitespace or punctuation at all
    solid_text = "x" * 520_000
    solid_parts = local._split_chapter_text(solid_text, MAX_CHAPTER_CHARS)
    assert len(solid_parts) == 2
    assert all(0 < len(p) <= MAX_CHAPTER_CHARS for p in solid_parts)
    assert sum(len(p) for p in solid_parts) == len(solid_text)


def test_is_diglot_markdown_preserves_single_chapter_passthrough() -> None:
    diglot_md = (
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Massive Shared Lesson\n\n"
        "# Massive Shared Lesson\n\n"
        + ("Every reader notices **el idioma** (*the language*) in context. " * 8_500)
    )
    assert len(diglot_md) > 500_000
    doc = extract_local_document("massive-lesson.md", diglot_md.encode("utf-8"))
    assert doc["is_diglot"] is True
    assert len(doc["chapters"]) == 1
    assert doc["chapters"][0]["text"] == diglot_md.strip()


def test_split_parts_respect_max_epub_chapters_cap(monkeypatch) -> None:
    monkeypatch.setattr(local, "MAX_CHAPTER_CHARS", 100)
    monkeypatch.setattr(local, "MAX_EPUB_CHAPTERS", 5)
    text = "\n\n".join(f"Paragraph {i} with enough words to exceed the test cap easily." for i in range(30))
    doc = extract_local_document("many_parts.txt", text.encode("utf-8"))
    assert len(doc["chapters"]) == 5
    assert [ch["title"] for ch in doc["chapters"]] == [f"Part {i}" for i in range(1, 6)]
    assert all(len(ch["text"]) <= 100 for ch in doc["chapters"])
    assert MAX_EPUB_CHAPTERS == 200

"""Tests for local file (.epub/.txt/.md) import, deck-aware weaving, and settings probe."""

from __future__ import annotations

import base64
import io
import sys
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import fetch, ingest, levels
from app.api import create_app
from app.config import Settings
from app.llm import LLMClient, LLMError, LLMResult
from app.runtime import App

SAMPLE_LESSON = """### Article Identification & Preview

- **Article Title:** How Memory Builds Language
- **Author:** Elena Morales
- **Direct URL:** https://example.com/memory-language
- **Preview:** Reading in two languages strengthens recall.

# How Memory Builds Language

**By Elena Morales**

Every reader notices that **el idioma** (*the language*) becomes clearer when phrases repeat
naturally. La memoria guarda cada palabra nueva sin esfuerzo cuando el contexto ayuda.

With enough chapters, **la cuestión** (*the question*) stops being translation and turns into
comprehension. **Sin embargo** (*however*), many learners still doubt their own progress until
they notice **al volverse** (*upon becoming*) comfortable with whole paragraphs.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **el idioma** (*the language*)
1. El idioma cambia con el uso.

- **la cuestión** (*the question*)
1. La cuestión principal es la práctica.

- **sin embargo** (*however*)
1. Sin embargo, el hábito importa más que la velocidad.

**Grammar Breakdown**

1. **Present Tense:**
- *Example:* "La memoria guarda cada palabra."
- *Explanation:* Regular -ar verbs use -a for third-person singular.
"""


@pytest.fixture()
def offline_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for var in (
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "LOOKUP_LLM_BASE_URL",
        "LOOKUP_LLM_API_KEY",
        "LOOKUP_LLM_MODEL",
        "WEAVE_LLM_BASE_URL",
        "WEAVE_LLM_API_KEY",
        "WEAVE_LLM_MODEL",
        "DIGLOT_PROXY",
    ):
        monkeypatch.delenv(var, raising=False)

    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)
    (corpus_dir / "memory-language.md").write_text(SAMPLE_LESSON, encoding="utf-8")

    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir)
    application = App(settings)
    assert application.tutor is None
    fastapi_app = create_app(application)
    with TestClient(fastapi_app) as client:
        yield client, application


def _build_minimal_epub(chapters: list[tuple[str, str]], *, book_title: str = "A Small Book") -> bytes:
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
  <manifest>{''.join(manifest_items)}</manifest>
  <spine>{''.join(spine_refs)}</spine>
</package>""",
        )
    return buf.getvalue()


def test_extract_local_epub_txt_md_and_endpoint(offline_client):
    client, _application = offline_client

    ch1_body = "<p>" + ("Morning light crept across the quiet valley as travelers packed their bags. " * 6) + "</p>"
    ch2_body = "<p>" + ("By afternoon the mountain road wound past pine trees and stone bridges. " * 6) + "</p>"
    epub_bytes = _build_minimal_epub(
        [("The Valley", ch1_body), ("The Mountain Road", ch2_body)],
        book_title="Journeys North",
    )

    doc = fetch.extract_local_document("journeys.epub", epub_bytes)
    assert doc["kind"] == "epub"
    assert doc["title"] == "Journeys North"
    assert len(doc["chapters"]) == 2
    assert doc["chapters"][0]["title"] == "The Valley"
    assert doc["chapters"][1]["title"] == "The Mountain Road"
    assert doc["chapters"][0]["words"] >= 40
    assert "Morning light" in doc["chapters"][0]["text"]
    assert "mountain road" in doc["chapters"][1]["text"]

    txt_raw = b"A Quiet Walk\n\nThe river curved gently beside the old brick mill and the meadows."
    txt_doc = fetch.extract_local_document("quiet_walk.txt", txt_raw)
    assert txt_doc["kind"] == "txt"
    assert len(txt_doc["chapters"]) == 1
    assert txt_doc["chapters"][0]["words"] >= 12

    md_raw = ("# Notes on Reading\n\n" + SAMPLE_LESSON).encode("utf-8")
    md_doc = fetch.extract_local_document("shared-lesson.md", md_raw)
    assert md_doc["kind"] == "md"
    assert md_doc["is_diglot"] is True
    assert md_doc["title"] == "Notes on Reading"

    resp = client.post(
        "/api/import/extract",
        headers={"X-Diglota-Request": "1"},
        json={
            "filename": "journeys.epub",
            "content_base64": base64.b64encode(epub_bytes).decode("ascii"),
        },
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["title"] == "Journeys North"
    assert payload["kind"] == "epub"
    assert len(payload["chapters"]) == 2

    share_resp = client.post(
        "/api/share/import",
        headers={"X-Diglota-Request": "1"},
        json={"text": SAMPLE_LESSON},
    )
    assert share_resp.status_code == 200
    assert share_resp.json()["slug"]


def test_epub_zip_bomb_and_path_traversal_guards(offline_client):
    client, _application = offline_client

    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("META-INF/container.xml", "<container/>")
        zf.writestr("OEBPS/huge.xhtml", b"A" * (fetch.MAX_EPUB_UNCOMPRESSED_BYTES + 4096))
    bomb_bytes = bomb_buf.getvalue()

    with pytest.raises(fetch.FetchError, match="20 MiB"):
        fetch.extract_local_document("bomb.epub", bomb_bytes)

    resp = client.post(
        "/api/import/extract",
        headers={"X-Diglota-Request": "1"},
        json={
            "filename": "bomb.epub",
            "content_base64": base64.b64encode(bomb_bytes).decode("ascii"),
        },
    )
    assert resp.status_code == 400
    assert "20 MiB" in resp.json()["detail"]

    traversal_buf = io.BytesIO()
    with zipfile.ZipFile(traversal_buf, "w") as zf:
        zf.writestr("../escape.txt", "bad")
    with pytest.raises(fetch.FetchError, match="traversal"):
        fetch.extract_local_document("bad.epub", traversal_buf.getvalue())


def test_deck_aware_weave_prompt_and_runtime_signals(offline_client):
    _client, application = offline_client
    level = levels.resolve_level("B1")
    focus = [{"es": "sin embargo", "en": "however"}]

    plain_prompt = ingest._weave_prompt(
        chunk="The city wakes early in autumn.",
        focus=focus,
        target=0.35,
        level=level,
    )
    assert "Learner deck context" not in plain_prompt

    deck_prompt = ingest._weave_prompt(
        chunk="The city wakes early in autumn.",
        focus=focus,
        target=0.35,
        level=level,
        mature_words=["camino", "puente", "camino"],
        review_words=["madrugada", "neblina"],
    )
    assert "Learner deck context" in deck_prompt
    assert "camino, puente" in deck_prompt
    assert "WITHOUT inline (*gloss*)" in deck_prompt
    assert "madrugada, neblina" in deck_prompt
    assert "recycle 2 to 5" in deck_prompt

    base_key = ingest.weave_cache_key("hello", focus, 0.35, level)
    empty_key = ingest.weave_cache_key("hello", focus, 0.35, level, mature_words=(), review_words=())
    deck_key = ingest.weave_cache_key("hello", focus, 0.35, level, mature_words=["camino"], review_words=["neblina"])
    assert base_key == empty_key
    assert deck_key != base_key

    # Populate store with one mature word and one due/high-lapse word.
    w1 = application.store.add_word(term="camino", lemma="camino", gloss="path")
    w2 = application.store.add_word(term="neblina", lemma="neblina", gloss="mist")
    past = (datetime.now(UTC) - timedelta(days=2)).isoformat(timespec="seconds")
    with application.store.write() as conn:
        conn.execute(
            "UPDATE cards SET state = 'review', interval_days = 30.0, reps = 6, lapses = 0 WHERE word_id = ?",
            (w1["id"],),
        )
        conn.execute(
            "UPDATE cards SET state = 'relearning', interval_days = 0.01, reps = 3, lapses = 3, due_at = ? WHERE word_id = ?",
            (past, w2["id"]),
        )
    mature, review = application.deck_weave_signals()
    assert "camino" in mature
    assert "neblina" in review
    assert "camino" not in review


def test_settings_connection_probe_success_and_failure(offline_client, monkeypatch: pytest.MonkeyPatch):
    client, _application = offline_client

    def fake_ok(self, prompt, **kwargs):
        assert kwargs.get("max_tokens") == 16
        assert kwargs.get("timeout") == 12
        return LLMResult(text="OK", model=self.model, latency_ms=142)

    monkeypatch.setattr(LLMClient, "complete", fake_ok)
    ok_resp = client.post(
        "/api/settings/test",
        headers={"X-Diglota-Request": "1"},
        json={
            "role": "default",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-secret-probe-key-9999",
            "model": "gpt-4o-mini",
        },
    )
    assert ok_resp.status_code == 200
    ok_data = ok_resp.json()
    assert ok_data["ok"] is True
    assert ok_data["latency_ms"] == 142
    assert ok_data["model"] == "gpt-4o-mini"
    assert "sk-secret-probe-key-9999" not in str(ok_data)

    def fake_auth_fail(self, prompt, **kwargs):
        raise LLMError("HTTP 401: bad key sk-secret-probe-key-9999", status_code=401, fatal=True)

    monkeypatch.setattr(LLMClient, "complete", fake_auth_fail)
    fail_resp = client.post(
        "/api/settings/test",
        headers={"X-Diglota-Request": "1"},
        json={
            "role": "default",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-secret-probe-key-9999",
            "model": "gpt-4o-mini",
        },
    )
    assert fail_resp.status_code == 401
    fail_data = fail_resp.json()
    assert "401" in fail_data["detail"]
    assert "sk-secret-probe-key-9999" not in fail_data["detail"]


# ----------------------------------------- fetch/local.py error & security paths --


def test_local_decode_text_bytes_boms_and_cp1252_fallback():
    from app.fetch.local import _decode_text_bytes

    assert _decode_text_bytes("hola".encode("utf-8-sig")) == "hola"
    assert _decode_text_bytes(b"\xff\xfe\x00\x00" + "hola".encode("utf-32-le")) == "hola"
    assert _decode_text_bytes(b"\x00\x00\xfe\xff" + "hola".encode("utf-32-be")) == "hola"
    assert _decode_text_bytes("hola".encode("utf-16")) == "hola"
    assert _decode_text_bytes(b"caf\xe9") == "café"


def test_read_zip_member_bounded_budget_missing_declared_and_streaming_overflow():
    from app.fetch.http import FetchError
    from app.fetch.local import _read_zip_member_bounded

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ok.txt", b"hello world")
    buf.seek(0)

    with zipfile.ZipFile(buf, "r") as zf:
        # Exhausted budget
        with pytest.raises(FetchError) as exhausted:
            _read_zip_member_bounded(zf, "ok.txt", 0)
        assert exhausted.value.code == "too_large"

        # Missing entry KeyError
        with pytest.raises(FetchError) as missing:
            _read_zip_member_bounded(zf, "does-not-exist.txt", 1024)
        assert missing.value.code == "invalid_file"

        # Declared size overflow
        with pytest.raises(FetchError) as declared:
            _read_zip_member_bounded(zf, "ok.txt", 5)
        assert declared.value.code == "too_large"

    # Synthetic zip-bomb fixture: declared file_size lies (10 bytes), stream yields 100 bytes
    class _LyingZipFile:
        def getinfo(self, name: str):
            info = zipfile.ZipInfo(name)
            info.file_size = 10
            return info

        def open(self, info, mode: str = "r"):
            return io.BytesIO(b"A" * 100)

    with pytest.raises(FetchError) as streaming:
        _read_zip_member_bounded(_LyingZipFile(), "bomb.xhtml", 32)  # type: ignore[arg-type]
    assert streaming.value.code == "too_large"


def test_extract_epub_xhtml_parser_error_dedupe_subheading_and_plain_fallback(
    monkeypatch: pytest.MonkeyPatch,
):
    from app.fetch import local as local_mod
    from app.fetch.http import FetchError
    from app.fetch.local import _extract_epub_xhtml

    class _ExplodingBuilder:
        def feed(self, text: str) -> None:
            raise ValueError("broken markup")

        def close(self) -> None:
            pass

    monkeypatch.setattr(local_mod, "_TreeBuilder", _ExplodingBuilder)
    with pytest.raises(FetchError) as parse_err:
        _extract_epub_xhtml("<p>bad</p>")
    assert parse_err.value.code == "parse_error"

    monkeypatch.undo()

    # Duplicate paragraph skipped + second heading rendered as "## Subheading"
    xhtml = (
        "<html><body><h1>Main Title</h1>"
        "<p>Repeated sentence here.</p>"
        "<p>Repeated sentence here.</p>"
        "<h2>Section Two</h2>"
        "<p>Closing paragraph.</p></body></html>"
    )
    heading, joined, words = _extract_epub_xhtml(xhtml)
    assert heading == "Main Title"
    assert joined.count("Repeated sentence here.") == 1
    assert "## Section Two" in joined
    assert words > 0

    # Plain body text without block tags triggers body.all_text() fallback
    _, fallback_text, fallback_words = _extract_epub_xhtml("<html><body>Loose text only</body></html>")
    assert fallback_text == "Loose text only"
    assert fallback_words == 3


def test_extract_epub_malformed_archives_and_xml_errors():
    from app.fetch.http import FetchError
    from app.fetch.local import _extract_epub

    # Not a zip archive
    with pytest.raises(FetchError) as bad_zip:
        _extract_epub("broken.epub", b"not-a-zip")
    assert bad_zip.value.code == "invalid_file"

    # Missing META-INF/container.xml
    buf_no_container = io.BytesIO()
    with zipfile.ZipFile(buf_no_container, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
    with pytest.raises(FetchError) as missing_container:
        _extract_epub("missing.epub", buf_no_container.getvalue())
    assert missing_container.value.code == "invalid_file"

    # Malformed container.xml
    buf_bad_container = io.BytesIO()
    with zipfile.ZipFile(buf_bad_container, "w") as zf:
        zf.writestr("META-INF/container.xml", "<container><unclosed>")
    with pytest.raises(FetchError) as bad_container:
        _extract_epub("bad-container.epub", buf_bad_container.getvalue())
    assert bad_container.value.code == "invalid_file"

    # container.xml without rootfile
    buf_no_rootfile = io.BytesIO()
    with zipfile.ZipFile(buf_no_rootfile, "w") as zf:
        zf.writestr("META-INF/container.xml", "<container><rootfiles/></container>")
    with pytest.raises(FetchError) as no_rootfile:
        _extract_epub("no-rootfile.epub", buf_no_rootfile.getvalue())
    assert no_rootfile.value.code == "invalid_file"

    # Malformed package OPF XML
    buf_bad_opf = io.BytesIO()
    with zipfile.ZipFile(buf_bad_opf, "w") as zf:
        zf.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>',
        )
        zf.writestr("OEBPS/content.opf", "<package><broken")
    with pytest.raises(FetchError) as bad_opf:
        _extract_epub("bad-opf.epub", buf_bad_opf.getvalue())
    assert bad_opf.value.code == "invalid_file"

    # Malicious XML entities (XXE / DTD) in META-INF/container.xml must be rejected
    xxe_container = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE container [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        '<container><rootfiles><rootfile full-path="&xxe;"/></rootfiles></container>'
    )
    buf_xxe_container = io.BytesIO()
    with zipfile.ZipFile(buf_xxe_container, "w") as zf:
        zf.writestr("META-INF/container.xml", xxe_container)
    with pytest.raises(FetchError) as xxe_c_err:
        _extract_epub("xxe-container.epub", buf_xxe_container.getvalue())
    assert xxe_c_err.value.code == "invalid_file"

    # Malicious XML entities (billion laughs / DTD) in package OPF XML must be rejected
    xxe_opf = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE package [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]>'
        '<package><metadata><dc:title xmlns:dc="http://purl.org/dc/elements/1.1/">&lol2;</dc:title></metadata></package>'
    )
    buf_xxe_opf = io.BytesIO()
    with zipfile.ZipFile(buf_xxe_opf, "w") as zf:
        zf.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>',
        )
        zf.writestr("OEBPS/content.opf", xxe_opf)
    with pytest.raises(FetchError) as xxe_o_err:
        _extract_epub("xxe-opf.epub", buf_xxe_opf.getvalue())
    assert xxe_o_err.value.code == "invalid_file"


def test_extract_epub_chapters_cap_filtering_security_reraise_and_fallbacks(
    monkeypatch: pytest.MonkeyPatch,
):
    from app.fetch import local as local_mod
    from app.fetch.http import FetchError
    from app.fetch.local import _extract_epub_chapters

    long_body = "<p>" + " ".join(f"word{i}" for i in range(25)) + "</p>"
    short_body = "<p>only three words</p>"
    empty_body = "<html><body>   </body></html>"

    manifest = {
        "img": ("OEBPS/cover.png", "image/png"),
        "missing_file": ("OEBPS/missing.xhtml", "application/xhtml+xml"),
        "empty": ("OEBPS/empty.xhtml", "application/xhtml+xml"),
        "c1": ("OEBPS/c1.xhtml", "application/xhtml+xml"),
        "c2": ("OEBPS/c2.xhtml", "application/xhtml+xml"),
        "c3": ("OEBPS/c3.xhtml", "application/xhtml+xml"),
    }

    def read_entry(path: str) -> bytes:
        if path == "OEBPS/missing.xhtml":
            raise FetchError("EPUB is missing OEBPS/missing.xhtml", code="invalid_file")
        if path == "OEBPS/empty.xhtml":
            return empty_body.encode("utf-8")
        return f"<html><body>{long_body}</body></html>".encode()

    monkeypatch.setattr(local_mod, "MAX_EPUB_CHAPTERS", 2)
    chapters = _extract_epub_chapters(
        read_entry,
        manifest,
        ["unknown_id", "img", "missing_file", "empty", "c1", "c2", "c3"],
        pair=None,
    )
    assert len(chapters) == 2

    # Security FetchError must re-raise instead of being skipped
    def read_security_fail(path: str) -> bytes:
        raise FetchError("EPUB exceeds the 20 MiB uncompressed size limit", code="too_large")

    with pytest.raises(FetchError) as sec_err:
        _extract_epub_chapters(
            read_security_fail,
            {"c1": ("OEBPS/c1.xhtml", "application/xhtml+xml")},
            ["c1"],
            pair=None,
        )
    assert sec_err.value.code == "too_large"

    # Short-chapter fallback when no chapter has >= 20 words
    short_chapters = _extract_epub_chapters(
        lambda _p: f"<html><body>{short_body}</body></html>".encode(),
        {"s1": ("OEBPS/s1.xhtml", "application/xhtml+xml")},
        ["s1"],
        pair=None,
    )
    assert len(short_chapters) == 1
    assert short_chapters[0]["index"] == 0

    # Zero readable chapters -> too_short
    with pytest.raises(FetchError) as none_err:
        _extract_epub_chapters(
            lambda _p: empty_body.encode("utf-8"),
            {"e1": ("OEBPS/e1.xhtml", "application/xhtml+xml")},
            ["e1"],
            pair=None,
        )
    assert none_err.value.code == "too_short"


def test_extract_local_document_validation_errors_and_article_title(monkeypatch: pytest.MonkeyPatch):
    from app.fetch import local as local_mod
    from app.fetch.http import FetchError
    from app.fetch.local import extract_local_document

    with pytest.raises(FetchError) as empty_err:
        extract_local_document("notes.txt", b"")
    assert empty_err.value.code == "invalid_file"

    monkeypatch.setattr(local_mod, "MAX_LOCAL_FILE_BYTES", 16)
    with pytest.raises(FetchError) as big_err:
        extract_local_document("notes.txt", b"x" * 17)
    assert big_err.value.code == "too_large"
    monkeypatch.undo()

    with pytest.raises(FetchError) as ws_err:
        extract_local_document("blank.txt", b"   \n\t  ")
    assert ws_err.value.code == "too_short"

    doc = extract_local_document(
        "lesson.md",
        b"- **Article Title:** Custom Markdown Title\n\nSome readable body text here.",
    )
    assert doc["title"] == "Custom Markdown Title"
    assert doc["kind"] == "md"

    with pytest.raises(FetchError) as bad_ext:
        extract_local_document("document.pdf", b"%PDF-1.4")
    assert bad_ext.value.code == "unsupported_type"


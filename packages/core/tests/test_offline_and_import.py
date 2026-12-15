"""Tests for offline drills/quiz, local file (.epub/.txt/.md) import, deck-aware weaving, and settings probe."""

from __future__ import annotations

import base64
import io
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import fetch, ingest, levels  # noqa: E402
from app.api import create_app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.llm import LLMClient, LLMError, LLMResult  # noqa: E402
from app.runtime import App  # noqa: E402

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
        "TYPESAFE_API_KEY",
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


def test_offline_drills_and_quiz_without_tutor(offline_client):
    client, application = offline_client
    slug = application.library.all()[0].article.slug

    drills_resp = client.get(f"/api/article/{slug}/drills")
    assert drills_resp.status_code == 200
    drills_payload = drills_resp.json()
    assert drills_payload["source"] == "offline"
    assert len(drills_payload["drills"]) >= 3
    first = drills_payload["drills"][0]
    assert first["kind"] in ("cloze", "vocab")
    assert first["prompt"]
    assert first["answer"] and first["target"] == first["answer"] and first["es"] == first["answer"]
    assert "_____" in first["prompt"] or first["kind"] == "vocab"

    attempt_resp = client.post(
        "/api/attempt",
        headers={"X-Diglota-Request": "1"},
        json={
            "kind": "cloze",
            "question": first["prompt"],
            "answer": first["answer"],
            "reference": first["answer"],
            "slug": slug,
        },
    )
    assert attempt_resp.status_code == 200
    assert attempt_resp.json()["correct"] is True

    quiz_resp = client.get(f"/api/article/{slug}/quiz")
    assert quiz_resp.status_code == 200
    quiz_payload = quiz_resp.json()
    assert quiz_payload["source"] == "offline"
    assert len(quiz_payload["questions"]) >= 3
    assert "note" in quiz_payload and "Settings" in quiz_payload["note"]
    assert all(q.get("question") and q.get("expected") for q in quiz_payload["questions"])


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
    past = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds")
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
    assert fail_resp.status_code == 200
    fail_data = fail_resp.json()
    assert fail_data["ok"] is False
    assert "401" in fail_data["detail"]
    assert "sk-secret-probe-key-9999" not in fail_data["detail"]

"""Regression tests for all 13 hardening fixes from the adversarial review."""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import sqlite3
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import diglot, drills, fetch, grading, transfer  # noqa: E402
from app.api import create_app  # noqa: E402
from app.config import Settings, url_origin  # noqa: E402
from app.judge import Judge  # noqa: E402
from app.languages import get_pair_or_default  # noqa: E402
from app.llm import LLMClient, LLMError  # noqa: E402
from app.runtime import App  # noqa: E402
from app.storage.db import Database  # noqa: E402
from app.storage.schema import SCHEMA_VERSION, migrate  # noqa: E402
from app.tutor import Tutor, cache_key  # noqa: E402

ES_LESSON = """### Article Identification & Preview

- **Article Title:** Red Threads in Spanish
- **Author:** Clara Diaz
- **Direct URL:** https://example.com/red-threads
- **Preview:** A short Spanish lesson for regression checks.

# Red Threads in Spanish

They shared a **red** (*net*) along the harbor before dawn. Later everyone asked **¿Qué tal?** (*how is it going*) in the warm courtyard.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **red** (*net*)
1. They shared a red near the boats.

- **¿Qué tal?** (*how is it going*)
1. ¿Qué tal la mañana en el puerto?
"""

FR_LESSON = """### Article Identification & Preview

- **Article Title:** Cafe sous la pluie
- **Author:** Luc Martin
- **Direct URL:** https://example.com/cafe-pluie
- **Language Pair:** en-fr
- **Preview:** A short French lesson for cross-pair checks.

# Cafe sous la pluie

Inside the small corner room, **le parapluie** (*the umbrella*) drips beside the chair while **la fenêtre** (*the window*) fogs over.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **le parapluie** (*the umbrella*)
1. Le parapluie reste près de la porte.

- **la fenêtre** (*the window*)
1. La fenêtre donne sur la rue calme.
"""


@pytest.fixture()
def isolated_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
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
        "DIGLOT_PAIR",
    ):
        monkeypatch.delenv(var, raising=False)

    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)
    (corpus_dir / "es-lesson.md").write_text(ES_LESSON, encoding="utf-8")
    (corpus_dir / "fr-lesson.md").write_text(FR_LESSON, encoding="utf-8")

    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir)
    application = App(settings)
    application.library.refresh()
    client = TestClient(create_app(application))
    try:
        yield application, client
    finally:
        client.close()
        application.jobs.stop()
        application.store.close()


def test_fix01_database_write_rolls_back_on_cancelled_error_and_generator_exit(tmp_path: Path):
    db = Database(tmp_path / "tx.db")
    try:
        with pytest.raises(asyncio.CancelledError):
            with db.write() as conn:
                conn.execute(
                    "INSERT INTO cache (key, value, created_at) VALUES (?, ?, ?)",
                    ("k1", "v1", "2026-01-01T00:00:00+00:00"),
                )
                raise asyncio.CancelledError()

        assert db.conn.in_transaction is False
        assert getattr(db._local, "tx_depth", 0) == 0
        assert db.conn.execute("SELECT COUNT(*) FROM cache WHERE key = 'k1'").fetchone()[0] == 0

        def aborted_gen():
            with db.write() as conn:
                conn.execute(
                    "INSERT INTO cache (key, value, created_at) VALUES (?, ?, ?)",
                    ("k2", "v2", "2026-01-01T00:00:00+00:00"),
                )
                yield "paused"

        gen = aborted_gen()
        assert next(gen) == "paused"
        gen.close()

        assert db.conn.in_transaction is False
        assert getattr(db._local, "tx_depth", 0) == 0
        assert db.conn.execute("SELECT COUNT(*) FROM cache WHERE key = 'k2'").fetchone()[0] == 0

        with db.write() as conn:
            conn.execute(
                "INSERT INTO cache (key, value, created_at) VALUES (?, ?, ?)",
                ("k3", "v3", "2026-01-01T00:00:00+00:00"),
            )
        assert db.conn.execute("SELECT COUNT(*) FROM cache WHERE key = 'k3'").fetchone()[0] == 1
    finally:
        db.close()


def test_fix02_undo_review_rejects_non_latest_review_with_409(isolated_app):
    application, client = isolated_app
    headers = {"X-Diglota-Request": "1"}
    word = application.store.add_word(term="red", lemma="red", gloss="net")
    card_id = application.store.conn.execute(
        "SELECT id FROM cards WHERE word_id = ?", (word["id"],)
    ).fetchone()[0]

    r1 = application.store.review_card(card_id, "good")
    r2 = application.store.review_card(card_id, "easy")

    assert application.store.undo_review(r1["review_id"]) is None

    stale_resp = client.post(
        "/api/review/undo",
        json={"review_id": r1["review_id"]},
        headers=headers,
    )
    assert stale_resp.status_code == 409
    assert "only the latest review for a card can be undone" in stale_resp.json()["detail"]

    missing_resp = client.post(
        "/api/review/undo",
        json={"review_id": 999999},
        headers=headers,
    )
    assert missing_resp.status_code == 404

    latest_resp = client.post(
        "/api/review/undo",
        json={"review_id": r2["review_id"]},
        headers=headers,
    )
    assert latest_resp.status_code == 200
    assert latest_resp.json()["card"]["reps"] == r1["reps"]

    now_latest_resp = client.post(
        "/api/review/undo",
        json={"review_id": r1["review_id"]},
        headers=headers,
    )
    assert now_latest_resp.status_code == 200
    assert now_latest_resp.json()["card"]["reps"] == 0


def test_fix03_stream_chat_strips_split_think_tags_and_preserves_prefix_suffix(monkeypatch):
    class FakeSSEResponse:
        def __init__(self, chunks: list[str]) -> None:
            self.headers = {"Content-Type": "text/event-stream"}
            self._lines = [
                f"data: {json.dumps({'choices': [{'delta': {'content': c}}]})}\n".encode("utf-8")
                for c in chunks
            ] + [b"data: [DONE]\n"]

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def __iter__(self):
            return iter(self._lines)

    client = LLMClient("https://example.invalid/v1", "sk-test", "demo-model", max_attempts=1)

    split_chunks = [
        "Visible before <th",
        "ink lang='en'>hidden ",
        "reasoning </th",
        "ink>visible after ",
        "and x < 5 <think>second</think> end <t",
    ]
    monkeypatch.setattr(
        "app.llm.urllib.request.urlopen",
        lambda req, timeout=None: FakeSSEResponse(split_chunks),
    )
    collected = "".join(client.stream_chat("sys", "user"))
    assert collected == "Visible before visible after and x < 5  end <t"

    char_by_char = list("A<think>secret thought</think>B<THINK>more</THINK>C")
    monkeypatch.setattr(
        "app.llm.urllib.request.urlopen",
        lambda req, timeout=None: FakeSSEResponse(char_by_char),
    )
    assert "".join(client.stream_chat("sys", "user")) == "ABC"


def test_fix04_https_to_http_downgrade_never_retains_or_forwards_api_key(
    isolated_app, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    application, client = isolated_app
    headers = {"X-Diglota-Request": "1"}

    assert url_origin("https://Api.Example.com/v1") == ("https", "api.example.com", 443)
    assert url_origin("http://api.example.com/v1") == ("http", "api.example.com", 80)
    assert url_origin("https://api.example.com:8443/v1") == ("https", "api.example.com", 8443)

    env_settings = Settings(
        corpus_dir=tmp_path / "corpus",
        data_dir=tmp_path / "env_data",
        llm_base_url="https://cloud.example/v1",
        llm_api_key="sk-env-secret-9999",
        llm_model="m1",
    )
    env_settings.update_saved({"llm_base_url": "http://cloud.example/v1"})
    assert env_settings.llm_api_key == ""

    saved = client.post(
        "/api/settings",
        json={
            "llm_base_url": "https://provider.example/v1",
            "llm_api_key": "sk-https-secret-1234",
            "llm_model": "model-a",
        },
        headers=headers,
    )
    assert saved.status_code == 200
    assert saved.json()["llm"]["key_set"] is True

    called_keys: list[str] = []

    def spy_complete(self, *_args, **_kwargs):
        called_keys.append(self.api_key)
        raise LLMError("should not be reached without key")

    monkeypatch.setattr(LLMClient, "complete", spy_complete)
    probe = client.post(
        "/api/settings/test",
        json={"role": "default", "base_url": "http://provider.example/v1", "model": "model-a"},
        headers=headers,
    )
    assert probe.status_code == 200
    assert probe.json()["ok"] is False
    assert "API key" in probe.json()["detail"]
    assert called_keys == []

    downgraded = client.post(
        "/api/settings",
        json={"llm_base_url": "http://provider.example/v1"},
        headers=headers,
    )
    assert downgraded.status_code == 200
    assert downgraded.json()["llm"]["key_set"] is False
    assert application.settings.llm_api_key == ""
    assert "llm_api_key" not in application.settings.saved()


@pytest.mark.parametrize(
    "url",
    [
        "http://100.100.100.200/latest/meta-data/",
        "http://100.64.0.1/",
        "http://[::ffff:100.100.100.200]/latest/meta-data/",
        "http://198.18.0.5/",
    ],
)
def test_fix05_ssrf_blocks_cgnat_and_non_global_ips(url: str):
    with pytest.raises(fetch.FetchError):
        fetch._validate_public_url(url, resolve_dns=False)

    assert fetch._is_disallowed_ip(fetch.ipaddress.ip_address("198.18.0.5"), allow_tun_fake_ip=True) is False
    assert fetch._is_disallowed_ip(fetch.ipaddress.ip_address("100.100.100.200"), allow_tun_fake_ip=True) is True


def test_fix06_epub_safe_zip_path_allows_internal_parent_refs_and_blocks_escapes():
    assert fetch._safe_zip_path("OEBPS/../styles/main.css") == "styles/main.css"
    assert fetch._safe_zip_path("OEBPS/./text/ch1.xhtml") == "OEBPS/text/ch1.xhtml"

    for bad in ("../outside", "OEBPS/../../outside", "/etc/passwd", "C:\\Windows\\win.ini", "a\\..\\..\\outside"):
        with pytest.raises(fetch.FetchError):
            fetch._safe_zip_path(bad)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "META-INF/container.xml",
            """<?xml version="1.0"?>
            <container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
              <rootfiles>
                <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
              </rootfiles>
            </container>""",
        )
        zf.writestr(
            "OEBPS/content.opf",
            """<?xml version="1.0"?>
            <package xmlns="http://www.idpf.org/2007/opf">
              <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
                <dc:title>Relative Styles Book</dc:title>
              </metadata>
              <manifest>
                <item id="css" href="../styles/main.css" media-type="text/css"/>
                <item id="ch1" href="../chapters/ch1.xhtml" media-type="application/xhtml+xml"/>
              </manifest>
              <spine><itemref idref="ch1"/></spine>
            </package>""",
        )
        zf.writestr("styles/main.css", "body { color: #222; }")
        zf.writestr(
            "chapters/ch1.xhtml",
            "<html><body><h1>Chapter One</h1><p>"
            + ("Reading books with relative manifest paths works cleanly. " * 10)
            + "</p></body></html>",
        )

    extracted = fetch.extract_local_document("book.epub", buf.getvalue())
    assert extracted["title"] == "Relative Styles Book"
    assert len(extracted["chapters"]) == 1
    assert "relative manifest paths" in extracted["chapters"][0]["text"]


def test_fix07_run_tutor_lookup_pins_pair_across_mid_lookup_switch(isolated_app):
    application, _ = isolated_app
    es_pair = get_pair_or_default("en-es")
    fr_pair = get_pair_or_default("en-fr")

    class SwitchingTutor:
        def __init__(self) -> None:
            self.pair = es_pair
            self.client = types.SimpleNamespace(model="fake-model")

        def gloss_word(self, *, word: str, sentence: str, article_title: str = ""):
            application.settings.active_pair = "en-fr"
            return {"lemma": "correr", "display": word, "gloss": "to run", "pos": "verb"}

    tutor = SwitchingTutor()
    result = application._run_tutor_lookup(
        tutor,
        "Corriendo!",
        "corriendo",
        "corriendo",
        "Estaba corriendo.",
        None,
        preserve_existing_cache=False,
        from_warmer=False,
    )
    assert result["gloss"] == "to run"
    assert application.active_pair.id == "en-fr"

    assert application.store.cache_get(cache_key("gloss", "corriendo!", pair=es_pair)) is not None
    assert application.store.cache_get(cache_key("gloss", "corriendo", pair=es_pair)) is not None
    assert application.store.cache_get(cache_key("gloss", "fold", "corriendo", pair=es_pair)) is not None
    assert application.store.cache_get(cache_key("gloss", "lemma", "correr", pair=es_pair)) is not None
    assert application.store.cache_get(cache_key("gloss", "corriendo!", pair=fr_pair)) is None
    assert application.store.cache_get(cache_key("gloss", "corriendo", pair=fr_pair)) is None
    assert application.store.cache_get(cache_key("gloss", "fold", "corriendo", pair=fr_pair)) is None
    assert application.store.cache_get(cache_key("gloss", "lemma", "correr", pair=fr_pair)) is None


def test_fix08_scaffolding_accepts_gloss_adaptive(isolated_app):
    _, client = isolated_app
    headers = {"X-Diglota-Request": "1"}

    ok = client.post(
        "/api/scaffolding",
        json={"kind": "gloss-adaptive", "slug": "red-threads-in-spanish"},
        headers=headers,
    )
    assert ok.status_code == 200
    assert ok.json()["ok"] is True

    bad = client.post(
        "/api/scaffolding",
        json={"kind": "invalid-kind"},
        headers=headers,
    )
    assert bad.status_code == 422


def test_fix09_offline_drills_word_boundary_and_cloze_punctuation_grading():
    article = diglot.parse_article(ES_LESSON, fallback_slug="red-threads")
    assert article is not None

    items = drills.build_offline_drills(article, limit=6)
    red_drill = next(d for d in items if d["answer"].lower() == "red")
    assert "sha_____" not in red_drill["prompt"]
    assert "shared a _____" in red_drill["prompt"]

    que_tal_drill = next(d for d in items if "que tal" in diglot.get_pair_or_default("en-es").target.fold(d["answer"]))
    assert not que_tal_drill["answer"].startswith("¿")
    assert not que_tal_drill["answer"].endswith("?")

    grader = grading.Grading(Judge("", "jev-test"), tutor=None)
    for attempt in ("Qué tal", "que tal", "¿Qué tal?", "  ¿qué tal?  "):
        verdict = grader.grade_cloze(
            sentence="Later everyone asked _____ in the warm courtyard.",
            blank="¿Qué tal?",
            target="¿Qué tal?",
            attempt=attempt,
        )
        assert grading.is_correct("cloze", verdict.to_dict()) is True, f"failed on {attempt!r}"


def test_fix10_library_progress_timestamps_and_future_schema_version_error(isolated_app, tmp_path: Path):
    _, client = isolated_app
    headers = {"X-Diglota-Request": "1"}

    articles = client.get("/api/library").json()["articles"]
    slug = articles[0]["slug"]

    save = client.post(
        f"/api/article/{slug}/progress",
        json={"position": 0.65, "seconds": 45, "completed": True},
        headers=headers,
    )
    assert save.status_code == 200

    refreshed = client.get("/api/library").json()["articles"]
    target = next(a for a in refreshed if a["slug"] == slug)
    assert target["progress"]["last_opened_at"]
    assert target["progress"]["completed_at"]
    assert target["progress"]["completed"] is True

    future_db = tmp_path / "future.db"
    conn = sqlite3.connect(future_db)
    try:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 2}")
        with pytest.raises(RuntimeError, match="newer than supported"):
            migrate(conn, future_db)
        assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION + 2
    finally:
        conn.close()


def test_fix11_stream_tutor_capture_and_cross_pair_quiz_drills_and_share(isolated_app, monkeypatch):
    application, client = isolated_app
    headers = {"X-Diglota-Request": "1"}

    class ReloadingStreamTutor:
        def stream_explain(self, *, text: str, sentence: str = "", question: str | None = None):
            application.tutor = None
            yield "Chunk one. "
            yield "Chunk two."

        def stream_sentence_translation(self, *, sentence: str, target: str = "Spanish"):
            application.tutor = None
            yield "Hola "
            yield "mundo."

    application.tutor = ReloadingStreamTutor()
    with client.stream(
        "POST",
        "/api/explain/stream",
        json={"text": "red", "sentence": "They shared a red."},
        headers=headers,
    ) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
        assert "Chunk one." in body
        assert "Chunk two." in body
        assert "event: done" in body

    application.tutor = ReloadingStreamTutor()
    with client.stream(
        "POST",
        "/api/translate/stream",
        json={"text": "Hello world.", "target": "Spanish"},
        headers=headers,
    ) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
        assert "Hola " in body
        assert "mundo." in body
        assert "event: done" in body

    seen_pairs: list[str] = []

    class FakeLLM:
        model = "fake-chat"

        def complete_json(self, prompt: str, **_kwargs):
            if "French" in prompt:
                seen_pairs.append("en-fr")
            elif "Spanish" in prompt:
                seen_pairs.append("en-es")
            return {"questions": [{"question": "Q?", "expected": "A"}], "drills": [{"en": "Hi", "es": "Salut"}]}, types.SimpleNamespace()

    application.tutor = Tutor(FakeLLM(), pair=get_pair_or_default("en-es"))
    fr_slug = next(e.article.slug for e in application.library.all(pair_id="en-fr"))

    quiz_resp = client.get(f"/api/article/{fr_slug}/quiz")
    assert quiz_resp.status_code == 200
    assert quiz_resp.json()["source"] == "tutor"

    drills_resp = client.get(f"/api/article/{fr_slug}/drills")
    assert drills_resp.status_code == 200
    assert drills_resp.json()["source"] == "tutor"
    assert seen_pairs == ["en-fr", "en-fr"]

    application.store.add_word(term="le parapluie", lemma="parapluie", gloss="umbrella", language_pair="en-fr")
    application.store.add_word(term="la fenêtre", lemma="fenêtre", gloss="window", language_pair="en-fr")

    fr_article = diglot.parse_article(FR_LESSON, fallback_slug="shared-fr")
    assert fr_article is not None
    shared_md = transfer.share_text(fr_article, creator="Alice")

    inspect_resp = client.post(
        "/api/transfer/inspect",
        json={"text": shared_md},
        headers=headers,
    )
    assert inspect_resp.status_code == 200
    inspect_data = inspect_resp.json()
    assert inspect_data["ok"] is True
    assert inspect_data["known"]["known"] == 2
    assert inspect_data["known"]["ratio"] == 1.0

    import_resp = client.post(
        "/api/transfer/import",
        json={"text": shared_md.replace("Cafe sous la pluie", "Cafe sous la pluie II")},
        headers=headers,
    )
    assert import_resp.status_code == 200
    assert import_resp.json()["report"]["known"]["known"] == 2


def test_fix12_speech_refresh_voices_switches_pair_and_main_wires_hooks():
    root = Path(__file__).resolve().parents[3]
    main_js = (root / "packages" / "ui" / "static" / "js" / "main.js").read_text(encoding="utf-8")
    assert "refreshVoices" in main_js
    assert main_js.count("refreshVoices()") >= 2

    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")

    script = """
import assert from 'node:assert/strict';
const spoken = [];
globalThis.SpeechSynthesisUtterance = class {
  constructor(text) { this.text = text; this.lang = ''; this.voice = null; this.rate = 1; }
};
const voices = [
  { name: 'ES Voice', lang: 'es-ES' },
  { name: 'FR Voice', lang: 'fr-FR' },
  { name: 'EN Voice', lang: 'en-US' },
];
globalThis.window = {
  speechSynthesis: {
    getVoices: () => voices,
    cancel: () => {},
    speak: (u) => spoken.push(u),
    addEventListener: () => {},
  },
};
const { setLanguagePair } = await import('./packages/ui/static/js/lib/language.js');
const { initSpeech, refreshVoices, speak } = await import('./packages/ui/static/js/lib/speech.js');
initSpeech();
speak('hola');
assert.equal(spoken[0].voice.lang, 'es-ES');
setLanguagePair({
  id: 'en-fr',
  label: 'French in English',
  base: { code: 'en', name: 'English', tts_locales: ['en-US', 'en'] },
  target: { code: 'fr', name: 'French', tts_locales: ['fr-FR', 'fr'] },
});
const picked = refreshVoices();
assert.equal(picked.targetVoice.lang, 'fr-FR');
speak('bonjour');
assert.equal(spoken[1].voice.lang, 'fr-FR');
"""
    proc = subprocess.run([node, "--input-type=module", "-e", script], cwd=root, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_fix13_review_offline_produce_guard_checks_nested_llm_ready():
    root = Path(__file__).resolve().parents[3]
    review_js = (root / "packages" / "ui" / "static" / "js" / "views" / "review.js").read_text(encoding="utf-8")
    assert "statusInfo?.llm?.ready === false" in review_js
    assert "statusInfo.llm_ready" not in review_js


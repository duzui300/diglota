"""End-to-end API integration, security hardening, reliability, and hot-path invariant tests."""

from __future__ import annotations

import io
import json
import sys
import threading
import time
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import corpus, diglot, fetch, ingest, library as library_mod, reading, srs  # noqa: E402
from app.api import create_app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.jobs import DONE, HISTORY_LIMIT, JobManager  # noqa: E402
from app.judge import Judge  # noqa: E402
from app.llm import LLMClient, LLMError  # noqa: E402
from app.runtime import App  # noqa: E402
from app.store import Store  # noqa: E402

SAMPLE_ARTICLE = """### Article Identification & Preview

- **Article Title:** How Memory Builds Language
- **Author:** Elena Morales
- **Direct URL:** https://example.com/memory-language
- **Preview:** Reading in two languages strengthens recall.

# How Memory Builds Language

**By Elena Morales**

Every reader notices that **el idioma** (*the language*) becomes clearer when phrases repeat
naturally. La memoria guarda cada palabra nueva sin esfuerzo cuando el contexto ayuda.

With enough chapters, **la cuestión** (*the question*) stops being translation and turns into
comprehension. Los lectores reconocen patrones y disfrutan la lectura cada día.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **el idioma** (*the language*)
1. El idioma cambia con el uso.

- **la cuestión** (*the question*)
1. La cuestión principal es la práctica.

**Grammar Breakdown**

1. **Present Tense:**
- *Example:* "La memoria guarda cada palabra."
- *Explanation:* Regular -ar verbs use -a for third-person singular.
"""


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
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
    ):
        monkeypatch.delenv(var, raising=False)

    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)

    (corpus_dir / "memory-language.md").write_text(SAMPLE_ARTICLE, encoding="utf-8")
    (corpus_dir / "second-lesson.md").write_text(
        SAMPLE_ARTICLE.replace("How Memory Builds Language", "Second Lesson on Reading"),
        encoding="utf-8",
    )

    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir)
    application = App(settings)
    application.library.refresh()
    fastapi_app = create_app(application)
    client = TestClient(fastapi_app)
    try:
        yield application, client
    finally:
        client.close()
        application.jobs.stop()
        application.store.close()


def test_core_endpoints_and_static_js_mime(isolated_env):
    application, client = isolated_env

    status = client.get("/api/status")
    assert status.status_code == 200
    status_data = status.json()
    assert status_data["articles"] == 2
    assert status_data["words"] == 0
    assert status_data["language"]["id"] == "en-es"

    lib_resp = client.get("/api/library")
    assert lib_resp.status_code == 200
    articles = lib_resp.json()["articles"]
    assert len(articles) == 2
    slug = articles[0]["slug"]

    art_resp = client.get(f"/api/article/{slug}")
    assert art_resp.status_code == 200
    art_data = art_resp.json()
    assert art_data["slug"] == slug
    assert art_data["blocks"]
    assert "coverage" in art_data

    application.store.save_quote(
        text="La cuestión principal importa.",
        es="La cuestión principal importa.",
        article_slug=slug,
    )
    lookup = client.get("/api/word/lookup", params={"term": "cuestion", "slug": slug})
    assert lookup.status_code == 200
    lookup_data = lookup.json()
    assert lookup_data["gloss"] == "the question"
    assert len(lookup_data["quotes"]) == 1

    saved = client.post(
        "/api/word/save",
        json={"term": "idioma", "lemma": "idioma", "gloss": "language", "article_slug": slug},
        headers={"X-Diglota-Request": "1"},
    )
    assert saved.status_code == 200
    assert saved.json()["total"] == 1

    words_resp = client.get("/api/words")
    assert words_resp.status_code == 200
    word_rows = words_resp.json()["words"]
    assert len(word_rows) == 1
    assert "preview" in word_rows[0]

    settings_resp = client.get("/api/settings")
    assert settings_resp.status_code == 200
    assert "llm" in settings_resp.json()

    js_resp = client.get("/static/js/main.js")
    assert js_resp.status_code == 200
    assert js_resp.headers["content-type"].startswith("text/javascript")


def test_jobs_stream_sends_initial_snapshot_and_closes(isolated_env):
    application, client = isolated_env
    timer = threading.Timer(0.08, application.jobs.stop)
    timer.start()
    try:
        with client.stream("GET", "/api/jobs/stream") as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers["content-type"]
            first_data = next(line for line in resp.iter_lines() if line.startswith("data:"))
            payload = json.loads(first_data[5:].strip())
            assert payload["type"] == "snapshot"
            assert isinstance(payload["jobs"], list)
    finally:
        timer.cancel()


def test_csrf_guard_blocks_cross_origin_and_bare_null_origin(isolated_env):
    _, client = isolated_env
    body = {"term": "memoria", "gloss": "memory"}

    evil = client.post("/api/word/save", json=body, headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403

    bad_referer = client.post(
        "/api/word/save", json=body, headers={"Referer": "https://evil.example/phish"}
    )
    assert bad_referer.status_code == 403

    bare_null = client.post("/api/word/save", json=body, headers={"Origin": "null"})
    assert bare_null.status_code == 403

    upper_null = client.post("/api/word/save", json=body, headers={"Origin": "NULL"})
    assert upper_null.status_code == 403

    marked_null = client.post(
        "/api/word/save",
        json=body,
        headers={"Origin": "null", "X-Diglota-Request": "1"},
    )
    assert marked_null.status_code == 200

    loopback = client.post(
        "/api/word/save",
        json={"term": "lectura", "gloss": "reading"},
        headers={"Origin": "http://127.0.0.1:8000"},
    )
    assert loopback.status_code == 200


def test_settings_clears_api_key_when_endpoint_host_changes(isolated_env):
    application, client = isolated_env
    headers = {"X-Diglota-Request": "1"}

    first = client.post(
        "/api/settings",
        json={
            "llm_base_url": "https://provider-a.example/v1",
            "llm_api_key": "sk-secret-provider-a-1234",
            "llm_model": "model-a",
            "lookup_llm_base_url": "https://lookup-a.example/v1",
            "lookup_llm_api_key": "sk-secret-lookup-a-5678",
            "lookup_llm_model": "fast-a",
        },
        headers=headers,
    )
    assert first.status_code == 200
    assert first.json()["llm"]["key_set"] is True
    assert first.json()["lookup_llm"]["key_set"] is True

    # Same host with a different path keeps the existing key.
    same_host = client.post(
        "/api/settings",
        json={"llm_base_url": "https://provider-a.example/v2"},
        headers=headers,
    )
    assert same_host.status_code == 200
    assert same_host.json()["llm"]["key_set"] is True

    # Switching to a different host without supplying a new key clears the saved key.
    switched = client.post(
        "/api/settings",
        json={
            "llm_base_url": "https://provider-b.example/v1",
            "lookup_llm_base_url": "https://lookup-b.example/v1",
        },
        headers=headers,
    )
    assert switched.status_code == 200
    data = switched.json()
    assert data["llm"]["key_set"] is False
    assert data["lookup_llm"]["key_set"] is False
    assert application.settings.llm_api_key == ""
    assert application.settings.lookup_llm_api_key == ""
    assert "llm_api_key" not in application.settings.saved()
    assert "lookup_llm_api_key" not in application.settings.saved()


@pytest.mark.parametrize(
    "url",
    [
        "http://[::ffff:127.0.0.1]/",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://[::ffff:10.0.0.1]/",
        "http://2130706433/",
        "http://0x7f000001/",
        "http://0177.0.0.1/",
        "http://127.1/",
    ],
)
def test_ssrf_blocks_ipv4_mapped_ipv6_and_nonstandard_numeric_literals(url):
    with pytest.raises(fetch.FetchError):
        fetch._validate_public_url(url, resolve_dns=False)


def test_ssrf_allows_public_hostname_in_proxy_mode():
    parsed = fetch._validate_public_url("https://example.com/article", resolve_dns=False)
    assert parsed.hostname == "example.com"


def test_llm_client_handles_http_200_error_and_empty_choices(monkeypatch):
    def respond_with(payload: dict):
        def fake_urlopen(request, timeout=None):
            return io.BytesIO(json.dumps(payload).encode())

        monkeypatch.setattr("app.llm.urllib.request.urlopen", fake_urlopen)
        return LLMClient("https://example.invalid/v1", "k", "m", max_attempts=1)

    client_err = respond_with({"error": {"message": "upstream overloaded"}})
    with pytest.raises(LLMError, match="upstream overloaded"):
        client_err.complete("hello")

    client_empty = respond_with({"choices": []})
    with pytest.raises(LLMError, match="missing choices"):
        client_empty.complete("hello")


def test_judge_passes_api_key_to_typesafe_client(monkeypatch):
    captured: dict[str, object] = {}

    class FakeTypeSafeClient:
        def __init__(self, *, model: str, api_key: str = "") -> None:
            captured["model"] = model
            captured["api_key"] = api_key

        def close(self) -> None:
            captured["closed"] = True

    fake_sdk = types.SimpleNamespace(TypeSafeClient=FakeTypeSafeClient)
    monkeypatch.setitem(sys.modules, "typesafe_sdk", fake_sdk)

    judge = Judge(api_key="ts-key-123", model="jev-test")
    client = judge._get_client()
    assert isinstance(client, FakeTypeSafeClient)
    assert captured["api_key"] == "ts-key-123"
    assert captured["model"] == "jev-test"
    judge.close()
    assert captured.get("closed") is True


def test_job_manager_trim_prunes_evicted_rows_from_sqlite(tmp_path):
    store = Store(tmp_path / "jobs.db")
    mgr = JobManager(workers=1, store=store)
    try:
        total = HISTORY_LIMIT + 5
        ids: list[str] = []
        for idx in range(total):
            job = mgr.submit(kind="test", title=f"job-{idx}", work=lambda p: {"n": idx})
            ids.append(job.id)
            deadline = time.time() + 10.0
            while time.time() < deadline and mgr.get(job.id) is not None and mgr.get(job.id).status != DONE:
                time.sleep(0.005)
        mgr._trim()
        row_count = store.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        assert row_count <= HISTORY_LIMIT
    finally:
        mgr.stop()
        store.close()


def test_ingest_parallel_chunk_exception_raises_import_error(monkeypatch, tmp_path):
    class FakeTutor:
        client = types.SimpleNamespace(model="test-model", is_local=False, api_key="k")

    call_count = 0

    def flaky_weave(tutor, *, chunk, focus, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return ingest.WovenChunk(
                paragraphs=[
                    "El idioma es claro y la memoria ayuda. The language is clear and memory helps."
                ]
            )
        raise RuntimeError("socket reset mid-chunk")

    monkeypatch.setattr(ingest, "weave_chunk", flaky_weave)
    monkeypatch.setattr(
        ingest, "choose_focus_vocabulary", lambda *a, **k: [{"es": "idioma", "en": "language"}]
    )
    monkeypatch.setattr(ingest, "fetch_url", lambda *a, **k: ("<html></html>", "https://example.com/a"))
    long_para = "Reading extensively in two languages builds lasting fluency and comprehension. " * 45
    monkeypatch.setattr(
        ingest,
        "extract_article",
        lambda html: {
            "title": "Two Chunks",
            "byline": None,
            "blocks": [{"kind": "p", "text": long_para}, {"kind": "p", "text": long_para}],
            "words": 900,
            "dropped_citations": 0,
        },
    )

    settings = types.SimpleNamespace(proxy=None, library_dir=tmp_path, active_pair="en-es")
    with pytest.raises(ingest.ImportError_, match="weaving passage 2 failed"):
        ingest.import_article(url="https://example.com/a", settings=settings, tutor=FakeTutor())
    assert list(tmp_path.glob("*.md")) == []


def test_performance_invariants(isolated_env, monkeypatch):
    application, _ = isolated_env

    parse_calls = 0
    real_safe_parse = library_mod._safe_parse

    def counting_parse(path: Path):
        nonlocal parse_calls
        parse_calls += 1
        return real_safe_parse(path)

    monkeypatch.setattr(library_mod, "_safe_parse", counting_parse)
    application.library.refresh()
    assert parse_calls == 0, "warm refresh must not re-parse unchanged files"

    target_file = application.settings.corpus_dir / "memory-language.md"
    target_file.write_text(SAMPLE_ARTICLE + "\nExtra sentence in English.\n", encoding="utf-8")
    application.library.refresh()
    assert parse_calls == 1, "only the modified file should be re-parsed"

    graph_builds = 0
    real_build_graph = corpus.build_graph

    def counting_build_graph(*args, **kwargs):
        nonlocal graph_builds
        graph_builds += 1
        return real_build_graph(*args, **kwargs)

    monkeypatch.setattr(corpus, "build_graph", counting_build_graph)
    first_graph = application.corpus_graph()
    assert graph_builds == 1

    application.store.add_word(term="memoria", lemma="memoria", gloss="memory")
    second_graph = application.corpus_graph()
    assert graph_builds == 1, "deck changes must reuse cached graph topology"
    assert first_graph["edges"] == second_graph["edges"]
    first_cov = {n["slug"]: n["coverage"] for n in first_graph["nodes"]}
    second_cov = {n["slug"]: n["coverage"] for n in second_graph["nodes"]}
    assert any(second_cov[s] > first_cov[s] for s in second_cov)

    preview_calls = 0
    real_preview = srs.preview

    def counting_preview(state):
        nonlocal preview_calls
        preview_calls += 1
        return real_preview(state)

    monkeypatch.setattr(srs, "preview", counting_preview)
    fast_rows = application.store.list_words(include_preview=False)
    assert fast_rows and "preview" not in fast_rows[0]
    assert preview_calls == 0

    full_rows = application.store.list_words(include_preview=True)
    assert full_rows and "preview" in full_rows[0]
    assert preview_calls == len(full_rows)

    art = application.library.all()[0].article
    assert art.stats() == art.stats()
    assert art._stats_cache is not None
    assert art.focus_pairs() == art.focus_pairs()
    assert art._focus_pairs_cache is not None

    monkeypatch.setattr(reading, "_CACHE_LIMIT", 3)
    reading._CACHE.clear()
    arts = [
        diglot.parse_article(f"# Title {i}\n\nLa palabra numero {i} cambia.", fallback_slug=f"a-{i}")
        for i in range(4)
    ]
    for a in arts[:3]:
        assert a is not None
        reading.windows_for(a)
    reading.windows_for(arts[0])
    reading.windows_for(arts[3])
    assert len(reading._CACHE) == 3
    key0 = f"en-es:{diglot.content_fingerprint(arts[0])}"
    key1 = f"en-es:{diglot.content_fingerprint(arts[1])}"
    assert key0 in reading._CACHE, "recently accessed entry must survive LRU eviction"
    assert key1 not in reading._CACHE, "least recently used entry should be evicted"


def test_llm_error_handler_returns_502(isolated_env):
    application, client = isolated_env

    class FailingTutor:
        def explain(self, **_kwargs):
            raise LLMError("upstream gateway timed out")

    application.tutor = FailingTutor()
    resp = client.post(
        "/api/explain",
        json={"text": "el idioma", "sentence": "El idioma cambia."},
        headers={"X-Diglota-Request": "1"},
    )
    assert resp.status_code == 502
    assert "upstream gateway timed out" in resp.json()["detail"]

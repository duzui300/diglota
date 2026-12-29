from __future__ import annotations

import json
import os
import sys
import time
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import fetch, ingest
from app.api import create_app
from app.config import APP_VERSION, Settings, remove_server_info, write_server_info
from app.jobs import DONE
from app.runtime import App

CHROME_ORIGIN = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
OTHER_CHROME_ORIGIN = "chrome-extension://ponmlkjihgfedcbaponmlkjihgfedcba"
MOZ_ORIGIN = "moz-extension://12345678-9abc-4def-8123-456789abcdef"
MOZ_ORIGIN_UPPER = "moz-extension://12345678-9ABC-4DEF-8123-456789ABCDEF"

LONG_PARAGRAPH_1 = (
    "Reading in two languages turns every ordinary page into steady exposure. "
    "When familiar grammar carries unfamiliar words, learners infer meaning from context "
    "instead of pausing at every sentence to check a dictionary. Over several weeks, "
    "repeated encounters build effortless recognition across topics and registers."
)
LONG_PARAGRAPH_2 = (
    "Short daily sessions outperform rare marathons because memory consolidates between reads. "
    "Articles chosen by genuine curiosity hold attention far longer than textbook dialogues, "
    "which means the learner meets hundreds of high-value expressions in realistic prose "
    "and remembers how native writers connect ideas naturally."
)
LONG_PARAGRAPH_3 = (
    "Keeping the original layout with section headings helps readers navigate longer essays "
    "and return to passages they want to review later. Clear structure turns a dense web "
    "article into a calm reading lesson that fits into any quiet afternoon."
)

SAMPLE_HTML = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Steady Reading Habits | Example Journal</title>
  <meta name="author" content="Clara Vega">
  <link rel="canonical" href="https://example.com/steady-reading">
</head>
<body>
  <nav><a href="/">Home</a><a href="/about">About</a></nav>
  <article>
    <h1>Steady Reading Habits</h1>
    <p>{LONG_PARAGRAPH_1}</p>
    <h2>Why Context Wins</h2>
    <p>{LONG_PARAGRAPH_2}</p>
    <p>{LONG_PARAGRAPH_3}</p>
  </article>
</body>
</html>
"""

CLOUDFLARE_HTML = """<!doctype html>
<html>
<head><title>Just a moment...</title></head>
<body>
  <div id="cf-browser-verification">Checking your browser before accessing example.com.</div>
</body>
</html>
"""


def _build_env(
    tmp_path: Path,
    *,
    allowed_extension_ids: tuple[str, ...] = (),
    runtime_mode: str = "web",
):
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(
        corpus_dir=corpus_dir,
        data_dir=data_dir,
        allowed_extension_ids=allowed_extension_ids,
    )
    application = App(settings, runtime_mode=runtime_mode)
    application.library.refresh()
    fastapi_app = create_app(application)
    client = TestClient(fastapi_app)
    return application, client


@pytest.fixture()
def ext_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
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
        "DIGLOT_ALLOWED_EXTENSION_IDS",
    ):
        monkeypatch.delenv(var, raising=False)
    application, client = _build_env(tmp_path)
    try:
        yield application, client
    finally:
        client.close()
        application.jobs.stop()
        application.store.close()


@pytest.mark.parametrize(
    "bad_host",
    [
        "evil.example:8787",
        "evil.example",
        "127.0.0.1.evil.example:8787",
        "localhost.evil.example",
        "127.0.0.1:99999",
        "127.0.0.1:abc",
        "[2001:db8::1]:8787",
    ],
)
def test_host_header_rejects_non_loopback_hosts(ext_env, bad_host: str):
    _, client = ext_env
    resp = client.get("/api/status", headers={"Host": bad_host})
    assert resp.status_code == 403
    assert resp.json()["detail"] == "invalid host header"


@pytest.mark.parametrize(
    "good_host",
    [
        "127.0.0.1:8787",
        "127.0.0.1",
        "localhost:8787",
        "localhost",
        "[::1]:8787",
        "[::1]",
        "::1",
    ],
)
def test_host_header_allows_loopback_hosts(ext_env, good_host: str):
    _, client = ext_env
    resp = client.get("/api/status", headers={"Host": good_host})
    assert resp.status_code == 200


@pytest.mark.parametrize("origin", [CHROME_ORIGIN, MOZ_ORIGIN, MOZ_ORIGIN_UPPER])
def test_extension_cors_preflight_echoes_origin_and_pna(ext_env, origin: str):
    _, client = ext_env
    resp = client.options(
        "/api/import",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type, X-Diglota-Request",
            "Access-Control-Request-Private-Network": "true",
        },
    )
    assert resp.status_code == 204
    assert resp.headers["access-control-allow-origin"] == origin
    assert "Origin" in resp.headers["vary"]
    assert resp.headers["access-control-allow-private-network"] == "true"
    assert resp.headers["access-control-max-age"] == "600"
    assert "X-Diglota-Request" in resp.headers["access-control-allow-headers"]
    assert "access-control-allow-credentials" not in resp.headers

    no_pna = client.options("/api/status", headers={"Origin": origin})
    assert no_pna.status_code == 204
    assert no_pna.headers["access-control-allow-origin"] == origin
    assert "access-control-allow-private-network" not in no_pna.headers


@pytest.mark.parametrize(
    "bad_origin",
    [
        "chrome-extension://shortid",
        "chrome-extension://zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz",
        "chrome-extension://ABCDEFGHIJKLMNOPABCDEFGHIJKLMNOP",
        "moz-extension://not-a-valid-uuid",
    ],
)
def test_malformed_extension_origin_refused(ext_env, bad_origin: str):
    _, client = ext_env
    resp = client.get("/api/status", headers={"Origin": bad_origin})
    assert resp.status_code == 403
    assert resp.json()["detail"] == "extension origin refused"
    assert "access-control-allow-origin" not in resp.headers


def test_external_website_origin_gets_no_cors_and_403_on_post(ext_env):
    _, client = ext_env
    ext_headers = {"Origin": "https://evil.example"}

    get_resp = client.get("/api/status", headers=ext_headers)
    assert get_resp.status_code == 200
    assert "access-control-allow-origin" not in get_resp.headers

    opt_resp = client.options("/api/import", headers=ext_headers)
    assert "access-control-allow-origin" not in opt_resp.headers

    post_resp = client.post(
        "/api/import/inspect",
        json={"text": f"{LONG_PARAGRAPH_1}\n\n{LONG_PARAGRAPH_2}"},
        headers={**ext_headers, "X-Diglota-Request": "1"},
    )
    assert post_resp.status_code == 403
    assert "access-control-allow-origin" not in post_resp.headers


def test_extension_post_requires_marker_and_valid_referer(ext_env):
    _, client = ext_env
    payload = {"text": f"{LONG_PARAGRAPH_1}\n\n{LONG_PARAGRAPH_2}\n\n{LONG_PARAGRAPH_3}"}

    missing_marker = client.post(
        "/api/import/inspect",
        json=payload,
        headers={"Origin": CHROME_ORIGIN},
    )
    assert missing_marker.status_code == 403

    bad_referer = client.post(
        "/api/import/inspect",
        json=payload,
        headers={
            "Origin": CHROME_ORIGIN,
            "X-Diglota-Request": "1",
            "Referer": "https://evil.example/page",
        },
    )
    assert bad_referer.status_code == 403

    ok = client.post(
        "/api/import/inspect",
        json=payload,
        headers={
            "Origin": CHROME_ORIGIN,
            "X-Diglota-Request": "1",
            "Referer": f"{CHROME_ORIGIN}/popup.html",
        },
    )
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == CHROME_ORIGIN
    assert "Origin" in ok.headers["vary"]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/settings"),
        ("POST", "/api/settings"),
        ("OPTIONS", "/api/settings"),
        ("POST", "/api/reset"),
        ("POST", "/api/quit"),
        ("DELETE", "/api/article/foo"),
        ("DELETE", "/api/jobs"),
        ("GET", "/api/library"),
        ("GET", "/api/words"),
        ("POST", "/api/word/save"),
    ],
)
def test_extension_origin_blocked_from_disallowed_routes(ext_env, method: str, path: str):
    _, client = ext_env
    resp = client.request(
        method,
        path,
        headers={"Origin": CHROME_ORIGIN, "X-Diglota-Request": "1"},
        json={} if method == "POST" else None,
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == "extension access to this route is not allowed"
    assert "access-control-allow-origin" not in resp.headers


@pytest.mark.parametrize("origin", [CHROME_ORIGIN, MOZ_ORIGIN])
def test_extension_delete_single_job_enforces_cors_marker_and_origin(ext_env, origin: str):
    application, client = ext_env
    job = application.jobs.submit(kind="import", title="Clipper dismiss", work=lambda _ctx: {"ok": True})
    deadline = time.time() + 10.0
    while time.time() < deadline:
        rec = application.jobs.get(job.id)
        if rec is not None and rec.status == DONE:
            break
        time.sleep(0.01)

    preflight = client.options(
        f"/api/jobs/{job.id}",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "DELETE",
            "Access-Control-Request-Headers": "X-Diglota-Request",
        },
    )
    assert preflight.status_code == 204
    assert preflight.headers["access-control-allow-origin"] == origin
    assert "DELETE" in preflight.headers["access-control-allow-methods"]

    missing_marker = client.delete(f"/api/jobs/{job.id}", headers={"Origin": origin})
    assert missing_marker.status_code == 403
    assert "access-control-allow-origin" not in missing_marker.headers

    bad_referer = client.delete(
        f"/api/jobs/{job.id}",
        headers={
            "Origin": origin,
            "X-Diglota-Request": "1",
            "Referer": "https://evil.example/page",
        },
    )
    assert bad_referer.status_code == 403

    bad_origin = client.delete(
        f"/api/jobs/{job.id}",
        headers={"Origin": "https://evil.example", "X-Diglota-Request": "1"},
    )
    assert bad_origin.status_code == 403

    deleted = client.delete(
        f"/api/jobs/{job.id}",
        headers={
            "Origin": origin,
            "X-Diglota-Request": "1",
            "Referer": f"{origin}/popup.html",
        },
    )
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    assert deleted.headers["access-control-allow-origin"] == origin
    assert "Origin" in deleted.headers["vary"]
    assert application.jobs.get(job.id) is None


def test_allowed_extension_ids_allowlist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    allowed_chrome_id = "abcdefghijklmnopabcdefghijklmnop"
    allowed_moz_id = "12345678-9abc-4def-8123-456789abcdef"
    monkeypatch.setenv(
        "DIGLOT_ALLOWED_EXTENSION_IDS",
        f" {allowed_chrome_id.upper()} , {allowed_moz_id} ",
    )
    loaded = Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data")
    assert loaded.allowed_extension_ids == (allowed_chrome_id, allowed_moz_id)

    application = App(loaded)
    application.library.refresh()
    client = TestClient(create_app(application))
    try:
        ok_chrome = client.get("/api/status", headers={"Origin": CHROME_ORIGIN})
        assert ok_chrome.status_code == 200
        assert ok_chrome.headers["access-control-allow-origin"] == CHROME_ORIGIN

        ok_moz = client.options("/api/import", headers={"Origin": MOZ_ORIGIN_UPPER})
        assert ok_moz.status_code == 204
        assert ok_moz.headers["access-control-allow-origin"] == MOZ_ORIGIN_UPPER

        refused = client.get("/api/status", headers={"Origin": OTHER_CHROME_ORIGIN})
        assert refused.status_code == 403
        assert refused.json()["detail"] == "extension origin refused"
        assert refused.headers["access-control-allow-origin"] == OTHER_CHROME_ORIGIN
        assert "Origin" in refused.headers["vary"]

        # Refused mutating and non-status routes must NEVER attach Access-Control-Allow-Origin.
        refused_post = client.post(
            "/api/import/pair",
            json={"active_pair": "en-fr"},
            headers={"Origin": OTHER_CHROME_ORIGIN, "X-Diglota-Request": "1"},
        )
        assert refused_post.status_code == 403
        assert "access-control-allow-origin" not in refused_post.headers

        refused_options = client.get(
            "/api/import/options",
            headers={"Origin": OTHER_CHROME_ORIGIN},
        )
        assert refused_options.status_code == 403
        assert "access-control-allow-origin" not in refused_options.headers
    finally:
        client.close()
        application.jobs.stop()
        application.store.close()


def test_import_pair_returns_consolidated_options_weave_ready_and_optional_preview(ext_env):
    _, client = ext_env

    # Backward-compatible minimal payload omits preview.
    minimal = client.post(
        "/api/import/pair",
        json={"active_pair": "en-fr"},
        headers={"Origin": CHROME_ORIGIN, "X-Diglota-Request": "1"},
    )
    assert minimal.status_code == 200
    data = minimal.json()
    assert data["ok"] is True
    assert data["active_pair"] == "en-fr"
    assert data["language"]["base"]["code"] == "en"
    assert data["language"]["target"]["code"] == "fr"
    assert isinstance(data["weave_ready"], bool)
    assert data["weave_ready"] is False
    assert isinstance(data["options"]["levels"], list)
    assert data["preview"] is None

    # Extended payload with choice fields returns in-memory preview alongside options.
    extended = client.post(
        "/api/import/pair",
        json={"active_pair": "en-es", "level": "B1", "ratio": 0.35, "weave": "chunk"},
        headers={"Origin": CHROME_ORIGIN, "X-Diglota-Request": "1"},
    )
    assert extended.status_code == 200
    ext_data = extended.json()
    assert ext_data["ok"] is True
    assert ext_data["active_pair"] == "en-es"
    assert ext_data["weave_ready"] is False
    assert ext_data["options"]["default_level"]
    assert ext_data["preview"] is not None
    assert ext_data["preview"]["level"] == "B1"
    assert ext_data["preview"]["weave"] == "chunk"
    assert isinstance(ext_data["preview"]["description"], str) and ext_data["preview"]["description"]


def test_firefox_origin_refused_includes_uuid_hint_for_non_uuid_allowlist(tmp_path: Path):
    other_moz_origin = "moz-extension://aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"

    # Non-UUID entry (e.g. manifest gecko id clipper@diglota.local) triggers Firefox UUID hint.
    app_hint, client_hint = _build_env(
        tmp_path / "hint",
        allowed_extension_ids=("clipper@diglota.local",),
    )
    try:
        moz_resp = client_hint.get("/api/status", headers={"Origin": MOZ_ORIGIN})
        assert moz_resp.status_code == 403
        detail = moz_resp.json()["detail"]
        assert "extension origin refused" in detail.lower()
        assert "uuid" in detail.lower()
        assert "DIGLOT_ALLOWED_EXTENSION_IDS" in detail

        # Chrome origins still get the plain refusal message.
        chrome_resp = client_hint.get("/api/status", headers={"Origin": CHROME_ORIGIN})
        assert chrome_resp.status_code == 403
        assert chrome_resp.json()["detail"] == "extension origin refused"
    finally:
        client_hint.close()
        app_hint.jobs.stop()
        app_hint.store.close()

    # Valid UUID allowlist mismatch does not append the non-UUID hint.
    app_uuid, client_uuid = _build_env(
        tmp_path / "uuid",
        allowed_extension_ids=("12345678-9abc-4def-8123-456789abcdef",),
    )
    try:
        moz_mismatch = client_uuid.get("/api/status", headers={"Origin": other_moz_origin})
        assert moz_mismatch.status_code == 403
        assert moz_mismatch.json()["detail"] == "extension origin refused"
    finally:
        client_uuid.close()
        app_uuid.jobs.stop()
        app_uuid.store.close()


def test_import_inspect_html_text_validation_and_error_shape(ext_env):
    application, client = ext_env
    assert application.weave_tutor is None

    html_resp = client.post(
        "/api/import/inspect",
        json={
            "html": SAMPLE_HTML,
            "source_url": "https://example.com/steady-reading",
        },
        headers={"Origin": CHROME_ORIGIN, "X-Diglota-Request": "1"},
    )
    assert html_resp.status_code == 200
    assert html_resp.headers["access-control-allow-origin"] == CHROME_ORIGIN
    data = html_resp.json()
    assert data["ok"] is True
    assert data["title"] == "Steady Reading Habits"
    assert data["byline"] == "Clara Vega"
    assert data["canonical_url"] == "https://example.com/steady-reading"
    assert data["source_url"] == "https://example.com/steady-reading"
    assert data["words"] >= 120
    assert data["paragraphs"] == 3
    assert data["headings"] == 1
    assert len(data["excerpt"]) <= 280
    assert "## Why Context Wins" in data["plain_text"]
    assert "Reading in two languages" in data["plain_text"]

    blocked_resp = client.post(
        "/api/import/inspect",
        json={"html": CLOUDFLARE_HTML, "source_url": "https://example.com/protected"},
        headers={"Origin": CHROME_ORIGIN, "X-Diglota-Request": "1"},
    )
    assert blocked_resp.status_code == 422
    assert blocked_resp.headers["access-control-allow-origin"] == CHROME_ORIGIN
    blocked = blocked_resp.json()
    assert blocked["code"] == "bot_challenge"
    assert blocked["suggest_extension"] is True
    assert blocked["detail"]

    text_resp = client.post(
        "/api/import/inspect",
        json={
            "text": f"Captured Headline\n\n{LONG_PARAGRAPH_1}\n\n{LONG_PARAGRAPH_2}\n\n{LONG_PARAGRAPH_3}",
            "source_url": "https://example.com/pasted",
        },
        headers={"X-Diglota-Request": "1"},
    )
    assert text_resp.status_code == 200
    text_data = text_resp.json()
    assert text_data["ok"] is True
    assert text_data["title"] == "Captured Headline"
    assert text_data["words"] >= 120
    assert text_data["paragraphs"] == 3

    for bad_url in ("javascript:alert(1)", "data:text/html,<h1>x</h1>", "file:///etc/passwd"):
        bad = client.post(
            "/api/import/inspect",
            json={"html": SAMPLE_HTML, "source_url": bad_url},
            headers={"X-Diglota-Request": "1"},
        )
        assert bad.status_code == 400, bad_url

    both = client.post(
        "/api/import/inspect",
        json={"url": "https://example.com/a", "html": SAMPLE_HTML},
        headers={"X-Diglota-Request": "1"},
    )
    assert both.status_code == 400

    empty = client.post(
        "/api/import/inspect",
        json={},
        headers={"X-Diglota-Request": "1"},
    )
    assert empty.status_code == 400


def test_import_html_queues_job_skips_fetch_and_saves_to_library(ext_env, monkeypatch):
    application, client = ext_env

    class StubTutor:
        client = types.SimpleNamespace(model="stub-model", is_local=False, api_key="k")

    application.tutor = StubTutor()

    def forbidden_fetch(*_args, **_kwargs):
        raise AssertionError("fetch_url must not be called for HtmlSource")

    monkeypatch.setattr(ingest, "fetch_url", forbidden_fetch)
    monkeypatch.setattr(fetch, "fetch_url", forbidden_fetch)
    monkeypatch.setattr(
        ingest,
        "choose_focus_vocabulary",
        lambda *_a, **_k: [{"target": "el idioma", "gloss": "the language", "es": "el idioma", "en": "the language"}],
    )
    monkeypatch.setattr(
        ingest,
        "weave_chunk",
        lambda _tutor, *, chunk, **_k: ingest.WovenChunk(
            paragraphs=[
                "Reading **el idioma** (*the language*) every day builds lasting fluency. "
                "La memoria guarda cada palabra nueva cuando el contexto ayuda."
                for _ in [p for p in chunk.split("\n") if p.strip()]
            ]
        ),
    )
    monkeypatch.setattr(
        ingest,
        "build_anchors",
        lambda *_a, **_k: (
            [{"term": "el idioma", "gloss": "the language", "examples": ["El idioma crece con el uso."]}],
            [],
        ),
    )

    resp = client.post(
        "/api/import",
        json={
            "html": SAMPLE_HTML,
            "source_url": "https://example.com/steady-reading",
            "level": "B1",
            "ratio": 0.35,
            "weave": "phrases",
        },
        headers={"Origin": CHROME_ORIGIN, "X-Diglota-Request": "1"},
    )
    assert resp.status_code == 200
    assert resp.headers["access-control-allow-origin"] == CHROME_ORIGIN
    job_id = resp.json()["job_id"]

    deadline = time.monotonic() + 10.0
    job_data = None
    while time.monotonic() < deadline:
        poll = client.get(f"/api/jobs/{job_id}", headers={"Origin": CHROME_ORIGIN})
        assert poll.status_code == 200
        assert poll.headers["access-control-allow-origin"] == CHROME_ORIGIN
        job_data = poll.json()
        if job_data["status"] in (DONE, "failed", "cancelled"):
            break
        time.sleep(0.02)

    assert job_data is not None
    assert job_data["status"] == DONE, job_data
    slug = job_data["result"]["slug"]

    lib_resp = client.get("/api/library")
    assert lib_resp.status_code == 200
    slugs = [item["slug"] for item in lib_resp.json()["articles"]]
    assert slug in slugs


def test_status_reports_app_version_and_runtime_mode(tmp_path: Path):
    app_web, client_web = _build_env(tmp_path / "web", runtime_mode="web")
    try:
        data = client_web.get("/api/status").json()
        assert data["app"] == "diglota"
        assert data["version"] == APP_VERSION
        assert data["mode"] == "web"
    finally:
        client_web.close()
        app_web.jobs.stop()
        app_web.store.close()

    app_desktop, client_desktop = _build_env(tmp_path / "desktop", runtime_mode="desktop")
    try:
        data = client_desktop.get("/api/status").json()
        assert data["app"] == "diglota"
        assert data["version"] == APP_VERSION
        assert data["mode"] == "desktop"
    finally:
        client_desktop.close()
        app_desktop.jobs.stop()
        app_desktop.store.close()


def test_server_info_write_and_pid_guarded_remove(tmp_path: Path):
    info_path = tmp_path / "data" / "server.json"
    write_server_info(info_path, mode="web", host="127.0.0.1", port=8787)
    data = json.loads(info_path.read_text(encoding="utf-8"))
    assert data == {
        "app": "diglota",
        "version": APP_VERSION,
        "mode": "web",
        "url": "http://127.0.0.1:8787",
        "host": "127.0.0.1",
        "port": 8787,
        "pid": os.getpid(),
    }

    foreign = {**data, "pid": os.getpid() + 99999}
    info_path.write_text(json.dumps(foreign), encoding="utf-8")
    remove_server_info(info_path)
    assert info_path.exists()

    info_path.write_text(json.dumps(data), encoding="utf-8")
    remove_server_info(info_path)
    assert not info_path.exists()

    remove_server_info(info_path)
    info_path.write_text("{not valid json", encoding="utf-8")
    remove_server_info(info_path)
    assert info_path.exists()


def test_host_header_rejects_unicode_digits_and_whitespace(ext_env):
    import asyncio

    from app.api import _is_loopback_host

    application, _ = ext_env
    asgi_app = create_app(application)

    async def send_raw_host(raw_host: bytes) -> tuple[int, dict]:
        status = 0
        body_parts: list[bytes] = []
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/status",
            "raw_path": b"/api/status",
            "query_string": b"",
            "headers": [(b"host", raw_host)],
            "client": ("127.0.0.1", 12345),
            "server": ("127.0.0.1", 8787),
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body":
                body_parts.append(message.get("body", b""))

        await asgi_app(scope, receive, send)
        return status, json.loads(b"".join(body_parts).decode("utf-8"))

    for raw_bad in (b"127.0.0.1:\xb2", b"[::1]:\xb2", b"127.0.0.1\n", b"127.0.0.1 "):
        status, payload = asyncio.run(send_raw_host(raw_bad))
        assert status == 403, raw_bad
        assert payload["detail"] == "invalid host header"

    for bad in (
        "127.0.0.1:\xb2",
        "[::1]:\xb2",
        "127.0.0.1:\u0662",
        "[::1]:\u0662",
        "127.0.0.1\n",
        "127.0.0.1\r\n",
        "[::1]:8787\n",
        " 127.0.0.1 ",
    ):
        assert _is_loopback_host(bad) is False, repr(bad)


def test_import_inspect_rejects_malformed_ports_and_drops_unsafe_canonical(ext_env):
    _, client = ext_env
    for bad_url in (
        "http://example.com:99999/page",
        "http://example.com:0/page",
        "http://example.com:abc/page",
        "http://:80/no-host",
        "http://example.com/a\r\nb",
    ):
        resp = client.post(
            "/api/import/inspect",
            json={"html": SAMPLE_HTML, "source_url": bad_url},
            headers={"X-Diglota-Request": "1"},
        )
        assert resp.status_code == 400, bad_url

    xss_canonical_html = SAMPLE_HTML.replace(
        'href="https://example.com/steady-reading"',
        'href="javascript:alert(1)"',
    )
    resp = client.post(
        "/api/import/inspect",
        json={"html": xss_canonical_html},
        headers={"X-Diglota-Request": "1"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["canonical_url"] is None
    assert data["source_url"] is None


def test_server_info_formats_ipv6_and_wildcard_hosts(tmp_path: Path):
    info_path = tmp_path / "data" / "server.json"
    cases = [
        ("::1", "http://[::1]:8787"),
        ("[::1]", "http://[::1]:8787"),
        ("0.0.0.0", "http://127.0.0.1:8787"),
        ("::", "http://[::1]:8787"),
        ("localhost", "http://localhost:8787"),
    ]
    for host, expected_url in cases:
        write_server_info(info_path, mode="web", host=host, port=8787)
        data = json.loads(info_path.read_text(encoding="utf-8"))
        assert data["url"] == expected_url, host


def test_web_server_publishes_server_info_only_after_bind(tmp_path: Path):
    import asyncio
    import importlib.util
    import socket

    import uvicorn

    run_path = Path(__file__).resolve().parents[2] / "web" / "run.py"
    spec = importlib.util.spec_from_file_location("diglota_web_run", run_path)
    assert spec and spec.loader
    web_run = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(web_run)

    info_path = tmp_path / "server.json"
    existing = {"app": "diglota", "pid": 999999, "url": "http://127.0.0.1:8787", "port": 8787}
    info_path.write_text(json.dumps(existing), encoding="utf-8")

    async def noop_app(scope, receive, send):
        pass

    # Bind failure must not overwrite or delete another live server's server.json.
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    occupied_port = blocker.getsockname()[1]
    try:
        cfg = uvicorn.Config(noop_app, host="127.0.0.1", port=occupied_port, log_config=None)
        srv = web_run._DiglotaServer(cfg, server_file=info_path)
        with pytest.raises(SystemExit):
            asyncio.run(srv.serve())
        assert srv.published_server_info is False
        assert json.loads(info_path.read_text(encoding="utf-8")) == existing
    finally:
        blocker.close()

    # Successful bind on port 0 records the actual OS-assigned bound port.
    async def run_ephemeral():
        cfg_ok = uvicorn.Config(noop_app, host="127.0.0.1", port=0, log_config=None)
        srv_ok = web_run._DiglotaServer(cfg_ok, server_file=info_path)
        task = asyncio.create_task(srv_ok.serve())
        try:
            for _ in range(100):
                if srv_ok.started:
                    break
                await asyncio.sleep(0.02)
            assert srv_ok.started is True
            assert srv_ok.published_server_info is True
            written = json.loads(info_path.read_text(encoding="utf-8"))
            assert written["port"] > 0
            assert written["url"] == f"http://127.0.0.1:{written['port']}"
        finally:
            srv_ok.should_exit = True
            await task

    asyncio.run(run_ephemeral())

    # _bound_port() falls back to config.port when no sockets exist or getsockname() raises OSError
    cfg_fallback = uvicorn.Config(noop_app, host="127.0.0.1", port=9123, log_config=None)
    srv_fallback = web_run._DiglotaServer(cfg_fallback, server_file=info_path)
    assert srv_fallback._bound_port() == 9123

    class _BrokenSock:
        def getsockname(self):
            raise OSError("socket closed")

    class _FakeSrv:
        def __init__(self) -> None:
            self.sockets = [_BrokenSock()]

    srv_fallback.servers = [_FakeSrv()]
    assert srv_fallback._bound_port() == 9123


"""Wave 7B-1 contract tests: OpenAPI response models, uniform errors, bounds, 404 progress, facade parity, and UI 422 formatting."""

from __future__ import annotations

import inspect
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import server, transfer
from app.api import create_app, schemas
from app.api.routes import ROUTERS
from app.config import Settings
from app.fetch import FetchError
from app.llm import LLMClient, LLMError, LLMResult
from app.runtime import App

CSRF_HEADERS = {"X-Diglota-Request": "1"}

BINARY_OR_SSE_PATHS = frozenset({
    "/api/tts/speak",
    "/api/tts/test",
    "/api/export.csv",
    "/api/transfer/export/{slug}",
    "/api/jobs/stream",
    "/api/explain/stream",
    "/api/translate/stream",
})


@pytest.fixture()
def api_env(tmp_path: Path):
    settings = Settings(data_dir=tmp_path / "data")
    application = App(settings)
    application.library.refresh()
    fastapi_app = create_app(application)
    with TestClient(fastapi_app) as client:
        yield application, client


# ------------------------------------------------------ OpenAPI schema tests --


def test_every_json_route_has_pydantic_response_model_and_typed_openapi():
    """All JSON routes declare a Pydantic response_model; binary/SSE routes do not."""
    json_route_count = 0
    for router in ROUTERS:
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            if route.path in BINARY_OR_SSE_PATHS:
                assert route.response_model is None, (
                    f"Binary/SSE route {route.path} should not force a JSON response_model"
                )
            else:
                json_route_count += 1
                assert route.response_model is not None, f"Missing response_model on {route.path}"
                assert inspect.isclass(route.response_model) and issubclass(
                    route.response_model, BaseModel
                ), f"Expected Pydantic BaseModel response_model on {route.path}, got {route.response_model!r}"

    assert json_route_count >= 44

    openapi = create_app().openapi()
    paths = openapi["paths"]
    for path, methods in paths.items():
        if path == "/" or path in BINARY_OR_SSE_PATHS:
            continue
        for method, operation in methods.items():
            resp_200 = operation.get("responses", {}).get("200", {})
            json_schema = resp_200.get("content", {}).get("application/json", {}).get("schema", {})
            assert "$ref" in json_schema, (
                f"Untyped JSON response schema in OpenAPI for {method.upper()} {path}: {json_schema}"
            )


# --------------------------------------------------------- uniform error API --


def test_settings_test_returns_uniform_4xx_and_5xx_errors(api_env, monkeypatch: pytest.MonkeyPatch):
    _, client = api_env

    # Invalid URL -> 400
    bad_url = client.post(
        "/api/settings/test",
        json={"role": "default", "base_url": "ftp://example.com/v1", "model": "gpt-4o-mini"},
        headers=CSRF_HEADERS,
    )
    assert bad_url.status_code == 400
    assert "detail" in bad_url.json()

    # Missing base_url -> 400
    no_url = client.post(
        "/api/settings/test",
        json={"role": "default", "model": "gpt-4o-mini"},
        headers=CSRF_HEADERS,
    )
    assert no_url.status_code == 400
    assert "base URL" in no_url.json()["detail"]

    # Missing model -> 400
    no_model = client.post(
        "/api/settings/test",
        json={"role": "default", "base_url": "https://api.openai.com/v1", "api_key": "sk-test-1234"},
        headers=CSRF_HEADERS,
    )
    assert no_model.status_code == 400
    assert "model" in no_model.json()["detail"].lower()

    # Missing API key on remote endpoint -> 400
    no_key = client.post(
        "/api/settings/test",
        json={"role": "default", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
        headers=CSRF_HEADERS,
    )
    assert no_key.status_code == 400
    assert "API key" in no_key.json()["detail"]

    # Upstream 401/403/404/429 -> matching 4xx and secret redaction
    for upstream_code in (401, 403, 404, 429):
        def _raise_status(self, *_args, _code=upstream_code, **_kwargs):
            raise LLMError(f"upstream {_code} sk-top-secret-9999", status_code=_code, fatal=True)

        monkeypatch.setattr(LLMClient, "complete", _raise_status)
        resp = client.post(
            "/api/settings/test",
            json={
                "role": "default",
                "base_url": "https://api.openai.com/v1",
                "api_key": "sk-top-secret-9999",
                "model": "gpt-4o-mini",
            },
            headers=CSRF_HEADERS,
        )
        assert resp.status_code == upstream_code
        assert "detail" in resp.json()
        assert "sk-top-secret-9999" not in resp.json()["detail"]

    # Upstream 500 -> 502
    def _raise_500(self, *_args, **_kwargs):
        raise LLMError("upstream exploded with sk-top-secret-9999", status_code=500, fatal=False)

    monkeypatch.setattr(LLMClient, "complete", _raise_500)
    resp_502 = client.post(
        "/api/settings/test",
        json={
            "role": "default",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-top-secret-9999",
            "model": "gpt-4o-mini",
        },
        headers=CSRF_HEADERS,
    )
    assert resp_502.status_code == 502
    assert "sk-top-secret-9999" not in resp_502.json()["detail"]

    # Success -> 200 with SettingsTestResponse
    monkeypatch.setattr(
        LLMClient,
        "complete",
        lambda self, *_a, **_kw: LLMResult(text="OK", model=self.model, latency_ms=42),
    )
    ok_resp = client.post(
        "/api/settings/test",
        json={
            "role": "default",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-top-secret-9999",
            "model": "gpt-4o-mini",
        },
        headers=CSRF_HEADERS,
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json() == {
        "ok": True,
        "latency_ms": 42,
        "model": "gpt-4o-mini",
        "detail": "Connected in 42 ms",
    }


def test_transfer_inspect_returns_400_detail_on_invalid_and_200_on_valid(api_env):
    application, client = api_env

    for path in ("/api/transfer/inspect", "/api/share/inspect"):
        bad = client.post(path, json={"text": "Just plain prose, not a lesson."}, headers=CSRF_HEADERS)
        assert bad.status_code == 400
        assert "diglot lesson" in bad.json()["detail"]

        oversized = client.post(path, json={"text": "x" * (transfer.MAX_BYTES + 1024)}, headers=CSRF_HEADERS)
        assert oversized.status_code == 400
        assert "limit" in oversized.json()["detail"]

    # Valid shared lesson -> 200
    sample_entry = application.library.all()[0]
    shared_md = transfer.share_text(sample_entry.article, creator="Tester")
    good = client.post("/api/transfer/inspect", json={"text": shared_md}, headers=CSRF_HEADERS)
    assert good.status_code == 200
    payload = good.json()
    assert payload["ok"] is True
    assert payload["title"] == sample_entry.article.title


def test_import_inspect_preserves_structured_422_metadata(
    api_env, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    _, client = api_env

    def _boom(*_args, **_kwargs):
        raise FetchError("blocked by paywall", code="paywall", status_code=403, suggest_extension=True)

    monkeypatch.setattr("app.api.routes.imports.fetch_url", _boom)
    with caplog.at_level("WARNING", logger="diglot"):
        resp = client.post(
            "/api/import/inspect",
            json={"url": "https://example.com/article"},
            headers=CSRF_HEADERS,
        )
    assert resp.status_code == 422
    payload = resp.json()
    rid = resp.headers.get("X-Request-ID")
    assert rid and payload.get("request_id") == rid
    assert {k: v for k, v in payload.items() if k != "request_id"} == {
        "detail": "blocked by paywall",
        "code": "paywall",
        "status_code": 403,
        "suggest_extension": True,
    }
    assert any(
        rec.levelname == "WARNING" and "blocked by paywall" in rec.getMessage()
        for rec in caplog.records
    )


# -------------------------------------------- request bounds & 404 progress --


def test_request_schema_bounds_reject_invalid_payloads_with_422(api_env):
    _, client = api_env

    # Empty, whitespace-only, and oversized SaveWordBody.term -> 422
    for bad_term in ("", "   \t\n ", "a" * 201):
        resp = client.post("/api/word/save", json={"term": bad_term}, headers=CSRF_HEADERS)
        assert resp.status_code == 422, f"Expected 422 for term={bad_term!r}"
        assert isinstance(resp.json()["detail"], list)

    # Oversized gloss -> 422
    oversized_gloss = client.post(
        "/api/word/save",
        json={"term": "hola", "gloss": "x" * 1001},
        headers=CSRF_HEADERS,
    )
    assert oversized_gloss.status_code == 422

    # Out-of-bounds ProgressBody.position -> 422
    slug = client.get("/api/library").json()["articles"][0]["slug"]
    bad_pos = client.post(
        f"/api/article/{slug}/progress",
        json={"position": 1.5, "seconds": 10},
        headers=CSRF_HEADERS,
    )
    assert bad_pos.status_code == 422

    # Negative ReviewBody.elapsed_ms -> 422
    bad_review = client.post(
        "/api/review/1",
        json={"rating": "good", "elapsed_ms": -5},
        headers=CSRF_HEADERS,
    )
    assert bad_review.status_code == 422

    # Non-positive UndoReviewBody.review_id -> 422
    bad_undo = client.post(
        "/api/review/undo",
        json={"review_id": 0},
        headers=CSRF_HEADERS,
    )
    assert bad_undo.status_code == 422


def test_article_progress_rejects_missing_slug_with_404_and_no_orphan_rows(api_env):
    application, client = api_env

    resp = client.post(
        "/api/article/nonexistent-slug-xyz/progress",
        json={"position": 0.5, "seconds": 30, "completed": True},
        headers=CSRF_HEADERS,
    )
    assert resp.status_code == 404
    assert "no article" in resp.json()["detail"]

    progress_rows = application.store.conn.execute(
        "SELECT COUNT(*) FROM article_progress WHERE slug = ?",
        ("nonexistent-slug-xyz",),
    ).fetchone()[0]
    event_rows = application.store.conn.execute(
        "SELECT COUNT(*) FROM events WHERE slug = ?",
        ("nonexistent-slug-xyz",),
    ).fetchone()[0]
    assert progress_rows == 0
    assert event_rows == 0


# -------------------------------------------------- server.py facade parity --


def test_server_facade_exports_all_active_route_handlers_and_request_schemas():
    route_handlers = {
        route.endpoint.__name__
        for router in ROUTERS
        for route in router.routes
        if isinstance(route, APIRoute)
    }
    request_schemas = {
        name
        for name, obj in inspect.getmembers(schemas, inspect.isclass)
        if issubclass(obj, BaseModel)
        and obj is not BaseModel
        and obj.__module__ == schemas.__name__
        and name.endswith("Body")
    }
    request_schemas.add("SettingsPatch")

    server_all = set(server.__all__)
    missing_handlers = sorted(route_handlers - server_all)
    missing_schemas = sorted(request_schemas - server_all)
    assert missing_handlers == [], f"Missing route handlers in server.__all__: {missing_handlers}"
    assert missing_schemas == [], f"Missing request schemas in server.__all__: {missing_schemas}"

    for name in sorted(route_handlers | request_schemas):
        assert hasattr(server, name), f"server.{name} is not defined"


# -------------------------------------------- UI 422 error message formatting --


def test_api_js_formats_fastapi_422_detail_arrays_into_readable_text():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")

    root = Path(__file__).resolve().parents[3]
    api_js_url = (root / "packages" / "ui" / "static" / "js" / "lib" / "api.js").as_uri()
    script = f"""
import {{ createApiClient }} from {json.dumps(api_js_url)};

const client = createApiClient({{
  fetchImpl: async () => ({{
    ok: false,
    status: 422,
    text: async () => JSON.stringify({{
      detail: [
        {{ type: 'string_too_short', loc: ['body', 'term'], msg: 'String should have at least 1 character' }},
        {{ type: 'value_error', loc: ['body', 'gloss'], msg: 'Value error, gloss is invalid' }}
      ]
    }})
  }})
}});

let message = '';
try {{
  await client('/api/word/save', {{ method: 'POST', body: {{ term: '' }} }});
}} catch (err) {{
  message = err.message;
}}

if (!message.includes('term: String should have at least 1 character')) {{
  console.error('Unexpected 422 message:', message);
  process.exit(1);
}}
if (!message.includes('gloss: gloss is invalid')) {{
  console.error('Expected Value error prefix stripped:', message);
  process.exit(1);
}}
if (message.startsWith('[') || message.includes('{{"type"')) {{
  console.error('Message still looks like raw JSON:', message);
  process.exit(1);
}}
console.log('OK:', message);
"""
    proc = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=False, timeout=30)
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


# -------------------------------------------- Wave 13C contract & correlation --


def test_wave13c_query_bounds_and_body_validators_return_422(api_env):
    _, client = api_env

    for bad_path in (
        "/api/lookups?minimum=0",
        "/api/lookups?minimum=-3",
        "/api/lookups?minimum=1001",
        "/api/review?limit=0",
        "/api/review?limit=-1",
        "/api/review?limit=201",
        "/api/review?new=-1",
        "/api/review?new=9999",
    ):
        resp = client.get(bad_path)
        assert resp.status_code == 422, f"Expected 422 for {bad_path}, got {resp.status_code}"
        body = resp.json()
        assert isinstance(body.get("detail"), list)
        assert body.get("request_id") == resp.headers.get("X-Request-ID")

    for bad_cloze in (
        {"word": "", "sentence": "Hola mundo."},
        {"word": "   ", "sentence": "Hola mundo."},
        {"word": "hola", "sentence": ""},
        {"word": "hola", "sentence": " \t\n "},
    ):
        resp = client.post("/api/review/cloze", json=bad_cloze, headers=CSRF_HEADERS)
        assert resp.status_code == 422, f"Expected 422 for {bad_cloze!r}"
        assert isinstance(resp.json().get("detail"), list)

    for bad_extract in (
        {"filename": "", "content_base64": "aGVsbG8="},
        {"filename": "   ", "content_base64": "aGVsbG8="},
        {"filename": "note.txt", "content_base64": ""},
        {"filename": "note.txt", "content_base64": "   "},
    ):
        resp = client.post("/api/import/extract", json=bad_extract, headers=CSRF_HEADERS)
        assert resp.status_code == 422, f"Expected 422 for {bad_extract!r}"
        assert isinstance(resp.json().get("detail"), list)


def test_wave13c_no_extra_allow_on_core_response_schemas():
    extra_allow_models: list[str] = []
    for name, obj in inspect.getmembers(schemas, inspect.isclass):
        if issubclass(obj, BaseModel) and obj is not BaseModel and obj.__module__ == schemas.__name__:
            if obj.model_config.get("extra") == "allow":
                extra_allow_models.append(name)
    assert extra_allow_models == [], f"Unexpected extra='allow' schemas: {extra_allow_models}"
    for field_name in ("es", "en", "count", "reading", "hanja"):
        assert field_name in schemas.FocusPairItem.model_fields


def test_wave13c_http_exception_csrf_tts_and_settings_error_correlation(
    api_env, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    from app.tts import TTSError

    application, client = api_env

    # 1. Missing article 404 -> request_id in body & header + WARNING log
    caplog.clear()
    with caplog.at_level("WARNING", logger="diglot"):
        r404 = client.get("/api/article/does-not-exist-slug")
    assert r404.status_code == 404
    rid404 = r404.headers.get("X-Request-ID")
    assert rid404 and r404.json().get("request_id") == rid404
    assert any(rec.levelname == "WARNING" and "/api/article/does-not-exist-slug" in rec.getMessage() for rec in caplog.records)

    # 2. CSRF 403 -> request_id in body & header + WARNING log
    caplog.clear()
    with caplog.at_level("WARNING", logger="diglot"):
        r403 = client.post(
            "/api/word/save",
            json={"term": "hola"},
            headers={"Origin": "https://evil.example"},
        )
    assert r403.status_code == 403
    rid403 = r403.headers.get("X-Request-ID")
    assert rid403 and r403.json().get("request_id") == rid403
    assert any(rec.levelname == "WARNING" and "403" in rec.getMessage() for rec in caplog.records)

    # 3. Extension CORS exposes X-Request-ID
    ext_origin = "chrome-extension://" + "a" * 32
    r_ext = client.get("/api/status", headers={"Origin": ext_origin})
    assert r_ext.status_code == 200
    assert r_ext.headers.get("Access-Control-Expose-Headers") == "X-Request-ID"

    # 4. TTSError in /api/tts/speak and /api/tts/test -> tts_error_handler (ERROR log + request_id)
    application.settings.update_saved({
        "tts_provider": "openai_compat",
        "tts_base_url": "http://127.0.0.1:8880/v1",
        "tts_model": "kokoro",
    })
    monkeypatch.setattr(
        "app.api.routes.tts.synthesize_speech",
        lambda **_kw: (_ for _ in ()).throw(TTSError("upstream synth boom", status_code=502)),
    )
    for path, payload in (
        ("/api/tts/speak", {"text": "hola"}),
        ("/api/tts/test", {"provider": "openai_compat", "base_url": "http://127.0.0.1:8880/v1", "text": "hola"}),
    ):
        caplog.clear()
        with caplog.at_level("ERROR", logger="diglot"):
            r_tts = client.post(path, json=payload, headers=CSRF_HEADERS)
        assert r_tts.status_code == 502
        rid_tts = r_tts.headers.get("X-Request-ID")
        assert rid_tts and r_tts.json().get("request_id") == rid_tts
        assert any(rec.levelname == "ERROR" and "TTS error" in rec.getMessage() for rec in caplog.records)

    # 5. test_settings logs sanitized probe failures without leaking API keys
    secret_key = "sk-super-secret-probe-9876"
    monkeypatch.setattr(
        LLMClient,
        "complete",
        lambda self, *_a, **_kw: (_ for _ in ()).throw(LLMError(f"boom {secret_key}", status_code=500)),
    )
    caplog.clear()
    with caplog.at_level("WARNING", logger="diglot"):
        r_probe = client.post(
            "/api/settings/test",
            json={
                "role": "default",
                "base_url": "https://api.openai.com/v1",
                "api_key": secret_key,
                "model": "gpt-4o-mini",
            },
            headers=CSRF_HEADERS,
        )
    assert r_probe.status_code == 502
    assert secret_key not in r_probe.json()["detail"]
    probe_logs = [rec.getMessage() for rec in caplog.records if "probe" in rec.getMessage().lower()]
    assert probe_logs, "Expected sanitized probe failure log"
    assert all(secret_key not in msg for msg in probe_logs)


def test_wave13c_job_manager_propagates_request_id_and_persists_in_meta(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    import threading

    from app.jobs import JobManager
    from app.logging_setup import RequestIdFilter, get_request_id, reset_request_id, set_request_id
    from app.store import Store

    store = Store(tmp_path / "jobs.db")
    manager = JobManager(workers=1, store=store)
    captured_rids: list[str] = []
    done_ev = threading.Event()
    fail_ev = threading.Event()

    rid_filter = RequestIdFilter()
    caplog.handler.addFilter(rid_filter)
    try:
        tok = set_request_id("req-abc123")
        try:
            job_ok = manager.submit(
                kind="import",
                title="Correlated Job",
                work=lambda _ctx: (captured_rids.append(get_request_id()), done_ev.set(), {"ok": True})[2],
            )
            assert job_ok.request_id == "req-abc123"
            assert done_ev.wait(timeout=5.0)
            assert captured_rids == [f"req-abc123:job:{job_ok.id}"]

            def _failing_work(_ctx):
                try:
                    raise RuntimeError("worker kaboom")
                finally:
                    fail_ev.set()

            with caplog.at_level("ERROR", logger="diglot.jobs"):
                job_fail = manager.submit(kind="import", title="Failing Job", work=_failing_work)
                assert fail_ev.wait(timeout=5.0)
        finally:
            reset_request_id(tok)

        # Wait briefly for _finish to persist
        for _ in range(50):
            if not manager.get(job_fail.id).running:  # type: ignore[union-attr]
                break
            import time

            time.sleep(0.02)

        assert any(
            getattr(rec, "request_id", None) == f"req-abc123:job:{job_fail.id}"
            and "worker kaboom" in (rec.exc_text or str(rec.exc_info))
            for rec in caplog.records
        )
        # Verify request_id persisted in jobs.meta
        saved_jobs = {item["id"]: item for item in store.list_jobs(limit=10)}
        assert saved_jobs[job_ok.id].get("request_id") == "req-abc123"
        assert saved_jobs[job_fail.id].get("request_id") == "req-abc123"
        # Verify worker context resets cleanly after job finishes
        next_ev = threading.Event()
        uncorrelated_rids: list[str] = []
        job_plain = manager.submit(
            kind="import",
            title="Plain Job",
            work=lambda _ctx: (uncorrelated_rids.append(get_request_id()), next_ev.set(), {"ok": True})[2],
        )
        assert next_ev.wait(timeout=5.0)
        assert uncorrelated_rids == [f"job:{job_plain.id}"]
    finally:
        caplog.handler.removeFilter(rid_filter)
        manager.stop()
        store.close()


def test_wave13c_api_js_and_diag_js_preserve_request_id():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")

    root = Path(__file__).resolve().parents[3]
    api_js_url = (root / "packages" / "ui" / "static" / "js" / "lib" / "api.js").as_uri()
    diag_js_url = (root / "packages" / "ui" / "static" / "js" / "lib" / "diag.js").as_uri()
    script = f"""
import assert from 'node:assert/strict';
import {{ createApiClient }} from {json.dumps(api_js_url)};
import {{ clearRecentErrors, getRecentErrors, logError }} from {json.dumps(diag_js_url)};

const origError = console.error;
console.error = () => {{}};
try {{
  clearRecentErrors();

  // 1. Body request_id takes precedence
  const clientBody = createApiClient({{
    fetchImpl: async () => ({{
      ok: false,
      status: 404,
      headers: new Headers({{ 'X-Request-ID': 'hdr-001' }}),
      text: async () => JSON.stringify({{ detail: 'not found', request_id: 'body-123' }}),
    }}),
  }});
  let err1 = null;
  try {{ await clientBody('/api/article/missing'); }} catch (e) {{ err1 = e; }}
  assert.equal(err1.requestId, 'body-123');
  logError('test', 'Failed request', err1);

  // 2. Falls back to X-Request-ID header when body omits request_id
  const clientHeader = createApiClient({{
    fetchImpl: async () => ({{
      ok: false,
      status: 502,
      headers: new Headers({{ 'X-Request-ID': 'hdr-456' }}),
      text: async () => JSON.stringify({{ detail: 'bad gateway' }}),
    }}),
  }});
  let err2 = null;
  try {{ await clientHeader('/api/tts/speak'); }} catch (e) {{ err2 = e; }}
  assert.equal(err2.requestId, 'hdr-456');
  logError('test', 'Failed request 2', err2);

  const recent = getRecentErrors();
  assert.equal(recent.length, 2);
  assert.equal(recent[0].error.requestId, 'body-123');
  assert.equal(recent[1].error.requestId, 'hdr-456');
}} finally {{
  console.error = origError;
}}
console.log('OK: requestId preserved');
"""
    proc = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=False, timeout=30)
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


def test_save_word_context_runs_forbids_extra_fields(api_env):
    _, client = api_env
    res = client.post(
        "/api/word/save",
        json={
            "term": "caminar",
            "gloss": "to walk",
            "context_runs": [{"role": "target", "text": "caminar", "unexpected": 1}],
        },
        headers=CSRF_HEADERS,
    )
    assert res.status_code == 422
    body = res.json()
    assert isinstance(body.get("detail"), list)
    assert any(err.get("type") == "extra_forbidden" for err in body["detail"])


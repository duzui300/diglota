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

from app import diglot, server, transfer  # noqa: E402
from app.api import create_app, schemas  # noqa: E402
from app.api.routes import ROUTERS  # noqa: E402
from app.config import Settings  # noqa: E402
from app.fetch import FetchError  # noqa: E402
from app.llm import LLMClient, LLMError, LLMResult  # noqa: E402
from app.runtime import App  # noqa: E402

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


def test_import_inspect_preserves_structured_422_metadata(api_env, monkeypatch: pytest.MonkeyPatch):
    _, client = api_env

    def _boom(*_args, **_kwargs):
        raise FetchError("blocked by paywall", code="paywall", status_code=403, suggest_extension=True)

    monkeypatch.setattr("app.api.routes.imports.fetch_url", _boom)
    resp = client.post(
        "/api/import/inspect",
        json={"url": "https://example.com/article"},
        headers=CSRF_HEADERS,
    )
    assert resp.status_code == 422
    assert resp.json() == {
        "detail": "blocked by paywall",
        "code": "paywall",
        "status_code": 403,
        "suggest_extension": True,
    }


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
    proc = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"

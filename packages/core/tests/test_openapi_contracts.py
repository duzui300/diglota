"""OpenAPI contract, strict request schema, parameter bounds, and unified error tests."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api import create_app
from app.api import errors as api_errors
from app.api.routes import imports as import_routes
from app.config import Settings
from app.fetch import FetchError
from app.llm import LLMClient
from app.runtime import App
from app.tutor import Tutor

CSRF_HEADERS = {"X-Diglota-Request": "1"}

EXPECTED_DOMAIN_TAGS = frozenset({
    "system",
    "library",
    "vocabulary",
    "exercises",
    "imports",
    "jobs",
    "tts",
})

EXPECTED_NON_JSON_MEDIA_TYPES: dict[tuple[str, str], str] = {
    ("post", "/api/explain/stream"): "text/event-stream",
    ("post", "/api/translate/stream"): "text/event-stream",
    ("get", "/api/jobs/stream"): "text/event-stream",
    ("get", "/api/export.csv"): "text/csv",
    ("get", "/api/transfer/export/{slug}"): "text/markdown",
    ("post", "/api/tts/speak"): "audio/mpeg",
    ("post", "/api/tts/test"): "audio/mpeg",
}

EXPECTED_REQUEST_BODY_MODELS = frozenset({
    "ClozeBody",
    "ExplainBody",
    "ExtractFileBody",
    "ImportBody",
    "ImportPairBody",
    "InspectBody",
    "LookupWordBody",
    "PreviewBody",
    "ProgressBody",
    "ReviewBody",
    "SaveWordBody",
    "SettingsBody",
    "ShareBody",
    "TTSSpeakBody",
    "TTSTestBody",
    "TTSVoicesProbeBody",
    "TestSettingsBody",
    "TranslateBody",
    "UndoReviewBody",
    "UpdateWordBody",
})


@pytest.fixture()
def contract_env(tmp_path: Path) -> Iterator[tuple[App, TestClient]]:
    settings = Settings(data_dir=tmp_path / "data")
    application = App(settings)
    application.library.refresh()
    fastapi_app = create_app(application)
    with TestClient(fastapi_app) as client:
        yield application, client


def _find_untyped_object_fields(
    schema: Any,
    *,
    path: str,
    findings: list[str],
) -> None:
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            has_props = bool(schema.get("properties"))
            addl = schema.get("additionalProperties")
            if not has_props and (addl is None or addl is True or addl == {}):
                findings.append(path)
        for key, value in schema.items():
            if key in ("properties", "additionalProperties", "items", "anyOf", "oneOf", "allOf"):
                _find_untyped_object_fields(value, path=f"{path}.{key}", findings=findings)
    elif isinstance(schema, list):
        for idx, item in enumerate(schema):
            _find_untyped_object_fields(item, path=f"{path}[{idx}]", findings=findings)


def test_openapi_tags_non_json_media_types_strict_requests_and_typed_responses() -> None:
    openapi = create_app().openapi()
    paths = openapi["paths"]

    # 1. GET / is excluded from OpenAPI
    assert "/" not in paths

    # 2. All operations carry one of the 7 domain tags
    seen_tags: set[str] = set()
    operation_count = 0
    for path, methods in paths.items():
        for method, operation in methods.items():
            operation_count += 1
            tags = operation.get("tags") or []
            assert len(tags) == 1, f"Expected single domain tag on {method.upper()} {path}, got {tags!r}"
            assert tags[0] in EXPECTED_DOMAIN_TAGS, f"Unexpected tag {tags[0]!r} on {method.upper()} {path}"
            seen_tags.add(tags[0])

    assert operation_count == 52
    assert seen_tags == EXPECTED_DOMAIN_TAGS

    # 3. All 7 non-JSON routes declare exact media types and never advertise 200 application/json {}
    for (method, path), expected_media in EXPECTED_NON_JSON_MEDIA_TYPES.items():
        content = paths[path][method]["responses"]["200"].get("content", {})
        assert "application/json" not in content, (
            f"Non-JSON route {method.upper()} {path} still advertises application/json: {content}"
        )
        assert expected_media in content, (
            f"Non-JSON route {method.upper()} {path} missing {expected_media}: {content}"
        )

    # 4. All 20 request body models set additionalProperties: false
    components = openapi["components"]["schemas"]
    discovered_request_models: set[str] = set()
    for methods in paths.values():
        for operation in methods.values():
            rb = operation.get("requestBody", {})
            ref = rb.get("content", {}).get("application/json", {}).get("schema", {}).get("$ref")
            if ref:
                discovered_request_models.add(ref.split("/")[-1])

    assert discovered_request_models == EXPECTED_REQUEST_BODY_MODELS
    for model_name in sorted(EXPECTED_REQUEST_BODY_MODELS):
        model_schema = components[model_name]
        assert model_schema.get("additionalProperties") is False, (
            f"Request model {model_name} must set additionalProperties=false"
        )

    # 5. Zero untyped dict[str, Any] response fields in OpenAPI schemas
    untyped_findings: list[str] = []
    for schema_name, schema_def in components.items():
        if schema_name in ("HTTPValidationError", "ValidationError"):
            continue
        _find_untyped_object_fields(schema_def, path=schema_name, findings=untyped_findings)
    assert untyped_findings == [], f"Found untyped object schemas in OpenAPI: {untyped_findings}"


def test_unknown_request_keys_rejected_with_422(contract_env: tuple[App, TestClient]) -> None:
    _, client = contract_env
    saved = client.post(
        "/api/word/save",
        json={"term": "hablar", "gloss": "to speak"},
        headers=CSRF_HEADERS,
    )
    assert saved.status_code == 200
    word_id = saved.json()["word"]["id"]

    # Mistyped key on PATCH /api/word/{word_id} returns 422 instead of silent no-op
    bad_patch = client.patch(
        f"/api/word/{word_id}",
        json={"lemma": "hablar"},
        headers=CSRF_HEADERS,
    )
    assert bad_patch.status_code == 422
    assert isinstance(bad_patch.json()["detail"], list)
    assert bad_patch.json()["request_id"] == bad_patch.headers.get("X-Request-ID")

    # Representative unknown keys on other routers
    for path, payload in (
        ("/api/settings", {"unknown_key": "value"}),
        ("/api/word/save", {"term": "casa", "bogus": 1}),
        ("/api/explain", {"text": "hola", "extra_field": True}),
        ("/api/import/preview", {"level": "B1", "unexpected": "x"}),
        ("/api/tts/speak", {"text": "hola", "extra_param": 123}),
    ):
        resp = client.post(path, json=payload, headers=CSRF_HEADERS)
        assert resp.status_code == 422, f"Expected 422 for {path} with extra key, got {resp.status_code}"
        assert resp.json()["request_id"] == resp.headers.get("X-Request-ID")


def test_query_and_path_bounds_rejected_with_422(contract_env: tuple[App, TestClient]) -> None:
    application, client = contract_env
    slug = application.library.all()[0].article.slug

    for bad_get in (
        "/api/words?limit=0",
        "/api/words?limit=2001",
        "/api/words?offset=-1",
        "/api/words?offset=100001",
        f"/api/words?search={'a' * 201}",
        "/api/words?stage=invalid",
        "/api/words?sort=invalid",
        f"/api/glossary?slug={'a' * 201}",
        f"/api/transfer/export/{slug}?creator={'a' * 201}",
    ):
        resp = client.get(bad_get)
        assert resp.status_code == 422, f"Expected 422 for GET {bad_get}, got {resp.status_code}"
        assert resp.json()["request_id"] == resp.headers.get("X-Request-ID")

    assert client.patch("/api/word/0", json={"gloss": "x"}, headers=CSRF_HEADERS).status_code == 422
    assert client.delete("/api/word/0", headers=CSRF_HEADERS).status_code == 422
    assert client.delete("/api/word/-5", headers=CSRF_HEADERS).status_code == 422
    assert client.post("/api/review/0", json={"rating": "good"}, headers=CSRF_HEADERS).status_code == 422


def test_whitespace_only_inputs_return_422(contract_env: tuple[App, TestClient]) -> None:
    application, client = contract_env
    application.tutor = Tutor(LLMClient("http://localhost:1/v1", "k", "m"))

    for path, payload in (
        ("/api/word/lookup", {"term": "   \t\n "}),
        ("/api/explain", {"text": "   \t\n "}),
        ("/api/translate", {"text": "   \t\n "}),
        ("/api/explain/stream", {"text": "   \t\n "}),
        ("/api/translate/stream", {"text": "   \t\n "}),
    ):
        resp = client.post(path, json=payload, headers=CSRF_HEADERS)
        assert resp.status_code == 422, f"Expected 422 for whitespace on {path}, got {resp.status_code}"
        assert isinstance(resp.json()["detail"], list)
        assert resp.json()["request_id"] == resp.headers.get("X-Request-ID")


def test_unknown_language_pair_returns_422_everywhere(contract_env: tuple[App, TestClient]) -> None:
    application, client = contract_env
    application.tutor = Tutor(LLMClient("http://localhost:1/v1", "k", "m"))

    for path, payload in (
        ("/api/import", {"text": "Hello world paragraph for testing.", "language_pair": "en-zz"}),
        ("/api/settings", {"active_pair": "en-zz"}),
        ("/api/import/pair", {"active_pair": "en-zz"}),
    ):
        resp = client.post(path, json=payload, headers=CSRF_HEADERS)
        assert resp.status_code == 422, f"Expected 422 for unknown language_pair on {path}, got {resp.status_code}"
        assert "unknown language pair" in str(resp.json()["detail"]).lower()
        assert resp.json()["request_id"] == resp.headers.get("X-Request-ID")


def test_delete_missing_word_returns_404(contract_env: tuple[App, TestClient]) -> None:
    _, client = contract_env
    resp = client.delete("/api/word/999999", headers=CSRF_HEADERS)
    assert resp.status_code == 404
    payload = resp.json()
    assert "999999" in payload["detail"]
    assert payload["request_id"] == resp.headers.get("X-Request-ID")


def test_import_inspect_fetch_error_delegates_to_error_json_response(
    contract_env: tuple[App, TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, client = contract_env
    calls: list[dict[str, Any]] = []
    real_helper = api_errors.error_json_response

    def _spy(request: Any, **kwargs: Any) -> Any:
        calls.append({"request": request, **kwargs})
        return real_helper(request, **kwargs)

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise FetchError("blocked by paywall", code="paywall", status_code=403, suggest_extension=True)

    monkeypatch.setattr(import_routes, "error_json_response", _spy)
    monkeypatch.setattr(import_routes, "fetch_url", _boom)

    resp = client.post(
        "/api/import/inspect",
        json={"url": "https://example.com/article"},
        headers=CSRF_HEADERS,
    )
    assert resp.status_code == 422
    assert len(calls) == 1
    assert calls[0]["request"] is not None
    rid = resp.headers.get("X-Request-ID")
    assert rid
    assert resp.json() == {
        "detail": "blocked by paywall",
        "request_id": rid,
        "code": "paywall",
        "status_code": 403,
        "suggest_extension": True,
    }

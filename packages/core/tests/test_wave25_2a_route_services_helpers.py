"""Unit tests for Wave 25.2a: extracted vocabulary services and shared API helpers."""

from __future__ import annotations

import ast
import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import services, vocab
from app.api import create_app
from app.api.deps import validate_language_pair
from app.api.probes import ProbeCredentials, resolve_probe_credentials, resolve_probe_credentials_status
from app.cache_keys import cache_key
from app.config import Settings
from app.diglot import Article, Block, Span
from app.languages import deterministic_ipa, get_pair
from app.llm import LLMError
from app.runtime import App
from app.services import article_ipa_map, resolve_review_cloze
from app.services.vocabulary import _CLOZE_MISS_TTL_SECONDS
from app.store import Store
from app.tutor import ClozeOutcome

REPO_ROOT = Path(__file__).resolve().parents[3]
CSRF_HEADERS = {"X-Diglota-Request": "1"}


def _make_app_client(tmp_path: Path) -> tuple[App, TestClient]:
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(corpus_dir=corpus_dir, data_dir=tmp_path / "data")
    application = App(settings)
    application.library.refresh()
    client = TestClient(create_app(application), headers=CSRF_HEADERS)
    return application, client


# ------------------------------------------------------------------ static boundaries --


def test_tts_route_does_not_import_url_helpers_directly() -> None:
    path = REPO_ROOT / "packages" / "core" / "app" / "api" / "routes" / "tts.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    forbidden = {"is_local_base_url", "url_origin", "validate_base_url"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.rsplit(".", 1)[-1])
    assert imported.isdisjoint(forbidden), f"Direct URL helpers still imported in tts.py: {imported & forbidden}"


def test_vocabulary_service_has_no_fastapi_imports_and_is_exported() -> None:
    vocab_pkg_dir = REPO_ROOT / "packages" / "core" / "app" / "services" / "vocabulary"
    py_files = sorted(vocab_pkg_dir.glob("*.py"))
    assert len(py_files) >= 5, f"Expected vocabulary package submodules under {vocab_pkg_dir}, found {py_files}"
    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("fastapi"), f"{path.name} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert not mod.startswith("fastapi"), f"{path.name} imports from {mod}"
                assert all(alias.name != "HTTPException" for alias in node.names)

    assert services.article_ipa_map is article_ipa_map
    assert services.resolve_review_cloze is resolve_review_cloze
    assert _CLOZE_MISS_TTL_SECONDS == 86_400


# ------------------------------------------------------------------ probes.py --


def test_resolve_probe_credentials_status_modes_and_edge_cases() -> None:
    # Trailing-slash normalization + same-origin key inheritance
    same_origin = resolve_probe_credentials_status(
        raw_url="https://api.example.com/v1///",
        raw_key="   ",
        saved_base_url="https://api.example.com/v1",
        saved_api_key="sk-saved",
        strip_trailing_slash=True,
    )
    assert same_origin == ProbeCredentials(
        base_url="https://api.example.com/v1",
        api_key="sk-saved",
        ready=True,
    )

    # Fallback URL used when raw_url is blank; cross-origin suppresses saved key and returns ready=False
    cross_origin = resolve_probe_credentials_status(
        raw_url=" ",
        raw_key="",
        saved_base_url="https://saved.example.com/v1",
        saved_api_key="sk-saved",
        fallback_base_url="https://preset.example.com/v1/",
        strip_trailing_slash=True,
    )
    assert cross_origin == ProbeCredentials(
        base_url="https://preset.example.com/v1",
        api_key="",
        ready=False,
    )

    # Local endpoint is ready without an API key
    local_res = resolve_probe_credentials_status(
        raw_url="http://localhost:8880/v1/",
        raw_key="",
        saved_base_url="",
        saved_api_key="",
        strip_trailing_slash=True,
    )
    assert local_res == ProbeCredentials(
        base_url="http://localhost:8880/v1",
        api_key="",
        ready=True,
    )

    # Empty URL without fallback returns ready=False without raising
    empty_res = resolve_probe_credentials_status(
        raw_url="",
        raw_key="",
        saved_base_url="",
        saved_api_key="",
    )
    assert empty_res == ProbeCredentials(base_url="", api_key="", ready=False)

    # Invalid URL raises HTTP 400
    with pytest.raises(HTTPException) as bad_url:
        resolve_probe_credentials_status(
            raw_url="ftp://invalid.example.com",
            raw_key="sk-x",
            saved_base_url="",
            saved_api_key="",
        )
    assert bad_url.value.status_code == 400

    # Raising wrapper raises configured missing-URL detail
    with pytest.raises(HTTPException) as missing_url:
        resolve_probe_credentials(
            raw_url="",
            raw_key="",
            saved_base_url="",
            saved_api_key="",
            missing_url_detail="need url",
            missing_key_detail="need key",
        )
    assert missing_url.value.status_code == 400
    assert missing_url.value.detail == "need url"


def test_tts_voices_probe_preserves_browser_preset_invalid_url_and_not_ready(tmp_path: Path) -> None:
    application, client = _make_app_client(tmp_path)
    try:
        # Invalid URL -> HTTP 400
        bad = client.post(
            "/api/tts/voices/probe",
            json={"provider": "openai", "base_url": "ftp://bad.example.com"},
        )
        assert bad.status_code == 400

        # Browser provider -> HTTP 200 ready=True
        browser = client.post("/api/tts/voices/probe", json={"provider": "browser_neural"})
        assert browser.status_code == 200
        assert browser.json()["provider"] == "browser_neural"
        assert browser.json()["ready"] is True

        # Remote preset with no key -> HTTP 200 ready=False
        no_key = client.post("/api/tts/voices/probe", json={"provider": "openai", "base_url": ""})
        assert no_key.status_code == 200
        assert no_key.json()["ready"] is False
        assert no_key.json()["error"] == "TTS API key is required for non-local endpoints."

        # Custom provider with no URL -> HTTP 200 ready=False missing URL message
        no_url = client.post("/api/tts/voices/probe", json={"provider": "openai_compat", "base_url": ""})
        assert no_url.status_code == 200
        assert no_url.json()["ready"] is False
        assert no_url.json()["error"] == "Enter a TTS API base URL first."
    finally:
        client.close()
        application.store.close()


# ------------------------------------------------------------------ deps.py validate_language_pair --


def test_validate_language_pair_direct_and_route_parity(tmp_path: Path) -> None:
    assert validate_language_pair("  EN-ES ") == "en-es"
    assert validate_language_pair("   ", allow_empty=True) == ""

    with pytest.raises(HTTPException) as empty_err:
        validate_language_pair("   ", allow_empty=False)
    assert empty_err.value.status_code == 422

    with pytest.raises(HTTPException) as same_err:
        validate_language_pair("es-es")
    assert same_err.value.status_code == 400
    assert "base and target language must differ" in str(same_err.value.detail)

    with pytest.raises(HTTPException) as unknown_err:
        validate_language_pair("en-zz")
    assert unknown_err.value.status_code == 422
    assert "unknown language pair 'en-zz'" in str(unknown_err.value.detail)

    # Verify identical status codes and detail messages across /api/import/pair and /api/settings
    application, client = _make_app_client(tmp_path)
    try:
        for pair_val, expected_status in (("es-es", 400), ("en-zz", 422)):
            r_import = client.post("/api/import/pair", json={"active_pair": pair_val})
            r_settings = client.post("/api/settings", json={"active_pair": pair_val})
            assert r_import.status_code == expected_status
            assert r_settings.status_code == expected_status
            assert r_import.json()["detail"] == r_settings.json()["detail"]
    finally:
        client.close()
        application.store.close()


# ------------------------------------------------------------------ share inspection fallback --


def test_inspect_and_import_share_use_consistent_fallback_error(tmp_path: Path) -> None:
    application, client = _make_app_client(tmp_path)
    try:
        with mock.patch("app.api.routes.transfer.transfer.inspect", return_value={"ok": False, "error": ""}):
            r_inspect = client.post("/api/share/inspect", json={"text": "not a lesson"})
            r_import = client.post("/api/share/import", json={"text": "not a lesson"})

        assert r_inspect.status_code == 400
        assert r_import.status_code == 400
        assert r_inspect.json()["detail"] == "this does not look like a diglot lesson"
        assert r_import.json()["detail"] == "this does not look like a diglot lesson"
    finally:
        client.close()
        application.store.close()


# ------------------------------------------------------------------ services.vocabulary.article_ipa_map --


def test_article_ipa_map_direct_unit_coverage() -> None:
    es_pair = get_pair("en-es")
    ja_pair = get_pair("en-ja")

    article = Article(
        slug="sample",
        title="Sample",
        author="",
        url="",
        preview="",
        date="",
        day=None,
        source="",
        blocks=[
            Block(
                kind="p",
                spans=[
                    Span(lang="en", text="The"),
                    Span(lang="es", text="la casa y el perro"),
                ],
            )
        ],
        vocab=[],
        grammar=[],
        language_pair="en-es",
        target_lang="es",
    )

    class StubLibrary:
        def get(self, slug: str) -> Any:
            if slug == "sample":
                return SimpleNamespace(article=article)
            return None

    lib: Any = StubLibrary()

    # Missing slug returns empty map
    assert article_ipa_map(lib, "missing", es_pair, {}, {}) == {}

    # Unsupported deterministic IPA language returns empty map
    assert article_ipa_map(lib, "sample", ja_pair, {}, {}) == {}

    # Glossary (dict or object) and lexicon IPA take precedence; short tokens ('la', 'y', 'el') are still included
    glossary_entries: dict[str, list[Any]] = {
        "w:casa": [{"ipa": "/custom-casa/"}],
        "w:el": [SimpleNamespace(ipa="/custom-el/")],
    }
    lex_entries: dict[str, list[dict[str, Any]]] = {
        "w:perro": [{"ipa": "/lex-perro/"}],
    }
    ipa_map = article_ipa_map(lib, "sample", es_pair, glossary_entries, lex_entries)

    assert "w:casa" not in ipa_map
    assert "w:el" not in ipa_map
    assert "w:perro" not in ipa_map
    assert ipa_map["w:la"] == deterministic_ipa("la", "es")
    assert ipa_map["w:y"] == deterministic_ipa("y", "es")


# ------------------------------------------------------------------ services.vocabulary.resolve_review_cloze --


def test_resolve_review_cloze_caching_ttl_tutor_fallback_and_dispatch(tmp_path: Path) -> None:
    store = Store(tmp_path / "vocab.db")
    try:
        sentence = "Ella vuelve al mercado."
        word = "Volver"
        pair_id = "en-es"
        expected_digest = hashlib.sha1(sentence.encode("utf-8")).hexdigest()[:16]
        expected_key = cache_key("cloze", vocab.fold(word), expected_digest, pair=pair_id)

        # 1. No tutor configured -> returns uncached None without writing cache
        assert resolve_review_cloze(
            store,
            word=word,
            sentence=sentence,
            pair_id=pair_id,
        ) == {"sentence": None, "surface": None, "cached": False}
        assert store.cache_get(expected_key) is None

        # 2. lookup_tutor preferred over tutor, using cloze_candidates_result
        class ResultTutor:
            def __init__(self, outcome: ClozeOutcome) -> None:
                self.outcome = outcome
                self.calls = 0

            def cloze_candidates_result(self, *, word: str, sentence: str) -> ClozeOutcome:
                self.calls += 1
                return self.outcome

        lookup_t = ResultTutor(
            ClozeOutcome(sentence="Ella _____ al mercado.", error=False, surface="vuelve")
        )
        fallback_t = ResultTutor(ClozeOutcome(sentence="WRONG", error=False))

        first = resolve_review_cloze(
            store,
            word=f"  {word}  ",
            sentence=f" {sentence} ",
            pair_id=pair_id,
            lookup_tutor=lookup_t,
            tutor=fallback_t,
        )
        assert first == {"sentence": "Ella _____ al mercado.", "surface": "vuelve", "cached": False}
        assert lookup_t.calls == 1
        assert fallback_t.calls == 0
        assert store.cache_get(expected_key) == {
            "sentence": "Ella _____ al mercado.",
            "surface": "vuelve",
        }

        # Positive cache hit does not invoke tutor again and preserves cached surface
        second = resolve_review_cloze(
            store,
            word=word,
            sentence=sentence,
            pair_id=pair_id,
            lookup_tutor=lookup_t,
            tutor=fallback_t,
        )
        assert second == {"sentence": "Ella _____ al mercado.", "surface": "vuelve", "cached": True}
        assert lookup_t.calls == 1

        # Legacy cached entry without a "surface" key remains valid and returns surface=None
        legacy_sentence = "Ayer fui al parque."
        legacy_digest = hashlib.sha1(legacy_sentence.encode("utf-8")).hexdigest()[:16]
        legacy_key = cache_key("cloze", vocab.fold("ir"), legacy_digest, pair=pair_id)
        store.cache_put(legacy_key, {"sentence": "Ayer _____ al parque."})
        legacy_hit = resolve_review_cloze(
            store,
            word="ir",
            sentence=legacy_sentence,
            pair_id=pair_id,
            lookup_tutor=lookup_t,
        )
        assert legacy_hit == {"sentence": "Ayer _____ al parque.", "surface": None, "cached": True}

        # 3. Legacy cloze_candidates method dispatch: LLMError is not cached, non-match is cached with 24h TTL
        class LegacyTutor:
            def __init__(self, responses: list[Any]) -> None:
                self._responses = list(responses)
                self.calls = 0

            def cloze_candidates(self, *, word: str, sentence: str) -> str | None:
                self.calls += 1
                val = self._responses.pop(0)
                if isinstance(val, Exception):
                    raise val
                return val

        miss_sentence = "El tren sale pronto."
        miss_digest = hashlib.sha1(miss_sentence.encode("utf-8")).hexdigest()[:16]
        miss_key = cache_key("cloze", "mercado", miss_digest, pair=pair_id)
        legacy = LegacyTutor([LLMError("boom"), None, "El _____ sale pronto."])

        # Transient error is NOT cached
        err_res = resolve_review_cloze(
            store,
            word="mercado",
            sentence=miss_sentence,
            pair_id=pair_id,
            tutor=legacy,
        )
        assert err_res == {"sentence": None, "surface": None, "cached": False}
        assert store.cache_get(miss_key) is None

        # Non-match IS cached and served from cache within 24h TTL
        miss_res = resolve_review_cloze(
            store,
            word="mercado",
            sentence=miss_sentence,
            pair_id=pair_id,
            tutor=legacy,
        )
        assert miss_res == {"sentence": None, "surface": None, "cached": False}
        assert legacy.calls == 2

        cached_miss = resolve_review_cloze(
            store,
            word="mercado",
            sentence=miss_sentence,
            pair_id=pair_id,
            tutor=legacy,
        )
        assert cached_miss == {"sentence": None, "surface": None, "cached": True}
        assert legacy.calls == 2

        # Expire negative cache entry past _CLOZE_MISS_TTL_SECONDS -> retries
        expired_iso = (datetime.now(UTC) - timedelta(seconds=_CLOZE_MISS_TTL_SECONDS + 60)).isoformat()
        with store.write() as conn:
            conn.execute("UPDATE cache SET created_at = ? WHERE key = ?", (expired_iso, miss_key))

        retried = resolve_review_cloze(
            store,
            word="mercado",
            sentence=miss_sentence,
            pair_id=pair_id,
            tutor=legacy,
        )
        assert retried == {"sentence": "El _____ sale pronto.", "surface": None, "cached": False}
        assert legacy.calls == 3
    finally:
        store.close()

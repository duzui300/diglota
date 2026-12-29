"""Tests for TTS metadata parity, service orchestration, voice module split, and complexity bounds."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api import create_app
from app.config import Settings
from app.runtime import App
from app.tts import (
    _KOKORO_LANG_PREFIXES,
    DEFAULT_BROWSER_NEURAL_MODEL,
    KOKORO_LANG_DEFAULT_VOICES,
    SAMPLE_SENTENCES,
    STATIC_VOICE_PROVIDERS,
    TTS_PRESETS,
    RemoteVoicesProbe,
    clear_remote_voices_cache,
    is_browser_tts_provider,
    is_static_voice_provider,
    voice_cache,
    voice_probe,
    voice_resolver,
    voices,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
TTS_DIR = REPO_ROOT / "packages" / "core" / "app" / "tts"
TTS_ROUTE = REPO_ROOT / "packages" / "core" / "app" / "api" / "routes" / "tts.py"
PRESETS_JS = REPO_ROOT / "packages" / "ui" / "static" / "js" / "modals" / "settings-tts" / "presets.js"
KOKORO_CATALOG_JS = REPO_ROOT / "packages" / "ui" / "static" / "js" / "lib" / "kokoro-catalog.js"
CSRF_HEADERS = {"X-Diglota-Request": "1"}


def _mccabe_complexity(node: ast.AST) -> int:
    complexity = 1
    for child in ast.walk(node):
        if isinstance(
            child,
            (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.ExceptHandler, ast.With, ast.AsyncWith),
        ):
            complexity += 1
        elif isinstance(child, ast.BoolOp):
            complexity += len(child.values) - 1
        elif isinstance(child, ast.comprehension):
            complexity += 1 + len(child.ifs)
    return complexity


def _load_js_tts_metadata() -> dict[str, object]:
    loader = f"""
const presetsMod = await import({json.dumps(PRESETS_JS.as_uri())});
const kokoroMod = await import({json.dumps(KOKORO_CATALOG_JS.as_uri())});
const pyPrefixes = {json.dumps({k: list(v) for k, v in _KOKORO_LANG_PREFIXES.items()})};
const prefixCheck = {{}};
for (const [lang, prefixes] of Object.entries(pyPrefixes)) {{
  prefixCheck[lang] = {{
    browser_supported: kokoroMod.isKokoroLangSupported(lang),
    entries: prefixes.map((prefix) => ({{
      prefix,
      supported: kokoroMod.isKokoroBrowserVoiceSupported(`${{prefix}}sample`),
      lang: kokoroMod.kokoroVoiceLang(`${{prefix}}sample`),
    }})),
  }};
}}
console.log(JSON.stringify({{
  presets: presetsMod.TTS_PRESETS,
  samples: presetsMod.TTS_SAMPLES,
  default_browser_neural_model: kokoroMod.DEFAULT_BROWSER_NEURAL_MODEL,
  kokoro_remote_lang_defaults: kokoroMod.KOKORO_REMOTE_LANG_DEFAULTS,
  prefix_check: prefixCheck,
}}));
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", loader],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(proc.stdout)


def test_python_to_js_tts_metadata_parity() -> None:
    js_meta = _load_js_tts_metadata()

    assert js_meta["presets"] == [dict(p) for p in TTS_PRESETS]
    assert js_meta["samples"] == dict(SAMPLE_SENTENCES)
    assert js_meta["default_browser_neural_model"] == DEFAULT_BROWSER_NEURAL_MODEL
    assert js_meta["kokoro_remote_lang_defaults"] == dict(KOKORO_LANG_DEFAULT_VOICES)

    assert set(_KOKORO_LANG_PREFIXES) == set(KOKORO_LANG_DEFAULT_VOICES)
    prefix_check = js_meta["prefix_check"]
    assert isinstance(prefix_check, dict)
    for lang, info in prefix_check.items():
        if info["browser_supported"]:
            for entry in info["entries"]:
                assert entry["supported"] is True, f"JS kokoro-catalog rejected prefix {entry['prefix']!r}"
                assert entry["lang"] == lang, f"JS kokoro-catalog mapped {entry['prefix']!r} to {entry['lang']!r}"
        else:
            for entry in info["entries"]:
                assert entry["supported"] is False


def test_provider_predicates_and_voices_facade_exports() -> None:
    assert DEFAULT_BROWSER_NEURAL_MODEL == "onnx-community/Kokoro-82M-v1.0-ONNX"
    assert STATIC_VOICE_PROVIDERS == frozenset({"openai", "browser", "browser_neural"})

    for provider in ("browser", "browser_neural", " BROWSER ", "Browser_Neural"):
        assert is_browser_tts_provider(provider) is True
        assert is_static_voice_provider(provider) is True

    assert is_browser_tts_provider("openai") is False
    assert is_static_voice_provider("openai") is True
    assert is_static_voice_provider(" OPENAI ") is True

    for provider in ("kokoro", "openedai", "openai_compat", "", None):
        assert is_browser_tts_provider(provider) is False
        assert is_static_voice_provider(provider) is False

    assert voices.RemoteVoiceCache is voice_cache.RemoteVoiceCache
    assert voices.clear_remote_voices_cache is voice_cache.clear_remote_voices_cache
    assert voices.probe_remote_voices is voice_probe.probe_remote_voices
    assert voices.fetch_remote_voices is voice_probe.fetch_remote_voices
    assert voices.resolve_voice is voice_resolver.resolve_voice


def test_tts_modules_and_routes_complexity_and_config_isolation() -> None:
    checked_files = [
        TTS_ROUTE,
        TTS_DIR / "presets.py",
        TTS_DIR / "service.py",
        TTS_DIR / "voice_cache.py",
        TTS_DIR / "voice_probe.py",
        TTS_DIR / "voice_resolver.py",
        TTS_DIR / "voices.py",
    ]
    for path in checked_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cc = _mccabe_complexity(node)
                assert cc <= 10, f"{path.name}:{node.name} has CC={cc} (limit <= 10)"

    for py_file in sorted(TTS_DIR.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("app.config"), f"{py_file.name} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert "config" not in node.module.split("."), f"{py_file.name} imports {node.module}"


def test_tts_voices_and_probe_endpoints_return_presets_and_samples(tmp_path: Path) -> None:
    clear_remote_voices_cache()
    settings = Settings(
        corpus_dir=REPO_ROOT / "corpus",
        data_dir=tmp_path / "data",
        llm_base_url="",
        llm_api_key="",
        llm_model="",
        tts_provider="browser",
    )
    application = App(settings)
    application.library.refresh()
    client = TestClient(create_app(application))

    res_get = client.get("/api/tts/voices")
    assert res_get.status_code == 200
    data_get = res_get.json()
    assert data_get["presets"] == [dict(p) for p in TTS_PRESETS]
    assert data_get["samples"] == dict(SAMPLE_SENTENCES)

    fake_probe = RemoteVoicesProbe(
        voices=[{"id": "ef_dora", "name": "Dora", "lang": "es"}],
        reachable=True,
        error=None,
        fallback_used=False,
        latency_ms=11,
    )
    with mock.patch("app.api.routes.tts.probe_remote_voices", return_value=fake_probe):
        res_post = client.post(
            "/api/tts/voices/probe",
            json={"provider": "kokoro", "base_url": "http://localhost:8880/v1", "refresh": True},
            headers=CSRF_HEADERS,
        )
    assert res_post.status_code == 200
    data_post = res_post.json()
    assert data_post["presets"] == [dict(p) for p in TTS_PRESETS]
    assert data_post["samples"] == dict(SAMPLE_SENTENCES)
    clear_remote_voices_cache()

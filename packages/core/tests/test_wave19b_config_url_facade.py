"""Tests for Wave 19B: app.config facade package, shared app.net.urls helpers, and complexity bounds."""

from __future__ import annotations

import ast
import ipaddress
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.config as config_mod
from app.config import (
    BUNDLE_ROOT,
    DEFAULT_CORPUS,
    DEFAULT_DATA,
    LEXICONS_DIR,
    LLM_ROLES,
    PANEL_KEYS,
    PROJECT_ROOT,
    STATIC_DIR,
    TTS_PROVIDERS,
    UI_DIR,
    LLMEndpoint,
    Settings,
    TTSEndpoint,
    corpus_dir,
    is_local_base_url,
    key_hint_for,
    load_env,
    parse_tts_voices,
    remove_server_info,
    url_origin,
    validate_base_url,
    write_server_info,
)
from app.config import paths as paths_mod
from app.net import security as net_security
from app.net import urls as net_urls
from app.net.policy import NetError

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = REPO_ROOT / "packages" / "core" / "app" / "config"
NET_DIR = REPO_ROOT / "packages" / "core" / "app" / "net"
STDLIB_NAMES = sys.stdlib_module_names | {"__future__"}


def _mccabe_complexity(node: ast.AST) -> int:
    """Compute McCabe cyclomatic complexity for a single function/method AST node."""
    complexity = 1
    for child in ast.walk(node):
        if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.ExceptHandler, ast.With, ast.AsyncWith)):
            complexity += 1
        elif isinstance(child, ast.BoolOp):
            complexity += len(child.values) - 1
        elif isinstance(child, ast.comprehension):
            complexity += 1 + len(child.ifs)
    return complexity


def _top_level_imports(tree: ast.Module) -> list[ast.Import | ast.ImportFrom]:
    return [stmt for stmt in tree.body if isinstance(stmt, (ast.Import, ast.ImportFrom))]


def test_config_facade_exports_parity_and_dead_url_host_removed() -> None:
    expected_public = {
        "BUNDLE_ROOT",
        "DEFAULT_CORPUS",
        "DEFAULT_DATA",
        "LEXICONS_DIR",
        "LLM_ROLES",
        "LLMEndpoint",
        "PANEL_KEYS",
        "PROJECT_ROOT",
        "STATIC_DIR",
        "Settings",
        "TTS_PROVIDERS",
        "TTSEndpoint",
        "UI_DIR",
        "corpus_dir",
        "is_local_base_url",
        "key_hint_for",
        "load_env",
        "parse_tts_voices",
        "remove_server_info",
        "url_origin",
        "validate_base_url",
        "write_server_info",
    }
    assert expected_public.issubset(set(config_mod.__all__))
    for name in expected_public:
        assert hasattr(config_mod, name), f"app.config missing {name}"

    assert not hasattr(config_mod, "url_host"), "dead url_host helper must be removed"
    assert config_mod.validate_base_url is net_urls.validate_base_url
    assert config_mod.url_origin is net_urls.url_origin
    assert config_mod.is_local_base_url is net_urls.is_local_base_url
    assert callable(load_env) and callable(corpus_dir) and callable(key_hint_for)
    assert callable(parse_tts_voices) and callable(write_server_info) and callable(remove_server_info)
    assert LLM_ROLES == ("default", "lookup", "weave")
    assert "llm_api_key" in PANEL_KEYS and "browser" in TTS_PROVIDERS


def test_net_urls_is_stdlib_only_and_net_has_zero_config_or_third_party_imports() -> None:
    urls_tree = ast.parse((NET_DIR / "urls.py").read_text(encoding="utf-8"))
    for node in ast.walk(urls_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                assert root in STDLIB_NAMES, f"net/urls.py imported non-stdlib module {alias.name!r}"
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "net/urls.py must not use relative app imports"
            assert node.module is not None
            root = node.module.split(".", 1)[0]
            assert root in STDLIB_NAMES, f"net/urls.py imported non-stdlib module {node.module!r}"

    for py_file in sorted(NET_DIR.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("app.config"), f"{py_file.name} imports app.config"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert "config" not in mod.split("."), f"{py_file.name} imports config ({mod!r})"

        for stmt in _top_level_imports(tree):
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    root = alias.name.split(".", 1)[0]
                    assert root in STDLIB_NAMES, f"{py_file.name} has top-level third-party import {alias.name!r}"
            elif isinstance(stmt, ast.ImportFrom) and stmt.level == 0 and stmt.module:
                root = stmt.module.split(".", 1)[0]
                assert root in STDLIB_NAMES, f"{py_file.name} has top-level third-party import {stmt.module!r}"


def test_six_url_and_voice_callers_decoupled_from_settings_and_persistence() -> None:
    url_only_callers = (
        REPO_ROOT / "packages/core/app/api/probes.py",
        REPO_ROOT / "packages/core/app/llm/client.py",
        REPO_ROOT / "packages/core/app/tts/client.py",
        REPO_ROOT / "packages/core/app/tts/presets.py",
        REPO_ROOT / "packages/core/app/tts/voices.py",
    )
    for caller in url_only_callers:
        tree = ast.parse(caller.read_text(encoding="utf-8"), filename=str(caller))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert "config" not in node.module.split("."), f"{caller.name} still imports from config"

    tts_route = REPO_ROOT / "packages/core/app/api/routes/tts.py"
    tts_tree = ast.parse(tts_route.read_text(encoding="utf-8"), filename=str(tts_route))
    for node in ast.walk(tts_tree):
        if isinstance(node, ast.ImportFrom) and node.module and "config" in node.module.split("."):
            assert node.module == "config.panel", f"routes/tts.py should only import from config.panel, got {node.module}"
            imported = {alias.name for alias in node.names}
            assert imported == {"parse_tts_voices"}


def test_config_submodules_under_200_lines_and_cc_at_most_10() -> None:
    expected_modules = {
        "__init__.py",
        "endpoints.py",
        "panel.py",
        "paths.py",
        "persistence.py",
        "server_info.py",
        "settings.py",
    }
    actual_modules = {p.name for p in CONFIG_DIR.glob("*.py")}
    assert expected_modules == actual_modules

    checked_files = [*sorted(CONFIG_DIR.glob("*.py")), NET_DIR / "urls.py"]
    for path in checked_files:
        lines = path.read_text(encoding="utf-8").splitlines()
        if path.parent == CONFIG_DIR:
            assert len(lines) < 200, f"{path.name} has {len(lines)} lines (limit < 200)"
        tree = ast.parse("\n".join(lines), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cc = _mccabe_complexity(node)
                assert cc <= 10, f"{path.name}:{node.name} has CC={cc} (limit <= 10)"


def test_root_paths_and_frozen_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert PROJECT_ROOT == REPO_ROOT
    assert BUNDLE_ROOT == REPO_ROOT
    assert UI_DIR == REPO_ROOT / "packages" / "ui" / "static"
    assert STATIC_DIR == UI_DIR
    assert LEXICONS_DIR == REPO_ROOT / "lexicons"
    assert DEFAULT_CORPUS == REPO_ROOT / "corpus"
    assert DEFAULT_DATA == REPO_ROOT / "data"

    fake_exe = tmp_path / "install" / "Diglota.exe"
    fake_exe.parent.mkdir(parents=True)
    fake_exe.write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    assert paths_mod._workspace_root() == fake_exe.parent.resolve()


def test_shared_net_urls_and_security_delegation() -> None:
    assert net_urls.unwrap_ipv4_mapped(ipaddress.ip_address("::ffff:127.0.0.1")) == ipaddress.IPv4Address("127.0.0.1")
    assert net_urls.unwrap_ipv4_mapped(ipaddress.ip_address("::1")) == ipaddress.IPv6Address("::1")
    assert net_urls.is_local_hostname("localhost") is True
    assert net_urls.is_local_hostname("printer.local") is True
    assert net_urls.is_local_hostname("sub.localhost", include_localhost_subdomains=False) is False
    assert net_urls.is_local_hostname("sub.localhost", include_localhost_subdomains=True) is True
    assert net_urls.is_local_ip(ipaddress.ip_address("::ffff:192.168.1.10")) is True
    assert net_urls.is_local_ip(ipaddress.ip_address("169.254.169.254")) is False

    assert url_origin("https://API.Example.com./v1") == ("https", "api.example.com", 443)
    assert url_origin("http://127.0.0.1:8880/v1") == ("http", "127.0.0.1", 8880)
    assert url_origin("ftp://example.com/file") is None
    assert net_security._url_origin("https://example.com/path") == ("https", "example.com", 443)
    with pytest.raises(NetError) as exc_info:
        net_security._url_origin("not-a-url")
    assert exc_info.value.code == "invalid_url"

    assert is_local_base_url("http://[::ffff:127.0.0.1]:8000/v1") is True
    assert is_local_base_url("http://[fe80::1%eth0]:8000/v1") is False
    assert validate_base_url("  ") == ""


def test_api_keys_keep_repr_false_and_facade_monkeypatches_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-super-secret-value-9999"
    settings = Settings(
        data_dir=tmp_path / "data",
        llm_api_key=secret,
        lookup_llm_api_key=secret,
        weave_llm_api_key=secret,
        tts_api_key=secret,
    )
    assert secret not in repr(settings)
    llm_ep = LLMEndpoint("default", "https://api.example.com", secret, "m", False, "env", False, True)
    tts_ep = TTSEndpoint("openai", "https://api.openai.com/v1", secret, "tts-1", "env", False, True)
    assert secret not in repr(llm_ep)
    assert secret not in repr(tts_ep)

    expected_corpus = tmp_path / "custom-corpus"
    custom = Settings(corpus_dir=expected_corpus, data_dir=tmp_path / "data")
    monkeypatch.setattr(config_mod.Settings, "load", classmethod(lambda cls: custom))
    assert corpus_dir() == expected_corpus

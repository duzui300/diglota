"""Parity tests keeping docs and .env.example aligned with code constants."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from app.api.routes import ROUTERS
from app.languages.pairs import BUILTIN_PAIRS
from app.storage.schema import SCHEMA_VERSION

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = REPO_ROOT / "packages" / "core" / "app" / "config.py"
ENV_EXAMPLE_PATH = REPO_ROOT / ".env.example"
README_PATH = REPO_ROOT / "README.md"
API_DOC_PATH = REPO_ROOT / "docs" / "API.md"
ARCH_DOC_PATH = REPO_ROOT / "docs" / "ARCHITECTURE.md"
DEV_DOC_PATH = REPO_ROOT / "docs" / "DEVELOPMENT.md"
PAIRS_DOC_PATH = REPO_ROOT / "docs" / "LANGUAGE_PAIRS.md"

_ENV_LINE_RE = re.compile(r"^\s*#?\s*([A-Z][A-Z0-9_]+)\s*=", re.MULTILINE)
_API_TABLE_ROW_RE = re.compile(
    r"^\|\s*`(GET|POST|PUT|PATCH|DELETE)`\s*\|\s*`(/[^`?\s]+)(?:\?[^`]*)?`\s*\|",
    re.MULTILINE,
)
_API_INLINE_ROUTE_RE = re.compile(r"`(GET|POST|PUT|PATCH|DELETE)\s+(/api/[^`?\s]+)`")


def _extract_config_env_vars() -> set[str]:
    tree = ast.parse(CONFIG_PATH.read_text(encoding="utf-8"), filename=str(CONFIG_PATH))
    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if (
            isinstance(func, ast.Attribute)
            and func.attr == "get"
            and isinstance(func.value, ast.Attribute)
            and func.value.attr == "environ"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            found.add(node.args[0].value)
    return found


def _extract_mounted_api_routes() -> set[tuple[str, str]]:
    routes: set[tuple[str, str]] = set()
    for router in ROUTERS:
        for route in router.routes:
            path = getattr(route, "path", "")
            if not path.startswith("/api/"):
                continue
            for method in getattr(route, "methods", ()) or ():
                if method in ("HEAD", "OPTIONS"):
                    continue
                routes.add((method.upper(), path))
    return routes


def test_env_example_and_dev_docs_cover_all_settings_env_vars() -> None:
    expected = _extract_config_env_vars()
    assert expected, "expected at least one os.environ.get(...) in config.py"

    env_text = ENV_EXAMPLE_PATH.read_text(encoding="utf-8")
    documented_in_env = set(_ENV_LINE_RE.findall(env_text))
    missing_in_env = sorted(expected - documented_in_env)
    assert not missing_in_env, f".env.example is missing env vars from config.py: {missing_in_env}"

    dev_text = DEV_DOC_PATH.read_text(encoding="utf-8")
    missing_in_dev = sorted(var for var in expected if f"`{var}`" not in dev_text)
    assert not missing_in_dev, f"docs/DEVELOPMENT.md is missing env vars from config.py: {missing_in_dev}"


def test_api_docs_cover_all_mounted_routes() -> None:
    mounted = _extract_mounted_api_routes()
    assert mounted, "expected mounted /api/ routes in ROUTERS"

    api_text = API_DOC_PATH.read_text(encoding="utf-8")
    documented = set(_API_TABLE_ROW_RE.findall(api_text)) | set(_API_INLINE_ROUTE_RE.findall(api_text))

    missing = sorted(mounted - documented)
    assert not missing, f"docs/API.md is missing mounted routes: {missing}"


def test_docs_reflect_schema_version_and_builtin_pairs() -> None:
    readme = README_PATH.read_text(encoding="utf-8")
    arch = ARCH_DOC_PATH.read_text(encoding="utf-8")
    pairs_doc = PAIRS_DOC_PATH.read_text(encoding="utf-8")
    api_doc = API_DOC_PATH.read_text(encoding="utf-8")
    dev_doc = DEV_DOC_PATH.read_text(encoding="utf-8")
    env_example = ENV_EXAMPLE_PATH.read_text(encoding="utf-8")

    version_tag = f"v{SCHEMA_VERSION}"
    assert version_tag in readme, f"README.md must mention SQLite schema {version_tag}"
    assert version_tag in arch, f"docs/ARCHITECTURE.md must mention SQLite schema {version_tag}"
    assert f"user_version = {SCHEMA_VERSION}" in arch, (
        f"docs/ARCHITECTURE.md must mention PRAGMA user_version = {SCHEMA_VERSION}"
    )
    assert f"user_version = {SCHEMA_VERSION}" in pairs_doc, (
        f"docs/LANGUAGE_PAIRS.md must mention user_version = {SCHEMA_VERSION}"
    )

    pair_ids = [pair.id for pair in BUILTIN_PAIRS]
    for doc_name, text in (
        ("README.md", readme),
        ("docs/ARCHITECTURE.md", arch),
        ("docs/LANGUAGE_PAIRS.md", pairs_doc),
        ("docs/API.md", api_doc),
        ("docs/DEVELOPMENT.md", dev_doc),
        (".env.example", env_example),
    ):
        missing_pairs = [pid for pid in pair_ids if pid not in text]
        assert not missing_pairs, f"{doc_name} is missing BUILTIN_PAIRS entries: {missing_pairs}"

"""Parity tests keeping docs and .env.example aligned with code constants."""

from __future__ import annotations

import ast
import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType

from app.api.middleware import (
    _EXTENSION_GET_PATHS,
    _EXTENSION_JOB_CANCEL_RE,
    _EXTENSION_JOB_DELETE_RE,
    _EXTENSION_JOB_GET_RE,
    _EXTENSION_POST_PATHS,
)
from app.api.routes import ROUTERS
from app.config import APP_VERSION, TTS_PROVIDERS
from app.languages.pairs import BUILTIN_PAIRS
from app.languages.profiles import BUILTIN_PROFILES
from app.storage.schema import SCHEMA_VERSION
from app.storage.schema_ddl import SCHEMA as SCHEMA_DDL

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = REPO_ROOT / "packages" / "core" / "app" / "config"
ENV_EXAMPLE_PATH = REPO_ROOT / ".env.example"
README_PATH = REPO_ROOT / "README.md"
API_DOC_PATH = REPO_ROOT / "docs" / "API.md"
ARCH_DOC_PATH = REPO_ROOT / "docs" / "ARCHITECTURE.md"
DEV_DOC_PATH = REPO_ROOT / "docs" / "DEVELOPMENT.md"
PAIRS_DOC_PATH = REPO_ROOT / "docs" / "LANGUAGE_PAIRS.md"
CI_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
SYNC_SCRIPT_PATH = REPO_ROOT / "tools" / "sync_extension_assets.py"
MANIFEST_PATH = REPO_ROOT / "packages" / "extension" / "manifest.json"
SETUP_COMMON_PATH = REPO_ROOT / "packages" / "win" / "setup_common.py"

_ENV_LINE_RE = re.compile(r"^\s*#?\s*([A-Z][A-Z0-9_]+)\s*=", re.MULTILINE)
_API_TABLE_ROW_RE = re.compile(
    r"^\|\s*`(GET|POST|PUT|PATCH|DELETE)`\s*\|\s*`(/[^`?\s]+)(?:\?[^`]*)?`\s*\|",
    re.MULTILINE,
)
_API_INLINE_ROUTE_RE = re.compile(r"`(GET|POST|PUT|PATCH|DELETE)\s+(/api/[^`?\s]+)`")
_REPO_PREFIX_RE = re.compile(
    r"`((?:packages|tools|docs|tests|corpus|lexicons|assets|\.github)/[^`\s]+|"
    r"pyproject\.toml|pytest\.ini|requirements(?:-dev)?\.txt|run\.py)`"
)
_MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)\)")
_LANG_REL_RE = re.compile(r"`(languages/[A-Za-z0-9_./-]+)`")
_TREE_BLOCK_RE = re.compile(r"```text\s*\n(.*?)\n```", re.DOTALL)
_TREE_ENTRY_RE = re.compile(r"^(?P<prefix>(?:│   |    )*)(?:├── |└── )(?P<name>[^#\n]+?)(?:\s+#.*)?$")
_CI_JOB_RE = re.compile(r"^  ([a-zA-Z0-9_-]+):\s*$")
_ROUTE_PARAM_RE = re.compile(r"\{[^}]+\}")
_CREATE_TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_][A-Za-z0-9_]*)",
    re.IGNORECASE,
)
_SETUP_EXE_VERSION_RE = re.compile(r"Diglota-Setup-(\d+\.\d+\.\d+)\.exe")
_EXTENSION_ZIP_VERSION_RE = re.compile(r"diglota-extension-(\d+\.\d+\.\d+)\.zip")

_SKIP_PATH_PREFIXES = (
    "data/",
    "dist/",
    "build/",
    "packages/win/dist/",
    "packages/win/build/",
)


def _extract_config_env_vars() -> set[str]:
    found: set[str] = set()
    for path in sorted(CONFIG_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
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


def _normalize_route_path(path: str) -> str:
    return _ROUTE_PARAM_RE.sub("{param}", path)


def test_api_docs_cover_all_mounted_routes() -> None:
    mounted = _extract_mounted_api_routes()
    assert mounted, "expected mounted /api/ routes in ROUTERS"

    api_text = API_DOC_PATH.read_text(encoding="utf-8")
    raw_documented = set(_API_TABLE_ROW_RE.findall(api_text)) | set(_API_INLINE_ROUTE_RE.findall(api_text))
    documented = {
        (method, _normalize_route_path(path))
        for method, path in raw_documented
        if "*" not in path
    }
    normalized_mounted = {(method, _normalize_route_path(path)) for method, path in mounted}

    missing = sorted(normalized_mounted - documented)
    assert not missing, f"docs/API.md is missing mounted routes: {missing}"

    stale = sorted(documented - normalized_mounted)
    assert not stale, f"docs/API.md documents non-mounted/stale routes: {stale}"


_SECURITY_NOTE_RE = re.compile(r"^### Security note\s*\n(.*?)(?:\n---|\n## |\Z)", re.MULTILINE | re.DOTALL)
_ALLOWLIST_PAREN_RE = re.compile(r"allowlist\s*\(([^)]+)\)")
_BACKTICK_SPAN_RE = re.compile(r"`([^`]+)`")


def _extract_security_note(api_text: str) -> str:
    match = _SECURITY_NOTE_RE.search(api_text)
    assert match is not None, "docs/API.md must contain a '### Security note' section"
    return match.group(1)


def _parse_documented_extension_allowlist(security_note: str) -> set[tuple[str, str]]:
    match = _ALLOWLIST_PAREN_RE.search(security_note)
    assert match is not None, "docs/API.md Security note must include an extension route allowlist (...)"
    routes: set[tuple[str, str]] = set()
    for group in match.group(1).split(";"):
        spans = _BACKTICK_SPAN_RE.findall(group)
        assert spans, f"empty extension allowlist group in docs/API.md: {group!r}"
        first_parts = spans[0].split()
        assert len(first_parts) == 2, f"expected 'METHOD /path' in allowlist group, got {spans[0]!r}"
        method = first_parts[0].upper()
        routes.add((method, _normalize_route_path(first_parts[1])))
        for span in spans[1:]:
            parts = span.split()
            if len(parts) == 2:
                routes.add((parts[0].upper(), _normalize_route_path(parts[1])))
            else:
                routes.add((method, _normalize_route_path(span)))
    return routes


def test_api_security_note_matches_extension_middleware_allowlist() -> None:
    api_text = API_DOC_PATH.read_text(encoding="utf-8")
    security_note = _extract_security_note(api_text)
    documented_allowlist = _parse_documented_extension_allowlist(security_note)

    expected_allowlist: set[tuple[str, str]] = {
        ("GET", _normalize_route_path(path)) for path in _EXTENSION_GET_PATHS
    } | {
        ("POST", _normalize_route_path(path)) for path in _EXTENSION_POST_PATHS
    }
    if _EXTENSION_JOB_GET_RE.match("/api/jobs/job-123"):
        expected_allowlist.add(("GET", "/api/jobs/{param}"))
    if _EXTENSION_JOB_DELETE_RE.match("/api/jobs/job-123"):
        expected_allowlist.add(("DELETE", "/api/jobs/{param}"))
    if _EXTENSION_JOB_CANCEL_RE.match("/api/jobs/job-123/cancel"):
        expected_allowlist.add(("POST", "/api/jobs/{param}/cancel"))

    assert documented_allowlist == expected_allowlist, (
        "docs/API.md Security note extension allowlist does not match packages/core/app/api/middleware.py: "
        f"missing={sorted(expected_allowlist - documented_allowlist)}, "
        f"extra={sorted(documented_allowlist - expected_allowlist)}"
    )

    assert "DELETE /api/jobs*" not in security_note, (
        "docs/API.md Security note must not list 'DELETE /api/jobs*' as blocked (single-job DELETE is allowlisted)"
    )
    assert "/api/words/*" not in security_note, (
        "docs/API.md Security note must not list non-mounted '/api/words/*' (use '/api/words' and '/api/word/*')"
    )
    assert "`DELETE /api/jobs`" in security_note, (
        "docs/API.md Security note must list bulk `DELETE /api/jobs` as blocked for extensions"
    )
    assert "`/api/words`" in security_note and "`/api/word/*`" in security_note, (
        "docs/API.md Security note must list `/api/words` and `/api/word/*` as blocked for extensions"
    )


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


def _load_sync_extension_assets_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sync_extension_assets", SYNC_SCRIPT_PATH)
    assert spec is not None and spec.loader is not None, f"unable to load {SYNC_SCRIPT_PATH}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _is_dynamic_or_placeholder_path(raw: str) -> bool:
    if any(ch in raw for ch in ("*", "<", ">", "{", "}", "...")):
        return True
    normalized = raw.lstrip("./")
    return any(normalized.startswith(prefix) for prefix in _SKIP_PATH_PREFIXES)


def _extract_architecture_tree_paths(arch_text: str) -> list[str]:
    match = _TREE_BLOCK_RE.search(arch_text)
    assert match is not None, "docs/ARCHITECTURE.md must contain a ```text repository layout block"
    stack: list[str] = []
    paths: list[str] = []
    for line in match.group(1).splitlines():
        entry = _TREE_ENTRY_RE.match(line)
        if not entry:
            continue
        depth = len(entry.group("prefix")) // 4
        name = entry.group("name").strip().rstrip("/")
        if not name:
            continue
        stack = stack[:depth]
        stack.append(name)
        paths.append("/".join(stack))
    return paths


def _extract_ci_job_ids(ci_text: str) -> list[str]:
    in_jobs = False
    jobs: list[str] = []
    for line in ci_text.splitlines():
        if line.strip() == "jobs:":
            in_jobs = True
            continue
        if in_jobs:
            if line and not line.startswith(" "):
                break
            match = _CI_JOB_RE.match(line)
            if match:
                jobs.append(match.group(1))
    return jobs


def test_documented_repo_paths_exist() -> None:
    arch_text = ARCH_DOC_PATH.read_text(encoding="utf-8")
    tree_paths = _extract_architecture_tree_paths(arch_text)
    assert tree_paths, "expected entries in docs/ARCHITECTURE.md repository layout tree"

    missing_tree = sorted(
        rel for rel in tree_paths if not _is_dynamic_or_placeholder_path(rel) and not (REPO_ROOT / rel).exists()
    )
    assert not missing_tree, f"docs/ARCHITECTURE.md tree references non-existent paths: {missing_tree}"

    missing_refs: list[str] = []
    for doc_path in (ARCH_DOC_PATH, PAIRS_DOC_PATH, README_PATH, DEV_DOC_PATH):
        text = doc_path.read_text(encoding="utf-8")
        rel_doc = doc_path.relative_to(REPO_ROOT).as_posix()

        for raw in _REPO_PREFIX_RE.findall(text):
            cleaned = raw.rstrip(".,:;")
            if _is_dynamic_or_placeholder_path(cleaned):
                continue
            if not (REPO_ROOT / cleaned).exists():
                missing_refs.append(f"{rel_doc}: `{cleaned}`")

        for target in _MD_LINK_RE.findall(text):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            if _is_dynamic_or_placeholder_path(target):
                continue
            resolved = (doc_path.parent / target).resolve()
            if not resolved.exists():
                missing_refs.append(f"{rel_doc}: link ({target})")

    pairs_text = PAIRS_DOC_PATH.read_text(encoding="utf-8")
    for rel_lang in _LANG_REL_RE.findall(pairs_text):
        cleaned = rel_lang.rstrip(".,:;")
        if _is_dynamic_or_placeholder_path(cleaned):
            continue
        if not (REPO_ROOT / "packages" / "core" / "app" / cleaned).exists():
            missing_refs.append(f"docs/LANGUAGE_PAIRS.md: `{cleaned}`")

    assert not missing_refs, f"docs reference non-existent repository paths: {sorted(set(missing_refs))}"


def test_architecture_doc_covers_sync_map_assets() -> None:
    sync_mod = _load_sync_extension_assets_module()
    sync_map: tuple[tuple[Path, Path], ...] = sync_mod.SYNC_MAP
    vendor_dir: Path = sync_mod.VENDOR_DIR
    icon_sizes: tuple[int, ...] = sync_mod.ICON_SIZES

    arch_text = ARCH_DOC_PATH.read_text(encoding="utf-8")
    dev_text = DEV_DOC_PATH.read_text(encoding="utf-8")

    missing_targets = sorted(
        dst.relative_to(vendor_dir).as_posix()
        for _src, dst in sync_map
        if dst.relative_to(vendor_dir).as_posix() not in arch_text
    )
    assert not missing_targets, (
        f"docs/ARCHITECTURE.md is missing SYNC_MAP vendor targets from tools/sync_extension_assets.py: {missing_targets}"
    )

    vendor_count = str(len(sync_map))
    icon_count = str(len(icon_sizes))
    assert vendor_count in arch_text, f"docs/ARCHITECTURE.md must mention {vendor_count} SYNC_MAP vendor files"
    assert vendor_count in dev_text, f"docs/DEVELOPMENT.md must mention {vendor_count} SYNC_MAP vendor files"
    assert icon_count in arch_text, f"docs/ARCHITECTURE.md must mention {icon_count} synced extension PNG icons"
    assert icon_count in dev_text, f"docs/DEVELOPMENT.md must mention {icon_count} synced extension PNG icons"
    assert "default-pair.js" in arch_text
    assert "default-pair.js" in dev_text


def test_dev_docs_and_readme_cover_ci_commands_and_tts_providers() -> None:
    readme_text = README_PATH.read_text(encoding="utf-8")
    dev_text = DEV_DOC_PATH.read_text(encoding="utf-8")
    ci_text = CI_WORKFLOW_PATH.read_text(encoding="utf-8")

    required_commands = (
        "python -m pytest packages/core/tests -n auto --durations=15 --cov=packages/core/app --cov=packages/web --cov=tools --cov-report= -q -rs",
        'python -m coverage report --include="packages/core/app/*,packages/web/*" --show-missing --fail-under=95',
        'python -m coverage report --include="tools/*" --show-missing --fail-under=80',
        "python -m pytest packages/win/tests -n auto --durations=15 --cov=packages/win --cov-report=term-missing --cov-fail-under=70 -q -rs",
        "python -m ruff check packages/ tools/ run.py",
        "python -m mypy",
        "python tools/sync_extension_assets.py --check",
        "python tools/segment_qa.py --strict",
        "python tools/lexicon_qa.py --strict",
        'node --test --experimental-test-coverage --test-coverage-exclude="tests/js/**" --test-coverage-exclude="tools/**" --test-coverage-exclude="packages/extension/vendor/**" --test-coverage-exclude="packages/ui/static/vendor/**" --test-coverage-lines=90 --test-coverage-branches=75 --test-coverage-functions=80 tests/js/*.test.mjs',
        "python tools/build_extension.py --browser all",
        "node tools/ui_verify.mjs",
    )

    missing_in_ci = [cmd for cmd in required_commands if cmd not in ci_text]
    assert not missing_in_ci, (
        f".github/workflows/ci.yml is missing required CI commands: {missing_in_ci}"
    )

    for doc_name, text in (("README.md", readme_text), ("docs/DEVELOPMENT.md", dev_text)):
        missing_cmds = [cmd for cmd in required_commands if cmd not in text]
        assert not missing_cmds, f"{doc_name} is missing CI/QA verification commands: {missing_cmds}"

    ci_jobs = _extract_ci_job_ids(ci_text)
    assert ci_jobs, "expected jobs in .github/workflows/ci.yml"
    assert ".github/workflows/ci.yml" in dev_text
    missing_jobs = [job for job in ci_jobs if f"`{job}`" not in dev_text]
    assert not missing_jobs, f"docs/DEVELOPMENT.md is missing CI jobs from .github/workflows/ci.yml: {missing_jobs}"

    missing_tts = [provider for provider in TTS_PROVIDERS if f"`{provider}`" not in dev_text]
    assert not missing_tts, f"docs/DEVELOPMENT.md is missing TTS_PROVIDERS from config.py: {missing_tts}"

    env_text = ENV_EXAMPLE_PATH.read_text(encoding="utf-8")
    missing_env_tts = [
        provider for provider in TTS_PROVIDERS if not re.search(rf"\b{re.escape(provider)}\b", env_text)
    ]
    assert not missing_env_tts, f".env.example is missing TTS_PROVIDERS from config: {missing_env_tts}"


def _extract_module_string_constant(path: Path, name: str) -> str:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id == name
                    and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)
                ):
                    return node.value.value
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            return node.value.value
    raise AssertionError(f"{path} does not define string constant {name}")


def test_version_parity_across_packages_and_docs() -> None:
    win_version = _extract_module_string_constant(SETUP_COMMON_PATH, "VERSION")
    assert win_version == APP_VERSION, (
        f"packages/win/setup_common.py VERSION ({win_version!r}) != APP_VERSION ({APP_VERSION!r})"
    )

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert manifest.get("version") == APP_VERSION, (
        f"packages/extension/manifest.json version ({manifest.get('version')!r}) != APP_VERSION ({APP_VERSION!r})"
    )

    readme_text = README_PATH.read_text(encoding="utf-8")
    readme_setup = _SETUP_EXE_VERSION_RE.findall(readme_text)
    assert readme_setup, "README.md must reference Diglota-Setup-<version>.exe"
    assert all(ver == APP_VERSION for ver in readme_setup), (
        f"README.md setup exe versions {readme_setup} do not match APP_VERSION {APP_VERSION!r}"
    )

    readme_ext = _EXTENSION_ZIP_VERSION_RE.findall(readme_text)
    assert readme_ext, "README.md must reference diglota-extension-<version>.zip"
    assert all(ver == APP_VERSION for ver in readme_ext), (
        f"README.md extension archive versions {readme_ext} do not match APP_VERSION {APP_VERSION!r}"
    )

    dev_text = DEV_DOC_PATH.read_text(encoding="utf-8")
    dev_setup = _SETUP_EXE_VERSION_RE.findall(dev_text)
    assert dev_setup, "docs/DEVELOPMENT.md must reference Diglota-Setup-<version>.exe"
    assert all(ver == APP_VERSION for ver in dev_setup), (
        f"docs/DEVELOPMENT.md setup exe versions {dev_setup} do not match APP_VERSION {APP_VERSION!r}"
    )


def test_sqlite_tables_documented_in_architecture_and_language_pairs() -> None:
    tables = sorted(set(_CREATE_TABLE_RE.findall(SCHEMA_DDL)))
    assert tables, "expected CREATE TABLE statements in app.storage.schema_ddl.SCHEMA"

    table_count = str(len(tables))
    for doc_name, path in (
        ("docs/ARCHITECTURE.md", ARCH_DOC_PATH),
        ("docs/LANGUAGE_PAIRS.md", PAIRS_DOC_PATH),
    ):
        text = path.read_text(encoding="utf-8")
        missing_tables = [table for table in tables if f"`{table}`" not in text]
        assert not missing_tables, f"{doc_name} is missing SQLite tables from schema_ddl.py: {missing_tables}"
        assert table_count in text, f"{doc_name} must reflect SQLite table count ({table_count})"


def test_starter_lesson_counts_match_corpus() -> None:
    corpus_count = len(list((REPO_ROOT / "corpus").glob("*.md")))
    assert corpus_count > 0, "expected starter lessons under corpus/"
    expected_phrase = f"{corpus_count} starter lessons"
    for doc_name, path in (
        ("README.md", README_PATH),
        ("docs/ARCHITECTURE.md", ARCH_DOC_PATH),
        ("docs/LANGUAGE_PAIRS.md", PAIRS_DOC_PATH),
    ):
        text = path.read_text(encoding="utf-8")
        assert expected_phrase in text, f"{doc_name} must mention {expected_phrase!r}"


def test_architecture_and_language_docs_cover_pairs_phonetics_and_tools() -> None:
    arch_text = ARCH_DOC_PATH.read_text(encoding="utf-8")
    pairs_text = PAIRS_DOC_PATH.read_text(encoding="utf-8")

    expected_pairs_count = f"({len(BUILTIN_PAIRS)} pairs)"
    assert expected_pairs_count in arch_text, (
        f"docs/ARCHITECTURE.md must mention {expected_pairs_count!r}"
    )

    pair_modules = sorted(
        p.name for p in (REPO_ROOT / "packages" / "core" / "app" / "languages" / "pairs").glob("*.py")
        if p.name != "__init__.py"
    )
    missing_pair_modules = [name for name in pair_modules if name not in arch_text]
    assert not missing_pair_modules, (
        f"docs/ARCHITECTURE.md is missing languages/pairs/ modules: {missing_pair_modules}"
    )

    phonetics_modules = sorted(
        p.name for p in (REPO_ROOT / "packages" / "core" / "app" / "languages" / "phonetics").glob("*.py")
        if p.name != "__init__.py"
    )
    for doc_name, text in (("docs/ARCHITECTURE.md", arch_text), ("docs/LANGUAGE_PAIRS.md", pairs_text)):
        missing_phonetics = [name for name in phonetics_modules if name not in text]
        assert not missing_phonetics, (
            f"{doc_name} is missing languages/phonetics/ modules: {missing_phonetics}"
        )

    tool_files = sorted(
        p.name for p in (REPO_ROOT / "tools").iterdir()
        if p.is_file() and p.suffix in (".py", ".mjs")
    )
    missing_tools = [name for name in tool_files if name not in arch_text]
    assert not missing_tools, f"docs/ARCHITECTURE.md is missing tools/ scripts: {missing_tools}"


def test_serialized_language_payloads_exclude_server_only_fields() -> None:
    server_only_keys = {
        "lexicon_rules",
        "stemmer",
        "tokenizer",
        "folder",
        "ipa_transcriber",
        "pronunciation_noter",
        "detect_strong_words",
        "detect_common_words",
        "detect_elision_prefixes",
        "detect_diacritic_weights",
        "detect_exclude_chars",
        "kokoro_default_voice",
        "kokoro_voice_prefixes",
        "tts_sample_sentence",
        "starter_presets",
    }
    for profile in BUILTIN_PROFILES:
        payload = profile.to_dict()
        leaked = sorted(server_only_keys & payload.keys())
        assert not leaked, f"LanguageProfile({profile.code!r}).to_dict() leaked server-only keys: {leaked}"
    for pair in BUILTIN_PAIRS:
        payload = pair.to_dict()
        for role in ("base", "target"):
            leaked = sorted(server_only_keys & payload[role].keys())
            assert not leaked, f"LanguagePair({pair.id!r}).to_dict()[{role!r}] leaked server-only keys: {leaked}"


def test_docs_reflect_pivot_lexicon_database() -> None:
    stale_phrases = (
        "lexicons/*.db",
        "110 prebuilt *.db",
        "110 prebuilt offline SQLite",
    )
    for doc_name, path in (
        ("README.md", README_PATH),
        ("docs/ARCHITECTURE.md", ARCH_DOC_PATH),
        ("docs/DEVELOPMENT.md", DEV_DOC_PATH),
        (".env.example", ENV_EXAMPLE_PATH),
    ):
        text = path.read_text(encoding="utf-8")
        assert "pivot.db" in text, f"{doc_name} must document lexicons/pivot.db"
        for stale in stale_phrases:
            assert stale not in text, f"{doc_name} contains stale per-pair lexicon reference {stale!r}"




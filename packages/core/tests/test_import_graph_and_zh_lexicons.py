"""Tests verifying config/languages import-cycle removal and Chinese lexicon path resolution."""

from __future__ import annotations

import ast
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.languages import (
    JA_PROFILE,
    ZH_PROFILE,
    chinese_tokenize,
    japanese_tokenize,
    set_ja_lexicons_dir,
    set_zh_lexicons_dir,
)
from app.languages.profiles import ja as ja_mod
from app.languages.profiles import zh as zh_mod
from app.runtime import App

REPO_ROOT = Path(__file__).resolve().parents[3]
APP_DIR = REPO_ROOT / "packages" / "core" / "app"
CORE_DIR = REPO_ROOT / "packages" / "core"


def _is_type_checking_if(node: ast.If) -> bool:
    test = node.test
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    return isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"


def _iter_runtime_imports(node: ast.AST) -> list[ast.Import | ast.ImportFrom]:
    imports: list[ast.Import | ast.ImportFrom] = []
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.If) and _is_type_checking_if(child):
            for stmt in child.orelse:
                imports.extend(_iter_runtime_imports(stmt))
            continue
        if isinstance(child, (ast.Import, ast.ImportFrom)):
            imports.append(child)
        else:
            imports.extend(_iter_runtime_imports(child))
    return imports


def _resolve_import(cur_mod: str, is_pkg: bool, level: int, module: str | None) -> str | None:
    if level == 0:
        return module
    parts = cur_mod.split(".")
    base = parts if is_pkg else parts[:-1]
    up = level - 1
    if up > len(base):
        return None
    prefix = base[: len(base) - up]
    if module:
        return ".".join(prefix + module.split("."))
    return ".".join(prefix)


def _build_import_graph(*, include_deferred: bool) -> dict[str, set[str]]:
    modules: dict[str, Path] = {}
    for path in sorted(APP_DIR.rglob("*.py")):
        rel = path.relative_to(CORE_DIR).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        modules[".".join(parts)] = path

    graph: dict[str, set[str]] = {mod: set() for mod in modules}
    for mod, path in modules.items():
        is_pkg = path.name == "__init__.py"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        nodes: list[ast.Import | ast.ImportFrom]
        if include_deferred:
            nodes = _iter_runtime_imports(tree)
        else:
            nodes = [stmt for stmt in tree.body if isinstance(stmt, (ast.Import, ast.ImportFrom))]

        for node in nodes:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.name
                    while name:
                        if name in modules:
                            if name != mod:
                                graph[mod].add(name)
                            break
                        name = name.rsplit(".", 1)[0] if "." in name else ""
            else:
                base = _resolve_import(mod, is_pkg, node.level, node.module)
                if not base:
                    continue
                candidates = [f"{base}.{alias.name}" for alias in node.names if alias.name != "*"]
                candidates.append(base)
                for cand in candidates:
                    name = cand
                    while name:
                        if name in modules:
                            if name != mod:
                                graph[mod].add(name)
                            break
                        name = name.rsplit(".", 1)[0] if "." in name else ""
    return graph


def _strongly_connected_components(graph: dict[str, set[str]]) -> list[list[str]]:
    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    sccs: list[list[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index
        indices[node] = lowlink[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)
        for neighbor in sorted(graph[node]):
            if neighbor not in indices:
                strongconnect(neighbor)
                lowlink[node] = min(lowlink[node], lowlink[neighbor])
            elif neighbor in on_stack:
                lowlink[node] = min(lowlink[node], indices[neighbor])
        if lowlink[node] == indices[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == node:
                    break
            if len(component) > 1:
                sccs.append(sorted(component))

    for mod in sorted(graph):
        if mod not in indices:
            strongconnect(mod)
    return sccs


def _create_zh_lexicon_db(directory: Path, terms: list[str]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    db_path = directory / "en-zh.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("CREATE TABLE entries (term TEXT, lemma TEXT)")
        conn.executemany("INSERT INTO entries (term, lemma) VALUES (?, ?)", [(t, t) for t in terms])
        conn.commit()
    finally:
        conn.close()


def test_zero_top_level_cycles_and_zero_config_languages_runtime_cycles() -> None:
    top_level_sccs = _strongly_connected_components(_build_import_graph(include_deferred=False))
    assert top_level_sccs == [], f"Unexpected top-level import cycles: {top_level_sccs}"

    runtime_sccs = _strongly_connected_components(_build_import_graph(include_deferred=True))
    assert runtime_sccs == [], (
        f"Unexpected runtime import cycles across packages/core/app/: {runtime_sccs}"
    )


def test_jobs_and_glossary_have_zero_deferred_imports_and_no_lexicon_cycle() -> None:
    for subdir in ("jobs", "glossary"):
        for py_file in sorted((APP_DIR / subdir).rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            top_level_ids = {id(stmt) for stmt in tree.body}
            deferred = [
                node
                for node in _iter_runtime_imports(tree)
                if id(node) not in top_level_ids
            ]
            assert deferred == [], (
                f"Unexpected deferred runtime imports in {py_file.relative_to(REPO_ROOT)}: "
                f"{[ast.dump(n) for n in deferred]}"
            )

    # Verify app/lexicon/ imports Entry from app.glossary.models (leaf) and glossary/index.py
    # never imports LexiconManager, keeping app.lexicon <-> app.glossary acyclic even under TYPE_CHECKING.
    lexicon_files = sorted((APP_DIR / "lexicon").glob("*.py"))
    assert lexicon_files, "expected packages/core/app/lexicon/*.py modules"
    for lexicon_file in lexicon_files:
        lexicon_tree = ast.parse(lexicon_file.read_text(encoding="utf-8"), filename=str(lexicon_file))
        for node in ast.walk(lexicon_tree):
            if isinstance(node, ast.ImportFrom) and node.module and "glossary" in node.module:
                assert node.module == "glossary.models", (
                    f"{lexicon_file.name} must import from ..glossary.models, got {node.module!r}"
                )

    index_tree = ast.parse((APP_DIR / "glossary" / "index.py").read_text(encoding="utf-8"))
    for node in ast.walk(index_tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert "lexicon" not in node.module.split("."), (
                f"glossary/index.py must not import lexicon ({node.module!r})"
            )


def test_languages_never_imports_config_and_config_paths_is_self_contained() -> None:
    for py_file in sorted((APP_DIR / "languages").rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("app.config"), f"{py_file} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert "config" not in mod.split("."), f"{py_file} imports from {mod!r}"
                for alias in node.names:
                    assert alias.name != "config", f"{py_file} imports config symbol"

    paths_file = APP_DIR / "config" / "paths.py"
    paths_tree = ast.parse(paths_file.read_text(encoding="utf-8"), filename=str(paths_file))
    for node in ast.walk(paths_tree):
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert "settings" not in mod.split("."), f"paths.py must not import settings ({mod!r})"
        elif isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and node.value.id == "sys" and node.attr == "modules":
                pytest.fail("paths.py must not look up sys.modules")


def test_zh_lexicons_dir_resolution_precedence_and_fallbacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DIGLOT_LEXICONS", raising=False)
    monkeypatch.setattr(zh_mod, "_ZH_LEXICONS_DIR", None)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)

    # 1. Source checkout fallback resolves to <repo>/lexicons (parents[5] / "lexicons").
    assert Path(zh_mod._resolve_zh_lexicons_dir()) == REPO_ROOT / "lexicons"

    # 2. Frozen PyInstaller bundle fallback resolves to <_MEIPASS>/lexicons.
    fake_bundle = tmp_path / "meipass_bundle"
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_bundle), raising=False)
    assert Path(zh_mod._resolve_zh_lexicons_dir()) == fake_bundle / "lexicons"

    # 3. Registered directory overrides fallback.
    registered_dir = tmp_path / "registered_lexicons"
    set_zh_lexicons_dir(registered_dir)
    assert Path(zh_mod._resolve_zh_lexicons_dir()) == registered_dir

    # 4. Explicit argument overrides registered directory.
    explicit_dir = tmp_path / "explicit_lexicons"
    assert Path(zh_mod._resolve_zh_lexicons_dir(explicit_dir)) == explicit_dir

    # 5. DIGLOT_LEXICONS environment variable overrides both explicit arg and registered dir.
    env_dir = tmp_path / "env_lexicons"
    monkeypatch.setenv("DIGLOT_LEXICONS", str(env_dir))
    assert Path(zh_mod._resolve_zh_lexicons_dir(explicit_dir)) == env_dir

    # Clearing registration falls back cleanly.
    monkeypatch.delenv("DIGLOT_LEXICONS", raising=False)
    set_zh_lexicons_dir("   ")
    assert Path(zh_mod._resolve_zh_lexicons_dir()) == fake_bundle / "lexicons"


def test_chinese_tokenize_explicit_lexicons_dir_and_app_startup_wiring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DIGLOT_LEXICONS", raising=False)
    monkeypatch.setattr(zh_mod, "_ZH_LEXICONS_DIR", None)
    zh_mod._load_zh_vocab.cache_clear()

    custom_dir = tmp_path / "custom_lexicons"
    _create_zh_lexicon_db(custom_dir, ["星际迷航"])

    # Explicit lexicons_dir loads the custom compound without modifying global registration.
    assert chinese_tokenize("星际迷航", lexicons_dir=custom_dir) == ["星际迷航"]
    assert zh_mod._ZH_LEXICONS_DIR is None

    # App.__init__ registers settings.lexicons_dir so single-arg tokenizer uses it.
    settings = Settings(
        corpus_dir=tmp_path / "corpus",
        data_dir=tmp_path / "data",
        lexicons_dir=custom_dir,
    )
    settings.corpus_dir.mkdir(parents=True, exist_ok=True)
    application = App(settings)
    try:
        assert Path(zh_mod._resolve_zh_lexicons_dir()) == custom_dir
        assert ZH_PROFILE.tokenize("星际迷航") == ["星际迷航"]
    finally:
        application.jobs.stop()
        application.store.close()
        set_zh_lexicons_dir(None)
        set_ja_lexicons_dir(None)


def test_ja_lexicons_dir_resolution_precedence_and_fallbacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DIGLOT_LEXICONS", raising=False)
    monkeypatch.setattr(ja_mod, "_JA_LEXICONS_DIR", None)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)

    assert Path(ja_mod._resolve_ja_lexicons_dir()) == REPO_ROOT / "lexicons"

    fake_bundle = tmp_path / "ja_meipass"
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_bundle), raising=False)
    assert Path(ja_mod._resolve_ja_lexicons_dir()) == fake_bundle / "lexicons"

    registered_dir = tmp_path / "ja_registered"
    set_ja_lexicons_dir(registered_dir)
    assert Path(ja_mod._resolve_ja_lexicons_dir()) == registered_dir

    explicit_dir = tmp_path / "ja_explicit"
    assert Path(ja_mod._resolve_ja_lexicons_dir(explicit_dir)) == explicit_dir

    env_dir = tmp_path / "ja_env"
    monkeypatch.setenv("DIGLOT_LEXICONS", str(env_dir))
    assert Path(ja_mod._resolve_ja_lexicons_dir(explicit_dir)) == env_dir

    monkeypatch.delenv("DIGLOT_LEXICONS", raising=False)
    set_ja_lexicons_dir(None)
    assert Path(ja_mod._resolve_ja_lexicons_dir()) == fake_bundle / "lexicons"
    assert japanese_tokenize("ゆっくり", lexicons_dir=tmp_path) == ["ゆっくり"]
    assert JA_PROFILE.tokenize("ゆっくり") == ["ゆっくり"]


def test_importing_app_languages_and_tokenizing_zh_does_not_import_app_config() -> None:
    script = (
        "import sys; "
        "from pathlib import Path; "
        f"sys.path.insert(0, {str(CORE_DIR)!r}); "
        "from app.languages import ZH_PROFILE, chinese_tokenize; "
        "tokens = chinese_tokenize('人们为了绿色能源努力'); "
        "assert '人们' in tokens and '能源' in tokens; "
        "assert ZH_PROFILE.tokenize('茶馆') == ['茶馆']; "
        "loaded = [m for m in sys.modules if m == 'app.config' or m.startswith('app.config.')]; "
        "assert loaded == [], f'Unexpected app.config modules loaded: {loaded}'"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"Subprocess failed:\nSTDOUT: {result.stdout}\nSTDERR: {result.stderr}"

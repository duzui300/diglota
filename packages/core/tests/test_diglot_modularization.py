"""Regression tests for the diglot and languages subpackage decomposition."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import diglot
from app.diglot import models as diglot_models
from app.languages import EN_ES_PAIR, EN_JA_PAIR, script_predicate
from app.languages import prompts as lang_prompts
from app.languages import scripts as lang_scripts
from app.languages import segmenters as lang_segmenters
from app.languages import types as lang_types

CORE_APP = Path(__file__).resolve().parents[1] / "app"


def _cyclomatic_complexity(node: ast.AST) -> int:
    """Standard McCabe cyclomatic complexity for a function AST node."""
    cc = 1
    for child in ast.walk(node):
        if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp)):
            cc += 1
        elif isinstance(child, ast.BoolOp):
            cc += len(child.values) - 1
        elif isinstance(child, ast.comprehension):
            cc += 1 + len(child.ifs)
    return cc


def test_diglot_facade_reexports_all_required_symbols() -> None:
    expected = (
        "Article",
        "Span",
        "Block",
        "VocabAnchor",
        "GrammarNote",
        "VocabPair",
        "parse_spans",
        "parse_article",
        "parse_file",
        "parse_corpus",
        "article_chunks",
        "content_fingerprint",
        "word_score",
        "segment",
        "_WORD_RE",
        "_ES_WORDS",
        "_EN_WORDS",
        "_clean_gloss",
        "_looks_like_heading_line",
    )
    for name in expected:
        assert hasattr(diglot, name), f"app.diglot missing expected symbol {name!r}"


def test_script_predicate_public_api_and_legacy_alias() -> None:
    assert script_predicate is lang_scripts.script_predicate
    assert lang_types.script_predicate is lang_scripts.script_predicate
    assert lang_types._script_predicate is lang_scripts.script_predicate

    assert script_predicate("cjk")("漢") is True
    assert script_predicate("cjk")("a") is False
    assert script_predicate("kana")("あ") is True
    assert script_predicate("hangul")("한") is True
    assert script_predicate("latin")("é") is True


def test_shared_viterbi_decode_powers_both_segmenters() -> None:
    assert lang_segmenters.viterbi_decode([]) == []
    scores = [-1.5, -1.2, 2.0, 2.5, -1.2]
    weights = [1.0, 1.0, 1.0, 1.0, 1.0]
    soft_break = [False, False, True, False, True]

    same_script_labels = EN_ES_PAIR.segmenter.decode(scores, weights=weights, soft_break=soft_break)
    assert same_script_labels == [0, 0, 1, 1, 0]

    cross_script_labels = EN_JA_PAIR.segmenter.decode(scores, weights=weights, soft_break=soft_break)
    assert cross_script_labels == [0, 0, 1, 1, 0]


def test_language_pair_prompts_delegate_to_prompts_module() -> None:
    assert EN_ES_PAIR.system_prompt() == lang_prompts.tutor_system_prompt("English", "Spanish")
    assert EN_JA_PAIR.translation_system_prompt("Japanese") == lang_prompts.translation_system_prompt("Japanese")


def test_article_stats_preserves_canonical_and_legacy_keys() -> None:
    md = (
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Compatibility Test\n\n"
        "El primer párrafo **tiene** una frase en español y el resto in English.\n"
    )
    article = diglot.parse_article(md, fallback_slug="compat-test")
    assert article is not None
    stats = article.stats()
    assert stats["es_words"] == stats["target_words"]
    assert stats["en_words"] == stats["base_words"]
    assert stats["spanish_ratio"] == stats["target_ratio"]
    assert stats["words"] == stats["target_words"] + stats["base_words"]

    aliases = diglot_models._legacy_stats_aliases(
        target_words=stats["target_words"],
        base_words=stats["base_words"],
        target_ratio=stats["target_ratio"],
    )
    assert aliases == {
        "es_words": stats["target_words"],
        "en_words": stats["base_words"],
        "spanish_ratio": stats["target_ratio"],
    }


def test_diglot_cli_module_runs_and_prints_target_ratio(tmp_path: Path) -> None:
    lesson = tmp_path / "sample.md"
    lesson.write_text(
        "### Article Identification & Preview\n\n"
        "- **Article Title:** CLI Sample\n"
        "- **Author:** Tester\n\n"
        "La lluvia cae suave. The city wakes up slowly.\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "-m", "app.diglot", str(tmp_path)],
        cwd=str(Path(__file__).resolve().parents[1]),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "CLI Sample" in proc.stdout
    assert "target  :" in proc.stdout
    assert "spanish :" not in proc.stdout


def test_subpackage_loc_complexity_and_import_hygiene() -> None:
    for subpkg in ("diglot", "languages"):
        for path in sorted((CORE_APP / subpkg).rglob("*.py")):
            lines = path.read_text(encoding="utf-8").splitlines()
            assert len(lines) < 450, f"{path.relative_to(CORE_APP)} has {len(lines)} LOC (>= 450)"

    # No file under packages/core/app/ should import private _script_predicate.
    for path in sorted(CORE_APP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                imported = {alias.name for alias in node.names}
                assert "_script_predicate" not in imported, f"private _script_predicate imported in {path}"

    # No lazy local imports from app.diglot into app.languages.types.
    for path in sorted((CORE_APP / "diglot").rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        assert "_has_spanish" not in source, f"legacy _has_spanish found in {path}"
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for child in ast.walk(node):
                    if isinstance(child, ast.ImportFrom) and child.module and "languages.types" in child.module:
                        raise AssertionError(f"lazy import from languages.types in {path}:{node.name}")

    # Verify parse_spans and parse_article cyclomatic complexity < 15.
    for rel, fn_name in (("diglot/spans.py", "parse_spans"), ("diglot/markdown.py", "parse_article")):
        tree = ast.parse((CORE_APP / rel).read_text(encoding="utf-8"), filename=rel)
        fn = next(
            n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == fn_name
        )
        cc = _cyclomatic_complexity(fn)
        assert cc < 15, f"{rel}:{fn_name} CC={cc} (>= 15)"

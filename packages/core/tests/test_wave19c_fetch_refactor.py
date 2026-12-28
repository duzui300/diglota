"""Unit tests for Wave 19C: fetch stage split, AST complexity, acyclic imports, and EPUB block normalization."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import fetch
from app.fetch import blocks, dom, jsonld, local, metadata, readability


def _cyclomatic(node: ast.AST) -> int:
    score = 1
    for child in ast.walk(node):
        if isinstance(
            child,
            (
                ast.If,
                ast.While,
                ast.For,
                ast.AsyncFor,
                ast.ExceptHandler,
                ast.With,
                ast.AsyncWith,
                ast.IfExp,
                ast.Assert,
                ast.comprehension,
            ),
        ):
            score += 1
        elif isinstance(child, ast.BoolOp):
            score += len(child.values) - 1
    return score


def test_split_submodules_work_in_isolation() -> None:
    # blocks.py
    norm = blocks.normalize_blocks(
        [
            {"kind": "h", "text": "Lead Title"},
            {"kind": "p", "text": "First paragraph with enough words to count."},
            {"kind": "p", "text": "First paragraph with enough words to count."},
            {"kind": "h", "text": "A" * 125},
            {"kind": "h", "text": "Trailing Heading"},
        ],
        title=None,
        byline="Author Name",
        min_words=5,
        dedupe=True,
    )
    assert norm["title"] == "Lead Title"
    assert norm["byline"] == "Author Name"
    assert len(norm["blocks"]) == 2
    assert norm["blocks"][0]["kind"] == "p"
    assert norm["blocks"][1] == {"kind": "p", "text": "A" * 125}
    assert norm["meets_min_words"] is True

    # jsonld.py
    parsed = jsonld._parse_json_ld(
        [
            '{"@type": "NewsArticle", "headline": "LD Title", "author": {"name": "Ada"}, '
            '"url": "https://example.com/ld", "isAccessibleForFree": "true", '
            '"articleBody": "' + ("Reading builds fluency across chapters. " * 6) + '"}'
        ]
    )
    assert parsed["headline"] == "LD Title"
    assert parsed["author"] == "Ada"
    assert parsed["url"] == "https://example.com/ld"
    assert parsed["is_accessible_for_free"] is True
    fallback = jsonld._extract_jsonld_fallback(parsed, title=None, byline=None, min_words=10, pair=None)
    assert fallback is not None
    assert fallback["title"] == "LD Title"
    assert fallback["byline"] == "Ada"

    # metadata.py
    builder = dom._TreeBuilder()
    builder.feed(
        '<html lang="es"><head>'
        '<link rel="canonical" href="https://example.com/post">'
        '<meta property="og:title" content="Meta Title">'
        '<meta name="author" content="Elena Morales">'
        "</head><body><p>By Ignored Inline</p></body></html>"
    )
    builder.close()
    assert metadata._find_lang(builder.root) == "es"
    assert metadata._find_canonical(builder.root) == "https://example.com/post"
    assert metadata._page_title(builder.root, builder.title_text) == "Meta Title"
    assert metadata._find_byline(builder.root) == "Elena Morales"


def test_backward_compatible_reexports_in_fetch_and_readability() -> None:
    expected_from_blocks = (
        "_CITATION_RE",
        "_DOI_RE",
        "_FULLNAME_CITE_RE",
        "_JOURNAL_RE",
        "_QUOTED_TITLE_RE",
        "_YEAR_PAREN_RE",
        "_looks_like_citation",
        "_looks_like_headline",
        "blocks_from_text",
        "normalize_blocks",
        "split_paragraphs",
    )
    expected_from_jsonld = (
        "_ARTICLE_JSONLD_TYPES",
        "_iter_jsonld_objects",
        "_jsonld_accessible_flag",
        "_jsonld_author",
        "_jsonld_types",
        "_jsonld_url",
        "_parse_json_ld",
    )
    expected_from_metadata = (
        "_BYLINE_RE",
        "_DATE_WORDS",
        "_diagnose_short_html",
        "_find_byline",
        "_find_canonical",
        "_find_lang",
        "_page_title",
    )

    for name in expected_from_blocks:
        assert getattr(fetch, name) is getattr(blocks, name)
        assert getattr(readability, name) is getattr(blocks, name)
    for name in expected_from_jsonld:
        assert getattr(fetch, name) is getattr(jsonld, name)
        assert getattr(readability, name) is getattr(jsonld, name)
    for name in expected_from_metadata:
        assert getattr(fetch, name) is getattr(metadata, name)
        assert getattr(readability, name) is getattr(metadata, name)


def test_epub_xhtml_uses_shared_120_char_heading_threshold_and_dedupe() -> None:
    heading_120 = "H" * 120
    heading_121 = "L" * 121
    xhtml = (
        "<html><body>"
        "<h1>Chapter Title</h1>"
        "<p>Opening paragraph with clear prose.</p>"
        "<p>Opening paragraph with clear prose.</p>"
        f"<h2>{heading_120}</h2>"
        "<p>Middle paragraph after a valid heading.</p>"
        f"<h3>{heading_121}</h3>"
        "<p>Closing paragraph after an overlong heading.</p>"
        "</body></html>"
    )
    title, joined, words = local._extract_epub_xhtml(xhtml)
    assert title == "Chapter Title"
    assert joined.count("Opening paragraph with clear prose.") == 1
    assert f"## {heading_120}" in joined
    assert f"## {heading_121}" not in joined
    assert heading_121 in joined
    assert words > 0


def test_fetch_modules_complexity_and_size_limits() -> None:
    fetch_dir = Path(__file__).resolve().parents[1] / "app" / "fetch"
    checked_files = ("dom.py", "blocks.py", "jsonld.py", "metadata.py", "readability.py", "local.py")

    readability_lines = len((fetch_dir / "readability.py").read_text(encoding="utf-8").splitlines())
    assert readability_lines < 350, f"readability.py has {readability_lines} lines (>=350)"

    for filename in checked_files:
        path = fetch_dir / filename
        assert path.is_file(), f"Missing expected module {filename}"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cc = _cyclomatic(node)
                loc = (node.end_lineno or node.lineno) - node.lineno + 1
                assert cc < 15, f"{filename}:{node.name} has CC={cc} (>=15)"
                assert loc < 120, f"{filename}:{node.name} has LOC={loc} (>=120)"


def test_fetch_package_import_graph_is_acyclic_and_layered() -> None:
    fetch_dir = Path(__file__).resolve().parents[1] / "app" / "fetch"
    allowed_deps: dict[str, set[str]] = {
        "dom": set(),
        "http": set(),
        "lang_detect": set(),
        "blocks": {"dom", "http", "lang_detect"},
        "metadata": {"dom", "http"},
        "jsonld": {"blocks", "dom", "http"},
        "local": {"blocks", "dom", "http"},
        "readability": {"blocks", "jsonld", "lang_detect", "metadata", "dom", "http"},
        "__init__": {"blocks", "dom", "http", "jsonld", "lang_detect", "local", "metadata", "readability"},
    }

    graph: dict[str, set[str]] = {}
    for py_file in sorted(fetch_dir.glob("*.py")):
        mod_name = py_file.stem
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        deps: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
                deps.add(node.module.split(".", 1)[0])
        graph[mod_name] = deps
        assert deps <= allowed_deps[mod_name], f"{mod_name}.py has disallowed fetch imports: {deps}"

    # Verify DFS acyclicity across the whole fetch package.
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(mod: str) -> None:
        if mod in visited:
            return
        assert mod not in visiting, f"Circular import detected involving {mod}"
        visiting.add(mod)
        for dep in graph.get(mod, set()):
            visit(dep)
        visiting.remove(mod)
        visited.add(mod)

    for module_name in graph:
        visit(module_name)

"""Unit tests for the Wave 9A-1 package refactor of net, fetch, and ingest."""

from __future__ import annotations

import ast
import io
import ssl
import sys
import urllib.error
import zipfile
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import fetch, ingest, net
from app.fetch.local import _extract_epub_chapters, _parse_epub_opf, _validate_epub_archive
from app.fetch.readability import _score_candidate_node
from app.ingest.compat import call_compat
from app.net.client import _classify_request_error
from app.net.redirect import validate_redirect


def test_facade_reexports_and_article_import_error_alias() -> None:
    assert ingest.ArticleImportError is ingest.ImportError_
    assert issubclass(ingest.ArticleImportError, RuntimeError)

    for attr in ("socket", "ssl", "_brotli", "_build_opener", "decompress_bounded", "_DEFAULT_SSL_CONTEXT"):
        assert hasattr(net, attr)
    for attr in ("fetch_url", "extract_article", "choose_focus_vocabulary", "weave_chunk", "ArticleImportError"):
        assert hasattr(ingest, attr)
    for attr in ("ipaddress", "socket", "FetchError", "extract_article", "extract_local_document"):
        assert hasattr(fetch, attr)


def test_shared_validate_redirect_enforces_security_invariants() -> None:
    policy = net.HttpPolicy(allow_private=True, max_redirects=2)
    pinned: dict[tuple[str, int], tuple[tuple[int, tuple[Any, ...]], ...]] = {}
    visited: dict[str, int] = {}

    decision = validate_redirect(
        current_url="https://example.com/a",
        location="https://other.example/b",
        method="GET",
        status_code=302,
        policy=policy,
        pinned_targets=pinned,
        hop_count=0,
        visited=visited,
    )
    assert decision.new_url == "https://other.example/b"
    assert decision.cross_origin is True
    assert decision.preserve_method_and_body is False
    assert decision.hop_count == 1

    with pytest.raises(net.NetError) as downgrade:
        validate_redirect(
            current_url="https://example.com/a",
            location="http://example.com/b",
            method="GET",
            status_code=302,
            policy=policy,
            pinned_targets=pinned,
            hop_count=0,
            visited={},
        )
    assert downgrade.value.code == "https_downgrade"

    with pytest.raises(net.NetError) as post_drop:
        validate_redirect(
            current_url="https://example.com/a",
            location="https://example.com/b",
            method="POST",
            status_code=302,
            policy=policy,
            pinned_targets=pinned,
            hop_count=0,
            visited={},
        )
    assert post_drop.value.code == "redirect_method_change"

    with pytest.raises(net.NetError) as too_many:
        validate_redirect(
            current_url="https://example.com/a",
            location="https://example.com/c",
            method="GET",
            status_code=302,
            policy=policy,
            pinned_targets=pinned,
            hop_count=2,
            visited={},
        )
    assert too_many.value.code == "too_many_redirects"

    loop_visited = {"https://example.com/loop": 3}
    with pytest.raises(net.NetError) as loop_err:
        validate_redirect(
            current_url="https://example.com/loop",
            location="https://example.com/loop",
            method="GET",
            status_code=302,
            policy=net.HttpPolicy(allow_private=True, max_redirects=10),
            pinned_targets=pinned,
            hop_count=0,
            visited=loop_visited,
            max_repeats=4,
        )
    assert loop_err.value.code == "too_many_redirects"


def test_classify_request_error_unifies_transport_errors() -> None:
    policy = net.HttpPolicy(allow_private=True)

    tls_err, retry_after = _classify_request_error(
        urllib.error.URLError(ssl.SSLCertVerificationError(1, "bad cert")),
        url="https://example.com/",
        policy=policy,
    )
    assert tls_err.code == "tls_error"
    assert tls_err.retryable is False
    assert retry_after is None

    timeout_err, _ = _classify_request_error(
        TimeoutError("timed out"),
        url="https://example.com/",
        policy=policy,
    )
    assert timeout_err.code == "timeout"
    assert timeout_err.retryable is True

    wrapped_net = net.NetError("blocked", code="ssrf_blocked", retryable=False)
    unwrapped, _ = _classify_request_error(
        urllib.error.URLError(wrapped_net),
        url="https://example.com/",
        policy=policy,
    )
    assert unwrapped is wrapped_net


def test_call_compat_filters_kwargs_without_swallowing_internal_type_error() -> None:
    def legacy_stub(text: str, pair: str = "es") -> tuple[str, str]:
        return text, pair

    assert call_compat(legacy_stub, "hello", pair="fr", unsupported_kw=123) == ("hello", "fr")

    def var_kw_stub(text: str, **kwargs: Any) -> dict[str, Any]:
        return {"text": text, **kwargs}

    assert call_compat(var_kw_stub, "hi", a=1, b=2) == {"text": "hi", "a": 1, "b": 2}

    def buggy_callee(text: str) -> int:
        return len(text) + "not-an-int"  # type: ignore[operator]

    with pytest.raises(TypeError):
        call_compat(buggy_callee, "hi", extra_kw=True)


def test_shared_candidate_scoring_and_epub_helpers() -> None:
    builder = fetch._TreeBuilder()
    builder.feed("<article class='post-content'><p>One two three four five six seven eight nine ten.</p></article>")
    builder.close()
    fetch._compute_dom_metrics(builder.root)
    article = next(iter(builder.root.find_all({"article"})))
    assert _score_candidate_node(article, 10) > 0

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>',
        )
        zf.writestr(
            "OEBPS/content.opf",
            "<package><metadata><dc:title xmlns:dc='http://purl.org/dc/elements/1.1/'>Sample Book</dc:title></metadata>"
            "<manifest><item id='c1' href='ch1.xhtml' media-type='application/xhtml+xml'/></manifest>"
            "<spine><itemref idref='c1'/></spine></package>",
        )
        zf.writestr(
            "OEBPS/ch1.xhtml",
            "<html><body><h1>Chapter One</h1><p>" + ("word " * 30) + "</p></body></html>",
        )
    buf.seek(0)
    with zipfile.ZipFile(buf, "r") as zf:
        lookup = _validate_epub_archive(zf)
        assert "OEBPS/content.opf" in lookup
        title, manifest, spine = _parse_epub_opf(lambda p: zf.read(lookup[p]), "book.epub")
        assert title == "Sample Book"
        assert spine == ["c1"]
        chapters = _extract_epub_chapters(lambda p: zf.read(lookup[p]), manifest, spine, pair=None)
        assert len(chapters) == 1
        assert chapters[0]["title"] == "Chapter One"


def test_refactored_packages_stay_below_complexity_and_length_limits() -> None:
    app_root = Path(__file__).resolve().parents[1] / "app"

    def cyclomatic(node: ast.AST) -> int:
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

    for pkg in ("net", "fetch", "ingest"):
        pkg_dir = app_root / pkg
        assert pkg_dir.is_dir()
        for py_file in sorted(pkg_dir.glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    cc = cyclomatic(node)
                    loc = (node.end_lineno or node.lineno) - node.lineno + 1
                    assert cc < 25, f"{py_file.name}:{node.name} has CC={cc} (>=25)"
                    assert loc < 120, f"{py_file.name}:{node.name} has LOC={loc} (>=120)"
                if pkg == "ingest" and isinstance(node, ast.ExceptHandler):
                    if isinstance(node.type, ast.Name):
                        assert node.type.id != "TypeError", f"Unexpected except TypeError in {py_file.name}"

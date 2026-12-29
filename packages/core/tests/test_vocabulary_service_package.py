"""Unit and architectural tests for the modular app.services.vocabulary package."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app import server, services
from app.api.routes import vocabulary as vocab_routes
from app.diglot import Article, Block, Span
from app.languages import deterministic_ipa, get_pair
from app.services import vocabulary as vocab_service
from app.services.vocabulary import (
    _CLOZE_MISS_TTL_SECONDS,
    _collect_uncovered_article_tokens,
    build_article_glossary_payload,
    csv_safe,
    save_vocabulary_word,
    update_vocabulary_word,
)
from app.store import Store

REPO_ROOT = Path(__file__).resolve().parents[3]
VOCAB_PKG_DIR = REPO_ROOT / "packages" / "core" / "app" / "services" / "vocabulary"
VOCAB_ROUTE_PATH = REPO_ROOT / "packages" / "core" / "app" / "api" / "routes" / "vocabulary.py"


def _mccabe_complexity(node: ast.AST) -> int:
    """Compute McCabe cyclomatic complexity for a single function/method AST node."""
    complexity = 1
    for child in ast.walk(node):
        if isinstance(
            child,
            (
                ast.If,
                ast.For,
                ast.AsyncFor,
                ast.While,
                ast.IfExp,
                ast.ExceptHandler,
                ast.With,
                ast.AsyncWith,
            ),
        ):
            complexity += 1
        elif isinstance(child, ast.BoolOp):
            complexity += len(child.values) - 1
        elif isinstance(child, ast.comprehension):
            complexity += 1 + len(child.ifs)
    return complexity


# ------------------------------------------------------------------ package structure & invariants --


def test_vocabulary_package_layout_and_compatibility_reexports() -> None:
    expected_files = {
        "__init__.py",
        "article_glossary.py",
        "csv_export.py",
        "deck.py",
        "review_cloze.py",
    }
    actual_files = {p.name for p in VOCAB_PKG_DIR.glob("*.py")}
    assert expected_files.issubset(actual_files)
    assert not (REPO_ROOT / "packages" / "core" / "app" / "services" / "vocabulary.py").exists()

    assert services.build_article_glossary_payload is build_article_glossary_payload
    assert services.save_vocabulary_word is save_vocabulary_word
    assert services.update_vocabulary_word is update_vocabulary_word
    assert vocab_service._CLOZE_MISS_TTL_SECONDS == _CLOZE_MISS_TTL_SECONDS == 86_400
    assert callable(_collect_uncovered_article_tokens)
    assert vocab_routes._csv_safe is csv_safe

    # All 14 vocabulary route handlers remain re-exported by app.server
    for name in (
        "article_glossary",
        "delete_word",
        "export_csv",
        "glossary",
        "lookup",
        "lookups",
        "review_cloze",
        "review_queue",
        "save_word",
        "submit_review",
        "undo_review",
        "update_word",
        "vocabulary_index",
        "words",
    ):
        assert getattr(server, name) is getattr(vocab_routes, name)


def test_vocabulary_route_thin_adapter_boundaries() -> None:
    source = VOCAB_ROUTE_PATH.read_text(encoding="utf-8")
    assert 'getattr(index, "entries", None)' not in source
    assert "resolve_surface_ipa" not in source

    tree = ast.parse(source, filename=str(VOCAB_ROUTE_PATH))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert all(alias.name != "resolve_surface_ipa" for alias in node.names)


def test_vocabulary_package_and_routes_cyclomatic_complexity_within_limit() -> None:
    checked_targets: dict[str, int] = {}
    paths = [*sorted(VOCAB_PKG_DIR.glob("*.py")), VOCAB_ROUTE_PATH]
    assert len(paths) >= 6

    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cc = _mccabe_complexity(node)
                assert cc <= 10, f"{path.name}:{node.name} has CC={cc} (limit 10)"
                checked_targets[node.name] = cc

    for key_fn in ("list_deck_words", "article_glossary_entries", "resolve_review_cloze", "update_word"):
        assert key_fn in checked_targets
        assert checked_targets[key_fn] <= 10


# ------------------------------------------------------------------ build_article_glossary_payload --


def test_build_article_glossary_payload_active_and_cross_pair_merging() -> None:
    es_pair = get_pair("en-es")
    article = Article(
        slug="sample-es",
        title="Sample Spanish",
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
                    Span(lang="en", text="In"),
                    Span(lang="es", text="la casa y el perro"),
                ],
            )
        ],
        vocab=[],
        grammar=[],
        language_pair="en-es",
        target_lang="es",
    )

    class _StubLibrary:
        def get(self, slug: str) -> Any:
            return SimpleNamespace(article=article) if slug == "sample-es" else None

    class _StubLexEntry:
        def __init__(self, term: str, gloss: str, ipa: str = "") -> None:
            self.term = term
            self._gloss = gloss
            self._ipa = ipa

        def to_dict(self) -> dict[str, Any]:
            out: dict[str, Any] = {"term": self.term, "gloss": self._gloss, "source": "lexicon"}
            if self._ipa:
                out["ipa"] = self._ipa
            return out

    class _StubLexicons:
        def lookup_many(self, tokens: list[str], *, pair: Any) -> dict[str, Any]:
            hits: dict[str, Any] = {}
            for tok in tokens:
                if tok.lower() == "casa":
                    hits["w:casa"] = _StubLexEntry("casa", "house (lex)", "/lex-casa/")
                elif tok.lower() == "perro":
                    hits["w:perro"] = _StubLexEntry("perro", "dog (lex)", "/lex-perro/")
            return hits

    class _StubIndex:
        def __init__(self, entries: dict[str, list[Any]] | None) -> None:
            if entries is not None:
                self.entries = entries

        def compact_keys(self) -> set[str]:
            return {"w:el"}

    lib: Any = _StubLibrary()
    lex: Any = _StubLexicons()

    glossary_data: dict[str, list[Any]] = {
        "w:casa": [{"term": "casa", "gloss": "house (glossary)", "article": "sample-es", "ipa": "/glos-casa/"}],
        "w:el": [{"term": "el", "gloss": "the", "article": "sample-es", "ipa": "/el/"}],
    }

    # 1. Active pair: returns lexicon entries only; glossary entries suppress IPA fallback
    active_payload = build_article_glossary_payload(
        lib,
        lex,
        slug="sample-es",
        pair=es_pair,
        active_pair_id="en-es",
        glossary_index=_StubIndex(glossary_data),
    )
    assert active_payload["slug"] == "sample-es"
    assert active_payload["count"] == 2
    assert set(active_payload["entries"].keys()) == {"w:casa", "w:perro"}
    assert active_payload["entries"]["w:casa"][0]["gloss"] == "house (lex)"
    assert active_payload["base_entries"] == {}
    assert "w:el" not in active_payload["ipa"]
    assert "w:casa" not in active_payload["ipa"]
    assert active_payload["ipa"]["w:la"] == deterministic_ipa("la", "es")

    # 2. Cross pair: merges article glossary entries ahead of lexicon entries on shared keys
    cross_payload = build_article_glossary_payload(
        lib,
        lex,
        slug="sample-es",
        pair=es_pair,
        active_pair_id="en-fr",
        glossary_index=_StubIndex(glossary_data),
    )
    assert cross_payload["count"] == 3
    assert [item["gloss"] for item in cross_payload["entries"]["w:casa"]] == [
        "house (glossary)",
        "house (lex)",
    ]
    assert cross_payload["entries"]["w:el"][0]["gloss"] == "the"
    assert "w:el" not in cross_payload["ipa"]
    assert cross_payload["ipa"]["w:la"] == deterministic_ipa("la", "es")

    # 3. Index without an ``entries`` attribute falls back cleanly to empty dict
    minimal_payload = build_article_glossary_payload(
        lib,
        lex,
        slug="sample-es",
        pair=es_pair,
        active_pair_id="en-fr",
        glossary_index=_StubIndex(None),
    )
    assert set(minimal_payload["entries"].keys()) == {"w:casa", "w:perro"}
    assert minimal_payload["ipa"]["w:el"] == deterministic_ipa("el", "es")


# ------------------------------------------------------------------ save_vocabulary_word & update_vocabulary_word --


def test_save_and_update_vocabulary_word_directly_without_fastapi(tmp_path: Path) -> None:
    store = Store(tmp_path / "vocab.db")
    try:
        es_pair = get_pair("en-es")

        class _StubArticle:
            title = "Morning Coffee"

            def context_with_runs_for(self, term: str) -> tuple[str, list[dict[str, str]]]:
                return f"Ella toma {term}.", [{"role": "target", "text": term}]

            def context_runs_for(self, context: str) -> list[dict[str, str]]:
                return [{"role": "target", "text": context}]

        class _StubLibrary:
            def get(self, slug: str) -> Any:
                return SimpleNamespace(article=_StubArticle()) if slug == "coffee-1" else None

        lib: Any = _StubLibrary()

        # 1. Save resolves deterministic IPA and hydrates missing context & runs
        saved = save_vocabulary_word(
            store,
            lib,
            pair=es_pair,
            term="casa",
            gloss="house",
            article_slug="coffee-1",
            context="",
            context_runs=None,
        )
        assert saved["total"] == 1
        word = saved["word"]
        word_id = word["id"]
        assert word["ipa"] == deterministic_ipa("casa", "es")
        assert word["context"] == "Ella toma casa."
        assert word["context_runs"] == [{"role": "target", "text": "casa"}]
        assert word["language_pair"] == "en-es"

        # 2. Update missing word returns None
        assert update_vocabulary_word(store, lib, word_id=999999, raw_changes={"gloss": "x"}) is None

        # 3. Update trims strings, converts blank strings to None, hydrates article_title, and updates IPA
        updated = update_vocabulary_word(
            store,
            lib,
            word_id=word_id,
            raw_changes={"gloss": "  home  ", "note": "   ", "ipa": "/ˈka.sa/"},
        )
        assert updated is not None
        assert updated["word"]["gloss"] == "home"
        assert updated["word"]["note"] is None
        assert updated["word"]["ipa"] == "/ˈka.sa/"
        assert updated["word"]["article_title"] == "Morning Coffee"

        # 4. Clearing IPA with blank string sets ipa=None without triggering deterministic fallback
        cleared = update_vocabulary_word(
            store,
            lib,
            word_id=word_id,
            raw_changes={"ipa": "   "},
        )
        assert cleared is not None
        assert cleared["word"]["ipa"] is None

        # 5. Empty changes is a safe no-op that still hydrates article_title
        noop = update_vocabulary_word(store, lib, word_id=word_id, raw_changes={})
        assert noop is not None
        assert noop["word"]["gloss"] == "home"
        assert noop["word"]["article_title"] == "Morning Coffee"
    finally:
        store.close()

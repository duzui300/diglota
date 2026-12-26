"""Unit tests for CoverageCache, extracted vocabulary/TTS helpers, and import boundaries."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app import library as library_module
from app import vocab as vocab_module
from app.languages import get_pair_or_default
from app.library_coverage import CoverageCache
from app.tts import resolve_voice
from app.tutor import _trim_answer, trim_answer


def _fake_article(slug: str, *, language_pair: str | None = "en-es") -> Any:
    return SimpleNamespace(slug=slug, language_pair=language_pair)


def test_coverage_cache_key_resolution_and_lazy_deck_provider() -> None:
    cache = CoverageCache(default_pair_id="en-es")
    article = _fake_article("a1")
    provider_calls = 0
    measure_calls = 0

    def provider() -> list[dict[str, Any]]:
        nonlocal provider_calls
        provider_calls += 1
        return [{"term": "casa", "lemma": "casa", "gloss": "house"}]

    def measure(_art: Any, _deck: list[dict[str, Any]], **_kwargs: Any) -> dict[str, Any]:
        nonlocal measure_calls
        measure_calls += 1
        return {"text": {"token_ratio": 0.5}}

    first = cache.get_or_compute(
        article, revision=1, measure=measure, deck_rev=7, deck_provider=provider
    )
    second = cache.get_or_compute(
        article, revision=1, measure=measure, deck_rev=7, deck_provider=provider
    )
    assert first == second == {"text": {"token_ratio": 0.5}}
    assert provider_calls == 1
    assert measure_calls == 1

    # Clear forces recomputation
    cache.clear()
    cache.get_or_compute(article, revision=1, measure=measure, deck_rev=7, deck_provider=provider)
    assert provider_calls == 2
    assert measure_calls == 2


def test_coverage_cache_prunes_stale_revisions_and_respects_512_entry_cap() -> None:
    cache = CoverageCache(default_pair_id="en-es")
    art = _fake_article("a1", language_pair="en-es")
    art_fr = _fake_article("f1", language_pair="en-fr")

    def measure(article: Any, _deck: list[dict[str, Any]], **_kwargs: Any) -> dict[str, Any]:
        return {"slug": article.slug}

    cache.get_or_compute(art, revision=1, measure=measure, deck=[], deck_rev=1)
    cache.get_or_compute(art_fr, revision=1, measure=measure, deck=[], deck_rev=1)
    # Updating deck_rev for en-es prunes stale en-es revision 1 but preserves en-fr revision 1.
    cache.get_or_compute(art, revision=1, measure=measure, deck=[], deck_rev=2)
    keys = list(cache._entries.keys())
    assert (1, ("rev", "en-es", 1), "a1") not in keys
    assert (1, ("rev", "en-es", 2), "a1") in keys
    assert (1, ("rev", "en-fr", 1), "f1") in keys

    # Fill to 512 entries with an older signature, then insert a new entry at a new signature.
    cache.clear()
    for idx in range(512):
        cache.get_or_compute(
            _fake_article(f"old-{idx}"),
            revision=1,
            measure=measure,
            deck=[],
            sig=100,
        )
    assert len(cache._entries) == 512

    cache.get_or_compute(
        _fake_article("fresh-0"),
        revision=2,
        measure=measure,
        deck=[],
        sig=200,
    )
    assert len(cache._entries) == 1
    assert (2, ("sig", 200), "fresh-0") in cache._entries


def test_coverage_cache_resolve_batch_memoizes_stems_per_pair_and_unified_fallback(
    monkeypatch,
) -> None:
    cache = CoverageCache(default_pair_id="en-es")
    articles = [
        _fake_article("es-1", language_pair="en-es"),
        _fake_article("es-2", language_pair=None),
        _fake_article("fr-1", language_pair="en-fr"),
        _fake_article("fr-2", language_pair="en-fr"),
    ]
    stems_calls: list[str] = []
    orig_known_stems = vocab_module.known_stems

    def counting_stems(deck: list[dict[str, Any]], *, pair: Any = None) -> set[str]:
        stems_calls.append(pair.id)
        return orig_known_stems(deck, pair=pair)

    monkeypatch.setattr(vocab_module, "known_stems", counting_stems)

    provider_calls = 0

    def provider() -> list[dict[str, Any]]:
        nonlocal provider_calls
        provider_calls += 1
        return [{"term": "casa", "lemma": "casa", "gloss": "house"}]

    def measure(article: Any, _deck: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        return {
            "slug": article.slug,
            "has_stems": kwargs.get("known_stems") is not None,
            "has_norm": kwargs.get("known_norm") is not None,
        }

    batch1 = cache.resolve_batch(
        articles,
        revision=3,
        measure=measure,
        deck_rev=4,
        deck_provider=provider,
        pair_id="en-es",
    )
    assert set(batch1.keys()) == {"es-1", "es-2", "fr-1", "fr-2"}
    assert all(v["has_stems"] and v["has_norm"] for v in batch1.values())
    # Only one deck_provider call and one known_stems call per distinct pair!
    assert provider_calls == 1
    assert stems_calls == ["en-es", "en-fr"]

    # Second warm batch hits cache with zero provider or stems calls.
    batch2 = cache.resolve_batch(
        articles,
        revision=3,
        measure=measure,
        deck_rev=4,
        deck_provider=provider,
        pair_id="en-es",
    )
    assert batch2 == batch1
    assert provider_calls == 1
    assert stems_calls == ["en-es", "en-fr"]


def test_dead_library_helpers_removed() -> None:
    assert not hasattr(library_module, "_head")
    assert not hasattr(library_module, "vocab_head")
    assert not hasattr(library_module.Library, "coverage_ratios")


def test_resolve_voice_overrides_and_lang_inference() -> None:
    active_pair = get_pair_or_default("en-es")
    # Explicit requested voice always wins
    assert (
        resolve_voice(
            role="target",
            requested_voice="  custom_voice  ",
            tts_voices="{}",
            active_pair=active_pair,
            provider="openai",
        )
        == "custom_voice"
    )
    # Infer base-target pair from lang when target differs from active pair
    voices = json.dumps({"openai": {"en-fr": {"target": "shimmer"}}})
    assert (
        resolve_voice(
            role="target",
            requested_voice=None,
            tts_voices=voices,
            active_pair=active_pair,
            lang="fr-FR",
            provider="openai",
        )
        == "shimmer"
    )


def test_public_trim_answer_export_and_alias() -> None:
    assert _trim_answer is trim_answer
    assert trim_answer("short text") == "short text"


def test_zero_circular_imports_in_core_app() -> None:
    app_root = Path(__file__).resolve().parents[1] / "app"
    graph: dict[str, set[str]] = {}
    for py_file in sorted(app_root.rglob("*.py")):
        rel = py_file.relative_to(app_root).with_suffix("")
        parts = list(rel.parts)
        is_init = parts[-1] == "__init__"
        if is_init:
            mod = "app" if len(parts) == 1 else "app." + ".".join(parts[:-1])
            pkg_parts = mod.split(".")
        else:
            mod = "app." + ".".join(parts)
            pkg_parts = mod.split(".")[:-1]
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        deps: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.level > 0:
                base = pkg_parts[: len(pkg_parts) - (node.level - 1)]
                target = ".".join([*base, *node.module.split(".")]) if node.module else ".".join(base)
                if target != mod and target.startswith("app"):
                    deps.add(target)
        graph[mod] = deps

    # Domain and service layers must never import from the HTTP API layer.
    for mod, deps in graph.items():
        if mod.startswith(("app.services", "app.tts", "app.ingest")) or mod in (
            "app.library",
            "app.library_coverage",
            "app.lexicon",
            "app.glossary",
            "app.tutor",
        ):
            assert not any(d == "app.api" or d.startswith("app.api.") for d in deps), (
                f"{mod} imports from app.api: {sorted(deps)}"
            )

    # Detect top-level import cycles via DFS
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(node: str, path: list[str]) -> None:
        visiting.add(node)
        for nxt in graph.get(node, ()):
            if nxt not in graph:
                continue
            assert nxt not in visiting, f"Circular import detected: {' -> '.join([*path, nxt])}"
            if nxt not in visited:
                dfs(nxt, [*path, nxt])
        visiting.remove(node)
        visited.add(node)

    for module in graph:
        if module not in visited:
            dfs(module, [module])

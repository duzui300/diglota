"""Regression tests for lightweight frontmatter indexing and lazy per-pair hydration."""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.library as library_mod
from app.diglot import parse_article, parse_file
from app.library import Library

REPO_ROOT = Path(__file__).resolve().parents[3]
CORPUS_DIR = REPO_ROOT / "corpus"


def _spy_safe_parse(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    parsed: list[Path] = []
    real_safe_parse = library_mod._safe_parse

    def spy(path: Path) -> Any:
        parsed.append(path)
        return real_safe_parse(path)

    monkeypatch.setattr(library_mod, "_safe_parse", spy)
    return parsed


def test_cold_index_queries_never_parse_single_lesson_corpus_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parsed = _spy_safe_parse(monkeypatch)
    lib = Library(CORPUS_DIR, tmp_path / "lib")

    starter_pairs = lib.starter_pair_ids()
    total_len = len(lib)
    all_slugs = lib.slugs()
    passages = lib.passages_per_file()

    assert parsed == [], f"Expected 0 full parses for index-only queries, got {len(parsed)}"
    assert len(starter_pairs) == 38
    assert starter_pairs == sorted(starter_pairs)
    assert "en-es" in starter_pairs
    assert "en-ja" in starter_pairs
    assert total_len == 172
    assert len(all_slugs) == 172
    assert len(passages) == 172
    assert all(count == 1 for count in passages.values())


def test_cold_all_for_pair_parses_only_matching_files_and_matches_eager(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parsed = _spy_safe_parse(monkeypatch)
    lib = Library(CORPUS_DIR, tmp_path / "lib")

    en_es_entries = lib.all(pair_id="en-es")
    assert len(en_es_entries) == 8
    assert len(parsed) == 8
    assert all(entry.article.language_pair == "en-es" for entry in en_es_entries)

    # Verify exact parity with eager parse_file for every returned en-es article.
    for entry in en_es_entries:
        assert entry.path is not None
        eager_articles = parse_file(entry.path)
        assert len(eager_articles) == 1
        assert entry.article.slug == eager_articles[0].slug
        assert entry.article.title == eager_articles[0].title
        assert entry.article.language_pair == eager_articles[0].language_pair
        assert entry.article.stats() == eager_articles[0].stats()

    # Subsequent warm calls invoke zero additional parses.
    parsed.clear()
    warm_entries = lib.all(pair_id="en-es")
    assert [e.article.slug for e in warm_entries] == [e.article.slug for e in en_es_entries]
    assert parsed == []

    # Switching to en-ja parses only en-ja files and caches them.
    en_ja_entries = lib.all(pair_id="en-ja")
    assert len(en_ja_entries) > 0
    assert len(parsed) == len(en_ja_entries)
    assert all(entry.article.language_pair == "en-ja" for entry in en_ja_entries)

    parsed.clear()
    assert [e.article.slug for e in lib.all(pair_id="en-ja")] == [e.article.slug for e in en_ja_entries]
    assert parsed == []


def test_cold_get_parses_only_owning_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    parsed = _spy_safe_parse(monkeypatch)
    lib = Library(CORPUS_DIR, tmp_path / "lib")

    # Unknown slug triggers zero full parses.
    assert lib.get("does-not-exist-in-corpus") is None
    assert parsed == []

    target_slug = lib.slugs()[0]
    entry = lib.get(target_slug)
    assert entry is not None
    assert entry.article.slug == target_slug
    assert len(parsed) == 1
    assert entry.path == parsed[0]

    # Exact match with eager parse_file.
    eager = parse_file(entry.path)[0]
    assert entry.article.title == eager.title
    assert entry.article.language_pair == eager.language_pair

    # Second get() hits memory cache with 0 parses.
    parsed.clear()
    assert lib.get(target_slug) is entry
    assert parsed == []


def test_imported_file_overrides_corpus_slug_lazily_and_updates_starter_pairs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus_dir = tmp_path / "corpus"
    lib_dir = tmp_path / "lib"
    corpus_dir.mkdir()
    lib_dir.mkdir()

    corpus_md = (
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Corpus Original\n"
        "- **Language Pair:** en-es\n\n"
        "El **gato** (*the cat*) duerme in the sun.\n"
    )
    imported_md = (
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Imported Override\n"
        "- **Language Pair:** en-fr\n\n"
        "Le **chat** (*the cat*) dort in the sun.\n"
    )
    (corpus_dir / "shared-slug.md").write_text(corpus_md, encoding="utf-8")
    (lib_dir / "shared-slug.md").write_text(imported_md, encoding="utf-8")

    parsed = _spy_safe_parse(monkeypatch)
    lib = Library(corpus_dir, lib_dir)

    assert len(lib) == 1
    assert lib.slugs() == ["shared-slug"]
    assert lib.starter_pair_ids() == []
    assert parsed == []

    assert lib.all(pair_id="en-es") == []
    assert parsed == []

    fr_entries = lib.all(pair_id="en-fr")
    assert len(fr_entries) == 1
    assert fr_entries[0].imported is True
    assert fr_entries[0].article.title == "Imported Override"
    assert parsed == [lib_dir / "shared-slug.md"]


def test_multi_lesson_day_chunks_and_edge_case_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus_dir = tmp_path / "corpus"
    lib_dir = tmp_path / "lib"
    corpus_dir.mkdir()
    lib_dir.mkdir()

    multi_md = (
        "### Day 1\n\n"
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Morning Walk\n"
        "- **Language Pair:** en-es\n\n"
        "El **sol** (*the sun*) rises over the park.\n\n"
        "### Day 2\n\n"
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Evening Train\n"
        "- **Language Pair:** en-fr\n\n"
        "Le **train** (*the train*) arrives on time.\n"
    )
    multi_path = corpus_dir / "compilation.md"
    multi_path.write_text(multi_md, encoding="utf-8")

    # Empty / body-less file must index to 0 articles.
    (corpus_dir / "empty-only-front.md").write_text(
        "### Article Identification & Preview\n\n- **Article Title:** No Body\n",
        encoding="utf-8",
    )

    parsed = _spy_safe_parse(monkeypatch)
    lib = Library(corpus_dir, lib_dir)

    assert len(lib) == 2
    assert lib.starter_pair_ids() == ["en-es", "en-fr"]
    assert lib.passages_per_file() == {str(multi_path): 2}
    assert parsed == []

    day1 = lib.get("compilation-morning-walk")
    assert day1 is not None
    assert day1.article.language_pair == "en-es"
    assert parsed == [multi_path]

    # Second chunk was already cached when the file was hydrated.
    parsed.clear()
    day2 = lib.get("compilation-evening-train")
    assert day2 is not None
    assert day2.article.language_pair == "en-fr"
    assert parsed == []


def test_ambiguous_and_unreadable_files_fall_back_safely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus_dir = tmp_path / "corpus"
    lib_dir = tmp_path / "lib"
    corpus_dir.mkdir()
    lib_dir.mkdir()

    # Bold-only heading with no frontmatter title triggers safe ambiguous fallback.
    ambig_path = corpus_dir / "bold-heading.md"
    ambig_path.write_text(
        "**Unmarked Title**\n\nEl **perro** (*the dog*) runs across the field.\n",
        encoding="utf-8",
    )

    # Normal single-lesson file stays lazy.
    normal_path = corpus_dir / "normal-lesson.md"
    normal_path.write_text(
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Normal Lesson\n"
        "- **Language Pair:** en-de\n\n"
        "Der **Hund** (*the dog*) runs across the field.\n",
        encoding="utf-8",
    )

    parsed = _spy_safe_parse(monkeypatch)
    lib = Library(corpus_dir, lib_dir)
    lib.refresh()

    assert parsed == [ambig_path]
    assert set(lib.slugs()) == {"bold-heading", "normal-lesson"}
    assert lib.starter_pair_ids() == ["en-de", "en-es"]
    assert normal_path not in lib._file_cache


def test_lazy_hydration_does_not_bump_revision_and_survives_concurrent_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus_dir = tmp_path / "corpus"
    lib_dir = tmp_path / "lib"
    corpus_dir.mkdir()
    lib_dir.mkdir()

    es_md = (
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Spanish One\n"
        "- **Language Pair:** en-es\n\n"
        "El **tiempo** (*the weather*) is warm today.\n"
    )
    fr_md = (
        "### Article Identification & Preview\n\n"
        "- **Article Title:** French One\n"
        "- **Language Pair:** en-fr\n\n"
        "Le **temps** (*the weather*) is cool today.\n"
    )
    (corpus_dir / "es-one.md").write_text(es_md, encoding="utf-8")
    (corpus_dir / "fr-one.md").write_text(fr_md, encoding="utf-8")

    lib = Library(corpus_dir, lib_dir)
    lib.refresh()
    rev_after_init = lib.revision

    # Hydrating en-es must not bump revision.
    assert len(lib.all(pair_id="en-es")) == 1
    assert lib.revision == rev_after_init

    # Hydrating en-fr concurrently with a warm refresh must preserve the hydrated entry.
    refresh_done = threading.Event()
    hydrate_result: list[Any] = []

    def do_hydrate() -> None:
        hydrate_result.append(lib.get("fr-one"))

    def do_refresh() -> None:
        lib.refresh()
        refresh_done.set()

    t1 = threading.Thread(target=do_hydrate)
    t2 = threading.Thread(target=do_refresh)
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)
    assert refresh_done.is_set()
    assert hydrate_result and hydrate_result[0] is not None
    assert (corpus_dir / "fr-one.md") in lib._file_cache

    # add_article updates both _entries and _slug_index and bumps revision.
    extra = parse_article(es_md.replace("Spanish One", "Added Lesson"), fallback_slug="added-lesson")
    assert extra is not None
    rev_before_add = lib.revision
    lib.add_article("added-lesson", extra, imported=True)
    assert lib.revision == rev_before_add + 1
    assert "added-lesson" in lib.slugs()
    assert lib.get("added-lesson") is not None


def test_scan_error_and_deleted_file_before_hydration_degrade_gracefully(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus_dir = tmp_path / "corpus"
    lib_dir = tmp_path / "lib"
    corpus_dir.mkdir()
    lib_dir.mkdir()

    good_path = corpus_dir / "good-lesson.md"
    good_path.write_text(
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Good Lesson\n"
        "- **Language Pair:** en-es\n\n"
        "El **libro** (*the book*) is on the desk.\n",
        encoding="utf-8",
    )
    bad_path = corpus_dir / "bad-lesson.md"
    bad_path.write_text("# Broken\n\nSome text.\n", encoding="utf-8")

    real_scan = library_mod.scan_file_index

    def failing_scan(path: Path) -> Any:
        if path == bad_path:
            raise OSError("simulated read error")
        return real_scan(path)

    monkeypatch.setattr(library_mod, "scan_file_index", failing_scan)
    lib = Library(corpus_dir, lib_dir)
    lib.refresh()
    assert lib.slugs() == ["good-lesson"]

    # Deleting good_path before lazy hydration removes the stale slug cleanly.
    good_path.unlink()
    assert lib.get("good-lesson") is None
    assert lib.slugs() == []


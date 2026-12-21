"""CI tests for starter corpus metadata, coverage, Article.register, and strict QA."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CORE = ROOT / "packages" / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from app import diglot  # noqa: E402
from app.config import corpus_dir  # noqa: E402
from app.languages import BUILTIN_PAIRS, EN_JA_PAIR, EN_KO_PAIR, get_pair  # noqa: E402
from app.library import Library  # noqa: E402


def _load_segment_qa():
    spec = importlib.util.spec_from_file_location("segment_qa", ROOT / "tools" / "segment_qa.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["segment_qa"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_parse_article_exposes_register_and_to_dict():
    sample = """### Article Identification & Preview

- **Article Title:** Morning Light
- **Language Pair:** en-es
- **Register:** Fiction
- **Level:** A1
- **Weave:** Mixed, as it reads best

# Morning Light

Good morning, **buenos días** (*good morning*).
"""
    art = diglot.parse_article(sample, fallback_slug="morning-light")
    assert art is not None
    assert art.register == "fiction"
    assert art.to_dict(with_blocks=False)["register"] == "fiction"

    without_reg = sample.replace("- **Register:** Fiction\n", "")
    art2 = diglot.parse_article(without_reg, fallback_slug="morning-light-no-reg")
    assert art2 is not None
    assert art2.register is None
    assert art2.to_dict(with_blocks=False)["register"] is None


def test_builtin_pairs_include_en_ja_and_en_ko():
    pair_ids = {p.id for p in BUILTIN_PAIRS}
    assert {"en-es", "en-fr", "ja-ko", "en-ja", "en-ko"}.issubset(pair_ids)
    assert get_pair("en-ja") is EN_JA_PAIR
    assert get_pair("en-ko") is EN_KO_PAIR


def test_library_catalogue_non_empty_for_all_builtin_pairs(tmp_path):
    lib = Library(corpus_dir(), tmp_path)
    for pair_id in ("en-es", "en-fr", "ja-ko", "en-ja", "en-ko"):
        cat = lib.catalogue([], {}, pair_id=pair_id)
        assert len(cat) >= 3, f"{pair_id} catalogue unexpectedly thin: {len(cat)}"


def test_corpus_passes_strict_segment_qa():
    qa = _load_segment_qa()
    report = qa.run_qa(corpus_dir(), strict=True)
    assert report.errors == [], f"Strict corpus QA failed:\n" + "\n".join(report.errors)
    assert report.lesson_count >= 25
    assert report.suspect_rate <= qa.TOLERANCE


def test_strict_segment_qa_catches_missing_header_and_coverage(tmp_path):
    qa = _load_segment_qa()
    bad_lesson = tmp_path / "missing-register.md"
    bad_lesson.write_text(
        """### Article Identification & Preview

- **Article Title:** Incomplete Lesson
- **Language Pair:** en-es
- **Level:** A1
- **Weave:** Mixed, as it reads best

# Incomplete Lesson

Hello **hola** (*hello*) world.
""",
        encoding="utf-8",
    )
    report = qa.run_qa(tmp_path, strict=True, check_coverage=True)
    assert any("missing required front-matter key 'Register'" in e for e in report.errors)
    assert any("missing CEFR levels" in e for e in report.errors)
    assert any("missing shelves" in e for e in report.errors)

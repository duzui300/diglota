"""Regression tests for CI workflow pinning, xdist parallelization, and coverage gates."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CI_YML = ROOT / ".github" / "workflows" / "ci.yml"
REQUIREMENTS_DEV = ROOT / "requirements-dev.txt"
TEST_LEXICON_QA = ROOT / "packages" / "core" / "tests" / "test_lexicon_qa.py"

_USES_RE = re.compile(r"^\s*-?\s*uses:\s*(\S+)", re.MULTILINE)
_PINNED_ACTION_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")


def test_ci_actions_are_pinned_to_commit_shas() -> None:
    text = CI_YML.read_text(encoding="utf-8")
    uses = _USES_RE.findall(text)
    assert len(uses) == 11, f"Expected 11 action references in ci.yml, found {len(uses)}"
    unpinned = [ref for ref in uses if not _PINNED_ACTION_RE.match(ref)]
    assert unpinned == [], f"Mutable action tags found in ci.yml: {unpinned}"


def test_ci_pytest_uses_xdist_durations_and_tightened_coverage_gates() -> None:
    text = CI_YML.read_text(encoding="utf-8")
    assert "python -m pytest packages/core/tests -n auto --durations=15" in text
    assert "python -m pytest packages/win/tests -n auto --durations=15" in text
    assert '--include="packages/core/app/*,packages/web/*" --show-missing --fail-under=95' in text
    assert '--include="tools/*" --show-missing --fail-under=80' in text
    assert "--cov-fail-under=70" in text
    assert "python tools/lexicon_qa.py --strict" in text


def test_ci_js_coverage_excludes_vendors_and_enforces_thresholds() -> None:
    text = CI_YML.read_text(encoding="utf-8")
    assert '--test-coverage-exclude="packages/extension/vendor/**"' in text
    assert '--test-coverage-exclude="packages/ui/static/vendor/**"' in text
    assert "--test-coverage-lines=90" in text
    assert "--test-coverage-branches=75" in text
    assert "--test-coverage-functions=80" in text


def test_dev_requirements_include_xdist_and_lexicon_qa_test_avoids_copytree() -> None:
    req_text = REQUIREMENTS_DEV.read_text(encoding="utf-8")
    assert re.search(r"(?m)^pytest-xdist\b", req_text), "pytest-xdist missing from requirements-dev.txt"

    lex_test_text = TEST_LEXICON_QA.read_text(encoding="utf-8")
    assert "shutil.copytree" not in lex_test_text

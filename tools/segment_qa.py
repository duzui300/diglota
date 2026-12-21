"""Corpus-wide sanity check on language segmentation and metadata across all language pairs.

Measures implausibility rather than accuracy against a gold set: a target-language
span dominated by base-language words (or vice versa) signals a decode error.
Supports both same-script pairs (en-es, en-fr) and cross-script pairs (ja-ko, en-ja, en-ko).

Pass ``--strict`` in CI to also enforce required front-matter headers, per-pair CEFR
and shelf coverage minimums, and suspect-span tolerance thresholds.
"""

from __future__ import annotations

import argparse
import io
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "core"))

from app import diglot  # noqa: E402
from app.config import corpus_dir  # noqa: E402
from app.languages import LanguagePair, get_pair_or_default  # noqa: E402

CORPUS = corpus_dir()
SAME_SCRIPT_MIN_WORDS = 3
CROSS_SCRIPT_MIN_WORDS = 1
TOLERANCE = 0.34

REQUIRED_FRONT_MATTER_KEYS: tuple[str, ...] = (
    "Article Title",
    "Language Pair",
    "Register",
    "Level",
    "Weave",
)

FULL_CEFR_LEVELS: frozenset[str] = frozenset({"A1", "A2", "B1", "B2", "C1"})
STARTER_CEFR_LEVELS: frozenset[str] = frozenset({"A1", "A2", "B1"})
ALL_SHELVES: frozenset[str] = frozenset({"gentle", "steady", "dense", "immersion"})

PAIR_COVERAGE_MINIMUMS: dict[str, dict[str, frozenset[str]]] = {
    "en-es": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES},
    "en-fr": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES},
    "ja-ko": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES},
    "en-ja": {"levels": STARTER_CEFR_LEVELS, "shelves": frozenset()},
    "en-ko": {"levels": STARTER_CEFR_LEVELS, "shelves": frozenset()},
}

_FRONT_FIELD_RE = re.compile(r"^\s*[-*]\s+\*\*([^*]+?)\*\*\s*(.*)$")


@dataclass
class CorpusQAReport:
    lesson_count: int = 0
    total_spans: int = 0
    total_bad: int = 0
    offenders: list[tuple[str, str, str, str, float]] = field(default_factory=list)
    lesson_rows: list[tuple[str, str, int, int]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def suspect_rate(self) -> float:
        return self.total_bad / max(self.total_spans, 1)


def _span_words(text: str, pair: LanguagePair) -> list[str]:
    if pair.base.script == pair.target.script:
        return pair.target.word_re.findall(text)
    combined = re.compile(f"(?:{pair.target.word_pattern})|(?:{pair.base.word_pattern})")
    return combined.findall(text)


def extract_front_matter_headers(text: str) -> dict[str, str]:
    """Extract ``- **Key:** value`` headers from the front-matter section of a lesson."""
    headers: dict[str, str] = {}
    in_front = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            low = line.lstrip("#").strip().lower()
            if "article identification" in low or "preview" in low:
                in_front = True
                continue
            if in_front:
                break
            continue
        if in_front:
            m = _FRONT_FIELD_RE.match(raw_line)
            if m:
                key = m.group(1).strip().rstrip(":")
                value = m.group(2).strip()
                headers[key.lower()] = value
            else:
                break
    return headers


def validate_front_matter(path: Path) -> list[str]:
    """Return missing/empty required front-matter key errors for a single Markdown file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    headers = extract_front_matter_headers(text)
    errors: list[str] = []
    for req_key in REQUIRED_FRONT_MATTER_KEYS:
        val = headers.get(req_key.lower(), "").strip()
        if not val:
            errors.append(f"{path.name}: missing required front-matter key '{req_key}'")
    return errors


def run_qa(
    corpus_path: Path | None = None,
    *,
    strict: bool = False,
    check_coverage: bool = True,
) -> CorpusQAReport:
    """Run segmentation QA (and optional strict metadata/coverage checks) over ``corpus_path``."""
    target_dir = Path(corpus_path) if corpus_path is not None else CORPUS
    report = CorpusQAReport()

    md_files = sorted(target_dir.glob("*.md"))
    if strict:
        for md_path in md_files:
            report.errors.extend(validate_front_matter(md_path))

    articles = diglot.parse_corpus(target_dir)
    report.lesson_count = len(articles)

    levels_by_pair: dict[str, set[str]] = defaultdict(set)
    shelves_by_pair: dict[str, set[str]] = defaultdict(set)
    registers_by_pair_level: dict[tuple[str, str], set[str]] = defaultdict(set)

    for article in articles:
        pair = get_pair_or_default(article.language_pair)
        min_words = (
            SAME_SCRIPT_MIN_WORDS
            if pair.base.script == pair.target.script
            else CROSS_SCRIPT_MIN_WORDS
        )
        bad = 0
        spans = 0
        for block in article.blocks:
            if block.kind != "p":
                continue
            for span in block.spans:
                words = _span_words(span.text, pair)
                if len(words) < min_words:
                    continue
                spans += 1
                is_target = pair.is_target_span(span.lang)
                wrong = [
                    w
                    for w in words
                    if (
                        pair.segmenter.word_score(w) < 0
                        if is_target
                        else pair.segmenter.word_score(w) > 0
                    )
                ]
                ratio = len(wrong) / len(words)
                if ratio > TOLERANCE:
                    bad += 1
                    report.offenders.append(
                        (article.slug, pair.id, span.lang, span.text.strip()[:110], ratio)
                    )
        report.total_bad += bad
        report.total_spans += spans
        report.lesson_rows.append((pair.id, article.slug, spans, bad))

        if spans > 0 and (bad / spans) > TOLERANCE:
            report.errors.append(
                f"{article.slug}: suspect span rate {bad}/{spans} ({bad / spans:.1%}) exceeds tolerance {TOLERANCE:.0%}"
            )

        level_norm = (article.level or "").strip().upper()
        if level_norm:
            levels_by_pair[pair.id].add(level_norm)
        shelf_name = pair.shelf_for(article.stats()["target_ratio"])[0]
        shelves_by_pair[pair.id].add(shelf_name)
        reg_norm = (article.register or "").strip().lower()
        if level_norm and reg_norm:
            registers_by_pair_level[(pair.id, level_norm)].add(reg_norm)

        if strict and not reg_norm:
            report.errors.append(f"{article.slug}: Article.register is empty after parsing")

    if strict:
        if report.total_spans > 0 and report.suspect_rate > TOLERANCE:
            report.errors.append(
                f"overall suspect span rate {report.total_bad}/{report.total_spans} "
                f"({report.suspect_rate:.1%}) exceeds tolerance {TOLERANCE:.0%}"
            )

        if check_coverage:
            for pair_id, reqs in PAIR_COVERAGE_MINIMUMS.items():
                missing_levels = sorted(reqs["levels"] - levels_by_pair.get(pair_id, set()))
                if missing_levels:
                    report.errors.append(
                        f"{pair_id}: missing CEFR levels {', '.join(missing_levels)}"
                    )
                missing_shelves = sorted(reqs["shelves"] - shelves_by_pair.get(pair_id, set()))
                if missing_shelves:
                    report.errors.append(
                        f"{pair_id}: missing shelves {', '.join(missing_shelves)}"
                    )
            if "fiction" not in registers_by_pair_level.get(("en-fr", "C1"), set()):
                report.errors.append("en-fr: missing C1 fiction lesson")

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Diglota corpus segmentation & metadata QA")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Validate front-matter headers, per-pair CEFR/shelf coverage, and suspect-span tolerance.",
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=CORPUS,
        help="Path to corpus directory (default: repository corpus/).",
    )
    args = parser.parse_args(argv)

    report = run_qa(args.corpus, strict=args.strict)

    for pair_id, slug, spans, bad in report.lesson_rows:
        flag = "  <-- check" if bad else ""
        print(f"[{pair_id:<5}] {slug[:46]:<48} spans {spans:>4}   suspect {bad:>3}{flag}")

    print()
    print(
        f"TOTAL ({report.lesson_count} lessons): {report.total_bad} suspect spans "
        f"out of {report.total_spans} ({report.suspect_rate:.2%})"
    )
    if report.offenders:
        print()
        print("Worst offenders:")
        for slug, pair_id, lang, text, ratio in sorted(report.offenders, key=lambda o: -o[4])[:15]:
            print(f"  [{pair_id} {lang} {ratio:.0%}] {slug[:30]}")
            print(f"        {text}")

    counts = Counter(lang for _, _, lang, _, _ in report.offenders)
    print()
    print(f"by language: {dict(counts)}")

    if args.strict:
        print()
        if report.errors:
            print(f"STRICT QA FAILED ({len(report.errors)} issue(s)):")
            for err in report.errors:
                print(f"  - {err}")
            return 1
        print("STRICT QA PASSED: all front-matter headers, coverage minimums, and span rates are valid.")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    raise SystemExit(main())

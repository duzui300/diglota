"""Corpus-wide sanity check on language segmentation across all language pairs.

Measures implausibility rather than accuracy against a gold set: a target-language
span dominated by base-language words (or vice versa) signals a decode error.
Supports both same-script pairs (en-es, en-fr) and cross-script pairs (ja-ko).
"""

from __future__ import annotations

import io
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "core"))

from app import diglot  # noqa: E402
from app.config import corpus_dir  # noqa: E402
from app.languages import LanguagePair, get_pair_or_default  # noqa: E402

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

CORPUS = corpus_dir()
SAME_SCRIPT_MIN_WORDS = 3
CROSS_SCRIPT_MIN_WORDS = 1
TOLERANCE = 0.34


def _span_words(text: str, pair: LanguagePair) -> list[str]:
    if pair.base.script == pair.target.script:
        return pair.target.word_re.findall(text)
    combined = re.compile(f"(?:{pair.target.word_pattern})|(?:{pair.base.word_pattern})")
    return combined.findall(text)


def main() -> None:
    articles = diglot.parse_corpus(CORPUS)
    total_bad = 0
    total_spans = 0
    offenders: list[tuple[str, str, str, str, float]] = []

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
                    w for w in words
                    if (
                        pair.segmenter.word_score(w) < 0
                        if is_target
                        else pair.segmenter.word_score(w) > 0
                    )
                ]
                ratio = len(wrong) / len(words)
                if ratio > TOLERANCE:
                    bad += 1
                    offenders.append((article.slug, pair.id, span.lang, span.text.strip()[:110], ratio))
        total_bad += bad
        total_spans += spans
        flag = "  <-- check" if bad else ""
        print(f"[{pair.id:<5}] {article.slug[:46]:<48} spans {spans:>4}   suspect {bad:>3}{flag}")

    print()
    print(f"TOTAL ({len(articles)} lessons): {total_bad} suspect spans out of {total_spans} ({total_bad / max(total_spans, 1):.2%})")
    if offenders:
        print()
        print("Worst offenders:")
        for slug, pair_id, lang, text, ratio in sorted(offenders, key=lambda o: -o[4])[:15]:
            print(f"  [{pair_id} {lang} {ratio:.0%}] {slug[:30]}")
            print(f"        {text}")

    counts = Counter(lang for _, _, lang, _, _ in offenders)
    print()
    print(f"by language: {dict(counts)}")


if __name__ == "__main__":
    main()

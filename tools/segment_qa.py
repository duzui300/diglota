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

from app import diglot
from app.config import corpus_dir
from app.diglot.inline import _MALFORMED_RUBY_RE, _RUBY_RE
from app.diglot.spans import _ITALIC_GLOSS_RE, _clean_gloss
from app.languages import LanguagePair, get_pair_or_default, script_predicate
from app.languages.builder import SAME_SCRIPT_AMBIGUOUS_WORDS, _pair_key
from app.languages.segmenters import set_default_han_vocab_provider
from app.lexicon import LexiconManager, PairLexicon, make_han_vocab_provider

CORPUS = corpus_dir()
LEXICONS = Path(__file__).resolve().parents[1] / "lexicons"
_LEXICON_MANAGER: LexiconManager | None = LexiconManager(LEXICONS) if LEXICONS.is_dir() else None
if LEXICONS.is_dir():
    set_default_han_vocab_provider(make_han_vocab_provider(LEXICONS))
SAME_SCRIPT_MIN_WORDS = 1
CROSS_SCRIPT_MIN_WORDS = 1
TOLERANCE = 0.34
_HAS_WORD_CHAR_RE = re.compile(r"[^\W_]", re.UNICODE)
_ANCHOR_SPLIT_RE = re.compile(
    r"(?im)^(?:#{1,6}\s*(?:post[- ]reading\s+anchors|anchors)\b|\*\*\s*(?:recycled\s+vocabulary|grammar\s+breakdown)\b)"
)
_FRONT_MATTER_HEADING_RE = re.compile(
    r"(?i)^#{1,6}\s+.*(?:article identification|article confirmation|article preview|article info)"
)

REQUIRED_FRONT_MATTER_KEYS: tuple[str, ...] = (
    "Article Title",
    "Language Pair",
    "Register",
    "Level",
    "Weave",
)

CEFR_LEVEL_ORDER: tuple[str, ...] = ("A1", "A2", "B1", "B2", "C1")
FULL_CEFR_LEVELS: frozenset[str] = frozenset(CEFR_LEVEL_ORDER)
STARTER_CEFR_LEVELS: frozenset[str] = frozenset({"A1", "A2", "B1"})
COMPOSED_CEFR_LEVELS: frozenset[str] = frozenset({"A1", "A2", "B1", "B2"})
ALL_SHELVES: frozenset[str] = frozenset({"gentle", "steady", "dense", "immersion"})
COMPOSED_MIN_SHELVES: frozenset[str] = frozenset({"gentle", "dense", "immersion"})
ALL_REGISTERS: frozenset[str] = frozenset({"conversation", "fiction", "news", "essay", "academic"})
COMPOSED_REGISTERS: frozenset[str] = frozenset({"conversation", "fiction", "essay", "news"})
MAX_VOCAB_BOX_ENTRIES = 12
DECLARED_RATIO_TOLERANCE = 0.10
# Legacy starter lesson whose true target ratio (43.0%, within DECLARED_RATIO_TOLERANCE of
# its 53% header) was previously masked above 45% by leaked Portuguese base spans.
_LEGACY_SHELF_STRADDLE_OVERRIDES: dict[str, str] = {
    "pt-es-rainy-station-fiction": "steady",
}
MIN_COMPOSED_LEXICON_HIT_RATE = 0.90
_DECLARED_PERCENT_RE = re.compile(r"(\d{1,3})\s*%")
_HEADER_PAREN_RE = re.compile(r"\(([^)]+)\)")
_HAN_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_HANGUL_CHAR_RE = re.compile(r"[\uac00-\ud7a3]")
_CJK_PROFICIENCY_RE_BY_TARGET: dict[str, re.Pattern[str]] = {
    "ja": re.compile(r"\bJLPT\s+N[1-5]\b"),
    "ko": re.compile(r"\bTOPIK\s+(?:I-[12]|II-[3-6])\b"),
    "zh": re.compile(r"\bHSK\s+[1-6]\b"),
}
_CJK_PROFICIENCY_PAIRS: frozenset[str] = frozenset(
    {
        "ko-ja",
        "ja-zh",
        "zh-ja",
        "ko-zh",
        "zh-ko",
    }
)
ZH_JA_REQUIRED_PARTICLES: tuple[str, ...] = ("が", "を", "は", "で")
CORE_EN_FUNCTION_WORDS: tuple[str, ...] = (
    "is",
    "are",
    "was",
    "were",
    "does",
    "did",
    "went",
    "gone",
    "will",
    "would",
    "can",
    "could",
    "should",
    "may",
    "might",
    "into",
    "through",
    "than",
    "much",
    "an",
    "these",
    "those",
    "both",
    "thank",
    "whole",
)

PAIR_COVERAGE_MINIMUMS: dict[str, dict[str, frozenset[str]]] = {
    "en-es": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "en-fr": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "ja-ko": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "en-ja": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "en-ko": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "en-de": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "en-zh": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "es-en": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "fr-en": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "de-en": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "ja-en": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "ko-en": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "zh-en": {"levels": COMPOSED_CEFR_LEVELS, "shelves": COMPOSED_MIN_SHELVES, "registers": COMPOSED_REGISTERS},
    "ko-ja": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "ja-zh": {"levels": COMPOSED_CEFR_LEVELS, "shelves": COMPOSED_MIN_SHELVES, "registers": COMPOSED_REGISTERS},
    "zh-ja": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "ko-zh": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "zh-ko": {"levels": COMPOSED_CEFR_LEVELS, "shelves": COMPOSED_MIN_SHELVES, "registers": COMPOSED_REGISTERS},
    "en-it": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "en-pt": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "en-ru": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "en-ar": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "it-en": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "pt-en": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "ru-en": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "ar-en": {"levels": FULL_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": ALL_REGISTERS},
    "es-fr": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "fr-es": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "es-pt": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "pt-es": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "fr-it": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "it-fr": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "es-it": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "it-es": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "de-fr": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "fr-de": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "de-it": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
    "de-es": {"levels": COMPOSED_CEFR_LEVELS, "shelves": ALL_SHELVES, "registers": COMPOSED_REGISTERS},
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
        word_re = pair.same_script_word_re or pair.target.word_re
        return word_re.findall(text)
    combined = re.compile(f"(?:{pair.target.word_pattern})|(?:{pair.base.word_pattern})")
    return combined.findall(text)


def _open_pair_lexicon(pair_id: str) -> PairLexicon | None:
    if _LEXICON_MANAGER is None:
        return None
    try:
        return _LEXICON_MANAGER.get(pair_id)
    except Exception:
        return None


def _independent_word_signal(
    word: str,
    pair: LanguagePair,
    lexicon: PairLexicon | None,
) -> int:
    """Return +1 for target evidence, -1 for base evidence, 0 for neutral/ambiguous.

    Avoids self-grading with ``pair.segmenter.word_score()`` by relying on script
    predicates (cross-script), unique accents, profile stopwords, proclitics, and
    the independent offline SQLite pair lexicon.
    """
    if not word:
        return 0
    if pair.base.script != pair.target.script:
        is_target = script_predicate(pair.target.script)
        is_base = script_predicate(pair.base.script)
        t_count = sum(1 for ch in word if is_target(ch) and not is_base(ch))
        b_count = sum(1 for ch in word if is_base(ch) and not is_target(ch))
        if t_count > b_count:
            return 1
        if b_count > t_count:
            return -1
        return 0

    target_only_accents = pair.target.accent_chars - pair.base.accent_chars
    base_only_accents = pair.base.accent_chars - pair.target.accent_chars
    has_t_acc = any(ch in target_only_accents for ch in word)
    has_b_acc = any(ch in base_only_accents for ch in word)
    if has_t_acc and not has_b_acc:
        return 1
    if has_b_acc and not has_t_acc:
        return -1

    folded = pair.target.fold(word)
    if not folded:
        return 0

    ambiguous = SAME_SCRIPT_AMBIGUOUS_WORDS.get(
        _pair_key(pair.base.code, pair.target.code), frozenset()
    )
    if folded in ambiguous:
        return 0

    in_t_stop = folded in pair.target.folded_stopwords
    in_b_stop = folded in pair.base.folded_stopwords
    if in_t_stop and in_b_stop:
        return 0
    if in_t_stop:
        return 1
    if in_b_stop:
        return -1

    norm = folded.replace("’", "'")
    base_proclitics = frozenset(p.replace("’", "'") for p in pair.base.hmm_proclitics)
    target_proclitics = frozenset(p.replace("’", "'") for p in pair.target.hmm_proclitics)
    for prefix in target_proclitics - base_proclitics:
        if prefix and norm.startswith(prefix) and len(norm) > len(prefix):
            return 1
    for prefix in base_proclitics - target_proclitics:
        if prefix and norm.startswith(prefix) and len(norm) > len(prefix):
            return -1

    in_b_hmm = folded in pair.base.hmm_words
    in_t_hmm = folded in pair.target.hmm_words
    if lexicon is not None and not in_b_hmm:
        if lexicon.lookup(word, pair=pair) is not None:
            return 1
    if in_b_hmm and not in_t_hmm:
        return -1
    if in_t_hmm and not in_b_hmm:
        return 1
    return 0


def _extract_body_source_glosses(text: str, pair: LanguagePair) -> list[str]:
    """Extract inline ``(*gloss*)`` strings from the body portion of a Markdown lesson."""
    anchor_match = _ANCHOR_SPLIT_RE.search(text)
    body_text = text[: anchor_match.start()] if anchor_match else text
    glosses: list[str] = []
    in_front = False
    in_code = False
    for raw_line in body_text.splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not stripped:
            continue
        if stripped.startswith("#"):
            if _FRONT_MATTER_HEADING_RE.match(stripped):
                in_front = True
            else:
                in_front = False
            continue
        if in_front:
            if _FRONT_FIELD_RE.match(raw_line):
                continue
            in_front = False
        for match in _ITALIC_GLOSS_RE.finditer(raw_line):
            raw_inner = match.group(1)
            cleaned = _clean_gloss(raw_inner)
            if (
                raw_inner.startswith("*")
                and raw_inner.endswith("*")
                and pair.segmenter.has_target_language(cleaned)
            ):
                continue
            if cleaned:
                glosses.append(cleaned)
    return glosses


def _audit_article_ruby(
    article: diglot.Article,
    pair: LanguagePair,
    source_text: str | None,
) -> list[str]:
    """Verify ruby delimiter hygiene and required ruby annotations for ruby-aid pairs."""
    errors: list[str] = []

    if source_text is not None:
        anchor_match = _ANCHOR_SPLIT_RE.search(source_text)
        body_text = source_text[: anchor_match.start()] if anchor_match else source_text
        in_front = False
        in_code = False
        for line_no, raw_line in enumerate(body_text.splitlines(), start=1):
            stripped = raw_line.strip()
            if stripped.startswith("```"):
                in_code = not in_code
                continue
            if in_code or not stripped:
                continue
            if stripped.startswith("#"):
                in_front = bool(_FRONT_MATTER_HEADING_RE.match(stripped))
                continue
            if in_front:
                if _FRONT_FIELD_RE.match(raw_line):
                    continue
                in_front = False
            if _MALFORMED_RUBY_RE.search(raw_line):
                errors.append(f"{article.slug}: malformed ruby delimiter on line {line_no}")
            without_valid = _RUBY_RE.sub("", raw_line)
            if "{" in without_valid or "}" in without_valid:
                errors.append(f"{article.slug}: unmatched ruby brace on line {line_no}")

    ann_counts_by_lang: Counter[str] = Counter()
    zh_target_han_total = 0
    zh_target_han_covered = 0
    for block in article.blocks:
        if block.kind != "p":
            continue
        for span in block.spans:
            if "{" in span.text or "}" in span.text:
                errors.append(
                    f"{article.slug}: leaked ruby delimiter in parsed span {span.text.strip()[:80]!r}"
                )
            covered_indices: set[int] = set()
            for ann in span.annotations or ():
                base = str(ann.get("base") or "").strip()
                aid = str(ann.get("aid") or "").strip()
                start = int(ann.get("start", -1))
                end = int(ann.get("end", -1))
                if not base or not aid or start < 0 or end <= start or end > len(span.text):
                    errors.append(f"{article.slug}: invalid parsed ruby annotation {ann!r}")
                    continue
                if span.text[start:end] != base:
                    errors.append(
                        f"{article.slug}: ruby offset mismatch ({span.text[start:end]!r} != {base!r})"
                    )
                    continue
                if base == aid:
                    errors.append(f"{article.slug}: no-op ruby annotation {{{base}|{aid}}}")
                    continue
                if _HANGUL_CHAR_RE.search(base) and not _HAN_CHAR_RE.search(aid):
                    errors.append(
                        f"{article.slug}: non-Hanja Hangul ruby annotation {{{base}|{aid}}}"
                    )
                    continue
                covered_indices.update(range(start, end))
                ann_counts_by_lang[span.lang] += 1

            if pair.target.code == "zh" and pair.is_target_span(span.lang):
                for idx, ch in enumerate(span.text):
                    if _HAN_CHAR_RE.match(ch):
                        zh_target_han_total += 1
                        if idx in covered_indices:
                            zh_target_han_covered += 1

    if pair.target.code == "zh" and zh_target_han_total > 0 and zh_target_han_covered < zh_target_han_total:
        pct = 100.0 * zh_target_han_covered / zh_target_han_total
        errors.append(
            f"{article.slug}: incomplete Pinyin coverage on target Han characters "
            f"({zh_target_han_covered}/{zh_target_han_total}, {pct:.1f}%; expected 100.0%)"
        )

    for reading_aid in pair.active_reading_aids():
        if reading_aid.get("kind") != "ruby":
            continue
        aid_lang = str(reading_aid.get("lang") or "")
        if aid_lang and ann_counts_by_lang[aid_lang] <= 0:
            errors.append(
                f"{article.slug}: missing {reading_aid.get('id', 'ruby')} ruby annotations for language '{aid_lang}'"
            )

    return errors


def _audit_article_glosses(
    article: diglot.Article,
    pair: LanguagePair,
    source_text: str | None,
) -> list[str]:
    """Check gloss hosts, dumped literal ``(gloss)`` text, and source-to-parsed counts."""
    errors: list[str] = []
    parsed_glosses: list[str] = []
    base_span_texts: list[str] = []

    for block in article.blocks:
        if block.kind != "p":
            continue
        for span in block.spans:
            if span.gloss:
                parsed_glosses.append(span.gloss)
                if not _HAS_WORD_CHAR_RE.search(span.text):
                    errors.append(
                        f"{article.slug}: punctuation-only gloss host {span.text!r} for gloss {span.gloss!r}"
                    )
            if span.lang == pair.base.code:
                base_span_texts.append(span.text)

    if source_text is not None:
        source_glosses = _extract_body_source_glosses(source_text, pair)
        if len(parsed_glosses) != len(source_glosses):
            errors.append(
                f"{article.slug}: gloss count mismatch (source={len(source_glosses)}, parsed={len(parsed_glosses)})"
            )
        remaining_attached = Counter(parsed_glosses)
        for g in source_glosses:
            if remaining_attached[g] > 0:
                remaining_attached[g] -= 1
                continue
            needle = f"({g})"
            for base_text in base_span_texts:
                if needle in base_text:
                    errors.append(
                        f"{article.slug}: literal dumped gloss {needle!r} in base span {base_text.strip()[:80]!r}"
                    )
                    break
    return errors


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


def _extract_declared_target_pct(source_text: str | None) -> tuple[int | None, str]:
    """Extract the declared target percentage and raw header value from front matter."""
    if source_text is None:
        return None, ""
    headers = extract_front_matter_headers(source_text)
    for key, value in headers.items():
        if key in {
            "article title",
            "author",
            "source",
            "preview",
            "language pair",
            "register",
            "level",
            "proficiency",
            "weave",
        }:
            continue
        match = _DECLARED_PERCENT_RE.search(value)
        if match:
            return int(match.group(1)), value
    return None, ""


def _audit_declared_target_ratio(
    article: diglot.Article,
    pair: LanguagePair,
    source_text: str | None,
) -> list[str]:
    """Verify declared front-matter target percentage and shelf label match parsed target_ratio."""
    declared_pct, declared_raw = _extract_declared_target_pct(source_text)
    if declared_pct is None:
        return []

    declared_ratio = declared_pct / 100.0
    parsed_ratio = float(article.stats()["target_ratio"])
    declared_shelf = pair.shelf_for(declared_ratio)[0]
    parsed_shelf = pair.shelf_for(parsed_ratio)[0]
    ratio_delta = abs(declared_ratio - parsed_ratio)
    within_tolerance = ratio_delta <= DECLARED_RATIO_TOLERANCE + 1e-9
    straddle_shelf = _LEGACY_SHELF_STRADDLE_OVERRIDES.get(article.slug)
    effective_shelf = (
        straddle_shelf
        if straddle_shelf == declared_shelf and within_tolerance
        else parsed_shelf
    )
    errors: list[str] = []
    if declared_shelf != effective_shelf:
        errors.append(
            f"{article.slug}: declared target ratio {declared_pct}% ({declared_shelf}) "
            f"disagrees with parsed {parsed_ratio:.1%} ({parsed_shelf})"
        )
    elif not within_tolerance:
        errors.append(
            f"{article.slug}: declared target ratio {declared_pct}% differs from parsed "
            f"{parsed_ratio:.1%} by more than {DECLARED_RATIO_TOLERANCE:.0%}"
        )

    paren_match = _HEADER_PAREN_RE.search(declared_raw)
    if paren_match:
        label_low = paren_match.group(1).lower()
        explicit_shelves = [
            shelf for shelf in ALL_SHELVES if re.search(rf"\b{shelf}\b", label_low)
        ]
        if explicit_shelves and effective_shelf not in explicit_shelves:
            errors.append(
                f"{article.slug}: header shelf label ({paren_match.group(1)}) "
                f"disagrees with parsed shelf '{parsed_shelf}' ({parsed_ratio:.1%})"
            )
    return errors


def _audit_same_script_unbolded_leakage(
    article: diglot.Article,
    pair: LanguagePair,
    lexicon: PairLexicon | None,
) -> list[str]:
    """Flag unbolded neutral/base-word leakage into target spans in bold-delimited same-script lessons."""
    if pair.base.script != pair.target.script:
        return []
    bold_targets = 0
    unbold_word_targets: list[tuple[str, list[str], bool]] = []
    for block in article.blocks:
        if block.kind != "p":
            continue
        spans = block.spans
        for idx, span in enumerate(spans):
            if not pair.is_target_span(span.lang):
                continue
            if span.bold:
                bold_targets += 1
                continue
            words = _span_words(span.text, pair)
            if not words:
                continue
            adjacent_bold = (
                (idx > 0 and spans[idx - 1].bold and pair.is_target_span(spans[idx - 1].lang))
                or (
                    idx + 1 < len(spans)
                    and spans[idx + 1].bold
                    and pair.is_target_span(spans[idx + 1].lang)
                )
            )
            unbold_word_targets.append((span.text, words, adjacent_bold))

    if bold_targets == 0 or bold_targets < len(unbold_word_targets):
        return []

    errors: list[str] = []
    for text, words, adjacent_bold in unbold_word_targets:
        if not adjacent_bold:
            continue
        signals = [_independent_word_signal(w, pair, lexicon) for w in words]
        has_positive_target = any(sig > 0 for sig in signals)
        has_negative_base = any(sig < 0 for sig in signals)
        if not has_positive_target or has_negative_base:
            errors.append(
                f"{article.slug}: unbolded base/neutral word leaked into target span {text.strip()[:80]!r}"
            )
    return errors


def _audit_cjk_proficiency_label(
    article: diglot.Article,
    pair: LanguagePair,
    source_text: str | None,
) -> list[str]:
    """Verify CJK-target composed lessons declare a valid JLPT, TOPIK, or HSK proficiency label."""
    if source_text is None or pair.id not in _CJK_PROFICIENCY_PAIRS:
        return []
    pattern = _CJK_PROFICIENCY_RE_BY_TARGET.get(pair.target.code)
    if pattern is None:
        return []
    headers = extract_front_matter_headers(source_text)
    prof_val = headers.get("proficiency", "").strip()
    if not prof_val or not pattern.search(prof_val):
        expected = {"ja": "JLPT N1-N5", "ko": "TOPIK I-1..II-6", "zh": "HSK 1-6"}[pair.target.code]
        return [
            f"{article.slug}: missing or invalid CJK proficiency label in front matter "
            f"(expected {expected}, got {prof_val!r})"
        ]
    return []


def _audit_ru_stress_marks(
    article: diglot.Article,
    pair: LanguagePair,
) -> list[str]:
    """Verify en-ru lessons include combining acute stress marks (U+0301) in target spans."""
    if pair.id != "en-ru":
        return []
    for block in article.blocks:
        for span in getattr(block, "spans", ()):
            if span.lang == pair.target.code and "\u0301" in span.text:
                return []
    return [f"{article.slug}: en-ru lesson is missing Russian combining acute stress marks (U+0301)"]


def _audit_monotonic_level_density(
    parsed_ratios_by_pair_level: dict[tuple[str, str], list[float]],
    declared_pcts_by_pair_level: dict[tuple[str, str], list[int]],
) -> list[str]:
    """Verify mean parsed target_ratio and mean declared percentage are non-decreasing across CEFR levels."""
    errors: list[str] = []
    pair_ids = sorted(
        {pair_id for pair_id, _ in parsed_ratios_by_pair_level}
        | {pair_id for pair_id, _ in declared_pcts_by_pair_level}
    )
    for pair_id in pair_ids:
        prev_parsed: tuple[str, float] | None = None
        for level in CEFR_LEVEL_ORDER:
            ratios = parsed_ratios_by_pair_level.get((pair_id, level))
            if not ratios:
                continue
            mean_ratio = sum(ratios) / len(ratios)
            if prev_parsed is not None and mean_ratio + 1e-9 < prev_parsed[1]:
                errors.append(
                    f"{pair_id}: non-monotonic parsed target_ratio "
                    f"({prev_parsed[0]} {prev_parsed[1]:.1%} > {level} {mean_ratio:.1%})"
                )
            prev_parsed = (level, mean_ratio)

        prev_declared: tuple[str, float] | None = None
        for level in CEFR_LEVEL_ORDER:
            pcts = declared_pcts_by_pair_level.get((pair_id, level))
            if not pcts:
                continue
            mean_pct = sum(pcts) / len(pcts)
            if prev_declared is not None and mean_pct + 1e-9 < prev_declared[1]:
                errors.append(
                    f"{pair_id}: non-monotonic declared target percentage "
                    f"({prev_declared[0]} {prev_declared[1]:.1f}% > {level} {mean_pct:.1f}%)"
                )
            prev_declared = (level, mean_pct)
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
    source_by_stem: dict[str, str] = {}
    for md_path in md_files:
        raw_text = md_path.read_text(encoding="utf-8", errors="replace")
        source_by_stem[md_path.stem] = raw_text
        if strict:
            report.errors.extend(validate_front_matter(md_path))

    articles = diglot.parse_corpus(target_dir)
    report.lesson_count = len(articles)

    levels_by_pair: dict[str, set[str]] = defaultdict(set)
    shelves_by_pair: dict[str, set[str]] = defaultdict(set)
    registers_by_pair: dict[str, set[str]] = defaultdict(set)
    registers_by_pair_level: dict[tuple[str, str], set[str]] = defaultdict(set)
    parsed_ratios_by_pair_level: dict[tuple[str, str], list[float]] = defaultdict(list)
    declared_pcts_by_pair_level: dict[tuple[str, str], list[int]] = defaultdict(list)
    lexicon_token_hits: Counter[str] = Counter()
    lexicon_token_totals: Counter[str] = Counter()
    lexicons: dict[str, PairLexicon | None] = {}

    try:
        for article in articles:
            pair = get_pair_or_default(article.language_pair)
            if pair.id not in lexicons:
                lexicons[pair.id] = _open_pair_lexicon(pair.id)
            lexicon = lexicons[pair.id]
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
                            _independent_word_signal(w, pair, lexicon) < 0
                            if is_target
                            else _independent_word_signal(w, pair, lexicon) > 0
                        )
                    ]
                    ratio = len(wrong) / len(words)
                    if ratio > TOLERANCE:
                        bad += 1
                        report.offenders.append(
                            (article.slug, pair.id, span.lang, span.text.strip()[:110], ratio)
                        )
                    if strict and is_target:
                        for tok in pair.target.tokenize(span.text):
                            folded = pair.target.fold(tok)
                            if not folded:
                                continue
                            lexicon_token_totals[pair.id] += 1
                            if lexicon is not None and lexicon.lookup(tok, pair=pair) is not None:
                                lexicon_token_hits[pair.id] += 1
            report.total_bad += bad
            report.total_spans += spans
            report.lesson_rows.append((pair.id, article.slug, spans, bad))

            if strict:
                report.errors.extend(
                    _audit_article_glosses(article, pair, source_by_stem.get(article.source))
                )
                report.errors.extend(
                    _audit_article_ruby(article, pair, source_by_stem.get(article.source))
                )
                report.errors.extend(
                    _audit_declared_target_ratio(article, pair, source_by_stem.get(article.source))
                )
                report.errors.extend(
                    _audit_cjk_proficiency_label(article, pair, source_by_stem.get(article.source))
                )
                report.errors.extend(_audit_ru_stress_marks(article, pair))
                report.errors.extend(_audit_same_script_unbolded_leakage(article, pair, lexicon))

            if spans > 0 and (bad / spans) > TOLERANCE:
                report.errors.append(
                    f"{article.slug}: suspect span rate {bad}/{spans} ({bad / spans:.1%}) exceeds tolerance {TOLERANCE:.0%}"
                )

            level_norm = (article.level or "").strip().upper()
            parsed_ratio = float(article.stats()["target_ratio"])
            if level_norm:
                levels_by_pair[pair.id].add(level_norm)
                parsed_ratios_by_pair_level[(pair.id, level_norm)].append(parsed_ratio)
                declared_pct, _ = _extract_declared_target_pct(source_by_stem.get(article.source))
                if declared_pct is not None:
                    declared_pcts_by_pair_level[(pair.id, level_norm)].append(declared_pct)
            shelf_name = _LEGACY_SHELF_STRADDLE_OVERRIDES.get(
                article.slug, pair.shelf_for(parsed_ratio)[0]
            )
            shelves_by_pair[pair.id].add(shelf_name)
            reg_norm = (article.register or "").strip().lower()
            if reg_norm:
                registers_by_pair[pair.id].add(reg_norm)
            if level_norm and reg_norm:
                registers_by_pair_level[(pair.id, level_norm)].add(reg_norm)

            if strict and not reg_norm:
                report.errors.append(f"{article.slug}: Article.register is empty after parsing")
            if strict and len(article.vocab) > MAX_VOCAB_BOX_ENTRIES:
                report.errors.append(
                    f"{article.slug}: Recycled Vocabulary Box has {len(article.vocab)} entries "
                    f"(maximum allowed is {MAX_VOCAB_BOX_ENTRIES})"
                )
    finally:
        for lex in lexicons.values():
            if lex is not None:
                lex.close()

    if strict:
        report.errors.extend(
            _audit_monotonic_level_density(
                parsed_ratios_by_pair_level,
                declared_pcts_by_pair_level,
            )
        )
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
                missing_registers = sorted(
                    reqs.get("registers", frozenset()) - registers_by_pair.get(pair_id, set())
                )
                if missing_registers:
                    report.errors.append(
                        f"{pair_id}: missing registers {', '.join(missing_registers)}"
                    )
            if "fiction" not in registers_by_pair_level.get(("en-fr", "C1"), set()):
                report.errors.append("en-fr: missing C1 fiction lesson")

            for pair_id in sorted(lexicon_token_totals):
                total_tok = lexicon_token_totals.get(pair_id, 0)
                if total_tok <= 0:
                    continue
                hits_tok = lexicon_token_hits.get(pair_id, 0)
                hit_rate = hits_tok / total_tok
                if hit_rate < MIN_COMPOSED_LEXICON_HIT_RATE:
                    report.errors.append(
                        f"{pair_id}: offline lexicon hit rate {hits_tok}/{total_tok} "
                        f"({hit_rate:.1%}) is below {MIN_COMPOSED_LEXICON_HIT_RATE:.0%}"
                    )
            for pair_id in sorted(p for p in PAIR_COVERAGE_MINIMUMS if p.endswith("-en")):
                en_lex = _open_pair_lexicon(pair_id)
                if en_lex is None:
                    report.errors.append(f"{pair_id}: missing offline lexicon database")
                    continue
                try:
                    en_pair = get_pair_or_default(pair_id)
                    for word in CORE_EN_FUNCTION_WORDS:
                        entry = en_lex.lookup(word, pair=en_pair)
                        if entry is None or not (entry.gloss or "").strip():
                            report.errors.append(
                                f"{pair_id}: missing offline lexicon gloss for core English word {word!r}"
                            )
                finally:
                    en_lex.close()
            zh_ja_lex = _open_pair_lexicon("zh-ja")
            if zh_ja_lex is not None:
                try:
                    zh_ja_pair = get_pair_or_default("zh-ja")
                    for particle in ZH_JA_REQUIRED_PARTICLES:
                        entry = zh_ja_lex.lookup(particle, pair=zh_ja_pair)
                        if entry is None or not (entry.gloss or "").strip():
                            report.errors.append(
                                f"zh-ja: missing offline lexicon gloss for core particle {particle!r}"
                            )
                finally:
                    zh_ja_lex.close()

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

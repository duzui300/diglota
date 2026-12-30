"""Pure-Python script and function-word content language detector.

Detects all languages registered in ``app.languages.registry`` offline with zero
third-party dependencies, reusing the Unicode script predicates in
``app.languages.scripts`` and detection metadata from ``LanguageProfile``.
"""

from __future__ import annotations

import re
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from ..languages.registry import get_registry, list_profiles
from ..languages.scripts import is_pure_kana, script_predicate
from ..languages.types import LanguageProfile

SUPPORTED_LANGS: frozenset[str] = frozenset(profile.code for profile in list_profiles())

MAX_SAMPLE_CHARS = 4000

_MIN_CJK_CHARS = 12
_MIN_NON_LATIN_CHARS = 20
_MIN_LATIN_CHARS = 30
_MIN_LATIN_WORDS = 6
_MIN_LATIN_HITS = 4
_MIN_LATIN_DENSITY = 0.20
_MIN_LATIN_MARGIN = 0.25

_HIGH_CONF_CJK_CHARS = 25
_HIGH_CONF_NON_LATIN_CHARS = 40
_HIGH_CONF_LATIN_WORDS = 15
_HIGH_CONF_LATIN_DENSITY = 0.30
_HIGH_CONF_LATIN_MARGIN = 0.40

_IS_LATIN = script_predicate("latin")

_APOSTROPHE_TRANSLATION: dict[int, int] = str.maketrans("\u2019\u2018\u02bc", "'''")
_LATIN_WORD_RE = re.compile(r"[A-Za-z\u00c0-\u024f\u1e00-\u1eff]+(?:'[A-Za-z\u00c0-\u024f\u1e00-\u1eff]+)?")
_PRIMARY_SUBTAG_RE = re.compile(r"^[A-Za-z]{2,3}")
_CJK_SCRIPTS = frozenset({"kana", "cjk", "hangul"})


def supported_langs() -> frozenset[str]:
    """Return the set of language codes currently registered in ``LanguageRegistry``."""
    return frozenset(profile.code for profile in list_profiles())


@dataclass(frozen=True, slots=True)
class LangDetection:
    """Result of content-based language detection."""

    lang: str
    confidence: float
    script: str
    is_high_confidence: bool


@dataclass(frozen=True, slots=True)
class _DetectionIndex:
    version: int
    profiles_by_script: dict[str, tuple[LanguageProfile, ...]]
    non_latin_predicates: tuple[tuple[str, Callable[[str], bool]], ...]
    latin_langs: tuple[str, ...]
    word_weights: dict[str, tuple[tuple[str, float], ...]]
    elision_weights: dict[str, tuple[str, ...]]
    diacritic_weights: dict[str, dict[str, float]]
    registered_latin_diacritics: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ScriptCounts:
    by_script: dict[str, int]
    latin: int
    other_alpha: int
    foreign_latin: int

    @property
    def total(self) -> int:
        return sum(self.by_script.values()) + self.latin + self.other_alpha


_INDEX_LOCK = threading.RLock()
_CACHED_INDEX: _DetectionIndex | None = None


def _build_detection_index(version: int, profiles: list[LanguageProfile]) -> _DetectionIndex:
    by_script_mut: dict[str, list[LanguageProfile]] = {}
    for profile in profiles:
        by_script_mut.setdefault(profile.script, []).append(profile)
    profiles_by_script = {script: tuple(items) for script, items in by_script_mut.items()}

    # Order non-Latin script predicates deterministically (excluding "kana", which uses
    # is_pure_kana so shared Han characters are counted under "cjk" rather than "kana").
    ordered_scripts = sorted(s for s in profiles_by_script if s not in ("latin", "kana"))
    non_latin_predicates = tuple((script, script_predicate(script)) for script in ordered_scripts)

    latin_profiles = profiles_by_script.get("latin", ())
    latin_langs = tuple(p.code for p in latin_profiles)

    merged_words: dict[str, list[tuple[str, float]]] = {}
    merged_elisions: dict[str, list[str]] = {}
    diacritic_weights: dict[str, dict[str, float]] = {}
    registered_diacritics: set[str] = set()

    for profile in latin_profiles:
        code = profile.code
        strong_src = profile.detect_strong_words
        common_src = profile.detect_common_words
        if not strong_src and not common_src and profile.function_words:
            strong_src = profile.function_words
        strong_lower = {w.lower() for w in strong_src}
        for word in strong_lower:
            merged_words.setdefault(word, []).append((code, 2.0))
        for word in common_src:
            low = word.lower()
            if low not in strong_lower:
                merged_words.setdefault(low, []).append((code, 1.0))

        for prefix in profile.detect_elision_prefixes:
            merged_elisions.setdefault(prefix.lower(), []).append(code)

        d_weights = {ch.lower(): float(wt) for ch, wt in profile.detect_diacritic_weights.items()}
        diacritic_weights[code] = d_weights
        for ch in profile.accent_chars:
            registered_diacritics.add(ch.lower())
        for ch in d_weights:
            registered_diacritics.add(ch)

    return _DetectionIndex(
        version=version,
        profiles_by_script=profiles_by_script,
        non_latin_predicates=non_latin_predicates,
        latin_langs=latin_langs,
        word_weights={w: tuple(entries) for w, entries in merged_words.items()},
        elision_weights={p: tuple(langs) for p, langs in merged_elisions.items()},
        diacritic_weights=diacritic_weights,
        registered_latin_diacritics=frozenset(registered_diacritics),
    )


def _get_detection_index() -> _DetectionIndex:
    global _CACHED_INDEX
    reg = get_registry()
    version = reg.version
    with _INDEX_LOCK:
        if _CACHED_INDEX is None or _CACHED_INDEX.version != version:
            _CACHED_INDEX = _build_detection_index(version, reg.list_profiles())
        return _CACHED_INDEX


def primary_lang_subtag(lang: str | None) -> str:
    """Extract the normalized primary BCP-47 language subtag (e.g. 'es-MX' -> 'es')."""
    if not lang:
        return ""
    cleaned = lang.strip().split(",")[0].strip().replace("_", "-")
    match = _PRIMARY_SUBTAG_RE.match(cleaned)
    return match.group(0).lower() if match else ""


def _count_scripts(char_counts: Counter[str], index: _DetectionIndex) -> _ScriptCounts:
    by_script: dict[str, int] = {}
    latin = other_alpha = foreign_latin = 0
    has_kana = "kana" in index.profiles_by_script

    for ch, count in char_counts.items():
        if _IS_LATIN(ch):
            latin += count
            if ord(ch) > 127 and ch.lower() not in index.registered_latin_diacritics:
                foreign_latin += count
        elif has_kana and is_pure_kana(ch):
            by_script["kana"] = by_script.get("kana", 0) + count
        else:
            matched_script = False
            for script, pred in index.non_latin_predicates:
                if pred(ch):
                    by_script[script] = by_script.get(script, 0) + count
                    matched_script = True
                    break
            if not matched_script and ch.isalpha():
                other_alpha += count

    return _ScriptCounts(
        by_script=by_script,
        latin=latin,
        other_alpha=other_alpha,
        foreign_latin=foreign_latin,
    )


def _detect_cjk_family(counts: _ScriptCounts, total: int, index: _DetectionIndex) -> LangDetection | None:
    kana = counts.by_script.get("kana", 0)
    cjk = counts.by_script.get("cjk", 0)
    hangul = counts.by_script.get("hangul", 0)

    kana_profiles = index.profiles_by_script.get("kana")
    if kana_profiles:
        ja_chars = kana + cjk
        if kana >= 3 and ja_chars >= _MIN_CJK_CHARS:
            ja_ratio = ja_chars / total
            if ja_ratio >= 0.45 and kana / ja_chars >= 0.04:
                high = ja_chars >= _HIGH_CONF_CJK_CHARS and ja_ratio >= 0.65
                return LangDetection(kana_profiles[0].code, round(min(1.0, ja_ratio), 3), "kana", high)

    cjk_profiles = index.profiles_by_script.get("cjk")
    if cjk_profiles and cjk >= _MIN_CJK_CHARS and cjk / total >= 0.55:
        zh_ratio = cjk / total
        high = cjk >= _HIGH_CONF_CJK_CHARS and zh_ratio >= 0.70
        return LangDetection(cjk_profiles[0].code, round(min(1.0, zh_ratio), 3), "cjk", high)

    hangul_profiles = index.profiles_by_script.get("hangul")
    if hangul_profiles and hangul >= _MIN_CJK_CHARS and hangul / total >= 0.40 and (hangul + cjk) / total >= 0.50:
        ko_ratio = hangul / total
        high = hangul >= _HIGH_CONF_CJK_CHARS and ko_ratio >= 0.65
        return LangDetection(hangul_profiles[0].code, round(min(1.0, ko_ratio), 3), "hangul", high)

    return None


def _is_excluded_for_profile(
    profile: LanguageProfile,
    char_counts: Counter[str],
    script_count: int,
) -> bool:
    if not profile.detect_exclude_chars or script_count <= 0:
        return False
    excluded = sum(
        cnt
        for ch, cnt in char_counts.items()
        if ch in profile.detect_exclude_chars or ch.lower() in profile.detect_exclude_chars
    )
    return excluded >= 2 or (excluded / script_count) > 0.015


def _detect_other_non_latin(
    counts: _ScriptCounts,
    total: int,
    char_counts: Counter[str],
    index: _DetectionIndex,
) -> LangDetection | None:
    for script, _pred in index.non_latin_predicates:
        if script in _CJK_SCRIPTS:
            continue
        sc = counts.by_script.get(script, 0)
        if sc < _MIN_NON_LATIN_CHARS or sc / total < 0.55:
            continue
        candidates = index.profiles_by_script.get(script, ())
        eligible = [p for p in candidates if not _is_excluded_for_profile(p, char_counts, sc)]
        if not eligible:
            return None
        ratio = sc / total
        high = sc >= _HIGH_CONF_NON_LATIN_CHARS and ratio >= 0.75
        return LangDetection(eligible[0].code, round(min(1.0, ratio), 3), script, high)
    return None


def _detect_non_latin(
    counts: _ScriptCounts,
    char_counts: Counter[str],
    index: _DetectionIndex,
) -> LangDetection | None:
    total = counts.total
    if total == 0 or counts.other_alpha / total >= 0.30:
        return None
    return _detect_cjk_family(counts, total, index) or _detect_other_non_latin(
        counts, total, char_counts, index
    )


def _score_latin_words(
    token_counts: Counter[str],
    lower_char_counts: Counter[str],
    index: _DetectionIndex,
) -> tuple[dict[str, float], dict[str, int]]:
    scores: dict[str, float] = {lang: 0.0 for lang in index.latin_langs}
    hits: dict[str, int] = {lang: 0 for lang in index.latin_langs}

    for token, count in token_counts.items():
        if "'" in token:
            prefix, rest = token.split("'", 1)
            elision_langs = index.elision_weights.get(prefix)
            if elision_langs:
                for lang in elision_langs:
                    scores[lang] += 1.6 * count
                    hits[lang] += count
            check_tokens = (token, rest) if rest else (token,)
        else:
            check_tokens = (token,)

        for sub in check_tokens:
            entries = index.word_weights.get(sub)
            if entries:
                for lang, weight in entries:
                    scores[lang] += weight * count
                    hits[lang] += count

    for lang, weights in index.diacritic_weights.items():
        for ch, weight in weights.items():
            ch_count = lower_char_counts.get(ch, 0)
            if ch_count:
                scores[lang] += weight * ch_count

    return scores, hits


def _detect_latin(sample: str, counts: _ScriptCounts, index: _DetectionIndex) -> LangDetection | None:
    if not index.latin_langs:
        return None
    if counts.latin < _MIN_LATIN_CHARS or counts.latin / counts.total < 0.55:
        return None
    if counts.foreign_latin >= 2 and counts.foreign_latin / counts.latin >= 0.01:
        return None

    lower_sample = sample.lower().translate(_APOSTROPHE_TRANSLATION)
    tokens = _LATIN_WORD_RE.findall(lower_sample)
    word_count = len(tokens)
    if word_count < _MIN_LATIN_WORDS:
        return None

    scores, hits = _score_latin_words(Counter(tokens), Counter(lower_sample), index)
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    best_lang, best_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0

    if best_score <= 0 or hits[best_lang] < _MIN_LATIN_HITS:
        return None

    density = best_score / word_count
    margin = (best_score - second_score) / best_score
    if density < _MIN_LATIN_DENSITY or margin < _MIN_LATIN_MARGIN:
        return None

    confidence = round(min(1.0, (margin * 0.65) + min(1.0, density / 0.65) * 0.35), 3)
    high = (
        word_count >= _HIGH_CONF_LATIN_WORDS
        and density >= _HIGH_CONF_LATIN_DENSITY
        and margin >= _HIGH_CONF_LATIN_MARGIN
    )
    return LangDetection(best_lang, confidence, "latin", high)


def detect_language_detail(text: str) -> LangDetection | None:
    """Detect any registered language with confidence metadata."""
    if not text or not text.strip():
        return None
    sample = text[:MAX_SAMPLE_CHARS]
    index = _get_detection_index()
    char_counts = Counter(sample)
    counts = _count_scripts(char_counts, index)
    if counts.total == 0:
        return None

    non_latin = _detect_non_latin(counts, char_counts, index)
    if non_latin is not None:
        return non_latin

    return _detect_latin(sample, counts, index)


def detect_language(text: str) -> str | None:
    """Detect the primary language subtag for ``text``, or ``None`` if uncertain."""
    result = detect_language_detail(text)
    return result.lang if result is not None else None


def detect_blocks_language(
    blocks: list[dict[str, str]],
    *,
    title: str | None = None,
) -> LangDetection | None:
    """Detect language from normalized article blocks (bounded to ``MAX_SAMPLE_CHARS``)."""
    parts: list[str] = []
    total_len = 0

    for block in blocks:
        if block.get("kind") != "p":
            continue
        text = block.get("text", "").strip()
        if not text:
            continue
        parts.append(text)
        total_len += len(text) + 1
        if total_len >= MAX_SAMPLE_CHARS:
            break

    if total_len < 120 and title and title.strip():
        parts.insert(0, title.strip())

    if not parts:
        return None
    return detect_language_detail("\n".join(parts))


def resolve_declared_lang(
    declared_lang: str | None,
    blocks: list[dict[str, str]],
    *,
    title: str | None = None,
) -> str | None:
    """Combine declared HTML metadata language with content detection.

    - When no metadata language is declared, falls back to content detection.
    - When metadata agrees with content detection (or content is inconclusive),
      preserves the declared tag (e.g. ``es-MX``).
    - When content detection reaches high confidence in a different supported
      language, overrides the contradictory metadata tag.
    """
    detected = detect_blocks_language(blocks, title=title)
    if not declared_lang:
        return detected.lang if detected is not None else None

    if detected is None:
        return declared_lang

    declared_primary = primary_lang_subtag(declared_lang)
    if detected.lang == declared_primary:
        return declared_lang

    if detected.is_high_confidence:
        return detected.lang

    return declared_lang

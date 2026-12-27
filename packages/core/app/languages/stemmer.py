"""Declarative rule-based stemmer engine shared across Python and JS profiles.

Mirrors ``applyStemRules`` in ``packages/ui/static/js/lib/language-stemmer.js``
so backend vocabulary tracking and frontend reader highlighting compute
identical stems from a single ``LanguageProfile.stem_rules`` definition.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from .text import _CONTENT_WORD_SPLIT_RE, _KANJI_CHAR_RE, fold_text


@lru_cache(maxsize=16)
def _compile_token_pattern(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


def _is_letter_or_number(ch: str) -> bool:
    return unicodedata.category(ch)[0] in ("L", "N")


def _trim_punct(text: str) -> str:
    """Trim leading and trailing non-letter, non-number characters (mirrors JS ``TRIM_PUNCT_RE``)."""
    start = 0
    end = len(text)
    while start < end and not _is_letter_or_number(text[start]):
        start += 1
    while end > start and not _is_letter_or_number(text[end - 1]):
        end -= 1
    return text[start:end]


def _extract_content_word(
    word: str,
    script: str,
    rules: Mapping[str, Any] | None = None,
    profile: Any = None,
) -> str:
    raw = (word or "").strip()
    if not raw:
        return ""
    if script == "kana":
        normalized = unicodedata.normalize("NFKC", raw)
        raw_pattern = rules.get("token_pattern") if isinstance(rules, Mapping) else None
        pattern = (
            raw_pattern
            if isinstance(raw_pattern, str) and raw_pattern
            else (
                wp
                if isinstance((wp := getattr(profile, "word_pattern", None)), str) and wp
                else ""
            )
        )
        tokens: list[str] = _compile_token_pattern(pattern).findall(normalized) if pattern else []
        if not tokens:
            return _trim_punct(normalized)
        kanji_tokens = [tok for tok in tokens if _KANJI_CHAR_RE.search(tok)]
        return max(kanji_tokens or tokens, key=len)
    pieces = [
        cleaned
        for piece in _CONTENT_WORD_SPLIT_RE.split(raw)
        if (cleaned := _trim_punct(piece))
    ]
    if not pieces:
        return _trim_punct(raw)
    return max(pieces, key=len)


def _normalize_for_stem(
    cleaned: str, rules: Mapping[str, Any], script: str
) -> tuple[str, bool]:
    use_nfkc = rules.get("normalize") == "nfkc" or script in ("cjk", "kana", "hangul")
    if use_nfkc:
        return unicodedata.normalize("NFKC", cleaned).lower(), True
    return fold_text(cleaned).replace("’", "'"), False


def _int_rule(value: Any, default: int) -> int:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, (int, float)):
        return int(value)
    return default


def _apply_replacements(text: str, pairs: Any) -> str:
    if not isinstance(pairs, (list, tuple)):
        return text
    out = text
    for pair in pairs:
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and pair[0]:
            out = out.replace(str(pair[0]), str(pair[1]))
    return out


def _strip_proclitics(text: str, rules: Mapping[str, Any]) -> str:
    proclitics = rules.get("strip_proclitics")
    if not isinstance(proclitics, (list, tuple)):
        return text
    for prefix in proclitics:
        if isinstance(prefix, str) and prefix and text.startswith(prefix) and len(text) > len(prefix):
            return text[len(prefix) :]
    return text


def _strip_pre_suffixes(text: str, rules: Mapping[str, Any]) -> str:
    pre_suffixes = rules.get("pre_suffixes")
    if not isinstance(pre_suffixes, (list, tuple)) or not pre_suffixes:
        return text
    pre_min_len = _int_rule(rules.get("pre_suffix_min_len"), 7)
    if pre_min_len <= 0:
        pre_min_len = 7
    if len(text) < pre_min_len:
        return text
    for suffix in pre_suffixes:
        if isinstance(suffix, str) and suffix and text.endswith(suffix) and len(text) > len(suffix):
            return text[: -len(suffix)]
    return text


def _lookup_irregular(text: str, rules: Mapping[str, Any]) -> str | None:
    irregulars = rules.get("irregulars")
    if isinstance(irregulars, Mapping) and text in irregulars:
        return str(irregulars[text])
    return None


def _has_hangul_jongseong(ch: str) -> bool:
    if not ch:
        return False
    code = ord(ch[0])
    return 0xAC00 <= code <= 0xD7A3 and ((code - 0xAC00) % 28) != 0


def _strip_hangul_suffixes(text: str, rules: Mapping[str, Any]) -> tuple[str, bool]:
    if len(text) <= 1:
        return text, False

    raw_verb_endings = rules.get("verb_endings")
    if isinstance(raw_verb_endings, (list, tuple)):
        verb_endings = raw_verb_endings
    else:
        raw_suffixes = rules.get("suffixes")
        verb_endings = raw_suffixes if isinstance(raw_suffixes, (list, tuple)) else ()

    raw_dict_ending = rules.get("dictionary_ending")
    dict_ending = raw_dict_ending if isinstance(raw_dict_ending, str) and raw_dict_ending else ""

    raw_compound = rules.get("compound_particles")
    compound_particles = raw_compound if isinstance(raw_compound, (list, tuple)) else ()

    raw_contracted = rules.get("contracted_endings")
    contracted_endings = raw_contracted if isinstance(raw_contracted, Mapping) else None

    for ending in verb_endings:
        if isinstance(ending, str) and ending and text.endswith(ending):
            candidate = text[: -len(ending)]
            if len(candidate) >= 1 and (len(ending) >= 2 or len(candidate) >= 2):
                if (
                    contracted_endings is not None
                    and ending in contracted_endings
                    and not _has_hangul_jongseong(candidate[-1])
                ):
                    return f"{candidate}{contracted_endings[ending]}", True
                return candidate, True

    if dict_ending and text.endswith(dict_ending):
        candidate = text[: -len(dict_ending)]
        if len(candidate) >= 2 or (len(candidate) == 1 and _has_hangul_jongseong(candidate[0])):
            return candidate, True

    min_compound_stem = _int_rule(rules.get("min_compound_particle_stem"), 2)
    if len(text) >= 3:
        for particle in compound_particles:
            if isinstance(particle, str) and particle and text.endswith(particle):
                candidate = text[: -len(particle)]
                if len(candidate) >= min_compound_stem:
                    return candidate, True

    single_particles = rules.get("single_char_suffixes")
    if isinstance(single_particles, (list, tuple)):
        for particle in single_particles:
            if isinstance(particle, str) and particle and text.endswith(particle):
                candidate = text[: -len(particle)]
                if len(candidate) >= 1:
                    return candidate, True

    return text, False


def _strip_kana_suffixes(text: str, rules: Mapping[str, Any]) -> tuple[str, bool]:
    if len(text) <= 1:
        return text, False
    suffixes = rules.get("suffixes")
    if not isinstance(suffixes, (list, tuple)):
        return text, False

    raw_i_row = rules.get("godan_i_row")
    godan_i_row = raw_i_row if isinstance(raw_i_row, str) else ""
    raw_a_row = rules.get("godan_a_row")
    godan_a_row = raw_a_row if isinstance(raw_a_row, str) else ""

    raw_i_sufs = rules.get("godan_i_suffixes")
    godan_i_suffixes = set(raw_i_sufs) if isinstance(raw_i_sufs, (list, tuple)) else set()
    raw_a_sufs = rules.get("godan_a_suffixes")
    godan_a_suffixes = set(raw_a_sufs) if isinstance(raw_a_sufs, (list, tuple)) else set()
    raw_a_req = rules.get("godan_a_required_suffixes")
    godan_a_required = set(raw_a_req) if isinstance(raw_a_req, (list, tuple)) else set()

    for suffix in suffixes:
        if isinstance(suffix, str) and suffix and text.endswith(suffix):
            candidate = text[: -len(suffix)]
            if not (candidate and (_KANJI_CHAR_RE.search(candidate) or len(candidate) >= 2)):
                continue
            rows = ""
            if suffix in godan_i_suffixes:
                rows += godan_i_row
            if suffix in godan_a_suffixes:
                rows += godan_a_row
            if rows and len(candidate) >= 2 and candidate[-1] in rows:
                trimmed = candidate[:-1]
                if _KANJI_CHAR_RE.search(trimmed) or (len(suffix) >= 2 and len(trimmed) >= 2):
                    return trimmed, True
            if suffix in godan_a_required:
                continue
            return candidate, True
    return text, False


def _strip_suffixes(
    text: str,
    rules: Mapping[str, Any],
    script: str,
    min_stem: int,
    min_word_for_suffix: int,
) -> tuple[str, bool]:
    if script == "hangul":
        return _strip_hangul_suffixes(text, rules)
    if script == "kana":
        return _strip_kana_suffixes(text, rules)

    suffixes = rules.get("suffixes")
    if isinstance(suffixes, (list, tuple)) and suffixes and len(text) >= min_word_for_suffix:
        for suffix in suffixes:
            if isinstance(suffix, str) and suffix and text.endswith(suffix):
                candidate = text[: -len(suffix)]
                if len(candidate) >= min_stem:
                    return candidate, True

    single_suffixes = rules.get("single_char_suffixes")
    if isinstance(single_suffixes, (list, tuple)) and single_suffixes:
        min_single = _int_rule(rules.get("min_single_char_stem"), 1)
        for suffix in single_suffixes:
            if isinstance(suffix, str) and suffix and text.endswith(suffix):
                candidate = text[: -len(suffix)]
                if len(candidate) >= min_single:
                    return candidate, True

    return text, False


def _apply_post_suffix_replacements(
    trimmed: str, rules: Mapping[str, Any], min_stem: int
) -> str:
    pairs = rules.get("post_suffix_replacements")
    if not isinstance(pairs, (list, tuple)):
        return trimmed
    for pair in pairs:
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and pair[0]:
            old_end, new_end = str(pair[0]), str(pair[1])
            if trimmed.endswith(old_end):
                replaced = trimmed[: -len(old_end)] + new_end
                if len(replaced) >= min_stem:
                    return replaced
    return trimmed


def apply_stem_rules(
    raw_word: str,
    rules: Mapping[str, Any] | None,
    profile: Any,
) -> str:
    """Execute declarative ``stem_rules`` for ``profile`` on ``raw_word``."""
    r: Mapping[str, Any] = rules if isinstance(rules, Mapping) else {}
    script = str(getattr(profile, "script", "latin") or "latin")

    cleaned = _extract_content_word(raw_word, script, r, profile)
    if not cleaned:
        return ""

    raw_normalized, use_nfkc = _normalize_for_stem(cleaned, r, script)
    if not raw_normalized:
        return ""

    normalized = _apply_replacements(raw_normalized, r.get("pre_replacements"))

    preserve_words = r.get("preserve_words")
    if isinstance(preserve_words, (list, tuple, set, frozenset)) and normalized in preserve_words:
        return normalized

    text = _strip_proclitics(normalized, r)
    text = _strip_pre_suffixes(text, r)

    irregular = _lookup_irregular(text, r)
    if irregular is not None:
        return irregular

    profile_min_stem = getattr(profile, "min_stem_length", None)
    fallback_min_stem = (
        int(profile_min_stem)
        if isinstance(profile_min_stem, (int, float))
        and not isinstance(profile_min_stem, bool)
        and profile_min_stem >= 1
        else 3
    )
    min_stem = _int_rule(r.get("min_stem"), fallback_min_stem)
    min_word_for_suffix = _int_rule(r.get("min_word_len_for_suffix"), min_stem + 1)
    max_len = _int_rule(r.get("max_len"), 0 if use_nfkc else 6)

    trimmed, stripped = _strip_suffixes(text, r, script, min_stem, min_word_for_suffix)
    adjusted = _apply_post_suffix_replacements(trimmed, r, min_stem) if stripped else text
    out = _apply_replacements(adjusted, r.get("replacements"))
    return out[:max_len] if max_len > 0 else out

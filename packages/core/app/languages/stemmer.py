"""Declarative rule-based stemmer engine shared across Python and JS profiles.

Mirrors ``applyStemRules`` in ``packages/ui/static/js/lib/language-stemmer.js``
so backend vocabulary tracking and frontend reader highlighting compute
identical stems from a single ``LanguageProfile.stem_rules`` definition.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping
from typing import Any

from .stemmer_compiler import (
    CompiledStemRules,
    SuffixBucketIndex,
    _int_rule,
    _KanaGodanConfig,
    compile_stem_rules,
)
from .text import _CONTENT_WORD_SPLIT_RE, _KANJI_CHAR_RE, fold_text

__all__ = [
    "CompiledStemRules",
    "_int_rule",
    "apply_compiled_stem_rules",
    "apply_stem_rules",
    "compile_stem_rules",
]


def _is_letter_or_number(ch: str) -> bool:
    return ch.isalnum() or unicodedata.category(ch)[0] == "M"


def _trim_punct(text: str) -> str:
    """Trim leading and trailing non-letter, non-number characters (mirrors JS ``TRIM_PUNCT_RE``)."""
    if not text or (text[0].isalnum() and text[-1].isalnum()):
        return text
    start = 0
    end = len(text)
    while start < end and not _is_letter_or_number(text[start]):
        start += 1
    while end > start and not _is_letter_or_number(text[end - 1]):
        end -= 1
    return text[start:end]


def _extract_kana_content_word(raw: str, token_pattern_re: re.Pattern[str] | None) -> str:
    normalized = unicodedata.normalize("NFKC", raw)
    tokens: list[str] = token_pattern_re.findall(normalized) if token_pattern_re is not None else []
    if not tokens:
        return _trim_punct(normalized)
    kanji_tokens = [tok for tok in tokens if _KANJI_CHAR_RE.search(tok)]
    return max(kanji_tokens or tokens, key=len)


def _extract_content_word(
    word: str, script: str, token_pattern_re: re.Pattern[str] | None = None
) -> str:
    raw = (word or "").strip()
    if not raw:
        return ""
    if script == "kana":
        return _extract_kana_content_word(raw, token_pattern_re)
    if raw.isalnum():
        return raw
    pieces = [cleaned for piece in _CONTENT_WORD_SPLIT_RE.split(raw) if (cleaned := _trim_punct(piece))]
    return max(pieces, key=len) if pieces else _trim_punct(raw)


def _normalize_for_stem(cleaned: str, normalize_mode: str) -> str:
    if normalize_mode == "nfkc":
        return unicodedata.normalize("NFKC", cleaned).lower()
    if normalize_mode == "nfc":
        return unicodedata.normalize("NFC", cleaned).lower().replace("’", "'")
    return fold_text(cleaned).replace("’", "'")


def _apply_replacements(text: str, pairs: tuple[tuple[str, str], ...]) -> str:
    out = text
    for old, new in pairs:
        out = out.replace(old, new)
    return out


def _strip_proclitics(text: str, compiled: CompiledStemRules) -> str:
    text_len = len(text)
    for prefix, min_total_len in compiled.strip_proclitics:
        if text_len >= min_total_len and text.startswith(prefix):
            return text[len(prefix) :]
    return text


def _strip_listed_prefix(text: str, prefixes: tuple[str, ...], min_rem: int) -> tuple[str, bool]:
    text_len = len(text)
    for prefix in prefixes:
        if text_len - len(prefix) >= min_rem and text.startswith(prefix):
            return text[len(prefix) :], True
    return text, False


def _strip_infixes(text: str, compiled: CompiledStemRules) -> tuple[str, bool]:
    text_len = len(text)
    req = compiled.min_infix_stem
    for lead, combined in compiled.strip_infixes:
        if text_len - len(combined) >= req and text.startswith(combined):
            return lead + text[len(combined) :], True
    return text, False


def _strip_pre_suffixes(text: str, compiled: CompiledStemRules) -> str:
    if not compiled.pre_suffixes_by_last or len(text) < compiled.pre_suffix_min_len:
        return text
    bucket = compiled.pre_suffixes_by_last.get(text[-1])
    if not bucket:
        return text
    for suffix in bucket:
        if text.endswith(suffix) and len(text) > len(suffix):
            return text[: -len(suffix)]
    return text


def _has_hangul_jongseong(ch: str) -> bool:
    if not ch:
        return False
    code = ord(ch[0])
    return 0xAC00 <= code <= 0xD7A3 and ((code - 0xAC00) % 28) != 0


def _match_suffix_bucket(
    text: str,
    buckets: SuffixBucketIndex,
    predicate: Callable[[str, str], bool],
) -> tuple[str, str] | None:
    if not text or not buckets:
        return None
    bucket = buckets.get(text[-1])
    if not bucket:
        return None
    for suffix in bucket:
        if text.endswith(suffix):
            candidate = text[: -len(suffix)]
            if predicate(candidate, suffix):
                return candidate, suffix
    return None


def _strip_hangul_verb_ending(text: str, compiled: CompiledStemRules) -> str | None:
    matched = _match_suffix_bucket(
        text,
        compiled.verb_endings_by_last,
        lambda candidate, ending: len(candidate) >= 1 and (len(ending) >= 2 or len(candidate) >= 2),
    )
    if matched is None:
        return None
    candidate, ending = matched
    contracted = compiled.contracted_endings.get(ending)
    if contracted is not None and not _has_hangul_jongseong(candidate[-1]):
        return f"{candidate}{contracted}"
    return candidate


def _strip_hangul_dictionary_ending(text: str, compiled: CompiledStemRules) -> str | None:
    dict_ending = compiled.dictionary_ending
    if not dict_ending or not text.endswith(dict_ending):
        return None
    return text[: -len(dict_ending)] or None


def _strip_hangul_compound_particle(text: str, compiled: CompiledStemRules) -> str | None:
    if len(text) < 3:
        return None
    min_compound_stem = compiled.min_compound_particle_stem
    matched = _match_suffix_bucket(
        text, compiled.compound_particles_by_last, lambda candidate, _p: len(candidate) >= min_compound_stem
    )
    return matched[0] if matched is not None else None


def _strip_hangul_single_particle(text: str, compiled: CompiledStemRules) -> str | None:
    matched = _match_suffix_bucket(
        text, compiled.single_char_suffixes_by_last, lambda candidate, _p: len(candidate) >= 1
    )
    return matched[0] if matched is not None else None


_HANGUL_SUFFIX_STAGES: tuple[Callable[[str, CompiledStemRules], str | None], ...] = (
    _strip_hangul_verb_ending,
    _strip_hangul_dictionary_ending,
    _strip_hangul_compound_particle,
    _strip_hangul_single_particle,
)


def _strip_hangul_suffixes(text: str, compiled: CompiledStemRules) -> tuple[str, bool]:
    if len(text) <= 1:
        return text, False
    for stage in _HANGUL_SUFFIX_STAGES:
        trimmed = stage(text, compiled)
        if trimmed is not None:
            return trimmed, True
    return text, False


def _is_valid_kana_candidate(candidate: str) -> bool:
    return bool(candidate) and (bool(_KANJI_CHAR_RE.search(candidate)) or len(candidate) >= 2)


def _trim_kana_godan_row(candidate: str, suffix: str, config: _KanaGodanConfig) -> str | None:
    rows = (config.i_row if suffix in config.i_suffixes else "") + (config.a_row if suffix in config.a_suffixes else "")
    if not rows or len(candidate) < 2 or candidate[-1] not in rows:
        return None
    trimmed = candidate[:-1]
    return trimmed if (_KANJI_CHAR_RE.search(trimmed) or (len(suffix) >= 2 and len(trimmed) >= 2)) else None


def _strip_kana_suffixes(text: str, compiled: CompiledStemRules) -> tuple[str, bool]:
    if len(text) <= 1 or not compiled.suffixes_by_last:
        return text, False
    bucket = compiled.suffixes_by_last.get(text[-1])
    if not bucket:
        return text, False

    config = compiled.kana_godan
    for suffix in bucket:
        if not text.endswith(suffix):
            continue
        candidate = text[: -len(suffix)]
        if not _is_valid_kana_candidate(candidate):
            continue
        trimmed = _trim_kana_godan_row(candidate, suffix, config)
        if trimmed is not None:
            return trimmed, True
        if suffix in config.a_required:
            continue
        return candidate, True
    return text, False


_SCRIPT_SUFFIX_STRIPPERS: dict[str, Callable[[str, CompiledStemRules], tuple[str, bool]]] = {
    "hangul": _strip_hangul_suffixes,
    "kana": _strip_kana_suffixes,
}


def _strip_generic_suffixes(text: str, compiled: CompiledStemRules) -> tuple[str, bool]:
    min_stem = compiled.min_stem
    if len(text) >= compiled.min_word_len_for_suffix:
        matched = _match_suffix_bucket(
            text, compiled.suffixes_by_last, lambda candidate, _s: len(candidate) >= min_stem
        )
        if matched is not None:
            return matched[0], True
    min_single = compiled.min_single_char_stem
    matched = _match_suffix_bucket(
        text, compiled.single_char_suffixes_by_last, lambda candidate, _s: len(candidate) >= min_single
    )
    return (matched[0], True) if matched is not None else (text, False)


def _strip_suffixes(text: str, compiled: CompiledStemRules) -> tuple[str, bool]:
    stripper = _SCRIPT_SUFFIX_STRIPPERS.get(compiled.script)
    return stripper(text, compiled) if stripper is not None else _strip_generic_suffixes(text, compiled)


def _apply_post_suffix_replacements(trimmed: str, compiled: CompiledStemRules) -> str:
    if not trimmed or not compiled.post_suffix_replacements_by_last:
        return trimmed
    bucket = compiled.post_suffix_replacements_by_last.get(trimmed[-1])
    if not bucket:
        return trimmed
    min_stem = compiled.min_stem
    for old_end, new_end in bucket:
        if trimmed.endswith(old_end):
            replaced = trimmed[: -len(old_end)] + new_end
            if len(replaced) >= min_stem:
                return replaced
    return trimmed


def _strip_affixes(
    text: str, adjusted: str, compiled: CompiledStemRules
) -> tuple[str, bool, str | None]:
    preserved = compiled.prefix_preserve_words
    if text in preserved or adjusted in preserved:
        return adjusted, False, None
    adjusted, bare_stripped = _strip_listed_prefix(
        adjusted, compiled.bare_proclitics, compiled.min_bare_proclitic_stem
    )
    if bare_stripped:
        return adjusted, False, compiled.irregulars.get(adjusted)
    adjusted, affix_stripped = _strip_infixes(adjusted, compiled)
    if not affix_stripped:
        adjusted, affix_stripped = _strip_listed_prefix(
            adjusted, compiled.strip_prefixes, compiled.min_prefix_stem
        )
    if affix_stripped:
        return adjusted, True, compiled.irregulars.get(adjusted)
    return adjusted, False, None


def _apply_prefix_strip_suffixes(adjusted: str, compiled: CompiledStemRules) -> str:
    min_stem = compiled.min_stem
    matched = _match_suffix_bucket(
        adjusted, compiled.prefix_strip_suffixes_by_last, lambda candidate, _s: len(candidate) >= min_stem
    )
    return _apply_post_suffix_replacements(matched[0], compiled) if matched is not None else adjusted


def apply_compiled_stem_rules(raw_word: str, compiled: CompiledStemRules) -> str:
    """Execute precompiled ``stem_rules`` on ``raw_word``."""
    cleaned = _extract_content_word(raw_word, compiled.script, compiled.token_pattern_re)
    if not cleaned:
        return ""
    raw_normalized = _normalize_for_stem(cleaned, compiled.normalize_mode)
    if not raw_normalized:
        return ""
    normalized = _apply_replacements(raw_normalized, compiled.pre_replacements)
    if normalized in compiled.preserve_words:
        return normalized

    text = _strip_pre_suffixes(_strip_proclitics(normalized, compiled), compiled)
    if (irregular := compiled.irregulars.get(text)) is not None:
        return irregular

    trimmed, stripped = _strip_suffixes(text, compiled)
    adjusted = _apply_post_suffix_replacements(trimmed, compiled) if stripped else text

    adjusted, affix_stripped, affix_irregular = _strip_affixes(text, adjusted, compiled)
    if affix_irregular is not None:
        return affix_irregular

    if not stripped and affix_stripped:
        adjusted = _apply_prefix_strip_suffixes(adjusted, compiled)

    out = _apply_replacements(adjusted, compiled.replacements)
    return out[: compiled.max_len] if compiled.max_len > 0 else out


def apply_stem_rules(raw_word: str, rules: Mapping[str, Any] | None, profile: Any) -> str:
    """Execute declarative ``stem_rules`` for ``profile`` on ``raw_word``."""
    return apply_compiled_stem_rules(raw_word, compile_stem_rules(rules, profile))

"""Declarative rule-based stemmer engine shared across Python and JS profiles.

Mirrors ``applyStemRules`` in ``packages/ui/static/js/lib/language-stemmer.js``
so backend vocabulary tracking and frontend reader highlighting compute
identical stems from a single ``LanguageProfile.stem_rules`` definition.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable, Mapping
from functools import lru_cache
from typing import Any, NamedTuple

from .text import _CONTENT_WORD_SPLIT_RE, _KANJI_CHAR_RE, fold_text


@lru_cache(maxsize=16)
def _compile_token_pattern(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


def _is_letter_or_number(ch: str) -> bool:
    return unicodedata.category(ch)[0] in ("L", "N", "M")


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
    mode = rules.get("normalize")
    use_nfkc = mode == "nfkc" or script in ("cjk", "kana", "hangul")
    if use_nfkc:
        return unicodedata.normalize("NFKC", cleaned).lower(), True
    if mode == "nfc":
        return unicodedata.normalize("NFC", cleaned).lower().replace("’", "'"), False
    return fold_text(cleaned).replace("’", "'"), False


def _int_rule(value: Any, default: int) -> int:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value):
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


def _strip_proclitics(text: str, rules: Mapping[str, Any], min_stem: int = 1) -> str:
    proclitics = rules.get("strip_proclitics")
    if not isinstance(proclitics, (list, tuple)):
        return text
    explicit_min = _int_rule(rules.get("min_proclitic_stem"), 0)
    for prefix in proclitics:
        if not isinstance(prefix, str) or not prefix or not text.startswith(prefix):
            continue
        required_rem = explicit_min if explicit_min > 0 else (1 if prefix.endswith("'") else max(1, min_stem))
        if len(text) - len(prefix) >= required_rem:
            return text[len(prefix) :]
    return text


def _strip_listed_prefix(
    text: str,
    prefixes: Any,
    min_rem: int,
) -> tuple[str, bool]:
    if not isinstance(prefixes, (list, tuple)):
        return text, False
    req = max(1, min_rem)
    for prefix in prefixes:
        if isinstance(prefix, str) and prefix and text.startswith(prefix) and len(text) - len(prefix) >= req:
            return text[len(prefix) :], True
    return text, False


def _strip_infixes(
    text: str,
    rules: Mapping[str, Any],
    min_stem: int,
) -> tuple[str, bool]:
    infixes = rules.get("strip_infixes")
    if not isinstance(infixes, (list, tuple)):
        return text, False
    req = max(1, _int_rule(rules.get("min_infix_stem"), min_stem))
    for pair in infixes:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        lead, infix = str(pair[0]), str(pair[1])
        if not lead or not infix:
            continue
        combined = lead + infix
        if text.startswith(combined) and len(text) - len(combined) >= req:
            return lead + text[len(combined) :], True
    return text, False


def _is_prefix_preserved(text: str, rules: Mapping[str, Any]) -> bool:
    preserved = rules.get("prefix_preserve_words")
    return isinstance(preserved, (list, tuple, set, frozenset)) and text in preserved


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


def _match_suffix(
    text: str,
    suffixes: Any,
    predicate: Callable[[str, str], bool],
) -> tuple[str, str] | None:
    if not isinstance(suffixes, (list, tuple)):
        return None
    for suffix in suffixes:
        if isinstance(suffix, str) and suffix and text.endswith(suffix):
            candidate = text[: -len(suffix)]
            if predicate(candidate, suffix):
                return candidate, suffix
    return None


def _strip_hangul_verb_ending(text: str, rules: Mapping[str, Any]) -> str | None:
    raw_verb_endings = rules.get("verb_endings")
    verb_endings = raw_verb_endings if isinstance(raw_verb_endings, (list, tuple)) else rules.get("suffixes")
    matched = _match_suffix(
        text,
        verb_endings,
        lambda candidate, ending: len(candidate) >= 1 and (len(ending) >= 2 or len(candidate) >= 2),
    )
    if matched is None:
        return None
    candidate, ending = matched
    contracted_endings = rules.get("contracted_endings")
    if (
        isinstance(contracted_endings, Mapping)
        and ending in contracted_endings
        and not _has_hangul_jongseong(candidate[-1])
    ):
        return f"{candidate}{contracted_endings[ending]}"
    return candidate


def _strip_hangul_dictionary_ending(text: str, rules: Mapping[str, Any]) -> str | None:
    dict_ending = rules.get("dictionary_ending")
    if not isinstance(dict_ending, str) or not dict_ending or not text.endswith(dict_ending):
        return None
    candidate = text[: -len(dict_ending)]
    if candidate:
        return candidate
    return None


def _strip_hangul_compound_particle(text: str, rules: Mapping[str, Any]) -> str | None:
    if len(text) < 3:
        return None
    min_compound_stem = _int_rule(rules.get("min_compound_particle_stem"), 2)
    matched = _match_suffix(
        text,
        rules.get("compound_particles"),
        lambda candidate, _particle: len(candidate) >= min_compound_stem,
    )
    return matched[0] if matched is not None else None


def _strip_hangul_single_particle(text: str, rules: Mapping[str, Any]) -> str | None:
    matched = _match_suffix(
        text,
        rules.get("single_char_suffixes"),
        lambda candidate, _particle: len(candidate) >= 1,
    )
    return matched[0] if matched is not None else None


_HANGUL_SUFFIX_STAGES: tuple[Callable[[str, Mapping[str, Any]], str | None], ...] = (
    _strip_hangul_verb_ending,
    _strip_hangul_dictionary_ending,
    _strip_hangul_compound_particle,
    _strip_hangul_single_particle,
)


def _strip_hangul_suffixes(text: str, rules: Mapping[str, Any]) -> tuple[str, bool]:
    if len(text) <= 1:
        return text, False
    for stage in _HANGUL_SUFFIX_STAGES:
        trimmed = stage(text, rules)
        if trimmed is not None:
            return trimmed, True
    return text, False


class _KanaGodanConfig(NamedTuple):
    i_row: str
    a_row: str
    i_suffixes: frozenset[str]
    a_suffixes: frozenset[str]
    a_required: frozenset[str]


@lru_cache(maxsize=64)
def _compile_kana_suffix_set(items: tuple[str, ...]) -> frozenset[str]:
    return frozenset(items)


def _kana_suffix_set(rules: Mapping[str, Any], key: str) -> frozenset[str]:
    raw = rules.get(key)
    if isinstance(raw, frozenset):
        return raw
    if isinstance(raw, set):
        return _compile_kana_suffix_set(tuple(sorted(item for item in raw if isinstance(item, str))))
    if not isinstance(raw, (list, tuple)) or not raw:
        return frozenset()
    return _compile_kana_suffix_set(tuple(item for item in raw if isinstance(item, str)))


def _get_kana_godan_config(rules: Mapping[str, Any]) -> _KanaGodanConfig:
    raw_i_row = rules.get("godan_i_row")
    raw_a_row = rules.get("godan_a_row")
    return _KanaGodanConfig(
        i_row=raw_i_row if isinstance(raw_i_row, str) else "",
        a_row=raw_a_row if isinstance(raw_a_row, str) else "",
        i_suffixes=_kana_suffix_set(rules, "godan_i_suffixes"),
        a_suffixes=_kana_suffix_set(rules, "godan_a_suffixes"),
        a_required=_kana_suffix_set(rules, "godan_a_required_suffixes"),
    )


def _is_valid_kana_candidate(candidate: str) -> bool:
    return bool(candidate) and (bool(_KANJI_CHAR_RE.search(candidate)) or len(candidate) >= 2)


def _trim_kana_godan_row(
    candidate: str,
    suffix: str,
    config: _KanaGodanConfig,
) -> str | None:
    rows = (config.i_row if suffix in config.i_suffixes else "") + (
        config.a_row if suffix in config.a_suffixes else ""
    )
    if not rows or len(candidate) < 2 or candidate[-1] not in rows:
        return None
    trimmed = candidate[:-1]
    if _KANJI_CHAR_RE.search(trimmed) or (len(suffix) >= 2 and len(trimmed) >= 2):
        return trimmed
    return None


def _strip_kana_suffixes(text: str, rules: Mapping[str, Any]) -> tuple[str, bool]:
    if len(text) <= 1:
        return text, False
    suffixes = rules.get("suffixes")
    if not isinstance(suffixes, (list, tuple)):
        return text, False

    config = _get_kana_godan_config(rules)
    for suffix in suffixes:
        if not isinstance(suffix, str) or not suffix or not text.endswith(suffix):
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


_SCRIPT_SUFFIX_STRIPPERS: dict[str, Callable[[str, Mapping[str, Any]], tuple[str, bool]]] = {
    "hangul": _strip_hangul_suffixes,
    "kana": _strip_kana_suffixes,
}


def _strip_generic_suffixes(
    text: str,
    rules: Mapping[str, Any],
    min_stem: int,
    min_word_for_suffix: int,
) -> tuple[str, bool]:
    if len(text) >= min_word_for_suffix:
        matched = _match_suffix(
            text,
            rules.get("suffixes"),
            lambda candidate, _suffix: len(candidate) >= min_stem,
        )
        if matched is not None:
            return matched[0], True

    min_single = _int_rule(rules.get("min_single_char_stem"), 1)
    matched = _match_suffix(
        text,
        rules.get("single_char_suffixes"),
        lambda candidate, _suffix: len(candidate) >= min_single,
    )
    if matched is not None:
        return matched[0], True

    return text, False


def _strip_suffixes(
    text: str,
    rules: Mapping[str, Any],
    script: str,
    min_stem: int,
    min_word_for_suffix: int,
) -> tuple[str, bool]:
    stripper = _SCRIPT_SUFFIX_STRIPPERS.get(script)
    if stripper is not None:
        return stripper(text, rules)
    return _strip_generic_suffixes(text, rules, min_stem, min_word_for_suffix)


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

    profile_min_stem = _int_rule(getattr(profile, "min_stem_length", None), 0)
    fallback_min_stem = profile_min_stem if profile_min_stem >= 1 else 3
    min_stem = _int_rule(r.get("min_stem"), fallback_min_stem)

    text = _strip_proclitics(normalized, r, min_stem)
    text = _strip_pre_suffixes(text, r)

    irregular = _lookup_irregular(text, r)
    if irregular is not None:
        return irregular

    min_word_for_suffix = _int_rule(r.get("min_word_len_for_suffix"), min_stem + 1)
    max_len = _int_rule(r.get("max_len"), 0 if use_nfkc else 6)

    trimmed, stripped = _strip_suffixes(text, r, script, min_stem, min_word_for_suffix)
    adjusted = _apply_post_suffix_replacements(trimmed, r, min_stem) if stripped else text

    affix_stripped = False
    if not _is_prefix_preserved(text, r) and not _is_prefix_preserved(adjusted, r):
        bare_min = _int_rule(r.get("min_bare_proclitic_stem"), min_stem)
        adjusted, bare_stripped = _strip_listed_prefix(adjusted, r.get("bare_proclitics"), bare_min)
        if bare_stripped:
            irregular = _lookup_irregular(adjusted, r)
            if irregular is not None:
                return irregular
        else:
            adjusted, infix_stripped = _strip_infixes(adjusted, r, min_stem)
            if infix_stripped:
                affix_stripped = True
            else:
                prefix_min = _int_rule(r.get("min_prefix_stem"), min_stem)
                adjusted, prefix_stripped = _strip_listed_prefix(
                    adjusted, r.get("strip_prefixes"), prefix_min
                )
                affix_stripped = prefix_stripped
            if affix_stripped:
                irregular = _lookup_irregular(adjusted, r)
                if irregular is not None:
                    return irregular

    if not stripped and affix_stripped:
        matched = _match_suffix(
            adjusted,
            r.get("prefix_strip_suffixes"),
            lambda candidate, _suffix: len(candidate) >= min_stem,
        )
        if matched is not None:
            adjusted = _apply_post_suffix_replacements(matched[0], r, min_stem)

    out = _apply_replacements(adjusted, r.get("replacements"))
    return out[:max_len] if max_len > 0 else out

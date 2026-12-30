"""Precompiler and last-character suffix indexing for declarative stem rules.

Compiles each ``LanguageProfile.stem_rules`` mapping once into a typed,
immutable :class:`CompiledStemRules` object and indexes suffix lists and
derived suffix families by their last character to avoid per-word dict
lookups, ``isinstance`` validation, and linear suffix scans.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, NamedTuple

SuffixBucketIndex = dict[str, tuple[str, ...]]
PostReplacementBucketIndex = dict[str, tuple[tuple[str, str], ...]]
SuffixFamilyIndex = dict[str, tuple[tuple[str, int, int], ...]]


class _KanaGodanConfig(NamedTuple):
    i_row: str
    a_row: str
    i_suffixes: frozenset[str]
    a_suffixes: frozenset[str]
    a_required: frozenset[str]


@lru_cache(maxsize=16)
def _compile_token_pattern(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


def _int_rule(value: Any, default: int) -> int:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        return value
    return int(value) if isinstance(value, float) and math.isfinite(value) else default


def _compile_str_set(raw: Any) -> frozenset[str]:
    if isinstance(raw, frozenset):
        return raw
    if not isinstance(raw, (list, tuple, set)):
        return frozenset()
    return frozenset(item for item in raw if isinstance(item, str))


def _compile_str_tuple(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(item for item in raw if isinstance(item, str) and item)


def _compile_str_mapping(raw: Any) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        return {}
    return {k: str(v) for k, v in raw.items() if isinstance(k, str)}


def _compile_replacement_pairs(raw: Any) -> tuple[tuple[str, str], ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    pairs: list[tuple[str, str]] = []
    for pair in raw:
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and pair[0]:
            pairs.append((str(pair[0]), str(pair[1])))
    return tuple(pairs)


def _compile_infixes(raw: Any) -> tuple[tuple[str, str], ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    compiled: list[tuple[str, str]] = []
    for pair in raw:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            lead, infix = str(pair[0]), str(pair[1])
            if lead and infix:
                compiled.append((lead, lead + infix))
    return tuple(compiled)


def _compile_proclitics(raw: Any, explicit_min: int, min_stem: int) -> tuple[tuple[str, int], ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    default_rem = max(1, min_stem)
    compiled: list[tuple[str, int]] = []
    for prefix in raw:
        if not isinstance(prefix, str) or not prefix:
            continue
        required_rem = explicit_min if explicit_min > 0 else (1 if prefix.endswith("'") else default_rem)
        compiled.append((prefix, len(prefix) + required_rem))
    return tuple(compiled)


def _index_suffixes_by_last_char(raw: Any) -> SuffixBucketIndex:
    if not isinstance(raw, (list, tuple)):
        return {}
    buckets: dict[str, list[str]] = {}
    for suffix in raw:
        if isinstance(suffix, str) and suffix:
            buckets.setdefault(suffix[-1], []).append(suffix)
    return {ch: tuple(items) for ch, items in buckets.items()}


def _index_post_replacements_by_last_char(raw: Any) -> PostReplacementBucketIndex:
    if not isinstance(raw, (list, tuple)):
        return {}
    buckets: dict[str, list[tuple[str, str]]] = {}
    for pair in raw:
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and pair[0]:
            old_end, new_end = str(pair[0]), str(pair[1])
            buckets.setdefault(old_end[-1], []).append((old_end, new_end))
    return {ch: tuple(items) for ch, items in buckets.items()}


def _compile_kana_godan_config(rules: Mapping[str, Any]) -> _KanaGodanConfig:
    raw_i_row = rules.get("godan_i_row")
    raw_a_row = rules.get("godan_a_row")
    return _KanaGodanConfig(
        i_row=raw_i_row if isinstance(raw_i_row, str) else "",
        a_row=raw_a_row if isinstance(raw_a_row, str) else "",
        i_suffixes=_compile_str_set(rules.get("godan_i_suffixes")),
        a_suffixes=_compile_str_set(rules.get("godan_a_suffixes")),
        a_required=_compile_str_set(rules.get("godan_a_required_suffixes")),
    )


def _compile_kana_token_pattern(
    script: str, rules: Mapping[str, Any], profile: Any
) -> re.Pattern[str] | None:
    if script != "kana":
        return None
    raw_pattern = rules.get("token_pattern")
    wp = getattr(profile, "word_pattern", None)
    pattern = raw_pattern if isinstance(raw_pattern, str) and raw_pattern else (wp if isinstance(wp, str) and wp else "")
    return _compile_token_pattern(pattern) if pattern else None


@dataclass(frozen=True, slots=True)
class CompiledStemRules:
    """Immutable, typed stemmer rule bundle with last-character suffix buckets."""

    script: str
    normalize_mode: str
    token_pattern_re: re.Pattern[str] | None
    pre_replacements: tuple[tuple[str, str], ...]
    replacements: tuple[tuple[str, str], ...]
    preserve_words: frozenset[str]
    prefix_preserve_words: frozenset[str]
    min_stem: int
    min_word_len_for_suffix: int
    max_len: int
    strip_proclitics: tuple[tuple[str, int], ...]
    pre_suffixes_by_last: SuffixBucketIndex
    pre_suffix_min_len: int
    irregulars: dict[str, str]
    suffixes_by_last: SuffixBucketIndex
    single_char_suffixes_by_last: SuffixBucketIndex
    min_single_char_stem: int
    verb_endings_by_last: SuffixBucketIndex
    contracted_endings: dict[str, str]
    dictionary_ending: str
    compound_particles_by_last: SuffixBucketIndex
    min_compound_particle_stem: int
    kana_godan: _KanaGodanConfig
    post_suffix_replacements_by_last: PostReplacementBucketIndex
    bare_proclitics: tuple[str, ...]
    min_bare_proclitic_stem: int
    strip_infixes: tuple[tuple[str, str], ...]
    min_infix_stem: int
    strip_prefixes: tuple[str, ...]
    min_prefix_stem: int
    prefix_strip_suffixes_by_last: SuffixBucketIndex


def compile_stem_rules(rules: Mapping[str, Any] | None, profile: Any) -> CompiledStemRules:
    """Compile declarative ``stem_rules`` for ``profile`` into a :class:`CompiledStemRules`."""
    r: Mapping[str, Any] = rules if isinstance(rules, Mapping) else {}
    script = str(getattr(profile, "script", "latin") or "latin")

    mode = r.get("normalize")
    use_nfkc = mode == "nfkc" or script in ("cjk", "kana", "hangul")
    normalize_mode = "nfkc" if use_nfkc else ("nfc" if mode == "nfc" else "fold")

    profile_min_stem = _int_rule(getattr(profile, "min_stem_length", None), 0)
    min_stem = _int_rule(r.get("min_stem"), profile_min_stem if profile_min_stem >= 1 else 3)
    raw_pre_suffix_min = _int_rule(r.get("pre_suffix_min_len"), 7)

    suffixes_by_last = _index_suffixes_by_last_char(r.get("suffixes"))
    raw_verb_endings = r.get("verb_endings")
    verb_endings_by_last = (
        _index_suffixes_by_last_char(raw_verb_endings)
        if isinstance(raw_verb_endings, (list, tuple))
        else suffixes_by_last
    )
    raw_dict_ending = r.get("dictionary_ending")

    return CompiledStemRules(
        script=script,
        normalize_mode=normalize_mode,
        token_pattern_re=_compile_kana_token_pattern(script, r, profile),
        pre_replacements=_compile_replacement_pairs(r.get("pre_replacements")),
        replacements=_compile_replacement_pairs(r.get("replacements")),
        preserve_words=_compile_str_set(r.get("preserve_words")),
        prefix_preserve_words=_compile_str_set(r.get("prefix_preserve_words")),
        min_stem=min_stem,
        min_word_len_for_suffix=_int_rule(r.get("min_word_len_for_suffix"), min_stem + 1),
        max_len=_int_rule(r.get("max_len"), 0 if use_nfkc else 6),
        strip_proclitics=_compile_proclitics(
            r.get("strip_proclitics"), _int_rule(r.get("min_proclitic_stem"), 0), min_stem
        ),
        pre_suffixes_by_last=_index_suffixes_by_last_char(r.get("pre_suffixes")),
        pre_suffix_min_len=raw_pre_suffix_min if raw_pre_suffix_min > 0 else 7,
        irregulars=_compile_str_mapping(r.get("irregulars")),
        suffixes_by_last=suffixes_by_last,
        single_char_suffixes_by_last=_index_suffixes_by_last_char(r.get("single_char_suffixes")),
        min_single_char_stem=_int_rule(r.get("min_single_char_stem"), 1),
        verb_endings_by_last=verb_endings_by_last,
        contracted_endings=_compile_str_mapping(r.get("contracted_endings")),
        dictionary_ending=raw_dict_ending if isinstance(raw_dict_ending, str) else "",
        compound_particles_by_last=_index_suffixes_by_last_char(r.get("compound_particles")),
        min_compound_particle_stem=_int_rule(r.get("min_compound_particle_stem"), 2),
        kana_godan=_compile_kana_godan_config(r),
        post_suffix_replacements_by_last=_index_post_replacements_by_last_char(r.get("post_suffix_replacements")),
        bare_proclitics=_compile_str_tuple(r.get("bare_proclitics")),
        min_bare_proclitic_stem=max(1, _int_rule(r.get("min_bare_proclitic_stem"), min_stem)),
        strip_infixes=_compile_infixes(r.get("strip_infixes")),
        min_infix_stem=max(1, _int_rule(r.get("min_infix_stem"), min_stem)),
        strip_prefixes=_compile_str_tuple(r.get("strip_prefixes")),
        min_prefix_stem=max(1, _int_rule(r.get("min_prefix_stem"), min_stem)),
        prefix_strip_suffixes_by_last=_index_suffixes_by_last_char(r.get("prefix_strip_suffixes")),
    )


def build_suffix_family_index(folded_families: tuple[tuple[str, ...], ...]) -> SuffixFamilyIndex:
    """Bucket folded derived suffix variants by last character in descending length order."""
    buckets: dict[str, list[tuple[str, int, int]]] = {}
    for family_idx, family in enumerate(folded_families):
        for variant in family:
            if not variant:
                continue
            buckets.setdefault(variant[-1], []).append((variant, len(variant), family_idx))
    return {
        ch: tuple(sorted(items, key=lambda item: (-item[1], item[2])))
        for ch, items in buckets.items()
    }


def match_suffix_families(
    word: str,
    index: SuffixFamilyIndex,
    min_stem_length: int,
) -> frozenset[int]:
    """Return indices of the longest-matching derived suffix families for ``word``."""
    if not word or not index:
        return frozenset()
    bucket = index.get(word[-1])
    if not bucket:
        return frozenset()
    word_len = len(word)
    best_len = 0
    matched: set[int] = set()
    for variant, vlen, family_idx in bucket:
        if vlen < best_len:
            break
        if word_len - vlen >= min_stem_length and word.endswith(variant):
            if vlen > best_len:
                best_len = vlen
                matched = {family_idx}
            else:
                matched.add(family_idx)
    return frozenset(matched)

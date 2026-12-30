"""Declarative server-side lexicon morphology rules for :class:`LanguageProfile`."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PluralRule:
    """Plural-to-singular suffix rewrite rule for offline lexicon lookups."""

    suffix: str
    replacement: str = ""
    strip_len: int | None = None
    match_folded: bool = True


@dataclass(frozen=True)
class StemTailPair:
    """Allowed ``(headword_tail, form_tail)`` pair for non-verb stem matching."""

    head_tail: str
    form_tail: str
    prefix_match: bool = False


@dataclass(frozen=True)
class NounInflectionGuard:
    """Guards empty-headword-tail noun stem matches against unrelated derivations."""

    vowel_chars: str = "aeiou"
    vowel_end_tails: tuple[str, ...] = ("s",)
    consonant_end_tails: tuple[str, ...] = ("es",)
    feminine_tails: tuple[str, ...] = ()
    feminine_head_suffixes: tuple[str, ...] = ()
    feminine_min_head_len: int = 4


@dataclass(frozen=True)
class VerbInflectionGuard:
    """Guards short-infinitive verb stems against cross-conjugation collisions."""

    infinitive_suffixes: tuple[str, ...] = ()
    disallowed_form_suffix: str = ""
    max_head_len: int = 0


@dataclass(frozen=True)
class LexiconMorphologyRules:
    """Server-side morphology configuration used by :mod:`app.lexicon`."""

    orthographic_replacements: tuple[tuple[str, str], ...] = ()
    plural_rules: tuple[PluralRule, ...] = ()
    non_verb_single_char_tails: str = ""
    non_verb_tail_pairs: tuple[StemTailPair, ...] = ()
    noun_guard: NounInflectionGuard | None = None
    verb_guard: VerbInflectionGuard | None = None
    verbal_pos: tuple[str, ...] = ("verb",)
    strict_non_verb_stem: bool = False


DEFAULT_LATIN_PLURAL_RULES: tuple[PluralRule, ...] = (
    PluralRule(suffix="s", replacement="", match_folded=False),
    PluralRule(suffix="es", replacement="", match_folded=False),
)

DEFAULT_LATIN_NON_VERB_TAIL_PAIRS: tuple[StemTailPair, ...] = (
    StemTailPair(head_tail="z", form_tail="c", prefix_match=True),
    StemTailPair(head_tail="l", form_tail="ux", prefix_match=False),
    StemTailPair(head_tail="l", form_tail="is", prefix_match=False),
    StemTailPair(head_tail="ao", form_tail="oes", prefix_match=False),
    StemTailPair(head_tail="ao", form_tail="aes", prefix_match=False),
    StemTailPair(head_tail="y", form_tail="ies", prefix_match=False),
    StemTailPair(head_tail="f", form_tail="v", prefix_match=True),
)

DEFAULT_LATIN_LEXICON_RULES = LexiconMorphologyRules(
    plural_rules=DEFAULT_LATIN_PLURAL_RULES,
    non_verb_single_char_tails="aeiou",
    non_verb_tail_pairs=DEFAULT_LATIN_NON_VERB_TAIL_PAIRS,
)

EMPTY_LEXICON_RULES = LexiconMorphologyRules()

__all__ = [
    "DEFAULT_LATIN_LEXICON_RULES",
    "DEFAULT_LATIN_NON_VERB_TAIL_PAIRS",
    "DEFAULT_LATIN_PLURAL_RULES",
    "EMPTY_LEXICON_RULES",
    "LexiconMorphologyRules",
    "NounInflectionGuard",
    "PluralRule",
    "StemTailPair",
    "VerbInflectionGuard",
]

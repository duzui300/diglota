"""Deterministic concise Russian pronunciation notes for learners."""

from __future__ import annotations

import re

from ._notes_common import (
    RuleGroup,
    build_ipa_note,
    collect_rule_group_cues,
    ipa_stress_cue,
    ipa_syllable_position_cue,
)
from .ru import RU_NON_CYRILLIC_RE, RU_OGO_KEEP_G, RU_WORD_RE, russian_to_ipa

_RU_IPA_VOWEL_RE = re.compile(r"[aeoiuɨɪɐə]")
_RU_CHTO_WORDS = ("что", "чтобы", "чтоб", "ничто")


def _is_genitive_v_ending(word: str, ipa_body: str) -> bool:
    if "v" not in ipa_body:
        return False
    if word in ("его", "сегодня"):
        return True
    return len(word) >= 4 and word.endswith(("ого", "его")) and word not in RU_OGO_KEEP_G


_RU_SOUND_GROUPS: tuple[RuleGroup, ...] = (
    (
        (lambda w, _ipa: w in _RU_CHTO_WORDS, "ч pronounced /ʂ/ here"),
        (_is_genitive_v_ending, "г pronounced /v/ in ending"),
        (lambda w, _ipa: "ъ" in w, "hard sign separates glide /j/"),
        (lambda _w, ipa: "ɕː" in ipa, "щ is a long soft /ɕː/"),
        (lambda w, _ipa: "ь" in w, "soft sign palatalizes consonant"),
        (lambda w, ipa: "ы" in w and "ɨ" in ipa, "ы pronounced back /ɨ/"),
        (lambda _w, ipa: "ʲ" in ipa, "palatalized soft consonant"),
    ),
    (
        (lambda w, ipa: "о" in w and ("ɐ" in ipa or "ə" in ipa), "unstressed о reduces to /ɐ/ or /ə/"),
        (lambda w, ipa: len(w) >= 2 and w[-1] in "бвгджз" and ipa[-1:] in "pfktʂs", "final voiced consonant devoices"),
    ),
)


def _sound_cues(word: str, ipa_body: str) -> list[str]:
    return collect_rule_group_cues(word, ipa_body, _RU_SOUND_GROUPS)


def _stress_cue(word: str, ipa_body: str, *, has_stress_mark: bool = False) -> str | None:
    if "ё" in word:
        return "ё is always stressed"
    return ipa_stress_cue(
        ipa_body,
        syllable_counter=lambda last_ipa: len(_RU_IPA_VOWEL_RE.findall(last_ipa)),
        extra_non_initial_cue=(
            None
            if has_stress_mark
            else (lambda target: ipa_syllable_position_cue(target, _RU_IPA_VOWEL_RE))
        ),
    )


def _collect_ru_cues(primary: str, ipa_body: str) -> list[str]:
    has_stress_mark = "\u0301" in primary
    clean = primary.replace("\u0301", "")
    cues = _sound_cues(clean, ipa_body)
    stress = _stress_cue(clean, ipa_body, has_stress_mark=has_stress_mark)
    if stress:
        cues.append(stress)
    return cues


def russian_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic Russian pronunciation cue."""
    return build_ipa_note(
        text,
        non_script_re=RU_NON_CYRILLIC_RE,
        word_re=RU_WORD_RE,
        to_ipa=russian_to_ipa,
        collect_cues=_collect_ru_cues,
        fallback=lambda _w, _ipa: "clear Russian syllable",
    )

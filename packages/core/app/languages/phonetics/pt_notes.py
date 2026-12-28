"""Deterministic concise Portuguese pronunciation notes for learners."""

from __future__ import annotations

import re

from ._notes_common import (
    RuleGroup,
    build_ipa_note,
    collect_rule_group_cues,
    orthographic_accent_stress_cue,
)
from .pt import PT_ACCENTED_VOWELS, PT_NON_LATIN_RE, PT_WORD_RE, portuguese_to_ipa

_PT_IPA_VOWEL_RE = re.compile(r"[aeiouɛɔɐẽĩõũ]")
_PT_PENULTIMATE_ENDINGS = ("a", "e", "o", "as", "es", "os", "am", "em", "ens")
_PT_NASAL_CHARS = ("\u0303", "ẽ", "ĩ", "õ", "ũ")

_PT_SOUND_GROUPS: tuple[RuleGroup, ...] = (
    (
        (lambda _w, ipa: "ɐ̃w" in ipa, "ão is a nasal diphthong"),
        (lambda _w, ipa: "õj" in ipa or "ɐ̃j" in ipa, "nasal diphthong ending"),
        (lambda _w, ipa: any(ch in ipa for ch in _PT_NASAL_CHARS), "nasalized vowel"),
    ),
    (
        (lambda _w, ipa: "ʎ" in ipa, "lh pronounced /ʎ/"),
        (lambda _w, ipa: "ɲ" in ipa, "nh pronounced /ɲ/"),
        (lambda w, ipa: "ʃ" in ipa and "ch" in w, "ch pronounced /ʃ/"),
        (lambda w, ipa: "ʃ" in ipa and "x" in w, "x pronounced /ʃ/"),
        (lambda _w, ipa: "ʁ" in ipa, "strong r pronounced /ʁ/"),
        (lambda w, _ipa: "ç" in w, "ç pronounced /s/"),
        (lambda _w, ipa: "ʒ" in ipa, "soft g/j pronounced /ʒ/"),
        (lambda w, _ipa: w.startswith("h"), "silent initial h"),
    ),
)


def _sound_cues(word: str, ipa_body: str) -> list[str]:
    return collect_rule_group_cues(word, ipa_body, _PT_SOUND_GROUPS)


def _stress_cue(word: str, ipa_body: str) -> str | None:
    return orthographic_accent_stress_cue(
        word,
        ipa_body,
        vowel_re=_PT_IPA_VOWEL_RE,
        accented_vowels=PT_ACCENTED_VOWELS,
        penultimate_endings=_PT_PENULTIMATE_ENDINGS,
    )


def _collect_pt_cues(primary: str, ipa_body: str) -> list[str]:
    cues = _sound_cues(primary, ipa_body)
    stress = _stress_cue(primary, ipa_body)
    if stress:
        cues.append(stress)
    return cues


def portuguese_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic Portuguese pronunciation cue."""
    return build_ipa_note(
        text,
        non_script_re=PT_NON_LATIN_RE,
        word_re=PT_WORD_RE,
        to_ipa=portuguese_to_ipa,
        collect_cues=_collect_pt_cues,
        fallback=lambda _w, _ipa: "clear Portuguese vowel",
    )

"""Deterministic concise Italian pronunciation notes for learners."""

from __future__ import annotations

import re

from ._notes_common import (
    RuleGroup,
    build_ipa_note,
    collect_rule_group_cues,
    orthographic_accent_stress_cue,
)
from .it import IT_ACCENTED_VOWELS, IT_NON_LATIN_RE, IT_WORD_RE, italian_to_ipa

_IT_IPA_VOWEL_RE = re.compile(r"[aeiouɛɔ]")

_IT_SOUND_GROUPS: tuple[RuleGroup, ...] = (
    (
        (lambda w, _ipa: "'" in w or "’" in w, "elided proclitic links smoothly"),
    ),
    (
        (lambda _w, ipa: "ʎ" in ipa, "gli pronounced /ʎ/"),
        (lambda _w, ipa: "ɲ" in ipa, "gn pronounced /ɲ/"),
        (lambda _w, ipa: "ʃ" in ipa.replace("tʃ", ""), "sc before e/i pronounced /ʃ/"),
        (lambda _w, ipa: "ttʃ" in ipa or "ddʒ" in ipa, "double affricate held longer"),
        (lambda _w, ipa: "tʃ" in ipa, "soft c (/tʃ/) before e/i"),
        (lambda _w, ipa: "dʒ" in ipa, "soft g (/dʒ/) before e/i"),
        (lambda w, _ipa: "ch" in w or "gh" in w, "silent h keeps c/g hard"),
        (lambda _w, ipa: "ː" in ipa, "double consonant held longer"),
        (lambda _w, ipa: "ts" in ipa, "z pronounced /ts/"),
        (lambda _w, ipa: "j" in ipa or "w" in ipa, "rising diphthong glide"),
    ),
)


def _sound_cues(word: str, ipa_body: str) -> list[str]:
    return collect_rule_group_cues(word, ipa_body, _IT_SOUND_GROUPS)


def _stress_cue(word: str, ipa_body: str) -> str | None:
    return orthographic_accent_stress_cue(
        word,
        ipa_body,
        vowel_re=_IT_IPA_VOWEL_RE,
        accented_vowels=IT_ACCENTED_VOWELS,
    )


def _collect_it_cues(primary: str, ipa_body: str) -> list[str]:
    cues = _sound_cues(primary, ipa_body)
    stress = _stress_cue(primary, ipa_body)
    if stress:
        cues.append(stress)
    return cues


def italian_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic Italian pronunciation cue."""
    return build_ipa_note(
        text,
        non_script_re=IT_NON_LATIN_RE,
        word_re=IT_WORD_RE,
        to_ipa=italian_to_ipa,
        collect_cues=_collect_it_cues,
        fallback=lambda _w, _ipa: "pure Italian vowels",
    )

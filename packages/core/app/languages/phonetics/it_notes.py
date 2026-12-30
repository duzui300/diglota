"""Deterministic concise Italian pronunciation notes for learners."""

from __future__ import annotations

import re

from ._notes_common import (
    RuleGroup,
    build_ipa_note,
    collect_rule_group_cues,
)
from .it import IT_ACCENTED_VOWELS, IT_NON_LATIN_RE, IT_WORD_RE, italian_to_ipa

_IT_IPA_VOWEL_RE = re.compile(r"[aeiouɛɔ]")

_IT_SOUND_GROUPS: tuple[RuleGroup, ...] = (
    (
        (lambda w, _ipa: "'" in w or "’" in w, "it.elided"),
    ),
    (
        (lambda _w, ipa: "ʎ" in ipa, "it.gli"),
        (lambda _w, ipa: "ɲ" in ipa, "it.gn"),
        (lambda _w, ipa: "ʃ" in ipa.replace("tʃ", ""), "it.sc"),
        (lambda _w, ipa: "ttʃ" in ipa or "ddʒ" in ipa, "it.double_affricate"),
        (lambda _w, ipa: "tʃ" in ipa, "it.soft_c"),
        (lambda _w, ipa: "dʒ" in ipa, "it.soft_g"),
        (lambda w, _ipa: "ch" in w or "gh" in w, "it.silent_h"),
        (lambda _w, ipa: "ː" in ipa, "it.double_cons"),
        (lambda _w, ipa: "ts" in ipa, "it.z_ts"),
        (lambda _w, ipa: "j" in ipa or "w" in ipa, "it.diphthong_glide"),
    ),
)


def _sound_cues(word: str, ipa_body: str) -> list[str]:
    return collect_rule_group_cues(word, ipa_body, _IT_SOUND_GROUPS)


def _stress_cue(word: str, ipa_body: str) -> str | None:
    target = ipa_body.split(" ")[-1]
    if len(_IT_IPA_VOWEL_RE.findall(target)) < 2:
        return None
    if any(ch in IT_ACCENTED_VOWELS for ch in word):
        return "stress.accented"
    if "ˈ" in target:
        vowels_from_end = len(_IT_IPA_VOWEL_RE.findall(target.split("ˈ", 1)[1]))
        if vowels_from_end >= 3:
            return "stress.antepenultimate"
        if vowels_from_end == 1:
            return "stress.final"
    return "stress.penultimate"


def _collect_it_cues(primary: str, ipa_body: str) -> list[str]:
    cues = _sound_cues(primary, ipa_body)
    stress = _stress_cue(primary, ipa_body)
    if stress:
        cues.append(stress)
    return cues


def italian_pronunciation_note(text: str | None, *, base_code: str = "en") -> str | None:
    """Return a concise (<= 12 words) deterministic Italian pronunciation cue."""
    return build_ipa_note(
        text,
        non_script_re=IT_NON_LATIN_RE,
        word_re=IT_WORD_RE,
        to_ipa=italian_to_ipa,
        collect_cues=_collect_it_cues,
        fallback=lambda _w, _ipa: "it.pure_vowels",
        base_code=base_code,
    )

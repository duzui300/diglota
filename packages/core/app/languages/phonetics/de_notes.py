"""Deterministic concise German pronunciation notes for learners."""

from __future__ import annotations

from ._notes_common import (
    RuleGroup,
    build_ipa_note,
    collect_rule_group_cues,
    ipa_stress_cue,
)
from .de import (
    DE_INSEPARABLE_PREFIX_IPA,
    DE_INSEPARABLE_PREFIXES,
    DE_NON_LATIN_RE,
    DE_VOWELS,
    DE_WORD_RE,
    count_de_ipa_syllables,
    german_to_ipa,
)


def _has_dehnungs_h(word: str) -> bool:
    n = len(word)
    for i, ch in enumerate(word):
        if ch == "h" and i > 0 and word[i - 1] in DE_VOWELS and (i + 1 >= n or word[i + 1] not in DE_VOWELS):
            return True
    return False


def _sch_sp_st_cue(word: str, _ipa_body: str) -> str:
    if word.startswith(("sp", "st")):
        return "initial sp/st pronounced /ʃ/"
    return "sch pronounced /ʃ/" if "sch" in word else "sp/st pronounced /ʃ/"


def _has_rounded_umlaut(word: str, ipa_body: str) -> bool:
    return any(ch in word for ch in ("ä", "ö", "ü")) and any(ch in ipa_body for ch in ("y", "ʏ", "ø", "œ"))


_DE_SOUND_GROUPS: tuple[RuleGroup, ...] = (
    (
        (lambda _w, ipa: "x" in ipa, "ch pronounced /x/"),
        (lambda _w, ipa: "ç" in ipa, lambda w, _ipa: "final -ig pronounced /ɪç/" if w.endswith("ig") else "soft ch (/ç/)"),
        (lambda w, ipa: "ʃ" in ipa and ("sch" in w or "sp" in w or "st" in w), _sch_sp_st_cue),
        (lambda w, ipa: "ts" in ipa and "z" in w, "z pronounced /ts/"),
        (lambda w, ipa: "ts" in ipa and "tion" in w, lambda _w, ipa: "-tion pronounced /tsjoːn/" if "tsjoːn" in ipa else "-tion pronounced /ts/"),
        (_has_rounded_umlaut, "rounded umlaut vowel"),
        (lambda _w, ipa: "ɔʏ" in ipa, "eu/äu pronounced /ɔʏ/"),
        (lambda w, ipa: "aɪ" in ipa and ("ei" in w or "ai" in w), "ei pronounced /aɪ/"),
        (lambda w, ipa: "w" in w and "v" in ipa, "w pronounced /v/"),
        (lambda w, ipa: "v" in w and "f" in ipa, "v pronounced /f/"),
        (lambda w, _ipa: "ß" in w, "ß pronounced /s/"),
        (lambda w, _ipa: _has_dehnungs_h(w), "silent h lengthens vowel"),
    ),
    (
        (lambda w, ipa: len(w) >= 2 and w[-1] in ("b", "d", "g") and ipa[-1:] in ("p", "t", "k"), "final consonant devoiced"),
        (lambda w, ipa: w.endswith("er") and ipa.endswith("ɐ"), "final -er vocalized /ɐ/"),
    ),
)


def _sound_cues(word: str, ipa_body: str) -> list[str]:
    return collect_rule_group_cues(word, ipa_body, _DE_SOUND_GROUPS)


def _stress_cue(word: str, ipa_body: str) -> str | None:
    def _inseparable_prefix_cue(last_ipa: str) -> str | None:
        for pref in DE_INSEPARABLE_PREFIXES:
            if word.startswith(pref) and last_ipa.startswith(DE_INSEPARABLE_PREFIX_IPA[pref] + "ˈ"):
                return "unstressed prefix; root stress"
        return None

    return ipa_stress_cue(
        ipa_body,
        syllable_counter=count_de_ipa_syllables,
        extra_non_initial_cue=_inseparable_prefix_cue,
    )


def _collect_de_cues(primary: str, ipa_body: str) -> list[str]:
    cues = _sound_cues(primary, ipa_body)
    stress = _stress_cue(primary, ipa_body)
    if stress:
        cues.append(stress)
    return cues


def german_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic German pronunciation cue."""
    return build_ipa_note(
        text,
        non_script_re=DE_NON_LATIN_RE,
        word_re=DE_WORD_RE,
        to_ipa=german_to_ipa,
        collect_cues=_collect_de_cues,
        fallback=lambda _w, ipa: "long tense vowel" if "ː" in ipa else "short single syllable",
    )

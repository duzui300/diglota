"""Deterministic concise Spanish pronunciation notes for learners."""

from __future__ import annotations

import re

from ._notes_common import (
    RuleGroup,
    build_ipa_note,
    collect_rule_group_cues,
    orthographic_accent_stress_cue,
)
from .es import ES_ACCENTED_VOWELS, ES_NON_LATIN_RE, ES_WORD_RE, spanish_to_ipa

_ES_IPA_VOWEL_RE = re.compile(r"[aeiou]")
_ES_PENULTIMATE_ENDINGS = ("a", "e", "i", "o", "u", "n", "s")


def _has_silent_es_h(word: str) -> bool:
    return any(ch == "h" and (i == 0 or word[i - 1] != "c") for i, ch in enumerate(word))


def _has_silent_u_digraph(word: str) -> bool:
    return "qu" in word or ("gu" in word and any(seq in word for seq in ("gue", "gui", "gué", "guí")))


_ES_SOUND_GROUPS: tuple[RuleGroup, ...] = (
    (
        (lambda w, _ipa: _has_silent_es_h(w), "es.silent_h"),
    ),
    (
        (lambda _w, ipa: "ɲ" in ipa, "es.ny"),
        (lambda _w, ipa: "r" in ipa, "es.rolled_r"),
        (lambda _w, ipa: "x" in ipa, "es.j_g_x"),
        (lambda _w, ipa: "ʝ" in ipa, "es.ll_y"),
        (lambda w, _ipa: _has_silent_u_digraph(w), "es.silent_u"),
        (lambda w, _ipa: "ü" in w, "es.diaeresis_u"),
        (lambda _w, ipa: "tʃ" in ipa, "es.ch"),
        (lambda w, ipa: "v" in w and "b" in ipa, "es.v_b"),
    ),
)


def _sound_cues(word: str, ipa_body: str) -> list[str]:
    return collect_rule_group_cues(word, ipa_body, _ES_SOUND_GROUPS)


def _stress_cue(word: str, ipa_body: str) -> str | None:
    return orthographic_accent_stress_cue(
        word,
        ipa_body,
        vowel_re=_ES_IPA_VOWEL_RE,
        accented_vowels=ES_ACCENTED_VOWELS,
        penultimate_endings=_ES_PENULTIMATE_ENDINGS,
    )


def _collect_es_cues(primary: str, ipa_body: str) -> list[str]:
    cues = _sound_cues(primary, ipa_body)
    stress = _stress_cue(primary, ipa_body)
    if stress:
        cues.append(stress)
    return cues


def spanish_pronunciation_note(text: str | None, *, base_code: str = "en") -> str | None:
    """Return a concise (<= 12 words) deterministic Spanish pronunciation cue."""
    return build_ipa_note(
        text,
        non_script_re=ES_NON_LATIN_RE,
        word_re=ES_WORD_RE,
        to_ipa=spanish_to_ipa,
        collect_cues=_collect_es_cues,
        fallback=lambda _w, ipa: "es.diphthong_glide" if ("j" in ipa or "w" in ipa) else "es.pure_vowel",
        base_code=base_code,
    )

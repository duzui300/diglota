"""Deterministic concise French pronunciation notes for learners."""

from __future__ import annotations

import re

from ._notes_common import RuleGroup, build_ipa_note, match_first_cue
from .fr import (
    FR_NON_LATIN_RE,
    FR_SILENT_FINAL,
    FR_SILENT_PT_STEMS,
    FR_WORD_RE,
    french_to_ipa,
)

_NASAL_RE = re.compile(r"[ɑɛɔœ]\u0303")
_IPA_VOWEL_RE = re.compile(r"[aeiouyɛɔœøɑə]")


def _is_silent_final_consonant(word: str, ipa_body: str) -> bool:
    if len(word) <= 1 or word[-1] not in FR_SILENT_FINAL:
        return False
    last = word[-1]
    if last in ("s", "x"):
        return not ipa_body.endswith(("s", "z"))
    return last in ("t", "d", "p", "g", "z") and not ipa_body.endswith(last)


def _has_silent_fr_h(word: str, _ipa_body: str) -> bool:
    return word.startswith("h") or any(ch == "h" and (i == 0 or word[i - 1] not in "cpt") for i, ch in enumerate(word))


_SILENT_RULES: RuleGroup = (
    (lambda w, _ipa: any(stem in w for stem in FR_SILENT_PT_STEMS), "silent p"),
    (lambda w, _ipa: w.endswith(("temps", "corps", "champs")), "silent final -ps"),
    (lambda w, _ipa: "doigt" in w or "longtemps" in w, "silent g"),
    (lambda w, ipa: w.endswith("aient") and ipa.endswith("ɛ"), "silent -ent in -aient"),
    (lambda w, ipa: w.endswith("ent") and len(w) > 4 and not ipa.endswith(("ɑ̃", "ɛ̃", "t")), "silent -ent ending"),
    (lambda w, ipa: w.endswith(("er", "ers")) and ipa.endswith("e"), "silent final r"),
    (lambda w, ipa: w.endswith(("et", "ets")) and ipa.endswith("ɛ"), "silent final t"),
    (_is_silent_final_consonant, lambda w, _ipa: f"silent final {w[-1]}"),
    (_has_silent_fr_h, "silent h"),
    (lambda w, ipa: w.endswith(("e", "es")) and len(w) > 2 and not ipa.endswith(("ə", "e", "ɛ")), "silent final -e"),
)

_FALLBACK_SOUND_RULES: RuleGroup = (
    (lambda _w, ipa: "ɲ" in ipa, "gn pronounced /ɲ/"),
    (lambda _w, ipa: "y" in ipa, "rounded u (/y/)"),
    (lambda _w, ipa: "ʁ" in ipa, "uvular r"),
)

_MONOSYLLABLE_RULES: RuleGroup = (
    (lambda w, ipa: "eau" in w and "o" in ipa, "eau pronounced /o/"),
    (lambda w, _ipa: w == "fils", "silent l; pronounced final s"),
    (lambda w, ipa: w.endswith("s") and ipa.endswith("s"), "pronounced final s"),
    (lambda w, ipa: "oi" in w and "wa" in ipa, "oi pronounced /wa/"),
    (lambda w, ipa: "ou" in w and "u" in ipa, "ou pronounced /u/"),
    (lambda w, ipa: "au" in w and "o" in ipa, "au pronounced /o/"),
    (lambda w, ipa: "ch" in w and "ʃ" in ipa, "ch pronounced /ʃ/"),
    (lambda _w, ipa: "œ" in ipa or "ø" in ipa, "rounded front vowel"),
    (lambda _w, ipa: "ʒ" in ipa, "soft /ʒ/ consonant"),
)


def _silent_letter_cue(word: str, ipa_body: str) -> str | None:
    return match_first_cue(word, ipa_body, _SILENT_RULES)


def _monosyllable_cue(word: str, ipa_body: str) -> str:
    return match_first_cue(word, ipa_body, _MONOSYLLABLE_RULES) or "clear single syllable"


def _nasal_cue(ipa_body: str) -> str | None:
    count = len(_NASAL_RE.findall(ipa_body))
    if count == 1:
        return "nasal vowel"
    return "nasal vowels" if count > 1 else None


def _collect_fr_cues(primary: str, ipa_body: str) -> list[str]:
    cues = [cue for cue in (_silent_letter_cue(primary, ipa_body), _nasal_cue(ipa_body)) if cue]
    if not cues:
        fallback_sound = match_first_cue(primary, ipa_body, _FALLBACK_SOUND_RULES)
        if fallback_sound:
            cues.append(fallback_sound)
    if len(_IPA_VOWEL_RE.findall(ipa_body)) >= 2:
        cues.append("final-syllable stress")
    elif not cues:
        cues.append(_monosyllable_cue(primary, ipa_body))
    return cues


def french_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic French pronunciation cue."""
    return build_ipa_note(
        text,
        non_script_re=FR_NON_LATIN_RE,
        word_re=FR_WORD_RE,
        to_ipa=french_to_ipa,
        collect_cues=_collect_fr_cues,
    )

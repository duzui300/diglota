"""Deterministic concise French pronunciation notes for learners."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

from .fr import (
    _FR_NON_LATIN_RE,
    _FR_SILENT_FINAL,
    _FR_SILENT_PT_STEMS,
    _FR_WORD_RE,
    french_to_ipa,
)

_NASAL_RE = re.compile(r"[ɑɛɔœ]\u0303")
_IPA_VOWEL_RE = re.compile(r"[aeiouyɛɔœøɑə]")


def _cue_silent_stem_cluster(word: str, _ipa_body: str) -> str | None:
    if any(stem in word for stem in _FR_SILENT_PT_STEMS):
        return "silent p"
    if word.endswith(("temps", "corps", "champs")):
        return "silent final -ps"
    if "doigt" in word or "longtemps" in word:
        return "silent g"
    return None


def _cue_silent_ent(word: str, ipa_body: str) -> str | None:
    if word.endswith("aient") and ipa_body.endswith("ɛ"):
        return "silent -ent in -aient"
    if word.endswith("ent") and len(word) > 4 and not ipa_body.endswith(("ɑ̃", "ɛ̃", "t")):
        return "silent -ent ending"
    return None


def _cue_silent_er_et(word: str, ipa_body: str) -> str | None:
    if word.endswith(("er", "ers")) and ipa_body.endswith("e"):
        return "silent final r"
    if word.endswith(("et", "ets")) and ipa_body.endswith("ɛ"):
        return "silent final t"
    return None


def _cue_silent_final_consonant(word: str, ipa_body: str) -> str | None:
    if len(word) <= 1 or word[-1] not in _FR_SILENT_FINAL:
        return None
    last = word[-1]
    if (last in ("s", "x") and not ipa_body.endswith(("s", "z"))) or (
        last in ("t", "d", "p", "g", "z") and not ipa_body.endswith(last)
    ):
        return f"silent final {last}"
    return None


def _cue_silent_h(word: str, _ipa_body: str) -> str | None:
    if word.startswith("h") or any(
        word[i] == "h" and (i == 0 or word[i - 1] not in "cpt") for i in range(len(word))
    ):
        return "silent h"
    return None


def _cue_silent_final_e(word: str, ipa_body: str) -> str | None:
    if word.endswith(("e", "es")) and len(word) > 2 and not ipa_body.endswith(("ə", "e", "ɛ")):
        return "silent final -e"
    return None


_SILENT_CUE_MATCHERS: tuple[Callable[[str, str], str | None], ...] = (
    _cue_silent_stem_cluster,
    _cue_silent_ent,
    _cue_silent_er_et,
    _cue_silent_final_consonant,
    _cue_silent_h,
    _cue_silent_final_e,
)


def _silent_letter_cue(word: str, ipa_body: str) -> str | None:
    for matcher in _SILENT_CUE_MATCHERS:
        cue = matcher(word, ipa_body)
        if cue is not None:
            return cue
    return None


def _monosyllable_cue(word: str, ipa_body: str) -> str:
    if "eau" in word and "o" in ipa_body:
        return "eau pronounced /o/"
    if word == "fils":
        return "silent l; pronounced final s"
    if word.endswith("s") and ipa_body.endswith("s"):
        return "pronounced final s"
    if "oi" in word and "wa" in ipa_body:
        return "oi pronounced /wa/"
    if "ou" in word and "u" in ipa_body:
        return "ou pronounced /u/"
    if "au" in word and "o" in ipa_body:
        return "au pronounced /o/"
    if "ch" in word and "ʃ" in ipa_body:
        return "ch pronounced /ʃ/"
    if "œ" in ipa_body or "ø" in ipa_body:
        return "rounded front vowel"
    if "ʒ" in ipa_body:
        return "soft /ʒ/ consonant"
    return "clear single syllable"


def french_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic French pronunciation cue."""
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _FR_NON_LATIN_RE.search(normalized):
        return None
    ipa = french_to_ipa(normalized)
    if not ipa:
        return None
    ipa_body = ipa.strip("/")
    words = _FR_WORD_RE.findall(normalized.lower())
    if not words:
        return None

    cues: list[str] = []
    primary = words[-1]
    silent = _silent_letter_cue(primary, ipa_body)
    if silent:
        cues.append(silent)

    nasals = _NASAL_RE.findall(ipa_body)
    if len(nasals) == 1:
        cues.append("nasal vowel")
    elif len(nasals) > 1:
        cues.append("nasal vowels")

    if not cues:
        if "ɲ" in ipa_body:
            cues.append("gn pronounced /ɲ/")
        elif "y" in ipa_body:
            cues.append("rounded u (/y/)")
        elif "ʁ" in ipa_body:
            cues.append("uvular r")

    syllables = len(_IPA_VOWEL_RE.findall(ipa_body))
    if syllables >= 2:
        cues.append("final-syllable stress")
    elif not cues:
        cues.append(_monosyllable_cue(primary, ipa_body))

    note = "; ".join(cues)
    if not note:
        return None
    note = note[0].upper() + note[1:]
    # Enforce <= 12 words strictly
    parts = note.split()
    if len(parts) > 12:
        note = " ".join(parts[:12]).rstrip(";,")
    return note

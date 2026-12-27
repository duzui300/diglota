"""Deterministic concise Spanish pronunciation notes for learners."""

from __future__ import annotations

import re
import unicodedata

from .es import _ACCENTED_VOWELS, _ES_WORD_RE, _NON_LATIN_LETTER_RE, spanish_to_ipa

_ES_IPA_VOWEL_RE = re.compile(r"[aeiou]")


def _sound_cues(word: str, ipa_body: str) -> list[str]:
    cues: list[str] = []
    if any(word[i] == "h" and (i == 0 or word[i - 1] != "c") for i in range(len(word))):
        cues.append("silent h")
    if "ɲ" in ipa_body:
        cues.append("ñ pronounced /ɲ/")
    elif "r" in ipa_body:
        cues.append("rolled r (/r/)")
    elif "x" in ipa_body:
        cues.append("j/soft g pronounced /x/")
    elif "ʝ" in ipa_body:
        cues.append("ll/y pronounced /ʝ/")
    elif "qu" in word or ("gu" in word and any(seq in word for seq in ("gue", "gui", "gué", "guí"))):
        cues.append("silent u in qu/gu")
    elif "ü" in word:
        cues.append("pronounced u in gü")
    elif "tʃ" in ipa_body:
        cues.append("ch pronounced /tʃ/")
    elif "v" in word and "b" in ipa_body:
        cues.append("v pronounced like /b/")
    return cues


def _stress_cue(word: str, ipa_body: str) -> str | None:
    syllables = len(_ES_IPA_VOWEL_RE.findall(ipa_body.split(" ")[-1]))
    if syllables < 2:
        return None
    if any(ch in _ACCENTED_VOWELS for ch in word):
        return "stress on accented syllable"
    if word[-1] in "aeiouns":
        return "penultimate-syllable stress"
    return "final-syllable stress"


def spanish_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic Spanish pronunciation cue."""
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _NON_LATIN_LETTER_RE.search(normalized):
        return None
    ipa = spanish_to_ipa(normalized)
    if not ipa:
        return None
    ipa_body = ipa.strip("/")
    words = _ES_WORD_RE.findall(normalized.lower())
    if not words:
        return None

    primary = words[-1]
    cues = _sound_cues(primary, ipa_body)
    stress = _stress_cue(primary, ipa_body)
    if stress:
        cues.append(stress)

    if not cues:
        if "j" in ipa_body or "w" in ipa_body:
            cues.append("diphthong glide")
        else:
            cues.append("pure Spanish vowel")

    note = "; ".join(cues)
    note = note[0].upper() + note[1:]
    parts = note.split()
    if len(parts) > 12:
        note = " ".join(parts[:12]).rstrip(";,")
    return note

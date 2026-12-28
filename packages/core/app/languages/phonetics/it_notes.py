"""Deterministic concise Italian pronunciation notes for learners."""

from __future__ import annotations

import re
import unicodedata

from .it import _ACCENTED, _IT_WORD_RE, _NON_IT_RE, italian_to_ipa

_IT_IPA_VOWEL_RE = re.compile(r"[aeiouɛɔ]")


def _sound_cues(word: str, ipa_body: str) -> list[str]:
    cues: list[str] = []
    if "'" in word or "’" in word:
        cues.append("elided proclitic links smoothly")
    if "ʎ" in ipa_body:
        cues.append("gli pronounced /ʎ/")
    elif "ɲ" in ipa_body:
        cues.append("gn pronounced /ɲ/")
    elif "ʃ" in ipa_body:
        cues.append("sc before e/i pronounced /ʃ/")
    elif "ttʃ" in ipa_body or "ddʒ" in ipa_body:
        cues.append("double affricate held longer")
    elif "tʃ" in ipa_body:
        cues.append("soft c (/tʃ/) before e/i")
    elif "dʒ" in ipa_body:
        cues.append("soft g (/dʒ/) before e/i")
    elif "ch" in word or "gh" in word:
        cues.append("silent h keeps c/g hard")
    elif "ː" in ipa_body:
        cues.append("double consonant held longer")
    elif "ts" in ipa_body:
        cues.append("z pronounced /ts/")
    elif "j" in ipa_body or "w" in ipa_body:
        cues.append("rising diphthong glide")
    return cues


def _stress_cue(word: str, ipa_body: str) -> str | None:
    syllables = len(_IT_IPA_VOWEL_RE.findall(ipa_body.split(" ")[-1]))
    if syllables < 2:
        return None
    if any(ch in _ACCENTED for ch in word):
        return "stress on accented syllable"
    return "penultimate-syllable stress"


def italian_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic Italian pronunciation cue."""
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _NON_IT_RE.search(normalized):
        return None
    ipa = italian_to_ipa(normalized)
    if not ipa:
        return None
    ipa_body = ipa.strip("/")
    words = _IT_WORD_RE.findall(normalized.lower())
    if not words:
        return None

    primary = words[-1]
    cues = _sound_cues(primary, ipa_body)
    stress = _stress_cue(primary, ipa_body)
    if stress:
        cues.append(stress)

    if not cues:
        cues.append("pure Italian vowels")

    note = "; ".join(cues)
    note = note[0].upper() + note[1:]
    parts = note.split()
    if len(parts) > 12:
        note = " ".join(parts[:12]).rstrip(";,")
    return note

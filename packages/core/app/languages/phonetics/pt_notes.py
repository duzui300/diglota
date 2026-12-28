"""Deterministic concise Portuguese pronunciation notes for learners."""

from __future__ import annotations

import re
import unicodedata

from .pt import _ACCENTED, _NON_PT_RE, _PT_WORD_RE, _portuguese_to_raw_ipa

_PT_IPA_VOWEL_RE = re.compile(r"[aeiouɛɔɐẽĩõũ]")


def _sound_cues(word: str, ipa_body: str) -> list[str]:
    cues: list[str] = []
    if "ɐ̃w" in ipa_body:
        cues.append("ão is a nasal diphthong")
    elif "õj" in ipa_body or "ɐ̃j" in ipa_body:
        cues.append("nasal diphthong ending")
    elif any(ch in ipa_body for ch in ("\u0303", "ẽ", "ĩ", "õ", "ũ")):
        cues.append("nasalized vowel")

    if "ʎ" in ipa_body:
        cues.append("lh pronounced /ʎ/")
    elif "ɲ" in ipa_body:
        cues.append("nh pronounced /ɲ/")
    elif "ʃ" in ipa_body and "ch" in word:
        cues.append("ch pronounced /ʃ/")
    elif "ʃ" in ipa_body and "x" in word:
        cues.append("x pronounced /ʃ/")
    elif "ʁ" in ipa_body:
        cues.append("strong r pronounced /ʁ/")
    elif "ç" in word:
        cues.append("ç pronounced /s/")
    elif "ʒ" in ipa_body:
        cues.append("soft g/j pronounced /ʒ/")
    elif word.startswith("h"):
        cues.append("silent initial h")
    return cues


def _stress_cue(word: str, ipa_body: str) -> str | None:
    syllables = len(_PT_IPA_VOWEL_RE.findall(ipa_body.split(" ")[-1]))
    if syllables < 2:
        return None
    if any(ch in _ACCENTED for ch in word):
        return "stress on accented syllable"
    if word.endswith(("a", "e", "o", "as", "es", "os", "am", "em", "ens")):
        return "penultimate-syllable stress"
    return "final-syllable stress"


def portuguese_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic Portuguese pronunciation cue."""
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _NON_PT_RE.search(normalized):
        return None
    ipa = _portuguese_to_raw_ipa(normalized)
    if not ipa:
        return None
    ipa_body = ipa.strip("/")
    words = _PT_WORD_RE.findall(normalized.lower())
    if not words:
        return None

    primary = words[-1]
    cues = _sound_cues(primary, ipa_body)
    stress = _stress_cue(primary, ipa_body)
    if stress:
        cues.append(stress)

    if not cues:
        cues.append("clear Portuguese vowel")

    note = "; ".join(cues)
    note = note[0].upper() + note[1:]
    parts = note.split()
    if len(parts) > 12:
        note = " ".join(parts[:12]).rstrip(";,")
    return note

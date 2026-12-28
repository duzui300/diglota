"""Deterministic concise German pronunciation notes for learners."""

from __future__ import annotations

import unicodedata

from .de import (
    _DE_INSEPARABLE_PREFIX_IPA,
    _DE_INSEPARABLE_PREFIXES,
    _DE_NON_LATIN_RE,
    _DE_VOWELS,
    _DE_WORD_RE,
    _count_ipa_syllables,
    german_to_ipa,
)


def _sound_cues(word: str, ipa_body: str) -> list[str]:
    cues: list[str] = []
    if "x" in ipa_body:
        cues.append("ch pronounced /x/")
    elif "ç" in ipa_body:
        cues.append("final -ig pronounced /ɪç/" if word.endswith("ig") else "soft ch (/ç/)")
    elif "ʃ" in ipa_body and ("sch" in word or "sp" in word or "st" in word):
        if word.startswith(("sp", "st")):
            cues.append("initial sp/st pronounced /ʃ/")
        elif "sch" in word:
            cues.append("sch pronounced /ʃ/")
        else:
            cues.append("sp/st pronounced /ʃ/")
    elif "ts" in ipa_body and "z" in word:
        cues.append("z pronounced /ts/")
    elif "ts" in ipa_body and "tion" in word:
        cues.append("-tion pronounced /tsjoːn/" if "tsjoːn" in ipa_body else "-tion pronounced /ts/")
    elif any(ch in word for ch in ("ä", "ö", "ü")) and any(ch in ipa_body for ch in ("y", "ʏ", "ø", "œ")):
        cues.append("rounded umlaut vowel")
    elif "ɔʏ" in ipa_body:
        cues.append("eu/äu pronounced /ɔʏ/")
    elif "aɪ" in ipa_body and ("ei" in word or "ai" in word):
        cues.append("ei pronounced /aɪ/")
    elif "w" in word and "v" in ipa_body:
        cues.append("w pronounced /v/")
    elif "v" in word and "f" in ipa_body:
        cues.append("v pronounced /f/")
    elif "ß" in word:
        cues.append("ß pronounced /s/")
    elif any(
        word[i] == "h" and i > 0 and word[i - 1] in _DE_VOWELS
        and (i + 1 >= len(word) or word[i + 1] not in _DE_VOWELS)
        for i in range(len(word))
    ):
        cues.append("silent h lengthens vowel")

    if len(word) >= 2 and word[-1] in ("b", "d", "g") and ipa_body[-1:] in ("p", "t", "k"):
        cues.append("final consonant devoiced")
    elif word.endswith("er") and ipa_body.endswith("ɐ") and len(cues) < 2:
        cues.append("final -er vocalized /ɐ/")
    return cues


def _stress_cue(word: str, ipa_body: str) -> str | None:
    last_ipa = ipa_body.split(" ")[-1]
    if _count_ipa_syllables(last_ipa) < 2 or "ˈ" not in last_ipa:
        return None
    if last_ipa.startswith("ˈ"):
        return "first-syllable stress"
    if any(
        word.startswith(pref) and last_ipa.startswith(_DE_INSEPARABLE_PREFIX_IPA[pref] + "ˈ")
        for pref in _DE_INSEPARABLE_PREFIXES
    ):
        return "unstressed prefix; root stress"
    return "stress on marked syllable"


def german_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic German pronunciation cue."""
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _DE_NON_LATIN_RE.search(normalized):
        return None
    ipa = german_to_ipa(normalized)
    if not ipa:
        return None
    ipa_body = ipa.strip("/")
    words = _DE_WORD_RE.findall(normalized.lower())
    if not words:
        return None

    primary = words[-1]
    cues = _sound_cues(primary, ipa_body)
    stress = _stress_cue(primary, ipa_body)
    if stress:
        cues.append(stress)

    if not cues:
        if "ː" in ipa_body:
            cues.append("long tense vowel")
        else:
            cues.append("short single syllable")

    note = "; ".join(cues)
    note = note[0].upper() + note[1:]
    parts = note.split()
    if len(parts) > 12:
        note = " ".join(parts[:12]).rstrip(";,")
    return note

"""Deterministic concise Russian pronunciation notes for learners."""

from __future__ import annotations

import re
import unicodedata

from .ru import _NON_RU_RE, _RU_OGO_KEEP_G, _RU_WORD_RE, russian_to_ipa

_RU_IPA_VOWEL_RE = re.compile(r"[aeoiuɨɪɐə]")


def _sound_cues(word: str, ipa_body: str) -> list[str]:
    cues: list[str] = []
    if word in ("что", "чтобы", "чтоб", "ничто"):
        cues.append("ч pronounced /ʂ/ here")
    elif (word in ("его", "сегодня") or (len(word) >= 4 and word.endswith(("ого", "его")) and word not in _RU_OGO_KEEP_G)) and "v" in ipa_body:
        cues.append("г pronounced /v/ in ending")
    elif "ъ" in word:
        cues.append("hard sign separates glide /j/")
    elif "ɕː" in ipa_body:
        cues.append("щ is a long soft /ɕː/")
    elif "ь" in word:
        cues.append("soft sign palatalizes consonant")
    elif "ɨ" in ipa_body:
        cues.append("ы pronounced back /ɨ/")
    elif "ʲ" in ipa_body:
        cues.append("palatalized soft consonant")

    if "о" in word and ("ɐ" in ipa_body or "ə" in ipa_body):
        cues.append("unstressed о reduces to /ɐ/ or /ə/")
    elif len(word) >= 2 and word[-1] in "бвгджз" and ipa_body[-1:] in "pfktʂs":
        cues.append("final voiced consonant devoices")
    return cues


def _stress_cue(word: str, ipa_body: str) -> str | None:
    last_ipa = ipa_body.split(" ")[-1]
    if "ё" in word:
        return "ё is always stressed"
    syllables = len(_RU_IPA_VOWEL_RE.findall(last_ipa))
    if syllables < 2 or "ˈ" not in last_ipa:
        return None
    if last_ipa.startswith("ˈ"):
        return "first-syllable stress"
    return "stress on marked syllable"


def russian_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic Russian pronunciation cue."""
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _NON_RU_RE.search(normalized):
        return None
    ipa = russian_to_ipa(normalized)
    if not ipa:
        return None
    ipa_body = ipa.strip("/")
    words = _RU_WORD_RE.findall(normalized.lower())
    if not words:
        return None

    primary = words[-1]
    cues = _sound_cues(primary, ipa_body)
    stress = _stress_cue(primary, ipa_body)
    if stress:
        cues.append(stress)

    if not cues:
        cues.append("clear Russian syllable")

    note = "; ".join(cues)
    note = note[0].upper() + note[1:]
    parts = note.split()
    if len(parts) > 12:
        note = " ".join(parts[:12]).rstrip(";,")
    return note

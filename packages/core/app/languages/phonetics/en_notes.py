"""Deterministic concise English pronunciation notes for learners."""

from __future__ import annotations

import re
import unicodedata

from .en import _EN_NON_LATIN_RE, _EN_WORD_RE, english_to_ipa

_EN_IPA_VOWEL_RE = re.compile(r"(?:aɪ|aʊ|ɔɪ|eɪ|oʊ|[iɪeɛæɑɔuʊʌəɝɚ])")
_EN_DIPHTHONG_RE = re.compile(r"(?:aɪ|aʊ|ɔɪ|eɪ|oʊ)")
_SILENT_L_WORDS = frozenset({
    "walk", "walks", "walked", "walking", "talk", "talks", "talked", "talking",
    "half", "calf", "calm", "palm", "psalm", "balm", "chalk", "stalk", "folk",
    "folks", "yolk", "could", "would", "should", "salmon", "almond",
})


def _silent_letter_cue(word: str, ipa_body: str) -> str | None:
    if word.startswith("kn") and ipa_body.lstrip("ˈˌ").startswith("n"):
        return "silent initial k"
    if word.startswith("wr") and ipa_body.lstrip("ˈˌ").startswith("ɹ"):
        return "silent initial w"
    if word.startswith("gn") and ipa_body.lstrip("ˈˌ").startswith("n"):
        return "silent initial g"
    if word.startswith("ps") and ipa_body.lstrip("ˈˌ").startswith("s"):
        return "silent initial p"
    if word.endswith("mb") and ipa_body.endswith("m"):
        return "silent final b"
    if "bt" in word and "b" not in ipa_body:
        return "silent b"
    if word.endswith("mn") and ipa_body.endswith("m"):
        return "silent final n"
    if "gh" in word and "ɡ" not in ipa_body:
        return "gh pronounced /f/" if "f" in ipa_body else "silent gh"
    if ("stl" in word or "sten" in word) and "t" not in ipa_body:
        return "silent t"
    if "pt" in word and "p" not in ipa_body:
        return "silent p"
    if word in _SILENT_L_WORDS and "l" not in ipa_body:
        return "silent l"
    if word.startswith("isl") and "s" not in ipa_body:
        return "silent s"
    if word.startswith("gh") and ipa_body.lstrip("ˈˌ").startswith("ɡ"):
        return "silent h after g"
    if word.startswith("h") and not ipa_body.lstrip("ˈˌ").startswith("h"):
        return "silent initial h"
    return None


def _sound_cue(word: str, ipa_body: str) -> str | None:
    if "θ" in ipa_body:
        return "voiceless th (/θ/)"
    if "ð" in ipa_body:
        return "voiced th (/ð/)"
    ipa_no_affricates = ipa_body.replace("dʒ", "").replace("tʃ", "")
    if "ʒ" in ipa_no_affricates:
        return "soft /ʒ/ sound"
    if "ʃ" in ipa_no_affricates and "sh" not in word:
        return "sh sound (/ʃ/)"
    if "tʃ" in ipa_body:
        return "ch sound (/tʃ/)"
    if "dʒ" in ipa_body:
        return "j sound (/dʒ/)"
    if "ŋ" in ipa_body:
        return "ng pronounced /ŋ/"
    if "ɝ" in ipa_body or "ɚ" in ipa_body:
        return "r-colored vowel"
    if _EN_DIPHTHONG_RE.search(ipa_body):
        return "diphthong vowel"
    return None


def _stress_cue(ipa_body: str) -> str | None:
    first_word = ipa_body.split(" ")[0]
    syllables = len(_EN_IPA_VOWEL_RE.findall(first_word))
    if syllables < 2 or "ˈ" not in first_word:
        return None
    if first_word.startswith("ˈ"):
        return "first-syllable stress"
    return "stress on marked syllable"


def english_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic English pronunciation cue."""
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _EN_NON_LATIN_RE.search(normalized):
        return None
    ipa = english_to_ipa(normalized)
    if not ipa:
        return None
    ipa_body = ipa.strip("/")
    words = _EN_WORD_RE.findall(normalized.lower())
    if not words:
        return None

    cues: list[str] = []
    primary = words[-1]
    silent = _silent_letter_cue(primary, ipa_body)
    if silent:
        cues.append(silent)

    sound = _sound_cue(primary, ipa_body)
    if sound:
        cues.append(sound)

    stress = _stress_cue(ipa_body)
    if stress:
        cues.append(stress)

    if not cues:
        if any(v in ipa_body for v in ("i", "u", "ɑ", "ɔ")):
            cues.append("tense vowel")
        else:
            cues.append("short vowel")

    note = "; ".join(cues)
    note = note[0].upper() + note[1:]
    parts = note.split()
    if len(parts) > 12:
        note = " ".join(parts[:12]).rstrip(";,")
    return note

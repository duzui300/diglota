"""Offline General American IPA transcription for English backed by CMUdict."""

from __future__ import annotations

import re
import unicodedata

from .en_data import load_en_ipa_table
from .ipa import normalize_ipa

_EN_WORD_RE = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?'?")
_EN_NON_LATIN_RE = re.compile(r"[^\x00-\x7f'’“”\"—–…·-]")

_SIBILANT_FINALS = ("tʃ", "dʒ", "s", "z", "ʃ", "ʒ")
_VOICELESS_OBSTRUENTS = ("p", "t", "k", "f", "θ")
_VOICELESS_ED = ("p", "k", "f", "θ", "s", "ʃ", "tʃ")
_DOUBLED_CONSONANTS = frozenset("bdfglmnprstz")


def _append_s_allomorph(base_ipa: str) -> str:
    if base_ipa.endswith(_SIBILANT_FINALS):
        return base_ipa + "ɪz"
    if base_ipa.endswith(_VOICELESS_OBSTRUENTS):
        return base_ipa + "s"
    return base_ipa + "z"


def _append_ed_allomorph(base_ipa: str) -> str:
    if base_ipa.endswith(("t", "d")):
        return base_ipa + "ɪd"
    if base_ipa.endswith(_VOICELESS_ED):
        return base_ipa + "t"
    return base_ipa + "d"


def _lookup_s_inflection(word: str, table: dict[str, str]) -> str | None:
    if len(word) <= 3 or not word.endswith("s") or word.endswith("ss"):
        return None
    if word.endswith("ies") and len(word) > 4:
        base = table.get(word[:-3] + "y")
        if base:
            return base + "z"
    if word.endswith("es") and len(word) > 3:
        base = table.get(word[:-2])
        if base:
            return _append_s_allomorph(base)
    base = table.get(word[:-1])
    if base:
        return _append_s_allomorph(base)
    return None


def _lookup_ed_inflection(word: str, table: dict[str, str]) -> str | None:
    if len(word) <= 4 or not word.endswith("ed"):
        return None
    if word.endswith("ied") and len(word) > 4:
        base = table.get(word[:-3] + "y")
        if base:
            return base + "d"
    candidates = [word[:-2], word[:-1]]
    stem = word[:-2]
    if len(stem) >= 3 and stem[-1] == stem[-2] and stem[-1] in _DOUBLED_CONSONANTS:
        candidates.append(stem[:-1])
    for cand in candidates:
        base = table.get(cand)
        if base:
            return _append_ed_allomorph(base)
    return None


def _lookup_ing_inflection(word: str, table: dict[str, str]) -> str | None:
    if len(word) <= 5 or not word.endswith("ing"):
        return None
    stem = word[:-3]
    candidates = [stem, stem + "e"]
    if len(stem) >= 3 and stem[-1] == stem[-2] and stem[-1] in _DOUBLED_CONSONANTS:
        candidates.append(stem[:-1])
    if stem.endswith("y"):
        candidates.append(stem[:-1] + "ie")
    for cand in candidates:
        base = table.get(cand)
        if base:
            return base + "ɪŋ"
    return None


def _lookup_derivational(word: str, table: dict[str, str]) -> str | None:
    if word.endswith("ly") and len(word) > 4:
        stem = word[:-2]
        for cand in (stem, stem[:-1] + "y" if stem.endswith("i") else ""):
            if cand and (base := table.get(cand)):
                return base + "li"
    if word.endswith("ness") and len(word) > 6:
        stem = word[:-4]
        for cand in (stem, stem[:-1] + "y" if stem.endswith("i") else ""):
            if cand and (base := table.get(cand)):
                return base + "nəs"
    if word.endswith("er") and len(word) > 4:
        stem = word[:-2]
        cands = [stem, stem + "e"]
        if len(stem) >= 3 and stem[-1] == stem[-2] and stem[-1] in _DOUBLED_CONSONANTS:
            cands.append(stem[:-1])
        if stem.endswith("i"):
            cands.append(stem[:-1] + "y")
        for cand in cands:
            if base := table.get(cand):
                return base + "ɚ"
    if word.endswith("est") and len(word) > 5:
        stem = word[:-3]
        cands = [stem, stem + "e"]
        if len(stem) >= 3 and stem[-1] == stem[-2] and stem[-1] in _DOUBLED_CONSONANTS:
            cands.append(stem[:-1])
        if stem.endswith("i"):
            cands.append(stem[:-1] + "y")
        for cand in cands:
            if base := table.get(cand):
                return base + "ɪst"
    return None


def _lookup_english_word(word: str, table: dict[str, str]) -> str | None:
    normalized = word.replace("’", "'")
    if normalized in table:
        return table[normalized]

    # Possessive forms: residents' -> residents, friend's -> friend + s-allomorph
    if normalized.endswith("'") and len(normalized) > 1:
        return _lookup_english_word(normalized[:-1], table)
    if normalized.endswith("'s") and len(normalized) > 2:
        base = _lookup_english_word(normalized[:-2], table)
        return _append_s_allomorph(base) if base else None

    return (
        _lookup_s_inflection(normalized, table)
        or _lookup_ed_inflection(normalized, table)
        or _lookup_ing_inflection(normalized, table)
        or _lookup_derivational(normalized, table)
    )


def _english_to_raw_ipa(text: str | None) -> str | None:
    """Transcribe an English word or phrase into raw ``/.../`` General American IPA."""
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _EN_NON_LATIN_RE.search(normalized):
        return None
    words = _EN_WORD_RE.findall(normalized.lower())
    if not words:
        return None
    table = load_en_ipa_table()
    transcribed: list[str] = []
    for word in words:
        ipa = _lookup_english_word(word, table)
        if not ipa:
            return None
        transcribed.append(ipa)
    return f"/{' '.join(transcribed)}/"


def english_to_ipa(text: str | None) -> str | None:
    """Return normalized General American ``/.../`` IPA for known English words.

    Returns ``None`` for out-of-vocabulary terms rather than fabricating guesses.
    """
    raw = _english_to_raw_ipa(text)
    return normalize_ipa(raw) if raw else None

"""Deterministic concise Arabic pronunciation notes for learners."""

from __future__ import annotations

import unicodedata

from .ar import _ARABIC_LETTER_RE, _SHADDA, arabic_has_tashkeel, arabic_strip_tashkeel

_EMPHATICS = frozenset("صضطظ")
_SUN_LETTERS = frozenset("تثدذرزسشصضطظلن")
_TANWIN = frozenset("\u064b\u064c\u064d")


def _sound_cues(raw: str, stripped: str) -> list[str]:
    cues: list[str] = []
    words = [w for w in stripped.split() if _ARABIC_LETTER_RE.search(w)]
    primary = words[-1] if words else stripped

    if primary.startswith("ال") and len(primary) > 2:
        if primary[2] in _SUN_LETTERS:
            cues.append("al- assimilates to sun letter")
        else:
            cues.append("definite article al-")

    if _SHADDA in raw:
        cues.append("shadda doubles the consonant")
    elif any(ch in _EMPHATICS for ch in primary):
        cues.append("emphatic pharyngealized consonant")
    elif "ع" in primary:
        cues.append("ع is a voiced pharyngeal")
    elif "ح" in primary:
        cues.append("ح is a breathy pharyngeal /ħ/")
    elif "ق" in primary:
        cues.append("ق is a deep uvular /q/")
    elif "خ" in primary or "غ" in primary:
        cues.append("uvular fricative (خ/غ)")

    if any(ch in _TANWIN for ch in raw):
        cues.append("tanwin adds -n ending")
    elif primary.endswith("ة"):
        cues.append("final ة pronounced /a/ or /at/")
    elif not arabic_has_tashkeel(raw):
        cues.append("unvocalized; short vowels unwritten")
    return cues


def arabic_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic Arabic pronunciation cue."""
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or not _ARABIC_LETTER_RE.search(normalized):
        return None
    stripped = arabic_strip_tashkeel(normalized)
    cues = _sound_cues(normalized, stripped)
    if not cues:
        cues.append("hold long vowels clearly")

    note = "; ".join(cues)
    note = note[0].upper() + note[1:]
    parts = note.split()
    if len(parts) > 12:
        note = " ".join(parts[:12]).rstrip(";,")
    return note

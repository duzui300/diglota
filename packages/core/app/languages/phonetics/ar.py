"""Pure-Python Arabic vocalization (tashkeel) and transliteration reading aid."""

from __future__ import annotations

import re

_TASHKEEL_RE = re.compile(r"[\u064b-\u065f\u0670]")
_ARABIC_LETTER_RE = re.compile(r"[\u0621-\u064a\u0671-\u06d3]")

_AR_CONSONANTS: dict[str, str] = {
    "ا": "ā", "أ": "ʾ", "إ": "ʾi", "آ": "ʾā", "ٱ": "a", "ء": "ʾ", "ؤ": "ʾ", "ئ": "ʾ",
    "ب": "b", "ت": "t", "ث": "th", "ج": "j", "ح": "ḥ", "خ": "kh",
    "د": "d", "ذ": "dh", "ر": "r", "ز": "z", "س": "s", "ش": "sh",
    "ص": "ṣ", "ض": "ḍ", "ط": "ṭ", "ظ": "ẓ", "ع": "ʿ", "غ": "gh",
    "ف": "f", "ق": "q", "ك": "k", "ل": "l", "م": "m", "ن": "n",
    "ه": "h", "ة": "a", "و": "w", "ي": "y", "ى": "ā",
}

_AR_DIACRITICS: dict[str, str] = {
    "\u064e": "a",   # fatha
    "\u064f": "u",   # damma
    "\u0650": "i",   # kasra
    "\u064b": "an",  # fathatan
    "\u064c": "un",  # dammatan
    "\u064d": "in",  # kasratan
    "\u0652": "",    # sukun
    "\u0670": "ā",   # superscript alef
}
_SHADDA = "\u0651"


def arabic_has_tashkeel(text: str | None) -> bool:
    """Return True if ``text`` contains Arabic vocalization marks (harakat/tashkeel)."""
    return bool(text and _TASHKEEL_RE.search(text))


def arabic_strip_tashkeel(text: str | None) -> str:
    """Remove Arabic combining vocalization marks while preserving base letters."""
    return _TASHKEEL_RE.sub("", text or "")


def arabic_transliterate(text: str | None) -> str | None:
    """Deterministic DIN/ALA-LC-style Latin transliteration for Arabic reading aids.

    Preserves vocalization (harakat/tashkeel) and shadda gemination when present.
    Returns ``None`` when ``text`` contains no Arabic letters.
    """
    raw = (text or "").strip()
    if not raw or not _ARABIC_LETTER_RE.search(raw):
        return None

    out: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == _SHADDA:
            if out:
                out.append(out[-1])
            i += 1
            continue
        if ch in _AR_DIACRITICS:
            out.append(_AR_DIACRITICS[ch])
            i += 1
            continue
        if ch == "ا" and out and out[-1] == "a":
            out[-1] = "ā"
            i += 1
            continue
        if ch == "و" and out and out[-1] == "u":
            nxt = raw[i + 1] if i + 1 < n else ""
            if nxt not in ("\u064e", "\u064f", "\u0650", _SHADDA):
                out[-1] = "ū"
                i += 1
                continue
        if ch == "ي" and out and out[-1] == "i":
            nxt = raw[i + 1] if i + 1 < n else ""
            if nxt not in ("\u064e", "\u064f", "\u0650", _SHADDA):
                out[-1] = "ī"
                i += 1
                continue
        if ch in _AR_CONSONANTS:
            # Handle definite article ال at word start
            prev = raw[i - 1] if i > 0 else " "
            if ch == "ا" and prev.isspace() and i + 1 < n and raw[i + 1] == "ل":
                out.append("al-")
                i += 2
                continue
            out.append(_AR_CONSONANTS[ch])
        elif ch.isspace():
            out.append(" ")
        elif ch in ("؟", "؛", "،"):
            out.append({"؟": "?", "؛": ";", "،": ","}[ch])
        else:
            out.append(ch)
        i += 1

    result = " ".join("".join(out).split())
    return result or None

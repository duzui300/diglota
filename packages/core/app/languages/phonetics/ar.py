"""Pure-Python Arabic vocalization (tashkeel) and transliteration reading aid."""

from __future__ import annotations

import re
import unicodedata

_TASHKEEL_RE = re.compile(r"[\u064b-\u065f\u0670]")
ARABIC_LETTER_RE = re.compile(r"[\u0621-\u064a\u0671-\u06d3]")
_ARABIC_LETTER_RE = ARABIC_LETTER_RE

_AR_CONSONANTS: dict[str, str] = {
    "ا": "ā", "أ": "ʾ", "إ": "ʾ", "آ": "ʾā", "ٱ": "a", "ء": "ʾ", "ؤ": "ʾ", "ئ": "ʾ",
    "ب": "b", "ت": "t", "ث": "th", "ج": "j", "ح": "ḥ", "خ": "kh",
    "د": "d", "ذ": "dh", "ر": "r", "ز": "z", "س": "s", "ش": "sh",
    "ص": "ṣ", "ض": "ḍ", "ط": "ṭ", "ظ": "ẓ", "ع": "ʿ", "غ": "gh",
    "ف": "f", "ق": "q", "ك": "k", "ل": "l", "م": "m", "ن": "n",
    "ه": "h", "ة": "a", "و": "w", "ي": "y", "ى": "ā",
}

_AR_VOWEL_MARKS: dict[str, str] = {
    "\u064e": "a",   # fatha
    "\u064f": "u",   # damma
    "\u0650": "i",   # kasra
    "\u064b": "an",  # fathatan
    "\u064c": "un",  # dammatan
    "\u064d": "in",  # kasratan
    "\u0670": "ā",   # superscript alef
}
ARABIC_SHADDA = "\u0651"
_SHADDA = ARABIC_SHADDA
_FATHATAN = "\u064b"
_SUKUN = "\u0652"
_AR_ALL_MARKS = frozenset(_AR_VOWEL_MARKS) | {_SHADDA, _SUKUN}
_SUN_LETTERS = frozenset("تثدذرزسشصضطظلن")
_AR_PUNCT = {"؟": "?", "؛": ";", "،": ","}

Cluster = tuple[str, frozenset[str]]


def arabic_has_tashkeel(text: str | None) -> bool:
    """Return True if ``text`` contains Arabic vocalization marks (harakat/tashkeel)."""
    return bool(text and _TASHKEEL_RE.search(text))


def arabic_strip_tashkeel(text: str | None) -> str:
    """Remove Arabic combining vocalization marks while preserving base letters."""
    return _TASHKEEL_RE.sub("", text or "")


def _parse_ar_clusters(text: str) -> list[Cluster]:
    """Group each base character with all trailing Arabic combining marks."""
    clusters: list[Cluster] = []
    i = 0
    n = len(text)
    while i < n:
        base = text[i]
        i += 1
        marks: set[str] = set()
        while i < n and (text[i] in _AR_ALL_MARKS or _TASHKEEL_RE.fullmatch(text[i]) is not None):
            marks.add(text[i])
            i += 1
        clusters.append((base, frozenset(marks)))
    return clusters


def _extract_vowel(marks: frozenset[str]) -> str:
    """Extract the transliterated short vowel, tanwin, or dagger alif from a mark set."""
    if "\u0670" in marks:
        return "ā"
    for mark, rendered in _AR_VOWEL_MARKS.items():
        if mark in marks:
            return rendered
    return ""


def _is_definite_article(clusters: list[Cluster], idx: int) -> bool:
    """Return True when ``clusters[idx:idx+2]`` is a word-initial definite article ``ال``."""
    if idx + 2 >= len(clusters):
        return False
    prev_base = clusters[idx - 1][0] if idx > 0 else " "
    if not (prev_base.isspace() or prev_base in ("(", "[", '"', "'", "«", "—", "-")):
        return False
    alif_base, alif_marks = clusters[idx]
    lam_base, lam_marks = clusters[idx + 1]
    nxt_base, _ = clusters[idx + 2]
    if alif_base not in ("ا", "ٱ") or lam_base != "ل" or nxt_base not in _AR_CONSONANTS:
        return False
    if _SHADDA in alif_marks or _SHADDA in lam_marks:
        return False
    if _extract_vowel(lam_marks):
        return False
    return True


def _emit_alif(marks: frozenset[str], out: list[str], prev_had_fathatan: bool) -> None:
    """Emit transliteration for Arabic alif ``ا`` outside definite-article position."""
    if _FATHATAN in marks:
        if out and out[-1] == "a":
            out[-1] = "an"
        else:
            out.append("an")
        return
    vowel = _extract_vowel(marks)
    if not vowel and _SHADDA not in marks:
        if prev_had_fathatan:
            return
        if out and out[-1] == "a":
            out[-1] = "ā"
            return
        out.append("ā")
        return
    out.append(vowel)


_AR_LONG_VOWEL_EXTEND: dict[str, tuple[str, str]] = {"و": ("u", "ū"), "ي": ("i", "ī")}


def _emit_alif_maqsura(vowel: str, has_shadda: bool, out: list[str]) -> None:
    if not vowel and not has_shadda and out and out[-1] == "a":
        out[-1] = "ā"
        return
    out.append("ā")
    if vowel:
        out.append(vowel)


def _emit_ta_marbuta(vowel: str, out: list[str]) -> None:
    if vowel:
        out.extend(("t", vowel))
    elif out and out[-1] == "a":
        out.append("h")
    else:
        out.append("a")


def _try_extend_ar_long_vowel(base: str, vowel: str, has_shadda: bool, out: list[str]) -> bool:
    if base not in _AR_LONG_VOWEL_EXTEND or has_shadda or vowel or not out:
        return False
    short_v, long_v = _AR_LONG_VOWEL_EXTEND[base]
    if out[-1] == short_v:
        out[-1] = long_v
        return True
    return False


def _emit_ar_consonant(
    base: str,
    marks: frozenset[str],
    out: list[str],
    *,
    skip_shadda: bool,
    prev_had_fathatan: bool,
) -> None:
    """Emit transliteration for a single Arabic consonant/letter cluster."""
    has_shadda = ARABIC_SHADDA in marks and not skip_shadda
    vowel = _extract_vowel(marks)

    if base == "ا":
        _emit_alif(marks, out, prev_had_fathatan)
        return
    if base == "ى":
        _emit_alif_maqsura(vowel, has_shadda, out)
        return
    if _try_extend_ar_long_vowel(base, vowel, has_shadda, out):
        return
    if base == "إ":
        out.extend(("ʾ", vowel or "i"))
        return
    if base == "ة":
        _emit_ta_marbuta(vowel, out)
        return

    cons = _AR_CONSONANTS[base]
    out.append(cons * 2 if has_shadda else cons)
    if vowel:
        out.append(vowel)


def arabic_transliterate(text: str | None) -> str | None:
    """Deterministic DIN/ALA-LC-style Latin transliteration for Arabic reading aids.

    Preserves vocalization (harakat/tashkeel), shadda gemination, sun-letter
    assimilation, and NFC/NFD mark-order invariance. Returns ``None`` when
    ``text`` contains no Arabic letters.
    """
    raw = unicodedata.normalize("NFC", (text or "").strip())
    if not raw or not _ARABIC_LETTER_RE.search(raw):
        return None

    clusters = _parse_ar_clusters(raw)
    out: list[str] = []
    skip_next_shadda = False
    prev_had_fathatan = False
    i = 0
    n = len(clusters)

    while i < n:
        base, marks = clusters[i]
        if _is_definite_article(clusters, i):
            nxt_base = clusters[i + 2][0]
            if nxt_base in _SUN_LETTERS:
                out.append(f"a{_AR_CONSONANTS[nxt_base]}-")
                skip_next_shadda = True
            else:
                out.append("al-")
                skip_next_shadda = False
            prev_had_fathatan = False
            i += 2
            continue

        if base in _AR_CONSONANTS:
            _emit_ar_consonant(
                base,
                marks,
                out,
                skip_shadda=skip_next_shadda,
                prev_had_fathatan=prev_had_fathatan,
            )
            skip_next_shadda = False
            prev_had_fathatan = _FATHATAN in marks
        elif base.isspace():
            out.append(" ")
            skip_next_shadda = False
            prev_had_fathatan = False
        elif base in _AR_PUNCT:
            out.append(_AR_PUNCT[base])
            skip_next_shadda = False
            prev_had_fathatan = False
        elif base not in _AR_ALL_MARKS:
            out.append(base)
            skip_next_shadda = False
            prev_had_fathatan = False
        i += 1

    result = " ".join("".join(out).split())
    return result or None

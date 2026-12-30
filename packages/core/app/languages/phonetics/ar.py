"""Pure-Python Arabic vocalization (tashkeel) and transliteration reading aid."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from ._g2p_common import make_ipa_transcriber

_TASHKEEL_RE = re.compile(r"[\u064b-\u065f\u0670]")
ARABIC_LETTER_RE = re.compile(r"[\u0621-\u064a\u0671-\u06d3]")
_ARABIC_LETTER_RE = ARABIC_LETTER_RE
_AR_NON_SCRIPT_RE = re.compile(r"[^\s\u0621-\u065f\u0670-\u06d3.,;:!?…؟؛،\"'«»“”‘’()—–\-]")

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


@dataclass(frozen=True)
class _ArRenderSpec:
    consonants: dict[str, str]
    long_a: str
    long_extend: dict[str, tuple[str, str]]
    hamza: str
    shadda_suffix: str | None
    ipa_mode: bool


_AR_IPA_CONSONANTS: dict[str, str] = {
    "ا": "aː", "أ": "ʔ", "إ": "ʔ", "آ": "ʔaː", "ٱ": "a", "ء": "ʔ", "ؤ": "ʔ", "ئ": "ʔ",
    "ب": "b", "ت": "t", "ث": "θ", "ج": "dʒ", "ح": "ħ", "خ": "x",
    "د": "d", "ذ": "ð", "ر": "r", "ز": "z", "س": "s", "ش": "ʃ",
    "ص": "sˤ", "ض": "dˤ", "ط": "tˤ", "ظ": "ðˤ", "ع": "ʕ", "غ": "ɣ",
    "ف": "f", "ق": "q", "ك": "k", "ل": "l", "م": "m", "ن": "n",
    "ه": "h", "ة": "a", "و": "w", "ي": "j", "ى": "aː",
}
_LATIN_SPEC = _ArRenderSpec(
    consonants=_AR_CONSONANTS,
    long_a="ā",
    long_extend={"و": ("u", "ū"), "ي": ("i", "ī")},
    hamza="ʾ",
    shadda_suffix=None,
    ipa_mode=False,
)
_IPA_SPEC = _ArRenderSpec(
    consonants=_AR_IPA_CONSONANTS,
    long_a="aː",
    long_extend={"و": ("u", "uː"), "ي": ("i", "iː")},
    hamza="ʔ",
    shadda_suffix="ː",
    ipa_mode=True,
)


def _extract_vowel(marks: frozenset[str], long_a: str = "ā") -> str:
    """Extract the short vowel, tanwin, or dagger alif from a mark set."""
    if "\u0670" in marks:
        return long_a
    for mark, rendered in _AR_VOWEL_MARKS.items():
        if mark in marks:
            return rendered
    return ""


_AR_WORD_BOUNDARY_CHARS = frozenset(("(", "[", '"', "'", "«", "—", "-"))
_AR_PROCLITICS = frozenset(("و", "ب", "ف", "ك"))
_AR_STACKED_FIRST_PROCLITICS = frozenset(("و", "ف"))
_AR_STACKED_SECOND_PROCLITICS = frozenset(("ب", "ك"))


def _is_word_boundary(clusters: list[Cluster], idx: int) -> bool:
    """Return True when ``idx`` is at the start of a word."""
    if idx <= 0:
        return True
    prev_base = clusters[idx - 1][0]
    return prev_base.isspace() or prev_base in _AR_WORD_BOUNDARY_CHARS


def _is_proclitic_before_article(clusters: list[Cluster], idx: int) -> bool:
    """Return True when ``clusters[idx]`` is preceded by a word-initial proclitic (و/ب/ف/ك)."""
    if idx <= 0:
        return False
    prev_base, prev_marks = clusters[idx - 1]
    if prev_base not in _AR_PROCLITICS or _SHADDA in prev_marks or _SUKUN in prev_marks:
        return False
    if _is_word_boundary(clusters, idx - 1):
        return True
    # Also support stacked proclitics like وَبِالْ... / فَبِالْ... / وَكَالْ...
    if idx >= 2 and prev_base in _AR_STACKED_SECOND_PROCLITICS:
        prev2_base, prev2_marks = clusters[idx - 2]
        if (
            prev2_base in _AR_STACKED_FIRST_PROCLITICS
            and _SHADDA not in prev2_marks
            and _SUKUN not in prev2_marks
            and _is_word_boundary(clusters, idx - 2)
        ):
            return True
    return False


def _definite_article_kind(clusters: list[Cluster], idx: int) -> str | None:
    """Return ``'initial'``, ``'proclitic'``, or ``None`` for ``clusters[idx:idx+2]``."""
    if idx + 2 >= len(clusters):
        return None
    if _is_word_boundary(clusters, idx):
        kind = "initial"
    elif _is_proclitic_before_article(clusters, idx):
        kind = "proclitic"
    else:
        return None
    alif_base, alif_marks = clusters[idx]
    lam_base, lam_marks = clusters[idx + 1]
    nxt_base, _ = clusters[idx + 2]
    if alif_base not in ("ا", "ٱ") or lam_base != "ل" or nxt_base not in _AR_CONSONANTS:
        return None
    if _SHADDA in alif_marks or _SHADDA in lam_marks:
        return None
    if kind == "proclitic" and _extract_vowel(alif_marks):
        return None
    if _extract_vowel(lam_marks):
        return None
    return kind


def _is_definite_article(clusters: list[Cluster], idx: int) -> bool:
    """Return True when ``clusters[idx:idx+2]`` is a definite article ``ال``."""
    return _definite_article_kind(clusters, idx) is not None


def _is_alif_initial_or_post_article(out: list[str]) -> bool:
    """Return True when the current output position is word-initial or right after ``al-``."""
    if not out:
        return True
    last = out[-1]
    return last.isspace() or last.endswith("-") or last in _AR_WORD_BOUNDARY_CHARS


def _emit_alif(
    marks: frozenset[str],
    out: list[str],
    prev_had_fathatan: bool,
    spec: _ArRenderSpec = _LATIN_SPEC,
) -> None:
    """Emit transliteration or IPA for Arabic alif ``ا`` outside definite-article position."""
    if _FATHATAN in marks:
        if out and out[-1] == "a":
            out[-1] = "an"
        else:
            out.append("an")
        return
    vowel = _extract_vowel(marks, spec.long_a)
    if vowel or _SHADDA in marks:
        out.append(vowel)
        return
    if prev_had_fathatan:
        return
    if out and out[-1] == "a":
        out[-1] = spec.long_a
        return
    out.append("a" if _is_alif_initial_or_post_article(out) else spec.long_a)


def _emit_alif_maqsura(
    vowel: str, has_shadda: bool, out: list[str], long_a: str = "ā"
) -> None:
    if not vowel and not has_shadda and out and out[-1] == "a":
        out[-1] = long_a
        return
    out.append(long_a)
    if vowel:
        out.append(vowel)


def _emit_ta_marbuta(vowel: str, out: list[str], spec: _ArRenderSpec = _LATIN_SPEC) -> None:
    if vowel:
        out.extend(("t", vowel))
    elif spec.ipa_mode:
        if out and out[-1] == spec.long_a:
            out.append("h")
        elif not out or out[-1] != "a":
            out.append("a")
    elif out and out[-1] in ("a", spec.long_a):
        out.append("h")
    else:
        out.append("a")


def _try_extend_ar_long_vowel(
    base: str, vowel: str, has_shadda: bool, out: list[str], spec: _ArRenderSpec = _LATIN_SPEC
) -> bool:
    if base not in spec.long_extend or has_shadda or vowel or not out:
        return False
    short_v, long_v = spec.long_extend[base]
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
    force_shadda: bool = False,
    prev_had_fathatan: bool,
    spec: _ArRenderSpec = _LATIN_SPEC,
) -> None:
    """Emit transliteration or IPA for a single Arabic consonant/letter cluster."""
    has_shadda = force_shadda or (ARABIC_SHADDA in marks and not skip_shadda)
    vowel = _extract_vowel(marks, spec.long_a)

    if base == "ا":
        _emit_alif(marks, out, prev_had_fathatan, spec)
        return
    if base == "ى":
        _emit_alif_maqsura(vowel, has_shadda, out, spec.long_a)
        return
    if _try_extend_ar_long_vowel(base, vowel, has_shadda, out, spec):
        return
    if base == "إ":
        out.extend((spec.hamza, vowel or "i"))
        return
    if base == "ة":
        _emit_ta_marbuta(vowel, out, spec)
        return

    cons = spec.consonants[base]
    if has_shadda:
        out.append(f"{cons}{spec.shadda_suffix}" if spec.shadda_suffix else cons * 2)
    else:
        out.append(cons)
    if vowel:
        out.append(vowel)


def _emit_definite_article(
    article_kind: str, nxt_base: str, out: list[str], spec: _ArRenderSpec = _LATIN_SPEC
) -> tuple[bool, bool]:
    """Emit definite article ``ال`` and return ``(skip_next_shadda, force_next_shadda)``."""
    elided = article_kind == "proclitic" and bool(out) and out[-1] in ("a", "i", "u")
    if spec.ipa_mode:
        prefix = "" if elided else "a"
        if nxt_base in _SUN_LETTERS:
            if prefix:
                out.append(prefix)
            return False, True
        out.append(f"{prefix}l")
        return False, False
    prefix = "-" if elided else ("-a" if article_kind == "proclitic" else "a")
    if nxt_base in _SUN_LETTERS:
        out.append(f"{prefix}{spec.consonants[nxt_base]}-")
        return True, False
    out.append(f"{prefix}l-")
    return False, False


def _render_arabic_clusters(raw: str, spec: _ArRenderSpec) -> str:
    clusters = _parse_ar_clusters(raw)
    out: list[str] = []
    skip_next_shadda = False
    force_next_shadda = False
    prev_had_fathatan = False
    i = 0
    n = len(clusters)

    while i < n:
        base, marks = clusters[i]
        article_kind = _definite_article_kind(clusters, i)
        if article_kind is not None:
            skip_next_shadda, force_next_shadda = _emit_definite_article(
                article_kind, clusters[i + 2][0], out, spec
            )
            prev_had_fathatan = False
            i += 2
            continue
        if base in spec.consonants:
            _emit_ar_consonant(
                base,
                marks,
                out,
                skip_shadda=skip_next_shadda,
                force_shadda=force_next_shadda,
                prev_had_fathatan=prev_had_fathatan,
                spec=spec,
            )
            skip_next_shadda = False
            force_next_shadda = False
            prev_had_fathatan = _FATHATAN in marks
        elif base.isspace():
            out.append(" ")
            skip_next_shadda = False
            force_next_shadda = False
            prev_had_fathatan = False
        elif not spec.ipa_mode and base in _AR_PUNCT:
            out.append(_AR_PUNCT[base])
            skip_next_shadda = False
            force_next_shadda = False
            prev_had_fathatan = False
        elif not spec.ipa_mode and base not in _AR_ALL_MARKS:
            out.append(base)
            skip_next_shadda = False
            force_next_shadda = False
            prev_had_fathatan = False
        else:
            skip_next_shadda = False
            force_next_shadda = False
            prev_had_fathatan = False
        i += 1

    return " ".join("".join(out).split())


def arabic_transliterate(text: str | None) -> str | None:
    """Deterministic DIN/ALA-LC-style Latin transliteration for Arabic reading aids.

    Preserves vocalization (harakat/tashkeel), shadda gemination, sun-letter
    assimilation, and NFC/NFD mark-order invariance. Returns ``None`` when
    ``text`` contains no Arabic letters.
    """
    raw = unicodedata.normalize("NFC", (text or "").strip())
    if not raw or not _ARABIC_LETTER_RE.search(raw):
        return None
    return _render_arabic_clusters(raw, _LATIN_SPEC) or None


def _arabic_to_raw_ipa(text: str | None) -> str | None:
    """Transcribe vocalized Modern Standard Arabic into raw ``/.../`` broad IPA."""
    raw = unicodedata.normalize("NFC", (text or "").strip())
    if (
        not raw
        or not _ARABIC_LETTER_RE.search(raw)
        or not arabic_has_tashkeel(raw)
        or _AR_NON_SCRIPT_RE.search(raw)
    ):
        return None
    body = _render_arabic_clusters(raw, _IPA_SPEC)
    return f"/{body}/" if body else None


arabic_to_ipa = make_ipa_transcriber(
    _arabic_to_raw_ipa,
    name="arabic_to_ipa",
    doc=(
        "Transcribe vocalized Modern Standard Arabic into broad phonemic IPA ``/.../``. "
        "Returns ``None`` for unvocalized Arabic text."
    ),
)

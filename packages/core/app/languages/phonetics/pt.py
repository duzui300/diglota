"""Deterministic broad phonemic IPA transcription for Portuguese (Brazilian broad standard)."""

from __future__ import annotations

import re
import unicodedata

from .ipa import normalize_ipa

_PT_WORD_RE = re.compile(r"[A-Za-zÁÀÂÃÉÊÍÓÔÕÚÇáàâãéêíóôõúç]+")
_NON_PT_RE = re.compile(r"[^\x00-\x7fÁÀÂÃÉÊÍÓÔÕÚÇáàâãéêíóôõúç«»“”‘’—–…·]")

_PT_UNSTRESSED = frozenset({
    "a", "ao", "aos", "as", "com", "da", "das", "de", "do", "dos", "e", "em",
    "lhe", "me", "na", "nas", "no", "nos", "o", "os", "ou", "por", "que",
    "se", "sem", "te", "um", "uma",
})

_VOWELS = frozenset("aeiouáàâãéêíóôõú")
_FRONT = frozenset("eiéêí")
_ACCENTED = frozenset("áàâãéêíóôõú")
_VOWEL_IPA = {
    "a": "a", "á": "a", "à": "a", "â": "ɐ", "ã": "ɐ\u0303",
    "e": "e", "é": "ɛ", "ê": "e",
    "i": "i", "í": "i",
    "o": "o", "ó": "ɔ", "ô": "o", "õ": "o\u0303",
    "u": "u", "ú": "u",
}
_NASAL_BASE = {
    "a": "ɐ\u0303", "â": "ɐ\u0303",
    "e": "e\u0303", "é": "e\u0303", "ê": "e\u0303",
    "i": "i\u0303", "í": "i\u0303",
    "o": "o\u0303", "ô": "o\u0303",
    "u": "u\u0303", "ú": "u\u0303",
}
_ORAL_MONOPHTHONGS = frozenset({"a", "ɐ", "e", "ɛ", "i", "o", "ɔ", "u"})
_HIGH_VOWELS = frozenset({"i", "u"})
_ONSET_CLUSTERS = frozenset({
    ("p", "ɾ"), ("b", "ɾ"), ("f", "ɾ"), ("t", "ɾ"), ("d", "ɾ"), ("k", "ɾ"), ("ɡ", "ɾ"),
    ("p", "l"), ("b", "l"), ("f", "l"), ("k", "l"), ("ɡ", "l"),
})

# Compact stem tables for Portuguese intervocalic 'x' exceptions (/s/ and /ks/).
_PT_X_S_STEMS: tuple[str, ...] = (
    "próxim", "proxim", "máxim", "auxíl", "auxil", "troux", "sintax",
)
_PT_X_KS_STEMS: tuple[str, ...] = (
    "táxi", "taxi", "fix", "sexo", "sexu", "anex", "complex", "reflex", "conex",
    "oxig", "tóxic", "toxic", "flux", "paradox", "ortodox", "flex", "axil",
    "axioma", "boxe", "nexo", "maxil", "hexág", "saxof",
)

Token = tuple[str, bool, bool]  # (symbol, is_vowel, is_accented)


def _match_pt_multi(word: str, i: int, n: int) -> tuple[tuple[Token, ...], int] | None:
    if i + 1 >= n:
        return None
    bi = word[i : i + 2]
    if bi == "lh":
        return (("ʎ", False, False),), 2
    if bi == "nh":
        return (("ɲ", False, False),), 2
    if bi == "ch":
        return (("ʃ", False, False),), 2
    if bi == "rr":
        return (("ʁ", False, False),), 2
    if bi == "ss":
        return (("s", False, False),), 2
    if bi == "xc" and i + 2 < n and word[i + 2] in _FRONT:
        return (("s", False, False),), 2
    if bi == "qu":
        if i + 2 < n and word[i + 2] in _FRONT:
            return (("k", False, False),), 2
        return (("k", False, False), ("w", False, False)), 2
    if bi == "gu":
        if i + 2 < n and word[i + 2] in _FRONT:
            return (("ɡ", False, False),), 2
        return (("ɡ", False, False), ("w", False, False)), 2
    if bi == "ão":
        return (("ɐ\u0303w", True, True),), 2
    if bi == "õe":
        return (("o\u0303j", True, True),), 2
    if bi == "ãe":
        return (("ɐ\u0303j", True, True),), 2
    return None


def _transcribe_pt_x(word: str, i: int, prev: str, nxt: str) -> tuple[Token, ...]:
    """Transcribe Portuguese ``x`` into /z/, /s/, /ks/, or /ʃ/."""
    if i == 1 and prev in ("e", "ê") and nxt in _VOWELS:
        return (("z", False, False),)
    if i == len(word) - 1:
        return (("k", False, False), ("s", False, False))
    if nxt and nxt not in _VOWELS:
        return (("s", False, False),)
    if any(stem in word for stem in _PT_X_S_STEMS):
        return (("s", False, False),)
    if any(stem in word for stem in _PT_X_KS_STEMS):
        return (("k", False, False), ("s", False, False))
    return (("ʃ", False, False),)


def _tokenize_pt_word(word: str) -> list[Token]:
    n = len(word)
    tokens: list[Token] = []
    i = 0
    while i < n:
        multi = _match_pt_multi(word, i, n)
        if multi is not None:
            emitted, step = multi
            tokens.extend(emitted)
            i += step
            continue
        ch = word[i]
        nxt = word[i + 1] if i + 1 < n else ""
        prev = word[i - 1] if i > 0 else ""
        if ch == "h":
            i += 1
            continue
        if ch in _VOWELS:
            # Nasalize vowel before syllable-final m/n (but not before digraph nh)
            nxt2 = word[i + 2] if i + 2 < n else ""
            if (
                ch in _NASAL_BASE
                and nxt in ("m", "n")
                and not (nxt == "n" and nxt2 == "h")
                and (nxt2 == "" or nxt2 not in _VOWELS)
            ):
                tokens.append((_NASAL_BASE[ch], True, ch in _ACCENTED))
                i += 2
                continue
            tokens.append((_VOWEL_IPA[ch], True, ch in _ACCENTED))
        elif ch == "ç":
            tokens.append(("s", False, False))
        elif ch == "c":
            tokens.append(("s" if nxt in _FRONT else "k", False, False))
        elif ch == "g":
            tokens.append(("ʒ" if nxt in _FRONT else "ɡ", False, False))
        elif ch == "j":
            tokens.append(("ʒ", False, False))
        elif ch == "r":
            sym = "ʁ" if (i == 0 or i == n - 1 or prev in ("l", "n", "s")) else "ɾ"
            tokens.append((sym, False, False))
        elif ch == "s":
            sym = "z" if (prev in _VOWELS and nxt in _VOWELS) else "s"
            tokens.append((sym, False, False))
        elif ch == "x":
            tokens.extend(_transcribe_pt_x(word, i, prev, nxt))
        elif ch == "z":
            tokens.append(("s" if i == n - 1 else "z", False, False))
        else:
            tokens.append((ch, False, False))
        i += 1
    return tokens


def _group_nuclei_pt(tokens: list[Token]) -> list[tuple[int, int]]:
    """Group Portuguese single vowels and falling diphthongs into ``(start, end)`` spans."""
    n = len(tokens)
    nuclei: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if not tokens[i][1]:
            i += 1
            continue
        if (
            i + 1 < n
            and tokens[i + 1][1]
            and tokens[i][0] in _ORAL_MONOPHTHONGS
            and tokens[i + 1][0] in _HIGH_VOWELS
            and not tokens[i + 1][2]
            and tokens[i][0] != tokens[i + 1][0]
        ):
            nuclei.append((i, i + 2))
            i += 2
        else:
            nuclei.append((i, i + 1))
            i += 1
    return nuclei


def _syllabify_pt(tokens: list[Token]) -> list[list[Token]]:
    nuclei = _group_nuclei_pt(tokens)
    if not nuclei:
        return [tokens] if tokens else []
    boundaries = [0]
    for k in range(len(nuclei) - 1):
        _, end1 = nuclei[k]
        start2, _ = nuclei[k + 1]
        cons = tokens[end1:start2]
        if len(cons) <= 1:
            boundaries.append(end1)
        elif len(cons) == 2 and (cons[0][0], cons[1][0]) in _ONSET_CLUSTERS:
            boundaries.append(end1)
        else:
            boundaries.append(end1 + 1)
    boundaries.append(len(tokens))
    return [tokens[boundaries[k] : boundaries[k + 1]] for k in range(len(boundaries) - 1)]


def _render_pt_syllable(syllable: list[Token]) -> str:
    """Render a Portuguese syllable, turning the weak offglide of a diphthong into j/w."""
    v_idx = [idx for idx, tok in enumerate(syllable) if tok[1]]
    glide_idx = v_idx[1] if len(v_idx) == 2 else -1
    parts: list[str] = []
    for idx, (sym, _, _) in enumerate(syllable):
        if idx == glide_idx and sym in _HIGH_VOWELS:
            parts.append("j" if sym == "i" else "w")
        else:
            parts.append(sym)
    return "".join(parts)


def _pt_stress_index(word: str, syllables: list[list[Token]]) -> int:
    if len(syllables) <= 1:
        return 0
    for idx, syl in enumerate(syllables):
        if any(acc for _, _, acc in syl):
            return idx
    if word.endswith(("a", "e", "o", "as", "es", "os", "am", "em", "ens")):
        return len(syllables) - 2
    return len(syllables) - 1


def _transcribe_portuguese_word(word: str) -> str:
    syllables = _syllabify_pt(_tokenize_pt_word(word))
    if not syllables:
        return ""
    rendered = [_render_pt_syllable(syl) for syl in syllables]
    if len(rendered) == 1 and word in _PT_UNSTRESSED:
        return rendered[0]
    stress_idx = _pt_stress_index(word, syllables)
    rendered[stress_idx] = "ˈ" + rendered[stress_idx]
    return "".join(rendered)


def _portuguese_to_raw_ipa(text: str | None) -> str | None:
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _NON_PT_RE.search(normalized):
        return None
    words = _PT_WORD_RE.findall(normalized.lower())
    if not words:
        return None
    transcribed = [t for w in words if (t := _transcribe_portuguese_word(w))]
    return f"/{' '.join(transcribed)}/" if transcribed else None


def portuguese_to_ipa(text: str | None) -> str | None:
    """Transcribe a Portuguese word or phrase into broad phonemic IPA ``/.../``."""
    raw = _portuguese_to_raw_ipa(text)
    return normalize_ipa(raw) if raw else None

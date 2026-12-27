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
    "a": "a", "á": "a", "à": "a", "â": "ɐ", "ã": "ɐ̃",
    "e": "e", "é": "ɛ", "ê": "e",
    "i": "i", "í": "i",
    "o": "o", "ó": "ɔ", "ô": "o", "õ": "õ",
    "u": "u", "ú": "u",
}
_NASAL_BASE = {"a": "ɐ̃", "e": "ẽ", "i": "ĩ", "o": "õ", "u": "ũ"}
_ONSET_CLUSTERS = frozenset({
    ("p", "ɾ"), ("b", "ɾ"), ("f", "ɾ"), ("t", "ɾ"), ("d", "ɾ"), ("k", "ɾ"), ("ɡ", "ɾ"),
    ("p", "l"), ("b", "l"), ("f", "l"), ("k", "l"), ("ɡ", "l"),
})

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
    if bi == "qu":
        if i + 2 < n and word[i + 2] in _FRONT:
            return (("k", False, False),), 2
        return (("k", False, False), ("w", False, False)), 2
    if bi == "gu":
        if i + 2 < n and word[i + 2] in _FRONT:
            return (("ɡ", False, False),), 2
        return (("ɡ", False, False), ("w", False, False)), 2
    if bi == "ão":
        return (("ɐ̃w", True, True),), 2
    if bi == "õe":
        return (("õj", True, True),), 2
    if bi == "ãe":
        return (("ɐ̃j", True, True),), 2
    return None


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
            tokens.append(("ʃ", False, False))
        elif ch == "z":
            tokens.append(("s" if i == n - 1 else "z", False, False))
        else:
            tokens.append((ch, False, False))
        i += 1
    return tokens


def _syllabify_pt(tokens: list[Token]) -> list[list[Token]]:
    nuclei = [idx for idx, tok in enumerate(tokens) if tok[1]]
    if not nuclei:
        return [tokens] if tokens else []
    boundaries = [0]
    for k in range(len(nuclei) - 1):
        end1 = nuclei[k] + 1
        start2 = nuclei[k + 1]
        cons = tokens[end1:start2]
        if len(cons) <= 1:
            boundaries.append(end1)
        elif len(cons) == 2 and (cons[0][0], cons[1][0]) in _ONSET_CLUSTERS:
            boundaries.append(end1)
        else:
            boundaries.append(end1 + 1)
    boundaries.append(len(tokens))
    return [tokens[boundaries[k] : boundaries[k + 1]] for k in range(len(boundaries) - 1)]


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
    rendered = ["".join(sym for sym, _, _ in syl) for syl in syllables]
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

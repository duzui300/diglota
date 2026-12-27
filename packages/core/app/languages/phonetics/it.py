"""Deterministic broad phonemic IPA transcription for Italian."""

from __future__ import annotations

import re
import unicodedata

from .ipa import normalize_ipa

_IT_WORD_RE = re.compile(r"[A-Za-zÀÈÉÌÍÎÒÓÙÚàèéìíîòóùú]+")
_NON_IT_RE = re.compile(r"[^\x00-\x7fÀÈÉÌÍÎÒÓÙÚàèéìíîòóùú«»“”‘’—–…·]")

_IT_UNSTRESSED = frozenset({
    "a", "ad", "che", "chi", "ci", "con", "da", "del", "di", "e", "ed",
    "gli", "i", "il", "in", "la", "le", "li", "lo", "ma", "mi", "ne",
    "non", "o", "per", "se", "si", "su", "ti", "tra", "un", "vi",
})

_VOWELS = frozenset("aeiouàèéìíîòóùú")
_FRONT = frozenset("eièéìíî")
_ACCENTED = frozenset("àèéìíîòóùú")
_VOWEL_IPA = {
    "a": "a", "à": "a",
    "e": "e", "é": "e", "è": "ɛ",
    "i": "i", "ì": "i", "í": "i", "î": "i",
    "o": "o", "ó": "o", "ò": "ɔ",
    "u": "u", "ù": "u", "ú": "u",
}
_ONSET_CLUSTERS = frozenset({
    ("p", "r"), ("b", "r"), ("f", "r"), ("t", "r"), ("d", "r"), ("k", "r"), ("ɡ", "r"),
    ("p", "l"), ("b", "l"), ("f", "l"), ("k", "l"), ("ɡ", "l"),
})

Token = tuple[str, bool, bool]  # (symbol, is_vowel, is_accented)


def _match_it_multi(word: str, i: int, n: int) -> tuple[tuple[Token, ...], int] | None:
    if i + 2 < n:
        tri = word[i : i + 3]
        if tri == "gli":
            nxt = word[i + 3] if i + 3 < n else ""
            if nxt in _VOWELS:
                return (("ʎ", False, False),), 3
            return (("ʎ", False, False), ("i", True, False)), 3
        if tri == "sci":
            nxt = word[i + 3] if i + 3 < n else ""
            if nxt in _VOWELS:
                return (("ʃ", False, False),), 3
            return (("ʃ", False, False), ("i", True, False)), 3
    if i + 1 < n:
        bi = word[i : i + 2]
        if bi == "gn":
            return (("ɲ", False, False),), 2
        if bi == "sc" and i + 2 < n and word[i + 2] in _FRONT:
            return (("ʃ", False, False),), 2
        if bi == "ch":
            return (("k", False, False),), 2
        if bi == "gh":
            return (("ɡ", False, False),), 2
        if bi == "qu":
            return (("k", False, False), ("w", False, False)), 2
        if bi in ("ci", "gi") and i + 2 < n and word[i + 2] in _VOWELS and word[i + 2] not in "iìí":
            sym = "tʃ" if bi == "ci" else "dʒ"
            return ((sym, False, False),), 2
    return None


def _tokenize_it_word(word: str) -> list[Token]:
    n = len(word)
    tokens: list[Token] = []
    i = 0
    while i < n:
        multi = _match_it_multi(word, i, n)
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
            tokens.append((_VOWEL_IPA[ch], True, ch in _ACCENTED))
        elif ch == "c":
            tokens.append(("tʃ" if nxt in _FRONT else "k", False, False))
        elif ch == "g":
            tokens.append(("dʒ" if nxt in _FRONT else "ɡ", False, False))
        elif ch == "s":
            sym = "z" if (prev in _VOWELS and nxt in _VOWELS) else "s"
            tokens.append((sym, False, False))
        elif ch == "z":
            tokens.append(("ts", False, False))
        elif ch == "q":
            tokens.append(("k", False, False))
        elif ch == "x":
            tokens.extend((("k", False, False), ("s", False, False)))
        else:
            tokens.append((ch, False, False))
        i += 1
    return tokens


def _collapse_geminates(tokens: list[Token]) -> list[Token]:
    out: list[Token] = []
    i = 0
    n = len(tokens)
    while i < n:
        if i + 1 < n and not tokens[i][1] and tokens[i][0] == tokens[i + 1][0]:
            out.append((tokens[i][0] + "ː", False, False))
            i += 2
        else:
            out.append(tokens[i])
            i += 1
    return out


def _syllabify_it(tokens: list[Token]) -> list[list[Token]]:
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
        elif len(cons) == 2 and (cons[0][0].rstrip("ː"), cons[1][0].rstrip("ː")) in _ONSET_CLUSTERS:
            boundaries.append(end1)
        else:
            boundaries.append(end1 + 1)
    boundaries.append(len(tokens))
    return [tokens[boundaries[k] : boundaries[k + 1]] for k in range(len(boundaries) - 1)]


def _transcribe_italian_word(word: str) -> str:
    tokens = _collapse_geminates(_tokenize_it_word(word))
    syllables = _syllabify_it(tokens)
    if not syllables:
        return ""
    rendered = ["".join(sym for sym, _, _ in syl) for syl in syllables]
    if len(rendered) == 1 and word in _IT_UNSTRESSED:
        return rendered[0]
    stress_idx = len(syllables) - 2 if len(syllables) >= 2 else 0
    for idx, syl in enumerate(syllables):
        if any(acc for _, _, acc in syl):
            stress_idx = idx
            break
    rendered[stress_idx] = "ˈ" + rendered[stress_idx]
    return "".join(rendered)


def _italian_to_raw_ipa(text: str | None) -> str | None:
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _NON_IT_RE.search(normalized):
        return None
    words = _IT_WORD_RE.findall(normalized.lower())
    if not words:
        return None
    transcribed = [t for w in words if (t := _transcribe_italian_word(w))]
    return f"/{' '.join(transcribed)}/" if transcribed else None


def italian_to_ipa(text: str | None) -> str | None:
    """Transcribe an Italian word or phrase into broad phonemic IPA ``/.../``."""
    raw = _italian_to_raw_ipa(text)
    return normalize_ipa(raw) if raw else None

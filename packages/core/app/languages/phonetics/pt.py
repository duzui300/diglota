"""Deterministic broad phonemic IPA transcription for Portuguese (Brazilian broad standard)."""

from __future__ import annotations

import re

from ._g2p_common import make_ipa_transcriber, syllabify_maximal_onset, transcribe_phrase

PT_WORD_RE = re.compile(r"[A-Za-zÁÀÂÃÉÊÍÓÔÕÚÇáàâãéêíóôõúç]+")
PT_NON_LATIN_RE = re.compile(r"[^\x00-\x7fÁÀÂÃÉÊÍÓÔÕÚÇáàâãéêíóôõúç«»“”‘’—–…·]")
_PT_WORD_RE = PT_WORD_RE
_NON_PT_RE = PT_NON_LATIN_RE

_PT_UNSTRESSED = frozenset({
    "a", "ao", "aos", "as", "com", "da", "das", "de", "do", "dos", "e", "em",
    "lhe", "me", "na", "nas", "no", "nos", "o", "os", "ou", "por", "que",
    "se", "sem", "te", "um", "uma",
})

_VOWELS = frozenset("aeiouáàâãéêíóôõú")
_FRONT = frozenset("eiéêí")
PT_ACCENTED_VOWELS = frozenset("áàâãéêíóôõú")
_ACCENTED = PT_ACCENTED_VOWELS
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

_PT_STATIC_DIGRAPHS: dict[str, tuple[Token, ...]] = {
    "lh": (("ʎ", False, False),),
    "nh": (("ɲ", False, False),),
    "ch": (("ʃ", False, False),),
    "rr": (("ʁ", False, False),),
    "ss": (("s", False, False),),
    "ão": (("ɐ\u0303w", True, True),),
    "õe": (("o\u0303j", True, True),),
    "ãe": (("ɐ\u0303j", True, True),),
}
_PT_VELAR_U: dict[str, str] = {"qu": "k", "gu": "ɡ"}
_PT_FRONT_SOFTENING: dict[str, tuple[str, str]] = {"c": ("s", "k"), "g": ("ʒ", "ɡ")}
_PT_SIMPLE_CONS: dict[str, str] = {"ç": "s", "j": "ʒ", "q": "k"}


def _match_pt_multi(word: str, i: int, n: int) -> tuple[tuple[Token, ...], int] | None:
    if i + 1 >= n:
        return None
    bi = word[i : i + 2]
    if bi in _PT_STATIC_DIGRAPHS:
        return _PT_STATIC_DIGRAPHS[bi], 2
    nxt2 = word[i + 2] if i + 2 < n else ""
    if bi == "xc" and nxt2 in _FRONT:
        return (("s", False, False),), 2
    if bi in _PT_VELAR_U and nxt2 in _VOWELS:
        sym = _PT_VELAR_U[bi]
        emitted: tuple[Token, ...] = ((sym, False, False),) if nxt2 in _FRONT else ((sym, False, False), ("w", False, False))
        return emitted, 2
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


def _match_pt_nasal_vowel(word: str, i: int, n: int) -> Token | None:
    """Match a Portuguese vowel nasalized by syllable-final m/n (excluding nh)."""
    ch = word[i]
    nxt = word[i + 1] if i + 1 < n else ""
    nxt2 = word[i + 2] if i + 2 < n else ""
    if ch not in _NASAL_BASE or nxt not in ("m", "n"):
        return None
    if (nxt == "n" and nxt2 == "h") or (nxt2 != "" and nxt2 in _VOWELS):
        return None
    return (_NASAL_BASE[ch], True, ch in PT_ACCENTED_VOWELS)


def _transcribe_pt_r(i: int, n: int, prev: str) -> str:
    return "ʁ" if (i == 0 or i == n - 1 or prev in ("l", "n", "s")) else "ɾ"


def _tokenize_pt_consonant(word: str, i: int, n: int, prev: str, nxt: str) -> tuple[Token, ...]:
    ch = word[i]
    if ch in _PT_SIMPLE_CONS:
        return ((_PT_SIMPLE_CONS[ch], False, False),)
    if ch in _PT_FRONT_SOFTENING:
        soft, hard = _PT_FRONT_SOFTENING[ch]
        return ((soft if nxt in _FRONT else hard, False, False),)
    if ch == "r":
        return ((_transcribe_pt_r(i, n, prev), False, False),)
    if ch == "s":
        return (("z" if (prev in _VOWELS and nxt in _VOWELS) else "s", False, False),)
    if ch == "x":
        return _transcribe_pt_x(word, i, prev, nxt)
    if ch == "z":
        return (("s" if i == n - 1 else "z", False, False),)
    return ((ch, False, False),)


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
        if ch == "h":
            i += 1
            continue
        if ch in _VOWELS:
            nasal = _match_pt_nasal_vowel(word, i, n)
            if nasal is not None:
                tokens.append(nasal)
                i += 2
                continue
            tokens.append((_VOWEL_IPA[ch], True, ch in PT_ACCENTED_VOWELS))
        else:
            prev = word[i - 1] if i > 0 else ""
            nxt = word[i + 1] if i + 1 < n else ""
            tokens.extend(_tokenize_pt_consonant(word, i, n, prev, nxt))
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


def _pt_cluster_boundary(cons: list[Token], end1: int, _start2: int) -> int:
    if len(cons) == 2 and (cons[0][0], cons[1][0]) in _ONSET_CLUSTERS:
        return end1
    return end1 + 1


def _syllabify_pt(tokens: list[Token]) -> list[list[Token]]:
    return syllabify_maximal_onset(tokens, _group_nuclei_pt(tokens), _pt_cluster_boundary)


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
    return transcribe_phrase(
        text,
        non_script_re=PT_NON_LATIN_RE,
        word_re=PT_WORD_RE,
        transcribe_word=_transcribe_portuguese_word,
    )


portuguese_to_ipa = make_ipa_transcriber(
    _portuguese_to_raw_ipa,
    name="portuguese_to_ipa",
    doc="Transcribe a Portuguese word or phrase into broad phonemic IPA ``/.../``.",
)

"""Deterministic broad phonemic IPA transcription for Spanish (Latin American broad standard)."""

from __future__ import annotations

import re

from ._g2p_common import make_ipa_transcriber, syllabify_maximal_onset, transcribe_phrase

ES_WORD_RE = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+")
ES_NON_LATIN_RE = re.compile(r"[^\x00-\x7fÁÉÍÓÚÜÑáéíóúüñ¿¡«»“”‘’—–…·]")
_ES_WORD_RE = ES_WORD_RE
_NON_LATIN_LETTER_RE = ES_NON_LATIN_RE

_ES_UNSTRESSED_MONOSYLLABLES = frozenset({
    "a", "al", "con", "de", "del", "e", "el", "en", "la", "las", "le", "les",
    "lo", "los", "mas", "me", "mi", "mis", "ni", "nos", "o", "os", "por",
    "que", "se", "si", "sin", "su", "sus", "te", "tu", "tus", "u", "un", "y",
})

_STRONG_VOWELS = frozenset("aeoáéóíú")
_WEAK_VOWELS = frozenset("iuü")
_ALL_VOWELS = _STRONG_VOWELS | _WEAK_VOWELS
ES_ACCENTED_VOWELS = frozenset("áéíóú")
_ACCENTED_VOWELS = ES_ACCENTED_VOWELS
_FRONT_VOWELS = frozenset("eiéí")
_ACCENT_TO_BASE = {"á": "a", "é": "e", "í": "i", "ó": "o", "ú": "u", "ü": "u"}

_ONSET_CLUSTERS = frozenset({
    ("p", "ɾ"), ("b", "ɾ"), ("f", "ɾ"), ("t", "ɾ"), ("d", "ɾ"), ("k", "ɾ"), ("ɡ", "ɾ"),
    ("p", "l"), ("b", "l"), ("f", "l"), ("k", "l"), ("ɡ", "l"), ("t", "l"),
})
_MENTE_STEM_ENDINGS = frozenset("aelrzns")
_SIMPLE_CONS_MAP = {"ñ": "ɲ", "j": "x", "z": "s", "b": "b", "v": "b"}

Token = tuple[str, bool, bool]  # (symbol, is_vowel, is_accented)

_DIGRAPH_TOKENS: dict[str, str] = {
    "ch": "tʃ",
    "ll": "ʝ",
    "rr": "r",
}

_VELAR_U_FRONT: dict[str, tuple[Token, ...]] = {
    "qu": (("k", False, False),),
    "gu": (("ɡ", False, False),),
    "gü": (("ɡ", False, False), ("u", True, False)),
}

_FRONT_SOFTENING: dict[str, tuple[str, str]] = {
    "c": ("s", "k"),
    "g": ("x", "ɡ"),
}


def _match_es_digraph(word: str, i: int, n: int) -> tuple[tuple[Token, ...], int] | None:
    """Match a Spanish two-character digraph at ``word[i:i+2]``, if any."""
    if i + 1 >= n:
        return None
    pair = word[i : i + 2]
    if pair in _DIGRAPH_TOKENS:
        return ((_DIGRAPH_TOKENS[pair], False, False),), 2
    if pair in _VELAR_U_FRONT and i + 2 < n and word[i + 2] in _FRONT_VOWELS:
        return _VELAR_U_FRONT[pair], 2
    return None


def _tokenize_es_consonant(ch: str, i: int, nxt: str, tokens: list[Token]) -> tuple[Token, ...]:
    """Convert a single Spanish consonant grapheme into phoneme tokens."""
    if ch in _FRONT_SOFTENING:
        soft, hard = _FRONT_SOFTENING[ch]
        return ((soft if nxt in _FRONT_VOWELS else hard, False, False),)
    if ch == "r":
        prev_sym = tokens[-1][0] if tokens else ""
        sym = "r" if (i == 0 or prev_sym in ("l", "n", "s")) else "ɾ"
        return ((sym, False, False),)
    if ch == "x":
        return (("s", False, False),) if i == 0 else (("k", False, False), ("s", False, False))
    return ((_SIMPLE_CONS_MAP.get(ch, ch), False, False),)


def _tokenize_es_char(word: str, i: int, tokens: list[Token]) -> tuple[Token, ...]:
    """Convert a single Spanish grapheme at ``word[i]`` into zero or more phoneme tokens."""
    ch = word[i]
    nxt = word[i + 1] if i + 1 < len(word) else ""

    if ch == "h":
        return ()
    if ch == "y":
        return (("ʝ", False, False),) if (nxt and nxt in _ALL_VOWELS) else (("i", True, False),)
    if ch in _ALL_VOWELS:
        return ((ch, True, ch in _ACCENTED_VOWELS),)
    return _tokenize_es_consonant(ch, i, nxt, tokens)


def _to_phoneme_tokens(word: str) -> list[Token]:
    """Convert a lowercased Spanish word into ``(symbol, is_vowel, is_accented)`` tokens."""
    n = len(word)
    tokens: list[Token] = []
    i = 0
    while i < n:
        digraph = _match_es_digraph(word, i, n)
        if digraph is not None:
            emitted, step = digraph
            tokens.extend(emitted)
            i += step
        else:
            tokens.extend(_tokenize_es_char(word, i, tokens))
            i += 1
    return tokens


def _is_es_triphthong(tokens: list[Token], i: int) -> bool:
    return (
        i + 2 < len(tokens)
        and tokens[i + 1][1]
        and tokens[i + 2][1]
        and tokens[i][0] in _WEAK_VOWELS
        and tokens[i + 1][0] in _STRONG_VOWELS
        and tokens[i + 2][0] in _WEAK_VOWELS
    )


def _is_es_diphthong(tokens: list[Token], i: int) -> bool:
    return (
        i + 1 < len(tokens)
        and tokens[i + 1][1]
        and not (tokens[i][0] in _STRONG_VOWELS and tokens[i + 1][0] in _STRONG_VOWELS)
    )


def _group_nuclei(tokens: list[Token]) -> list[tuple[int, int]]:
    """Find ``(start, end)`` spans of vowel nuclei (single vowels, diphthongs, triphthongs)."""
    n = len(tokens)
    nuclei: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if not tokens[i][1]:
            i += 1
            continue
        step = 3 if _is_es_triphthong(tokens, i) else (2 if _is_es_diphthong(tokens, i) else 1)
        nuclei.append((i, i + step))
        i += step
    return nuclei


def _es_cluster_boundary(cons: list[Token], _end1: int, start2: int) -> int:
    return start2 - 2 if (cons[-2][0], cons[-1][0]) in _ONSET_CLUSTERS else start2 - 1


def _syllabify(tokens: list[Token]) -> list[list[Token]]:
    """Split phoneme tokens into Spanish syllables using the Maximal Onset Principle."""
    return syllabify_maximal_onset(tokens, _group_nuclei(tokens), _es_cluster_boundary)


def _glide_positions(syllable: list[Token], *, word: str) -> set[int]:
    """Return token indices within ``syllable`` whose weak vowels render as glides."""
    v_idx = [idx for idx, tok in enumerate(syllable) if tok[1]]
    if len(v_idx) == 3:
        return {v_idx[0], v_idx[2]}
    if len(v_idx) != 2:
        return set()
    v0, v1 = syllable[v_idx[0]][0], syllable[v_idx[1]][0]
    if v0 in _WEAK_VOWELS and v1 in _STRONG_VOWELS:
        return {v_idx[0]}
    if v0 in _STRONG_VOWELS and v1 in _WEAK_VOWELS:
        return {v_idx[1]}
    if word.endswith("uy") and v0 == "u" and v1 == "i":
        return {v_idx[1]}
    return {v_idx[0]}


def _render_syllable(syllable: list[Token], *, word: str) -> str:
    """Render a syllable's tokens into broad IPA, turning diphthong weak vowels into glides."""
    glide_pos = _glide_positions(syllable, word=word)
    parts: list[str] = []
    for idx, (sym, is_v, _) in enumerate(syllable):
        if is_v:
            base = _ACCENT_TO_BASE.get(sym, sym)
            parts.append(("j" if base == "i" else "w") if idx in glide_pos else base)
        else:
            parts.append(sym)
    return "".join(parts)


def _stressed_syllable_index(word: str, syllables: list[list[Token]]) -> int:
    """Return the 0-based index of the stressed syllable in a Spanish word."""
    if len(syllables) <= 1:
        return 0
    for idx, syl in enumerate(syllables):
        if any(is_acc for _, _, is_acc in syl):
            return idx
    if word[-1] in "aeiouns":
        return len(syllables) - 2
    return len(syllables) - 1


def _transcribe_mente_word(word: str) -> str | None:
    if len(word) <= 5 or not word.endswith("mente"):
        return None
    base = word[:-5]
    base_syls = _syllabify(_to_phoneme_tokens(base))
    has_accent = any(ch in ES_ACCENTED_VOWELS for ch in base)
    if not (has_accent or (len(base_syls) >= 2 and base[-1] in _MENTE_STEM_ENDINGS)):
        return None
    base_stress = _stressed_syllable_index(base, base_syls)
    base_parts = [_render_syllable(s, word=base) for s in base_syls]
    base_parts[base_stress] = "ˌ" + base_parts[base_stress]
    return "".join(base_parts) + "ˈmente"


def _transcribe_spanish_word(word: str) -> str:
    """Transcribe a single lowercased Spanish word into broad IPA (without slashes)."""
    if word == "y":
        return "i"
    mente = _transcribe_mente_word(word)
    if mente is not None:
        return mente
    syllables = _syllabify(_to_phoneme_tokens(word))
    if not syllables:
        return ""
    rendered = [_render_syllable(s, word=word) for s in syllables]
    if len(rendered) == 1 and word in _ES_UNSTRESSED_MONOSYLLABLES:
        return rendered[0]
    stress_idx = _stressed_syllable_index(word, syllables)
    rendered[stress_idx] = "ˈ" + rendered[stress_idx]
    return "".join(rendered)


def _spanish_to_raw_ipa(text: str | None) -> str | None:
    """Transcribe a Spanish word or phrase into raw ``/.../`` IPA without re-normalizing."""
    return transcribe_phrase(
        text,
        non_script_re=ES_NON_LATIN_RE,
        word_re=ES_WORD_RE,
        transcribe_word=_transcribe_spanish_word,
    )


spanish_to_ipa = make_ipa_transcriber(
    _spanish_to_raw_ipa,
    name="spanish_to_ipa",
    doc=(
        "Transcribe a Spanish word or phrase into broad phonemic IPA ``/.../``.\n\n"
        "Returns ``None`` if ``text`` is empty, contains no transcribable Spanish\n"
        "words, or contains non-Latin script characters."
    ),
)

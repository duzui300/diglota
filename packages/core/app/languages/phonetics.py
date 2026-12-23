"""Phonetic transcription and IPA normalization utilities.

Provides:
- ``spanish_to_ipa(text)``: deterministic broad phonemic IPA transcription for
  Spanish words and phrases (Latin American broad standard).
- ``french_to_ipa(text)``: deterministic broad phonemic IPA transcription for
  French words and phrases (Standard Metropolitan French).
- ``deterministic_ipa(text, lang_code)``: shared dispatcher returning
  normalized ``/.../`` IPA for supported languages (``es``, ``fr``).
- ``normalize_ipa(raw)``: validates and normalizes IPA strings into ``/.../``
  form, rejecting English respellings, prose explanations, and garbage.
"""

from __future__ import annotations

import functools
import re
import unicodedata

# --------------------------------------------------------------------------- #
# IPA sanitizer / validator
# --------------------------------------------------------------------------- #

_MAX_IPA_LEN = 120
_MAX_IPA_WORDS = 12

_EXTRA_IPA_CHARS = frozenset("æçðøħŋœβθχʎ. ‿|‖")

_PROSE_WORDS = frozenset({
    "applicable", "english", "french", "ipa", "like", "none", "note",
    "pronounced", "pronunciation", "rhymes", "silent", "similar", "sounds",
    "spanish", "stress", "stressed", "syllable", "syllables", "unknown",
})

_NON_ASCII_RE = re.compile(r"[^\x00-\x7f]")
_HAS_PHONETIC_LETTER_RE = re.compile(r"[a-z\u0250-\u02af\u1d00-\u1dbfæçðøħŋœβθχʎ]")
_VALID_IPA_RE = re.compile(
    rf"[a-z\u0250-\u02ff\u0300-\u036f\u1d00-\u1dbf{re.escape(''.join(sorted(_EXTRA_IPA_CHARS)))}]+"
)


def _is_valid_ipa_char(ch: str) -> bool:
    code = ord(ch)
    return (
        (0x61 <= code <= 0x7A)          # a-z
        or (0x0250 <= code <= 0x02FF)   # IPA Extensions + Spacing Modifier Letters
        or (0x0300 <= code <= 0x036F)   # Combining Diacritical Marks
        or (0x1D00 <= code <= 0x1DBF)   # Phonetic Extensions
        or ch in _EXTRA_IPA_CHARS
    )


def normalize_ipa(raw: str | None) -> str | None:
    """Validate and normalize a raw IPA string into ``/.../`` form.

    Accepts ``/.../``, ``[...]``, or bare valid IPA. Returns ``None`` when the
    input is empty, contains uppercase ASCII English respellings (e.g.
    ``ah-BLAR``), hyphens, digits, prose explanations, or invalid characters.
    """
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None

    if (text.startswith("/") and text.endswith("/")) or (text.startswith("[") and text.endswith("]")):
        text = text[1:-1].strip()

    text = " ".join(text.split())
    if not text or len(text) > _MAX_IPA_LEN:
        return None
    if _VALID_IPA_RE.fullmatch(text) is None:
        return None
    if not _HAS_PHONETIC_LETTER_RE.search(text):
        return None

    words = text.split(" ")
    if len(words) > _MAX_IPA_WORDS or any(w in _PROSE_WORDS for w in words):
        return None
    if len(words) > 6 and not _NON_ASCII_RE.search(text):
        return None

    return f"/{text}/"


# --------------------------------------------------------------------------- #
# Deterministic Spanish broad IPA transcriber
# --------------------------------------------------------------------------- #

_ES_WORD_RE = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+")
_NON_LATIN_LETTER_RE = re.compile(r"[^\x00-\x7fÁÉÍÓÚÜÑáéíóúüñ¿¡«»“”‘’—–…·]")

_ES_UNSTRESSED_MONOSYLLABLES = frozenset({
    "a", "al", "con", "de", "del", "e", "el", "en", "la", "las", "le", "les",
    "lo", "los", "mas", "me", "mi", "mis", "ni", "nos", "o", "os", "por",
    "que", "se", "si", "sin", "su", "sus", "te", "tu", "tus", "u", "un", "y",
})

_STRONG_VOWELS = frozenset("aeoáéóíú")
_WEAK_VOWELS = frozenset("iuü")
_ALL_VOWELS = _STRONG_VOWELS | _WEAK_VOWELS
_ACCENTED_VOWELS = frozenset("áéíóú")
_ACCENT_TO_BASE = {"á": "a", "é": "e", "í": "i", "ó": "o", "ú": "u", "ü": "u"}

_ONSET_CLUSTERS = frozenset({
    ("p", "ɾ"), ("b", "ɾ"), ("f", "ɾ"), ("t", "ɾ"), ("d", "ɾ"), ("k", "ɾ"), ("ɡ", "ɾ"),
    ("p", "l"), ("b", "l"), ("f", "l"), ("k", "l"), ("ɡ", "l"), ("t", "l"),
})
_MENTE_STEM_ENDINGS = frozenset("aelrzns")
_SIMPLE_CONS_MAP = {"ñ": "ɲ", "j": "x", "z": "s", "b": "b", "v": "b"}

Token = tuple[str, bool, bool]  # (symbol, is_vowel, is_accented)


def _to_phoneme_tokens(word: str) -> list[Token]:
    """Convert a lowercased Spanish word into ``(symbol, is_vowel, is_accented)`` tokens."""
    n = len(word)
    tokens: list[Token] = []
    i = 0
    while i < n:
        ch = word[i]
        nxt = word[i + 1] if i + 1 < n else ""
        nxt2 = word[i + 2] if i + 2 < n else ""

        if ch == "c" and nxt == "h":
            tokens.append(("tʃ", False, False))
            i += 2
        elif ch == "l" and nxt == "l":
            tokens.append(("ʝ", False, False))
            i += 2
        elif ch == "r" and nxt == "r":
            tokens.append(("r", False, False))
            i += 2
        elif ch == "q" and nxt == "u" and nxt2 in "eiéí":
            tokens.append(("k", False, False))
            i += 2
        elif ch == "g" and nxt == "u" and nxt2 in "eiéí":
            tokens.append(("ɡ", False, False))
            i += 2
        elif ch == "g" and nxt == "ü" and nxt2 in "eiéí":
            tokens.append(("ɡ", False, False))
            tokens.append(("u", True, False))
            i += 2
        elif ch == "h":
            i += 1
        elif ch == "c":
            tokens.append(("s" if nxt in "eiéí" else "k", False, False))
            i += 1
        elif ch == "g":
            tokens.append(("x" if nxt in "eiéí" else "ɡ", False, False))
            i += 1
        elif ch == "r":
            prev_sym = tokens[-1][0] if tokens else ""
            tokens.append(("r" if (i == 0 or prev_sym in ("l", "n", "s")) else "ɾ", False, False))
            i += 1
        elif ch == "x":
            if i == 0:
                tokens.append(("s", False, False))
            else:
                tokens.append(("k", False, False))
                tokens.append(("s", False, False))
            i += 1
        elif ch == "y":
            if nxt and nxt in _ALL_VOWELS:
                tokens.append(("ʝ", False, False))
            else:
                tokens.append(("i", True, False))
            i += 1
        elif ch in _ALL_VOWELS:
            tokens.append((ch, True, ch in _ACCENTED_VOWELS))
            i += 1
        else:
            tokens.append((_SIMPLE_CONS_MAP.get(ch, ch), False, False))
            i += 1
    return tokens


def _group_nuclei(tokens: list[Token]) -> list[tuple[int, int]]:
    """Find ``(start, end)`` spans of vowel nuclei (single vowels, diphthongs, triphthongs)."""
    n = len(tokens)
    nuclei: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if not tokens[i][1]:
            i += 1
            continue
        if (
            i + 2 < n
            and tokens[i + 1][1]
            and tokens[i + 2][1]
            and tokens[i][0] in _WEAK_VOWELS
            and tokens[i + 1][0] in _STRONG_VOWELS
            and tokens[i + 2][0] in _WEAK_VOWELS
        ):
            nuclei.append((i, i + 3))
            i += 3
        elif (
            i + 1 < n
            and tokens[i + 1][1]
            and not (tokens[i][0] in _STRONG_VOWELS and tokens[i + 1][0] in _STRONG_VOWELS)
        ):
            nuclei.append((i, i + 2))
            i += 2
        else:
            nuclei.append((i, i + 1))
            i += 1
    return nuclei


def _syllabify(tokens: list[Token]) -> list[list[Token]]:
    """Split phoneme tokens into Spanish syllables using the Maximal Onset Principle."""
    nuclei = _group_nuclei(tokens)
    if not nuclei:
        return [tokens] if tokens else []

    boundaries: list[int] = [0]
    for idx in range(len(nuclei) - 1):
        _, end1 = nuclei[idx]
        start2, _ = nuclei[idx + 1]
        cons = tokens[end1:start2]
        c_len = len(cons)
        if c_len <= 1:
            boundaries.append(end1)
        elif c_len == 2:
            boundaries.append(end1 if (cons[0][0], cons[1][0]) in _ONSET_CLUSTERS else end1 + 1)
        elif c_len == 3:
            boundaries.append(end1 + 1 if (cons[1][0], cons[2][0]) in _ONSET_CLUSTERS else end1 + 2)
        else:
            boundaries.append(start2 - 2 if (cons[-2][0], cons[-1][0]) in _ONSET_CLUSTERS else start2 - 1)
    boundaries.append(len(tokens))
    return [tokens[boundaries[k] : boundaries[k + 1]] for k in range(len(boundaries) - 1)]


def _render_syllable(syllable: list[Token], *, word: str) -> str:
    """Render a syllable's tokens into broad IPA, turning diphthong weak vowels into glides."""
    v_idx = [idx for idx, tok in enumerate(syllable) if tok[1]]
    glide_pos: set[int] = set()
    if len(v_idx) == 3:
        glide_pos.update((v_idx[0], v_idx[2]))
    elif len(v_idx) == 2:
        v0, v1 = syllable[v_idx[0]][0], syllable[v_idx[1]][0]
        if v0 in _WEAK_VOWELS and v1 in _STRONG_VOWELS:
            glide_pos.add(v_idx[0])
        elif v0 in _STRONG_VOWELS and v1 in _WEAK_VOWELS:
            glide_pos.add(v_idx[1])
        elif word.endswith("uy") and v0 == "u" and v1 == "i":
            glide_pos.add(v_idx[1])
        else:
            glide_pos.add(v_idx[0])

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


def _transcribe_spanish_word(word: str) -> str:
    """Transcribe a single lowercased Spanish word into broad IPA (without slashes)."""
    if word == "y":
        return "i"

    if len(word) > 5 and word.endswith("mente"):
        base = word[:-5]
        base_syls = _syllabify(_to_phoneme_tokens(base))
        if any(ch in _ACCENTED_VOWELS for ch in base) or (len(base_syls) >= 2 and base[-1] in _MENTE_STEM_ENDINGS):
            base_stress = _stressed_syllable_index(base, base_syls)
            base_parts = [_render_syllable(s, word=base) for s in base_syls]
            base_parts[base_stress] = "ˌ" + base_parts[base_stress]
            return "".join(base_parts) + "ˈmente"

    syllables = _syllabify(_to_phoneme_tokens(word))
    if not syllables:
        return ""
    rendered = [_render_syllable(s, word=word) for s in syllables]
    if len(rendered) == 1 and word in _ES_UNSTRESSED_MONOSYLLABLES:
        return rendered[0]
    stress_idx = _stressed_syllable_index(word, syllables)
    rendered[stress_idx] = "ˈ" + rendered[stress_idx]
    return "".join(rendered)


def spanish_to_ipa(text: str | None) -> str | None:
    """Transcribe a Spanish word or phrase into broad phonemic IPA ``/.../``.

    Returns ``None`` if ``text`` is empty, contains no transcribable Spanish
    words, or contains non-Latin script characters.
    """
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _NON_LATIN_LETTER_RE.search(normalized):
        return None
    words = _ES_WORD_RE.findall(normalized.lower())
    if not words:
        return None
    transcribed = [t for w in words if (t := _transcribe_spanish_word(w))]
    return normalize_ipa(f"/{' '.join(transcribed)}/") if transcribed else None



from .phonetics_fr import french_to_ipa  # noqa: E402

_MAX_CACHEABLE_INPUT_LEN = 256


@functools.lru_cache(maxsize=8192)
def _deterministic_ipa_cached(text: str, lang_code: str) -> str | None:
    if lang_code == "es":
        return spanish_to_ipa(text)
    if lang_code == "fr":
        return french_to_ipa(text)
    return None


def deterministic_ipa(text: str | None, lang_code: str | None) -> str | None:
    """Return deterministic normalized ``/.../`` IPA for supported languages."""
    if not text or not isinstance(text, str) or not lang_code or not isinstance(lang_code, str):
        return None
    code = lang_code.strip().lower()
    if code not in ("es", "fr"):
        return None
    if len(text) > _MAX_CACHEABLE_INPUT_LEN:
        return spanish_to_ipa(text) if code == "es" else french_to_ipa(text)
    return _deterministic_ipa_cached(text, code)


def resolve_surface_ipa(
    raw_ipa: str | None,
    *,
    term: str,
    target_code: str,
    allow_fallback: bool = True,
) -> str | None:
    """Normalize ``raw_ipa`` and optionally fall back to deterministic surface IPA."""
    normalized = normalize_ipa(raw_ipa if isinstance(raw_ipa, str) else None)
    if normalized:
        return normalized
    if allow_fallback:
        return deterministic_ipa(term, target_code)
    return None

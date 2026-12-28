"""IPA string validation and normalization utilities."""

from __future__ import annotations

import re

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
_NASAL_VOWEL_DECOMP = str.maketrans({
    "ã": "a\u0303",
    "ẽ": "e\u0303",
    "ĩ": "i\u0303",
    "õ": "o\u0303",
    "ũ": "u\u0303",
})


def _is_valid_ipa_char(ch: str) -> bool:
    code = ord(ch)
    return (
        (0x61 <= code <= 0x7A)          # a-z
        or (0x0250 <= code <= 0x02FF)   # IPA Extensions + Spacing Modifier Letters
        or (0x0300 <= code <= 0x036F)   # Combining Diacritical Marks
        or (0x1D00 <= code <= 0x1DBF)   # Phonetic Extensions
        or ch in _EXTRA_IPA_CHARS
    )


def _strip_ipa_delimiters(text: str) -> str:
    """Strip surrounding ``/.../`` or ``[...]`` delimiters and normalize whitespace."""
    if (text.startswith("/") and text.endswith("/")) or (text.startswith("[") and text.endswith("]")):
        text = text[1:-1].strip()
    return " ".join(text.split())


def _is_valid_ipa_words(text: str) -> bool:
    """Reject overly long or prose-like space-separated token sequences."""
    words = text.split(" ")
    if len(words) > _MAX_IPA_WORDS or any(w in _PROSE_WORDS for w in words):
        return False
    if len(words) > 6 and not _NON_ASCII_RE.search(text):
        return False
    return True


def normalize_ipa(raw: str | None) -> str | None:
    """Validate and normalize a raw IPA string into ``/.../`` form.

    Accepts ``/.../``, ``[...]``, or bare valid IPA. Returns ``None`` when the
    input is empty, contains uppercase ASCII English respellings (e.g.
    ``ah-BLAR``), hyphens, digits, prose explanations, or invalid characters.
    """
    if not raw or not isinstance(raw, str):
        return None
    stripped = raw.strip()
    if not stripped:
        return None

    text = _strip_ipa_delimiters(stripped).translate(_NASAL_VOWEL_DECOMP)
    if not text or len(text) > _MAX_IPA_LEN:
        return None
    if _VALID_IPA_RE.fullmatch(text) is None or not _HAS_PHONETIC_LETTER_RE.search(text):
        return None
    if not _is_valid_ipa_words(text):
        return None

    return f"/{text}/"

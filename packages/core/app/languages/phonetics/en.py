"""Offline General American IPA transcription for English backed by CMUdict."""

from __future__ import annotations

import re

from ._g2p_common import make_ipa_transcriber, match_prefix_table, transcribe_phrase
from .en_data import load_en_ipa_table

EN_WORD_RE = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?'?")
EN_NON_LATIN_RE = re.compile(r"[^\x00-\x7f'’“”\"—–…·-]")
_EN_WORD_RE = EN_WORD_RE
_EN_NON_LATIN_RE = EN_NON_LATIN_RE

# Proper nouns missing from CMUdict whose English pronunciation is non-obvious under generic G2P.
_EN_PROPER_NOUN_IPA: dict[str, str] = {
    "busan": "buˈsɑn",
    "hangzhou": "hɑŋˈdʒoʊ",
}

_SIBILANT_FINALS = ("tʃ", "dʒ", "s", "z", "ʃ", "ʒ")
_VOICELESS_OBSTRUENTS = ("p", "t", "k", "f", "θ")
_VOICELESS_ED = ("p", "k", "f", "θ", "s", "ʃ", "tʃ")
_DOUBLED_CONSONANTS = frozenset("bdfglmnprstz")

# (suffix, min_word_len, ipa_suffix, restore_e, collapse_double)
_DERIVATIONAL_SPECS: tuple[tuple[str, int, str, bool, bool], ...] = (
    ("ly", 5, "li", False, False),
    ("ness", 7, "nəs", False, False),
    ("ment", 7, "mənt", False, False),
    ("ful", 6, "fəl", False, False),
    ("less", 7, "ləs", False, False),
    ("able", 7, "əbəl", True, True),
    ("ible", 7, "əbəl", True, False),
    ("ship", 7, "ʃɪp", False, False),
    ("hood", 7, "hʊd", False, False),
    ("wards", 8, "wɚdz", False, False),
    ("ward", 7, "wɚd", False, False),
    ("like", 7, "laɪk", False, False),
    ("wise", 7, "waɪz", False, False),
    ("ish", 6, "ɪʃ", True, True),
    ("ist", 6, "ɪst", True, False),
    ("ism", 6, "ɪzəm", True, False),
    ("ize", 6, "aɪz", True, False),
    ("ise", 6, "aɪz", True, False),
    ("er", 5, "ɚ", True, True),
    ("est", 6, "ɪst", True, True),
)

_EN_PREFIX_SPECS: tuple[tuple[str, str], ...] = (
    ("counter", "ˌkaʊntɚ"), ("super", "ˌsupɚ"), ("inter", "ˌɪntɚ"),
    ("under", "ˌʌndɚ"), ("multi", "ˌmʌlti"), ("micro", "ˌmaɪkɹoʊ"),
    ("macro", "ˌmækɹoʊ"), ("hyper", "ˌhaɪpɚ"), ("ultra", "ˌʌltɹə"),
    ("trans", "tɹæns"), ("over", "ˌoʊvɚ"), ("anti", "ˌænti"),
    ("auto", "ˌɔtoʊ"), ("semi", "ˌsɛmi"), ("post", "ˌpoʊst"),
    ("self", "ˌsɛlf"), ("tele", "ˌtɛlə"), ("mono", "ˌmɑnoʊ"),
    ("poly", "ˌpɑli"), ("sub", "sʌb"), ("non", "nɑn"), ("mis", "mɪs"),
    ("dis", "dɪs"), ("pre", "pɹi"), ("out", "aʊt"), ("bio", "ˌbaɪoʊ"),
    ("geo", "ˌdʒioʊ"), ("un", "ʌn"), ("re", "ɹi"), ("co", "koʊ"),
)

_EN_VOWELS = frozenset("aeiouy")
_EN_IMPOSSIBLE_BIGRAMS = (
    "qw", "xyz", "zx", "qz", "jq", "vx", "bx", "cx", "fx", "gx",
    "hx", "jx", "kx", "mx", "px", "qx", "sx", "tx", "wx", "yx", "zzy",
)
_EN_G2P_MULTI: tuple[tuple[str, str], ...] = (
    ("tion", "ʃən"), ("sion", "ʒən"), ("ough", "oʊ"), ("igh", "aɪ"),
    ("tch", "tʃ"), ("dge", "dʒ"), ("sch", "sk"), ("ch", "tʃ"),
    ("sh", "ʃ"), ("th", "θ"), ("ph", "f"), ("wh", "w"), ("qu", "kw"),
    ("ck", "k"), ("ng", "ŋ"), ("ee", "i"), ("ea", "i"), ("oo", "u"),
    ("ou", "aʊ"), ("ow", "oʊ"), ("oi", "ɔɪ"), ("oy", "ɔɪ"),
    ("ai", "eɪ"), ("ay", "eɪ"), ("au", "ɔ"), ("aw", "ɔ"),
    ("ar", "ɑɹ"), ("er", "ɚ"), ("ir", "ɝ"), ("ur", "ɝ"), ("or", "ɔɹ"),
)
_EN_SHORT_VOWEL = {"a": "æ", "e": "ɛ", "i": "ɪ", "o": "ɑ", "u": "ʌ", "y": "i"}
_EN_LONG_VOWEL = {"a": "eɪ", "e": "i", "i": "aɪ", "o": "oʊ", "u": "ju", "y": "aɪ"}
_EN_SIMPLE_CONS = {"g": "ɡ", "j": "dʒ", "q": "k", "r": "ɹ", "x": "ks"}


def _is_plausible_english_word(word: str) -> bool:
    """Reject non-English orthographic gibberish (e.g. keyboard mashes) in G2P fallback."""
    if len(word) < 2 or not word.isalpha():
        return False
    if not any(ch in _EN_VOWELS for ch in word):
        return False
    if any(bad in word for bad in _EN_IMPOSSIBLE_BIGRAMS):
        return False
    for idx, ch in enumerate(word):
        if ch == "q" and (idx + 1 >= len(word) or word[idx + 1] != "u"):
            return False
    return True


_EN_FRONT_SOFTENING: dict[str, tuple[str, str]] = {"c": ("s", "k"), "g": ("dʒ", "ɡ")}


def _transcribe_en_g2p_single(word: str, i: int, n: int, nxt: str) -> str:
    ch = word[i]
    if ch in _EN_VOWELS:
        # Silent-e lengthening (VCe at end of word)
        if i + 2 == n - 1 and nxt not in _EN_VOWELS and word[i + 2] == "e":
            return _EN_LONG_VOWEL[ch]
        return "j" if (ch == "y" and i == 0) else _EN_SHORT_VOWEL[ch]
    if ch in _EN_FRONT_SOFTENING:
        soft, hard = _EN_FRONT_SOFTENING[ch]
        return soft if nxt in "eiy" else hard
    return _EN_SIMPLE_CONS.get(ch, ch)


def _is_en_silent_final_e(word: str, i: int, n: int) -> bool:
    return i == n - 1 and word[i] == "e" and i >= 2 and any(c in _EN_VOWELS for c in word[:i])


def _english_g2p_fallback(word: str) -> str | None:
    """Deterministic broad General American G2P fallback for regular OOV English words."""
    if not _is_plausible_english_word(word):
        return None
    n = len(word)
    out: list[str] = []
    i = 0
    while i < n:
        if _is_en_silent_final_e(word, i, n):
            break
        rem = word[i:]
        if i == 0 and rem.startswith(("kn", "wr")):
            out.append("n" if word[i] == "k" else "ɹ")
            i += 2
            continue
        multi = match_prefix_table(rem, _EN_G2P_MULTI)
        if multi is not None:
            out.append(multi[0])
            i += multi[1]
            continue
        nxt = word[i + 1] if i + 1 < n else ""
        if nxt != word[i] or word[i] in _EN_VOWELS:
            out.append(_transcribe_en_g2p_single(word, i, n, nxt))
        i += 1
    return "".join(out) or None


def _lookup_prefix(word: str, table: dict[str, str]) -> str | None:
    for pref, pref_ipa in _EN_PREFIX_SPECS:
        if word.startswith(pref) and len(word) - len(pref) >= 3:
            rest = word[len(pref) :]
            base = _lookup_english_word(rest, table, allow_fallback=False)
            if base:
                return pref_ipa + base
    return None


def _lookup_compound(word: str, table: dict[str, str]) -> str | None:
    if len(word) < 6 or not word.isalpha():
        return None
    for split in range(3, len(word) - 2):
        left = table.get(word[:split])
        if left:
            right = table.get(word[split:])
            if right:
                return left + right
    return None


def _stem_candidates(
    stem: str,
    *,
    restore_e: bool = False,
    collapse_double: bool = False,
    restore_i_to_y: bool = False,
    restore_y_to_ie: bool = False,
) -> list[str]:
    """Generate ordered orthographic base-stem candidates for English suffix stripping."""
    candidates = [stem]
    if restore_e:
        candidates.append(stem + "e")
    if (
        collapse_double
        and len(stem) >= 3
        and stem[-1] == stem[-2]
        and stem[-1] in _DOUBLED_CONSONANTS
    ):
        candidates.append(stem[:-1])
    if restore_i_to_y and stem.endswith("i"):
        candidates.append(stem[:-1] + "y")
    if restore_y_to_ie and stem.endswith("y"):
        candidates.append(stem[:-1] + "ie")
    return candidates


def _append_s_allomorph(base_ipa: str) -> str:
    if base_ipa.endswith(_SIBILANT_FINALS):
        return base_ipa + "ɪz"
    if base_ipa.endswith(_VOICELESS_OBSTRUENTS):
        return base_ipa + "s"
    return base_ipa + "z"


def _append_ed_allomorph(base_ipa: str) -> str:
    if base_ipa.endswith(("t", "d")):
        return base_ipa + "ɪd"
    if base_ipa.endswith(_VOICELESS_ED):
        return base_ipa + "t"
    return base_ipa + "d"


def _lookup_s_inflection(word: str, table: dict[str, str]) -> str | None:
    if len(word) <= 3 or not word.endswith("s") or word.endswith("ss"):
        return None
    if word.endswith("ies") and len(word) > 4:
        base = table.get(word[:-3] + "y")
        if base:
            return base + "z"
    if word.endswith("es") and len(word) > 3:
        base = table.get(word[:-2])
        if base:
            return _append_s_allomorph(base)
    base = table.get(word[:-1])
    if base:
        return _append_s_allomorph(base)
    return None


def _lookup_ed_inflection(word: str, table: dict[str, str]) -> str | None:
    if len(word) <= 4 or not word.endswith("ed"):
        return None
    if word.endswith("ied") and len(word) > 4:
        base = table.get(word[:-3] + "y")
        if base:
            return base + "d"
    for cand in _stem_candidates(word[:-2], restore_e=True, collapse_double=True):
        base = table.get(cand)
        if base:
            return _append_ed_allomorph(base)
    return None


def _lookup_ing_inflection(word: str, table: dict[str, str]) -> str | None:
    if len(word) <= 5 or not word.endswith("ing"):
        return None
    for cand in _stem_candidates(
        word[:-3],
        restore_e=True,
        collapse_double=True,
        restore_y_to_ie=True,
    ):
        base = table.get(cand)
        if base:
            return base + "ɪŋ"
    return None


def _lookup_derivational(word: str, table: dict[str, str]) -> str | None:
    for suffix, min_len, ipa_suffix, restore_e, collapse_double in _DERIVATIONAL_SPECS:
        if len(word) >= min_len and word.endswith(suffix):
            stem = word[: -len(suffix)]
            for cand in _stem_candidates(
                stem,
                restore_e=restore_e,
                collapse_double=collapse_double,
                restore_i_to_y=True,
            ):
                if base := table.get(cand):
                    return base + ipa_suffix
    return None


def _lookup_possessive(
    normalized: str,
    table: dict[str, str],
    *,
    allow_fallback: bool,
) -> tuple[str | None, bool]:
    """Handle possessive forms: residents' -> residents, friend's -> friend + s-allomorph."""
    if normalized.endswith("'") and len(normalized) > 1:
        return _lookup_english_word(normalized[:-1], table, allow_fallback=allow_fallback), True
    if normalized.endswith("'s") and len(normalized) > 2:
        base = _lookup_english_word(normalized[:-2], table, allow_fallback=allow_fallback)
        return (_append_s_allomorph(base) if base else None), True
    return None, False


def _lookup_english_word(
    word: str,
    table: dict[str, str],
    *,
    allow_fallback: bool = True,
) -> str | None:
    normalized = word.replace("’", "'")
    direct = table.get(normalized) or _EN_PROPER_NOUN_IPA.get(normalized)
    if direct is not None:
        return direct

    possessive, is_possessive = _lookup_possessive(normalized, table, allow_fallback=allow_fallback)
    if is_possessive:
        return possessive

    morph = (
        _lookup_s_inflection(normalized, table)
        or _lookup_ed_inflection(normalized, table)
        or _lookup_ing_inflection(normalized, table)
        or _lookup_derivational(normalized, table)
    )
    if morph or not allow_fallback:
        return morph
    return (
        _lookup_prefix(normalized, table)
        or _lookup_compound(normalized, table)
        or _english_g2p_fallback(normalized)
    )


def _transcribe_english_words(words: list[str]) -> list[str] | None:
    table = load_en_ipa_table()
    transcribed: list[str] = []
    for word in words:
        ipa = _lookup_english_word(word, table)
        if not ipa:
            return None
        transcribed.append(ipa)
    return transcribed


def _english_to_raw_ipa(text: str | None) -> str | None:
    """Transcribe an English word or phrase into raw ``/.../`` General American IPA."""
    return transcribe_phrase(
        text,
        non_script_re=EN_NON_LATIN_RE,
        word_re=EN_WORD_RE,
        transcribe_words=_transcribe_english_words,
    )


english_to_ipa = make_ipa_transcriber(
    _english_to_raw_ipa,
    name="english_to_ipa",
    doc=(
        "Return normalized General American ``/.../`` IPA for English words and phrases.\n\n"
        "Uses the offline CMUdict table first, then morphological/compound analysis\n"
        "and a deterministic G2P fallback; returns ``None`` for non-Latin or invalid input."
    ),
)

"""Deterministic broad phonemic IPA transcription for Russian."""

from __future__ import annotations

import re
import unicodedata

from .ipa import normalize_ipa

_RU_WORD_RE = re.compile(r"[А-Яа-яЁё]+")
_NON_RU_RE = re.compile(r"[^\sА-Яа-яЁё.,;:!?…\"'«»“”‘’()—–\-]")

_VOWELS = frozenset("аеёиоуыэюя")
_IOTATED = {"я": "a", "е": "e", "ё": "o", "ю": "u"}
_HARD_VOWELS = {"а": "a", "о": "o", "у": "u", "ы": "ɨ", "э": "e", "и": "i"}
_PALATALIZING = frozenset("яеёюиь")
_ALWAYS_HARD = frozenset("жшц")
_ALWAYS_SOFT = frozenset("чщй")
_PALATALIZABLE = frozenset("бвгдзклмнпрстфх")

_CONS_IPA = {
    "б": "b", "в": "v", "г": "ɡ", "д": "d", "ж": "ʐ", "з": "z", "й": "j",
    "к": "k", "л": "ɫ", "м": "m", "н": "n", "п": "p", "р": "r", "с": "s",
    "т": "t", "ф": "f", "х": "x", "ц": "ts", "ч": "tɕ", "ш": "ʂ", "щ": "ɕː",
}
_DEVOICE_MAP = {"b": "p", "v": "f", "ɡ": "k", "d": "t", "ʐ": "ʂ", "z": "s"}
_RU_UNSTRESSED = frozenset({"в", "во", "и", "к", "на", "не", "ни", "но", "о", "об", "от", "по", "с", "со", "у", "а", "же", "ли", "бы"})

Token = tuple[str, bool, bool]  # (symbol, is_vowel, is_yo_stressed)


def _tokenize_ru_word(word: str) -> list[Token]:
    n = len(word)
    tokens: list[Token] = []
    for i, ch in enumerate(word):
        prev = word[i - 1] if i > 0 else ""
        nxt = word[i + 1] if i + 1 < n else ""

        if ch in ("ь", "ъ"):
            continue
        if ch in _IOTATED:
            if i == 0 or prev in _VOWELS or prev in ("ь", "ъ"):
                tokens.append(("j", False, False))
            tokens.append((_IOTATED[ch], True, ch == "ё"))
            continue
        if ch in _HARD_VOWELS:
            sym = "ɨ" if (ch == "и" and prev in _ALWAYS_HARD) else _HARD_VOWELS[ch]
            tokens.append((sym, True, False))
            continue

        base = _CONS_IPA.get(ch)
        if base is None:
            continue
        is_soft = ch in _PALATALIZABLE and nxt in _PALATALIZING
        if ch == "л" and is_soft:
            sym = "lʲ"
        elif is_soft:
            sym = base + "ʲ"
        else:
            sym = base
        tokens.append((sym, False, False))

    # Word-final obstruent devoicing (e.g. год -> ɡot, нож -> noʂ)
    if tokens and not tokens[-1][1]:
        last = tokens[-1][0]
        pal = "ʲ" if last.endswith("ʲ") else ""
        core = last[:-1] if pal else last
        if core in _DEVOICE_MAP:
            tokens[-1] = (_DEVOICE_MAP[core] + pal, False, False)
    return tokens


def _syllabify_ru(tokens: list[Token]) -> list[list[Token]]:
    nuclei = [idx for idx, tok in enumerate(tokens) if tok[1]]
    if not nuclei:
        return [tokens] if tokens else []
    boundaries = [0]
    for k in range(len(nuclei) - 1):
        end1 = nuclei[k] + 1
        start2 = nuclei[k + 1]
        cons_len = start2 - end1
        boundaries.append(end1 if cons_len <= 1 else end1 + 1)
    boundaries.append(len(tokens))
    return [tokens[boundaries[k] : boundaries[k + 1]] for k in range(len(boundaries) - 1)]


def _transcribe_russian_word(word: str) -> str:
    tokens = _tokenize_ru_word(word)
    syllables = _syllabify_ru(tokens)
    if not syllables:
        return ""
    rendered = ["".join(sym for sym, _, _ in syl) for syl in syllables]
    if len(rendered) == 1 and word in _RU_UNSTRESSED:
        return rendered[0]
    stress_idx: int | None = None
    for idx, syl in enumerate(syllables):
        if any(is_yo for _, _, is_yo in syl):
            stress_idx = idx
            break
    if stress_idx is None:
        stress_idx = 0 if len(syllables) == 1 else max(0, len(syllables) - 2)
    rendered[stress_idx] = "ˈ" + rendered[stress_idx]
    return "".join(rendered)


def _russian_to_raw_ipa(text: str | None) -> str | None:
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _NON_RU_RE.search(normalized):
        return None
    words = _RU_WORD_RE.findall(normalized.lower())
    if not words:
        return None
    transcribed = [t for w in words if (t := _transcribe_russian_word(w))]
    return f"/{' '.join(transcribed)}/" if transcribed else None


def russian_to_ipa(text: str | None) -> str | None:
    """Transcribe a Russian word or phrase into broad phonemic IPA ``/.../``."""
    raw = _russian_to_raw_ipa(text)
    return normalize_ipa(raw) if raw else None

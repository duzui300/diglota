"""Deterministic broad phonemic IPA transcription for Russian."""

from __future__ import annotations

import re
import unicodedata

from .ipa import normalize_ipa
from .ru_data import load_ru_stress_table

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
_VOICE_MAP = {v: k for k, v in _DEVOICE_MAP.items()}
_VOICELESS_TRIGGERS = frozenset({"p", "f", "k", "t", "ʂ", "s", "x", "ts", "tɕ", "ɕː"})
_VOICED_TRIGGERS = frozenset({"b", "ɡ", "d", "ʐ", "z"})  # v does not trigger voicing in Russian

_RU_UNSTRESSED = frozenset({
    "в", "во", "и", "к", "на", "не", "ни", "но", "о", "об", "от", "по",
    "с", "со", "у", "а", "же", "ли", "бы",
})
_RU_OGO_KEEP_G = frozenset({"много", "немного", "строго", "дорого", "убого", "полого"})
_RU_OVERRIDES: dict[str, str] = {
    "что": "ˈʂto",
    "чтобы": "ˈʂtobɨ",
    "чтоб": "ˈʂtop",
    "ничто": "nʲɪˈʂto",
    "его": "jɪˈvo",
    "сегодня": "sʲɪˈvodnʲə",
    "ничего": "nʲɪtɕɪˈvo",
    "кого": "kɐˈvo",
    "того": "tɐˈvo",
    "всего": "fsʲɪˈvo",
    "одного": "ɐdnɐˈvo",
    "конечно": "kɐˈnʲeʂnə",
    "скучно": "ˈskuʂnə",
    "здравствуйте": "ˈzdrastvujtʲɪ",
    "здравствуй": "ˈzdrastvuj",
    "пожалуйста": "pɐˈʐaɫəstə",
    "солнце": "ˈsontsə",
    "сердце": "ˈsʲertsə",
    "счастье": "ˈɕːasʲtʲjə",
    "счастливый": "ɕːɪˈslʲivɨj",
    "чувство": "ˈtɕustvə",
    "чувствовать": "ˈtɕustvəvətʲ",
    "праздник": "ˈprazʲnʲɪk",
    "поздно": "ˈpoznə",
    "лестница": "ˈlʲesʲnʲɪtsə",
    "местный": "ˈmʲesnɨj",
    "известный": "ɪzˈvʲesnɨj",
    "честный": "ˈtɕesnɨj",
    "бог": "ˈbox",
    "лёгкий": "ˈlʲoxkʲɪj",
    "мягкий": "ˈmʲaxkʲɪj",
}

Token = tuple[str, bool, str, bool]  # (symbol, is_vowel, orig_char, after_hard)


def _split_pal(sym: str) -> tuple[str, str]:
    if sym.endswith("ʲ"):
        return sym[:-1], "ʲ"
    return sym, ""


def _assimilate_ru_obstruents(tokens: list[Token]) -> list[Token]:
    """Apply word-final devoicing and regressive obstruent voicing/devoicing."""
    if not tokens:
        return tokens
    out = list(tokens)
    # 1. Word-final obstruent devoicing (e.g. год -> ɡot, подъезд -> ...zt -> ...st)
    if not out[-1][1]:
        core, pal = _split_pal(out[-1][0])
        if core in _DEVOICE_MAP:
            out[-1] = (_DEVOICE_MAP[core] + pal, False, out[-1][2], out[-1][3])

    # 2. Regressive cluster assimilation right-to-left (e.g. вход -> fxot, сделать -> zdʲeɫətʲ)
    for idx in range(len(out) - 2, -1, -1):
        if out[idx][1] or out[idx + 1][1]:
            continue
        core, pal = _split_pal(out[idx][0])
        nxt_core, _ = _split_pal(out[idx + 1][0])
        if nxt_core in _VOICELESS_TRIGGERS and core in _DEVOICE_MAP:
            out[idx] = (_DEVOICE_MAP[core] + pal, False, out[idx][2], out[idx][3])
        elif nxt_core in _VOICED_TRIGGERS and core in _VOICE_MAP:
            out[idx] = (_VOICE_MAP[core] + pal, False, out[idx][2], out[idx][3])
    return out


def _tokenize_ru_word(word: str) -> list[Token]:
    n = len(word)
    tokens: list[Token] = []
    genitive_v_pos = (
        n - 2
        if n >= 4 and word.endswith(("ого", "его")) and word not in _RU_OGO_KEEP_G
        else -1
    )
    i = 0
    while i < n:
        ch = word[i]
        prev = word[i - 1] if i > 0 else ""
        nxt = word[i + 1] if i + 1 < n else ""

        if ch in ("ь", "ъ"):
            i += 1
            continue
        # Reflexive -тся / -ться -> /ts/
        if ch == "т" and word[i:] in ("тся", "ться"):
            tokens.append(("ts", False, "ц", False))
            i += 2 if word[i:] == "тся" else 3
            continue
        if ch in _IOTATED:
            if i == 0 or prev in _VOWELS or prev in ("ь", "ъ"):
                tokens.append(("j", False, "", False))
            tokens.append((_IOTATED[ch], True, ch, prev in _ALWAYS_HARD))
            i += 1
            continue
        if ch in _HARD_VOWELS:
            after_hard = prev in _ALWAYS_HARD
            sym = "ɨ" if (ch == "и" and after_hard) else _HARD_VOWELS[ch]
            tokens.append((sym, True, ch, after_hard))
            i += 1
            continue

        base = "v" if i == genitive_v_pos else _CONS_IPA.get(ch)
        if base is None:
            i += 1
            continue
        is_soft = ch in _PALATALIZABLE and nxt in _PALATALIZING and i != genitive_v_pos
        if ch == "л" and is_soft:
            sym = "lʲ"
        elif is_soft:
            sym = base + "ʲ"
        else:
            sym = base
        tokens.append((sym, False, ch, False))
        i += 1

    return _assimilate_ru_obstruents(tokens)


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


def _resolve_ru_stress(word: str, syllables: list[list[Token]]) -> int:
    if len(syllables) <= 1:
        return 0
    for idx, syl in enumerate(syllables):
        if any(orig == "ё" for _, is_v, orig, _ in syl if is_v):
            return idx
    lex_idx = load_ru_stress_table().get(word)
    if lex_idx is not None and 0 <= lex_idx < len(syllables):
        return lex_idx
    return max(0, len(syllables) - 2)


def _reduce_unstressed_vowels(syllables: list[list[Token]], stress_idx: int) -> list[list[Token]]:
    """Apply standard Russian unstressed vowel reduction (akanie & ikanie)."""
    if len(syllables) <= 1:
        return syllables
    out: list[list[Token]] = []
    last_syl = len(syllables) - 1
    for syl_idx, syl in enumerate(syllables):
        if syl_idx == stress_idx:
            out.append(syl)
            continue
        new_syl: list[Token] = []
        is_pretonic = syl_idx == stress_idx - 1
        for tok_idx, (sym, is_vowel, orig, after_hard) in enumerate(syl):
            if not is_vowel:
                new_syl.append((sym, False, orig, after_hard))
                continue
            is_word_initial = syl_idx == 0 and tok_idx == 0
            is_word_final = syl_idx == last_syl and tok_idx == len(syl) - 1
            if orig in ("о", "а"):
                reduced = "ɐ" if (is_pretonic or is_word_initial) else "ə"
            elif orig == "е":
                reduced = "ɨ" if after_hard else "ɪ"
            elif orig == "я":
                reduced = "ə" if is_word_final else "ɪ"
            elif orig == "и":
                reduced = "ɨ" if after_hard else "ɪ"
            else:
                reduced = sym
            new_syl.append((reduced, True, orig, after_hard))
        out.append(new_syl)
    return out


def _transcribe_russian_word(word: str) -> str:
    override = _RU_OVERRIDES.get(word)
    if override is not None:
        return override
    tokens = _tokenize_ru_word(word)
    syllables = _syllabify_ru(tokens)
    if not syllables:
        return ""
    if len(syllables) == 1 and word in _RU_UNSTRESSED:
        return "".join(sym for sym, _, _, _ in syllables[0])
    stress_idx = _resolve_ru_stress(word, syllables)
    reduced = _reduce_unstressed_vowels(syllables, stress_idx)
    rendered = ["".join(sym for sym, _, _, _ in syl) for syl in reduced]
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

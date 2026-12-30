"""Deterministic broad phonemic IPA transcription for Russian."""

from __future__ import annotations

import re

from ._g2p_common import make_ipa_transcriber, syllabify_maximal_onset, transcribe_phrase
from .ru_data import load_ru_stress_table

RU_WORD_RE = re.compile(r"[А-Яа-яЁё][А-Яа-яЁё\u0301]*")
RU_NON_CYRILLIC_RE = re.compile(r"[^\sА-Яа-яЁё\u0301.,;:!?…\"'«»“”‘’()—–\-]")
_RU_WORD_RE = RU_WORD_RE
_NON_RU_RE = RU_NON_CYRILLIC_RE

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
RU_OGO_KEEP_G = frozenset({"много", "немного", "строго", "дорого", "убого", "полого"})
_RU_OGO_KEEP_G = RU_OGO_KEEP_G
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


def _tokenize_ru_vowel(ch: str, i: int, prev: str) -> tuple[Token, ...] | None:
    if ch in _IOTATED:
        vowel_tok: Token = (_IOTATED[ch], True, ch, prev in _ALWAYS_HARD)
        if i == 0 or prev in _VOWELS or prev in ("ь", "ъ"):
            return (("j", False, "", False), vowel_tok)
        return (vowel_tok,)
    if ch in _HARD_VOWELS:
        after_hard = prev in _ALWAYS_HARD
        sym = "ɨ" if (ch == "и" and after_hard) else _HARD_VOWELS[ch]
        return ((sym, True, ch, after_hard),)
    return None


def _tokenize_ru_consonant(ch: str, i: int, nxt: str, genitive_v_pos: int) -> Token | None:
    base = "v" if i == genitive_v_pos else _CONS_IPA.get(ch)
    if base is None:
        return None
    is_soft = ch in _PALATALIZABLE and nxt in _PALATALIZING and i != genitive_v_pos
    if ch == "л" and is_soft:
        sym = "lʲ"
    elif is_soft:
        sym = base + "ʲ"
    else:
        sym = base
    return (sym, False, ch, False)


def _ru_genitive_v_pos(word: str) -> int:
    if len(word) >= 4 and word.endswith(("ого", "его")) and word not in RU_OGO_KEEP_G:
        return len(word) - 2
    return -1


def _tokenize_ru_word(word: str) -> list[Token]:
    n = len(word)
    tokens: list[Token] = []
    genitive_v_pos = _ru_genitive_v_pos(word)
    i = 0
    while i < n:
        ch = word[i]
        if ch in ("ь", "ъ"):
            i += 1
            continue
        # Reflexive -тся / -ться -> /ts/
        if ch == "т" and word[i:] in ("тся", "ться"):
            tokens.append(("ts", False, "ц", False))
            i += 2 if word[i:] == "тся" else 3
            continue
        prev = word[i - 1] if i > 0 else ""
        vowel_toks = _tokenize_ru_vowel(ch, i, prev)
        if vowel_toks is not None:
            tokens.extend(vowel_toks)
        else:
            nxt = word[i + 1] if i + 1 < n else ""
            cons_tok = _tokenize_ru_consonant(ch, i, nxt, genitive_v_pos)
            if cons_tok is not None:
                tokens.append(cons_tok)
        i += 1
    return _assimilate_ru_obstruents(tokens)


def _syllabify_ru(tokens: list[Token]) -> list[list[Token]]:
    nuclei = [(idx, idx + 1) for idx, tok in enumerate(tokens) if tok[1]]
    return syllabify_maximal_onset(tokens, nuclei)


_RU_STEM_SUFFIX_MAP: tuple[tuple[tuple[str, ...], tuple[str, ...], int], ...] = (
    (("ая", "ое", "ые", "ого", "ому", "ую", "ыми"), ("ый", "ой"), 2),
    (("яя", "ее", "ие", "его", "ему", "юю", "ими"), ("ий",), 2),
    (("ия", "ию", "ием", "иям", "иями", "иях"), ("ие",), 3),
)


def _resolve_ru_stem_stress(word: str, table: dict[str, int], num_syllables: int) -> int | None:
    """Resolve stress for regular two-syllable inflections from their lemma in ``table``."""
    for endings, bases, min_stem in _RU_STEM_SUFFIX_MAP:
        for end in endings:
            if len(word) - len(end) >= min_stem and word.endswith(end):
                stem = word[: -len(end)]
                for base in bases:
                    idx = table.get(stem + base)
                    if idx is not None and 0 <= idx < num_syllables:
                        return idx
                return None
    return None


def _resolve_ru_stress(word: str, syllables: list[list[Token]]) -> int:
    if len(syllables) <= 1:
        return 0
    for idx, syl in enumerate(syllables):
        if any(orig == "ё" for _, is_v, orig, _ in syl if is_v):
            return idx
    table = load_ru_stress_table()
    lex_idx = table.get(word)
    if lex_idx is not None and 0 <= lex_idx < len(syllables):
        return lex_idx
    stem_idx = _resolve_ru_stem_stress(word, table, len(syllables))
    if stem_idx is not None:
        return stem_idx
    return max(0, len(syllables) - 2)


def _reduce_ru_vowel(
    sym: str,
    orig: str,
    *,
    after_hard: bool,
    is_pretonic: bool,
    is_word_initial: bool,
    is_word_final: bool,
) -> str:
    if orig in ("о", "а"):
        return "ɐ" if (is_pretonic or is_word_initial) else "ə"
    if orig in ("е", "и"):
        return "ɨ" if after_hard else "ɪ"
    if orig == "я":
        return "ə" if is_word_final else "ɪ"
    return sym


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
        is_pretonic = syl_idx == stress_idx - 1
        new_syl = [
            (
                _reduce_ru_vowel(
                    sym,
                    orig,
                    after_hard=after_hard,
                    is_pretonic=is_pretonic,
                    is_word_initial=(syl_idx == 0 and tok_idx == 0),
                    is_word_final=(syl_idx == last_syl and tok_idx == len(syl) - 1),
                ),
                True,
                orig,
                after_hard,
            )
            if is_vowel
            else (sym, False, orig, after_hard)
            for tok_idx, (sym, is_vowel, orig, after_hard) in enumerate(syl)
        ]
        out.append(new_syl)
    return out


def _extract_explicit_stress(word: str) -> tuple[str, int | None]:
    """Strip combining acute stress marks (U+0301) and return ``(bare_word, vowel_syllable_idx)``."""
    if "\u0301" not in word:
        return word, None
    syllable_idx = -1
    explicit_idx: int | None = None
    out: list[str] = []
    for ch in word:
        if ch == "\u0301":
            if syllable_idx >= 0 and explicit_idx is None:
                explicit_idx = syllable_idx
            continue
        if ch.lower() in _VOWELS:
            syllable_idx += 1
        out.append(ch)
    return "".join(out), explicit_idx


def _lookup_ru_table_stress(lower_bare: str, num_vowels: int) -> int | None:
    """Resolve deterministic stress index from the offline Russian stress table."""
    table = load_ru_stress_table()
    lex_idx = table.get(lower_bare)
    if lex_idx is not None and 0 <= lex_idx < num_vowels:
        return lex_idx
    return _resolve_ru_stem_stress(lower_bare, table, num_vowels)


def _stress_russian_word(word: str) -> str:
    """Attach U+0301 to a polysyllabic Russian word using explicit stress or offline table."""
    bare, explicit_idx = _extract_explicit_stress(word)
    vowel_positions = [idx for idx, ch in enumerate(bare) if ch.lower() in _VOWELS]
    if len(vowel_positions) <= 1 or "ё" in bare.lower():
        return bare
    if explicit_idx is not None and 0 <= explicit_idx < len(vowel_positions):
        stress_idx: int | None = explicit_idx
    else:
        stress_idx = _lookup_ru_table_stress(bare.lower(), len(vowel_positions))
    if stress_idx is None:
        return bare
    insert_at = vowel_positions[stress_idx] + 1
    return bare[:insert_at] + "\u0301" + bare[insert_at:]


def russian_stress_aid(text: str | None) -> str | None:
    """Return Russian text with combining acute (U+0301) stress marks, or None."""
    cleaned = (text or "").strip()
    if not cleaned or RU_NON_CYRILLIC_RE.search(cleaned) or not RU_WORD_RE.search(cleaned):
        return None
    stressed = RU_WORD_RE.sub(lambda match: _stress_russian_word(match.group(0)), cleaned)
    return stressed if "\u0301" in stressed else None


def _transcribe_russian_word(word: str) -> str:
    bare_word, explicit_stress = _extract_explicit_stress(word)
    override = _RU_OVERRIDES.get(bare_word)
    if override is not None:
        return override
    tokens = _tokenize_ru_word(bare_word)
    syllables = _syllabify_ru(tokens)
    if not syllables:
        return ""
    if len(syllables) == 1 and bare_word in _RU_UNSTRESSED:
        return "".join(sym for sym, _, _, _ in syllables[0])
    if explicit_stress is not None and 0 <= explicit_stress < len(syllables):
        stress_idx = explicit_stress
    else:
        stress_idx = _resolve_ru_stress(bare_word, syllables)
    reduced = _reduce_unstressed_vowels(syllables, stress_idx)
    rendered = ["".join(sym for sym, _, _, _ in syl) for syl in reduced]
    rendered[stress_idx] = "ˈ" + rendered[stress_idx]
    return "".join(rendered)


def _russian_to_raw_ipa(text: str | None) -> str | None:
    return transcribe_phrase(
        text,
        non_script_re=RU_NON_CYRILLIC_RE,
        word_re=RU_WORD_RE,
        transcribe_word=_transcribe_russian_word,
    )


russian_to_ipa = make_ipa_transcriber(
    _russian_to_raw_ipa,
    name="russian_to_ipa",
    doc="Transcribe a Russian word or phrase into broad phonemic IPA ``/.../``.",
)

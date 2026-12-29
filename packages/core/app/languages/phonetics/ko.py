"""Pure-Python deterministic Revised Romanization of Korean (국어의 로마자 표기법).

Implements Hangul syllable block decomposition (19 choseong, 21 jungseong,
28 jongseong) with standard South Korean Revised Romanization phonological
sound-change rules:
- Palatalization (구개음화): ㄷ/ㅌ/ㄾ + 이, ㄷ + 히 -> j/ch
- ㅎ-deletion and aspiration (ㅎ 탈락 / 격음화): ㅎ/ㄶ/ㅀ + ㅇ/ㄱ/ㄷ/ㅈ/ㅅ and stop + ㅎ
- Liaison (연음): single and double codas before silent ㅇ
- Final consonant neutralization (받침 대표음): k/n/t/l/m/p/ng
- Nasalization (비음화): obstruent + ㄴ/ㅁ/ㄹ and ㅁ/ㅇ + ㄹ
- Liquidization (유음화): ㄴ+ㄹ / ㄹ+ㄴ -> ll (and ㄹ+ㄹ -> ll)
- Intervocalic/onset voicing vs word-final devoicing: g/d/b/r vs k/t/p/l
"""

from __future__ import annotations

import re
import unicodedata

_HANGUL_BASE = 0xAC00
_HANGUL_END = 0xD7A3
_CHOSEONG_COUNT = 19
_JUNGSEONG_COUNT = 21
_JONGSEONG_COUNT = 28

HANGUL_SYLLABLE_RE = re.compile(r"[\uac00-\ud7a3]")
_HANGUL_RUN_RE = re.compile(r"[\uac00-\ud7a3]+")

# Choseong (initial consonant) indices:
# 0:ㄱ 1:ㄲ 2:ㄴ 3:ㄷ 4:ㄸ 5:ㄹ 6:ㅁ 7:ㅂ 8:ㅃ 9:ㅅ 10:ㅆ 11:ㅇ 12:ㅈ 13:ㅉ 14:ㅊ 15:ㅋ 16:ㅌ 17:ㅍ 18:ㅎ
_L_G, _L_KK, _L_N, _L_D, _L_TT, _L_R, _L_M, _L_B, _L_PP, _L_S, _L_SS, _L_NG, _L_J, _L_JJ, _L_CH, _L_K, _L_T, _L_P, _L_H = range(19)

# Jungseong (medial vowel) indices used in palatalization:
_V_I = 20  # ㅣ

# Jongseong (final consonant) indices:
# 0:none 1:ㄱ 2:ㄲ 3:ㄳ 4:ㄴ 5:ㄵ 6:ㄶ 7:ㄷ 8:ㄹ 9:ㄺ 10:ㄻ 11:ㄼ 12:ㄽ 13:ㄾ 14:ㄿ 15:ㅀ
# 16:ㅁ 17:ㅂ 18:ㅄ 19:ㅅ 20:ㅆ 21:ㅇ 22:ㅈ 23:ㅊ 24:ㅋ 25:ㅌ 26:ㅍ 27:ㅎ
_T_NONE = 0
_T_G = 1
_T_N = 4
_T_NJ = 5
_T_NH = 6
_T_D = 7
_T_L = 8
_T_LG = 9
_T_LB = 11
_T_LT = 13
_T_LH = 15
_T_M = 16
_T_B = 17
_T_NG = 21
_T_J = 22
_T_T = 25
_T_H = 27

_INITIAL_RR: tuple[str, ...] = (
    "g", "kk", "n", "d", "tt", "r", "m", "b", "pp", "s",
    "ss", "", "j", "jj", "ch", "k", "t", "p", "h",
)

_MEDIAL_RR: tuple[str, ...] = (
    "a", "ae", "ya", "yae", "eo", "e", "yeo", "ye", "o", "wa", "wae",
    "oe", "yo", "u", "wo", "we", "wi", "yu", "eu", "ui", "i",
)

# Neutralized representative coda (받침 대표음) for each jongseong index 0..27.
_NEUTRALIZE_CODA: tuple[int, ...] = (
    _T_NONE,  # 0: none
    _T_G,     # 1: ㄱ
    _T_G,     # 2: ㄲ
    _T_G,     # 3: ㄳ
    _T_N,     # 4: ㄴ
    _T_N,     # 5: ㄵ
    _T_N,     # 6: ㄶ
    _T_D,     # 7: ㄷ
    _T_L,     # 8: ㄹ
    _T_G,     # 9: ㄺ
    _T_M,     # 10: ㄻ
    _T_L,     # 11: ㄼ
    _T_L,     # 12: ㄽ
    _T_L,     # 13: ㄾ
    _T_B,     # 14: ㄿ
    _T_L,     # 15: ㅀ
    _T_M,     # 16: ㅁ
    _T_B,     # 17: ㅂ
    _T_B,     # 18: ㅄ
    _T_D,     # 19: ㅅ
    _T_D,     # 20: ㅆ
    _T_NG,    # 21: ㅇ
    _T_D,     # 22: ㅈ
    _T_D,     # 23: ㅊ
    _T_G,     # 24: ㅋ
    _T_D,     # 25: ㅌ
    _T_B,     # 26: ㅍ
    _T_D,     # 27: ㅎ
)

_CODA_RR: dict[int, str] = {
    _T_NONE: "",
    _T_G: "k",
    _T_N: "n",
    _T_D: "t",
    _T_L: "l",
    _T_M: "m",
    _T_B: "p",
    _T_NG: "ng",
}

# Single coda -> onset index when liaising across silent ㅇ (excludes ㅇ=21 and ㅎ=27).
_SINGLE_LIAISON_ONSET: dict[int, int] = {
    1: _L_G, 2: _L_KK, 4: _L_N, 7: _L_D, 8: _L_R, 16: _L_M, 17: _L_B,
    19: _L_S, 20: _L_SS, 22: _L_J, 23: _L_CH, 24: _L_K, 25: _L_T, 26: _L_P,
}

# Double coda -> (remaining coda, liaised onset) when followed by silent ㅇ.
_DOUBLE_LIAISON: dict[int, tuple[int, int]] = {
    3: (_T_G, _L_S),    # ㄳ
    5: (_T_N, _L_J),    # ㄵ
    9: (_T_L, _L_G),    # ㄺ
    10: (_T_L, _L_M),   # ㄻ
    11: (_T_L, _L_B),   # ㄼ
    12: (_T_L, _L_S),   # ㄽ
    13: (_T_L, _L_T),   # ㄾ
    14: (_T_L, _L_P),   # ㄿ
    18: (_T_B, _L_S),   # ㅄ
}

# ㅎ-bearing codas before silent ㅇ: (remaining coda, resulting onset).
_H_CODA_BEFORE_VOWEL: dict[int, tuple[int, int]] = {
    _T_H: (_T_NONE, _L_NG),
    _T_NH: (_T_NONE, _L_N),
    _T_LH: (_T_NONE, _L_R),
}

# ㅎ-bearing codas before aspiratable onsets: residual coda after ㅎ merges with onset.
_H_CODA_RESIDUAL: dict[int, int] = {
    _T_H: _T_NONE,
    _T_NH: _T_N,
    _T_LH: _T_L,
}

_H_ASPIRATE_ONSET: dict[int, int] = {
    _L_G: _L_K,
    _L_D: _L_T,
    _L_J: _L_CH,
    _L_S: _L_SS,
}

# Stop codas + ㅎ onset -> (remaining coda, aspirated onset).
_CODA_BEFORE_H: dict[int, tuple[int, int]] = {
    _T_G: (_T_NONE, _L_K),
    2: (_T_NONE, _L_K),     # ㄲ
    24: (_T_NONE, _L_K),    # ㅋ
    _T_LG: (_T_L, _L_K),    # ㄺ
    _T_D: (_T_NONE, _L_T),
    19: (_T_NONE, _L_T),    # ㅅ
    20: (_T_NONE, _L_T),    # ㅆ
    23: (_T_NONE, _L_T),    # ㅊ
    _T_T: (_T_NONE, _L_T),  # ㅌ
    _T_J: (_T_NONE, _L_CH), # ㅈ
    _T_NJ: (_T_N, _L_CH),   # ㄵ
    _T_B: (_T_NONE, _L_P),
    26: (_T_NONE, _L_P),    # ㅍ
    _T_LB: (_T_L, _L_P),    # ㄼ
    14: (_T_L, _L_P),       # ㄿ
}

# Neutralized obstruent coda -> nasalized coda before ㄴ/ㅁ/ㄹ.
_NASALIZE_OBSTRUENT: dict[int, int] = {
    _T_G: _T_NG,
    _T_D: _T_N,
    _T_B: _T_M,
}


def korean_has_hangul(text: str | None) -> bool:
    """Return True when ``text`` contains at least one Hangul syllable."""
    if not text:
        return False
    normalized = unicodedata.normalize("NFC", text)
    return bool(HANGUL_SYLLABLE_RE.search(normalized))


def _decompose_syllable(ch: str) -> tuple[int, int, int]:
    """Decompose a precomposed Hangul syllable into ``(choseong, jungseong, jongseong)``."""
    code = ord(ch) - _HANGUL_BASE
    initial = code // (_JUNGSEONG_COUNT * _JONGSEONG_COUNT)
    medial = (code % (_JUNGSEONG_COUNT * _JONGSEONG_COUNT)) // _JONGSEONG_COUNT
    final = code % _JONGSEONG_COUNT
    return initial, medial, final


def _apply_palatalization(t1: int, l2: int, v2: int) -> tuple[int, int] | None:
    """Apply Korean palatalization (구개음화) before ``이`` or ``히``."""
    if v2 != _V_I:
        return None
    if l2 == _L_NG:
        if t1 == _T_D:
            return _T_NONE, _L_J
        if t1 == _T_T:
            return _T_NONE, _L_CH
        if t1 == _T_LT:
            return _T_L, _L_CH
    if l2 == _L_H and t1 == _T_D:
        return _T_NONE, _L_CH
    return None


def _apply_h_rules(t1: int, l2: int) -> tuple[int, int] | None:
    """Apply ㅎ-deletion before silent ㅇ and aspiration (격음화) with ㅎ."""
    if l2 == _L_NG and t1 in _H_CODA_BEFORE_VOWEL:
        return _H_CODA_BEFORE_VOWEL[t1]
    if t1 in _H_CODA_RESIDUAL and l2 in _H_ASPIRATE_ONSET:
        return _H_CODA_RESIDUAL[t1], _H_ASPIRATE_ONSET[l2]
    if l2 == _L_H and t1 in _CODA_BEFORE_H:
        return _CODA_BEFORE_H[t1]
    return None


def _apply_liaison(t1: int) -> tuple[int, int]:
    """Apply liaison (연음) when a syllable coda is followed by silent ㅇ."""
    if t1 in _SINGLE_LIAISON_ONSET:
        return _T_NONE, _SINGLE_LIAISON_ONSET[t1]
    if t1 in _DOUBLE_LIAISON:
        return _DOUBLE_LIAISON[t1]
    return _NEUTRALIZE_CODA[t1], _L_NG


def _apply_assimilation(t1: int, l2: int) -> tuple[int, int]:
    """Apply coda neutralization, nasalization (비음화), and liquidization (유음화)."""
    coda = _NEUTRALIZE_CODA[t1]
    if l2 in (_L_N, _L_M) and coda in _NASALIZE_OBSTRUENT:
        return _NASALIZE_OBSTRUENT[coda], l2
    if l2 == _L_R:
        if coda in _NASALIZE_OBSTRUENT:
            return _NASALIZE_OBSTRUENT[coda], _L_N
        if coda in (_T_M, _T_NG):
            return coda, _L_N
        if coda == _T_N:
            return _T_L, _L_R
    if coda == _T_L and l2 == _L_N:
        return _T_L, _L_R
    return coda, l2


def _resolve_boundary(t1: int, l2: int, v2: int) -> tuple[int, int]:
    """Resolve the phonological boundary between adjacent Hangul syllables."""
    if t1 == _T_NONE:
        return _T_NONE, l2
    palatal = _apply_palatalization(t1, l2, v2)
    if palatal is not None:
        return palatal
    aspirated = _apply_h_rules(t1, l2)
    if aspirated is not None:
        return aspirated
    if l2 == _L_NG:
        return _apply_liaison(t1)
    return _apply_assimilation(t1, l2)


def _romanize_hangul_run(run: str) -> str:
    """Convert a contiguous run of Hangul syllables into Revised Romanization."""
    syllables = [list(_decompose_syllable(ch)) for ch in run]
    count = len(syllables)
    for i in range(count - 1):
        new_coda, new_onset = _resolve_boundary(syllables[i][2], syllables[i + 1][0], syllables[i + 1][1])
        syllables[i][2] = new_coda
        syllables[i + 1][0] = new_onset
    syllables[-1][2] = _NEUTRALIZE_CODA[syllables[-1][2]]

    parts: list[str] = []
    prev_coda = _T_NONE
    for initial, medial, final in syllables:
        onset_str = "l" if (prev_coda == _T_L and initial == _L_R) else _INITIAL_RR[initial]
        parts.append(onset_str)
        parts.append(_MEDIAL_RR[medial])
        parts.append(_CODA_RR[final])
        prev_coda = final
    return "".join(parts)


def korean_romanize(text: str) -> str:
    """Deterministically convert Korean Hangul text to Revised Romanization.

    Preserves non-Hangul characters (spaces, punctuation, Latin text, digits).
    Normalizes input to NFC so decomposed Jamo sequences compose into syllables.
    """
    if not text:
        return ""
    normalized = unicodedata.normalize("NFC", text)
    if not HANGUL_SYLLABLE_RE.search(normalized):
        return normalized
    return _HANGUL_RUN_RE.sub(lambda m: _romanize_hangul_run(m.group(0)), normalized)


def korean_reading_aid(text: str | None) -> str | None:
    """Return Revised Romanization for ``text`` if it contains Hangul, else ``None``."""
    raw = (text or "").strip()
    if not raw or not korean_has_hangul(raw):
        return None
    romanized = korean_romanize(raw).strip()
    return romanized or None


__all__ = [
    "HANGUL_SYLLABLE_RE",
    "korean_has_hangul",
    "korean_reading_aid",
    "korean_romanize",
]

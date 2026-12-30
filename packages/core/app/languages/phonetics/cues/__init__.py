"""Static localized phonetic cue catalog across all 11 built-in base languages."""

from __future__ import annotations

from .ar import CUES_AR
from .de import CUES_DE
from .en import CUES_EN
from .es import CUES_ES
from .fr import CUES_FR
from .it import CUES_IT
from .ja import CUES_JA
from .ko import CUES_KO
from .pt import CUES_PT
from .ru import CUES_RU
from .zh import CUES_ZH

SUPPORTED_BASE_LANGS: tuple[str, ...] = (
    "en",
    "es",
    "fr",
    "ja",
    "ko",
    "de",
    "zh",
    "it",
    "pt",
    "ru",
    "ar",
)

CUE_CATALOG: dict[str, dict[str, str]] = {
    "en": CUES_EN,
    "es": CUES_ES,
    "fr": CUES_FR,
    "ja": CUES_JA,
    "ko": CUES_KO,
    "de": CUES_DE,
    "zh": CUES_ZH,
    "it": CUES_IT,
    "pt": CUES_PT,
    "ru": CUES_RU,
    "ar": CUES_AR,
}

_CJK_NO_SPACE_LANGS: frozenset[str] = frozenset({"ja", "zh"})
_NO_CAPITALIZE_LANGS: frozenset[str] = frozenset({"ja", "zh", "ko", "ar"})
_MAX_CJK_CHARS: dict[str, int] = {"zh": 36, "ja": 44}


def normalize_base_code(base_code: str | None) -> str:
    """Return a supported base language code, defaulting to ``'en'``."""
    code = (base_code or "en").strip().lower()
    return code if code in CUE_CATALOG else "en"


def localize_cue(cue: str, base_code: str = "en") -> str:
    """Translate a canonical cue ID into ``base_code``; pass unknown literal text through."""
    if cue not in CUES_EN:
        return cue
    code = normalize_base_code(base_code)
    return CUE_CATALOG[code].get(cue, CUES_EN[cue])


def _cue_separator(base_code: str) -> str:
    if base_code in _CJK_NO_SPACE_LANGS:
        return "；"
    if base_code == "ar":
        return "؛ "
    return "; "


def _select_cjk_cues(cues: list[str], *, max_chars: int, sep: str) -> list[str]:
    selected: list[str] = []
    char_count = 0
    for cue in cues:
        extra = len(cue) + (len(sep) if selected else 0)
        if not selected and len(cue) > max_chars:
            sliced = cue[:max_chars].rstrip("；;，,")
            if sliced:
                selected.append(sliced)
            break
        if char_count + extra > max_chars:
            break
        selected.append(cue)
        char_count += extra
    return selected


def _select_word_cues(cues: list[str], *, max_words: int) -> list[str]:
    selected: list[str] = []
    word_count = 0
    for cue in cues:
        words = cue.split()
        if not selected and len(words) > max_words:
            sliced = " ".join(words[:max_words]).rstrip(";,؛")
            if sliced:
                selected.append(sliced)
            break
        if word_count + len(words) > max_words:
            break
        selected.append(cue)
        word_count += len(words)
    return selected


def format_localized_cues(
    cues: list[str],
    *,
    base_code: str = "en",
    max_words: int = 12,
) -> str | None:
    """Localize, join with script-appropriate punctuation, and enforce length limits."""
    code = normalize_base_code(base_code)
    localized = [localize_cue(raw.strip(), code).strip() for raw in cues if raw and raw.strip()]
    if not localized:
        return None
    sep = _cue_separator(code)
    if code in _CJK_NO_SPACE_LANGS:
        selected = _select_cjk_cues(localized, max_chars=_MAX_CJK_CHARS[code], sep=sep)
    else:
        selected = _select_word_cues(localized, max_words=max_words)
    if not selected:
        return None
    note = sep.join(selected)
    if code in _NO_CAPITALIZE_LANGS:
        return note
    return note[0].upper() + note[1:]


__all__ = [
    "CUES_EN",
    "CUE_CATALOG",
    "SUPPORTED_BASE_LANGS",
    "format_localized_cues",
    "localize_cue",
    "normalize_base_code",
]

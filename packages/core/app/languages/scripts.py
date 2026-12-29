"""Unicode writing-system character predicates."""

from __future__ import annotations

from collections.abc import Callable


def _is_cjk(ch: str) -> bool:
    return ("\u4e00" <= ch <= "\u9fff") or ("\u3400" <= ch <= "\u4dbf")


def is_pure_kana(ch: str) -> bool:
    """Return True for Hiragana, Katakana, and Japanese-specific marks (excluding shared Han)."""
    return ("\u3040" <= ch <= "\u30ff") or ch in ("\u3005", "\u30fc")


def _is_kana(ch: str) -> bool:
    return is_pure_kana(ch) or _is_cjk(ch)


def _is_hangul(ch: str) -> bool:
    return (
        ("\uac00" <= ch <= "\ud7af")
        or ("\u1100" <= ch <= "\u11ff")
        or ("\u3130" <= ch <= "\u318f")
    )


def _is_cyrillic(ch: str) -> bool:
    return "\u0400" <= ch <= "\u04ff"


def _is_arabic(ch: str) -> bool:
    return "\u0600" <= ch <= "\u06ff"


def _is_greek(ch: str) -> bool:
    return "\u0370" <= ch <= "\u03ff"


def _is_devanagari(ch: str) -> bool:
    return "\u0900" <= ch <= "\u097f"


def _is_thai(ch: str) -> bool:
    return "\u0e00" <= ch <= "\u0e7f"


def _is_lao(ch: str) -> bool:
    return "\u0e80" <= ch <= "\u0eff"


def _is_khmer(ch: str) -> bool:
    return "\u1780" <= ch <= "\u17ff"


def _is_myanmar(ch: str) -> bool:
    return "\u1000" <= ch <= "\u109f"


def _is_hebrew(ch: str) -> bool:
    return "\u0590" <= ch <= "\u05ff"


def _is_latin(ch: str) -> bool:
    return (
        ("A" <= ch <= "Z")
        or ("a" <= ch <= "z")
        or ("\u00c0" <= ch <= "\u024f")
        or ("\u1e00" <= ch <= "\u1eff")
    )


_SCRIPT_PREDICATES: dict[str, Callable[[str], bool]] = {
    "cjk": _is_cjk,
    "kana": _is_kana,
    "hangul": _is_hangul,
    "cyrillic": _is_cyrillic,
    "arabic": _is_arabic,
    "greek": _is_greek,
    "devanagari": _is_devanagari,
    "thai": _is_thai,
    "lao": _is_lao,
    "khmer": _is_khmer,
    "myanmar": _is_myanmar,
    "hebrew": _is_hebrew,
}


def script_predicate(script: str) -> Callable[[str], bool]:
    """Return a character predicate for a Unicode writing system."""
    return _SCRIPT_PREDICATES.get(script, _is_latin)

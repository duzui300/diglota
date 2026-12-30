"""Deterministic concise Arabic pronunciation notes for learners."""

from __future__ import annotations

from ._notes_common import RuleGroup, build_text_note, collect_rule_group_cues
from .ar import ARABIC_LETTER_RE, ARABIC_SHADDA, arabic_has_tashkeel, arabic_strip_tashkeel

_EMPHATICS = frozenset("صضطظ")
_SUN_LETTERS = frozenset("تثدذرزسشصضطظلن")
_TANWIN = frozenset("\u064b\u064c\u064d")

_AR_RULE_GROUPS: tuple[RuleGroup, ...] = (
    (
        (lambda _r, p: p.startswith("ال") and len(p) > 2 and p[2] in _SUN_LETTERS, "ar.al_sun"),
        (lambda _r, p: p.startswith("ال") and len(p) > 2, "ar.al_def"),
    ),
    (
        (lambda r, _p: ARABIC_SHADDA in r, "ar.shadda"),
        (lambda _r, p: any(ch in _EMPHATICS for ch in p), "ar.emphatic"),
        (lambda _r, p: "ع" in p, "ar.ayn"),
        (lambda _r, p: "ح" in p, "ar.ha"),
        (lambda _r, p: "ق" in p, "ar.qaf"),
        (lambda _r, p: "خ" in p or "غ" in p, "ar.uvular_fric"),
    ),
    (
        (lambda r, _p: any(ch in _TANWIN for ch in r), "ar.tanwin"),
        (lambda _r, p: p.endswith("ة"), "ar.ta_marbuta"),
        (lambda r, _p: not arabic_has_tashkeel(r), "ar.unvocalized"),
    ),
)


def _extract_ar_primary(stripped: str) -> str:
    words = [w for w in stripped.split() if ARABIC_LETTER_RE.search(w)]
    return words[-1] if words else stripped


def _sound_cues(raw: str, primary: str) -> list[str]:
    return collect_rule_group_cues(raw, primary, _AR_RULE_GROUPS)


def arabic_pronunciation_note(text: str | None, *, base_code: str = "en") -> str | None:
    """Return a concise (<= 12 words) deterministic Arabic pronunciation cue."""
    return build_text_note(
        text,
        script_re=ARABIC_LETTER_RE,
        preprocess=arabic_strip_tashkeel,
        extract_primary=_extract_ar_primary,
        collect_cues=_sound_cues,
        fallback="ar.long_vowels",
        base_code=base_code,
    )

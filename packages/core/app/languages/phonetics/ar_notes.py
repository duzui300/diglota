"""Deterministic concise Arabic pronunciation notes for learners."""

from __future__ import annotations

from ._notes_common import RuleGroup, build_text_note, collect_rule_group_cues
from .ar import ARABIC_LETTER_RE, ARABIC_SHADDA, arabic_has_tashkeel, arabic_strip_tashkeel

_EMPHATICS = frozenset("صضطظ")
_SUN_LETTERS = frozenset("تثدذرزسشصضطظلن")
_TANWIN = frozenset("\u064b\u064c\u064d")

_AR_RULE_GROUPS: tuple[RuleGroup, ...] = (
    (
        (lambda _r, p: p.startswith("ال") and len(p) > 2 and p[2] in _SUN_LETTERS, "al- assimilates to sun letter"),
        (lambda _r, p: p.startswith("ال") and len(p) > 2, "definite article al-"),
    ),
    (
        (lambda r, _p: ARABIC_SHADDA in r, "shadda doubles the consonant"),
        (lambda _r, p: any(ch in _EMPHATICS for ch in p), "emphatic pharyngealized consonant"),
        (lambda _r, p: "ع" in p, "ع is a voiced pharyngeal"),
        (lambda _r, p: "ح" in p, "ح is a breathy pharyngeal /ħ/"),
        (lambda _r, p: "ق" in p, "ق is a deep uvular /q/"),
        (lambda _r, p: "خ" in p or "غ" in p, "uvular fricative (خ/غ)"),
    ),
    (
        (lambda r, _p: any(ch in _TANWIN for ch in r), "tanwin adds -n ending"),
        (lambda _r, p: p.endswith("ة"), "final ة pronounced /a/ or /at/"),
        (lambda r, _p: not arabic_has_tashkeel(r), "unvocalized; short vowels unwritten"),
    ),
)


def _extract_ar_primary(stripped: str) -> str:
    words = [w for w in stripped.split() if ARABIC_LETTER_RE.search(w)]
    return words[-1] if words else stripped


def _sound_cues(raw: str, primary: str) -> list[str]:
    return collect_rule_group_cues(raw, primary, _AR_RULE_GROUPS)


def arabic_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic Arabic pronunciation cue."""
    return build_text_note(
        text,
        script_re=ARABIC_LETTER_RE,
        preprocess=arabic_strip_tashkeel,
        extract_primary=_extract_ar_primary,
        collect_cues=_sound_cues,
        fallback="hold long vowels clearly",
    )

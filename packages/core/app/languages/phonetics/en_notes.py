"""Deterministic concise English pronunciation notes for learners."""

from __future__ import annotations

import re

from ._notes_common import (
    RuleGroup,
    build_ipa_note,
    ipa_stress_cue,
    match_first_cue,
)
from .en import EN_NON_LATIN_RE, EN_WORD_RE, english_to_ipa

_EN_IPA_VOWEL_RE = re.compile(r"(?:aɪ|aʊ|ɔɪ|eɪ|oʊ|[iɪeɛæɑɔuʊʌəɝɚ])")
_EN_DIPHTHONG_RE = re.compile(r"(?:aɪ|aʊ|ɔɪ|eɪ|oʊ)")
_SILENT_L_WORDS = frozenset({
    "walk", "walks", "walked", "walking", "talk", "talks", "talked", "talking",
    "half", "calf", "calm", "palm", "psalm", "balm", "chalk", "stalk", "folk",
    "folks", "yolk", "could", "would", "should", "salmon", "almond",
})


def _ipa_starts_with(ipa_body: str, prefix: str) -> bool:
    return ipa_body.lstrip("ˈˌ").startswith(prefix)


def _has_bare_sibilant(ipa_body: str, sym: str) -> bool:
    return sym in ipa_body.replace("dʒ", "").replace("tʃ", "")


_SILENT_RULES: RuleGroup = (
    (lambda w, ipa: w.startswith("kn") and _ipa_starts_with(ipa, "n"), "silent initial k"),
    (lambda w, ipa: w.startswith("wr") and _ipa_starts_with(ipa, "ɹ"), "silent initial w"),
    (lambda w, ipa: w.startswith("gn") and _ipa_starts_with(ipa, "n"), "silent initial g"),
    (lambda w, ipa: w.startswith("ps") and _ipa_starts_with(ipa, "s"), "silent initial p"),
    (lambda w, ipa: w.endswith("mb") and ipa.endswith("m"), "silent final b"),
    (lambda w, ipa: "bt" in w and "b" not in ipa, "silent b"),
    (lambda w, ipa: w.endswith("mn") and ipa.endswith("m"), "silent final n"),
    (lambda w, ipa: "gh" in w and "ɡ" not in ipa, lambda _w, ipa: "gh pronounced /f/" if "f" in ipa else "silent gh"),
    (lambda w, ipa: ("stl" in w or "sten" in w) and "t" not in ipa, "silent t"),
    (lambda w, ipa: "pt" in w and "p" not in ipa, "silent p"),
    (lambda w, ipa: w in _SILENT_L_WORDS and "l" not in ipa, "silent l"),
    (lambda w, ipa: w.startswith("isl") and "s" not in ipa, "silent s"),
    (lambda w, ipa: w.startswith("gh") and _ipa_starts_with(ipa, "ɡ"), "silent h after g"),
    (lambda w, ipa: w.startswith("h") and not _ipa_starts_with(ipa, "h"), "silent initial h"),
)

_SOUND_RULES: RuleGroup = (
    (lambda _w, ipa: "θ" in ipa, "voiceless th (/θ/)"),
    (lambda _w, ipa: "ð" in ipa, "voiced th (/ð/)"),
    (lambda _w, ipa: _has_bare_sibilant(ipa, "ʒ"), "soft /ʒ/ sound"),
    (lambda w, ipa: _has_bare_sibilant(ipa, "ʃ") and "sh" not in w, "sh sound (/ʃ/)"),
    (lambda _w, ipa: "tʃ" in ipa, "ch sound (/tʃ/)"),
    (lambda _w, ipa: "dʒ" in ipa, "j sound (/dʒ/)"),
    (lambda _w, ipa: "ŋ" in ipa, "ng pronounced /ŋ/"),
    (lambda _w, ipa: "ɝ" in ipa or "ɚ" in ipa, "r-colored vowel"),
    (lambda _w, ipa: bool(_EN_DIPHTHONG_RE.search(ipa)), "diphthong vowel"),
)


def _silent_letter_cue(word: str, ipa_body: str) -> str | None:
    return match_first_cue(word, ipa_body, _SILENT_RULES)


def _sound_cue(word: str, ipa_body: str) -> str | None:
    return match_first_cue(word, ipa_body, _SOUND_RULES)


def _stress_cue(ipa_body: str) -> str | None:
    return ipa_stress_cue(
        ipa_body,
        syllable_counter=lambda word: len(_EN_IPA_VOWEL_RE.findall(word)),
        use_first_word=True,
    )


def _collect_en_cues(primary: str, ipa_body: str) -> list[str]:
    candidates = (
        _silent_letter_cue(primary, ipa_body),
        _sound_cue(primary, ipa_body),
        _stress_cue(ipa_body),
    )
    return [cue for cue in candidates if cue]


def english_pronunciation_note(text: str | None) -> str | None:
    """Return a concise (<= 12 words) deterministic English pronunciation cue."""
    return build_ipa_note(
        text,
        non_script_re=EN_NON_LATIN_RE,
        word_re=EN_WORD_RE,
        to_ipa=english_to_ipa,
        collect_cues=_collect_en_cues,
        fallback=lambda _w, ipa: "tense vowel" if any(v in ipa for v in ("i", "u", "ɑ", "ɔ")) else "short vowel",
    )

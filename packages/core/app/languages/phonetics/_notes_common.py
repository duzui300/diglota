"""Shared pipeline, stress-cue helpers, and declarative rule engine for pronunciation notes."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

CuePredicate = Callable[[str, str], bool]
CueValue = str | Callable[[str, str], str]
CueRule = tuple[CuePredicate, CueValue]
RuleGroup = tuple[CueRule, ...]

DEFAULT_MAX_NOTE_WORDS = 12


def match_first_cue(arg1: str, arg2: str, rules: RuleGroup) -> str | None:
    """Return the first cue whose predicate matches ``(arg1, arg2)``."""
    for predicate, cue in rules:
        if predicate(arg1, arg2):
            return cue(arg1, arg2) if callable(cue) else cue
    return None


def collect_rule_group_cues(arg1: str, arg2: str, groups: tuple[RuleGroup, ...]) -> list[str]:
    """Collect at most one cue per ordered rule group."""
    cues: list[str] = []
    for group in groups:
        cue = match_first_cue(arg1, arg2, group)
        if cue is not None:
            cues.append(cue)
    return cues


def format_note_cues(cues: list[str], *, max_words: int = DEFAULT_MAX_NOTE_WORDS) -> str | None:
    """Join whole cues with ``; ``, capitalize, and enforce the word cap without mid-clause cuts."""
    selected: list[str] = []
    word_count = 0
    for raw_cue in cues:
        cue = raw_cue.strip()
        if not cue:
            continue
        words = cue.split()
        if not selected and len(words) > max_words:
            sliced = " ".join(words[:max_words]).rstrip(";,")
            if sliced:
                selected.append(sliced)
            break
        if word_count + len(words) > max_words:
            break
        selected.append(cue)
        word_count += len(words)
    if not selected:
        return None
    note = "; ".join(selected)
    return note[0].upper() + note[1:]


def prepare_ipa_note_inputs(
    text: str | None,
    *,
    non_script_re: re.Pattern[str],
    word_re: re.Pattern[str],
    to_ipa: Callable[[str | None], str | None],
) -> tuple[str, str] | None:
    """Normalize input, transcribe to IPA, and return ``(primary_word, ipa_body)``."""
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or non_script_re.search(normalized):
        return None
    ipa = to_ipa(normalized)
    if not ipa:
        return None
    words = word_re.findall(normalized.lower())
    if not words:
        return None
    return words[-1], ipa.strip("/")


def build_ipa_note(
    text: str | None,
    *,
    non_script_re: re.Pattern[str],
    word_re: re.Pattern[str],
    to_ipa: Callable[[str | None], str | None],
    collect_cues: Callable[[str, str], list[str]],
    fallback: Callable[[str, str], str] | None = None,
    max_words: int = DEFAULT_MAX_NOTE_WORDS,
) -> str | None:
    """Run the standard IPA-backed pronunciation note pipeline."""
    prepared = prepare_ipa_note_inputs(
        text,
        non_script_re=non_script_re,
        word_re=word_re,
        to_ipa=to_ipa,
    )
    if prepared is None:
        return None
    primary, ipa_body = prepared
    cues = collect_cues(primary, ipa_body)
    if not cues and fallback is not None:
        cues.append(fallback(primary, ipa_body))
    return format_note_cues(cues, max_words=max_words)


def build_text_note(
    text: str | None,
    *,
    script_re: re.Pattern[str],
    preprocess: Callable[[str], str],
    extract_primary: Callable[[str], str],
    collect_cues: Callable[[str, str], list[str]],
    fallback: str | None = None,
    max_words: int = DEFAULT_MAX_NOTE_WORDS,
) -> str | None:
    """Run the text-only pronunciation note pipeline (e.g. Arabic without IPA)."""
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or not script_re.search(normalized):
        return None
    preprocessed = preprocess(normalized)
    primary = extract_primary(preprocessed)
    cues = collect_cues(normalized, primary)
    if not cues and fallback:
        cues.append(fallback)
    return format_note_cues(cues, max_words=max_words)


def ipa_syllable_position_cue(target: str, vowel_re: re.Pattern[str]) -> str:
    """Return explicit syllable-position stress wording for an IPA word containing ``ˈ``."""
    total = len(vowel_re.findall(target))
    pre, _sep, _post = target.partition("ˈ")
    before = len(vowel_re.findall(pre))
    if before == 0:
        return "first-syllable stress"
    if total >= 2 and before == total - 1:
        return "final-syllable stress"
    if total >= 3 and before == total - 2:
        return "penultimate-syllable stress"
    if before == 1:
        return "second-syllable stress"
    if before == 2:
        return "third-syllable stress"
    return "non-initial stress"


def ipa_stress_cue(
    ipa_body: str,
    *,
    syllable_counter: Callable[[str], int],
    use_first_word: bool = False,
    extra_non_initial_cue: Callable[[str], str | None] | None = None,
    non_initial_fallback: str = "stress on marked syllable",
) -> str | None:
    """Build a stress cue from IPA primary stress mark ``ˈ`` (used by de/en/ru)."""
    target = ipa_body.split(" ")[0 if use_first_word else -1]
    if syllable_counter(target) < 2 or "ˈ" not in target:
        return None
    if target.startswith("ˈ"):
        return "first-syllable stress"
    if extra_non_initial_cue is not None:
        extra = extra_non_initial_cue(target)
        if extra is not None:
            return extra
    return non_initial_fallback


def orthographic_accent_stress_cue(
    word: str,
    ipa_body: str,
    *,
    vowel_re: re.Pattern[str],
    accented_vowels: frozenset[str],
    penultimate_endings: tuple[str, ...] | None = None,
) -> str | None:
    """Build a stress cue from orthographic accent marks and default endings (es/it/pt)."""
    syllables = len(vowel_re.findall(ipa_body.split(" ")[-1]))
    if syllables < 2:
        return None
    if any(ch in accented_vowels for ch in word):
        return "stress on accented syllable"
    if penultimate_endings is None or word.endswith(penultimate_endings):
        return "penultimate-syllable stress"
    return "final-syllable stress"

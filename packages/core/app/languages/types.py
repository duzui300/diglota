"""Language and language-pair abstractions for Diglota.

Everything language-specific in the domain layer -- script properties,
tokenization, accent folding, stemming, stopwords, diglot segmentation,
sentence splitting, proficiency scales, shelves, TTS hints, and prompt context
-- flows through :class:`LanguageProfile` and :class:`LanguagePair`.

Adding a new language means defining one :class:`LanguageProfile` module under
``app.languages.profiles``. Composing any pair from registered profiles takes a
single call to :func:`app.languages.builder.build_pair` or
:func:`app.languages.registry.create_pair`.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

# --------------------------------------------------------------------------- #
# Canonical script-aware text utilities
# --------------------------------------------------------------------------- #

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_HEAD_WORD_SPLIT_RE = re.compile(r"[\s/,(]")
_CONTENT_WORD_SPLIT_RE = re.compile(r"[\s/,(]+")

_SENTENCE_BOUNDARY_RE = re.compile(
    r"(?P<cjk>[。！？]+[」』\"”'’)\]]*)"
    r"|(?P<latin>[.!?…]+[\"”'’)\]]*)(?=\s+|$)"
)


def fold_text(text: str) -> str:
    """Lowercase and strip combining diacritics (``atención`` -> ``atencion``).

    Safe for Latin and Cyrillic scripts; for scripts where NFD decomposes base
    characters semantically (such as Hangul), callers can supply a custom
    ``folder`` on :class:`LanguageProfile`.
    """
    raw = text or ""
    if raw.isascii():
        return raw.lower()
    decomposed = unicodedata.normalize("NFD", raw.lower())
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def slugify_text(text: str, fallback: str = "article", *, max_length: int = 80) -> str:
    """Turn a title into a portable ASCII filename slug.

    Pure non-ASCII titles (for example Japanese or Korean) receive a
    deterministic short SHA-1 suffix so distinct titles never collide on
    ``fallback``.
    """
    raw = (text or "").strip()
    folded = fold_text(raw)
    slug = _SLUG_RE.sub("-", folded).strip("-")
    if slug:
        return slug[:max_length].strip("-") or fallback
    if not raw:
        return fallback
    normalized = unicodedata.normalize("NFKC", raw)
    digest = hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:10]
    base = _SLUG_RE.sub("-", fold_text(fallback)).strip("-") or "article"
    return f"{base}-{digest}"[:max_length].strip("-")


def default_head_word(term: str) -> str:
    """The first word of a possibly multi-word entry."""
    return _HEAD_WORD_SPLIT_RE.split((term or "").strip(), maxsplit=1)[0]


def default_content_word(term: str) -> str:
    """The longest token in a phrase, used as a heuristic content head."""
    raw = (term or "").strip()
    pieces = [p for p in _CONTENT_WORD_SPLIT_RE.split(raw) if p]
    if not pieces:
        return raw
    if len(pieces) == 1:
        return pieces[0]
    return max(pieces, key=len)


def _build_abbrev_re(abbreviations: Sequence[str]) -> re.Pattern[str] | None:
    cleaned = tuple(dict.fromkeys(item.strip() for item in abbreviations if item and item.strip()))
    if not cleaned:
        return None
    joined = "|".join(re.escape(item) for item in cleaned)
    return re.compile(rf"(?:\b[A-Z]\.|(?i:\b(?:{joined})\.))$")


def _split_sentences_impl(text: str, abbrev_re: re.Pattern[str] | None) -> list[str]:
    """Split prose into sentences across both spaced Latin and unspaced CJK scripts."""
    source = (text or "").strip()
    if not source:
        return []

    sentences: list[str] = []
    start = 0
    for match in _SENTENCE_BOUNDARY_RE.finditer(source):
        end = match.end()
        if match.group("latin") is not None and abbrev_re is not None:
            candidate = source[start:end].rstrip()
            if abbrev_re.search(candidate):
                continue
        piece = source[start:end].strip()
        if piece:
            sentences.append(piece)
        start = end
        while start < len(source) and source[start].isspace():
            start += 1

    tail = source[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences


# --------------------------------------------------------------------------- #
# Language profile
# --------------------------------------------------------------------------- #


_KANJI_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\u3005]")
_SIMPLE_WORD_CLASS_RE = re.compile(
    r"^\[([^\]]+)\]\+(?:\(\?:\['’\]\[[^\]]+\]\+\)\*)?$"
)


def union_word_patterns(pattern_a: str, pattern_b: str) -> re.Pattern[str]:
    """Build a combined word regex for same-script pairs without splitting accented words."""
    if pattern_a == pattern_b:
        return re.compile(pattern_a)
    match_a = _SIMPLE_WORD_CLASS_RE.fullmatch(pattern_a)
    match_b = _SIMPLE_WORD_CLASS_RE.fullmatch(pattern_b)
    if match_a and match_b:
        chars = match_a.group(1) + match_b.group(1)
        has_apos = "['’]" in pattern_a or "['’]" in pattern_b
        if has_apos:
            return re.compile(rf"[{chars}]+(?:['’][{chars}]+)*")
        return re.compile(rf"[{chars}]+")
    first, second = (pattern_a, pattern_b) if len(pattern_a) >= len(pattern_b) else (pattern_b, pattern_a)
    return re.compile(rf"(?:{first})|(?:{second})")


@dataclass(frozen=True)
class ReadingAid:
    """Declarative script or phonetic reading-aid capability for a language."""

    id: str
    label: str
    kind: str  # "ruby" | "inline" | "phonetic"
    default_mode: str = "off"  # "adaptive" | "all" | "off" | "on"
    applies_to: str = "target"  # "base" | "target" | "both"
    modes: tuple[str, ...] = ("adaptive", "all", "off")
    prompt_hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "label": self.label,
            "kind": self.kind,
            "default_mode": self.default_mode,
            "applies_to": self.applies_to,
            "modes": list(self.modes),
        }
        if self.prompt_hint:
            out["prompt_hint"] = self.prompt_hint
        return out


@dataclass(frozen=True)
class LanguageProfile:
    """Linguistic and pedagogical profile for a single language."""

    code: str
    name: str
    native_name: str
    script: str = "latin"  # latin | cjk | kana | hangul | cyrillic | arabic | devanagari | thai | hebrew | ...
    direction: str = "ltr"  # ltr | rtl
    word_spaced: bool = True
    cased: bool = True
    nouns_capitalized: bool = False
    proficiency_scale: str = "CEFR"
    proficiency_levels: tuple[str, ...] = ("A1", "A2", "B1", "B2", "C1")
    lemma_guidance: str = ""
    focus_guidance: str = ""
    stem_rules: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    word_pattern: str = r"[A-Za-z]+"
    accent_chars: frozenset[str] = frozenset()
    stopwords: frozenset[str] = frozenset()
    function_words: frozenset[str] = frozenset()
    derived_suffixes: tuple[str, ...] = ()
    hmm_words: frozenset[str] = frozenset()
    hmm_suffixes: tuple[str, ...] = ()

    sentence_end_pattern: str = r"[.!?…]+[\"”'’)\]]*"
    sentence_punct: str = ".!?…\"'“‘-–—("
    abbreviations: tuple[str, ...] = ()

    min_word_length: int = 3
    min_stem_length: int = 3
    min_source_length: int = 4

    tts_locales: tuple[str, ...] = ()
    tts_rate: float = 1.0
    reading_aids: tuple[ReadingAid, ...] = ()

    # Optional pluggable callables for language-specific NLP.
    stemmer: Callable[[str], str] | None = field(default=None, repr=False, compare=False)
    tokenizer: Callable[[str], list[str]] | None = field(default=None, repr=False, compare=False)
    folder: Callable[[str], str] | None = field(default=None, repr=False, compare=False)

    # Compiled regexes & pre-folded sets cached at construction.
    _word_re: re.Pattern[str] = field(init=False, repr=False, compare=False)
    _sentence_end_re: re.Pattern[str] = field(init=False, repr=False, compare=False)
    _abbrev_re: re.Pattern[str] | None = field(init=False, repr=False, compare=False)
    _folded_stopwords: frozenset[str] = field(init=False, repr=False, compare=False)
    _folded_function_words: frozenset[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_word_re", re.compile(self.word_pattern))
        object.__setattr__(self, "_sentence_end_re", re.compile(self.sentence_end_pattern))
        object.__setattr__(self, "_abbrev_re", _build_abbrev_re(self.abbreviations))
        object.__setattr__(
            self, "_folded_stopwords", frozenset(self.fold(w) for w in self.stopwords if w)
        )
        object.__setattr__(
            self,
            "_folded_function_words",
            frozenset(self.fold(w) for w in self.function_words if w),
        )

    @property
    def word_re(self) -> re.Pattern[str]:
        return self._word_re

    @property
    def sentence_end_re(self) -> re.Pattern[str]:
        return self._sentence_end_re

    @property
    def abbrev_re(self) -> re.Pattern[str] | None:
        return self._abbrev_re

    @property
    def folded_stopwords(self) -> frozenset[str]:
        return self._folded_stopwords

    @property
    def folded_function_words(self) -> frozenset[str]:
        return self._folded_function_words

    def fold(self, text: str) -> str:
        if self.folder is not None:
            return self.folder(text)
        if self.script in ("cjk", "kana", "hangul"):
            return unicodedata.normalize("NFKC", (text or "").lower())
        return fold_text(text)

    def tokenize(self, text: str) -> list[str]:
        if self.tokenizer is not None:
            return self.tokenizer(text or "")
        return self._word_re.findall(text or "")

    def word_matches(self, text: str) -> Sequence[re.Match[str]]:
        source = text or ""
        if self.tokenizer is None:
            return list(self._word_re.finditer(source))
        matches: list[re.Match[str]] = []
        cursor = 0
        for token in self.tokenizer(source):
            if not token:
                continue
            pos = source.find(token, cursor)
            if pos < 0:
                continue
            hit = re.compile(re.escape(token)).match(source, pos)
            if hit is not None:
                matches.append(hit)
                cursor = hit.end()
        return matches

    def split_sentences(self, text: str) -> list[str]:
        """Split ``text`` into sentences using this profile's punctuation and abbreviations."""
        return _split_sentences_impl(text, self._abbrev_re)

    def head_word(self, term: str) -> str:
        if not self.word_spaced:
            tokens = self.tokenize(term)
            return tokens[0] if tokens else (term or "").strip()
        return default_head_word(term)

    def content_word(self, term: str) -> str:
        if not self.word_spaced:
            tokens = self.tokenize(term)
            if not tokens:
                return (term or "").strip()
            kanji_tokens = [tok for tok in tokens if _KANJI_CHAR_RE.search(tok)]
            if kanji_tokens:
                return max(kanji_tokens, key=len)
            return max(tokens, key=len)
        return default_content_word(term)

    def stem(self, word: str) -> str:
        if self.stemmer is not None:
            return self.stemmer(word)
        return self.fold(self.content_word(word))

    def is_stopword(self, word: str) -> bool:
        return self.fold(word) in self._folded_stopwords

    def is_function_word(self, word: str) -> bool:
        return self.fold(word) in self._folded_function_words

    def is_proper_noun(self, word: str, *, at_sentence_start: bool) -> bool:
        if not self.cased or self.nouns_capitalized or not word:
            return False
        return word[:1].isupper() and not at_sentence_start

    def is_inflection(self, form: str, term: str) -> bool:
        """Whether ``form`` is likely an inflection of ``term`` rather than a derivation."""
        f, t = self.fold(form).strip(), self.fold(term).strip()
        if not f or not t or f == t:
            return f == t
        if t.startswith(f) or f.startswith(t):
            return True
        if f.endswith(t):
            return True
        for suffix in self.derived_suffixes:
            if f.endswith(suffix) and not t.endswith(suffix):
                return False
        return True

    def count_units(self, text: str) -> int:
        """Count lexical units (words for spaced scripts, tokens or 2-char chunks for CJK)."""
        tokens = self.tokenize(text)
        if not self.word_spaced and self.tokenizer is None:
            return sum(max(1, (len(tok) + 1) // 2) for tok in tokens)
        return len(tokens)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "native_name": self.native_name,
            "script": self.script,
            "direction": self.direction,
            "word_spaced": self.word_spaced,
            "cased": self.cased,
            "nouns_capitalized": self.nouns_capitalized,
            "proficiency_scale": self.proficiency_scale,
            "proficiency_levels": list(self.proficiency_levels),
            "min_word_length": self.min_word_length,
            "min_stem_length": self.min_stem_length,
            "min_source_length": self.min_source_length,
            "derived_suffixes": list(self.derived_suffixes),
            "stem_rules": dict(self.stem_rules),
            "tts_locales": list(self.tts_locales),
            "tts_rate": self.tts_rate,
            "reading_aids": [aid.to_dict() for aid in self.reading_aids],
            "accent_chars": "".join(
                sorted(self.accent_chars, key=lambda ch: (not ch.islower(), not ch.isalpha(), ch))
            ),
            "stopwords": sorted(self._folded_stopwords),
        }


# --------------------------------------------------------------------------- #
# Segmenter protocol and built-in implementations
# --------------------------------------------------------------------------- #


class DiglotSegmenter(Protocol):
    """Classifies token runs inside a mixed base/target diglot passage."""

    @property
    def base_code(self) -> str: ...

    @property
    def target_code(self) -> str: ...

    def word_score(self, word: str) -> float:
        """Positive leans target language, negative leans base language, 0 undecided."""
        ...

    def decode(
        self,
        scores: Sequence[float],
        weights: Sequence[float] | None = None,
        soft_break: Sequence[bool] | None = None,
    ) -> list[int]:
        """Return 0 (base language) or 1 (target language) for each token."""
        ...

    def has_target_language(self, text: str) -> bool:
        """Fast check for whether a short string contains target-language evidence."""
        ...


@dataclass(frozen=True)
class SameScriptHMMSegmenter:
    """Two-state Viterbi HMM segmenter for same-script language pairs (e.g., EN/ES, EN/FR)."""

    base_code: str
    target_code: str
    base_words: frozenset[str]
    target_words: frozenset[str]
    ambiguous_words: frozenset[str]
    target_accents: frozenset[str]
    target_suffixes: tuple[str, ...]
    base_suffixes: tuple[str, ...]
    word_re: re.Pattern[str]
    base_accents: frozenset[str] = frozenset()
    switch_penalty: float = 1.8
    punctuated_switch: float = 0.40

    _all_ambiguous: frozenset[str] = field(init=False, repr=False, compare=False)
    _folded_base: frozenset[str] = field(init=False, repr=False, compare=False)
    _folded_target: frozenset[str] = field(init=False, repr=False, compare=False)
    _target_only_accents: frozenset[str] = field(init=False, repr=False, compare=False)
    _base_only_accents: frozenset[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        folded_base = frozenset(fold_text(w) for w in self.base_words if w)
        folded_target = frozenset(fold_text(w) for w in self.target_words if w)
        folded_ambig = frozenset(fold_text(w) for w in self.ambiguous_words if w)
        object.__setattr__(self, "_folded_base", folded_base)
        object.__setattr__(self, "_folded_target", folded_target)
        object.__setattr__(self, "_all_ambiguous", folded_ambig | (folded_base & folded_target))
        object.__setattr__(self, "_target_only_accents", self.target_accents - self.base_accents)
        object.__setattr__(self, "_base_only_accents", self.base_accents - self.target_accents)

    def word_score(self, word: str) -> float:
        if not word:
            return 0.0
        has_target_accent = any(ch in self._target_only_accents for ch in word)
        has_base_accent = any(ch in self._base_only_accents for ch in word)
        if has_target_accent and not has_base_accent:
            return 2.5
        if has_base_accent and not has_target_accent:
            return -2.5
        folded = fold_text(word)
        if not folded or folded in self._all_ambiguous:
            return 0.0
        if folded in self._folded_target:
            return 1.2
        if folded in self._folded_base:
            return -1.2
        if len(folded) > 4 and folded.endswith(self.target_suffixes):
            return 0.9
        if len(folded) > 5 and folded.endswith(self.base_suffixes):
            return -0.5
        return 0.0

    def decode(
        self,
        scores: Sequence[float],
        weights: Sequence[float] | None = None,
        soft_break: Sequence[bool] | None = None,
    ) -> list[int]:
        if not scores:
            return []
        w_list = list(weights) if weights is not None else [1.0] * len(scores)
        sb_list = list(soft_break) if soft_break is not None else [False] * len(scores)

        emit = [s * w for s, w in zip(scores, w_list, strict=False)]
        penalty = [
            0.0,
            *(
                self.switch_penalty * self.punctuated_switch if soft else self.switch_penalty
                for soft in sb_list[1:]
            ),
        ]

        cost = [emit[0], -emit[0]]
        back: list[tuple[int, int]] = [(0, 0)]

        for i in range(1, len(emit)):
            value = emit[i]
            switch = penalty[i]
            stay_base, from_target = cost[0], cost[1] + switch
            stay_target, from_base = cost[1], cost[0] + switch
            back.append((0 if stay_base <= from_target else 1, 1 if stay_target <= from_base else 0))
            cost = [min(stay_base, from_target) + value, min(stay_target, from_base) - value]

        state = 0 if cost[0] <= cost[1] else 1
        labels = [state]
        for i in range(len(emit) - 1, 0, -1):
            state = back[i][state]
            labels.append(state)
        labels.reverse()
        return labels

    def has_target_language(self, text: str) -> bool:
        if any(ch in self._target_only_accents for ch in text):
            return True
        return any(self.word_score(w) > 0 for w in self.word_re.findall(text))


def _script_predicate(script: str) -> Callable[[str], bool]:
    """Return a character predicate for a Unicode writing system."""
    if script == "cjk":
        return lambda ch: ("\u4e00" <= ch <= "\u9fff") or ("\u3400" <= ch <= "\u4dbf")
    if script == "kana":
        return lambda ch: (
            ("\u3040" <= ch <= "\u30ff")
            or ("\u4e00" <= ch <= "\u9fff")
            or ("\u3400" <= ch <= "\u4dbf")
            or ch in ("\u3005", "\u30fc")
        )
    if script == "hangul":
        return lambda ch: (
            ("\uac00" <= ch <= "\ud7af")
            or ("\u1100" <= ch <= "\u11ff")
            or ("\u3130" <= ch <= "\u318f")
        )
    if script == "cyrillic":
        return lambda ch: "\u0400" <= ch <= "\u04ff"
    if script == "arabic":
        return lambda ch: "\u0600" <= ch <= "\u06ff"
    if script == "greek":
        return lambda ch: "\u0370" <= ch <= "\u03ff"
    if script == "devanagari":
        return lambda ch: "\u0900" <= ch <= "\u097f"
    if script == "thai":
        return lambda ch: "\u0e00" <= ch <= "\u0e7f"
    if script == "hebrew":
        return lambda ch: "\u0590" <= ch <= "\u05ff"
    return lambda ch: ("A" <= ch <= "Z") or ("a" <= ch <= "z") or ("\u00c0" <= ch <= "\u024f")


@dataclass(frozen=True)
class CrossScriptSegmenter:
    """Zero-lexicon segmenter for pairs written in distinct scripts (e.g. EN/ZH, JA/KO)."""

    base_code: str
    target_code: str
    base_script: str
    target_script: str
    switch_penalty: float = 0.6

    def word_score(self, word: str) -> float:
        if not word:
            return 0.0
        is_target = _script_predicate(self.target_script)
        is_base = _script_predicate(self.base_script)
        t_count = sum(1 for ch in word if is_target(ch) and not is_base(ch))
        b_count = sum(1 for ch in word if is_base(ch) and not is_target(ch))
        if t_count > b_count:
            return 2.5
        if b_count > t_count:
            return -2.5
        if self.base_script == "cjk" and self.target_script == "kana" and any(is_base(ch) for ch in word):
            return -0.5
        return 0.0

    def decode(
        self,
        scores: Sequence[float],
        weights: Sequence[float] | None = None,
        soft_break: Sequence[bool] | None = None,
    ) -> list[int]:
        if not scores:
            return []
        w_list = list(weights) if weights is not None else [1.0] * len(scores)
        emit = [s * w for s, w in zip(scores, w_list, strict=False)]
        cost = [emit[0], -emit[0]]
        back: list[tuple[int, int]] = [(0, 0)]
        sw = self.switch_penalty
        for i in range(1, len(emit)):
            v = emit[i]
            stay_b, from_t = cost[0], cost[1] + sw
            stay_t, from_b = cost[1], cost[0] + sw
            back.append((0 if stay_b <= from_t else 1, 1 if stay_t <= from_b else 0))
            cost = [min(stay_b, from_t) + v, min(stay_t, from_b) - v]
        state = 0 if cost[0] <= cost[1] else 1
        labels = [state]
        for i in range(len(emit) - 1, 0, -1):
            state = back[i][state]
            labels.append(state)
        labels.reverse()
        return labels

    def has_target_language(self, text: str) -> bool:
        is_target = _script_predicate(self.target_script)
        is_base = _script_predicate(self.base_script)
        return any(is_target(ch) and not is_base(ch) for ch in (text or ""))


# --------------------------------------------------------------------------- #
# Language pair
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class LanguagePair:
    """A configured (base L1 -> target L2) reading pair."""

    id: str
    base: LanguageProfile
    target: LanguageProfile
    segmenter: DiglotSegmenter
    shelves: tuple[tuple[str, float, float, str], ...]
    aliases: tuple[str, ...] = ()
    accept_language: str = "en-US,en;q=0.9"
    cefr_guidance: dict[str, dict[str, str]] = field(default_factory=dict, repr=False, compare=False)
    weave_examples: dict[str, str] = field(default_factory=dict, repr=False, compare=False)

    _combined_stopwords: frozenset[str] = field(init=False, repr=False, compare=False)
    _combined_abbrev_re: re.Pattern[str] | None = field(init=False, repr=False, compare=False)
    _same_script_word_re: re.Pattern[str] | None = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "_combined_stopwords",
            self.base.folded_stopwords | self.target.folded_stopwords,
        )
        object.__setattr__(
            self,
            "_combined_abbrev_re",
            _build_abbrev_re((*self.base.abbreviations, *self.target.abbreviations)),
        )
        same_script_re = (
            union_word_patterns(self.base.word_pattern, self.target.word_pattern)
            if self.base.script == self.target.script
            else None
        )
        object.__setattr__(self, "_same_script_word_re", same_script_re)

    @property
    def combined_stopwords(self) -> frozenset[str]:
        return self._combined_stopwords

    @property
    def same_script_word_re(self) -> re.Pattern[str] | None:
        return self._same_script_word_re

    def split_sentences(self, text: str) -> list[str]:
        """Split mixed base/target prose into sentences."""
        return _split_sentences_impl(text, self._combined_abbrev_re)

    def is_target_span(self, lang: str) -> bool:
        return lang == self.target.code

    def shelf_for(self, ratio: float) -> tuple[str, str]:
        for name, low, high, description in self.shelves:
            if low <= ratio < high:
                return name, description
        return "steady", ""

    def system_prompt(self) -> str:
        """Tutor system prompt parameterized for this language pair."""
        return (
            f"You are the tutor inside a diglot reader: an app where a {self.base.name} speaker "
            f"learns {self.target.name} by reading articles that weave {self.target.name} into "
            f"{self.base.name} prose. You are precise, you never pad, and you always answer in "
            f"the JSON shape you are asked for. Glosses and explanations are in {self.base.name}; "
            f"target-language material stays in {self.target.name}."
        )

    def translation_system_prompt(self, target_name: str) -> str:
        """System prompt for direct sentence translation into an arbitrary target language."""
        return (
            f"You are a precise translator inside a language-learning reader. "
            f"Translate faithfully into {target_name} and return only the translation, "
            f"with no commentary or extra markup."
        )

    def active_reading_aids(self) -> list[dict[str, Any]]:
        """Reading aids applicable to this pair across base and target roles."""
        aids: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for role, profile in (("base", self.base), ("target", self.target)):
            for aid in profile.reading_aids:
                if aid.applies_to not in (role, "both"):
                    continue
                key = (profile.code, aid.id)
                if key in seen:
                    continue
                seen.add(key)
                entry = aid.to_dict()
                entry["lang"] = profile.code
                entry["role"] = role
                aids.append(entry)
        return aids

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": f"{self.target.name} in {self.base.name}",
            "aliases": list(self.aliases),
            "base": self.base.to_dict(),
            "target": self.target.to_dict(),
            "reading_aids": self.active_reading_aids(),
            "shelves": [
                {"id": name, "min": low, "max": high, "description": desc}
                for name, low, high, desc in self.shelves
            ],
        }

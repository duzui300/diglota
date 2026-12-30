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

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from .morphology import DEFAULT_LATIN_LEXICON_RULES, EMPTY_LEXICON_RULES, LexiconMorphologyRules
from .prompts import translation_system_prompt as _translation_system_prompt
from .prompts import tutor_system_prompt as _tutor_system_prompt
from .reading_aids import ReadingAid
from .scripts import script_predicate
from .segmenters import (
    CrossScriptSegmenter,
    DiglotSegmenter,
    HanOverlapSegmenter,
    SameScriptHMMSegmenter,
    viterbi_decode,
)
from .stemmer import apply_compiled_stem_rules
from .stemmer_compiler import (
    CompiledStemRules,
    SuffixFamilyIndex,
    build_suffix_family_index,
    compile_stem_rules,
    match_suffix_families,
)
from .text import (
    _KANJI_CHAR_RE,
    _build_abbrev_re,
    _compile_sentence_boundary_re,
    _split_sentences_impl,
    default_content_word,
    default_head_word,
    fold_text,
    slugify_text,
    union_word_patterns,
)

# Backwards-compatible alias for tests importing the former private helper.
_script_predicate = script_predicate


class WordMatch(Protocol):
    """Minimal match interface returned by :meth:`LanguageProfile.word_matches`."""

    def start(self, group: int = 0, /) -> int: ...
    def end(self, group: int = 0, /) -> int: ...
    def span(self, group: int = 0, /) -> tuple[int, int]: ...
    def group(self, group: Literal[0] = 0, /) -> str: ...


@dataclass(frozen=True, slots=True)
class TokenMatch:
    """Lightweight match object avoiding per-token regex compilation for CJK tokenizers."""

    _text: str
    _start: int
    _end: int

    def _check_group(self, group: int) -> None:
        if group != 0:
            raise IndexError("no such group")

    def start(self, group: int = 0, /) -> int:
        self._check_group(group)
        return self._start

    def end(self, group: int = 0, /) -> int:
        self._check_group(group)
        return self._end

    def span(self, group: int = 0, /) -> tuple[int, int]:
        self._check_group(group)
        return (self._start, self._end)

    def group(self, group: int = 0, /) -> str:
        self._check_group(group)
        return self._text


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
    code_aliases: tuple[str, ...] = ()
    cefr_guidance: dict[str, dict[str, str]] = field(default_factory=dict, repr=False, compare=False)
    weave_examples: dict[str, str] = field(default_factory=dict, repr=False, compare=False)
    stem_rules: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    lexicon_rules: LexiconMorphologyRules | None = field(default=None, repr=False, compare=False)

    word_pattern: str = r"[A-Za-z]+"
    accent_chars: frozenset[str] = frozenset()
    stopwords: frozenset[str] = frozenset()
    function_words: frozenset[str] = frozenset()
    derived_suffixes: tuple[str, ...] = ()
    derived_suffix_families: tuple[tuple[str, ...], ...] = ()
    hmm_words: frozenset[str] = frozenset()
    hmm_suffixes: tuple[str, ...] = ()
    hmm_proclitics: tuple[str, ...] = ()

    sentence_end_pattern: str = r"[.!?…]+[\"”'’)\]]*"
    sentence_punct: str = ".!?…\"'“‘-–—("
    abbreviations: tuple[str, ...] = ()

    min_word_length: int = 3
    min_stem_length: int = 3
    min_source_length: int = 4

    tts_locales: tuple[str, ...] = ()
    tts_rate: float = 1.0
    kokoro_default_voice: str = ""
    kokoro_voice_prefixes: tuple[str, ...] = ()
    tts_sample_sentence: str = ""
    reading_aids: tuple[ReadingAid, ...] = ()
    explain_headings: tuple[str, str, str] = ("Means", "Grammar", "Watch out")
    byline_prefix: str = "By "
    fallback_vocab_example: str = "Search the lesson for **{term}** and read it in place."

    detect_strong_words: frozenset[str] = frozenset()
    detect_common_words: frozenset[str] = frozenset()
    detect_elision_prefixes: frozenset[str] = frozenset()
    detect_diacritic_weights: dict[str, float] = field(default_factory=dict, repr=False, compare=False)
    detect_exclude_chars: frozenset[str] = frozenset()
    starter_presets: tuple[dict[str, str], ...] = field(default=(), repr=False, compare=False)
    stemmer: Callable[[str], str] | None = field(default=None, repr=False, compare=False)
    tokenizer: Callable[[str], list[str]] | None = field(default=None, repr=False, compare=False)
    folder: Callable[[str], str] | None = field(default=None, repr=False, compare=False)
    ipa_transcriber: Callable[[str | None], str | None] | None = field(default=None, repr=False, compare=False)
    pronunciation_noter: Callable[..., str | None] | None = field(default=None, repr=False, compare=False)
    _word_re: re.Pattern[str] = field(init=False, repr=False, compare=False)
    _sentence_end_re: re.Pattern[str] = field(init=False, repr=False, compare=False)
    _sentence_boundary_re: re.Pattern[str] = field(init=False, repr=False, compare=False)
    _abbrev_re: re.Pattern[str] | None = field(init=False, repr=False, compare=False)
    _folded_stopwords: frozenset[str] = field(init=False, repr=False, compare=False)
    _folded_function_words: frozenset[str] = field(init=False, repr=False, compare=False)
    _folded_derived_suffix_families: tuple[tuple[str, ...], ...] = field(init=False, repr=False, compare=False)
    _compiled_stem_rules: CompiledStemRules = field(init=False, repr=False, compare=False)
    _suffix_family_index: SuffixFamilyIndex = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.lexicon_rules is None:
            default_rules = DEFAULT_LATIN_LEXICON_RULES if self.script == "latin" else EMPTY_LEXICON_RULES
            object.__setattr__(self, "lexicon_rules", default_rules)
        if self.derived_suffix_families and not self.derived_suffixes:
            flat_suffixes = tuple(
                dict.fromkeys(variant for family in self.derived_suffix_families for variant in family if variant)
            )
            object.__setattr__(self, "derived_suffixes", flat_suffixes)
        elif self.derived_suffixes and not self.derived_suffix_families:
            families = tuple((suffix,) for suffix in self.derived_suffixes if suffix)
            object.__setattr__(self, "derived_suffix_families", families)
        object.__setattr__(self, "_word_re", re.compile(self.word_pattern))
        object.__setattr__(self, "_sentence_end_re", re.compile(self.sentence_end_pattern))
        object.__setattr__(self, "_sentence_boundary_re", _compile_sentence_boundary_re((self.sentence_end_pattern,)))
        object.__setattr__(self, "_abbrev_re", _build_abbrev_re(self.abbreviations))
        object.__setattr__(self, "_folded_stopwords", frozenset(self.fold(w) for w in self.stopwords if w))
        object.__setattr__(self, "_folded_function_words", frozenset(self.fold(w) for w in self.function_words if w))
        folded_families = tuple(
            folded_family
            for family in self.derived_suffix_families
            if (folded_family := tuple(dict.fromkeys(self.fold(v) for v in family if self.fold(v))))
        )
        object.__setattr__(self, "_folded_derived_suffix_families", folded_families)
        object.__setattr__(self, "_compiled_stem_rules", compile_stem_rules(self.stem_rules, self))
        object.__setattr__(self, "_suffix_family_index", build_suffix_family_index(folded_families))

    @property
    def word_re(self) -> re.Pattern[str]: return self._word_re
    @property
    def sentence_end_re(self) -> re.Pattern[str]: return self._sentence_end_re
    @property
    def abbrev_re(self) -> re.Pattern[str] | None: return self._abbrev_re
    @property
    def folded_stopwords(self) -> frozenset[str]: return self._folded_stopwords
    @property
    def folded_function_words(self) -> frozenset[str]: return self._folded_function_words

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

    def word_matches(self, text: str) -> Sequence[WordMatch]:
        source = text or ""
        if self.tokenizer is None:
            return list(self._word_re.finditer(source))
        matches: list[WordMatch] = []
        cursor = 0
        for token in self.tokenizer(source):
            if not token:
                continue
            pos = source.find(token, cursor)
            if pos < 0:
                continue
            end = pos + len(token)
            matches.append(TokenMatch(token, pos, end))
            cursor = end
        return matches

    def token_spans(self, text: str) -> list[tuple[int, int]]:
        """Return canonical ``(start, end)`` character offsets for tokens in ``text``."""
        return [match.span() for match in self.word_matches(text)]

    def split_sentences(self, text: str) -> list[str]:
        """Split ``text`` into sentences using this profile's punctuation and abbreviations."""
        return _split_sentences_impl(text, self._abbrev_re, self._sentence_boundary_re)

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
        return apply_compiled_stem_rules(word, self._compiled_stem_rules)

    def is_stopword(self, word: str) -> bool:
        return self.fold(word) in self._folded_stopwords

    def is_function_word(self, word: str) -> bool:
        return self.fold(word) in self._folded_function_words

    def is_proper_noun(self, word: str, *, at_sentence_start: bool) -> bool:
        if not self.cased or self.nouns_capitalized or not word:
            return False
        return word[:1].isupper() and not at_sentence_start

    def _matched_suffix_families(self, word: str) -> frozenset[int]:
        """Return indices of the longest-matching derived suffix families for ``word``."""
        return match_suffix_families(word, self._suffix_family_index, self.min_stem_length)

    def is_inflection(self, form: str, term: str) -> bool:
        """Whether ``form`` is likely an inflection of ``term`` rather than a derivation."""
        raw_f, raw_t = (form or "").strip(), (term or "").strip()
        f, t = self.fold(raw_f).strip(), self.fold(raw_t).strip()
        if not f or not t or f == t:
            return f == t
        if self.nouns_capitalized and raw_f[:1].islower() and raw_t[:1].isupper():
            return False
        irregulars = (self.stem_rules or {}).get("irregulars")
        if isinstance(irregulars, dict) and irregulars.get(f) == self.stem(raw_t):
            return True
        return self._matched_suffix_families(f) == self._matched_suffix_families(t)

    def count_units(self, text: str) -> int:
        """Count lexical units (words for spaced scripts, tokens or 2-char chunks for CJK)."""
        tokens = self.tokenize(text)
        if not self.word_spaced and self.tokenizer is None:
            return sum(max(1, (len(tok) + 1) // 2) for tok in tokens)
        return len(tokens)

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "code": self.code, "name": self.name, "native_name": self.native_name,
            "script": self.script, "direction": self.direction, "word_spaced": self.word_spaced,
            "min_word_length": self.min_word_length, "min_stem_length": self.min_stem_length, "min_source_length": self.min_source_length,
            "tts_locales": list(self.tts_locales), "tts_rate": self.tts_rate,
            "reading_aids": [aid.to_summary_dict() for aid in self.reading_aids],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code, "name": self.name, "native_name": self.native_name,
            "script": self.script, "direction": self.direction, "word_spaced": self.word_spaced,
            "cased": self.cased, "nouns_capitalized": self.nouns_capitalized,
            "proficiency_scale": self.proficiency_scale,
            "proficiency_levels": list(self.proficiency_levels),
            "min_word_length": self.min_word_length, "min_stem_length": self.min_stem_length,
            "min_source_length": self.min_source_length,
            "derived_suffixes": list(self.derived_suffixes),
            "sentence_end_pattern": self.sentence_end_pattern,
            "sentence_punct": self.sentence_punct,
            "abbreviations": list(self.abbreviations),
            "stem_rules": dict(self.stem_rules),
            "tts_locales": list(self.tts_locales), "tts_rate": self.tts_rate,
            "reading_aids": [aid.to_dict() for aid in self.reading_aids],
            "accent_chars": "".join(
                sorted(self.accent_chars, key=lambda ch: (not ch.islower(), not ch.isalpha(), ch))
            ),
            "stopwords": sorted(self._folded_stopwords),
        }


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
    _sentence_boundary_re: re.Pattern[str] = field(init=False, repr=False, compare=False)
    _same_script_word_re: re.Pattern[str] | None = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_combined_stopwords", self.base.folded_stopwords | self.target.folded_stopwords)
        object.__setattr__(self, "_combined_abbrev_re", _build_abbrev_re((*self.base.abbreviations, *self.target.abbreviations)))
        object.__setattr__(self, "_sentence_boundary_re", _compile_sentence_boundary_re((self.base.sentence_end_pattern, self.target.sentence_end_pattern)))
        same_script_re = union_word_patterns(self.base.word_pattern, self.target.word_pattern) if self.base.script == self.target.script else None
        object.__setattr__(self, "_same_script_word_re", same_script_re)

    @property
    def combined_stopwords(self) -> frozenset[str]:
        return self._combined_stopwords

    @property
    def same_script_word_re(self) -> re.Pattern[str] | None:
        return self._same_script_word_re

    def split_sentences(self, text: str) -> list[str]:
        """Split mixed base/target prose into sentences."""
        return _split_sentences_impl(text, self._combined_abbrev_re, self._sentence_boundary_re)

    def is_target_span(self, lang: str) -> bool:
        return lang == self.target.code

    def shelf_for(self, ratio: float) -> tuple[str, str]:
        for name, low, high, description in self.shelves:
            if low <= ratio < high:
                return name, description
        return "steady", ""

    def system_prompt(self) -> str:
        """Tutor system prompt parameterized for this language pair."""
        return _tutor_system_prompt(self.base.name, self.target.name)

    def translation_system_prompt(self, target_name: str) -> str:
        """System prompt for direct sentence translation into an arbitrary target language."""
        return _translation_system_prompt(target_name)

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

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": f"{self.target.name} in {self.base.name}",
            "aliases": list(self.aliases),
            "base_code": self.base.code,
            "target_code": self.target.code,
            "base": {"code": self.base.code, "name": self.base.name},
            "target": {"code": self.target.code, "name": self.target.name},
        }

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


__all__ = [
    "CrossScriptSegmenter", "DiglotSegmenter", "HanOverlapSegmenter",
    "LanguagePair", "LanguageProfile", "ReadingAid", "SameScriptHMMSegmenter",
    "TokenMatch", "WordMatch", "_script_predicate", "default_content_word",
    "default_head_word", "fold_text", "script_predicate", "slugify_text",
    "union_word_patterns", "viterbi_decode",
]

"""Two-state Viterbi HMM segmenter for same-script language pairs."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from ..text import fold_text
from .viterbi import viterbi_decode


def _fold_words(words: frozenset[str]) -> frozenset[str]:
    return frozenset(fold_text(w) for w in words if w)


def _normalize_proclitics(proclitics: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(fold_text(p).replace("’", "'") for p in proclitics if p))


def _exclusive_tuple(items: tuple[str, ...], excluded: frozenset[str]) -> tuple[str, ...]:
    return tuple(item for item in items if item not in excluded)


def _normalize_suffixes(suffixes: tuple[str, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    raw = tuple(dict.fromkeys(s.lower() for s in suffixes if s))
    folded = tuple(dict.fromkeys(fold_text(s) for s in suffixes if s))
    return raw, folded


def _exclusive_suffixes(
    raw: tuple[str, ...],
    folded: tuple[str, ...],
    excluded: frozenset[str],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    return (
        tuple(s for s in raw if fold_text(s) not in excluded),
        _exclusive_tuple(folded, excluded),
    )


def _accent_score(
    word: str,
    target_only: frozenset[str],
    base_only: frozenset[str],
) -> float | None:
    has_target = any(ch in target_only for ch in word)
    has_base = any(ch in base_only for ch in word)
    if has_target and not has_base:
        return 2.5
    if has_base and not has_target:
        return -2.5
    return None


def _matches_proclitic(norm: str, proclitics: tuple[str, ...]) -> bool:
    return any(norm.startswith(p) and len(norm) > len(p) for p in proclitics)


def _matches_suffix(
    raw_lower: str,
    folded: str,
    raw_suffixes: tuple[str, ...],
    folded_suffixes: tuple[str, ...],
    min_len: int,
) -> bool:
    if len(raw_lower) > min_len and raw_lower.endswith(raw_suffixes):
        return True
    return len(folded) > min_len and folded.endswith(folded_suffixes)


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
    target_proclitics: tuple[str, ...] = ()
    base_proclitics: tuple[str, ...] = ()
    switch_penalty: float = 1.8
    punctuated_switch: float = 0.40

    _all_ambiguous: frozenset[str] = field(init=False, repr=False, compare=False)
    _folded_base: frozenset[str] = field(init=False, repr=False, compare=False)
    _folded_target: frozenset[str] = field(init=False, repr=False, compare=False)
    _target_only_accents: frozenset[str] = field(init=False, repr=False, compare=False)
    _base_only_accents: frozenset[str] = field(init=False, repr=False, compare=False)
    _target_only_proclitics: tuple[str, ...] = field(init=False, repr=False, compare=False)
    _base_only_proclitics: tuple[str, ...] = field(init=False, repr=False, compare=False)
    _raw_target_suffixes: tuple[str, ...] = field(init=False, repr=False, compare=False)
    _folded_target_suffixes: tuple[str, ...] = field(init=False, repr=False, compare=False)
    _raw_base_suffixes: tuple[str, ...] = field(init=False, repr=False, compare=False)
    _folded_base_suffixes: tuple[str, ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        folded_base = _fold_words(self.base_words)
        folded_target = _fold_words(self.target_words)
        folded_ambig = _fold_words(self.ambiguous_words)
        norm_target_proc = _normalize_proclitics(self.target_proclitics)
        norm_base_proc = _normalize_proclitics(self.base_proclitics)
        raw_t_suf, folded_t_suf = _normalize_suffixes(self.target_suffixes)
        raw_b_suf, folded_b_suf = _normalize_suffixes(self.base_suffixes)
        shared_suffixes = frozenset(folded_t_suf) & frozenset(folded_b_suf)
        raw_t_suf, folded_t_suf = _exclusive_suffixes(raw_t_suf, folded_t_suf, shared_suffixes)
        raw_b_suf, folded_b_suf = _exclusive_suffixes(raw_b_suf, folded_b_suf, shared_suffixes)

        object.__setattr__(self, "_folded_base", folded_base)
        object.__setattr__(self, "_folded_target", folded_target)
        object.__setattr__(self, "_all_ambiguous", folded_ambig | (folded_base & folded_target))
        object.__setattr__(self, "_target_only_accents", self.target_accents - self.base_accents)
        object.__setattr__(self, "_base_only_accents", self.base_accents - self.target_accents)
        object.__setattr__(self, "_target_only_proclitics", _exclusive_tuple(norm_target_proc, frozenset(norm_base_proc)))
        object.__setattr__(self, "_base_only_proclitics", _exclusive_tuple(norm_base_proc, frozenset(norm_target_proc)))
        object.__setattr__(self, "_raw_target_suffixes", raw_t_suf)
        object.__setattr__(self, "_folded_target_suffixes", folded_t_suf)
        object.__setattr__(self, "_raw_base_suffixes", raw_b_suf)
        object.__setattr__(self, "_folded_base_suffixes", folded_b_suf)

    def _proclitic_or_suffix_score(self, raw_lower: str, folded: str) -> float:
        norm = folded.replace("’", "'")
        if _matches_proclitic(norm, self._target_only_proclitics):
            return 1.2
        if _matches_proclitic(norm, self._base_only_proclitics):
            return -1.2
        target_suffix = _matches_suffix(
            raw_lower, folded, self._raw_target_suffixes, self._folded_target_suffixes, 4
        )
        base_suffix = _matches_suffix(
            raw_lower, folded, self._raw_base_suffixes, self._folded_base_suffixes, 4
        )
        if target_suffix and not base_suffix:
            return 0.9
        if base_suffix and not target_suffix:
            return -0.9
        return 0.0

    def word_score(self, word: str) -> float:
        if not word:
            return 0.0
        accent = _accent_score(word, self._target_only_accents, self._base_only_accents)
        if accent is not None:
            return accent
        folded = fold_text(word)
        if not folded or folded in self._all_ambiguous:
            return 0.0
        if folded in self._folded_target:
            return 1.2
        if folded in self._folded_base:
            return -1.2
        return self._proclitic_or_suffix_score(word.lower(), folded)

    def decode(
        self,
        scores: Sequence[float],
        weights: Sequence[float] | None = None,
        soft_break: Sequence[bool] | None = None,
        *,
        base_return: Sequence[bool] | None = None,
        target_enter: Sequence[bool] | None = None,
    ) -> list[int]:
        return viterbi_decode(
            scores,
            weights=weights,
            switch_penalty=self.switch_penalty,
            soft_break=soft_break,
            punctuated_switch=self.punctuated_switch,
            base_return=base_return,
            target_enter=target_enter,
        )

    def has_target_language(self, text: str) -> bool:
        if any(ch in self._target_only_accents for ch in text):
            return True
        return any(self.word_score(w) > 0 for w in self.word_re.findall(text))

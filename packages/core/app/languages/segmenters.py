"""Diglot segmenter protocol, shared two-state Viterbi decoder, and built-in segmenters."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from .scripts import is_pure_kana, script_predicate
from .text import fold_text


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
        *,
        base_return: Sequence[bool] | None = None,
        target_enter: Sequence[bool] | None = None,
    ) -> list[int]:
        """Return 0 (base language) or 1 (target language) for each token."""
        ...

    def has_target_language(self, text: str) -> bool:
        """Fast check for whether a short string contains target-language evidence."""
        ...


def viterbi_decode(
    scores: Sequence[float],
    *,
    weights: Sequence[float] | None = None,
    switch_penalty: float = 1.8,
    soft_break: Sequence[bool] | None = None,
    punctuated_switch: float = 1.0,
    base_return: Sequence[bool] | None = None,
    target_enter: Sequence[bool] | None = None,
) -> list[int]:
    """Decode per-token scores into 0 (base) / 1 (target) labels via 2-state Viterbi."""
    if not scores:
        return []
    w_list = list(weights) if weights is not None else [1.0] * len(scores)
    emit = [s * w for s, w in zip(scores, w_list, strict=False)]

    if soft_break is not None and punctuated_switch != 1.0:
        sb_list = list(soft_break)
        penalties = [
            0.0,
            *(
                switch_penalty * punctuated_switch if soft else switch_penalty
                for soft in sb_list[1:]
            ),
        ]
    else:
        penalties = [0.0] + [switch_penalty] * (len(emit) - 1)

    br_list = list(base_return) if base_return is not None else None
    te_list = list(target_enter) if target_enter is not None else None
    cost = [emit[0], -emit[0]]
    back: list[tuple[int, int]] = [(0, 0)]

    for i in range(1, len(emit)):
        value = emit[i]
        switch = penalties[i]
        return_cost = 0.0 if (br_list is not None and i < len(br_list) and br_list[i]) else switch
        enter_cost = 0.0 if (te_list is not None and i < len(te_list) and te_list[i]) else switch
        stay_base, from_target = cost[0], cost[1] + return_cost
        stay_target, from_base = cost[1], cost[0] + enter_cost
        back.append((0 if stay_base <= from_target else 1, 0 if from_base <= stay_target else 1))
        cost = [min(stay_base, from_target) + value, min(stay_target, from_base) - value]

    state = 0 if cost[0] <= cost[1] else 1
    labels = [state]
    for i in range(len(emit) - 1, 0, -1):
        state = back[i][state]
        labels.append(state)
    labels.reverse()
    return labels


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
        folded_base = frozenset(fold_text(w) for w in self.base_words if w)
        folded_target = frozenset(fold_text(w) for w in self.target_words if w)
        folded_ambig = frozenset(fold_text(w) for w in self.ambiguous_words if w)
        norm_target_proclitics = tuple(
            dict.fromkeys(fold_text(p).replace("’", "'") for p in self.target_proclitics if p)
        )
        norm_base_proclitics = tuple(
            dict.fromkeys(fold_text(p).replace("’", "'") for p in self.base_proclitics if p)
        )
        base_proclitic_set = frozenset(norm_base_proclitics)
        target_proclitic_set = frozenset(norm_target_proclitics)
        object.__setattr__(self, "_folded_base", folded_base)
        object.__setattr__(self, "_folded_target", folded_target)
        object.__setattr__(self, "_all_ambiguous", folded_ambig | (folded_base & folded_target))
        object.__setattr__(self, "_target_only_accents", self.target_accents - self.base_accents)
        object.__setattr__(self, "_base_only_accents", self.base_accents - self.target_accents)
        object.__setattr__(
            self,
            "_target_only_proclitics",
            tuple(p for p in norm_target_proclitics if p not in base_proclitic_set),
        )
        object.__setattr__(
            self,
            "_base_only_proclitics",
            tuple(p for p in norm_base_proclitics if p not in target_proclitic_set),
        )
        object.__setattr__(
            self,
            "_raw_target_suffixes",
            tuple(dict.fromkeys(s.lower() for s in self.target_suffixes if s)),
        )
        object.__setattr__(
            self,
            "_folded_target_suffixes",
            tuple(dict.fromkeys(fold_text(s) for s in self.target_suffixes if s)),
        )
        object.__setattr__(
            self,
            "_raw_base_suffixes",
            tuple(dict.fromkeys(s.lower() for s in self.base_suffixes if s)),
        )
        object.__setattr__(
            self,
            "_folded_base_suffixes",
            tuple(dict.fromkeys(fold_text(s) for s in self.base_suffixes if s)),
        )

    def word_score(self, word: str) -> float:
        if not word:
            return 0.0
        has_target_accent = any(ch in self._target_only_accents for ch in word)
        has_base_accent = any(ch in self._base_only_accents for ch in word)
        if has_target_accent and not has_base_accent:
            return 2.5
        if has_base_accent and not has_target_accent:
            return -2.5
        raw_lower = word.lower()
        folded = fold_text(word)
        if not folded or folded in self._all_ambiguous:
            return 0.0
        if folded in self._folded_target:
            return 1.2
        if folded in self._folded_base:
            return -1.2
        norm = folded.replace("’", "'")
        if self._target_only_proclitics:
            for proclitic in self._target_only_proclitics:
                if norm.startswith(proclitic) and len(norm) > len(proclitic):
                    return 1.2
        if self._base_only_proclitics:
            for proclitic in self._base_only_proclitics:
                if norm.startswith(proclitic) and len(norm) > len(proclitic):
                    return -1.2
        if len(raw_lower) > 4 and raw_lower.endswith(self._raw_target_suffixes):
            return 0.9
        if len(folded) > 4 and folded.endswith(self._folded_target_suffixes):
            return 0.9
        if len(raw_lower) > 5 and raw_lower.endswith(self._raw_base_suffixes):
            return -0.5
        if len(folded) > 5 and folded.endswith(self._folded_base_suffixes):
            return -0.5
        return 0.0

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
        is_target = script_predicate(self.target_script)
        is_base = script_predicate(self.base_script)
        t_count = sum(1 for ch in word if is_target(ch) and not is_base(ch))
        b_count = sum(1 for ch in word if is_base(ch) and not is_target(ch))
        if t_count > b_count:
            return 2.5
        if b_count > t_count:
            return -2.5
        if self.base_script == "cjk" and self.target_script == "kana" and any(is_base(ch) for ch in word):
            return -0.5
        if self.base_script == "kana" and self.target_script == "cjk" and any(is_target(ch) for ch in word):
            return 0.5
        return 0.0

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
        )

    def has_target_language(self, text: str) -> bool:
        src = text or ""
        is_target = script_predicate(self.target_script)
        is_base = script_predicate(self.base_script)
        if any(is_target(ch) and not is_base(ch) for ch in src):
            return True
        if self.base_script == "kana" and self.target_script == "cjk":
            has_cjk = any(is_target(ch) for ch in src)
            has_kana_only = any(is_base(ch) and not is_target(ch) for ch in src)
            return has_cjk and not has_kana_only
        return False


_ZH_EXCLUSIVE_FUNCTION_CHARS = frozenset(
    "这那没给让从对过呢吗吧啊很我她它还们什么为虽经个哪你觉开说时样现进长见听读买卖车门问间关头风电飞气欢乐爱书饭馆园场铁"
)
_SHARED_SINO_JA_WORDS = frozenset({"非常", "自己", "大家", "所以"})


@dataclass(frozen=True)
class HanOverlapSegmenter:
    """Segmenter for Han-overlapping pairs (``ja-zh`` and ``zh-ja``)."""

    base_code: str
    target_code: str
    base_script: str
    target_script: str
    zh_words: frozenset[str] = frozenset()
    switch_penalty: float = 1.8
    punctuated_switch: float = 0.35

    _zh_single_chars: frozenset[str] = field(init=False, repr=False, compare=False)
    _zh_multi_words: tuple[str, ...] = field(init=False, repr=False, compare=False)
    _zh_exclusive_chars: frozenset[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        singles = frozenset(w for w in self.zh_words if len(w) == 1)
        multis = tuple(
            sorted(
                (w for w in self.zh_words if len(w) >= 2 and w not in _SHARED_SINO_JA_WORDS),
                key=len,
                reverse=True,
            )
        )
        exclusive = (singles & _ZH_EXCLUSIVE_FUNCTION_CHARS) | _ZH_EXCLUSIVE_FUNCTION_CHARS
        object.__setattr__(self, "_zh_single_chars", singles)
        object.__setattr__(self, "_zh_multi_words", multis)
        object.__setattr__(self, "_zh_exclusive_chars", exclusive)

    def _zh_sign(self) -> float:
        return 1.0 if self.target_script == "cjk" else -1.0

    def word_score(self, word: str) -> float:
        if not word:
            return 0.0
        zh_sign = self._zh_sign()
        if any(is_pure_kana(ch) for ch in word):
            return -2.5 * zh_sign
        is_cjk = script_predicate("cjk")
        han_count = sum(1 for ch in word if is_cjk(ch))
        if han_count == 0:
            return 0.0
        if any(mw in word for mw in self._zh_multi_words):
            return 2.0 * zh_sign
        if any(ch in self._zh_exclusive_chars for ch in word):
            return 1.8 * zh_sign
        zh_hits = sum(1 for ch in word if ch in self._zh_single_chars)
        if zh_hits >= 2 and han_count >= 3:
            return 0.8 * zh_sign
        return 0.0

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
        src = text or ""
        if self.target_script == "kana":
            return any(is_pure_kana(ch) for ch in src)
        if any(is_pure_kana(ch) for ch in src):
            return False
        return self.word_score(src) > 0.5

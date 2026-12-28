"""Segmenter protocol and immutable Han vocabulary contracts."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol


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


@dataclass(frozen=True)
class HanVocabSet:
    """Immutable in-memory Han compound sets used by Han-overlap segmentation."""

    zh_exclusive: frozenset[str]
    ja_exclusive: frozenset[str]
    split_vocab: frozenset[str]
    max_len: int


class HanVocabProvider(Protocol):
    """Supplies an immutable :class:`HanVocabSet` for Han-overlap segmentation."""

    def __call__(self) -> HanVocabSet: ...


def build_han_vocab_set(
    zh_words: Iterable[str],
    ja_words: Iterable[str],
    *,
    shared_words: frozenset[str] = frozenset(),
) -> HanVocabSet:
    """Build an immutable :class:`HanVocabSet` from Chinese and Japanese Han word sets."""
    zh_all = frozenset(w for w in zh_words if w)
    ja_all = frozenset(w for w in ja_words if w)
    shared = (zh_all & ja_all) | shared_words
    split_vocab = zh_all | ja_all
    max_len = max((len(w) for w in split_vocab), default=1)
    return HanVocabSet(
        zh_exclusive=zh_all - shared,
        ja_exclusive=ja_all - shared,
        split_vocab=split_vocab,
        max_len=max_len,
    )

"""Zero-lexicon segmenter for pairs written in distinct non-overlapping scripts."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..scripts import script_predicate
from .viterbi import viterbi_decode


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
        return any(is_target(ch) and not is_base(ch) for ch in src)

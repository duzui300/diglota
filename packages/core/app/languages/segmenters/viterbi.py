"""Shared two-state Viterbi decoder for diglot token sequences."""

from __future__ import annotations

from collections.abc import Sequence


def _build_emissions(scores: Sequence[float], weights: Sequence[float] | None) -> list[float]:
    if weights is None:
        return list(scores)
    return [score * weight for score, weight in zip(scores, weights, strict=False)]


def _build_switch_penalties(
    count: int,
    switch_penalty: float,
    soft_break: Sequence[bool] | None,
    punctuated_switch: float,
) -> list[float]:
    if soft_break is None or punctuated_switch == 1.0:
        return [0.0] + [switch_penalty] * (count - 1)
    sb_list = list(soft_break)
    return [
        0.0,
        *(
            switch_penalty * punctuated_switch if soft else switch_penalty
            for soft in sb_list[1:]
        ),
    ]


def _transition_cost(override: Sequence[bool] | None, index: int, fallback: float) -> float:
    if override is not None and index < len(override) and override[index]:
        return 0.0
    return fallback


def _backtrack(back: Sequence[tuple[int, int]], end_state: int) -> list[int]:
    state = end_state
    labels = [state]
    for i in range(len(back) - 1, 0, -1):
        state = back[i][state]
        labels.append(state)
    labels.reverse()
    return labels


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
    emit = _build_emissions(scores, weights)
    penalties = _build_switch_penalties(len(emit), switch_penalty, soft_break, punctuated_switch)
    br_list = list(base_return) if base_return is not None else None
    te_list = list(target_enter) if target_enter is not None else None

    cost0, cost1 = emit[0], -emit[0]
    back: list[tuple[int, int]] = [(0, 0)]
    for i in range(1, len(emit)):
        value = emit[i]
        switch = penalties[i]
        stay_base = cost0
        from_target = cost1 + _transition_cost(br_list, i, switch)
        stay_target = cost1
        from_base = cost0 + _transition_cost(te_list, i, switch)
        back.append((0 if stay_base <= from_target else 1, 0 if from_base <= stay_target else 1))
        cost0 = min(stay_base, from_target) + value
        cost1 = min(stay_target, from_base) - value

    return _backtrack(back, 0 if cost0 <= cost1 else 1)

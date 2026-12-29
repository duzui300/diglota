"""Pure-Python FSRS-5 spaced-repetition scheduler.

Zero external dependencies. All scheduling functions are pure with respect to
time (accepting ``now``) so the scheduler is deterministic and trivially
testable without a database or clock.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

DEFAULT_WEIGHTS: tuple[float, ...] = (
    0.40255, 1.18385, 3.173, 15.69105,
    7.1949, 0.5345, 1.4604, 0.0046,
    1.54575, 0.1192, 1.01925, 1.9395,
    0.11, 0.29605, 2.2698, 0.2315,
    2.9898, 0.51655, 0.6621,
)

DEFAULT_RETENTION = 0.9
FACTOR = 19.0 / 81.0
DECAY = -0.5

MIN_STABILITY = 0.1
MIN_DIFFICULTY = 1.0
MAX_DIFFICULTY = 10.0
MAX_INTERVAL_DAYS = 365.0
RELEARN_MINUTES = 10
RELEARN_INTERVAL_DAYS = RELEARN_MINUTES / (60.0 * 24.0)
LEECH_LAPSES = 4
FUZZ_FRACTION = 0.05
FUZZ_MIN_INTERVAL = 3.0
MATURE_INTERVAL_DAYS = 21.0
YOUNG_INTERVAL_DAYS = 1.0

STATE_NEW = "new"
STATE_LEARNING = "learning"
STATE_REVIEW = "review"
STATE_RELEARNING = "relearning"

NEW = "new"
LEARNING = "learning"
YOUNG = "young"
MATURE = "mature"

RATING_AGAIN = 1
RATING_HARD = 2
RATING_GOOD = 3
RATING_EASY = 4

RATING_NAMES: dict[int, str] = {
    RATING_AGAIN: "again",
    RATING_HARD: "hard",
    RATING_GOOD: "good",
    RATING_EASY: "easy",
}
NAME_TO_RATING: dict[str, int] = {name: code for code, name in RATING_NAMES.items()}


@dataclass(frozen=True)
class CardState:
    """FSRS-5 memory state for one flashcard."""

    stability: float = 0.0
    difficulty: float = 0.0
    state: str = STATE_NEW
    interval_days: float = 0.0
    reps: int = 0
    lapses: int = 0
    last_review: str | None = None
    due_at: str | None = None

    @property
    def stage(self) -> str:
        return stage(self)


def normalize_rating(rating: int | str) -> int:
    """Validate and normalize a rating (1..4 or again/hard/good/easy) to 1..4."""
    if isinstance(rating, bool):
        raise ValueError(f"invalid rating {rating!r}; expected 1..4 or {sorted(NAME_TO_RATING)}")
    if isinstance(rating, int):
        if rating in RATING_NAMES:
            return rating
        raise ValueError(f"invalid rating {rating!r}; expected 1..4")
    if isinstance(rating, str):
        key = rating.strip().lower()
        if key in NAME_TO_RATING:
            return NAME_TO_RATING[key]
        if key.isdigit() and int(key) in RATING_NAMES:
            return int(key)
    raise ValueError(f"unknown rating {rating!r}; expected 1..4 or {sorted(NAME_TO_RATING)}")


def _ensure_utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _clamp_difficulty(value: float) -> float:
    return min(max(value, MIN_DIFFICULTY), MAX_DIFFICULTY)


def _elapsed_days(card: CardState, now_dt: datetime) -> float:
    if card.last_review:
        return max(0.0, (now_dt - _parse_iso(card.last_review)).total_seconds() / 86400.0)
    return max(0.0, card.interval_days)


def _init_difficulty(rating: int, weights: Sequence[float]) -> float:
    """FSRS-5 exponential initial difficulty D0(G) = w4 - exp(w5 * (G - 1)) + 1."""
    return _clamp_difficulty(weights[4] - math.exp(weights[5] * (rating - 1)) + 1.0)


def _next_difficulty(difficulty: float, rating: int, weights: Sequence[float]) -> float:
    """FSRS-5 linear-damped difficulty update with mean reversion toward D0(Easy)."""
    d0_easy = _init_difficulty(RATING_EASY, weights)
    delta_d = -weights[6] * (rating - 3)
    damped_d = difficulty + delta_d * (10.0 - difficulty) / 9.0
    return _clamp_difficulty(weights[7] * d0_easy + (1.0 - weights[7]) * damped_d)


def _short_term_stability(stability: float, rating: int, weights: Sequence[float]) -> float:
    """FSRS-5 same-day short-term stability update S'(S, G) = S * exp(w17 * (G - 3 + w18))."""
    w17 = weights[17] if len(weights) > 17 else DEFAULT_WEIGHTS[17]
    w18 = weights[18] if len(weights) > 18 else DEFAULT_WEIGHTS[18]
    s_inc = math.exp(w17 * (rating - 3 + w18))
    if rating >= RATING_GOOD:
        s_inc = max(s_inc, 1.0)
    return max(MIN_STABILITY, stability * s_inc)


def forgetting_curve(elapsed_days: float, stability: float) -> float:
    """FSRS-5 power-law forgetting curve R(t, S) = (1 + (19/81) * t / S)^(-0.5)."""
    if stability <= 0.0:
        return 0.0
    t = max(0.0, elapsed_days)
    return float((1.0 + FACTOR * t / stability) ** DECAY)


def next_interval(stability: float, retention: float = DEFAULT_RETENTION) -> float:
    """Return the interval in days at which retrievability reaches ``retention``."""
    if not (0.0 < retention < 1.0):
        raise ValueError(f"retention must be strictly between 0 and 1, got {retention!r}")
    if stability <= 0.0:
        return 0.0
    raw = (stability / FACTOR) * (retention ** (1.0 / DECAY) - 1.0)
    return min(max(raw, 0.0), MAX_INTERVAL_DAYS)


def retrievability(card: CardState, now: datetime | None = None) -> float:
    """Estimated probability of recalling ``card`` at ``now``."""
    if card.state == STATE_NEW or card.stability <= 0.0:
        return 0.0
    now_dt = _ensure_utc(now)
    return forgetting_curve(_elapsed_days(card, now_dt), card.stability)


def _apply_fuzz(interval: float) -> float:
    delta = interval * FUZZ_FRACTION
    fuzzed = interval + random.uniform(-delta, delta)
    return min(max(fuzzed, 1.0), MAX_INTERVAL_DAYS)


def review(
    card: CardState,
    rating: int | str,
    now: datetime | None = None,
    *,
    fuzz: bool = False,
    retention: float = DEFAULT_RETENTION,
    weights: Sequence[float] = DEFAULT_WEIGHTS,
) -> CardState:
    """Apply one FSRS-5 review and return the updated :class:`CardState`."""
    g = normalize_rating(rating)
    now_dt = _ensure_utc(now)
    now_iso = now_dt.isoformat(timespec="seconds")
    is_new = card.state == STATE_NEW or card.stability <= 0.0

    if is_new:
        new_s = max(MIN_STABILITY, float(weights[g - 1]))
        new_d = _init_difficulty(g, weights)
    else:
        elapsed = _elapsed_days(card, now_dt)
        new_d = _next_difficulty(card.difficulty, g, weights)
        if elapsed < 1.0:
            new_s = _short_term_stability(card.stability, g, weights)
        else:
            r = forgetting_curve(elapsed, card.stability)
            if g == RATING_AGAIN:
                s_forget = (
                    weights[11]
                    * (new_d ** -weights[12])
                    * (((card.stability + 1.0) ** weights[13]) - 1.0)
                    * math.exp(weights[14] * (1.0 - r))
                )
                new_s = max(MIN_STABILITY, min(s_forget, card.stability))
            else:
                hard_penalty = weights[15] if g == RATING_HARD else 1.0
                easy_bonus = weights[16] if g == RATING_EASY else 1.0
                s_inc = (
                    math.exp(weights[8])
                    * (11.0 - new_d)
                    * (card.stability ** -weights[9])
                    * (math.exp(weights[10] * (1.0 - r)) - 1.0)
                    * hard_penalty
                    * easy_bonus
                )
                new_s = max(MIN_STABILITY, card.stability * (1.0 + s_inc))

    if g == RATING_AGAIN:
        new_state = STATE_RELEARNING
        interval = RELEARN_INTERVAL_DAYS
        due_dt = now_dt + timedelta(minutes=RELEARN_MINUTES)
        lapses = card.lapses + 1
    else:
        new_state = STATE_REVIEW
        interval = max(RELEARN_INTERVAL_DAYS, next_interval(new_s, retention=retention))
        if fuzz and interval >= FUZZ_MIN_INTERVAL:
            interval = _apply_fuzz(interval)
        due_dt = now_dt + timedelta(days=interval)
        lapses = card.lapses

    return CardState(
        stability=new_s,
        difficulty=new_d,
        state=new_state,
        interval_days=interval,
        reps=card.reps + 1,
        lapses=lapses,
        last_review=now_iso,
        due_at=due_dt.isoformat(timespec="seconds"),
    )


def preview(
    card: CardState,
    now: datetime | None = None,
    *,
    retention: float = DEFAULT_RETENTION,
    weights: Sequence[float] = DEFAULT_WEIGHTS,
) -> dict[int, str]:
    """Human-readable next-interval labels for ratings 1..4 (unfuzzed for stability)."""
    now_dt = _ensure_utc(now)
    out: dict[int, str] = {}
    for code in (RATING_AGAIN, RATING_HARD, RATING_GOOD, RATING_EASY):
        updated = review(card, code, now_dt, fuzz=False, retention=retention, weights=weights)
        due_dt = _parse_iso(updated.due_at) if updated.due_at else now_dt
        out[code] = humanise(due_dt - now_dt)
    return out


def stage(card: CardState) -> str:
    """Coarse mastery bucket for badges, reader shading, and deck filters."""
    if card.interval_days >= MATURE_INTERVAL_DAYS:
        return MATURE
    if card.reps >= 1 and card.interval_days >= YOUNG_INTERVAL_DAYS:
        return YOUNG
    if card.reps >= 1 or card.state in (STATE_LEARNING, STATE_RELEARNING):
        return LEARNING
    return NEW


def is_leech(card: CardState) -> bool:
    """Flag cards that keep lapsing so the learner can add a note or re-read in context."""
    return card.lapses >= LEECH_LAPSES


def humanise(delta: timedelta) -> str:
    seconds = max(delta.total_seconds(), 0.0)
    if seconds < 90:
        return f"{int(seconds // 60) or 1}m"
    minutes = seconds / 60.0
    if minutes < 90:
        return f"{round(minutes)}m"
    hours = minutes / 60.0
    if hours < 24:
        return f"{round(hours)}h"
    days = hours / 24.0
    if days < 30:
        return f"{round(days)}d"
    months = days / 30.44
    if months < 18:
        return f"{round(months)}mo"
    return f"{days / 365.0:.1f}y"

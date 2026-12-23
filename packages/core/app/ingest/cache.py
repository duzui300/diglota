"""Deterministic cache key builders for focus vocabulary, woven chunks, and anchors."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

from ..cache_keys import cache_key
from ..languages import LanguagePair
from ..levels import Level, Weave, resolve_weave
from .models import _clean_deck_words, _focus_target


def weave_cache_key(
    chunk: str,
    focus: list[dict[str, str]],
    target: float,
    level: Level,
    weave: Weave | str | None = None,
    *,
    model: str = "",
    pair: LanguagePair | None = None,
    mature_words: Sequence[str] = (),
    review_words: Sequence[str] = (),
) -> str:
    """Identify a woven passage by everything that determines its output.

    Keying on passage, focus list, amount, level, grain, model, and deck signals
    means a retry or resumed import reuses good passages while switching to a
    stronger model or updated deck profile never resurrects an earlier weave.
    """
    digest = hashlib.sha256()
    digest.update(chunk.encode("utf-8"))
    digest.update(b"|")
    digest.update("|".join(sorted(_focus_target(item) for item in focus)).encode("utf-8"))
    digest.update(f"|{target:.3f}|{level.code}|{resolve_weave(weave).code}".encode())
    if model:
        digest.update(f"|{model}".encode())
    mature = _clean_deck_words(mature_words, limit=30)
    review = _clean_deck_words(review_words, limit=15)
    if mature or review:
        deck_sig = hashlib.sha1(
            (
                "|".join(sorted(w.lower() for w in mature))
                + "||"
                + "|".join(sorted(w.lower() for w in review))
            ).encode("utf-8")
        ).hexdigest()[:10]
        digest.update(f"|deck:{deck_sig}".encode())
    return cache_key("weave", digest.hexdigest()[:24], pair=pair)


def focus_cache_key(
    text: str,
    level: Level,
    *,
    model: str = "",
    pair: LanguagePair | None = None,
) -> str:
    """Cache key for article focus-vocabulary selection so retries keep the same focus list."""
    digest = hashlib.sha256()
    digest.update(text.encode("utf-8"))
    digest.update(f"|{level.code}|{model}".encode())
    return cache_key("focus", digest.hexdigest()[:24], pair=pair)


def anchors_cache_key(
    woven: str,
    focus: list[dict[str, str]],
    *,
    model: str = "",
    pair: LanguagePair | None = None,
) -> str:
    """Cache key for post-reading vocabulary and grammar anchors."""
    digest = hashlib.sha256()
    digest.update(woven.encode("utf-8"))
    digest.update(b"|")
    digest.update("|".join(sorted(_focus_target(item) for item in focus)).encode("utf-8"))
    if model:
        digest.update(f"|{model}".encode())
    return cache_key("anchors", digest.hexdigest()[:24], pair=pair)

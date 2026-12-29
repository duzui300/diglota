"""Shared prompt version registry and deterministic cache key builder."""

from __future__ import annotations

import hashlib

from .languages import DEFAULT_PAIR_ID, LanguagePair

PROMPT_VERSION = {
    "gloss": 2,
    "explain": 3,
    "translate": 1,
    "focus": 1,
    "weave": 5,
    "anchors": 1,
    "cloze": 2,
}


def cache_key(feature: str, *parts: str, pair: str | LanguagePair | None = None) -> str:
    """A cache key that changes when the prompt (or non-default language pair) changes."""
    pair_id = pair.id if isinstance(pair, LanguagePair) else (pair or DEFAULT_PAIR_ID)
    if pair_id and pair_id != DEFAULT_PAIR_ID:
        return ":".join([feature, f"v{PROMPT_VERSION.get(feature, 1)}", pair_id, *parts])
    return ":".join([feature, f"v{PROMPT_VERSION.get(feature, 1)}", *parts])


def explain_cache_key(
    text: str,
    sentence: str | None = "",
    question: str | None = None,
    *,
    pair: str | LanguagePair | None = None,
) -> str:
    """Deterministic cache key for grammar explanations including normalized sentence context."""
    norm_text = text.strip().lower()
    norm_sentence = " ".join((sentence or "").strip().lower().split())
    sentence_digest = hashlib.sha256(norm_sentence.encode("utf-8")).hexdigest()[:24]
    norm_question = (question or "").strip().lower()
    return cache_key("explain", norm_text, sentence_digest, norm_question, pair=pair)

"""Diglot segmenter protocol, shared two-state Viterbi decoder, and built-in segmenters."""

from __future__ import annotations

from .cross_script import CrossScriptSegmenter
from .han_overlap import (
    HanOverlapSegmenter,
    build_han_vocab_with_fallbacks,
    default_han_vocab_set,
    get_default_han_vocab_provider,
    is_pure_han_compound,
    set_default_han_vocab_provider,
    split_han_run,
    split_han_unit,
)
from .protocol import (
    DiglotSegmenter,
    HanVocabProvider,
    HanVocabSet,
    build_han_vocab_set,
)
from .same_script import SameScriptHMMSegmenter
from .viterbi import viterbi_decode

__all__ = [
    "CrossScriptSegmenter",
    "DiglotSegmenter",
    "HanOverlapSegmenter",
    "HanVocabProvider",
    "HanVocabSet",
    "SameScriptHMMSegmenter",
    "build_han_vocab_set",
    "build_han_vocab_with_fallbacks",
    "default_han_vocab_set",
    "get_default_han_vocab_provider",
    "is_pure_han_compound",
    "set_default_han_vocab_provider",
    "split_han_run",
    "split_han_unit",
    "viterbi_decode",
]

"""One-call composer for assembling :class:`LanguagePair` objects from profiles."""

from __future__ import annotations

from collections.abc import Sequence

from .types import (
    CrossScriptSegmenter,
    DiglotSegmenter,
    LanguagePair,
    LanguageProfile,
    SameScriptHMMSegmenter,
    union_word_patterns,
)


def default_shelves(
    base: LanguageProfile, target: LanguageProfile
) -> tuple[tuple[str, float, float, str], ...]:
    """Generate 4 standard difficulty shelves parameterized by base and target names."""
    return (
        ("gentle", 0.00, 0.45, f"Mostly {base.name}, {target.name} in short phrases"),
        ("steady", 0.45, 0.62, f"A real weave, roughly half {target.name}"),
        ("dense", 0.62, 0.78, f"{target.name} carries whole sentences"),
        ("immersion", 0.78, 1.01, f"{target.name}-dominant"),
    )


def _default_accept_language(base: LanguageProfile, target: LanguageProfile) -> str:
    primary = base.tts_locales[0] if base.tts_locales else base.code
    parts = [primary]
    if base.code not in parts:
        parts.append(f"{base.code};q=0.9")
    if target.code != base.code:
        parts.append(f"{target.code};q=0.8")
    return ",".join(parts)


def build_pair(
    base: LanguageProfile,
    target: LanguageProfile,
    *,
    pair_id: str | None = None,
    aliases: Sequence[str] = (),
    shelves: tuple[tuple[str, float, float, str], ...] | None = None,
    cefr_guidance: dict[str, dict[str, str]] | None = None,
    weave_examples: dict[str, str] | None = None,
    ambiguous_words: frozenset[str] = frozenset(),
    base_suffixes: tuple[str, ...] | None = None,
    target_suffixes: tuple[str, ...] | None = None,
    accept_language: str | None = None,
    segmenter: DiglotSegmenter | None = None,
) -> LanguagePair:
    """Assemble a :class:`LanguagePair` from two :class:`LanguageProfile` instances.

    Automatically selects :class:`CrossScriptSegmenter` when ``base.script != target.script``
    and :class:`SameScriptHMMSegmenter` when both languages share a writing system.
    """
    resolved_id = (pair_id or f"{base.code}-{target.code}").strip().lower()
    cleaned_aliases = tuple(
        dict.fromkeys(
            alias.strip().lower()
            for alias in aliases
            if alias and alias.strip().lower() != resolved_id
        )
    )

    if segmenter is None:
        if base.script != target.script:
            segmenter = CrossScriptSegmenter(
                base_code=base.code,
                target_code=target.code,
                base_script=base.script,
                target_script=target.script,
            )
        else:
            segmenter = SameScriptHMMSegmenter(
                base_code=base.code,
                target_code=target.code,
                base_words=base.hmm_words or base.stopwords,
                target_words=target.hmm_words or target.stopwords,
                ambiguous_words=ambiguous_words,
                target_accents=target.accent_chars,
                base_accents=base.accent_chars,
                target_suffixes=target.hmm_suffixes if target_suffixes is None else target_suffixes,
                base_suffixes=base.hmm_suffixes if base_suffixes is None else base_suffixes,
                word_re=union_word_patterns(base.word_pattern, target.word_pattern),
            )

    return LanguagePair(
        id=resolved_id,
        base=base,
        target=target,
        segmenter=segmenter,
        shelves=shelves or default_shelves(base, target),
        aliases=cleaned_aliases,
        accept_language=accept_language or _default_accept_language(base, target),
        cefr_guidance=dict(cefr_guidance) if cefr_guidance else {},
        weave_examples=dict(weave_examples) if weave_examples else {},
    )

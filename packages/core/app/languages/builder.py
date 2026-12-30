"""One-call composer for assembling :class:`LanguagePair` objects from profiles."""

from __future__ import annotations

from collections.abc import Sequence

from .types import (
    CrossScriptSegmenter,
    DiglotSegmenter,
    HanOverlapSegmenter,
    LanguagePair,
    LanguageProfile,
    SameScriptHMMSegmenter,
    union_word_patterns,
)

EN_ES_AMBIGUOUS = frozenset("no a me he son as has sea".split())

EN_FR_AMBIGUOUS = frozenset(
    "a an on or as me son par pour art air fin plan point "
    "simple general possible impossible important culture".split()
)

ES_FR_AMBIGUOUS = frozenset(
    "a de en entre la le les me ni que se si son te tu un bien mal fin plan "
    "simple general social total final local central normal "
    "original capital animal hotel base par sur".split()
)

EN_DE_AMBIGUOUS = frozenset(
    "in an am so man hand land arm war was hat art all name ring gold wind kind "
    "plan ball bank film hotel text park sport system problem model material "
    "normal real global digital solar warm winter bus start stop".split()
)

DE_ES_AMBIGUOUS = frozenset(
    "es da mal tu bar bus plan hotel film material normal real "
    "global digital solar total final original "
    "ideal moral formal legal fatal vital "
    "universal motor autor humor radio piano "
    "arena drama cafe sofa pasta pizza taxi club chef".split()
)

DE_FR_AMBIGUOUS = frozenset(
    "an des du mal ton bon art bar bus plan hotel film sport chef "
    "club taxi cafe sofa radio piano base code mode note rose route suite zone "
    "normal global digital total final original "
    "ideal moral legal fatal vital national international nation "
    "station region religion version vision mission passion position "
    "tradition information situation minute moment element instrument "
    "argument talent patient agent salon orange olive "
    "banane tomate chance service tour".split()
)

EN_IT_AMBIGUOUS = frozenset(
    "a in no me come via piano pasta pizza opera tempo solo duo trio "
    "radio hotel bar bus taxi film sport gas note base "
    "data area idea arena studio video audio extra ultra".split()
)

ES_IT_AMBIGUOUS = frozenset(
    "a con da e la le lo me mi no o se si su te ti un una uno solo "
    "casa mano cosa parte caso punto modo forma arte musica cultura "
    "idea problema sistema base".split()
)

FR_IT_AMBIGUOUS = frozenset(
    "a il la le ma me ne non se si te tu un solo piano opera tempo studio "
    "radio hotel bar bus taxi film sport base note rose generale".split()
)

DE_IT_AMBIGUOUS = frozenset(
    "in da solo piano pasta pizza tempo radio hotel bar "
    "bus taxi film sport arena studio video audio extra ultra base note".split()
)

EN_PT_AMBIGUOUS = frozenset(
    "a no me do as bar hotel radio piano drama arena area data base "
    "real normal local total final natural central social animal capital "
    "hospital material".split()
)

ES_PT_AMBIGUOUS = frozenset(
    "a ante contra de desde durante e entre para por sobre o que como "
    "no mas menos mal todo toda todos todas cada algo nada ser estar "
    "poder querer saber ver dar ir casa vida mundo dia parte caso forma "
    "modo lugar grupo numero grande dos semana tarde".split()
)

FR_PT_AMBIGUOUS = frozenset(
    "a de la mal me mes ou que se te tu general social total final local "
    "central normal original capital animal hotel base bar radio piano".split()
)

DE_PT_AMBIGUOUS = frozenset(
    "da so um bar hotel radio piano drama arena base real normal global "
    "digital total final original ideal moral formal legal fatal vital "
    "motor autor humor".split()
)

IT_PT_AMBIGUOUS = frozenset(
    "a da e la me o se te solo quando quanto casa tempo parte caso modo "
    "forma arte musica cultura problema sistema base".split()
)

EN_SUFFIXES_FOR_FR: tuple[str, ...] = ("ing", "ough", "ness", "ship", "ight", "ould")
FR_SUFFIXES_FOR_EN: tuple[str, ...] = ("ique", "iques", "eur", "euse", "aient", "ité", "ités")

SAME_SCRIPT_AMBIGUOUS_WORDS: dict[tuple[str, str], frozenset[str]] = {
    ("en", "es"): EN_ES_AMBIGUOUS,
    ("en", "fr"): EN_FR_AMBIGUOUS,
    ("es", "fr"): ES_FR_AMBIGUOUS,
    ("de", "en"): EN_DE_AMBIGUOUS,
    ("de", "es"): DE_ES_AMBIGUOUS,
    ("de", "fr"): DE_FR_AMBIGUOUS,
    ("en", "it"): EN_IT_AMBIGUOUS,
    ("es", "it"): ES_IT_AMBIGUOUS,
    ("fr", "it"): FR_IT_AMBIGUOUS,
    ("de", "it"): DE_IT_AMBIGUOUS,
    ("en", "pt"): EN_PT_AMBIGUOUS,
    ("es", "pt"): ES_PT_AMBIGUOUS,
    ("fr", "pt"): FR_PT_AMBIGUOUS,
    ("de", "pt"): DE_PT_AMBIGUOUS,
    ("it", "pt"): IT_PT_AMBIGUOUS,
}

SAME_SCRIPT_SUFFIX_OVERRIDES: dict[tuple[str, str], dict[str, tuple[str, ...]]] = {
    ("en", "fr"): {"en": EN_SUFFIXES_FOR_FR, "fr": FR_SUFFIXES_FOR_EN},
}


def _pair_key(code_a: str, code_b: str) -> tuple[str, str]:
    a, b = code_a.strip().lower(), code_b.strip().lower()
    return (a, b) if a <= b else (b, a)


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
    cefr_guidance_overrides: dict[str, dict[str, str]] | None = None,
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
        if {base.script, target.script} == {"cjk", "kana"}:
            cjk_profile = base if base.script == "cjk" else target
            segmenter = HanOverlapSegmenter(
                base_code=base.code,
                target_code=target.code,
                base_script=base.script,
                target_script=target.script,
                zh_words=cjk_profile.stopwords or cjk_profile.function_words,
            )
        elif base.script != target.script:
            segmenter = CrossScriptSegmenter(
                base_code=base.code,
                target_code=target.code,
                base_script=base.script,
                target_script=target.script,
            )
        else:
            key = _pair_key(base.code, target.code)
            default_ambig = SAME_SCRIPT_AMBIGUOUS_WORDS.get(key, frozenset())
            resolved_ambig = default_ambig | ambiguous_words
            suffix_overrides = SAME_SCRIPT_SUFFIX_OVERRIDES.get(key, {})
            resolved_base_suffixes = (
                suffix_overrides.get(base.code.strip().lower(), base.hmm_suffixes)
                if base_suffixes is None
                else base_suffixes
            )
            resolved_target_suffixes = (
                suffix_overrides.get(target.code.strip().lower(), target.hmm_suffixes)
                if target_suffixes is None
                else target_suffixes
            )
            segmenter = SameScriptHMMSegmenter(
                base_code=base.code,
                target_code=target.code,
                base_words=base.hmm_words or base.stopwords,
                target_words=target.hmm_words or target.stopwords,
                ambiguous_words=resolved_ambig,
                target_accents=target.accent_chars,
                base_accents=base.accent_chars,
                target_suffixes=resolved_target_suffixes,
                base_suffixes=resolved_base_suffixes,
                target_proclitics=target.hmm_proclitics,
                base_proclitics=base.hmm_proclitics,
                word_re=union_word_patterns(base.word_pattern, target.word_pattern),
            )

    if cefr_guidance is not None and cefr_guidance_overrides is not None:
        raise ValueError("Cannot pass both 'cefr_guidance' and 'cefr_guidance_overrides'")

    if cefr_guidance is not None:
        resolved_cefr = {level: dict(fields) for level, fields in cefr_guidance.items()}
    else:
        resolved_cefr = (
            {level: dict(fields) for level, fields in target.cefr_guidance.items()}
            if target.cefr_guidance
            else {}
        )
        if cefr_guidance_overrides:
            for level, fields in cefr_guidance_overrides.items():
                merged = dict(resolved_cefr.get(level, {}))
                merged.update(fields)
                resolved_cefr[level] = merged
    resolved_examples = (
        dict(weave_examples)
        if weave_examples is not None
        else (dict(target.weave_examples) if target.weave_examples else {})
    )

    return LanguagePair(
        id=resolved_id,
        base=base,
        target=target,
        segmenter=segmenter,
        shelves=shelves or default_shelves(base, target),
        aliases=cleaned_aliases,
        accept_language=accept_language or _default_accept_language(base, target),
        cefr_guidance=resolved_cefr,
        weave_examples=resolved_examples,
    )

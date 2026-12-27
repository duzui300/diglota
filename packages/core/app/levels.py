"""Learner-facing difficulty settings for an imported lesson.

Three independent dials shape a woven lesson: target-language ratio,
CEFR level (grammar, vocabulary, gloss density), and weave grain
(mixed phrase/clause vs whole sentences). Every template uses clean
``{base}`` and ``{target}`` placeholders so any registered pair renders
naturally without string-replacement hacks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any

from .languages import DEFAULT_PAIR, LanguagePair


@dataclass(frozen=True)
class Level:
    code: str
    name: str
    grammar: str
    vocabulary: str
    gloss_rate: str
    suggested_ratio: float


# Language-neutral templates used when a pair does not supply custom CEFR guidance.
_LEVEL_TEMPLATES: tuple[Level, ...] = (
    Level(
        code="A1",
        name="Beginner",
        grammar=(
            "simple present-tense sentences and core connectors; "
            "short, direct clauses without complex subordination."
        ),
        vocabulary=(
            "the highest-frequency nouns and verbs -- things, people, and everyday "
            "actions. Concrete words a beginner meets in their first weeks."
        ),
        gloss_rate="almost every {target} phrase",
        suggested_ratio=0.22,
    ),
    Level(
        code="A2",
        name="Elementary",
        grammar=(
            "everyday past, present, and near-future tenses with common clause connectors; "
            "avoid rare literary or heavily subordinated structures."
        ),
        vocabulary=(
            "common everyday verbs, nouns, and frequent multi-word expressions "
            "rather than single rare words."
        ),
        gloss_rate="most {target} phrases",
        suggested_ratio=0.30,
    ),
    Level(
        code="B1",
        name="Intermediate",
        grammar=(
            "most everyday tenses, natural clause connectives, and standard "
            "subordinate clauses used in essays and journalism."
        ),
        vocabulary=(
            "verbal phrases, discourse connectors, and everyday idiomatic frames "
            "that hold an argument together."
        ),
        gloss_rate="about a third of them",
        suggested_ratio=0.40,
    ),
    Level(
        code="B2",
        name="Upper intermediate",
        grammar=(
            "complex subordination, passive and impersonal constructions, and "
            "longer multi-clause sentences."
        ),
        vocabulary=(
            "abstract and academic vocabulary; hedged constructions; "
            "idioms that remain transparent from their parts."
        ),
        gloss_rate="only where the meaning is not obvious",
        suggested_ratio=0.50,
    ),
    Level(
        code="C1",
        name="Advanced",
        grammar=(
            "full grammatical range, including literary or formal register and "
            "deliberate variation in sentence length and rhythm."
        ),
        vocabulary=(
            "idiomatic and technical register -- set phrases, collocations, and "
            "figurative language that a literal reading would get wrong."
        ),
        gloss_rate="rarely, and only for true idioms",
        suggested_ratio=0.60,
    ),
    Level(
        code="C2",
        name="Mastery",
        grammar=(
            "full native-like grammatical mastery, subtle register shifts, and "
            "nuanced literary or rhetorical constructions."
        ),
        vocabulary=(
            "domain-specific, literary, and culturally nuanced expressions, "
            "idioms, and precise collocations."
        ),
        gloss_rate="almost never, only for obscure or culturally opaque idioms",
        suggested_ratio=0.68,
    ),
)

_AUTO_LEVEL_TEMPLATE = Level(
    code="auto",
    name="Let the app estimate",
    grammar="match the complexity of the article's own argument",
    vocabulary="whatever the article itself makes useful",
    gloss_rate="about a third of them",
    suggested_ratio=0.38,
)

_AMOUNT_TEMPLATES: tuple[tuple[str, float, str], ...] = (
    ("Light", 0.22, "short {target} phrases inside comfortable {base}"),
    ("Balanced", 0.38, "a real weave: the two languages trade off"),
    ("Strong", 0.52, "{target} carries whole clauses; {base} scaffolds"),
    ("Immersion", 0.68, "{target}-dominant; {base} for the hard parts only"),
)

DEFAULT_LEVEL = "auto"
MIN_RATIO = 0.15
MAX_RATIO = 0.75


def _format_template(template: str, pair: LanguagePair) -> str:
    return template.replace("{base}", pair.base.name).replace("{target}", pair.target.name)


@dataclass(frozen=True)
class Weave:
    code: str
    name: str
    blurb: str
    instruction: str
    example: str
    mixes_within_a_sentence: bool


_WEAVE_TEMPLATES: tuple[Weave, ...] = (
    Weave(
        code="chunk",
        name="Mixed, as it reads best",
        blurb=(
            "The weaver picks the unit per sentence: a phrase, a clause, a whole sentence, "
            "and both languages may share one sentence. Denser practice per line, and the "
            "form that adapts most to the article."
        ),
        instruction=(
            "Work sentence by sentence, and in each one use whatever unit reads best: swap a "
            "phrase, turn over a clause, or translate the whole sentence into {target}. Mixed "
            "sentences are allowed here -- {base} and {target} may share one sentence -- so a "
            "sentence can be half {base} and half {target} where that is the natural way to "
            "render it. Never translate word by word, and never leave a translation so mixed "
            "that neither language can be read on its own."
        ),
        example=(
            "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
            "{base} glosses in (*...*) right after phrases whose meaning is not obvious."
        ),
        mixes_within_a_sentence=True,
    ),
    Weave(
        code="sentence",
        name="Whole sentences only",
        blurb=(
            "Some sentences are entirely {target} and the rest entirely {base}, so each one "
            "is read with one language in your head rather than switching mid-clause."
        ),
        instruction=(
            "Choose whole sentences to turn over into {target}, and translate each one "
            "completely. A {target} sentence must be {target} throughout and a {base} "
            "sentence must stay {base} throughout -- never mix the two languages inside "
            "one sentence. Choose which ones by length and importance so the total lands "
            "near the amount below: at a light target take the longer, more contentful "
            "sentences and leave the short ones in {base}."
        ),
        example=(
            "  Alternate whole {target} sentences with untouched {base} sentences so every "
            "sentence stays cleanly in a single language."
        ),
        mixes_within_a_sentence=False,
    ),
)

_WEAVE_TEMPLATE_BY_CODE: dict[str, Weave] = {w.code: w for w in _WEAVE_TEMPLATES}
_LEVEL_TEMPLATE_BY_CODE: dict[str, Level] = {
    **{lvl.code: lvl for lvl in _LEVEL_TEMPLATES},
    "auto": _AUTO_LEVEL_TEMPLATE,
}


@dataclass(frozen=True)
class ScaleLevel:
    code: str
    name: str
    cefr_band: str
    rank: int


# Declarative proficiency scale registry mapping native codes to CEFR bands and ranks.
SCALE_REGISTRY: dict[str, tuple[ScaleLevel, ...]] = {
    "CEFR": (
        ScaleLevel("A1", "Beginner", "A1", 1),
        ScaleLevel("A2", "Elementary", "A2", 2),
        ScaleLevel("B1", "Intermediate", "B1", 3),
        ScaleLevel("B2", "Upper intermediate", "B2", 4),
        ScaleLevel("C1", "Advanced", "C1", 5),
        ScaleLevel("C2", "Mastery", "C2", 6),
    ),
    "JLPT": (
        ScaleLevel("N5", "Beginner", "A1", 1),
        ScaleLevel("N4", "Elementary", "A2", 2),
        ScaleLevel("N3", "Intermediate", "B1", 3),
        ScaleLevel("N2", "Upper intermediate", "B2", 4),
        ScaleLevel("N1", "Advanced", "C1", 5),
    ),
    "TOPIK": (
        ScaleLevel("TOPIK I-1", "Beginner", "A1", 1),
        ScaleLevel("TOPIK I-2", "Elementary", "A2", 2),
        ScaleLevel("TOPIK II-3", "Intermediate", "B1", 3),
        ScaleLevel("TOPIK II-4", "Upper intermediate", "B2", 4),
        ScaleLevel("TOPIK II-5", "Advanced", "C1", 5),
        ScaleLevel("TOPIK II-6", "Mastery", "C2", 6),
    ),
    "HSK": (
        ScaleLevel("HSK 1", "Beginner", "A1", 1),
        ScaleLevel("HSK 2", "Elementary", "A2", 2),
        ScaleLevel("HSK 3", "Intermediate", "B1", 3),
        ScaleLevel("HSK 4", "Upper intermediate", "B2", 4),
        ScaleLevel("HSK 5", "Advanced", "C1", 5),
        ScaleLevel("HSK 6", "Mastery", "C2", 6),
    ),
}

_COMPACT_RE = re.compile(r"[\s_-]+")


def _normalize_level_key(raw: str) -> str:
    return " ".join(raw.strip().upper().split())


def _compact_level_key(raw: str) -> str:
    return _COMPACT_RE.sub("", raw.strip().upper())


def _build_scale_index(specs: tuple[ScaleLevel, ...]) -> tuple[dict[str, ScaleLevel], dict[str, ScaleLevel]]:
    by_norm = {_normalize_level_key(s.code): s for s in specs}
    by_compact = {_compact_level_key(s.code): s for s in specs}
    return by_norm, by_compact


_SCALE_INDEX: dict[str, tuple[dict[str, ScaleLevel], dict[str, ScaleLevel]]] = {
    scale: _build_scale_index(specs) for scale, specs in SCALE_REGISTRY.items()
}


def _lookup_scale_spec(raw: str, pair: LanguagePair) -> ScaleLevel | None:
    scale = (pair.target.proficiency_scale or "CEFR").strip().upper()
    norm = _normalize_level_key(raw)
    compact = _compact_level_key(raw)
    if scale in _SCALE_INDEX:
        by_norm, by_compact = _SCALE_INDEX[scale]
        hit = by_norm.get(norm) or by_compact.get(compact)
        if hit is not None:
            return hit
    profile_levels = pair.target.proficiency_levels or ()
    for idx, code in enumerate(profile_levels):
        if _normalize_level_key(code) == norm or _compact_level_key(code) == compact:
            band = _LEVEL_TEMPLATES[min(idx, len(_LEVEL_TEMPLATES) - 1)]
            return ScaleLevel(code=code, name=band.name, cefr_band=band.code, rank=idx + 1)
    return None


def validate_profile_level(raw: Any, *, pair: LanguagePair | None = None) -> str | None:
    """Validate a candidate level code strictly against ``pair.target.proficiency_levels``."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    resolved = pair or DEFAULT_PAIR
    profile_levels = resolved.target.proficiency_levels or ()
    norm = _normalize_level_key(raw)
    compact = _compact_level_key(raw)
    for code in profile_levels:
        if _normalize_level_key(code) == norm or _compact_level_key(code) == compact:
            return code
    return None


def _resolve_level_template(
    level: Level | str | None, *, pair: LanguagePair | None = None
) -> tuple[Level, str, str]:
    raw_code = level.code if isinstance(level, Level) else (str(level).strip() if level else "")
    if not raw_code or raw_code.lower() == DEFAULT_LEVEL:
        return _AUTO_LEVEL_TEMPLATE, _AUTO_LEVEL_TEMPLATE.code, _AUTO_LEVEL_TEMPLATE.name
    if pair is not None:
        spec = _lookup_scale_spec(raw_code, pair)
        if spec is not None:
            band = _LEVEL_TEMPLATE_BY_CODE.get(spec.cefr_band, _AUTO_LEVEL_TEMPLATE)
            return band, spec.code, spec.name
    template = (
        _LEVEL_TEMPLATE_BY_CODE.get(raw_code.lower())
        or _LEVEL_TEMPLATE_BY_CODE.get(raw_code.upper())
        or _AUTO_LEVEL_TEMPLATE
    )
    return template, template.code, template.name


def level_for(level: Level | str | None, *, pair: LanguagePair | None = None) -> Level:
    """Return a level adapted to ``pair``'s native scale and CEFR guidance."""
    resolved = pair or DEFAULT_PAIR
    template, code, name = _resolve_level_template(level, pair=resolved)
    guidance = (resolved.cefr_guidance or {}).get(template.code)
    if guidance:
        return replace(
            template,
            code=code,
            name=name,
            grammar=_format_template(guidance.get("grammar", template.grammar), resolved),
            vocabulary=_format_template(guidance.get("vocabulary", template.vocabulary), resolved),
            gloss_rate=_format_template(guidance.get("gloss_rate", template.gloss_rate), resolved),
        )
    return replace(
        template,
        code=code,
        name=name,
        grammar=_format_template(template.grammar, resolved),
        vocabulary=_format_template(template.vocabulary, resolved),
        gloss_rate=_format_template(template.gloss_rate, resolved),
    )


def weave_for(weave: Weave | str | None, *, pair: LanguagePair | None = None) -> Weave:
    """Return a weave grain adapted to ``pair``'s languages and worked example."""
    resolved = pair or DEFAULT_PAIR
    code = resolve_weave(weave).code
    template = _WEAVE_TEMPLATE_BY_CODE[code]
    example = (resolved.weave_examples or {}).get(code)
    return replace(
        template,
        blurb=_format_template(template.blurb, resolved),
        instruction=_format_template(template.instruction, resolved),
        example=_format_template(example or template.example, resolved),
    )


def amounts_for(*, pair: LanguagePair | None = None) -> tuple[tuple[str, float, str], ...]:
    resolved = pair or DEFAULT_PAIR
    return tuple(
        (label, ratio, _format_template(note, resolved))
        for label, ratio, note in _AMOUNT_TEMPLATES
    )


# Default materialized constants for DEFAULT_PAIR (en-es).
LEVELS: tuple[Level, ...] = tuple(
    level_for(template.code, pair=DEFAULT_PAIR) for template in _LEVEL_TEMPLATES
)
BY_CODE: dict[str, Level] = {
    **{level.code: level for level in LEVELS},
    "auto": level_for("auto", pair=DEFAULT_PAIR),
}
AMOUNTS: tuple[tuple[str, float, str], ...] = amounts_for(pair=DEFAULT_PAIR)

DEFAULT_WEAVE = "chunk"
WEAVES: tuple[Weave, ...] = tuple(
    replace(
        template,
        blurb=_format_template(template.blurb, DEFAULT_PAIR),
        instruction=_format_template(template.instruction, DEFAULT_PAIR),
        example=(DEFAULT_PAIR.weave_examples or {}).get(template.code)
        or _format_template(template.example, DEFAULT_PAIR),
    )
    for template in _WEAVE_TEMPLATES
)
BY_WEAVE: dict[str, Weave] = {weave.code: weave for weave in WEAVES}


def resolve_level(code: str | None, *, pair: LanguagePair | None = None) -> Level:
    """Look up a level for ``pair``'s proficiency scale, falling back to 'auto'."""
    if pair is None:
        if not code:
            return BY_CODE[DEFAULT_LEVEL]
        raw = code.strip()
        return BY_CODE.get(raw.lower()) or BY_CODE.get(raw.upper()) or BY_CODE[DEFAULT_LEVEL]
    if not code or code.strip().lower() == DEFAULT_LEVEL:
        return level_for(DEFAULT_LEVEL, pair=pair)
    spec = _lookup_scale_spec(code, pair)
    if spec is None:
        return level_for(DEFAULT_LEVEL, pair=pair)
    return level_for(spec.code, pair=pair)


def clamp_ratio(value: float | None, level: Level) -> float:
    """Clamp a requested amount, defaulting to the level's suggestion."""
    if value is None:
        return level.suggested_ratio
    try:
        number = float(value)
    except (TypeError, ValueError):
        return level.suggested_ratio
    if number > 1.0:
        number = number / 100.0
    return max(MIN_RATIO, min(MAX_RATIO, number))


def resolve_weave(code: Weave | str | None) -> Weave:
    """Look up a weave grain by instance, code, or human-readable name."""
    if isinstance(code, Weave):
        return code
    if not code:
        return BY_WEAVE[DEFAULT_WEAVE]
    key = str(code).strip().lower()
    if key in BY_WEAVE:
        return BY_WEAVE[key]
    hits = [weave for weave in WEAVES if key in weave.name.lower()]
    return hits[0] if len(hits) == 1 else BY_WEAVE[DEFAULT_WEAVE]


def weave_options(*, pair: LanguagePair | None = None) -> list[dict[str, str]]:
    return [
        {"code": w.code, "name": w.name, "blurb": w.blurb, "example": w.example}
        for w in (weave_for(weave, pair=pair) for weave in WEAVES)
    ]


def tolerance_for(target: float, weave: Weave | str | None = None) -> float:
    """How far the measured weave may drift before it is regenerated."""
    resolved = resolve_weave(weave)
    if not resolved.mixes_within_a_sentence:
        return max(0.10, min(0.20, target * 0.5))
    return max(0.06, min(0.14, target * 0.35))


def describe(
    level: Level,
    ratio: float,
    weave: Weave | str | None = None,
    what: str = "article",
    *,
    pair: LanguagePair | None = None,
) -> str:
    """One line the UI can show under the controls, in plain language."""
    resolved_pair = pair or DEFAULT_PAIR
    target_name = resolved_pair.target.name
    base_name = resolved_pair.base.name
    localized_level = level_for(level, pair=resolved_pair)
    percent = round(ratio * 100)
    resolved = weave_for(weave, pair=resolved_pair)
    if resolved.mixes_within_a_sentence:
        if ratio <= 0.26:
            feel = f"Easy going: the {target_name} arrives in short, frequent bursts."
        elif ratio <= 0.44:
            feel = "A genuine weave: roughly every other sentence turns over."
        elif ratio <= 0.58:
            feel = f"Demanding: {target_name} holds the argument and {base_name} fills the gaps."
        else:
            feel = f"Immersion: you will be reading {target_name}, with {base_name} for the hard parts."
    else:
        if ratio <= 0.26:
            feel = f"Easy going: a {target_name} sentence every few lines, the rest untouched."
        elif ratio <= 0.44:
            feel = f"A genuine weave: you alternate between whole {target_name} and {base_name} sentences."
        elif ratio <= 0.58:
            feel = f"Demanding: most sentences are {target_name}, and the {base_name} ones are the break."
        else:
            feel = f"Immersion: nearly every sentence is {target_name}."

    if localized_level.code == "auto":
        kind = f"The app will judge the level from the {what} itself."
    else:
        kind = f"{localized_level.name}: {localized_level.grammar.split(';')[0].strip()}."
    return f"{feel} About {percent}% {target_name}. {kind}"


def options(*, pair: LanguagePair | None = None) -> dict:
    """The whole taxonomy, for the import dialog to render."""
    resolved = pair or DEFAULT_PAIR
    profile_codes = resolved.target.proficiency_levels or tuple(lvl.code for lvl in _LEVEL_TEMPLATES)
    localized_levels = [level_for(code, pair=resolved) for code in (*profile_codes, DEFAULT_LEVEL)]
    return {
        "levels": [
            {
                "code": level.code,
                "name": level.name,
                "grammar": level.grammar,
                "vocabulary": level.vocabulary,
                "gloss_rate": level.gloss_rate,
                "suggested_ratio": level.suggested_ratio,
            }
            for level in localized_levels
        ],
        "weaves": weave_options(pair=pair),
        "amounts": [
            {"label": label, "ratio": ratio, "note": note}
            for label, ratio, note in amounts_for(pair=pair)
        ],
        "min_ratio": MIN_RATIO,
        "max_ratio": MAX_RATIO,
        "default_level": DEFAULT_LEVEL,
        "default_weave": DEFAULT_WEAVE,
    }

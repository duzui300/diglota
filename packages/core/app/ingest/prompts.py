"""Prompt construction and LLM-backed focus vocabulary & anchor generation."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from ..languages import DEFAULT_PAIR, LanguagePair
from ..levels import Level, Weave, level_for, validate_profile_level, weave_for
from ..llm import LLMClient
from .compat import call_compat
from .models import (
    PARAGRAPH_MARK,
    ImportError_,
    WeaveClientContext,
    _clean_deck_words,
    _focus_gloss,
    _focus_target,
    _prioritize_taught,
    _sample_text,
    _UsageCounter,
    resolve_weave_context,
)


class FocusVocabulary(list[dict[str, str]]):
    """Focus vocabulary items paired with an optional validated native level."""

    def __init__(
        self,
        items: Sequence[dict[str, str]] = (),
        *,
        inferred_level: str | None = None,
    ) -> None:
        super().__init__(items)
        self.inferred_level: str | None = inferred_level


def _normalize_focus_items(items: object, count: int) -> list[dict[str, str]]:
    if not isinstance(items, list) or not items:
        raise ImportError_("the tutor did not return a usable vocabulary list")
    normalized: list[dict[str, str]] = []
    for raw_item in items:
        if not isinstance(raw_item, dict):
            continue
        term = _focus_target(raw_item)
        if not term:
            continue
        gloss = _focus_gloss(raw_item)
        normalized.append({**raw_item, "target": term, "gloss": gloss, "es": term, "en": gloss})
        if len(normalized) >= count:
            break
    if not normalized:
        raise ImportError_("the tutor did not return a usable vocabulary list")
    return normalized


def choose_focus_vocabulary(
    tutor: WeaveClientContext | LLMClient,
    *,
    title: str,
    text: str,
    count: int = 6,
    level: Level | None = None,
    already_taught: Sequence[str] | None = None,
    pair: LanguagePair | None = None,
    usage: _UsageCounter | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> list[dict[str, str]]:
    """Pick the phrases the lesson will teach, before any weaving happens."""
    ctx = resolve_weave_context(tutor, pair=pair)
    resolved = ctx.pair or DEFAULT_PAIR
    target_name = resolved.target.name
    base_name = resolved.base.name
    level = level_for(level, pair=resolved)
    level_rules = (
        f"The learner is at roughly {level.code} ({level.name}). Choose words and "
        f"constructions at that level: {level.vocabulary}"
        if level.code != "auto"
        else f"Choose words and constructions at roughly the level of the article: {level.vocabulary}"
    )
    avoid_block = ""
    if already_taught:
        chosen_avoid, omitted = _prioritize_taught(already_taught, text, limit=50)
        if chosen_avoid:
            listed = "\n".join(f"- {item}" for item in chosen_avoid)
            more = f"\n(and {omitted} more, also already taught)" if omitted else ""
            avoid_block = f"""
The reader has already been taught these -- they are in lessons they have, or in their
own deck. Do not choose any of them again. Pick the words and constructions *this*
passage actually uses that are not on the list: the point of a new lesson is that it
adds something rather than teaching the same few phrases for the tenth time.

{listed}{more}
"""
    sample = _sample_text(text, 5000)
    focus_guidance = (
        resolved.target.focus_guidance
        or "include at least two multi-word constructions (for example a compound verb, "
        "a discourse connector, or an idiomatic phrase) rather than only single nouns."
    )
    scale = resolved.target.proficiency_scale or "CEFR"
    levels = resolved.target.proficiency_levels or ("A1", "A2", "B1", "B2", "C1")
    level_range = f"{levels[0]}-{levels[-1]}" if len(levels) >= 2 else levels[0]
    prompt = f"""You are choosing the vocabulary to teach in a diglot lesson built from this article.

Choose exactly {count} {target_name} words or short phrases that:
- recur naturally in a text like this, so they can appear several times;
- are useful to a {base_name} speaker who reads but does not yet write {target_name};
- {focus_guidance}
- appear in the text below: pick what this passage actually says, not what a text
  like it might say.

{level_rules}
Do not repeat what is essentially the same item twice (for example, do not return
two inflected variants of the same lemma, or both a bare phrase and its verb-wrapped form).
{avoid_block}
Return JSON:
{{
  "items": [
    {{
      "target": "the {target_name}, in the form it would appear in a sentence",
      "gloss": "its {base_name} meaning, 1-4 words",
      "kind": "one of: verb, noun, adjective, connector, phrase",
      "why": "why this is worth teaching here, at most 12 words"
    }}
  ],
  "level": "the {scale} level of the {target_name} you actually chose, {level_range}"
}}

Title: {title}

---
{sample}
---"""
    if cancel_check is not None:
        cancel_check()
    data, llm_res = call_compat(
        ctx.client.complete_json,
        prompt,
        system=resolved.system_prompt(),
        max_tokens=4000,
        cancel_check=cancel_check,
    )
    if usage is not None:
        usage.add(llm_res)
    items = data.get("items") if isinstance(data, dict) else None
    normalized = _normalize_focus_items(items, count)
    raw_level = data.get("level") if isinstance(data, dict) else None
    inferred_level = validate_profile_level(raw_level, pair=resolved)
    return FocusVocabulary(normalized, inferred_level=inferred_level)


def _density_and_distribution(
    *, mixes_within: bool, target: float, target_name: str, base_name: str
) -> tuple[str, str]:
    if mixes_within:
        if target <= 0.18:
            density = (
                f"A very light touch: roughly one sentence in four or five carries any {target_name} "
                "at all, and inside it a phrase is usually enough. At this amount a whole "
                "translated sentence will put you over, unless the sentences are long."
            )
        elif target <= 0.28:
            density = (
                f"A light weave: roughly every second or third sentence carries {target_name}. In "
                "each one, either swap a phrase or turn the whole sentence over -- the second "
                "is often the better read when the sentence is short. Most sentences should "
                f"still be entirely {base_name}."
            )
        elif target <= 0.45:
            density = (
                f"A middle weave: roughly every other sentence carries {target_name}, and the ones "
                "that do can turn over most of their length, or all of it."
            )
        else:
            density = (
                f"A heavy weave: most sentences should be substantially or wholly {target_name}, with "
                f"{base_name} carrying only the parts that would be hard to follow."
            )
        distribution = (
            f"- Distribute the {target_name} rather than concentrating it: do not leave a run of "
            f"sentences in {base_name} and then translate a whole paragraph at once."
        )
        return density, distribution

    if target <= 0.18:
        density = (
            "A very light weave. Turn over roughly one sentence in four or five, and "
            f"choose the longer ones -- a single long {target_name} sentence is easier to read "
            "than three short ones, and easier to keep near the target."
        )
    elif target <= 0.28:
        density = (
            "A light weave. Turn over roughly one sentence in three, preferring the "
            "longer and more contentful ones. On a page of a dozen sentences, three or "
            f"four should be {target_name} and the rest should be untouched {base_name}."
        )
    elif target <= 0.45:
        density = (
            "A middle weave: roughly every other sentence, alternating rather than in "
            "blocks, so the reader is never far from either language."
        )
    elif target <= 0.62:
        density = (
            f"A heavy weave: {target_name} for most sentences. The {base_name} ones are the break "
            "the reader gets, so spend them on the short or the hardest sentences."
        )
    else:
        density = (
            f"Immersion: nearly every sentence is {target_name}, with {base_name} left only for "
            "the sentences that would be unreadable otherwise."
        )
    distribution = (
        f"- Spread the {target_name} across the passage rather than piling it into one part: "
        f"most paragraphs should contain at least one {target_name} sentence and one {base_name} "
        "one, unless the amount is high enough that a paragraph has no room for both."
    )
    return density, distribution


def _reading_aid_rules(resolved: LanguagePair) -> str:
    aid_rules: list[str] = []
    for aid in resolved.active_reading_aids():
        aid_kind = aid.get("kind")
        if aid_kind not in ("ruby", "inline"):
            continue
        aid_id = aid.get("id")
        if aid_kind == "ruby" and aid_id == "furigana":
            aid_rules.append(
                "- For Japanese kanji words (in either base or target text), attach inline hiragana "
                "furigana using {kanji|kana} syntax (e.g. {市場|いちば}, {商店街|しょうてんがい}). "
                "Do not annotate pure kana or Latin words."
            )
        elif aid_kind == "ruby" and aid_id == "hanja":
            aid_rules.append(
                "- For notable Sino-Korean compounds, you may attach inline hanja using {hangul|hanja} "
                "syntax (e.g. {경제|經濟}). Keep native Korean words plain."
            )
        elif aid_kind == "ruby" and aid_id == "pinyin":
            aid_rules.append(
                "- For Mandarin Chinese Hanzi words (in either base or target text), attach inline "
                "Pinyin with tone marks using {hanzi|pinyin} syntax (e.g. {市场|shìchǎng}, {茶馆|cháguǎn}). "
                "Do not annotate Latin words."
            )
        elif aid_kind == "inline" and aid_id == "tashkeel":
            aid_rules.append(
                "- For Arabic target words, include inline vocalization marks (harakat/tashkeel: "
                "fatha, kasra, damma, sukun, shadda, tanwin) directly on the Arabic script "
                "(e.g. كِتَابٌ, مَرْحَباً). Do not wrap Arabic words in {base|aid} ruby brackets."
            )
    return ("\n" + "\n".join(aid_rules)) if aid_rules else ""


def _weave_prompt(
    *,
    chunk: str,
    focus: list[dict[str, str]],
    target: float,
    level: Level,
    weave: Weave | str | None = None,
    feedback: str | None = None,
    pair: LanguagePair | None = None,
    mature_words: Sequence[str] = (),
    review_words: Sequence[str] = (),
) -> str:
    """Build the weaving instruction parameterized for ``pair``."""
    resolved = pair or DEFAULT_PAIR
    target_name = resolved.target.name
    base_name = resolved.base.name
    localized_level = level_for(level, pair=resolved)
    grain = weave_for(weave, pair=resolved)
    vocab = "\n".join(f"  - {_focus_target(item)} ({_focus_gloss(item)})" for item in focus)
    mature = _clean_deck_words(mature_words, limit=30)
    review = _clean_deck_words(review_words, limit=15)
    deck_lines: list[str] = []
    if mature:
        deck_lines.append(
            f"- Mature vocabulary the learner already knows well (use these naturally in {target_name} "
            f"WITHOUT inline (*gloss*) parentheses): {', '.join(mature)}"
        )
    if review:
        deck_lines.append(
            f"- Review vocabulary the learner is actively practising (recycle 2 to 5 of these naturally "
            f"where they fit the topic): {', '.join(review)}"
        )
    deck_block = ("\n\nLearner deck context:\n" + "\n".join(deck_lines)) if deck_lines else ""
    feedback_block = f"\n\nYour previous attempt was rejected: {feedback}\n" if feedback else ""
    register = (
        f"The reader is learning at roughly {localized_level.code} ({localized_level.name}), so keep the "
        f"{target_name} to this range: {localized_level.grammar}"
        if localized_level.code != "auto"
        else f"Match the register of the original: {localized_level.grammar}"
    )
    density, distribution = _density_and_distribution(
        mixes_within=grain.mixes_within_a_sentence,
        target=target,
        target_name=target_name,
        base_name=base_name,
    )
    aid_rules_block = _reading_aid_rules(resolved)
    return f"""Rewrite the {base_name} passage below, weaving {target_name} into it for a {base_name} speaker learning {target_name}.

{grain.instruction}

Example of the transformation:
{grain.example}

{register}

Amount: roughly {target:.0%} of the words should end up {target_name} -- it is fine to be a little over or under, but do not overshoot. {density}

Rules:
- The author's meaning must survive exactly. Add nothing, cut nothing, do not summarise.
- Every sentence of the original must still be present, in order, and complete.
{distribution}
- Straight after a {target_name} phrase whose meaning is not obvious from the {base_name} around it, add the {base_name} in italics in parentheses: (*like this*). Do this for {localized_level.gloss_rate}.
- Bold a focus phrase the first two times it appears: **like this**.
- Leave proper nouns, work titles and quoted speech alone. Captions and photo credits are not prose: leave them in {base_name} and do not weave them.{aid_rules_block}

Use these focus phrases repeatedly, and bold them:
{vocab}{deck_block}

Output one paragraph per input paragraph, in order, separated by a line containing only {PARAGRAPH_MARK}. No headings, no commentary, no code fences.{feedback_block}

PASSAGE
{chunk}"""


def build_anchors(
    tutor: WeaveClientContext | LLMClient,
    *,
    title: str,
    woven: str,
    focus: list[dict[str, str]],
    already_explained: Sequence[str] | None = None,
    pair: LanguagePair | None = None,
    usage: _UsageCounter | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Generate the post-reading Recycled Vocabulary Box and Grammar Breakdown."""
    ctx = resolve_weave_context(tutor, pair=pair)
    resolved = ctx.pair or DEFAULT_PAIR
    target_name = resolved.target.name
    base_name = resolved.base.name
    avoid_block = ""
    if already_explained:
        chosen_avoid, _ = _prioritize_taught(already_explained, woven, limit=40)
        if chosen_avoid:
            listed = "\n".join(f"- {item}" for item in chosen_avoid)
            avoid_block = f"""
These constructions have already been explained in the reader's other lessons. Do not
write about them again unless this lesson is genuinely the clearest place to meet them:
pick the grammar this passage actually exercises that is not on this list.

{listed}
"""
    sample = _sample_text(woven, 6000)
    aid_rules_block = _reading_aid_rules(resolved)
    aid_section = (
        f"\nReading aid rules (apply to vocab headwords, examples, and grammar quotes):{aid_rules_block}\n"
        if aid_rules_block
        else ""
    )
    prompt = f"""Produce the post-reading anchors for this diglot lesson ({base_name} prose with {target_name} woven into it).

1. "vocab": for each focus item, the headword, its {base_name} gloss, and 2-3 examples
   of it **copied verbatim from the lesson text below**, each with a short {base_name}
   translation in italics in parentheses.
2. "grammar": exactly 3 notes on the grammar the lesson actually exercises.
   Each note names a construction, quotes a real sentence from the lesson, and
   explains in 2-4 sentences of {base_name} why it works that way and what a learner
   gets wrong about it. The sentence quoted must be in the lesson text below.
{aid_section}{avoid_block}
Return JSON:
{{
  "vocab": [
    {{"term": "headword / inflected forms", "gloss": "short {base_name} gloss", "examples": ["{target_name} sentence ({base_name} translation)", "..."]}}
  ],
  "grammar": [
    {{"title": "Name of the construction", "example": "the {target_name} sentence from the lesson", "explanation": "2-4 sentences of {base_name}"}}
  ]
}}

The lesson was built around these focus items:
{chr(10).join(f"- {_focus_target(i)} ({_focus_gloss(i)})" for i in focus)}

Title: {title}

---
{sample}
---"""
    if cancel_check is not None:
        cancel_check()
    data, llm_res = call_compat(
        ctx.client.complete_json,
        prompt,
        system=resolved.system_prompt(),
        max_tokens=6000,
        effort="low",
        cancel_check=cancel_check,
    )
    if usage is not None:
        usage.add(llm_res)
    vocab = data.get("vocab") if isinstance(data, dict) else None
    grammar = data.get("grammar") if isinstance(data, dict) else None
    return (
        [v for v in (vocab or []) if isinstance(v, dict) and v.get("term")],
        [g for g in (grammar or []) if isinstance(g, dict) and g.get("title")],
    )

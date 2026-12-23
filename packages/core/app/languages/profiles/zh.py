"""Mandarin Chinese language profile (``zh``)."""

from __future__ import annotations

import re
import unicodedata

from ..types import LanguageProfile, ReadingAid

ZH_WORD_PATTERN = r"[\u4e00-\u9fff\u3400-\u4dbf]+"
_ZH_RUN_RE = re.compile(ZH_WORD_PATTERN)

# Single-character particles and grammatical markers used as split boundaries
# during dependency-free Chinese tokenization of unspaced prose.
_ZH_SPLIT_CHARS = frozenset(
    "的了在是和与也都就而被把给让向从到对于着过呢吗吧啊很更最不没会能要想有这那我你他她它们"
)

_ZH_SINGLE_PARTICLES = ("了", "着", "过", "们")


def chinese_tokenize(text: str) -> list[str]:
    """Dependency-free Chinese tokenizer splitting on core particles and 2-char spans."""
    tokens: list[str] = []
    for run in _ZH_RUN_RE.findall(text or ""):
        buf: list[str] = []
        for ch in run:
            if ch in _ZH_SPLIT_CHARS:
                if buf:
                    _flush_zh_chunk("".join(buf), tokens)
                    buf.clear()
                tokens.append(ch)
            else:
                buf.append(ch)
        if buf:
            _flush_zh_chunk("".join(buf), tokens)
    return tokens


def _flush_zh_chunk(chunk: str, out: list[str]) -> None:
    if len(chunk) <= 3:
        out.append(chunk)
        return
    idx = 0
    length = len(chunk)
    while idx < length:
        remaining = length - idx
        if remaining == 3:
            out.append(chunk[idx:])
            break
        out.append(chunk[idx : idx + 2])
        idx += 2


def chinese_stem(word: str) -> str:
    """Pure-Python Chinese stemmer stripping trailing aspect/plural particles."""
    raw = unicodedata.normalize("NFKC", (word or "").strip()).lower()
    if not raw or len(raw) <= 1:
        return raw
    for suffix in _ZH_SINGLE_PARTICLES:
        if raw.endswith(suffix):
            candidate = raw[: -len(suffix)]
            if len(candidate) >= 1:
                return candidate
    return raw


_ZH_STEM_RULES = {
    "normalize": "nfkc",
    "suffixes": [],
    "single_char_suffixes": list(_ZH_SINGLE_PARTICLES),
    "min_stem": 1,
    "min_single_char_stem": 1,
    "max_len": 0,
}

ZH_STOPWORDS = frozenset(
    """的 了 在 是 和 与 也 都 就 而 被 把 给 让 向 从 到 对 于 着 过 呢 吗 吧 啊
    很 更 最 不 没 没有 会 能 可以 要 想 有 这 那 这些 那些 这里 那里 我 你 他 她 它
    我们 你们 他们 自己 什么 怎么 为什么 哪个 因为 所以 但是 如果 虽然 然后 已经
    还 又 再 只 才 非常 一起 大家""".split()
)

_ZH_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "simple SVO sentences with 是, 有, 在, and time-before-verb order; basic connectors "
            "和, 也, 但是; common measure words (个, 杯, 本)."
        ),
        "vocabulary": (
            "HSK 1-2 everyday nouns, greetings, food, time expressions, and concrete verbs "
            "for cafes, markets, and daily routines."
        ),
        "gloss_rate": "almost every {target} phrase",
    },
    "A2": {
        "grammar": (
            "completed action 了, experiential 过, progressive 正在, comparisons with 比, "
            "and everyday clause connectors 因为...所以 and 虽然...但是."
        ),
        "vocabulary": (
            "HSK 2-3 daily verbs, resultative complements (看见, 听懂), and common two-character "
            "compounds for weather, transit, and neighborhood life."
        ),
        "gloss_rate": "most {target} phrases",
    },
    "B1": {
        "grammar": (
            "把 and 被 constructions, directional complements, topic-comment clauses, "
            "and paired connectors 不但...而且, 只要...就, 除了...以外."
        ),
        "vocabulary": (
            "HSK 3-4 discourse connectors, abstract everyday compounds, and common four-character "
            "expressions used in essays and journalism."
        ),
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": (
            "formal written register (书面语), compact serial-verb clauses, passive and causative "
            "frames, and layered concessions (尽管, 无论...都, 与其...不如)."
        ),
        "vocabulary": (
            "HSK 4-5 editorial, economic, and academic compounds, nuanced adverbs, and "
            "collocations where literal {base} translations diverge."
        ),
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": (
            "full journalistic and literary range, classical-influenced compression, and "
            "deliberate rhythmic parallelism."
        ),
        "vocabulary": (
            "HSK 5-6 idioms (成语), figurative compounds, and register-specific verbs "
            "that reward reading in context."
        ),
        "gloss_rate": "rarely, and only for true idioms",
    },
}

_ZH_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
        "{base} glosses in (*...*) right after phrases whose meaning is not obvious "
        "(attach inline Pinyin with tone marks like {茶馆|cháguǎn})."
    ),
    "sentence": (
        "  Alternate whole {target} sentences with untouched {base} sentences so every "
        "sentence stays cleanly in a single language."
    ),
}

ZH_PROFILE = LanguageProfile(
    code="zh",
    name="Chinese",
    native_name="中文",
    script="cjk",
    direction="ltr",
    word_spaced=False,
    cased=False,
    proficiency_scale="HSK",
    proficiency_levels=("HSK 1", "HSK 2", "HSK 3", "HSK 4", "HSK 5", "HSK 6"),
    lemma_guidance="standard simplified Chinese dictionary headword (bare verb/noun compound without aspect particles 了/着/过)",
    focus_guidance="include at least two multi-word expressions (such as verb-object phrases, paired connectors, or common four-character idioms) rather than only single nouns.",
    cefr_guidance=_ZH_CEFR_GUIDANCE,
    weave_examples=_ZH_WEAVE_EXAMPLES,
    word_pattern=ZH_WORD_PATTERN,
    stopwords=ZH_STOPWORDS,
    function_words=ZH_STOPWORDS,
    sentence_end_pattern=r"[。！？.!?…]+[」』”\"'’)\]]*",
    sentence_punct="。！？、，；：.!?…「」『』“”\"'‘’（）()-–—",
    min_word_length=1,
    min_stem_length=1,
    min_source_length=1,
    tts_locales=("zh-CN", "zh-TW", "zh"),
    tts_rate=0.95,
    reading_aids=(
        ReadingAid(
            id="pinyin",
            label="Pinyin",
            kind="ruby",
            default_mode="adaptive",
            applies_to="both",
            modes=("adaptive", "all", "off"),
            prompt_hint="Mandarin Pinyin with tone marks for Hanzi words (e.g. {市场|shìchǎng})",
        ),
    ),
    tokenizer=chinese_tokenize,
    stemmer=chinese_stem,
    stem_rules=_ZH_STEM_RULES,
    explain_headings=("意思", "语法", "注意"),
    byline_prefix="作者：",
    fallback_vocab_example="在课文中找到 **{term}** 并在上下文中阅读。",
)

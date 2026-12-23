"""Korean language profile (``ko``)."""

from __future__ import annotations

import unicodedata

from ..types import LanguageProfile, ReadingAid, default_content_word

KO_WORD_PATTERN = r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]+"

# High-frequency irregular conjugated forms -> canonical stem.
_KO_IRREGULARS: dict[str, str] = {
    "걸었다": "걷", "걸었어요": "걷", "걸어": "걷", "걸어요": "걷", "걸으면": "걷",
    "들었다": "듣", "들었어요": "듣", "들어": "듣", "들어요": "듣", "들으면": "듣",
    "물었다": "묻", "물었어요": "묻", "물어": "묻", "물어요": "묻",
    "실었다": "싣", "실었어요": "싣",
    "마셨다": "마시", "마셨어요": "마시", "마셔요": "마시", "마셔": "마시",
    "가르쳤다": "가르치", "가르쳤어요": "가르치",
    "기다렸다": "기다리", "기다렸어요": "기다리",
    "보였다": "보이", "보였어요": "보이",
    "모였다": "모이", "모였어요": "모이",
    "됐다": "되", "됐어요": "되", "돼요": "되",
    "갔다": "가", "갔어요": "가", "가요": "가",
    "왔다": "오", "왔어요": "오", "와요": "오",
    "봤다": "보", "봤어요": "보", "봐요": "보",
    "했다": "하", "했어요": "하", "해요": "하",
    "썼다": "쓰", "썼어요": "쓰", "써요": "쓰",
    "불렀다": "부르", "불렀어요": "부르",
    "몰랐다": "모르", "몰랐어요": "모르",
    "빨랐다": "빠르", "빨랐어요": "빠르",
    "달랐다": "다르", "달랐어요": "다르",
    "추웠다": "춥", "추웠어요": "춥", "추워요": "춥",
    "더웠다": "덥", "더웠어요": "덥", "더워요": "덥",
    "어려웠다": "어렵", "어려웠어요": "어렵", "어려워요": "어렵",
    "쉬웠다": "쉽", "쉬웠어요": "쉽", "쉬워요": "쉽",
    "도웠다": "돕", "도웠어요": "돕", "도와요": "돕",
    "지었다": "짓", "지었어요": "짓",
    "나았다": "낫", "나았어요": "낫",
}

# Verb/adjective endings ordered longest-first. Checked BEFORE noun particles
# so verb roots like 바라보다 strip -다 -> 바라보 instead of particle 보다 -> 바라.
_KO_VERB_ENDINGS = (
    "었습니다", "았습니다", "였습니다", "했습니다", "셨습니다",
    "었어요", "았어요", "였어요", "했어요", "셨어요", "겠어요",
    "습니다", "ㅂ니다", "세요", "으세요",
    "었다", "았다", "였다", "했다", "셨다", "겠다",
    "는다", "는데", "지만", "면서", "으면서", "어서", "아서", "해서",
    "니까", "으니까", "려고", "으려고", "거나", "도록",
    "어요", "아요", "해요", "네요", "군요", "까요",
    "고", "면", "으면",
)

# Ordered longest-first so compound particles strip cleanly before 1-char ones.
_KO_COMPOUND_PARTICLES = (
    "에서는", "으로는", "에게는", "한테서", "에서도", "으로도",
    "부터", "까지", "에서", "에게", "으로", "에는", "에도", "한테",
    "처럼", "보다", "마저", "조차", "밖에", "이나", "이랑",
)

# Unambiguous 1-char case/topic particles allowed to leave a 1-char noun stem (e.g. 집에 -> 집).
_KO_SINGLE_PARTICLES = (
    "은", "는", "이", "가", "을", "를", "에", "로", "와", "과", "도", "만", "의",
)


def _has_jongseong(ch: str) -> bool:
    code = ord(ch)
    return 0xAC00 <= code <= 0xD7A3 and ((code - 0xAC00) % 28) != 0


def korean_stem(word: str) -> str:
    """Strip Korean verb/adjective endings and case/topic particles safely."""
    text = unicodedata.normalize("NFKC", default_content_word(word)).strip()
    if not text or len(text) <= 1:
        return text
    if text in _KO_IRREGULARS:
        return _KO_IRREGULARS[text]

    # 1. Verb/adjective endings (handles multi-char endings like -었다, -었어요, -고, -지만).
    for ending in _KO_VERB_ENDINGS:
        if text.endswith(ending):
            candidate = text[: -len(ending)]
            if len(candidate) >= 1 and (len(ending) >= 2 or len(candidate) >= 2):
                # Restore contracted vowel stem for -셨다/-셨어요 (e.g. 마셨다 -> 마시).
                if ending in ("셨다", "셨어요", "셨습니다") and not _has_jongseong(candidate[-1]):
                    return candidate + "시"
                return candidate

    # Plain verb/adjective dictionary ending -다:
    # - Always strip for 3+ char words (바라보다 -> 바라보, 마시다 -> 마시, 이야기하다 -> 이야기하).
    # - For 2-char words, strip only when first syllable has a final consonant (걷다 -> 걷, 먹다 -> 먹)
    #   so 2-char nouns like 바다 ("sea") remain intact.
    if text.endswith("다"):
        candidate = text[:-1]
        if len(candidate) >= 2 or (len(candidate) == 1 and _has_jongseong(candidate[0])):
            return candidate

    # 2. Compound particles (require >= 2-char stem).
    if len(text) >= 3:
        for particle in _KO_COMPOUND_PARTICLES:
            if text.endswith(particle):
                candidate = text[: -len(particle)]
                if len(candidate) >= 2:
                    return candidate

    # 3. 1-char noun particles (allow 1-char noun stems like 집에 -> 집, 책이 -> 책,
    #    while preserving 2-char words that do not end in a particle).
    for particle in _KO_SINGLE_PARTICLES:
        if text.endswith(particle):
            candidate = text[: -len(particle)]
            if len(candidate) >= 1:
                return candidate

    return text


_KO_STEM_RULES = {
    "normalize": "nfkc",
    "irregulars": dict(_KO_IRREGULARS),
    "suffixes": [*_KO_VERB_ENDINGS, "다", *_KO_COMPOUND_PARTICLES],
    "single_char_suffixes": list(_KO_SINGLE_PARTICLES),
    "preserve_words": ["바다"],
    "min_stem": 2,
    "min_single_char_stem": 1,
    "max_len": 0,
}

KO_FUNCTION_WORDS = frozenset(
    """그 이 저 것 수 등 및 더 또 그냥 매우 정말 아주 조금 많이 그리고 그러나 하지만
    그래서 그런데 또는 만약 있다 없다 하다 되다 이다 아니다 있는 없는 하는 되는 있고
    하고 위해 대한 통해 따라 같은 처럼 여기 거기 저기 어디 언제 누구 무엇 어떻게 왜
    우리 나는 저는 그는 그녀는 이미 아직 다시 함께""".split()
)

_KO_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "polite present tense (-아요/어요) and basic particles (은/는, 이/가, 을/를, 에서); "
            "short everyday clauses with 그리고 and 하지만."
        ),
        "vocabulary": (
            "high-frequency everyday nouns, greetings, time expressions, and concrete verbs "
            "for cafes, markets, travel, and daily routines."
        ),
        "gloss_rate": "almost every {target} phrase",
    },
    "A2": {
        "grammar": (
            "past tense (-았/었어요), future intent (-(으)ㄹ 거예요), and everyday connectives "
            "(-고, -지만, -아서/어서, -(으)니까)."
        ),
        "vocabulary": (
            "common daily verbs, descriptive adjectives, and frequent compounds "
            "for weather, transit, neighborhood life, and conversation."
        ),
        "gloss_rate": "most {target} phrases",
    },
    "B1": {
        "grammar": (
            "noun-modifying clauses (-(으)ㄴ, -는, -(으)ㄹ), indirect speech (-다고 하다), "
            "expressing ability/obligation (-(으)ㄹ 수 있다, -아야/어야 하다), and plain style (-다)."
        ),
        "vocabulary": (
            "discourse connectors, idiomatic verb phrases, and abstract nouns "
            "for essays, news, and narratives."
        ),
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": (
            "formal written register, passive and causative verbs, nuanced clause endings "
            "(-는데, -(으)면서, -기 때문에, -(으)ㄹ 뿐만 아니라), and layered subordination."
        ),
        "vocabulary": (
            "editorial, cultural, and academic vocabulary, nuanced adverbs, and "
            "collocations where literal {base} translations diverge."
        ),
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": (
            "full literary and journalistic range, subtle honorific shifts, rhetorical "
            "endings, and idiomatic clause compression."
        ),
        "vocabulary": (
            "four-character idioms, figurative expressions, and register-specific "
            "native {target} verbs and mimetics."
        ),
        "gloss_rate": "rarely, and only for true idioms",
    },
}

_KO_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
        "{base} glosses in (*...*) right after phrases whose meaning is not obvious "
        '(e.g. **동네 카페** or **천천히 걸으면서**).'
    ),
    "sentence": (
        "  Alternate whole {target} sentences with untouched {base} sentences so every "
        "sentence stays cleanly in a single language."
    ),
}

KO_PROFILE = LanguageProfile(
    code="ko",
    name="Korean",
    native_name="한국어",
    script="hangul",
    direction="ltr",
    word_spaced=True,
    cased=False,
    proficiency_scale="TOPIK",
    proficiency_levels=("TOPIK I-1", "TOPIK I-2", "TOPIK II-3", "TOPIK II-4", "TOPIK II-5", "TOPIK II-6"),
    lemma_guidance="dictionary form (-다 form for verbs and adjectives, bare noun without particles)",
    focus_guidance="include at least two multi-word expressions (such as noun+verb collocations, connective patterns, or idiomatic phrases) rather than only single nouns.",
    code_aliases=("kr",),
    cefr_guidance=_KO_CEFR_GUIDANCE,
    weave_examples=_KO_WEAVE_EXAMPLES,
    word_pattern=KO_WORD_PATTERN,
    stopwords=KO_FUNCTION_WORDS,
    function_words=KO_FUNCTION_WORDS,
    sentence_end_pattern=r"[.!?。！？…]+[\"”'’)\]]*",
    sentence_punct=".!?。！？…\"'“‘「」()-–—",
    min_word_length=2,
    min_stem_length=2,
    min_source_length=2,
    tts_locales=("ko-KR", "ko"),
    tts_rate=0.92,
    reading_aids=(
        ReadingAid(
            id="hanja",
            label="Hanja",
            kind="ruby",
            default_mode="off",
            applies_to="both",
            modes=("adaptive", "all", "off"),
            prompt_hint="Sino-Korean hanja characters for Sino-Korean compounds (e.g. {경제|經濟})",
        ),
    ),
    stemmer=korean_stem,
    stem_rules=_KO_STEM_RULES,
    explain_headings=("의미", "문법", "주의"),
    byline_prefix="작성: ",
    fallback_vocab_example="레슨에서 **{term}**을(를) 찾아 문맥 속에서 읽어 보세요.",
)

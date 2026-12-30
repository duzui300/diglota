"""Korean language profile (``ko``)."""

from __future__ import annotations

from ..morphology import LexiconMorphologyRules
from ..types import LanguageProfile, ReadingAid

KO_WORD_PATTERN = r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]+"

# High-frequency irregular conjugated forms -> canonical stem.
_KO_IRREGULARS: dict[str, str] = {
    # ㄷ-irregulars
    "걸었다": "걷", "걸었어요": "걷", "걸어": "걷", "걸어요": "걷", "걸으면": "걷", "걸어서": "걷",
    "들었다": "듣", "들었어요": "듣", "들어": "듣", "들어요": "듣", "들으면": "듣", "들어서": "듣", "들으면서": "듣",
    "물었다": "묻", "물었어요": "묻", "물어": "묻", "물어요": "묻", "물으면": "묻",
    "실었다": "싣", "실었어요": "싣", "실어": "싣", "실어요": "싣",
    # ㅣ/ㅡ/vowel contractions & formal -ㅂ니다
    "마셨다": "마시", "마셨어요": "마시", "마셔요": "마시", "마셔": "마시",
    "가르쳤다": "가르치", "가르쳤어요": "가르치", "가르쳐요": "가르치",
    "기다렸다": "기다리", "기다렸어요": "기다리", "기다려요": "기다리",
    "보였다": "보이", "보였어요": "보이", "보여요": "보이",
    "모였다": "모이", "모였어요": "모이", "모여요": "모이",
    "됐다": "되", "됐어요": "되", "돼요": "되", "됩니다": "되",
    "갔다": "가", "갔어요": "가", "가요": "가", "갑니다": "가",
    "왔다": "오", "왔어요": "오", "와요": "오", "옵니다": "오",
    "봤다": "보", "봤어요": "보", "봐요": "보", "봅니다": "보",
    "했다": "하", "했어요": "하", "해요": "하", "합니다": "하",
    "썼다": "쓰", "썼어요": "쓰", "써요": "쓰", "씁니다": "쓰",
    "바랍니다": "바라", "바랐어요": "바라", "바랐다": "바라",
    # 르-irregulars
    "불렀다": "부르", "불렀어요": "부르", "불러요": "부르", "불러": "부르",
    "몰랐다": "모르", "몰랐어요": "모르", "몰라요": "모르", "몰라": "모르",
    "빨랐다": "빠르", "빨랐어요": "빠르", "빨라요": "빠르", "빨라": "빠르",
    "달랐다": "다르", "달랐어요": "다르", "달라요": "다르", "달라": "다르",
    "올랐다": "오르", "올랐어요": "오르", "올라요": "오르", "올라": "오르",
    "골랐다": "고르", "골랐어요": "고르", "골라요": "고르", "골라": "고르",
    "흘렀다": "흐르", "흘렀어요": "흐르", "흘러요": "흐르", "흘러": "흐르",
    "서둘렀다": "서두르", "서둘렀어요": "서두르", "서둘러요": "서두르",
    "잘랐다": "자르", "잘랐어요": "자르", "잘라요": "자르",
    "머물렀다": "머무르", "머물렀어요": "머무르", "머물러요": "머무르",
    "들렀다": "들르", "들렀어요": "들르", "들러요": "들르",
    "갈랐다": "가르", "갈랐어요": "가르", "갈라요": "가르",
    # ㅂ-irregulars
    "추웠다": "춥", "추웠어요": "춥", "추워요": "춥", "추워": "춥", "추운": "춥", "추우면": "춥",
    "더웠다": "덥", "더웠어요": "덥", "더워요": "덥", "더워": "덥", "더운": "덥", "더우면": "덥",
    "어려웠다": "어렵", "어려웠어요": "어렵", "어려워요": "어렵", "어려워": "어렵", "어려운": "어렵", "어려우면": "어렵",
    "쉬웠다": "쉽", "쉬웠어요": "쉽", "쉬워요": "쉽", "쉬워": "쉽", "쉬운": "쉽", "쉬우면": "쉽",
    "도웠다": "돕", "도웠어요": "돕", "도와요": "돕", "도와": "돕", "도운": "돕", "도우면": "돕",
    "가까웠다": "가깝", "가까웠어요": "가깝", "가까워요": "가깝", "가까운": "가깝",
    "무거웠다": "무겁", "무거웠어요": "무겁", "무거워요": "무겁", "무거운": "무겁",
    "가벼웠다": "가볍", "가벼웠어요": "가볍", "가벼워요": "가볍", "가벼운": "가볍",
    "어두웠다": "어둡", "어두웠어요": "어둡", "어두워요": "어둡", "어두운": "어둡",
    "뜨거웠다": "뜨겁", "뜨거웠어요": "뜨겁", "뜨거워요": "뜨겁", "뜨거운": "뜨겁",
    "차가웠다": "차갑", "차가웠어요": "차갑", "차가워요": "차갑", "차가운": "차갑",
    "아름다웠다": "아름답", "아름다웠어요": "아름답", "아름다워요": "아름답", "아름다운": "아름답",
    "즐거웠다": "즐겁", "즐거웠어요": "즐겁", "즐거워요": "즐겁", "즐거운": "즐겁",
    "새로웠다": "새롭", "새로웠어요": "새롭", "새로워요": "새롭", "새로운": "새롭",
    "자유로웠다": "자유롭", "자유로웠어요": "자유롭", "자유로워요": "자유롭", "자유로운": "자유롭",
    "구웠다": "굽", "구웠어요": "굽", "구워요": "굽", "구운": "굽",
    # ㅎ-irregulars
    "하얘요": "하얗", "하얬다": "하얗", "하얬어요": "하얗", "하얀": "하얗",
    "까매요": "까맣", "까맸다": "까맣", "까맸어요": "까맣", "까만": "까맣",
    "빨개요": "빨갛", "빨갰다": "빨갛", "빨갰어요": "빨갛", "빨간": "빨갛",
    "파래요": "파랗", "파랬다": "파랗", "파랬어요": "파랗", "파란": "파랗",
    "그래요": "그렇", "그랬다": "그렇", "그랬어요": "그렇", "그런": "그렇",
    "이래요": "이렇", "이랬다": "이렇", "이랬어요": "이렇", "이런": "이렇",
    "어때요": "어떻", "어땠다": "어떻", "어땠어요": "어떻", "어떤": "어떻",
    # ㅅ-irregulars
    "지었다": "짓", "지었어요": "짓", "지어요": "짓", "지어": "짓", "지은": "짓", "지으면": "짓",
    "나았다": "낫", "나았어요": "낫", "나아요": "낫", "나아": "낫", "나은": "낫", "나으면": "낫",
    "이었다": "잇", "이었어요": "잇", "이어요": "잇", "이은": "잇", "이으면": "잇",
    "부었다": "붓", "부었어요": "붓", "부어요": "붓", "부어": "붓", "부은": "붓", "부으면": "붓",
}

# Verb/adjective endings ordered longest-first. Checked BEFORE noun particles
# so verb roots like 바라보다 strip -다 -> 바라보 instead of particle 보다 -> 바라.
_KO_VERB_ENDINGS = (
    "하겠습니다", "하셨습니다", "하였습니다", "었습니다", "았습니다", "였습니다", "했습니다", "셨습니다", "겠습니다",
    "하겠어요", "하겠네요", "하셨어요", "하였어요",
    "었어요", "았어요", "였어요", "했어요", "셨어요", "겠어요", "겠네요",
    "합니다", "하세요", "하겠다", "하셨다", "하였다", "하는데", "하면서", "하니까", "하려고", "하거나", "하도록",
    "하지만", "하네요", "하군요", "할까요",
    "습니다", "ㅂ니다", "으세요", "으려면", "으면서", "으니까", "으려고", "자마자",
    "었다", "았다", "였다", "했다", "셨다", "겠다", "했던", "었던", "았던", "였던",
    "세요", "려면", "는다", "는데", "는지", "는가", "더니", "지만", "면서", "어서", "아서", "여서", "해서",
    "니까", "려고", "거나", "도록", "다면", "라면", "고서", "다가", "든지", "겠지", "을까", "ㄹ까",
    "어요", "아요", "여요", "해요", "네요", "군요", "까요", "으면",
    "하다", "하는", "하고", "하면", "하지",
    "고", "면", "던", "한", "할", "해",
)

# Ordered longest-first so stacked plural -들 and compound particles strip cleanly before 1-char ones.
_KO_COMPOUND_PARTICLES = (
    "들에서는", "들으로는", "들에게는", "들한테서", "들에서도", "들으로도", "만으로도", "에서부터",
    "들에서", "들에게", "들으로", "들부터", "들까지", "들처럼", "들보다", "들한테",
    "들이나", "들이랑", "들마저", "들조차", "들밖에", "들에는", "들에도",
    "에서는", "으로는", "에게는", "한테서", "에서도", "으로도", "에서만", "으로만", "이라도",
    "들로", "들은", "들이", "들을", "들에", "들도", "들만", "들의", "들과",
    "부터", "까지", "에서", "에게", "으로", "에는", "에도", "한테",
    "처럼", "보다", "마저", "조차", "밖에", "이나", "이랑", "마다", "로만", "라도",
)

# Unambiguous 1-char case/topic/plural particles allowed to leave a 1-char noun stem (e.g. 집에 -> 집).
_KO_SINGLE_PARTICLES = (
    "은", "는", "이", "가", "을", "를", "에", "로", "와", "과", "도", "만", "의", "들",
)


_KO_CONTRACTED_ENDINGS: dict[str, str] = {
    "셨다": "시",
    "셨어요": "시",
    "셨습니다": "시",
}


def korean_stem(word: str) -> str:
    """Korean stemmer backed by declarative ``_KO_STEM_RULES``."""
    return KO_PROFILE.stem(word)


_KO_STEM_RULES = {
    "normalize": "nfkc",
    "irregulars": dict(_KO_IRREGULARS),
    "verb_endings": list(_KO_VERB_ENDINGS),
    "dictionary_ending": "다",
    "compound_particles": list(_KO_COMPOUND_PARTICLES),
    "contracted_endings": dict(_KO_CONTRACTED_ENDINGS),
    "single_char_suffixes": list(_KO_SINGLE_PARTICLES),
    "preserve_words": ["바다", "마다", "소다", "제도", "또는"],
    "min_stem": 1,
    "min_compound_particle_stem": 1,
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
    min_stem_length=1,
    min_source_length=1,
    tts_locales=("ko-KR", "ko"),
    tts_rate=0.92,
    reading_aids=(
        ReadingAid(
            id="romanization",
            label="Romanization",
            kind="ruby",
            default_mode="off",
            applies_to="both",
            modes=("adaptive", "all", "off"),
            prompt_hint="Revised Romanization of Korean for Hangul words (e.g. {한국어|hangugeo})",
            card_field="reading",
            card_label="Romanization",
            card_placeholder="Revised Romanization (e.g. hangugeo)",
            card_lang="ko-Latn",
            hydrate_script_pattern=r"[\uac00-\ud7af]",
            aid_script_pattern=r"[A-Za-z]",
            base_script_pattern=r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]",
        ),
        ReadingAid(
            id="hanja",
            label="Hanja",
            kind="ruby",
            default_mode="off",
            applies_to="both",
            modes=("adaptive", "all", "off"),
            prompt_hint="Sino-Korean hanja characters for Sino-Korean compounds (e.g. {경제|經濟})",
            card_field="hanja",
            card_label="Hanja",
            card_placeholder="Sino-Korean hanja (e.g. 經濟)",
            card_lang="zh-Hant",
            hydrate_script_pattern=r"[\uac00-\ud7af]",
            aid_script_pattern=r"[\u4e00-\u9fff\u3400-\u4dbf]",
            base_script_pattern=r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]",
        ),
    ),
    stemmer=None,
    stem_rules=_KO_STEM_RULES,
    lexicon_rules=LexiconMorphologyRules(
        verbal_pos=("verb", "adj"),
        strict_non_verb_stem=True,
    ),
    explain_headings=("의미", "문법", "주의"),
    byline_prefix="작성: ",
    fallback_vocab_example="레슨에서 **{term}**을(를) 찾아 문맥 속에서 읽어 보세요.",
    tts_sample_sentence="안녕하세요, 이중 언어 읽기 음성 테스트입니다.",
    starter_presets=(
        {
            "id": "ko-a1-cafe",
            "level": "A1",
            "title": "동네 작은 카페의 아침",
            "summary": "A calm morning routine at a neighborhood café.",
            "text": (
                "매일 아침 여덟 시가 되면 집 앞 작은 카페의 문이 열립니다. 안으로 들어가면 고소한 커피 향과 따뜻한 빵 냄새가 가득합니다.\n\n"
                "나는 창가 자리에 앉아 따뜻한 차를 마시며 오늘 할 일을 천천히 적습니다. 창밖으로 출근하는 사람들이 지나가고, 조용한 음악이 아침 시간을 편안하게 만들어 줍니다."
            ),
        },
        {
            "id": "ko-a2-river",
            "level": "A2",
            "title": "저녁 강변 산책길",
            "summary": "An evening walk along the river after work.",
            "text": (
                "해가 지기 시작할 무렵 강변 산책로에는 바람이 선선하게 불어옵니다. 자전거를 타는 사람들과 천천히 걷는 가족들이 길 위에서 자연스럽게 어우러집니다.\n\n"
                "다리 위의 불빛이 물결에 길게 비치는 모습을 바라보고 있으면 하루 동안 쌓였던 피로가 조금씩 사라집니다. 짧은 산책이지만 내일을 준비하는 좋은 쉼표가 됩니다."
            ),
        },
        {
            "id": "ko-b1-market",
            "level": "B1",
            "title": "동네 서점이 오래 사랑받는 이유",
            "summary": "A short essay on why independent bookshops endure.",
            "text": (
                "온라인으로 원하는 책을 몇 초 만에 주문할 수 있는 시대에도 동네 서점을 찾는 발길은 쉽게 끊기지 않습니다. "
                "서점 안에서는 검색창에 입력하지 않았던 낯선 제목과 우연히 마주칠 수 있기 때문입니다.\n\n"
                "서점 주인이 직접 고른 책과 짧은 메모는 독자에게 대화를 건네는 역할을 합니다. 잠시 머물며 책장을 넘기는 경험은 바쁜 일상 속에서 생각을 정리할 여유를 선물합니다."
            ),
        },
    ),
)

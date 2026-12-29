"""Russian language profile (``ru``)."""

from __future__ import annotations

from ..types import LanguageProfile, ReadingAid

RU_ACCENTS = frozenset("ёЁ")
# Cyrillic letters with optional combining acute stress mark (U+0301) kept attached
# to their base letters so stressed words stay single tokens (mirroring AR_WORD_PATTERN).
RU_WORD_PATTERN = r"[А-Яа-яЁё][А-Яа-яЁё\u0301]*"

_RU_IRREGULARS: dict[str, str] = {
    "быть": "быт", "был": "быт", "была": "быт", "было": "быт", "были": "быт", "буду": "быт", "будет": "быт", "будут": "быт", "есть": "быт",
    "идти": "идт", "иду": "идт", "идет": "идт", "идут": "идт", "шел": "идт", "шла": "идт", "шло": "идт", "шли": "идт",
    "мочь": "мог", "могу": "мог", "может": "мог", "могут": "мог", "могла": "мог", "могли": "мог",
    "хотеть": "хот", "хочу": "хот", "хочет": "хот", "хотят": "хот", "хотел": "хот", "хотела": "хот",
    "дать": "дат", "дам": "дат", "даст": "дат", "дадут": "дат", "дал": "дат", "дала": "дат", "дали": "дат",
    "брать": "брат", "беру": "брат", "берет": "брат", "берут": "брат", "взять": "взят", "взял": "взят", "взяла": "взят",
    "видеть": "вид", "вижу": "вид", "видит": "вид", "видят": "вид", "видел": "вид",
    "писать": "пис", "пишу": "пис", "пишет": "пис", "пишут": "пис", "писал": "пис",
    "сказать": "сказ", "скажу": "сказ", "скажет": "сказ", "скажут": "сказ", "сказал": "сказ",
    "люди": "челове", "людей": "челове", "людям": "челове", "людьми": "челове",
    "дети": "ребен", "детей": "ребен", "детям": "ребен", "детьми": "ребен", "детях": "ребен",
    "ребенок": "ребен", "ребенка": "ребен", "ребенку": "ребен", "ребенком": "ребен", "ребенке": "ребен",
    "лучше": "хорош", "лучший": "хорош", "хуже": "плох",
}

_RU_SUFFIXES = (
    "ившись", "ывшись", "вшись", "ющими", "ящими", "ущими", "ащими",
    "иями", "ями", "ами", "ого", "его", "ому", "ему", "ими", "ыми",
    "овать", "евать", "ться", "тесь",
    "аешь", "яешь", "еешь", "аете", "яете", "еете",
    "ает", "яет", "еет", "аем", "яем", "еем", "ают", "яют", "еют",
    "ешь", "ишь", "ете", "ите", "ием", "иях", "иям",
    "ать", "ять", "еть", "ить", "уть", "ют", "ут", "ат", "ят", "ет", "ит",
    "ала", "али", "ало", "ал", "яла", "яли", "яло", "ял",
    "ила", "или", "ило", "ил", "ела", "ели", "ело", "ел",
    "аю", "яю", "ею",
    "ов", "ев", "ей", "ой", "ий", "ый", "ая", "яя", "ое", "ее", "ые", "ие",
    "ом", "ем", "ам", "ям", "ах", "ях", "ую", "юю", "ся", "сь",
    "а", "я", "о", "е", "у", "ю", "ы", "и", "ь",
)

_RU_STEM_RULES = {
    "normalize": "nfc",
    "pre_replacements": [["\u0301", ""], ["ё", "е"]],
    "irregulars": dict(_RU_IRREGULARS),
    "suffixes": list(_RU_SUFFIXES),
    "min_stem": 3,
    "max_len": 6,
}


def russian_stem(word: str) -> str:
    """Russian inflectional stemmer backed by declarative ``_RU_STEM_RULES``."""
    return RU_PROFILE.stem(word)


_RU_CORE_STOP = frozenset(
    """и в во не что он на я с со как а то все она так его но да ты к у же вы за бы
    по только ее мне было вот от меня еще нет о из ему теперь когда даже ну вдруг
    ли если уже или ни быть был него до вас нибудь опять уж вам ведь там потом
    себя ничего ей может они тут где есть надо ней для мы тебя их чем была сам
    чтоб без будто чего раз тоже себе под будет ж тогда кто этот того потому
    этого какой совсем ним здесь этом один почти мой тем чтобы нее сейчас были
    куда зачем всех никогда можно при наконец два об другой хоть после над больше
    тот через эти нас про всего них какая много разве три эту моя впрочем хорошо
    свою этой перед иногда лучше чуть том нельзя такой им более всегда конечно""".split()
)

_RU_FUNCTION_WORDS = _RU_CORE_STOP | frozenset(
    """очень между около вокруг среди против кроме вместо ради благодаря согласно
    однако поэтому затем снова также либо пока хотя чтобы будто словно словно бы
    каждый любая любое любой всякий сам сама само сами наш наша наше наши ваш ваша
    ваше ваши твой твоя твое твои свой своя свое свои""".split()
)

_RU_DERIVED_SUFFIXES = (
    "ость", "есть", "ство", "ние", "тие", "ание", "ение",
    "тель", "ник", "щик", "чик", "ист", "изм",
    "ный", "ная", "ное", "ные", "ский", "ская", "ское", "ские",
    "овый", "евый", "ивый", "ливый", "чивый",
    "еньк", "оньк", "очк", "ечк",
)

_RU_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": "present tense, basic nominative/accusative/prepositional cases, simple connectors (и, но, а, потому что).",
        "vocabulary": "everyday nouns, greetings, family, food, places, and core verbs (быть, делать, идти, говорить).",
        "gloss_rate": "almost every {target} phrase",
    },
    "A2": {
        "grammar": "past and future tenses, all six cases in frequent constructions, imperfective vs perfective pairs.",
        "vocabulary": "daily routines, travel, weather, hobbies, and common verbs of motion.",
        "gloss_rate": "most {target} phrases",
    },
    "B1": {
        "grammar": "aspect nuances, verbs of motion with prefixes, participles, conditional (бы), subordinate clauses.",
        "vocabulary": "discourse connectors (однако, поэтому, хотя), abstract nouns, and common idioms.",
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": "active/passive participles, adverbial participles (деепричастия), impersonal constructions.",
        "vocabulary": "journalistic, cultural, and academic vocabulary; nuanced collocations.",
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": "full literary and formal register, subtle aspectual and word-order emphasis.",
        "vocabulary": "idiomatic, technical, and figurative expressions.",
        "gloss_rate": "rarely, and only for true idioms",
    },
}

_RU_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
        "{base} glosses in (*...*) right after phrases whose meaning is not obvious "
        "(e.g. **иметь в виду** or **тем не менее**)."
    ),
    "sentence": (
        "  Alternate whole {target} sentences with untouched {base} sentences so every "
        "sentence stays cleanly in a single language."
    ),
}

RU_PROFILE = LanguageProfile(
    code="ru",
    name="Russian",
    native_name="Русский",
    script="cyrillic",
    direction="ltr",
    word_spaced=True,
    cased=True,
    proficiency_scale="CEFR",
    cefr_guidance=_RU_CEFR_GUIDANCE,
    weave_examples=_RU_WEAVE_EXAMPLES,
    word_pattern=RU_WORD_PATTERN,
    accent_chars=RU_ACCENTS,
    stopwords=_RU_FUNCTION_WORDS,
    function_words=_RU_FUNCTION_WORDS,
    derived_suffixes=_RU_DERIVED_SUFFIXES,
    sentence_punct=".!?…\"'“‘«»-–—(",
    abbreviations=("г", "гг", "т. е", "т. д", "т. п", "др", "пр", "стр", "см", "тыс", "млн"),
    tts_locales=("ru-RU", "ru"),
    tts_rate=0.94,
    reading_aids=(
        ReadingAid(
            id="stress",
            label="Stress",
            kind="inline",
            default_mode="adaptive",
            applies_to="target",
            modes=("adaptive", "all", "off"),
            prompt_hint="Inline Cyrillic acute stress marks (U+0301) directly on stressed vowels (e.g. пека́рня, пого́да)",
            prompt_rule=(
                "- For Russian target words, include inline combining acute stress marks (U+0301) "
                "directly on the stressed vowel of polysyllabic words (e.g. пека́рня, пого́да; omit on ё "
                "which is always stressed). Do not wrap Russian words in {base|aid} ruby brackets."
            ),
            strip_pattern=r"\u0301",
            card_field="reading",
            card_label="Stress",
            card_placeholder="Stress…",
        ),
        ReadingAid(
            id="ipa",
            label="IPA",
            kind="phonetic",
            default_mode="off",
            applies_to="target",
            modes=("off", "on"),
            prompt_hint="Russian broad IPA in slashes; mark palatalization (ʲ), stressed vowel, and word-final devoicing",
            card_field="ipa",
            card_label="IPA",
            card_placeholder="/.../",
        ),
    ),
    stemmer=None,
    stem_rules=_RU_STEM_RULES,
    explain_headings=("Значение", "Грамматика", "Обратите внимание"),
    byline_prefix="Автор: ",
    fallback_vocab_example="Найдите **{term}** в уроке и прочитайте в контексте.",
)

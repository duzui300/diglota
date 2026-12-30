"""Russian language profile (``ru``)."""

from __future__ import annotations

from ..phonetics.ru import russian_to_ipa
from ..phonetics.ru_notes import russian_pronunciation_note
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

_RU_HARD_ADJ_ENDINGS = ("ый", "ой", "ая", "ое", "ые", "ого", "ому", "ую", "ою", "ым", "ом", "ых", "ыми")
_RU_VELAR_ADJ_ENDINGS = ("ий", "ая", "ое", "ие", "ого", "ой", "ому", "ую", "ою", "им", "ом", "их", "ими")
_RU_IE_NOUN_ENDINGS = ("ие", "ия", "ию", "ием", "ии", "ий", "иям", "иями", "иях")
_RU_ST_NOUN_ENDINGS = ("ть", "ти", "тью", "тей", "тям", "тями", "тях")
_RU_HARD_MASC_ENDINGS = ("", "а", "у", "ом", "е", "ы", "ов", "ам", "ами", "ах")
_RU_VELAR_MASC_ENDINGS = ("", "а", "у", "ом", "е", "и", "ов", "ам", "ами", "ах")
_RU_SOFT_MASC_ENDINGS = ("ь", "я", "ю", "ем", "е", "и", "ей", "ям", "ями", "ях")
_RU_FEM_DIM_ENDINGS = ("а", "и", "е", "у", "ой", "ам", "ами", "ах")


def _ru_family(stem: str, endings: tuple[str, ...], extra: tuple[str, ...] = ()) -> tuple[str, ...]:
    return tuple(stem + ending for ending in endings) + extra


_RU_DERIVED_SUFFIX_FAMILIES: tuple[tuple[str, ...], ...] = (
    _ru_family("ос", _RU_ST_NOUN_ENDINGS),
    _ru_family("ес", _RU_ST_NOUN_ENDINGS),
    ("ство", "ства", "ству", "ством", "стве", "ств", "ствам", "ствами", "ствах"),
    _ru_family("н", _RU_IE_NOUN_ENDINGS),
    _ru_family("т", _RU_IE_NOUN_ENDINGS),
    _ru_family("ан", _RU_IE_NOUN_ENDINGS),
    _ru_family("ен", _RU_IE_NOUN_ENDINGS),
    _ru_family("тел", _RU_SOFT_MASC_ENDINGS),
    _ru_family("ник", _RU_VELAR_MASC_ENDINGS),
    _ru_family("щик", _RU_VELAR_MASC_ENDINGS),
    _ru_family("чик", _RU_VELAR_MASC_ENDINGS),
    _ru_family("ист", _RU_HARD_MASC_ENDINGS),
    _ru_family("изм", _RU_HARD_MASC_ENDINGS),
    _ru_family("н", _RU_HARD_ADJ_ENDINGS),
    _ru_family("ск", _RU_VELAR_ADJ_ENDINGS),
    _ru_family("ов", _RU_HARD_ADJ_ENDINGS),
    _ru_family("ев", _RU_HARD_ADJ_ENDINGS),
    _ru_family("ив", _RU_HARD_ADJ_ENDINGS),
    _ru_family("лив", _RU_HARD_ADJ_ENDINGS),
    _ru_family("чив", _RU_HARD_ADJ_ENDINGS),
    _ru_family("еньк", _RU_VELAR_ADJ_ENDINGS),
    _ru_family("оньк", _RU_VELAR_ADJ_ENDINGS),
    _ru_family("очк", _RU_FEM_DIM_ENDINGS, extra=("очек",)),
    _ru_family("ечк", _RU_FEM_DIM_ENDINGS, extra=("ечек",)),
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
    derived_suffix_families=_RU_DERIVED_SUFFIX_FAMILIES,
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
    tts_sample_sentence="Привет, это проверка голоса для вашего двуязычного чтения.",
    detect_exclude_chars=frozenset("їєґіђјљњћџқғүұөәһў"),
    ipa_transcriber=russian_to_ipa,
    pronunciation_noter=russian_pronunciation_note,
    starter_presets=(
        {
            "id": "ru-a1-pekarnya",
            "level": "A1",
            "title": "Тёплый хлеб в маленькой пекарне",
            "summary": "A gentle morning visit to a corner bakery in Russian.",
            "text": (
                "Каждое утро в семь часов я иду по тихой улице в маленькую пекарню на углу. "
                "Когда открывается дверь, вокруг сразу чувствуется аромат свежего хлеба и горячего кофе.\n\n"
                "Я покупаю тёплую булку и чашку чая, здороваюсь с пекарем и смотрю в окно на просыпающийся город. "
                "Эти спокойные десять минут задают хороший ритм на весь день."
            ),
        },
        {
            "id": "ru-a2-stantsiya",
            "level": "A2",
            "title": "Вечерний поезд под дождём",
            "summary": "An evening train ride home through a rainy city.",
            "text": (
                "Когда к вечеру над станцией начался дождь, платформа быстро наполнилась тёмными зонтами и торопливыми шагами. "
                "Я вошёл в пригородный поезд и занял свободное место у окна.\n\n"
                "Огни магазинов и фонарей отражались на мокрых улицах, пока поезд медленно выезжал из центра. "
                "Ровный стук колёс превратил обычную дорогу домой в тихий отдых после рабочего дня."
            ),
        },
        {
            "id": "ru-b1-biblioteka",
            "level": "B1",
            "title": "Зачем городу тихие районные библиотеки",
            "summary": "A short essay on the lasting value of neighborhood libraries.",
            "text": (
                "Хотя сегодня почти любую книгу можно скачать за несколько секунд, небольшие районные библиотеки сохраняют особое место в городской жизни. "
                "Сюда приходят не только за редкими изданиями, но и за тишиной, в которой легче сосредоточиться на длинном тексте.\n\n"
                "Когда рядом сидят студенты, пенсионеры и читатели с блокнотами, пространство само по себе настраивает на вдумчивую работу. "
                "Такая общая тишина помогает замедлиться и вернуть вкус к внимательному чтению."
            ),
        },
    ),
)

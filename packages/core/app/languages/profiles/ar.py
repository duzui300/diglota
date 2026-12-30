"""Arabic language profile (``ar``)."""

from __future__ import annotations

from ..types import LanguageProfile, ReadingAid

# Arabic letters (base + alef forms) with optional combining harakat/tashkeel marks
# kept attached to their base letters so vocalized words stay single tokens.
AR_WORD_PATTERN = r"[\u0621-\u064a\u0671-\u06d3][\u0621-\u064a\u064b-\u065f\u0670-\u06d3]*"

# Common Arabic proclitic prefixes ordered longest-first (declarative prefix stripping).
_AR_PROCLITICS = (
    "وبال", "فبال", "وكال", "ولل", "فلل",
    "وال", "بال", "كال", "فال", "لل", "ال",
)

# Short or invariant words that start with "ال" and should not lose their prefix.
_AR_PRESERVE_WORDS = (
    "الله", "الذي", "التي", "الذين", "اللواتي", "اللاتي", "الان", "الي", "الف", "الم",
)

# Common Arabic inflectional/pronominal suffixes ordered longest-first.
_AR_SUFFIXES = (
    "تما", "تكم", "تهم", "تهن", "كما", "هما", "ونا", "ينا", "اتك", "اته", "اتها",
    "ون", "ين", "ات", "تم", "تن", "كم", "كن", "هم", "هن", "نا", "ها", "ني",
    "ية", "يا", "وا", "تا", "ة", "ه", "ي", "ك", "ت",
)

_AR_STEM_RULES = {
    "normalize": "fold",
    "pre_replacements": [["أ", "ا"], ["إ", "ا"], ["آ", "ا"], ["ٱ", "ا"], ["ى", "ي"], ["ة", "ه"]],
    "preserve_words": list(_AR_PRESERVE_WORDS),
    "strip_proclitics": list(_AR_PROCLITICS),
    "min_proclitic_stem": 2,
    "suffixes": list(_AR_SUFFIXES),
    "min_stem": 3,
    "min_word_len_for_suffix": 4,
    "max_len": 0,
}


def arabic_stem(word: str) -> str:
    """Arabic declarative prefix/suffix stemmer backed by ``_AR_STEM_RULES``."""
    return AR_PROFILE.stem(word)


_AR_CORE_STOP = frozenset(
    """في من إلى على عن مع بين حتى منذ منذو ثم أو أم و ف ب ك ل لا لم لن ما ليس
    إن أن كان كانت كانوا يكون تكون هذا هذه هؤلاء ذلك تلك أولئك هنا هناك هو هي هم
    هن هما أنا نحن أنت أنتم أنتن الذي التي الذين اللواتي كل بعض غير مثل حول فوق
    تحت أمام خلف قبل بعد عند لدى نحو ضد خلال عبر دون سوى لكن بل قد لقد س سوف
    إذا لو كما بينما حيث كيف متى أين لماذا ماذا من هل نعم كلا جدا فقط أيضا""".split()
)

_AR_FUNCTION_WORDS = _AR_CORE_STOP | frozenset(
    """الذي التي الذين اللاتي اللواتي الآن اليوم غدا أمس دائما أبدا أحيانا كثيرا
    قليلا جدا ربما تماما تقريبا جميع معظم آخر أخرى آخرون نفس ذات أي أحد إحدى
    شيء لاشيء كلما مهما أينما عندما حينما لأن بسبب لذلك هكذا إذن بالتالي ومع""".split()
)

# Derivational nisba suffix family (excludes pure inflectional sound plural/dual endings).
_AR_DERIVED_SUFFIX_FAMILIES: tuple[tuple[str, ...], ...] = (
    ("ية", "يات", "يون", "يين", "يان", "يتان", "يتين"),
)

_AR_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": "nominal sentences, definite article الـ, basic prepositions (في، من، إلى، على), present tense.",
        "vocabulary": "everyday concrete nouns, greetings, family, places, and core verbs (كان، ذهب، كتب، قرأ).",
        "gloss_rate": "almost every {target} phrase",
    },
    "A2": {
        "grammar": "past and present conjugation, idafa (construct state), attached possessive pronouns, basic plurals.",
        "vocabulary": "daily routines, travel, food, weather, and high-frequency connectors (لأن، ولكن، ثم).",
        "gloss_rate": "most {target} phrases",
    },
    "B1": {
        "grammar": "broken plurals, derived verb patterns, relative pronouns (الذي، التي), modal verbs (يمكن، يجب).",
        "vocabulary": "discourse connectors (بينما، لذلك، بالإضافة إلى), abstract nouns, and everyday idioms.",
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": "passive voice, conditional clauses (إذا، لو), formal MSA subordination and verbal nouns (مصدر).",
        "vocabulary": "media, cultural, and academic vocabulary; idiomatic collocations.",
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": "full Modern Standard Arabic literary and journalistic register, rhetorical structures.",
        "vocabulary": "idiomatic, classical-influenced, and figurative expressions.",
        "gloss_rate": "rarely, and only for true idioms",
    },
}

_AR_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
        "{base} glosses in (*...*) right after phrases whose meaning is not obvious "
        "(include inline vocalization/harakat marks directly on Arabic words like مَرْحَباً without ruby brackets)."
    ),
    "sentence": (
        "  Alternate whole {target} sentences with untouched {base} sentences so every "
        "sentence stays cleanly in a single language."
    ),
}

AR_PROFILE = LanguageProfile(
    code="ar",
    name="Arabic",
    native_name="العربية",
    script="arabic",
    direction="rtl",
    word_spaced=True,
    cased=False,
    proficiency_scale="CEFR",
    lemma_guidance="unvocalized or vocalized Modern Standard Arabic dictionary headword (3rd-person singular past for verbs, singular indefinite for nouns)",
    focus_guidance="include common idafa phrases, verb-preposition pairs, and high-frequency connectors.",
    cefr_guidance=_AR_CEFR_GUIDANCE,
    weave_examples=_AR_WEAVE_EXAMPLES,
    word_pattern=AR_WORD_PATTERN,
    stopwords=_AR_FUNCTION_WORDS,
    function_words=_AR_FUNCTION_WORDS,
    derived_suffix_families=_AR_DERIVED_SUFFIX_FAMILIES,
    sentence_end_pattern=r"[.!?…؟؛]+[\"”'’)\]]*",
    sentence_punct=".!?…؟؛،\"'“‘«»-–—(",
    abbreviations=("د", "أ", "م", "ص", "ج", "إلخ", "هـ"),
    min_word_length=2,
    min_stem_length=2,
    min_source_length=2,
    tts_locales=("ar-SA", "ar-EG", "ar-AE", "ar"),
    tts_rate=0.92,
    reading_aids=(
        ReadingAid(
            id="tashkeel",
            label="Tashkeel",
            kind="inline",
            default_mode="adaptive",
            applies_to="target",
            modes=("adaptive", "all", "off"),
            prompt_hint="Inline Arabic vocalization marks (harakat/tashkeel) directly on Arabic words (e.g. كِتَابٌ, مَرْحَباً)",
            prompt_rule=(
                "- For Arabic target words, include inline vocalization marks (harakat/tashkeel: "
                "fatha, kasra, damma, sukun, shadda, tanwin) directly on the Arabic script "
                "(e.g. كِتَابٌ, مَرْحَباً). Do not wrap Arabic words in {base|aid} ruby brackets."
            ),
            strip_pattern=r"[\u064b-\u065f\u0670]",
            card_field="reading",
            card_label="Transliteration",
            card_placeholder="Latin transliteration (e.g. kitāb)",
        ),
    ),
    stemmer=None,
    stem_rules=_AR_STEM_RULES,
    explain_headings=("المعنى", "القواعد", "انتبه"),
    byline_prefix="بقلم ",
    fallback_vocab_example="ابحث عن **{term}** في الدرس واقرأه في السياق.",
)

"""English language profile (``en``)."""

from __future__ import annotations

from ..morphology import (
    DEFAULT_LATIN_NON_VERB_TAIL_PAIRS,
    DEFAULT_LATIN_PLURAL_RULES,
    LexiconMorphologyRules,
    PluralRule,
    StemTailPair,
    VerbInflectionGuard,
)
from ..phonetics.en import english_to_ipa
from ..phonetics.en_notes import english_pronunciation_note
from ..types import LanguageProfile, ReadingAid

EN_WORD_PATTERN = r"[A-Za-z]+(?:['’][A-Za-z]+)*"

_EN_IRREGULARS: dict[str, str] = {
    "was": "be", "were": "be", "been": "be", "am": "be", "is": "be", "are": "be", "being": "be",
    "went": "go", "gone": "go", "goes": "go", "going": "go",
    "have": "have", "had": "have", "has": "have", "having": "have",
    "did": "do", "does": "do", "done": "do", "doing": "do",
    "said": "say", "says": "say",
    "make": "make", "made": "make", "makes": "make", "making": "make",
    "take": "take", "took": "take", "taken": "take", "takes": "take", "taking": "take",
    "come": "come", "came": "come", "comes": "come", "coming": "come",
    "saw": "see", "seen": "see", "sees": "see",
    "knew": "know", "known": "know", "knows": "know",
    "got": "get", "gotten": "get", "gets": "get", "getting": "get",
    "give": "give", "gave": "give", "given": "give", "gives": "give", "giving": "give",
    "found": "find", "finds": "find",
    "thought": "think", "thinks": "think",
    "told": "tell", "tells": "tell",
    "become": "become", "became": "become", "becomes": "become",
    "leave": "leave", "left": "leave", "leaves": "leave", "leaving": "leave",
    "felt": "feel", "feels": "feel",
    "brought": "bring", "brings": "bring",
    "began": "begin", "begun": "begin", "begins": "begin", "beginning": "begin",
    "kept": "keep", "keeps": "keep",
    "held": "hold", "holds": "hold",
    "write": "write", "wrote": "write", "written": "write", "writes": "write", "writing": "write",
    "stood": "stand", "stands": "stand",
    "heard": "hear", "hears": "hear",
    "meant": "mean", "means": "mean",
    "met": "meet", "meets": "meet",
    "ran": "run", "runs": "run", "running": "run",
    "paid": "pay", "pays": "pay",
    "sat": "sit", "sits": "sit", "sitting": "sit",
    "spoke": "speak", "spoken": "speak", "speaks": "speak",
    "led": "lead", "leads": "lead",
    "grew": "grow", "grown": "grow", "grows": "grow",
    "lose": "lose", "lost": "lose", "loses": "lose", "losing": "lose",
    "fell": "fall", "fallen": "fall", "falls": "fall",
    "sent": "send", "sends": "send",
    "built": "build", "builds": "build",
    "understood": "understand", "understands": "understand",
    "drew": "draw", "drawn": "draw", "draws": "draw",
    "broke": "break", "broken": "break", "breaks": "break",
    "spent": "spend", "spends": "spend",
    "bought": "buy", "buys": "buy",
    "wore": "wear", "worn": "wear", "wears": "wear",
    "choose": "choose", "chose": "choose", "chosen": "choose", "chooses": "choose",
    "drive": "drive", "drove": "drive", "driven": "drive", "drives": "drive", "driving": "drive",
    "ate": "eat", "eaten": "eat", "eats": "eat",
    "drank": "drink", "drunk": "drink", "drinks": "drink",
    "sang": "sing", "sung": "sing", "sings": "sing",
    "swam": "swim", "swum": "swim", "swims": "swim", "swimming": "swim",
    "flew": "fly", "flown": "fly", "flies": "fly",
    "slept": "sleep", "sleeps": "sleep",
    "taught": "teach", "teaches": "teach",
    "caught": "catch", "catches": "catch",
    "won": "win", "wins": "win", "winning": "win",
    "children": "child",
    "people": "person",
    "men": "man",
    "women": "woman",
    "feet": "foot",
    "teeth": "tooth",
    "mouse": "mouse", "mice": "mouse",
    "goose": "goose", "geese": "goose",
    "life": "life", "lives": "life",
    "knife": "knife", "knives": "knife",
    "wife": "wife", "wives": "wife",
    "better": "good", "best": "good",
    "worse": "bad", "worst": "bad",
    "further": "far", "furthest": "far", "farther": "far", "farthest": "far",
    "older": "old", "oldest": "old", "elder": "old", "eldest": "old",
}

_EN_SUFFIXES = ("ing", "ed", "est", "er", "ly", "es", "s", "e")

_EN_POST_SUFFIX_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("nn", "n"),
    ("gg", "g"),
    ("tt", "t"),
    ("pp", "p"),
    ("dd", "d"),
    ("mm", "m"),
    ("bb", "b"),
    ("rr", "r"),
    ("i", "y"),
)

_EN_MIN_STEM = 3
_EN_MIN_WORD_LEN_FOR_SUFFIX = 4


def english_stem(word: str) -> str:
    """English inflectional stemmer backed by declarative ``_EN_STEM_RULES``."""
    return EN_PROFILE.stem(word)


_EN_STEM_RULES = {
    "normalize": "fold",
    "preserve_words": ["not"],
    "irregulars": dict(_EN_IRREGULARS),
    "suffixes": list(_EN_SUFFIXES),
    "post_suffix_replacements": [list(pair) for pair in _EN_POST_SUFFIX_REPLACEMENTS],
    "min_stem": _EN_MIN_STEM,
    "min_word_len_for_suffix": _EN_MIN_WORD_LEN_FOR_SUFFIX,
    "max_len": 0,
}

_EN_DERIVED_SUFFIX_FAMILIES: tuple[tuple[str, ...], ...] = (
    ("tion", "tions"),
    ("sion", "sions"),
    ("ment", "ments"),
    ("ness", "nesses"),
    ("ity", "ities"),
    ("able", "ables"),
    ("ible", "ibles"),
    ("ful", "fuls"),
    ("less",),
    ("ous",),
    ("ive", "ives"),
    ("ize", "izes", "ized", "izing"),
    ("ise", "ises", "ised", "ising"),
    ("ship", "ships"),
    ("hood", "hoods"),
    ("ism", "isms"),
    ("ist", "ists"),
    ("ance", "ances"),
    ("ence", "ences"),
)

EN_STOPWORDS = frozenset(
    """the and for that with this from have been were are was will would could should
    they them their there here what when where which while whose about into over
    than then they're more most some such only also just very much many other
    these those your you're our ours its it's does did doing done make makes made
    take takes taken give gives given come comes came goes went going said says
    say see sees seen look looks looked know knows known think thinks thought
    a an of in on at by to as is am it or but not no nor so if be been being do
    has had can may might must my me we us he she his her him one two all any
    out up down off own same too why how who whom both each few per via within
    without across along around near upon toward towards against between among
    during before after above below under shall i your something someone thing
    things way ways able like get gets got put puts use used using again once
    because
    don't doesn't didn't can't won't isn't aren't wasn't weren't
    we're i'm he's she's that's i've we've they've you've
    i'll you'll he'll she'll we'll they'll i'd you'd he'd she'd we'd they'd here's
    couldn't wouldn't shouldn't haven't hasn't hadn't let's there's what's who's""".split()
)

EN_HMM_WORDS = frozenset(
    """
    the a an and or but if of to in on at by for with from as is are was were be
    been being am has have had do does did will would can could shall should may
    might must this that these those it its he she they them their his her we us
    our you your i me my not no so than then there here when where which who whom
    whose what how why all any some more most other such only also very just into
    over after before between during about up down out off again once because
    while both each few many much own same too s t don now
    don't doesn't didn't can't won't isn't aren't wasn't weren't
    we're i'm he's she's that's it's they're you're i've we've they've you've
    i'll you'll he'll she'll we'll they'll i'd you'd he'd she'd we'd they'd here's
    couldn't wouldn't shouldn't haven't hasn't hadn't let's there's what's who's
    art artist artists work works world human humans life time year years century
    history culture language languages word words text texts idea ideas mind brain
    thought knowledge question questions form forms way ways part parts thing
    things case cases example examples change changes process processes system
    systems model models data information technology machine machines tool tools
    future past present real reality truth meaning value values power reason
    reasons effect effects cause causes result results problem problems solution
    theme point points place places group groups society social person people
    name names number new old great large big better worse greater less first last
    own possible impossible important different general common simple complex
    difficult easy clear dark understand learn teach show say says said speak talk
    write writes read think thinks believe believes create creates produce
    generate change follow continue achieve get allow seem seems remain stay
    become becomes need needs want wants see seen make makes made give gives
    take takes come comes go goes know knows find finds look looks feel feels
    still even though however perhaps maybe almost often always never sometimes
    """.split()
)

EN_HMM_SUFFIXES = ("ing", "tion", "sion", "ough")

_EN_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "simple present tense, be/have, and basic subject-verb-object clauses with "
            "and, but, because, and so; short concrete sentences without passive voice."
        ),
        "vocabulary": (
            "the highest-frequency everyday nouns, verbs, and time words for routines, "
            "family, travel, and food."
        ),
        "gloss_rate": "almost every {target} phrase",
    },
    "A2": {
        "grammar": (
            "simple past, going-to/will future, basic modals (can, should, have to), "
            "and everyday phrasal verbs in short connected clauses."
        ),
        "vocabulary": (
            "common daily verbs, descriptive adjectives, and frequent everyday collocations "
            "rather than rare single words."
        ),
        "gloss_rate": "most {target} phrases",
    },
    "B1": {
        "grammar": (
            "present perfect, conditionals, relative clauses (who, which, that), "
            "and standard discourse markers (however, although, therefore)."
        ),
        "vocabulary": (
            "high-utility phrasal verbs, multi-word connectors, and natural collocations "
            "that carry essays and journalism."
        ),
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": (
            "passive constructions, mixed conditionals, participle clauses, and "
            "layered subordination with precise tense contrast."
        ),
        "vocabulary": (
            "abstract, editorial, and academic collocations, hedged phrasing, and "
            "idiomatic phrasal verbs."
        ),
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": (
            "full journalistic and literary range, inversion, cleft sentences, "
            "and deliberate control of rhythm and register."
        ),
        "vocabulary": (
            "nuanced idioms, figurative collocations, and register-specific phrasing "
            "that a literal translation would miss."
        ),
        "gloss_rate": "rarely, and only for true idioms",
    },
}

_EN_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
        "{base} glosses in (*...*) right after phrases whose meaning is not obvious "
        '(e.g. **turn out to be** (*result / prove to be*) or **keep track of** (*follow*)).'
    ),
    "sentence": (
        "  Alternate whole {target} sentences with untouched {base} sentences so every "
        "sentence stays cleanly in a single language, keeping natural {target} tense and rhythm."
    ),
}

EN_PROFILE = LanguageProfile(
    code="en",
    name="English",
    native_name="English",
    script="latin",
    word_spaced=True,
    cased=True,
    proficiency_scale="CEFR",
    lemma_guidance="base dictionary form (bare infinitive without 'to' for verbs, singular for nouns, base form for adjectives)",
    focus_guidance="include at least two multi-word expressions (such as phrasal verbs, natural collocations, or everyday idioms) rather than only single nouns.",
    cefr_guidance=_EN_CEFR_GUIDANCE,
    weave_examples=_EN_WEAVE_EXAMPLES,
    word_pattern=EN_WORD_PATTERN,
    stopwords=EN_STOPWORDS,
    function_words=EN_STOPWORDS,
    derived_suffix_families=_EN_DERIVED_SUFFIX_FAMILIES,
    hmm_words=EN_HMM_WORDS,
    hmm_suffixes=EN_HMM_SUFFIXES,
    abbreviations=("Mr", "Mrs", "Ms", "Dr", "Prof", "Sr", "Jr", "vs", "etc", "e.g", "i.e"),
    tts_locales=("en-US", "en-GB", "en"),
    tts_rate=1.0,
    reading_aids=(
        ReadingAid(
            id="ipa",
            label="IPA",
            kind="phonetic",
            default_mode="off",
            applies_to="target",
            modes=("off", "on"),
            prompt_hint="broad General American or Received Pronunciation IPA in slashes; note silent letters or stress shifts",
            card_field="ipa",
            card_label="IPA",
            card_placeholder="/.../",
        ),
    ),
    stemmer=None,
    stem_rules=_EN_STEM_RULES,
    lexicon_rules=LexiconMorphologyRules(
        plural_rules=(*DEFAULT_LATIN_PLURAL_RULES, PluralRule(suffix="ies", replacement="y")),
        non_verb_single_char_tails="",
        non_verb_tail_pairs=(
            *DEFAULT_LATIN_NON_VERB_TAIL_PAIRS,
            StemTailPair(head_tail="y", form_tail="i", prefix_match=True),
        ),
        verb_guard=VerbInflectionGuard(
            infinitive_suffixes=("e",),
            disallowed_form_suffix="",
            max_head_len=12,
        ),
    ),
    explain_headings=("Means", "Grammar", "Watch out"),
    byline_prefix="By ",
    fallback_vocab_example="Search the lesson for **{term}** and read it in place.",
    kokoro_default_voice="af_heart",
    kokoro_voice_prefixes=("af_", "am_", "bf_", "bm_"),
    tts_sample_sentence="Hello, this is a voice sample for your bilingual reading session.",
    detect_strong_words=frozenset({
        "the", "and", "that", "for", "with", "this", "from", "have", "are", "was",
        "were", "been", "will", "would", "which", "their", "about", "into", "they",
        "not", "but", "you", "your", "can", "has", "had", "its", "our", "more",
        "than", "when", "what", "who", "all", "also", "only", "other", "such",
        "these", "those", "because", "through", "between", "during", "without",
        "however", "while", "where", "there", "here", "after", "before", "could",
        "should", "each", "many", "most", "some", "them", "then", "does", "did",
    }),
    detect_common_words=frozenset({
        "a", "an", "in", "on", "to", "of", "is", "it", "be", "as", "at", "by", "or", "if", "we", "he", "no",
    }),
    ipa_transcriber=english_to_ipa,
    pronunciation_noter=english_pronunciation_note,
    starter_presets=(
        {
            "id": "en-a1-bakery",
            "level": "A1",
            "title": "Warm bread at the corner bakery",
            "summary": "A short everyday morning bakery scene.",
            "text": (
                "Every morning I walk to the small bakery on the corner before the street gets busy. "
                "Warm bread sits near the window and the baker greets each neighbor by name.\n\n"
                "I buy a loaf and a cup of coffee, then sit on a park bench for ten quiet minutes before starting my day."
            ),
        },
        {
            "id": "en-a2-train",
            "level": "A2",
            "title": "The evening train in the rain",
            "summary": "An evening commute home through a rainy city.",
            "text": (
                "When the evening rain began, commuters gathered under the station roof with dark umbrellas. "
                "I boarded the quiet local train and found a window seat.\n\n"
                "Shop lights reflected along the wet streets outside, turning an ordinary ride home into a calm pause at the end of the afternoon."
            ),
        },
        {
            "id": "en-b1-reading",
            "level": "B1",
            "title": "Why slow reading sticks",
            "summary": "A short essay on the value of unhurried reading.",
            "text": (
                "Even when short summaries are everywhere, a few uninterrupted paragraphs still teach more than a dozen quick headlines. "
                "Following one idea across a scene gives new words real context.\n\n"
                "When you return to those phrases a day later, the memory of the story helps the vocabulary surface naturally."
            ),
        },
    ),
)

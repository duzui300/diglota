"""English language profile (``en``)."""

from __future__ import annotations

from ..types import LanguageProfile

EN_WORD_PATTERN = r"[A-Za-z]+"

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
    because""".split()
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

EN_PROFILE = LanguageProfile(
    code="en",
    name="English",
    native_name="English",
    script="latin",
    word_spaced=True,
    cased=True,
    proficiency_scale="CEFR",
    word_pattern=EN_WORD_PATTERN,
    stopwords=EN_STOPWORDS,
    function_words=EN_STOPWORDS,
    hmm_words=EN_HMM_WORDS,
    hmm_suffixes=EN_HMM_SUFFIXES,
    abbreviations=("Mr", "Mrs", "Ms", "Dr", "Prof", "Sr", "Jr", "vs", "etc", "e.g", "i.e"),
    tts_locales=("en-US", "en-GB", "en"),
    tts_rate=1.0,
)

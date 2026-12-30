"""German language profile (``de``)."""

from __future__ import annotations

from ..morphology import (
    DEFAULT_LATIN_NON_VERB_TAIL_PAIRS,
    DEFAULT_LATIN_PLURAL_RULES,
    LexiconMorphologyRules,
)
from ..phonetics.de import german_to_ipa
from ..phonetics.de_notes import german_pronunciation_note
from ..types import LanguageProfile, ReadingAid

DE_ACCENTS = frozenset("äöüßÄÖÜ")
DE_WORD_PATTERN = r"[A-Za-zÄÖÜäöüß]+"

_DE_IRREGULARS: dict[str, str] = {
    "sein": "sei", "bin": "sei", "bist": "sei", "ist": "sei", "sind": "sei", "seid": "sei",
    "war": "sei", "warst": "sei", "waren": "sei", "wart": "sei", "gewesen": "sei",
    "haben": "hab", "habe": "hab", "hast": "hab", "hat": "hab", "habt": "hab",
    "hatte": "hab", "hatten": "hab", "gehabt": "hab",
    "werden": "werd", "werde": "werd", "wirst": "werd", "wird": "werd",
    "wurde": "werd", "wurden": "werd", "geworden": "werd",
    "gehen": "geh", "ging": "geh", "gingen": "geh", "gegangen": "geh",
    "kommen": "komm", "kam": "komm", "kamen": "komm", "gekommen": "komm",
    "sehen": "seh", "sieht": "seh", "sah": "seh", "sahen": "seh", "gesehen": "seh",
    "sprechen": "sprech", "spricht": "sprech", "sprach": "sprech", "sprachen": "sprech", "gesprochen": "sprech",
    "nehmen": "nehm", "nimmt": "nehm", "nahm": "nehm", "nahmen": "nehm", "genommen": "nehm",
    "geben": "geb", "gibt": "geb", "gab": "geb", "gaben": "geb", "gegeben": "geb",
    "bleiben": "bleib", "blieb": "bleib", "blieben": "bleib", "geblieben": "bleib",
    "schreiben": "schreib", "schrieb": "schreib", "schrieben": "schreib", "geschrieben": "schreib",
    "lesen": "les", "liest": "les", "las": "les", "lasen": "les", "gelesen": "les",
    "finden": "find", "fand": "find", "fanden": "find", "gefunden": "find",
    "stehen": "steh", "stand": "steh", "standen": "steh", "gestanden": "steh",
    "wissen": "wiss", "weiss": "wiss", "weiß": "wiss", "wusste": "wiss", "wussten": "wiss", "gewusst": "wiss",
    "konnen": "konn", "kann": "konn", "kannst": "konn", "konnte": "konn", "konnten": "konn",
    "mussen": "muss", "muss": "muss", "musst": "muss", "musste": "muss", "mussten": "muss",
    "wollen": "woll", "will": "woll", "willst": "woll", "wollte": "woll", "wollten": "woll",
    "fahren": "fahr", "fahrt": "fahr", "fuhr": "fahr", "fuhren": "fahr", "gefahren": "fahr",
    "tragen": "trag", "tragt": "trag", "trug": "trag", "trugen": "trag", "getragen": "trag",
    "bringen": "bring", "brachte": "bring", "brachten": "bring", "gebracht": "bring",
    "denken": "denk", "dachte": "denk", "dachten": "denk", "gedacht": "denk",
    "verstehen": "versteh", "verstand": "versteh", "verstanden": "versteh",
    "beginnen": "beginn", "begann": "beginn", "begannen": "beginn", "begonnen": "beginn",
    "bekommen": "bekomm", "bekam": "bekomm", "bekamen": "bekomm",
    "beschreiben": "beschreib", "beschrieb": "beschreib", "beschrieben": "beschreib",
    "besprechen": "besprech", "besprach": "besprech", "besprochen": "besprech",
    "entscheiden": "entscheid", "entschied": "entscheid", "entschieden": "entscheid",
    "entstehen": "entsteh", "entstand": "entsteh", "entstanden": "entsteh",
    "erfahren": "erfahr", "erfuhr": "erfahr",
    "erhalten": "erhalt", "erhielt": "erhalt",
    "erkennen": "erkenn", "erkannte": "erkenn", "erkannt": "erkenn",
    "erscheinen": "erschein", "erschien": "erschein", "erschienen": "erschein",
    "verbringen": "verbring", "verbrachte": "verbring", "verbracht": "verbring",
    "vergessen": "vergess", "vergass": "vergess",
    "verlieren": "verlier", "verlor": "verlier", "verloren": "verlier",
    "versprechen": "versprech", "versprach": "versprech", "versprochen": "versprech",
    "empfehlen": "empfehl", "empfahl": "empfehl", "empfohlen": "empfehl",
    "helfen": "helf", "half": "helf", "hilft": "helf", "geholfen": "helf",
    "treffen": "treff", "traf": "treff", "trifft": "treff", "getroffen": "treff",
    "essen": "ess", "ass": "ess", "isst": "ess", "gegessen": "ess",
    "trinken": "trink", "trank": "trink", "getrunken": "trink",
    "schlafen": "schlaf", "schlief": "schlaf", "geschlafen": "schlaf",
    "halten": "halt", "hielt": "halt", "gehalten": "halt",
    "lassen": "lass", "liess": "lass", "gelassen": "lass",
    "ziehen": "zieh", "zog": "zieh", "gezogen": "zieh",
    "schliessen": "schliess", "schloss": "schliess", "geschlossen": "schliess",
    "bitten": "bitt", "bat": "bitt", "gebeten": "bitt",
    "liegen": "lieg", "lag": "lieg", "gelegen": "lieg",
    "sitzen": "sitz", "sass": "sitz", "gesessen": "sitz",
    "laufen": "lauf", "lief": "lauf", "gelaufen": "lauf",
    "rufen": "ruf", "rief": "ruf", "gerufen": "ruf",
    "besser": "gut", "beste": "gut", "besten": "gut",
    "hauser": "haus", "hausern": "haus",
    "bucher": "buch", "buchern": "buch",
    "kinder": "kind", "kindern": "kind",
    "manner": "mann", "mannern": "mann",
    "stadte": "stadt", "stadten": "stadt",
    "lander": "land", "landern": "land",
}

_DE_SUFFIXES = (
    "enden", "ende", "test", "ten", "tet", "est", "ern", "ers",
    "en", "er", "es", "em", "et", "te", "st", "e",
)

_DE_SEPARABLE_INFIXES: tuple[tuple[str, str], ...] = (
    ("zusammen", "ge"),
    ("zuruck", "ge"),
    ("nach", "ge"),
    ("auf", "ge"),
    ("aus", "ge"),
    ("bei", "ge"),
    ("ein", "ge"),
    ("her", "ge"),
    ("hin", "ge"),
    ("los", "ge"),
    ("mit", "ge"),
    ("vor", "ge"),
    ("weg", "ge"),
    ("ab", "ge"),
    ("an", "ge"),
    ("zu", "ge"),
)

_DE_PREFIX_PRESERVE_WORDS = (
    "gebaude", "gebiet", "geburt", "gedanke", "gedicht", "gefahr", "gefuhl", "gegend",
    "geheimnis", "gemeinde", "gemuse", "gerat", "gericht", "geruch", "geschaft",
    "geschenk", "geschichte", "gesetz", "gesicht", "gesprach", "getrank", "gewicht",
    "gewitter",
)

_DE_MIN_STEM = 3
_DE_MIN_WORD_LEN_FOR_SUFFIX = 4


def german_stem(word: str) -> str:
    """German inflectional stemmer backed by declarative ``_DE_STEM_RULES``."""
    return DE_PROFILE.stem(word)


_DE_STEM_RULES = {
    "normalize": "fold",
    "pre_replacements": [["ß", "ss"]],
    "prefix_preserve_words": list(_DE_PREFIX_PRESERVE_WORDS),
    "strip_infixes": [list(pair) for pair in _DE_SEPARABLE_INFIXES],
    "min_infix_stem": 4,
    "strip_prefixes": ["ge"],
    "min_prefix_stem": 4,
    "prefix_strip_suffixes": ["t"],
    "irregulars": dict(_DE_IRREGULARS),
    "suffixes": list(_DE_SUFFIXES),
    "min_stem": _DE_MIN_STEM,
    "min_word_len_for_suffix": _DE_MIN_WORD_LEN_FOR_SUFFIX,
    "max_len": 0,
}

_DE_DERIVED_ENDINGS = ("", "e", "en", "er", "es", "em", "s")


def _de_family(base: str) -> tuple[str, ...]:
    return tuple(base + ending for ending in _DE_DERIVED_ENDINGS)


_DE_DERIVED_SUFFIX_FAMILIES: tuple[tuple[str, ...], ...] = (
    _de_family("ung"),
    _de_family("heit"),
    _de_family("keit"),
    _de_family("schaft"),
    _de_family("lich"),
    _de_family("isch"),
    _de_family("bar"),
    _de_family("sam"),
    _de_family("los"),
    _de_family("voll"),
    _de_family("tion"),
    _de_family("sion"),
    _de_family("tat"),
    ("ismus", "ismen"),
    ("ist", "isten", "ists", "istin", "istinnen"),
    _de_family("erei"),
)

_DE_CORE_STOP = frozenset(
    """der die das den dem des ein eine einen einem einer eines und oder aber denn
    sondern doch weil obwohl wenn als dass ob zu von mit bei nach aus vor über unter
    zwischen durch für gegen ohne um auf in an am im vom zum zur ins ans aufs nicht
    kein keine keinen keinem keiner ich du er sie es wir ihr mich dich sich uns euch
    mir dir ihm ihn ihnen mein dein sein ihr unser euer ist sind war waren bin bist
    seid sein hat haben hatte hatten wird werden wurde wurden kann können konnte
    muss müssen musste soll sollen will wollen darf dürfen mag mögen""".split()
)

_DE_FUNCTION_WORDS = _DE_CORE_STOP | frozenset(
    """auch noch schon nur sehr viel mehr wenig ganz immer nie oft manchmal heute
    morgen gestern hier dort da wo wann wie warum wer was welcher welche welches
    dieser diese dieses jener jene jenes alle alles jeder jede jedes man etwas nichts
    so dann danach vorher später wieder weiter zurück zusammen allein erst sogar
    besonders deshalb darum trotzdem allerdings jedoch zwar etwa ungefähr fast kaum""".split()
)

DE_HMM_WORDS = _DE_FUNCTION_WORDS | frozenset(
    """
    stadt straße strasse haus häuser hauser fenster tür tuer tisch stuhl buch bücher
    buecher zeit jahr jahre tag tage nacht woche monat morgen abend frühling sommer
    herbst winter wetter regen sonne wind luft wasser kaffee tee brot bäckerei
    baeckerei laden markt bahnhof zug straßenbahn strassenbahn brücke bruecke platz
    garten baum bäume baeume dach dächer daecher strom energie sonne solar projekt
    gemeinde nachbar nachbarn nachbarschaft familie freund freunde kind kinder mensch
    menschen leute welt leben arbeit schule universität sprache wort wörter woerter
    geschichte kultur musik licht schatten geruch duft stimme gespräch gespraech
    frage antwort gedanke idee plan weg reise buchhandlung bibliothek papier brief
    groß gross klein alt neu jung warm kalt heiß heiss kühl kuehl ruhig leise laut
    hell dunkel schnell langsam früh frueh spät spaet gut schlecht wichtig einfach
    schwer leicht klar offen geschlossen frisch freundlich sicher sauber gemeinsam
    gehen kommen sehen hören hoeren sprechen sagen fragen antworten lesen schreiben
    lernen arbeiten leben wohnen kaufen verkaufen zahlen bringen nehmen geben bleiben
    stehen sitzen warten öffnen oeffnen schließen schliessen bauen planen nutzen
    sparen teilen helfen zeigen erklären erklaeren verstehen glauben denken wissen
    """.split()
)

DE_HMM_SUFFIXES = (
    "ung", "ungen", "heit", "heiten", "keit", "keiten", "schaft", "lich", "ische",
    "ischen", "chen", "lein", "ieren", "ierte", "iert",
)

_DE_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "present tense with verb-second (V2) word order; nominative and accusative articles "
            "(der/die/das, ein/eine); connectors und, aber, oder, denn. No passive or subjunctive."
        ),
        "vocabulary": (
            "high-frequency concrete nouns (with articles), everyday verbs, and core phrases "
            "for bakeries, transit, weather, and daily routines."
        ),
        "gloss_rate": "almost every {target} phrase",
    },
    "A2": {
        "grammar": (
            "Perfekt past tense, modal verbs with sentence brackets (Satzklammer), dative "
            "prepositions (mit, bei, nach, von, zu), and subordinate clauses with weil and dass."
        ),
        "vocabulary": (
            "common separable verbs (aufmachen, mitnehmen, einsteigen), descriptive adjectives, "
            "and everyday compounds for city life and travel."
        ),
        "gloss_rate": "most {target} phrases",
    },
    "B1": {
        "grammar": (
            "Präteritum in narration, relative clauses, Konjunktiv II for polite or hypothetical "
            "statements, passive voice (werden + Partizip II), and connectors obwohl, während, trotzdem."
        ),
        "vocabulary": (
            "productive noun compounds, prepositional verbs, and discourse connectors "
            "for essays, journalism, and short fiction."
        ),
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": (
            "extended participial attributes, passive alternatives (sich lassen, sein + zu), "
            "Konjunktiv I in reported speech, and layered subordination."
        ),
        "vocabulary": (
            "abstract, policy, and academic compounds, nuanced modal particles (doch, eben, ja), "
            "and idiomatic verb-noun collocations."
        ),
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": (
            "full journalistic and literary range, nominalized style, subtle register shifts, "
            "and deliberate control of field topology (Vorfeld/Nachfeld)."
        ),
        "vocabulary": (
            "idiomatic expressions, figurative compounds, and register-specific phrasing "
            "where literal {base} equivalents diverge."
        ),
        "gloss_rate": "rarely, and only for true idioms",
    },
}

_DE_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
        "{base} glosses in (*...*) right after phrases whose meaning is not obvious "
        "(keep all German nouns capitalized, e.g. **die kleine Bäckerei** or **trotzdem**)."
    ),
    "sentence": (
        "  Alternate whole {target} sentences with untouched {base} sentences so every "
        "sentence stays cleanly in a single language."
    ),
}

DE_PROFILE = LanguageProfile(
    code="de",
    name="German",
    native_name="Deutsch",
    script="latin",
    direction="ltr",
    word_spaced=True,
    cased=True,
    nouns_capitalized=True,
    proficiency_scale="CEFR",
    lemma_guidance="dictionary form (infinitive for verbs, nominative singular with article or capitalized noun for nouns, uninflected base for adjectives)",
    focus_guidance="include at least two multi-word expressions (such as separable-verb phrases, noun compounds in context, or discourse connectors) rather than only single nouns.",
    cefr_guidance=_DE_CEFR_GUIDANCE,
    weave_examples=_DE_WEAVE_EXAMPLES,
    word_pattern=DE_WORD_PATTERN,
    accent_chars=DE_ACCENTS,
    stopwords=_DE_FUNCTION_WORDS,
    function_words=_DE_FUNCTION_WORDS,
    derived_suffix_families=_DE_DERIVED_SUFFIX_FAMILIES,
    hmm_words=DE_HMM_WORDS,
    hmm_suffixes=DE_HMM_SUFFIXES,
    sentence_punct=".!?…„“\"'“‘-–—(",
    abbreviations=("z.B", "bzw", "usw", "Dr", "Prof", "Hr", "Fr", "Str", "ca", "vgl", "Nr"),
    tts_locales=("de-DE", "de-AT", "de-CH", "de"),
    tts_rate=0.94,
    reading_aids=(
        ReadingAid(
            id="ipa",
            label="IPA",
            kind="phonetic",
            default_mode="off",
            applies_to="target",
            modes=("off", "on"),
            prompt_hint="German broad IPA in slashes; note umlauts, ch/sch, final obstruent devoicing, and primary stress",
            card_field="ipa",
            card_label="IPA",
            card_placeholder="/.../",
        ),
    ),
    stemmer=None,
    stem_rules=_DE_STEM_RULES,
    lexicon_rules=LexiconMorphologyRules(
        orthographic_replacements=(("ß", "ss"),),
        plural_rules=DEFAULT_LATIN_PLURAL_RULES,
        non_verb_single_char_tails="aeiou",
        non_verb_tail_pairs=DEFAULT_LATIN_NON_VERB_TAIL_PAIRS,
    ),
    explain_headings=("Bedeutung", "Grammatik", "Achtung"),
    byline_prefix="Von ",
    fallback_vocab_example="Suche **{term}** in der Lektion und lies es im Kontext.",
    tts_sample_sentence="Hallo, dies ist eine Stimmprobe für dein zweisprachiges Lesen.",
    detect_strong_words=frozenset({
        "der", "die", "das", "und", "den", "dem", "ein", "eine", "einer", "einem",
        "einen", "eines", "ist", "sind", "war", "waren", "wird", "werden", "wurde",
        "wurden", "nicht", "auch", "sich", "mit", "auf", "für", "von", "aus",
        "bei", "nach", "über", "unter", "durch", "gegen", "ohne", "oder", "aber",
        "wenn", "dass", "weil", "wie", "noch", "nur", "schon", "mehr", "sehr",
        "kann", "können", "hat", "haben", "hatte", "sein", "seine", "seiner",
        "ihre", "ihrer", "dieser", "diese", "dieses", "zum", "zur", "vom", "beim",
        "wir", "sie", "ich", "man", "als", "bis", "im", "am", "um",
    }),
    detect_common_words=frozenset({"in", "zu", "es", "er", "so", "an", "des", "da", "ob", "wo", "ab"}),
    detect_diacritic_weights={"ß": 2.5, "ä": 0.9, "ö": 0.9, "ü": 0.7},
    ipa_transcriber=german_to_ipa,
    pronunciation_noter=german_pronunciation_note,
    starter_presets=(
        {
            "id": "de-a1-bakery",
            "level": "A1",
            "title": "Frisches Brot am Morgen",
            "summary": "A simple morning visit to the corner bakery.",
            "text": (
                "Jeden Morgen gehe ich kurz nach sieben Uhr zur kleinen Bäckerei an der Ecke. "
                "Schon vor der Tür riecht es nach warmem Brot und frischem Kaffee.\n\n"
                "Ich kaufe zwei Brötchen und ein Stück Apfelkuchen für später. "
                "Die Bäckerin grüßt freundlich und wünscht allen Kunden einen guten Start in den Tag."
            ),
        },
        {
            "id": "de-a2-tram",
            "level": "A2",
            "title": "Die Abendbahn im Regen",
            "summary": "Riding the tram home through a rainy evening.",
            "text": (
                "Als am späten Nachmittag der Regen einsetzte, füllte sich die Haltestelle schnell mit bunten Schirmen. "
                "Ich stieg in die Straßenbahn ein und fand einen Platz direkt am Fenster.\n\n"
                "Draußen spiegelten sich die Lichter der Geschäfte auf dem nassen Pflaster. "
                "Während die Bahn ruhig durch die Nebenstraßen fuhr, konnte ich endlich tief durchatmen und den Tag hinter mir lassen."
            ),
        },
        {
            "id": "de-b1-solar",
            "level": "B1",
            "title": "Warum kleine Nachbarschaftsprojekte wirken",
            "summary": "A short essay on local community energy initiatives.",
            "text": (
                "Große Veränderungen wirken oft abstrakt, solange sie nur in Berichten vorkommen. "
                "Wenn jedoch mehrere Haushalte einer Straße gemeinsam ein Dach für Solarenergie nutzen oder einen Hof begrünen, wird der Nutzen unmittelbar sichtbar.\n\n"
                "Solche Projekte sparen nicht nur Strom und Kosten, sondern bringen auch Menschen ins Gespräch, die sonst kaum Zeit füreinander finden. "
                "Genau diese greifbare Erfahrung motiviert viele Viertel zum Nachahmen."
            ),
        },
    ),
)

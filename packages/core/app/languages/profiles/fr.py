"""French language profile (``fr``)."""

from __future__ import annotations

from ..morphology import (
    DEFAULT_LATIN_NON_VERB_TAIL_PAIRS,
    DEFAULT_LATIN_PLURAL_RULES,
    LexiconMorphologyRules,
    PluralRule,
)
from ..phonetics.fr import french_to_ipa
from ..phonetics.fr_notes import french_pronunciation_note
from ..types import LanguageProfile, ReadingAid

_FR_PROCLITICS = (
    "jusqu'", "lorsqu'", "puisqu'", "quoiqu'", "qu'",
    "l'", "d'", "j'", "n'", "s'", "t'", "c'", "m'",
)

# High-frequency French irregular forms -> canonical stem (matching folded infinitive stems).
_FR_IRREGULARS: dict[str, str] = {
    "prendre": "prend", "pris": "prend", "prise": "prend", "prises": "prend", "prend": "prend", "prends": "prend", "prennent": "prend", "prenait": "prend",
    "faire": "fai", "fait": "fai", "faite": "fai", "faites": "fai", "faits": "fai", "font": "fai", "fais": "fai", "faisait": "fai", "fera": "fai", "ferai": "fai",
    "dire": "dir", "dit": "dir", "dite": "dir", "dites": "dir", "dis": "dir", "disent": "dir", "disait": "dir",
    "voir": "voi", "vu": "voi", "vue": "voi", "vues": "voi", "vus": "voi", "voit": "voi", "vois": "voi", "voient": "voi", "verra": "voi",
    "savoir": "savo", "su": "savo", "sait": "savo", "sais": "savo", "savent": "savo", "saura": "savo",
    "pouvoir": "pouvo", "pu": "pouvo", "peut": "pouvo", "peux": "pouvo", "peuvent": "pouvo", "pourra": "pouvo",
    "devoir": "devo", "du": "devo", "due": "devo", "doit": "devo", "dois": "devo", "doivent": "devo", "devra": "devo",
    "vouloir": "voulo", "voulu": "voulo", "veut": "voulo", "veux": "voulo", "veulent": "voulo", "voudra": "voulo",
    "venir": "ven", "venu": "ven", "venue": "ven", "venues": "ven", "venus": "ven", "vient": "ven", "viens": "ven", "viennent": "ven", "viendra": "ven",
    "tenir": "ten", "tenu": "ten", "tenue": "ten", "tient": "ten", "tiens": "ten", "tiennent": "ten", "tiendra": "ten",
    "aller": "all", "alle": "all", "allee": "all", "allees": "all", "alles": "all", "vais": "all", "vas": "all", "va": "all", "vont": "all", "irai": "all", "ira": "all", "iront": "all",
    "etre": "etr", "ete": "etr", "suis": "etr", "est": "etr", "sommes": "etr", "etes": "etr", "sont": "etr", "etait": "etr", "etaient": "etr", "serai": "etr", "sera": "etr", "seront": "etr", "fut": "etr", "furent": "etr",
    "avoir": "avo", "ai": "avo", "eu": "avo", "eue": "avo", "avons": "avo", "avez": "avo", "ont": "avo", "avait": "avo", "avaient": "avo", "aurai": "avo", "aura": "avo", "auront": "avo",
    "mettre": "mett", "mis": "mett", "mise": "mett", "mises": "mett", "met": "mett", "mets": "mett", "mettent": "mett",
    "ecrire": "ecri", "ecrit": "ecri", "ecrite": "ecri", "ecrites": "ecri", "ecrits": "ecri", "ecrivent": "ecri",
    "lire": "lir", "lu": "lir", "lue": "lir", "lues": "lir", "lus": "lir", "lit": "lir", "lis": "lir", "lisent": "lir",
    "boire": "boi", "bu": "boi", "bue": "boi", "boit": "boi", "bois": "boi", "boivent": "boi",
    "suivre": "suiv", "suivi": "suiv", "suivie": "suiv", "suit": "suiv", "suivent": "suiv",
    "vivre": "viv", "vecu": "viv", "vecue": "viv", "vit": "viv", "vivent": "viv",
    "ouvrir": "ouvr", "ouvert": "ouvr", "ouverte": "ouvr", "ouvertes": "ouvr", "ouverts": "ouvr",
    "offrir": "offr", "offert": "offr", "offerte": "offr",
    "mourir": "mour", "mort": "mour", "morte": "mour", "mortes": "mour", "morts": "mour", "meurt": "mour",
    "connaitre": "connai", "connu": "connai", "connue": "connai", "connait": "connai",
    "croire": "croi", "cru": "croi", "crue": "croi", "croit": "croi", "croient": "croi",
    "recevoir": "recevo", "recu": "recevo", "recue": "recevo", "recoit": "recevo",
    "comprendre": "compre", "compris": "compre", "comprise": "compre", "comprend": "compre",
    "apprendre": "appren", "appris": "appren", "apprise": "appren", "apprend": "appren",
}

_FR_SUFFIXES = (
    "eraient", "iraient", "erions", "irions", "eriez", "iriez",
    "erons", "irons", "eront", "iront", "erait", "irait", "erais", "irais",
    "aient", "asses", "issent", "issait", "issais", "issons", "issez",
    "antes", "ants", "ante",
    "erai", "irai", "eras", "iras", "erez", "irez", "ions", "iez",
    "iers", "ier",
    "era", "ira", "ons", "ez", "ent", "ant", "ais", "ait",
    "ees", "ies", "ues", "ee", "es", "ie", "ue", "er", "ir", "re", "is", "it", "s", "e",
)
_FR_MIN_STEM = 3


def french_stem(word: str) -> str:
    """French stemmer backed by declarative ``_FR_STEM_RULES``."""
    return FR_PROFILE.stem(word)


_FR_STEM_RULES = {
    "normalize": "fold",
    "strip_proclitics": list(_FR_PROCLITICS),
    "irregulars": dict(_FR_IRREGULARS),
    "suffixes": list(_FR_SUFFIXES),
    "min_stem": _FR_MIN_STEM,
    "max_len": 6,
}


_FR_CORE_STOP = frozenset(
    """de du des le la les un une au aux et ou mais donc or ni car en dans sur
    sous par pour avec sans entre chez vers à ce cet cette ces mon ton son ma ta
    sa mes tes ses notre votre leur nos vos leurs je tu il elle on nous vous ils
    elles me te se lui y que qui quoi dont où ne pas plus moins très bien mal
    est sont était étaient fut furent être avoir a ont avait avaient fait font
    faire tout tous toute toutes""".split()
)

_FR_FUNCTION_WORDS = _FR_CORE_STOP | frozenset(
    """comme quand si aussi même autre autres chaque quelque quelques plusieurs
    aucun aucune rien personne toujours jamais encore déjà ici là alors puis
    après avant pendant depuis jusqu'à parce pourquoi comment combien quel quelle
    quels quelles celui celle ceux celles ceci cela ça peut peuvent pouvait
    doit doivent veut veulent savoir sait savent dire dit disent aller va vont
    venir vient viennent voir voit voient prendre prend prennent""".split()
)

_FR_DERIVED_SUFFIX_FAMILIES: tuple[tuple[str, ...], ...] = (
    ("ment", "ments"),
    ("tion", "tions"),
    ("sion", "sions"),
    ("ation", "ations"),
    ("ite", "ites"),
    ("ete", "etes"),
    ("isme", "ismes"),
    ("iste", "istes"),
    ("eur", "eurs", "eux", "euse", "euses", "teur", "teurs", "trice", "trices", "rice", "rices", "teuse", "teuses"),
    ("able", "ables"),
    ("ible", "ibles"),
    ("ance", "ances"),
    ("ence", "ences"),
    ("ique", "iques"),
    ("age", "ages"),
    ("ure", "ures"),
    ("ette", "ettes"),
)

FR_HMM_WORDS = _FR_FUNCTION_WORDS | frozenset(
    """
    art artiste artistes oeuvre œuvre oeuvres œuvres monde humain humains
    humanité vie temps année années an ans siècle siècles histoire culture
    langage langue langues mot mots texte textes idée idées esprit cerveau
    pensée connaissance question questions réponse réponses forme formes manière
    façon partie parties chose choses cas exemple exemples changement changements
    processus système systèmes modèle modèles données information technologie
    machine machines outil outils travail travaux développement croissance
    avenir futur passé présent réel réalité vérité sens signification valeur
    valeurs pouvoir force raison raisons effet effets cause causes résultat
    résultats problème problèmes solution solutions sujet thèmes point points
    lieu lieux endroit groupe groupes société social personne personnes gens
    nom noms nombre numéro nouveau nouvelle nouveaux nouvelles vieux vieille
    grand grande grands grandes petit petite meilleur pire premier dernier propre
    possible impossible important différente différent différents général commun
    simple complexe difficile facile clair sombre comprendre apprendre enseigner
    montrer parler écrire écrit lire lit penser pense croire croit créer crée
    produire générer changer suivre suit réussir permettre sembler semble rester
    reste devenir devient falloir faut seulement pourtant cependant toutefois
    peut-être parfois souvent bientôt maintenant désormais ainsi grâce afin
    """.split()
)

FR_ACCENTS = frozenset("àâäæçéèêëîïôœùûüÿÀÂÄÆÇÉÈÊËÎÏÔŒÙÛÜŸ«»")
FR_HMM_SUFFIXES = (
    "tion", "tions", "ment", "ments", "ique", "iques", "eur", "euse", "aient", "ité", "ités"
)
FR_WORD_PATTERN = r"[A-Za-zÀÂÄÆÇÉÈÊËÎÏÔŒÙÛÜŸàâäæçéèêëîïôœùûüÿ]+(?:['’][A-Za-zÀÂÄÆÇÉÈÊËÎÏÔŒÙÛÜŸàâäæçéèêëîïôœùûüÿ]+)*"

_FR_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "present tense only; simple subject-verb-object sentences; the "
            "connectors et, mais, parce que, aussi. No subjunctive, no compound tenses."
        ),
        "vocabulary": (
            "the highest-frequency nouns and verbs -- things, people, and everyday "
            "actions. Concrete words a beginner meets in their first weeks."
        ),
        "gloss_rate": "almost every {target} phrase",
    },
    "A2": {
        "grammar": (
            "present, passé composé and imparfait; the near future with aller + infinitive; "
            "obligation with devoir / il faut. No subjunctive."
        ),
        "vocabulary": (
            "common verbs and nouns, including frequent pronominal verbs such as "
            "se rendre compte de or s'installer. Useful everyday constructions rather than "
            "single rare words."
        ),
        "gloss_rate": "most {target} phrases",
    },
    "B1": {
        "grammar": (
            "most tenses including future and conditional; the present subjunctive "
            "after common triggers (il faut que, bien que, pour que); object pronouns "
            "(y, en, le/la/lui) in their natural positions."
        ),
        "vocabulary": (
            "verbal periphrases, conjunctive phrases and pronominal constructions -- "
            "the connectors and frames that hold an argument together."
        ),
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": (
            "the subjunctive used freely; passive and impersonal on / il constructions; "
            "relative clauses (dont, auquel, lequel); longer sentences with subordination."
        ),
        "vocabulary": (
            "abstract and academic vocabulary; hedged and impersonal constructions; "
            "idioms that are still transparent from their parts."
        ),
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": (
            "full range, including literary tenses (passé simple) and complex subordination; "
            "deliberate variation in sentence length and rhythm."
        ),
        "vocabulary": (
            "idiomatic and technical register -- set phrases, collocations and "
            "figurative language that a literal reading would get wrong."
        ),
        "gloss_rate": "rarely, and only for true idioms",
    },
}

_FR_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
        "{base} glosses in (*...*) right after phrases whose meaning is not obvious "
        '(e.g. **se rendre compte de** or **en train de**).'
    ),
    "sentence": (
        "  Alternate whole {target} sentences with untouched {base} sentences so every "
        "sentence stays cleanly in a single language."
    ),
}

FR_PROFILE = LanguageProfile(
    code="fr",
    name="French",
    native_name="Français",
    script="latin",
    direction="ltr",
    word_spaced=True,
    cased=True,
    proficiency_scale="CEFR",
    cefr_guidance=_FR_CEFR_GUIDANCE,
    weave_examples=_FR_WEAVE_EXAMPLES,
    word_pattern=FR_WORD_PATTERN,
    accent_chars=FR_ACCENTS,
    stopwords=_FR_FUNCTION_WORDS,
    function_words=_FR_FUNCTION_WORDS,
    derived_suffix_families=_FR_DERIVED_SUFFIX_FAMILIES,
    hmm_words=FR_HMM_WORDS,
    hmm_suffixes=FR_HMM_SUFFIXES,
    hmm_proclitics=_FR_PROCLITICS,
    sentence_punct=".!?…«»\"'“‘-–—(",
    abbreviations=("M", "Mme", "Mlle", "Dr", "Pr", "St", "Ste", "etc", "env", "ex", "cf"),
    tts_locales=("fr-FR", "fr-CA", "fr-BE", "fr-CH", "fr"),
    tts_rate=0.94,
    reading_aids=(
        ReadingAid(
            id="ipa",
            label="IPA",
            kind="phonetic",
            default_mode="off",
            applies_to="target",
            modes=("off", "on"),
            prompt_hint="French broad IPA in slashes; note silent final letters, nasal vowels, or liaison",
            card_field="ipa",
            card_label="IPA",
            card_placeholder="/.../",
        ),
    ),
    stemmer=None,
    stem_rules=_FR_STEM_RULES,
    lexicon_rules=LexiconMorphologyRules(
        plural_rules=(
            *DEFAULT_LATIN_PLURAL_RULES,
            PluralRule(suffix="aux", replacement="al"),
            PluralRule(suffix="aux", replacement="", strip_len=1),
            PluralRule(suffix="eux", replacement="", strip_len=1),
            PluralRule(suffix="oux", replacement="", strip_len=1),
        ),
        non_verb_single_char_tails="aeiou",
        non_verb_tail_pairs=DEFAULT_LATIN_NON_VERB_TAIL_PAIRS,
    ),
    explain_headings=("Sens", "Grammaire", "Attention"),
    byline_prefix="Par ",
    fallback_vocab_example="Cherchez **{term}** dans la leçon et lisez-le en contexte.",
    kokoro_default_voice="ff_siwis",
    kokoro_voice_prefixes=("ff_", "fm_"),
    tts_sample_sentence="Bonjour, ceci est un exemple de voix pour votre lecture bilingue.",
    detect_strong_words=frozenset({
        "les", "des", "dans", "pour", "avec", "sur", "pas", "plus", "par", "mais",
        "aux", "est", "sont", "être", "avoir", "fait", "cette", "ces", "tout",
        "tous", "toute", "toutes", "aussi", "nous", "vous", "ils", "elles", "leur",
        "leurs", "dont", "où", "très", "peut", "peuvent", "après", "avant", "sans",
        "sous", "chez", "donc", "encore", "même", "bien", "alors", "depuis",
        "pendant", "ainsi", "autre", "autres", "du", "au", "et", "c'est", "n'est",
        "d'un", "d'une", "qu'il", "qu'elle", "l'on", "quel", "quelle", "cet",
    }),
    detect_common_words=frozenset({
        "de", "la", "le", "en", "a", "à", "un", "une", "que", "qui", "se", "sa", "son",
        "ne", "ou", "on", "je", "tu", "il", "elle", "ce", "si", "comme", "entre",
    }),
    detect_elision_prefixes=frozenset({"l", "d", "c", "n", "s", "j", "m", "t", "qu", "jusqu", "lorsqu", "puisqu"}),
    detect_diacritic_weights={
        "œ": 2.5, "æ": 1.5, "ç": 0.7, "ê": 0.5, "î": 0.6, "ô": 0.4, "û": 0.7,
        "è": 0.6, "à": 0.35, "é": 0.4, "ù": 0.5, "ë": 0.5, "ï": 0.5,
    },
    ipa_transcriber=french_to_ipa,
    pronunciation_noter=french_pronunciation_note,
    starter_presets=(
        {
            "id": "fr-a1-boulangerie",
            "level": "A1",
            "title": "Le pain chaud du matin",
            "summary": "A simple morning visit to the corner bakery.",
            "text": (
                "Tous les matins, je descends la rue calme jusqu’à la boulangerie du quartier. "
                "La vitrine s’illumine tôt et une douce odeur de pain chaud flotte déjà sur le trottoir.\n\n"
                "Je prends une baguette croustillante et deux croissants encore tièdes. "
                "La boulangère sourit, parle du temps qu’il fait et souhaite une bonne journée à chaque client. "
                "En rentrant chez moi, la ville commence tout juste à s’éveiller."
            ),
        },
        {
            "id": "fr-a2-librairie",
            "level": "A2",
            "title": "La petite librairie près du canal",
            "summary": "Browsing a quiet neighborhood bookshop in the rain.",
            "text": (
                "Quand une averse d’automne surprend les promeneurs près du canal, beaucoup poussent la porte en bois de la petite librairie. "
                "À l’intérieur, des lampes jaunes éclairent des tables couvertes de romans, de carnets et d’essais.\n\n"
                "Le libraire laisse chacun feuilleter tranquillement sans jamais se presser. "
                "On entre souvent pour s’abriter dix minutes, et l’on ressort finalement avec un livre choisi sur un coup de cœur."
            ),
        },
        {
            "id": "fr-b1-marche",
            "level": "B1",
            "title": "Pourquoi la marche éclaire les idées",
            "summary": "An essay on how walking helps clear the mind.",
            "text": (
                "Depuis des siècles, écrivains et chercheurs remarquent qu’une promenade sans objectif précis débloque souvent un problème qui résistait devant un bureau. "
                "Le rythme régulier des pas libère l’attention de l’écran et laisse l’esprit relier des souvenirs dispersés.\n\n"
                "Même vingt minutes dans un parc suffisent à ralentir le fil des pensées. "
                "Loin des notifications constantes, les détails du paysage offrent une pause qui rend le retour au travail plus net et plus serein."
            ),
        },
    ),
)

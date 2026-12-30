"""Italian language profile (``it``)."""

from __future__ import annotations

from ..types import LanguageProfile, ReadingAid

IT_ACCENTS = frozenset("àèéìíîòóùúÀÈÉÌÍÎÒÓÙÚ")
IT_WORD_PATTERN = r"[A-Za-zÀÈÉÌÍÎÒÓÙÚàèéìíîòóùú]+(?:['’][A-Za-zÀÈÉÌÍÎÒÓÙÚàèéìíîòóùú]+)*"

_IT_PROCLITICS = (
    "quell'", "quest'", "dell'", "dall'", "nell'", "sull'", "all'", "un'",
    "gl'", "l'", "d'", "c'", "m'", "t'", "s'", "n'", "v'",
)

_IT_CLITICS = ("glielo", "gliela", "glieli", "gliele", "gliene", "melo", "telo", "selo", "celo", "velo", "mi", "ti", "si", "ci", "vi", "lo", "la", "li", "le", "ne")

_IT_IRREGULARS: dict[str, str] = {
    "essere": "ess", "sono": "ess", "sei": "ess", "siamo": "ess", "siete": "ess", "ero": "ess", "era": "ess", "erano": "ess", "stato": "ess", "stata": "ess", "stati": "ess", "state": "ess", "sara": "ess", "saranno": "ess",
    "avere": "av", "ho": "av", "hai": "av", "ha": "av", "abbiamo": "av", "avete": "av", "hanno": "av", "avevo": "av", "aveva": "av", "avevano": "av", "avuto": "av", "ebbi": "av", "ebbe": "av",
    "fare": "fac", "faccio": "fac", "fai": "fac", "fa": "fac", "facciamo": "fac", "fate": "fac", "fanno": "fac", "fatto": "fac", "fatta": "fac", "fatti": "fac", "fatte": "fac", "feci": "fac", "fece": "fac", "fecero": "fac",
    "andare": "and", "vado": "and", "vai": "and", "va": "and", "andiamo": "and", "vanno": "and", "andato": "and", "andata": "and",
    "dire": "dic", "dico": "dic", "dici": "dic", "dice": "dic", "diciamo": "dic", "dicono": "dic", "detto": "dic", "detta": "dic", "dissi": "dic", "disse": "dic",
    "venire": "ven", "vengo": "ven", "vieni": "ven", "viene": "ven", "veniamo": "ven", "vengono": "ven", "venuto": "ven", "venuta": "ven", "venne": "ven",
    "potere": "pot", "posso": "pot", "puoi": "pot", "puo": "pot", "possiamo": "pot", "possono": "pot", "potuto": "pot",
    "dovere": "dov", "devo": "dov", "devi": "dov", "deve": "dov", "dobbiamo": "dov", "devono": "dov", "dovuto": "dov",
    "volere": "vol", "voglio": "vol", "vuoi": "vol", "vuole": "vol", "vogliamo": "vol", "vogliono": "vol", "voluto": "vol", "volle": "vol",
    "sapere": "sap", "so": "sap", "sai": "sap", "sa": "sap", "sappiamo": "sap", "sanno": "sap", "saputo": "sap", "seppe": "sap",
    "vedere": "ved", "vedo": "ved", "vedi": "ved", "vede": "ved", "visto": "ved", "vista": "ved", "vidi": "ved", "vide": "ved",
    "prendere": "prend", "preso": "prend", "presa": "prend", "presi": "prend", "prese": "prend",
    "scrivere": "scriv", "scritto": "scriv", "scritta": "scriv", "scritti": "scriv", "scritte": "scriv", "scrisse": "scriv",
    "leggere": "legg", "letto": "legg", "letta": "legg", "lesse": "legg",
    "aprire": "apr", "aperto": "apr", "aperta": "apr", "aperti": "apr", "aperte": "apr",
    "morire": "mor", "morto": "mor", "morta": "mor", "muore": "mor", "muoiono": "mor",
    "dare": "dar", "do": "dar", "dai": "dar", "danno": "dar", "dato": "dar", "diede": "dar",
    "stare": "star", "sto": "star", "stai": "star", "sta": "star", "stanno": "star",
    "tenere": "ten", "tengo": "ten", "tieni": "ten", "tiene": "ten", "tengono": "ten", "tenne": "ten",
    "mettere": "mett", "messo": "mett", "messa": "mett", "mise": "mett",
    "chiedere": "chied", "chiesto": "chied", "chiesta": "chied", "chiese": "chied",
    "rispondere": "rispon", "risposto": "rispon", "risposta": "rispon", "rispose": "rispon",
}

_IT_SUFFIXES = (
    "erebbero", "irebbero", "arebbero", "eremmo", "iremmo", "aremmo",
    "ereste", "ireste", "areste", "eresti", "iresti", "aresti",
    "erebbe", "irebbe", "arebbe", "eranno", "iranno", "aranno",
    "evano", "ivano", "avano", "eremo", "iremo", "aremo",
    "erete", "irete", "arete", "arono", "erono", "irono",
    "ando", "endo", "iamo", "iate", "isco", "isci", "isce", "iscono",
    "ato", "ata", "ati", "ate", "uto", "uta", "uti", "ute", "ito", "ita", "iti", "ite",
    "ava", "avo", "avi", "eva", "evo", "evi", "iva", "ivo", "ivi",
    "era", "ero", "eri", "ira", "iro", "iri", "ano", "ono", "ino",
    "are", "ere", "ire", "ar", "er", "ir", "ai", "ei", "ii", "o", "a", "e", "i",
)

_IT_STEM_RULES = {
    "normalize": "fold",
    "strip_proclitics": list(_IT_PROCLITICS),
    "pre_suffixes": list(_IT_CLITICS),
    "pre_suffix_min_len": 7,
    "irregulars": dict(_IT_IRREGULARS),
    "suffixes": list(_IT_SUFFIXES),
    "post_suffix_replacements": [["ch", "c"], ["gh", "g"]],
    "min_stem": 3,
    "max_len": 6,
}


def italian_stem(word: str) -> str:
    """Italian inflectional stemmer backed by declarative ``_IT_STEM_RULES``."""
    return IT_PROFILE.stem(word)


_IT_CORE_STOP = frozenset(
    """il lo la i gli le un uno una di del dello della dei degli delle a al allo
    alla ai agli alle da dal dallo dalla dai dagli dalle in nel nello nella nei
    negli nelle con su sul sullo sulla sui sugli sulle per tra fra e ed o od ma
    perche perché che chi cui non si sì ne ci vi mi ti lo la li le gli se come
    dove quando quanto quale quali questo questa questi queste quello quella
    quelli quelle mio mia miei mie tuo tua tuoi tue suo sua suoi sue nostro nostra
    vostro vostra loro io tu lui lei noi voi essi esse""".split()
)

_IT_FUNCTION_WORDS = _IT_CORE_STOP | frozenset(
    """essere sono sei è siamo siete era erano stato stata stati state avere ho hai
    ha abbiamo avete hanno aveva avevano avuto fare faccio fa fanno fatto dire
    dice dicono detto andare va vanno potere può possono dovere deve devono volere
    vuole vogliono sapere sa sanno anche ancora già sempre mai ora adesso prima
    dopo poi qui qua lì là così molto poco più meno troppo tanto tutto tutta tutti
    tutte altro altra altri altre stesso stessa ogni qualche nessuno niente nulla
    qualcosa qualcuno bene male solo soltanto però tuttavia quindi dunque mentre
    finché benché sebbene senza verso contro sopra sotto dentro fuori vicino lontano""".split()
)

_IT_DERIVED_SUFFIX_FAMILIES: tuple[tuple[str, ...], ...] = (
    ("mente",),
    ("ita",),
    ("eta",),
    ("zione", "zioni"),
    ("sione", "sioni"),
    ("gione", "gioni"),
    ("mento", "menti"),
    ("oso", "osa", "osi", "ose"),
    ("ivo", "iva", "ivi", "ive"),
    ("abile", "abili"),
    ("ibile", "ibili"),
    ("anza", "anze"),
    ("enza", "enze"),
    ("ezza", "ezze"),
    ("ura", "ure", "uro", "uri"),
    ("ismo", "ismi"),
    ("ista", "isti", "iste"),
    ("issimo", "issima", "issimi", "issime"),
    ("ino", "ina", "ini", "ine"),
    ("etto", "etta", "etti", "ette"),
    ("tore", "tori", "trice", "trici"),
    ("ante", "anti"),
    ("ente", "enti"),
    ("eria", "erie"),
)

IT_HMM_WORDS = _IT_FUNCTION_WORDS | frozenset(
    """
    città citta strada casa case finestra porta tavolo sedia libro libri tempo
    anno anni giorno giorni notte settimana mese mattina sera primavera estate
    autunno inverno acqua caffè caffe pane mercato stazione treno ponte piazza
    giardino albero alberi lavoro scuola università universita lingua parola
    parole testo storia cultura arte musica mondo persona persone gente famiglia
    amico amici amico bambino bambini vita mente pensiero idea idee domanda
    risposta modo maniera parte cosa cose caso esempio cambiamento processo
    sistema modello dati informazione tecnologia macchina strumento sviluppo
    futuro passato presente realtà realta verità verita senso significato valore
    forza ragione effetto causa risultato problema soluzione tema punto luogo
    gruppo società societa nome numero nuovo nuova vecchio vecchia grande piccolo
    migliore peggiore primo ultimo proprio possibile impossibile importante
    diverso generale comune semplice complesso difficile facile chiaro scuro
    capire comprendere imparare insegnare mostrare parlare scrivere leggere
    pensare credere creare produrre cambiare seguire riuscire sembrare restare
    """.split()
)

IT_HMM_SUFFIXES = (
    "zione", "zioni", "mente", "issimo", "issima", "rebbero", "avano", "evano", "ivano", "ità", "età",
)

IT_HMM_PROCLITICS = (
    "l'", "d'", "un'", "dell'", "all'", "nell'", "sull'", "dall'", "quest'", "quell'", "c'", "gl'",
)

_IT_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": "present indicative, definite/indefinite articles, simple connectors (e, ma, perché, anche).",
        "vocabulary": "everyday concrete nouns, greetings, food, places, and core verbs (essere, avere, fare, andare).",
        "gloss_rate": "almost every {target} phrase",
    },
    "A2": {
        "grammar": "passato prossimo, imperfetto, articulated prepositions (nel, della, sul), reflexive verbs.",
        "vocabulary": "daily routines, travel, weather, opinions, and high-frequency idioms.",
        "gloss_rate": "most {target} phrases",
    },
    "B1": {
        "grammar": "future, conditional, direct/indirect object pronouns, present subjunctive after common triggers.",
        "vocabulary": "discourse connectors (tuttavia, quindi, mentre), abstract nouns, and phrasal expressions.",
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": "full subjunctive, passive si, relative clauses with cui/il quale, nuanced subordination.",
        "vocabulary": "editorial, cultural, and academic vocabulary; idiomatic collocations.",
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": "literary tenses including passato remoto, refined register shifts, compact participial clauses.",
        "vocabulary": "idiomatic, journalistic, and figurative language.",
        "gloss_rate": "rarely, and only for true idioms",
    },
}

_IT_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
        "{base} glosses in (*...*) right after phrases whose meaning is not obvious "
        "(e.g. **rendersi conto** or **tuttavia**)."
    ),
    "sentence": (
        "  Alternate whole {target} sentences with untouched {base} sentences so every "
        "sentence stays cleanly in a single language."
    ),
}

IT_PROFILE = LanguageProfile(
    code="it",
    name="Italian",
    native_name="Italiano",
    script="latin",
    direction="ltr",
    word_spaced=True,
    cased=True,
    proficiency_scale="CEFR",
    cefr_guidance=_IT_CEFR_GUIDANCE,
    weave_examples=_IT_WEAVE_EXAMPLES,
    word_pattern=IT_WORD_PATTERN,
    accent_chars=IT_ACCENTS,
    stopwords=_IT_FUNCTION_WORDS,
    function_words=_IT_FUNCTION_WORDS,
    derived_suffix_families=_IT_DERIVED_SUFFIX_FAMILIES,
    hmm_words=IT_HMM_WORDS,
    hmm_suffixes=IT_HMM_SUFFIXES,
    hmm_proclitics=IT_HMM_PROCLITICS,
    sentence_punct=".!?…\"'“‘«»-–—(",
    abbreviations=("Sig", "Sig.ra", "Dott", "Dott.ssa", "Prof", "Ing", "ecc", "es", "pag", "n"),
    tts_locales=("it-IT", "it-CH", "it"),
    tts_rate=0.95,
    reading_aids=(
        ReadingAid(
            id="ipa",
            label="IPA",
            kind="phonetic",
            default_mode="off",
            applies_to="target",
            modes=("off", "on"),
            prompt_hint="Italian broad IPA in slashes; mark stressed syllable, geminates, and gli/gn/sc",
            card_field="ipa",
            card_label="IPA",
            card_placeholder="/.../",
        ),
    ),
    stemmer=None,
    stem_rules=_IT_STEM_RULES,
    explain_headings=("Significato", "Grammatica", "Attenzione"),
    byline_prefix="Di ",
    fallback_vocab_example="Cerca **{term}** nella lezione e leggilo nel contesto.",
)

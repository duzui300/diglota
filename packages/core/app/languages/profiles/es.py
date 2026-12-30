"""Spanish language profile (``es``)."""

from __future__ import annotations

from ..morphology import (
    DEFAULT_LATIN_NON_VERB_TAIL_PAIRS,
    DEFAULT_LATIN_PLURAL_RULES,
    LexiconMorphologyRules,
    NounInflectionGuard,
    PluralRule,
    VerbInflectionGuard,
)
from ..phonetics.es import spanish_to_ipa
from ..phonetics.es_notes import spanish_pronunciation_note
from ..types import LanguageProfile, ReadingAid

_ES_CLITICS = ("se", "me", "te", "nos", "os", "lo", "la", "le", "los", "las", "les")

# High-frequency Spanish irregular forms -> canonical stem (matching folded infinitive stems).
_ES_IRREGULARS: dict[str, str] = {
    "tuvo": "ten", "tuve": "ten", "tuviste": "ten", "tuvieron": "ten", "tuvimos": "ten", "tengo": "ten", "tenga": "ten", "tendre": "ten", "tendra": "ten",
    "hizo": "hac", "hice": "hac", "hiciste": "hac", "hicieron": "hac", "hicimos": "hac", "hago": "hac", "haga": "hac", "hecho": "hac", "hecha": "hac", "hare": "hac", "hara": "hac",
    "dijo": "dec", "dije": "dec", "dijiste": "dec", "dijeron": "dec", "dijimos": "dec", "digo": "dec", "diga": "dec", "dicho": "dec", "dicha": "dec", "dice": "dec", "dicen": "dec", "dire": "dec", "dira": "dec",
    "estuvo": "est", "estuve": "est", "estuviste": "est", "estuvieron": "est", "estuvimos": "est", "estoy": "est",
    "puso": "pon", "puse": "pon", "pusiste": "pon", "pusieron": "pon", "pusimos": "pon", "pongo": "pon", "ponga": "pon", "puesto": "pon", "puesta": "pon", "pondre": "pon", "pondra": "pon",
    "pudo": "pod", "pude": "pod", "pudiste": "pod", "pudieron": "pod", "pudimos": "pod", "puedo": "pod", "puede": "pod", "pueden": "pod", "pueda": "pod", "podre": "pod", "podra": "pod",
    "querer": "quer", "quiso": "quer", "quise": "quer", "quisiste": "quer", "quisieron": "quer", "quisimos": "quer", "quiero": "quer", "quiere": "quer", "quieren": "quer", "quiera": "quer", "querre": "quer", "querra": "quer",
    "supo": "sab", "supe": "sab", "supiste": "sab", "supieron": "sab", "supimos": "sab", "sepa": "sab", "sabre": "sab", "sabra": "sab",
    "vino": "ven", "vine": "ven", "viniste": "ven", "vinieron": "ven", "vinimos": "ven", "vengo": "ven", "venga": "ven", "viene": "ven", "vienen": "ven", "vendre": "ven", "vendra": "ven",
    "trajo": "tra", "traje": "tra", "trajiste": "tra", "trajeron": "tra", "trajimos": "tra", "traigo": "tra", "traiga": "tra",
    "condujo": "conduc", "conduje": "conduc", "condujeron": "conduc",
    "produjo": "produc", "produje": "produc", "produjeron": "produc",
    "pide": "ped", "pido": "ped", "piden": "ped", "pidio": "ped", "pidieron": "ped",
    "sirve": "serv", "sirvo": "serv", "sirven": "serv", "sirvio": "serv", "sirvieron": "serv",
    "sigue": "seg", "sigo": "seg", "siguen": "seg", "siguio": "seg", "siguieron": "seg",
    "hubo": "hab", "haya": "hab", "hayan": "hab", "habra": "hab", "habre": "hab",
    "fue": "ser", "fui": "ser", "fuiste": "ser", "fueron": "ser", "fuimos": "ser", "era": "ser", "eran": "ser", "soy": "ser", "eres": "ser", "es": "ser", "somos": "ser", "son": "ser", "siendo": "ser", "sido": "ser", "sea": "ser", "sean": "ser",
    "voy": "ir", "vas": "ir", "va": "ir", "vamos": "ir", "van": "ir", "iba": "ir", "iban": "ir", "yendo": "ir",
    "dio": "dar", "di": "dar", "diste": "dar", "dieron": "dar", "dimos": "dar", "doy": "dar",
    "vio": "ver", "vi": "ver", "viste": "ver", "vieron": "ver", "vimos": "ver", "veo": "ver", "visto": "ver", "vista": "ver",
    "escrito": "escrib", "escrita": "escrib", "escritos": "escrib", "escritas": "escrib",
    "abierto": "abr", "abierta": "abr", "abiertos": "abr", "abiertas": "abr",
    "vuelto": "volv", "vuelta": "volv", "vueltos": "volv", "vueltas": "volv",
    "muerto": "mor", "muerta": "mor", "muertos": "mor", "muertas": "mor",
    "roto": "romp", "rota": "romp", "rotos": "romp", "rotas": "romp",
    "cubierto": "cubr", "cubierta": "cubr",
    "descubierto": "descub", "descubierta": "descub",
}

_ES_SUFFIXES = (
    "abamos", "iamos", "arian", "erian", "irian", "arias", "erias", "irias",
    "ieron", "ieran", "iesen", "aremos", "eremos", "iremos",
    "aria", "eria", "iria", "aron", "aran", "eran", "iran", "aban", "abas",
    "ando", "iendo", "aste", "iste", "amos", "emos", "imos", "ados", "adas", "idos", "idas",
    "aba", "ian", "ias", "ado", "ada", "ido", "ida", "are", "ere", "ire", "ara", "era", "ira",
    "ia", "ar", "er", "ir", "es", "os", "as", "an", "en", "o", "a", "e", "s",
)
_ES_MIN_STEM = 3


def spanish_stem(word: str) -> str:
    """Spanish stemmer backed by declarative ``_ES_STEM_RULES``."""
    return ES_PROFILE.stem(word)


_ES_STEM_RULES = {
    "normalize": "fold",
    "pre_suffixes": list(_ES_CLITICS),
    "pre_suffix_min_len": 7,
    "irregulars": dict(_ES_IRREGULARS),
    "replacements": [["ue", "o"], ["ie", "e"]],
    "suffixes": list(_ES_SUFFIXES),
    "post_suffix_replacements": [["qu", "c"], ["gu", "g"]],
    "min_stem": _ES_MIN_STEM,
    "max_len": 6,
}


_ES_CORE_STOP = frozenset(
    """de la el los las un una unos unas que y e o u en por para con sin sobre
    entre al del a se le les lo su sus mi tu es son era eran fue fueron ser
    estar está están ni no sí si te os nos me más mas menos muy ya""".split()
)

_ES_FUNCTION_WORDS = _ES_CORE_STOP | frozenset(
    """estaba han ha he hay había habia tan todo toda todos todas esta este esto
    estos estas ese esa eso esos esas como será sera puede pueden podía podia
    tener tiene tienen hace hacen hacer pero aunque sino también tambien siempre
    nunca ahora antes después despues luego aquí aqui allí alli así asi cada
    desde hasta cuando donde quien quienes cual porque pues solo sólo mismo misma
    otro otra otros otras nada algo alguien nadie bien mal sea sean fuera fuese
    siendo sido cuál aún aun todavía todavia casi tanto tanta tantos tantas""".split()
)

_ES_STOPWORDS = _ES_FUNCTION_WORDS | frozenset(
    """aquel aquella ello ellos ellas nosotras vosotros vosotras cuales algun
    alguna ningun ninguna tenía tenia debe deben eres somos sois estábamos
    estaban haber qué cómo dónde cuándo cuánto""".split()
)

_ES_DERIVED_SUFFIX_FAMILIES: tuple[tuple[str, ...], ...] = (
    ("mente",),
    ("idad", "idades"),
    ("edad", "edades"),
    ("dad", "dades"),
    ("cion", "ciones"),
    ("sion", "siones"),
    ("zon", "zones"),
    ("miento", "mientos"),
    ("oso", "osa", "osos", "osas"),
    ("ivo", "iva", "ivos", "ivas"),
    ("able", "ables"),
    ("ible", "ibles"),
    ("ancia", "ancias"),
    ("encia", "encias"),
    ("eza", "ezas"),
    ("ura", "uras", "uro", "uros"),
    ("ismo", "ismos"),
    ("ista", "istas"),
    ("isimo", "isima", "isimos", "isimas"),
    ("ito", "ita", "itos", "itas"),
    ("illo", "illa", "illos", "illas"),
    ("ador", "adora", "adores", "adoras"),
    ("edor", "edora", "edores", "edoras"),
    ("ante", "antes"),
    ("ente", "entes"),
    ("eria", "erias"),
)

ES_HMM_WORDS = frozenset(
    """
    de la el los las un una unos unas que y e o u en por para con sin sobre entre
    hasta desde segun según durante mediante se le les lo su sus mi tu es son era
    eran fue fueron ser estar está están estaba estaban estan han ha he hay había
    habia puede pueden podía podia tiene tienen tenía tenia hacer hace hacen más
    mas menos muy también tambien pero sino aunque porque pues como cuando donde
    quien quienes cual cuales este esta esto estos estas ese esa eso esos esas
    aquel aquella al del ni ya aún aun todavía todavia siempre nunca ahora antes
    después despues luego aquí aqui allí alli así asi tan tanto todo toda todos
    todas otro otra otros otras mismo misma cada algún algun alguna ningún ninguna
    nada nadie algo alguien tal tales pues sea sean fuera fuese siendo sido esta
    éste ésta aquello cuyo cuya cuyos cuyas ambos ambas cualquiera quienes quiera
    debía debia podría podria debería deberia había habia siendo hemos habéis
    nuestros nuestras nuestro nuestra vuestro vuestra vuestros vuestras yo ella
    ello ellos ellas nosotros nosotras vosotros vosotras usted ustedes conmigo contigo
    te os nos me les consiste resultan resulta existen existe hace hacía hacia
    arte artista artistas obra obras mundo humano humanos humanidad vida tiempo
    años año siglo siglos historia cultura lenguaje lengua lenguas idioma palabra
    palabras texto textos ideas idea mente cerebro pensamiento conocimiento
    pregunta respuestas forma formas manera modos modo parte partes cosa cosas
    caso casos ejemplo ejemplos cambio cambios proceso procesos sistema sistemas
    modelo modelos datos información tecnologia tecnología maquina máquina
    máquinas herramientas herramienta trabajo trabajos desarrollo crecimiento
    futuro pasado presente real realidad verdad sentido significado valor valores
    poder fuerza razón razon razones efecto efectos causa causas resultado
    resultados problema problemas solución solucion pregunta tema temas punto
    puntos lugar lugares grupo grupos sociedad social persona personas gente
    nombre nombres número numero parte nuevo nueva viejos viejo grandes grande
    mejor peor mayor menor primero primer último ultimo mismo propio propia
    posible imposible importante diferentes diferente distintos distinto general
    común comun simple complejo difícil dificil fácil facil claro oscuro
    entender comprender aprender aprender enseñar mostrar decir dice dicen habla
    hablar escribir escribe lee leer pensar piensa creer cree crear crea crear
    producir generar cambiar cambiar seguir sigue lograr conseguir permitir
    parecer parece queda quedan tener tiene deben debe puede debemos podemos
    quieren quiere hacer hacen ver vemos da dan van vamos solo sólo además ademas
    incluso entonces mientras tanto sin embargo aunque quizá quiza tal vez
    """.split()
)

ES_ACCENTS = frozenset("áéíóúüñ¿¡ÁÉÍÓÚÜÑ")
ES_HMM_SUFFIXES = ("ción", "ciones", "dad", "dades", "mente", "ísimo", "ísima", "aban", "iesen")
ES_WORD_PATTERN = r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+"

_ES_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "present tense only; simple subject-verb-object sentences; the "
            "connectors y, pero, porque, también. No subjunctive, no compound tenses."
        ),
        "vocabulary": (
            "the highest-frequency nouns and verbs -- things, people, and everyday "
            "actions. Concrete words a beginner meets in their first weeks."
        ),
        "gloss_rate": "almost every {target} phrase",
    },
    "A2": {
        "grammar": (
            "present, preterite and imperfect; the near future with ir a + infinitive; "
            "obligation with tener que. No subjunctive."
        ),
        "vocabulary": (
            "common verbs and nouns, including frequent reflexive verbs such as "
            "quedarse or darse cuenta de. Useful everyday constructions rather than "
            "single rare words."
        ),
        "gloss_rate": "most {target} phrases",
    },
    "B1": {
        "grammar": (
            "most tenses including future and conditional; the present subjunctive "
            "after common triggers (esperar que, aunque, para que); object pronouns "
            "in their natural positions."
        ),
        "vocabulary": (
            "periphrastic verbs, conjunctive phrases and reflexive constructions -- "
            "the connectors and frames that hold an argument together."
        ),
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": (
            "the subjunctive used freely; passive and impersonal se; relative clauses; "
            "longer sentences with subordinate clauses."
        ),
        "vocabulary": (
            "abstract and academic vocabulary; hedged and impersonal constructions; "
            "idioms that are still transparent from their parts."
        ),
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": (
            "full range, including literary tenses and complex subordination; "
            "deliberate variation in sentence length and rhythm."
        ),
        "vocabulary": (
            "idiomatic and technical register -- set phrases, collocations and "
            "figurative language that a literal reading would get wrong."
        ),
        "gloss_rate": "rarely, and only for true idioms",
    },
}

_ES_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
        "{base} glosses in (*...*) right after phrases whose meaning is not obvious "
        '(e.g. **darse cuenta de** or **sin embargo**).'
    ),
    "sentence": (
        "  Alternate whole {target} sentences with untouched {base} sentences so every "
        "sentence stays cleanly in a single language."
    ),
}

ES_PROFILE = LanguageProfile(
    code="es",
    name="Spanish",
    native_name="Español",
    script="latin",
    word_spaced=True,
    cased=True,
    proficiency_scale="CEFR",
    cefr_guidance=_ES_CEFR_GUIDANCE,
    weave_examples=_ES_WEAVE_EXAMPLES,
    word_pattern=ES_WORD_PATTERN,
    accent_chars=ES_ACCENTS,
    stopwords=_ES_STOPWORDS,
    function_words=_ES_FUNCTION_WORDS,
    derived_suffix_families=_ES_DERIVED_SUFFIX_FAMILIES,
    hmm_words=ES_HMM_WORDS,
    hmm_suffixes=ES_HMM_SUFFIXES,
    sentence_punct=".!?…¿¡\"'“‘-–—(",
    abbreviations=("Sr", "Sra", "Dr", "Dra", "EE", "UU", "etc", "p. ej", "aprox", "núm"),
    tts_locales=("es-ES", "es-MX", "es-US", "es-AR", "es-CO", "es"),
    tts_rate=0.92,
    reading_aids=(
        ReadingAid(
            id="ipa",
            label="IPA",
            kind="phonetic",
            default_mode="off",
            applies_to="target",
            modes=("off", "on"),
            prompt_hint="Spanish broad IPA in slashes; note stressed syllable, silent h, or ll/ñ/rr",
            card_field="ipa",
            card_label="IPA",
            card_placeholder="/.../",
        ),
    ),
    stemmer=None,
    stem_rules=_ES_STEM_RULES,
    lexicon_rules=LexiconMorphologyRules(
        plural_rules=(*DEFAULT_LATIN_PLURAL_RULES, PluralRule(suffix="ces", replacement="z")),
        non_verb_single_char_tails="aeiou",
        non_verb_tail_pairs=DEFAULT_LATIN_NON_VERB_TAIL_PAIRS,
        noun_guard=NounInflectionGuard(
            vowel_chars="aeiou",
            vowel_end_tails=("s",),
            consonant_end_tails=("es",),
            feminine_tails=("a", "as"),
            feminine_head_suffixes=("or", "on", "ol", "an", "es"),
            feminine_min_head_len=4,
        ),
        verb_guard=VerbInflectionGuard(
            infinitive_suffixes=("er", "ir"),
            disallowed_form_suffix="a",
            max_head_len=5,
        ),
    ),
    explain_headings=("Significado", "Gramática", "Cuidado"),
    byline_prefix="Por ",
    fallback_vocab_example="Busca **{term}** en la lección y léelo en contexto.",
    kokoro_default_voice="ef_dora",
    kokoro_voice_prefixes=("ef_", "em_"),
    tts_sample_sentence="Hola, esta es una prueba de voz para tu lectura bilingüe.",
    detect_strong_words=frozenset({
        "los", "las", "del", "por", "pero", "más", "sus", "está", "están",
        "también", "sobre", "cuando", "donde", "desde", "hasta", "hacia", "según",
        "sin", "muy", "puede", "pueden", "tiene", "tienen", "fueron", "sido",
        "hacer", "aunque", "mientras", "después", "años", "estos", "estas",
        "unos", "unas", "hay", "era", "al", "el", "y", "ese", "esa", "esos",
        "esas", "otros", "otras", "otro", "otra", "todos", "todas", "todo", "toda",
        "cual", "quien", "quienes", "nuestro", "nuestra", "sino", "además",
    }),
    detect_common_words=frozenset({
        "de", "la", "en", "a", "que", "un", "una", "con", "para", "como", "se", "su",
        "es", "no", "o", "lo", "le", "me", "te", "si", "entre", "antes", "porque",
        "este", "esta", "uno", "son", "ser",
    }),
    detect_diacritic_weights={"ñ": 2.5, "¿": 2.5, "¡": 2.5, "á": 0.3, "é": 0.3, "í": 0.3, "ó": 0.3, "ú": 0.3},
    ipa_transcriber=spanish_to_ipa,
    pronunciation_noter=spanish_pronunciation_note,
    starter_presets=(
        {
            "id": "es-a1-cafe",
            "level": "A1",
            "title": "Un café tranquilo por la mañana",
            "summary": "A short everyday morning café scene.",
            "text": (
                "Cada mañana camino hasta el pequeño café de la esquina antes de empezar el día. "
                "La panadera abre la puerta a las siete y el olor del pan recién horneado llena toda la calle.\n\n"
                "Me siento cerca de la ventana con una taza de café con leche y un cuaderno. "
                "Observo a los vecinos que saludan con calma mientras compran fruta fresca en el mercado. "
                "Es un momento sencillo, pero me ayuda a pensar con claridad."
            ),
        },
        {
            "id": "es-a2-tren",
            "level": "A2",
            "title": "El último tren bajo la lluvia",
            "summary": "An evening commute home through a rainy city.",
            "text": (
                "Cuando empezó a llover sobre la estación, el andén se llenó de paraguas oscuros y pasos apresurados. "
                "Subí al último tren de la tarde y encontré un asiento libre junto a la ventanilla empañada.\n\n"
                "Mientras el tren salía del centro, las luces de las tiendas se reflejaban en el agua como líneas doradas. "
                "Una mujer frente a mí leía una novela antigua con mucha atención, y el sonido constante de las vías convirtió el viaje en un descanso inesperado."
            ),
        },
        {
            "id": "es-b1-mercado",
            "level": "B1",
            "title": "Por qué los mercados de barrio siguen vivos",
            "summary": "A short essay on neighborhood markets and daily habits.",
            "text": (
                "Aunque hoy resulta muy fácil pedir casi cualquier producto desde el teléfono, los mercados de barrio mantienen una vitalidad difícil de sustituir. "
                "No se trata solo de comprar ingredientes de temporada, sino de conservar una red cotidiana de conversaciones breves y recomendaciones honestas.\n\n"
                "Quienes trabajan detrás del mostrador recuerdan qué variedad de manzana prefiere cada familia y avisan cuando llega una cosecha especialmente buena. "
                "Esa confianza acumulada transforma una compra rutinaria en parte de la vida comunitaria."
            ),
        },
    ),
)

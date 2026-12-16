"""Spanish language profile (``es``)."""

from __future__ import annotations

import re

from ..types import LanguageProfile, default_content_word, fold_text

_ES_REFLEXIVE = re.compile(r"(?:se|me|te|nos|os|lo|la|le|los|las|les)$")
_ES_ENDING = re.compile(r"(?:ando|iendo|ado|ido|ar|er|ir|es|os|as|o|a|e|s)$")
_ES_MIN_STEM = 3


def spanish_stem(word: str) -> str:
    """Crude Spanish stemmer matching inflections, clitics, and o->ue / e->ie stems."""
    text = fold_text(default_content_word(word))
    if len(text) > 6:
        text = _ES_REFLEXIVE.sub("", text)
    text = text.replace("ue", "o").replace("ie", "e")
    trimmed = _ES_ENDING.sub("", text)
    return (trimmed if len(trimmed) >= _ES_MIN_STEM else text)[:6]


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

_ES_DERIVED_SUFFIXES = (
    "mente",
    "idad", "edad", "dad",
    "cion", "sion", "zon",
    "miento", "mientos",
    "oso", "osa", "osos", "osas",
    "ivo", "iva", "ivos", "ivas",
    "able", "ables", "ible", "ibles",
    "ancia", "encia",
    "eza", "ura",
    "ismo", "ista",
    "isimo", "isima",
    "ito", "ita", "illo", "illa",
    "ador", "adora", "edor", "ente", "ante",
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
    nuestros nuestras vuestro vuestra ellos ellas nosotros vosotros usted ustedes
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

ES_PROFILE = LanguageProfile(
    code="es",
    name="Spanish",
    native_name="Español",
    script="latin",
    word_spaced=True,
    cased=True,
    proficiency_scale="CEFR",
    word_pattern=ES_WORD_PATTERN,
    accent_chars=ES_ACCENTS,
    stopwords=_ES_STOPWORDS,
    function_words=_ES_FUNCTION_WORDS,
    derived_suffixes=_ES_DERIVED_SUFFIXES,
    hmm_words=ES_HMM_WORDS,
    hmm_suffixes=ES_HMM_SUFFIXES,
    sentence_punct=".!?…¿¡\"'“‘-–—(",
    abbreviations=("Sr", "Sra", "Dr", "Dra", "EE", "UU", "etc", "p. ej", "aprox", "núm"),
    tts_locales=("es-ES", "es-MX", "es-US", "es-AR", "es-CO", "es"),
    tts_rate=0.92,
    stemmer=spanish_stem,
)

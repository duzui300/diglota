"""Deterministic broad phonemic IPA transcription for Standard German."""

from __future__ import annotations

import re

from ._g2p_common import make_ipa_transcriber, match_prefix_table, transcribe_phrase

DE_WORD_RE = re.compile(r"[A-Za-zÄÖÜäöüßéÉ]+(?:-[A-Za-zÄÖÜäöüßéÉ]+)*")
DE_NON_LATIN_RE = re.compile(r"[^\x00-\x7fÄÖÜäöüßéÉ„“”‘’—–…·]")
DE_VOWELS = frozenset("aeiouyäöüé")
_DE_WORD_RE = DE_WORD_RE
_DE_NON_LATIN_RE = DE_NON_LATIN_RE
_DE_VOWELS = DE_VOWELS
_DE_BACK_VOWELS = frozenset("aou")

_DE_UNSTRESSED_MONOSYLLABLES = frozenset({
    "der", "die", "das", "den", "dem", "des", "ein", "und", "in", "im", "an", "am",
    "zu", "zum", "zur", "von", "vom", "mit", "bei", "aus", "für", "auf", "um",
    "ich", "du", "er", "sie", "es", "wir", "ihr", "man", "sich", "als", "ob",
    "so", "da", "wo", "wie", "was", "wer", "bis", "vor", "nach", "noch", "nur",
})

DE_INSEPARABLE_PREFIXES = ("emp", "ent", "ver", "zer", "miss", "be", "ge", "er")
DE_INSEPARABLE_PREFIX_IPA: dict[str, str] = {
    "be": "bə", "ge": "ɡə", "er": "ɛɐ", "ver": "fɛɐ",
    "zer": "tsɛɐ", "ent": "ɛnt", "emp": "ɛmp", "miss": "mɪs",
}
_DE_INSEPARABLE_PREFIXES = DE_INSEPARABLE_PREFIXES
_DE_INSEPARABLE_PREFIX_IPA = DE_INSEPARABLE_PREFIX_IPA
_DE_IEREN_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("ierung", "iːʁʊŋ"),
    ("ierten", "iːɐtən"),
    ("ieren", "iːʁən"),
    ("ierte", "iːɐtə"),
    ("ierst", "iːɐst"),
    ("iere", "iːʁə"),
    ("iert", "iːɐt"),
)
_DE_IPA_VOWEL_CHARS = frozenset("aeiouyɛɔɪʊʏøœəɐ")
_DE_NON_PREFIX_STARTS = (
    "bei", "beu", "gei", "geu",
    "berg", "bess", "bett", "gegen", "generat", "gestern", "geld", "gelb", "gern", "erde",
)
_DE_NON_PREFIX_EXACT = frozenset({"erste", "ersten", "erster", "erstes", "erstens", "erstmal"})
_DE_VALID_CONSONANT_ONSETS = frozenset({
    "bl", "br", "ch", "cl", "cr", "dr", "fl", "fr", "gl", "gn", "gr",
    "kl", "kn", "kr", "pf", "ph", "pl", "pr", "ps", "sc", "sk", "sl",
    "sm", "sn", "sp", "st", "sw", "sz", "th", "tr", "tw", "wr", "zw",
})
_DE_SCHEN_DIMINUTIVES = (
    "häuschen", "häuschens", "mäuschen", "mäuschens", "gläschen", "gläschens",
    "röschen", "röschens", "döschen", "döschens", "näschen", "näschens",
    "bläschen", "bläschens", "gräschen", "gräschens", "päuschen", "päuschens",
    "höschen", "höschens", "lieschen", "lieschens",
)
_DE_CHS_PREFIXES = ("wachs", "wechs", "sechs", "fuchs")

_DE_EXCEPTIONS: dict[str, str] = {
    "café": "kaˈfeː", "cafe": "kaˈfeː", "restaurant": "ʁɛstoˈʁɑ̃ː",
    "hotel": "hoˈtɛl", "büro": "byˈʁoː", "büros": "byˈʁoːs",
    "projekt": "pʁoˈjɛkt", "projekte": "pʁoˈjɛktə", "projekten": "pʁoˈjɛktən",
    "energie": "enɛʁˈɡiː", "energien": "enɛʁˈɡiːən", "solar": "zoˈlaːɐ",
    "musik": "muˈziːk", "politik": "poliˈtiːk", "physik": "fyˈziːk",
    "chemie": "çeˈmiː", "china": "ˈçiːna", "chinesisch": "çiˈneːzɪʃ",
    "charakter": "kaˈʁaktɐ", "chor": "koːɐ", "chaos": "ˈkaːɔs",
    "christ": "kʁɪst", "chronik": "ˈkʁoːnɪk", "orchester": "ɔʁˈkɛstɐ",
    "psychologie": "psyçoloˈɡiː", "theater": "teˈaːtɐ", "museum": "muˈzeːʊm",
    "universität": "univɛʁziˈtɛːt", "bibliothek": "biblioˈteːk",
    "detail": "deˈtaɪ", "details": "deˈtaɪs", "garage": "ɡaˈʁaːʒə",
    "orange": "oˈʁɑ̃ːʒə", "balkon": "balˈkɔŋ", "computer": "kɔmˈpjuːtɐ",
    "internet": "ˈɪntɐnɛt", "online": "ˈɔnlaɪn", "service": "ˈsøːɐvɪs",
    "ticket": "ˈtɪkət", "tickets": "ˈtɪkəts", "team": "tiːm",
    "design": "diˈzaɪn", "hobby": "ˈhɔbi", "party": "ˈpaːɐti",
    "handy": "ˈhɛndi", "job": "dʒɔp", "baby": "ˈbeːbi", "city": "ˈsɪti",
    "taxi": "ˈtaksi", "bus": "bʊs", "auto": "ˈaʊto", "euro": "ˈɔʏʁo",
    "cent": "sɛnt", "kaffee": "ˈkafe", "tee": "teː", "idee": "iˈdeː",
    "ideen": "iˈdeːən", "see": "zeː", "schnee": "ʃneː",
    "familie": "faˈmiːliə", "familien": "faˈmiːliən",
    "linse": "ˈlɪnzə", "linie": "ˈliːniə", "linien": "ˈliːniən",
    "station": "ʃtaˈtsjoːn", "nation": "naˈtsjoːn", "situation": "zituaˈtsjoːn",
    "information": "ɪnfɔʁmaˈtsjoːn", "tradition": "tʁadiˈtsjoːn",
    "generation": "ɡenəʁaˈtsjoːn", "generationen": "ɡenəʁaˈtsjoːnən",
    "konzentration": "kɔntsɛntʁaˈtsjoːn",
    "funktion": "fʊŋkˈtsjoːn", "diskussion": "dɪskʊˈsjoːn",
    "version": "vɛʁˈzjoːn", "vision": "viˈzjoːn",
    "vater": "ˈfaːtɐ", "väter": "ˈfɛːtɐ", "vogel": "ˈfoːɡəl", "vögel": "ˈføːɡəl",
    "volk": "fɔlk", "voll": "fɔl", "viel": "fiːl", "viele": "ˈfiːlə",
    "vielen": "ˈfiːlən", "vier": "fiːɐ", "vierte": "ˈfiːɐtə",
    "vase": "ˈvaːzə", "villa": "ˈvɪla", "virus": "ˈviːʁʊs", "video": "ˈviːdeo",
    "visum": "ˈviːzʊm", "klavier": "klaˈviːɐ", "motiv": "moˈtiːf",
    "aktiv": "akˈtiːf", "passiv": "ˈpasiːf", "positiv": "ˈpoːzitiːf",
    "negativ": "ˈneːɡatiːf", "relativ": "ˈʁeːlatiːf", "privat": "pʁiˈvaːt",
    "november": "noˈvɛmbɐ", "provinz": "pʁoˈvɪnts", "nerv": "nɛʁf",
    "nerven": "ˈnɛʁfən", "kurve": "ˈkʊʁvə", "pulver": "ˈpʊlfɐ",
    "zwar": "tsvaːɐ", "zwanzig": "ˈtsvantsɪç", "zwei": "tsvaɪ",
    "drei": "dʁaɪ", "fünf": "fʏnf", "sechs": "zɛks", "sieben": "ˈziːbən",
    "acht": "axt", "neun": "nɔʏn", "zehn": "tseːn", "elf": "ɛlf", "zwölf": "tsvœlf",
    "ja": "jaː", "nein": "naɪn", "doch": "dɔx", "noch": "nɔx", "nach": "naːx",
    "hoch": "hoːx", "buch": "buːx", "bücher": "ˈbyːçɐ", "tuch": "tuːx",
    "sprache": "ˈʃpʁaːxə", "sprachen": "ˈʃpʁaːxən",
    "stadt": "ʃtat", "städte": "ˈʃtɛtə", "tag": "taːk", "tage": "ˈtaːɡə",
    "weg": "veːk", "wege": "ˈveːɡə", "zug": "tsuːk", "züge": "ˈtsyːɡə",
    "gut": "ɡuːt", "gute": "ˈɡuːtə", "guten": "ˈɡuːtən",
    "groß": "ɡʁoːs", "große": "ˈɡʁoːsə", "großen": "ˈɡʁoːsən",
    "straße": "ˈʃtʁaːsə", "straßen": "ˈʃtʁaːsən",
    "fuß": "fuːs", "füße": "ˈfyːsə", "gruß": "ɡʁuːs", "grüße": "ˈɡʁyːsə",
    "süß": "zyːs", "heiß": "haɪs", "weiß": "vaɪs",
    "freund": "fʁɔʏnt", "freunde": "ˈfʁɔʏndə", "freundlich": "ˈfʁɔʏntlɪç",
    "haus": "haʊs", "häuser": "ˈhɔʏzɐ", "bäckerei": "bɛkəˈʁaɪ",
    "bücherei": "byːçəˈʁaɪ", "polizei": "poliˈtsaɪ", "partei": "paʁˈtaɪ",
    "arbeit": "ˈaʁbaɪt", "arbeiten": "ˈaʁbaɪtən",
    "zeit": "tsaɪt", "zeiten": "ˈtsaɪtən", "heute": "ˈhɔʏtə",
    "leute": "ˈlɔʏtə", "deutsch": "dɔʏtʃ", "deutschland": "ˈdɔʏtʃlant",
    "mensch": "mɛnʃ", "menschen": "ˈmɛnʃən", "nicht": "nɪçt", "nichts": "nɪçts",
    "ich": "ɪç", "mich": "mɪç", "dich": "dɪç", "sich": "zɪç",
    "auch": "aʊx", "bauch": "baʊx", "rauch": "ʁaʊx", "brauchen": "ˈbʁaʊxən",
    "können": "ˈkœnən", "müssen": "ˈmʏsən", "dürfen": "ˈdʏʁfən", "mögen": "ˈmøːɡən",
    "haben": "ˈhaːbən", "sein": "zaɪn", "werden": "ˈveːɐdən", "geben": "ˈɡeːbən",
    "nehmen": "ˈneːmən", "sehen": "ˈzeːən", "gehen": "ˈɡeːən", "stehen": "ˈʃteːən",
    "wissen": "ˈvɪsən", "wohnen": "ˈvoːnən", "leben": "ˈleːbən", "lesen": "ˈleːzən",
    "fahren": "ˈfaːʁən", "tragen": "ˈtʁaːɡən", "fragen": "ˈfʁaːɡən", "sagen": "ˈzaːɡən",
    "hören": "ˈhøːʁən", "sparen": "ˈʃpaːʁən", "teilen": "ˈtaɪlən",
    "zahlen": "ˈtsaːlən", "holen": "ˈhoːlən", "planen": "ˈplaːnən",
    "bequem": "bəˈkveːm", "beispiel": "ˈbaɪʃpiːl", "beispiele": "ˈbaɪʃpiːlə",
    "beispielen": "ˈbaɪʃpiːlən",
}

_DE_V_VOICED_PREFIXES = (
    "vas", "vil", "vir", "vid", "vis", "vit", "vok", "volum", "vulk", "vent", "vers", "vert",
    "vari", "valu", "vega", "vege", "velo", "vene", "verb", "veto", "vibr", "vik", "vin", "viol",
    "virt", "visi", "vita", "viva", "voka",
)

_DE_CHS_WORDS = frozenset({
    "wachsen", "wächst", "wuchs", "gewachsen", "sechs", "sechste", "sechzehn", "sechzig",
    "fuchs", "füchse", "wechsel", "wechseln", "lachs", "ochse", "ochsen", "achse", "achsen",
    "büchse", "dachs", "flachs", "wachs", "eidechse", "sachsen", "drechsler",
})

_DE_LONG_VOWEL = {
    "a": "aː", "e": "eː", "i": "iː", "o": "oː", "u": "uː",
    "ä": "ɛː", "ö": "øː", "ü": "yː", "y": "yː", "é": "eː",
}
_DE_SHORT_VOWEL = {
    "a": "a", "e": "ɛ", "i": "ɪ", "o": "ɔ", "u": "ʊ",
    "ä": "ɛ", "ö": "œ", "ü": "ʏ", "y": "ʏ", "é": "e",
}
_DE_DEVOICE = {"b": "p", "d": "t", "ɡ": "k", "v": "f", "z": "s"}
_DE_DIPHTHONGS: tuple[tuple[str, str], ...] = (
    ("äu", "ɔʏ"), ("eu", "ɔʏ"), ("ei", "aɪ"), ("ai", "aɪ"),
    ("ey", "aɪ"), ("ay", "aɪ"), ("au", "aʊ"),
    ("ie", "iː"), ("aa", "aː"), ("ee", "eː"), ("oo", "oː"),
)
_DE_FINAL_SUFFIXES: dict[str, str] = {
    "ig": "ɪç", "er": "ɐ", "ern": "ɐn", "ers": "ɐs", "ert": "ɐt",
    "en": "ən", "el": "əl", "em": "əm", "es": "əs",
}
_DE_STATIC_MULTI: tuple[tuple[str, str], ...] = (
    ("tsch", "tʃ"), ("sch", "ʃ"),
    ("ck", "k"), ("tz", "ts"), ("pf", "pf"), ("qu", "kv"),
    ("ph", "f"), ("th", "t"), ("dt", "t"), ("ng", "ŋ"), ("nk", "ŋk"),
)
_DE_INITIAL_S_CLUSTERS: tuple[tuple[str, str], ...] = (("sp", "ʃp"), ("st", "ʃt"))
_DE_SIMPLE_CHAR_MAP: dict[str, str] = {
    "ß": "s", "j": "j", "w": "v", "z": "ts", "x": "ks", "g": "ɡ",
}


def _is_de_open_liquid_onset(word: str, i: int, c1: str, c2: str) -> bool:
    return c2 in ("r", "l") and i + 3 < len(word) and word[i + 3] in DE_VOWELS and c1 in "bdfgkpt"


def _is_de_long_vowel(word: str, i: int) -> bool:
    """Heuristic for German tense/long vowel in open syllable vs lax/short in closed."""
    n = len(word)
    if i + 1 >= n or word[i + 1] in DE_VOWELS or word[i + 1] == "ß":
        return True
    if i + 2 >= n:
        return False
    c1, c2 = word[i + 1], word[i + 2]
    # Unstressed -ig- suffix before vowel (e.g. einige, weniger, Genehmigungen) uses short /ɪ/
    if word[i] == "i" and c1 == "g" and any(c in DE_VOWELS for c in word[:i]):
        return False
    return c1 != "x" if c2 in DE_VOWELS else _is_de_open_liquid_onset(word, i, c1, c2)


def _match_de_final_suffix(word: str, i: int, rem: str, has_vowel: bool) -> tuple[str, int] | None:
    if not has_vowel:
        return None
    ipa = _DE_FINAL_SUFFIXES.get(rem)
    if ipa is not None:
        return ipa, len(rem)
    if rem == "e" and i > 0:
        return "ə", 1
    return None


def _match_de_ch(word: str, i: int, rem: str, prev: str) -> tuple[str, int] | None:
    """Match German ``chs`` (lexicalized /ks/) and contextual ``ch`` (/x/ vs /ç/)."""
    if rem.startswith("chs") and (word in _DE_CHS_WORDS or word.startswith(_DE_CHS_PREFIXES)):
        return "ks", 3
    if rem.startswith("ch"):
        if (i >= 2 and word[i - 2 : i] == "au") or prev in _DE_BACK_VOWELS:
            return "x", 2
        return "ç", 2
    return None


def _match_de_context_multi(word: str, i: int, rem: str) -> tuple[str, int] | None:
    """Match position-sensitive ``sp``/``st`` clusters and ``-tion``."""
    if i == 0:
        cluster = match_prefix_table(rem, _DE_INITIAL_S_CLUSTERS)
        if cluster is not None:
            return cluster
    if rem.startswith("tion") and i > 0:
        return "tsjoːn", 4
    return None


def _match_de_dehnungs_h(word: str, i: int) -> tuple[str, int] | None:
    """Match Dehnungs-h: vowel + ``h`` not followed by a vowel."""
    n = len(word)
    if word[i] in DE_VOWELS and i + 1 < n and word[i + 1] == "h":
        after_h = word[i + 2] if i + 2 < n else ""
        if after_h not in DE_VOWELS:
            return _DE_LONG_VOWEL[word[i]], 2
    return None


def _match_de_diminutive(word: str, i: int, rem: str) -> tuple[str, int] | None:
    """Match German ``-s+chen`` diminutives before unconditional ``sch`` -> ``ʃ``."""
    if i > 0 and rem in ("sschen", "sschens"):
        return ("sçən", 6) if rem == "sschen" else ("sçəns", 7)
    if i >= 2 and rem in ("schen", "schens") and word.endswith(_DE_SCHEN_DIMINUTIVES):
        return ("sçən", 5) if rem == "schen" else ("sçəns", 6)
    return None


def _match_de_multi(word: str, i: int, rem: str, prev: str) -> tuple[str, int] | None:
    return (
        _match_de_diminutive(word, i, rem)
        or match_prefix_table(rem, _DE_STATIC_MULTI)
        or _match_de_ch(word, i, rem, prev)
        or _match_de_context_multi(word, i, rem)
        or match_prefix_table(rem, _DE_DIPHTHONGS)
        or _match_de_dehnungs_h(word, i)
    )


def _is_de_schwa_e(word: str, i: int, nxt: str, has_prev_vowel: bool) -> bool:
    if not has_prev_vowel or word[i] != "e" or i == 0 or i + 1 >= len(word):
        return False
    if nxt in "rnlms" and i >= len(word) - 2:
        return True
    return nxt in "rnl" and _is_de_long_vowel(word, i)


def _transcribe_de_vowel(word: str, i: int, nxt: str, *, has_prev_vowel: bool = True) -> str:
    """Transcribe a single German vowel at ``word[i]``."""
    ch = word[i]
    if _is_de_schwa_e(word, i, nxt, has_prev_vowel):
        return "ə"
    if _is_de_long_vowel(word, i):
        return _DE_LONG_VOWEL[ch]
    return _DE_SHORT_VOWEL[ch]


def _transcribe_de_v(word: str, i: int, prev: str, nxt: str) -> str:
    voiced = word.startswith(_DE_V_VOICED_PREFIXES) or (i > 0 and prev in DE_VOWELS and nxt in DE_VOWELS)
    return "v" if voiced else "f"


def _transcribe_de_r_s(word: str, i: int, ch: str, prev: str, nxt: str) -> str:
    if ch == "r":
        return "ɐ" if (prev in DE_VOWELS and (i == len(word) - 1 or nxt not in DE_VOWELS)) else "ʁ"
    return "z" if (nxt in DE_VOWELS and (i == 0 or prev in DE_VOWELS or prev in "lmnr")) else "s"


def _transcribe_de_consonant(word: str, i: int, prev: str, nxt: str) -> str:
    """Transcribe a single German consonant at ``word[i]``."""
    ch = word[i]
    if ch in _DE_SIMPLE_CHAR_MAP:
        return _DE_SIMPLE_CHAR_MAP[ch]
    if ch == "h":
        return "h" if (i == 0 or prev not in DE_VOWELS) else ""
    if ch == "c":
        return "ts" if nxt in "eiyäö" else "k"
    if ch == "v":
        return _transcribe_de_v(word, i, prev, nxt)
    if ch in ("r", "s"):
        return _transcribe_de_r_s(word, i, ch, prev, nxt)
    return ch


def _apply_de_final_devoicing(out: list[str]) -> None:
    """Apply German final obstruent devoicing (Auslautverhärtung) in place."""
    if out and out[-1] in _DE_DEVOICE:
        out[-1] = _DE_DEVOICE[out[-1]]
    elif len(out) >= 2 and out[-1] in ("s", "t") and out[-2] in _DE_DEVOICE:
        out[-2] = _DE_DEVOICE[out[-2]]


def _step_de_token(
    word: str, i: int, limit: int, *, has_vowel: bool, allow_final: bool
) -> tuple[str, int, bool]:
    ch = word[i]
    rem = word[i:limit]
    prev = word[i - 1] if i > 0 else ""
    nxt = word[i + 1] if i + 1 < len(word) else ""

    if allow_final and (suf := _match_de_final_suffix(word, i, rem, has_vowel)) is not None:
        return suf[0], suf[1], True
    if (multi := _match_de_multi(word, i, rem, prev)) is not None:
        ipa_part, step = multi
        return ipa_part, step, has_vowel or any(c in _DE_VOWELS for c in word[i : i + step])
    if i + 1 < limit and nxt == ch and ch not in _DE_VOWELS:
        return "", 1, has_vowel
    if ch in _DE_VOWELS:
        return _transcribe_de_vowel(word, i, nxt, has_prev_vowel=has_vowel), 1, True
    return _transcribe_de_consonant(word, i, prev, nxt), 1, has_vowel


def _transcribe_de_tokens(word: str, *, end: int | None = None) -> list[str]:
    """Transcribe ``word[:end]`` into IPA tokens using full-word lookahead (no final devoicing)."""
    limit = len(word) if end is None else end
    allow_final = end is None
    out: list[str] = []
    i = 0
    has_vowel = False

    while i < limit:
        token, step, has_vowel = _step_de_token(
            word, i, limit, has_vowel=has_vowel, allow_final=allow_final
        )
        if token:
            out.append(token)
        i += step

    return out


def _transcribe_de_segment(word: str) -> str:
    """Transcribe a single lowercase German word without hyphens (no stress yet)."""
    out = _transcribe_de_tokens(word)
    _apply_de_final_devoicing(out)
    return "".join(out)


def count_de_ipa_syllables(ipa: str) -> int:
    """Count vowel nuclei in German IPA (treating diphthongs aɪ, aʊ, ɔʏ as single nuclei)."""
    cleaned = ipa.replace("aɪ", "V").replace("aʊ", "V").replace("ɔʏ", "V")
    return sum(1 for ch in cleaned if ch in "aeiouyɛɔɪʊʏøœəɐV")


_count_ipa_syllables = count_de_ipa_syllables


def _is_valid_de_prefix_split(word: str, rest: str) -> bool:
    """Guard against diphthong splits, non-prefix stems, and impossible consonant onsets."""
    if word in _DE_NON_PREFIX_EXACT or word.startswith(_DE_NON_PREFIX_STARTS):
        return False
    if not any(c in DE_VOWELS for c in rest):
        return False
    if len(rest) >= 2 and rest[0] not in DE_VOWELS and rest[1] not in DE_VOWELS:
        if rest[:2] not in _DE_VALID_CONSONANT_ONSETS:
            return False
    return True


def _transcribe_de_prefixed(word: str) -> str | None:
    for pref in DE_INSEPARABLE_PREFIXES:
        if word.startswith(pref) and len(word) - len(pref) >= 3:
            rest = word[len(pref) :]
            if _is_valid_de_prefix_split(word, rest):
                rest_ipa = _transcribe_german_word(rest, allow_prefix=False)
                if rest_ipa and "ˈ" not in rest_ipa:
                    rest_ipa = "ˈ" + rest_ipa
                return DE_INSEPARABLE_PREFIX_IPA[pref] + rest_ipa
    return None


def _pop_de_onset(tokens: list[str]) -> str:
    if not tokens:
        return ""
    last = tokens[-1]
    if not any(ch in _DE_IPA_VOWEL_CHARS for ch in last):
        return tokens.pop()
    if last[-1] not in _DE_IPA_VOWEL_CHARS:
        tokens[-1] = last[:-1]
        return last[-1]
    return ""


def _transcribe_de_ieren(word: str) -> str | None:
    for suf, suf_ipa in _DE_IEREN_SUFFIXES:
        stem_len = len(word) - len(suf)
        if word.endswith(suf) and stem_len > 1 and any(c in DE_VOWELS for c in word[:stem_len]):
            tokens = [tok.replace("ː", "") for tok in _transcribe_de_tokens(word, end=stem_len)]
            onset = _pop_de_onset(tokens)
            return "".join(tokens) + "ˈ" + onset + suf_ipa
    return None


def _transcribe_german_word(word: str, *, allow_prefix: bool = True) -> str:
    if not word:
        return ""
    if word in _DE_EXCEPTIONS:
        return _DE_EXCEPTIONS[word]
    if "-" in word:
        return " ".join(_transcribe_german_word(p) for p in word.split("-") if p)
    if allow_prefix and (prefixed := _transcribe_de_prefixed(word)) is not None:
        return prefixed
    if (ieren := _transcribe_de_ieren(word)) is not None:
        return ieren
    ipa = _transcribe_de_segment(word)
    if not ipa:
        return ""
    if word in _DE_UNSTRESSED_MONOSYLLABLES or count_de_ipa_syllables(ipa) <= 1:
        return ipa
    return "ˈ" + ipa


def _german_to_raw_ipa(text: str | None) -> str | None:
    """Transcribe a German word or phrase into raw ``/.../`` broad IPA."""
    return transcribe_phrase(
        text,
        non_script_re=DE_NON_LATIN_RE,
        word_re=DE_WORD_RE,
        transcribe_word=_transcribe_german_word,
    )


german_to_ipa = make_ipa_transcriber(
    _german_to_raw_ipa,
    name="german_to_ipa",
    doc="Transcribe a German word or phrase into broad Standard German ``/.../`` IPA.",
)

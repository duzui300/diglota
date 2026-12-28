"""Deterministic broad phonemic IPA transcription for Standard German."""

from __future__ import annotations

import re
import unicodedata

from .ipa import normalize_ipa

_DE_WORD_RE = re.compile(r"[A-Za-zÄÖÜäöüßéÉ]+(?:-[A-Za-zÄÖÜäöüßéÉ]+)*")
_DE_NON_LATIN_RE = re.compile(r"[^\x00-\x7fÄÖÜäöüßéÉ„“”‘’—–…·]")
_DE_VOWELS = frozenset("aeiouyäöüé")
_DE_BACK_VOWELS = frozenset("aou")

_DE_UNSTRESSED_MONOSYLLABLES = frozenset({
    "der", "die", "das", "den", "dem", "des", "ein", "und", "in", "im", "an", "am",
    "zu", "zum", "zur", "von", "vom", "mit", "bei", "aus", "für", "auf", "um",
    "ich", "du", "er", "sie", "es", "wir", "ihr", "man", "sich", "als", "ob",
    "so", "da", "wo", "wie", "was", "wer", "bis", "vor", "nach", "noch", "nur",
})

_DE_INSEPARABLE_PREFIXES = ("emp", "ent", "ver", "zer", "miss", "be", "ge", "er")
_DE_INSEPARABLE_PREFIX_IPA: dict[str, str] = {
    "be": "bə", "ge": "ɡə", "er": "ɛɐ", "ver": "fɛɐ",
    "zer": "tsɛɐ", "ent": "ɛnt", "emp": "ɛmp", "miss": "mɪs",
}
_DE_IEREN_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("ieren", "ˈiːʁən"), ("ierte", "ˈiːɐtə"), ("ierten", "ˈiːɐtən"), ("iert", "ˈiːɐt"),
)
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


def _is_de_long_vowel(word: str, i: int) -> bool:
    """Heuristic for German tense/long vowel in open syllable vs lax/short in closed."""
    n = len(word)
    if i + 1 >= n:
        return True
    c1 = word[i + 1]
    if c1 in _DE_VOWELS:
        return True
    if c1 == "ß":
        return True
    if i + 2 >= n:
        # Single final consonant: short in closed monosyllables like 'man', 'mit', 'hat', 'ab'
        return False
    c2 = word[i + 2]
    # Unstressed -ig- suffix before vowel (e.g. einige, weniger, Genehmigungen) uses short /ɪ/
    if word[i] == "i" and c1 == "g" and any(c in _DE_VOWELS for c in word[:i]):
        return False
    # Single consonant followed by vowel -> open syllable -> long vowel
    if c2 in _DE_VOWELS:
        return c1 not in ("x",)
    # Single consonant followed by r/l + vowel (e.g. 'übrig', 'adler')
    if c2 in ("r", "l") and i + 3 < n and word[i + 3] in _DE_VOWELS and c1 in "bdfgkpt":
        return True
    return False


def _match_de_final_suffix(word: str, i: int, rem: str, has_vowel: bool) -> tuple[str, int] | None:
    if not has_vowel:
        return None
    ipa = _DE_FINAL_SUFFIXES.get(rem)
    if ipa is not None:
        return ipa, len(rem)
    if rem == "e" and i > 0:
        return "ə", 1
    return None


def _match_de_prefix_table(rem: str, table: tuple[tuple[str, str], ...]) -> tuple[str, int] | None:
    """Match the first sequence in ``table`` that prefixes ``rem``."""
    for seq, ipa in table:
        if rem.startswith(seq):
            return ipa, len(seq)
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
        cluster = _match_de_prefix_table(rem, _DE_INITIAL_S_CLUSTERS)
        if cluster is not None:
            return cluster
    if rem.startswith("tion") and i > 0:
        return "tsjoːn", 4
    return None


def _match_de_dehnungs_h(word: str, i: int) -> tuple[str, int] | None:
    """Match Dehnungs-h: vowel + ``h`` not followed by a vowel."""
    n = len(word)
    if word[i] in _DE_VOWELS and i + 1 < n and word[i + 1] == "h":
        after_h = word[i + 2] if i + 2 < n else ""
        if after_h not in _DE_VOWELS:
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
        or _match_de_prefix_table(rem, _DE_STATIC_MULTI)
        or _match_de_ch(word, i, rem, prev)
        or _match_de_context_multi(word, i, rem)
        or _match_de_prefix_table(rem, _DE_DIPHTHONGS)
        or _match_de_dehnungs_h(word, i)
    )


def _transcribe_de_vowel(word: str, i: int, nxt: str, *, has_prev_vowel: bool = True) -> str:
    """Transcribe a single German vowel at ``word[i]``."""
    ch = word[i]
    n = len(word)
    if has_prev_vowel and ch == "e" and i + 1 < n and nxt in "rnlms" and i > 0 and i >= n - 2:
        return "ə"
    if _is_de_long_vowel(word, i):
        return _DE_LONG_VOWEL[ch]
    return _DE_SHORT_VOWEL[ch]


def _transcribe_de_consonant(word: str, i: int, prev: str, nxt: str) -> str:
    """Transcribe a single German consonant at ``word[i]``."""
    ch = word[i]
    if ch in _DE_SIMPLE_CHAR_MAP:
        return _DE_SIMPLE_CHAR_MAP[ch]
    if ch == "h":
        return "h" if (i == 0 or prev not in _DE_VOWELS) else ""
    if ch == "v":
        voiced = word.startswith(_DE_V_VOICED_PREFIXES) or (
            i > 0 and prev in _DE_VOWELS and nxt in _DE_VOWELS
        )
        return "v" if voiced else "f"
    if ch == "c":
        return "ts" if nxt in "eiyäö" else "k"
    if ch == "r":
        if prev in _DE_VOWELS and (i == len(word) - 1 or nxt not in _DE_VOWELS):
            return "ɐ"
        return "ʁ"
    if ch == "s":
        if nxt in _DE_VOWELS and (i == 0 or prev in _DE_VOWELS or prev in "lmnr"):
            return "z"
        return "s"
    return ch


def _apply_de_final_devoicing(out: list[str]) -> None:
    """Apply German final obstruent devoicing (Auslautverhärtung) in place."""
    if out and out[-1] in _DE_DEVOICE:
        out[-1] = _DE_DEVOICE[out[-1]]
    elif len(out) >= 2 and out[-1] in ("s", "t") and out[-2] in _DE_DEVOICE:
        out[-2] = _DE_DEVOICE[out[-2]]


def _transcribe_de_segment(word: str) -> str:
    """Transcribe a single lowercase German word without hyphens (no stress yet)."""
    n = len(word)
    out: list[str] = []
    i = 0
    has_vowel = False

    while i < n:
        ch = word[i]
        rem = word[i:]
        prev = word[i - 1] if i > 0 else ""
        nxt = word[i + 1] if i + 1 < n else ""

        suf = _match_de_final_suffix(word, i, rem, has_vowel)
        if suf is not None:
            out.append(suf[0])
            i += suf[1]
            has_vowel = True
            continue

        multi = _match_de_multi(word, i, rem, prev)
        if multi is not None:
            ipa_part, step = multi
            out.append(ipa_part)
            if any(c in _DE_VOWELS for c in word[i : i + step]):
                has_vowel = True
            i += step
            continue

        # Double consonants collapse
        if nxt == ch and ch not in _DE_VOWELS:
            i += 1
            continue

        if ch in _DE_VOWELS:
            had_vowel = has_vowel
            has_vowel = True
            out.append(_transcribe_de_vowel(word, i, nxt, has_prev_vowel=had_vowel))
            i += 1
            continue

        cons = _transcribe_de_consonant(word, i, prev, nxt)
        if cons:
            out.append(cons)
        i += 1

    _apply_de_final_devoicing(out)
    return "".join(out)


def _count_ipa_syllables(ipa: str) -> int:
    # Count vowel nuclei (treat diphthongs aɪ, aʊ, ɔʏ as single nuclei)
    cleaned = ipa.replace("aɪ", "V").replace("aʊ", "V").replace("ɔʏ", "V")
    return sum(1 for ch in cleaned if ch in "aeiouyɛɔɪʊʏøœəɐV")


def _is_valid_de_prefix_split(word: str, rest: str) -> bool:
    """Guard against diphthong splits, non-prefix stems, and impossible consonant onsets."""
    if word in _DE_NON_PREFIX_EXACT or word.startswith(_DE_NON_PREFIX_STARTS):
        return False
    if not any(c in _DE_VOWELS for c in rest):
        return False
    if len(rest) >= 2 and rest[0] not in _DE_VOWELS and rest[1] not in _DE_VOWELS:
        if rest[:2] not in _DE_VALID_CONSONANT_ONSETS:
            return False
    return True


def _transcribe_german_word(word: str, *, allow_prefix: bool = True) -> str:
    if not word:
        return ""
    if word in _DE_EXCEPTIONS:
        return _DE_EXCEPTIONS[word]

    if "-" in word:
        parts = [_transcribe_german_word(p) for p in word.split("-") if p]
        return " ".join(parts)

    # Check inseparable prefix at most once per word
    if allow_prefix:
        for pref in _DE_INSEPARABLE_PREFIXES:
            if word.startswith(pref) and len(word) - len(pref) >= 3:
                rest = word[len(pref) :]
                if _is_valid_de_prefix_split(word, rest):
                    rest_ipa = _transcribe_german_word(rest, allow_prefix=False)
                    if rest_ipa and not rest_ipa.startswith("ˈ"):
                        rest_ipa = "ˈ" + rest_ipa
                    return _DE_INSEPARABLE_PREFIX_IPA[pref] + rest_ipa

    # Check -ieren / -iert verb stress
    for suf, suf_ipa in _DE_IEREN_SUFFIXES:
        if word.endswith(suf) and len(word) > len(suf) + 1:
            stem_ipa = _transcribe_de_segment(word[: -len(suf)])
            return stem_ipa + suf_ipa

    ipa = _transcribe_de_segment(word)
    if not ipa:
        return ""
    if word in _DE_UNSTRESSED_MONOSYLLABLES or _count_ipa_syllables(ipa) <= 1:
        return ipa
    return "ˈ" + ipa


def _german_to_raw_ipa(text: str | None) -> str | None:
    """Transcribe a German word or phrase into raw ``/.../`` broad IPA."""
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _DE_NON_LATIN_RE.search(normalized):
        return None
    words = _DE_WORD_RE.findall(normalized.lower())
    if not words:
        return None
    transcribed = [t for w in words if (t := _transcribe_german_word(w))]
    return f"/{' '.join(transcribed)}/" if transcribed else None


def german_to_ipa(text: str | None) -> str | None:
    """Transcribe a German word or phrase into broad Standard German ``/.../`` IPA."""
    raw = _german_to_raw_ipa(text)
    return normalize_ipa(raw) if raw else None

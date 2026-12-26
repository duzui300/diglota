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
    "generation": "ɡenəʁaˈtsjoːn", "konzentration": "kɔntsɛntʁaˈtsjoːn",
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
    if rem == "ig":
        return "ɪç", 2
    if rem == "er":
        return "ɐ", 2
    if rem == "ern":
        return "ɐn", 3
    if rem == "ers":
        return "ɐs", 3
    if rem == "ert":
        return "ɐt", 3
    if rem == "en":
        return "ən", 2
    if rem == "el":
        return "əl", 2
    if rem == "em":
        return "əm", 2
    if rem == "es":
        return "əs", 2
    if rem == "e" and i > 0:
        return "ə", 1
    return None


def _match_de_multi(word: str, i: int, rem: str, prev: str) -> tuple[str, int] | None:
    n = len(word)
    if rem.startswith("tsch"):
        return "tʃ", 4
    if rem.startswith("sch"):
        return "ʃ", 3
    if rem.startswith("chs") and (word in _DE_CHS_WORDS or any(word.startswith(w[:5]) for w in ("wachs", "wechs", "sechs", "fuchs"))):
        return "ks", 3
    if rem.startswith("ch"):
        if i >= 2 and word[i - 2 : i] == "au":
            return "x", 2
        if prev in _DE_BACK_VOWELS:
            return "x", 2
        return "ç", 2
    if rem.startswith("ck"):
        return "k", 2
    if rem.startswith("tz"):
        return "ts", 2
    if rem.startswith("pf"):
        return "pf", 2
    if rem.startswith("qu"):
        return "kv", 2
    if rem.startswith("ph"):
        return "f", 2
    if rem.startswith("th"):
        return "t", 2
    if rem.startswith("dt"):
        return "t", 2
    if rem.startswith("ng"):
        return "ŋ", 2
    if rem.startswith("nk"):
        return "ŋk", 2
    if rem.startswith("sp") and (i == 0 or any(word[:i] == p for p in _DE_INSEPARABLE_PREFIXES)):
        return "ʃp", 2
    if rem.startswith("st") and (i == 0 or any(word[:i] == p for p in _DE_INSEPARABLE_PREFIXES)):
        return "ʃt", 2
    if rem.startswith("tion") and i > 0:
        return "tsjoːn", 4
    for seq, ipa in _DE_DIPHTHONGS:
        if rem.startswith(seq):
            return ipa, len(seq)
    # Dehnungs-h: vowel + h not followed by a vowel
    if word[i] in _DE_VOWELS and i + 1 < n and word[i + 1] == "h":
        after_h = word[i + 2] if i + 2 < n else ""
        if after_h not in _DE_VOWELS:
            return _DE_LONG_VOWEL[word[i]], 2
    return None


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
            has_vowel = True
            if ch == "e" and i + 1 < n and nxt in "rnlms" and i > 0 and i >= n - 2:
                out.append("ə")
            elif _is_de_long_vowel(word, i):
                out.append(_DE_LONG_VOWEL[ch])
            else:
                out.append(_DE_SHORT_VOWEL[ch])
            i += 1
            continue

        if ch == "ß":
            out.append("s")
        elif ch == "h":
            if i == 0 or prev not in _DE_VOWELS:
                out.append("h")
        elif ch == "j":
            out.append("j")
        elif ch == "w":
            out.append("v")
        elif ch == "z":
            out.append("ts")
        elif ch == "x":
            out.append("ks")
        elif ch == "v":
            voiced = any(word.startswith(p) for p in _DE_V_VOICED_PREFIXES) or (i > 0 and prev in _DE_VOWELS and nxt in _DE_VOWELS)
            out.append("v" if voiced else "f")
        elif ch == "c":
            out.append("ts" if nxt in "eiyäö" else "k")
        elif ch == "g":
            out.append("ɡ")
        elif ch == "r":
            if prev in _DE_VOWELS and (i == n - 1 or nxt not in _DE_VOWELS):
                out.append("ɐ")
            else:
                out.append("ʁ")
        elif ch == "s":
            if nxt in _DE_VOWELS and (i == 0 or prev in _DE_VOWELS or prev in "lmnr"):
                out.append("z")
            else:
                out.append("s")
        else:
            out.append(ch)
        i += 1

    # Final obstruent devoicing (Auslautverhärtung)
    if out and out[-1] in _DE_DEVOICE:
        out[-1] = _DE_DEVOICE[out[-1]]
    elif len(out) >= 2 and out[-1] in ("s", "t") and out[-2] in _DE_DEVOICE:
        out[-2] = _DE_DEVOICE[out[-2]]

    return "".join(out)


def _count_ipa_syllables(ipa: str) -> int:
    # Count vowel nuclei (treat diphthongs aɪ, aʊ, ɔʏ as single nuclei)
    cleaned = ipa.replace("aɪ", "V").replace("aʊ", "V").replace("ɔʏ", "V")
    return sum(1 for ch in cleaned if ch in "aeiouyɛɔɪʊʏøœəɐV")


def _transcribe_german_word(word: str) -> str:
    if not word:
        return ""
    if word in _DE_EXCEPTIONS:
        return _DE_EXCEPTIONS[word]

    if "-" in word:
        parts = [_transcribe_german_word(p) for p in word.split("-") if p]
        return " ".join(parts)

    # Check inseparable prefix (only when remainder has a vowel and >= 3 chars)
    for pref in _DE_INSEPARABLE_PREFIXES:
        if word.startswith(pref) and len(word) - len(pref) >= 3:
            rest = word[len(pref) :]
            if any(c in _DE_VOWELS for c in rest):
                pref_ipa = {
                    "be": "bə", "ge": "ɡə", "er": "ɛɐ", "ver": "fɛɐ",
                    "zer": "tsɛɐ", "ent": "ɛnt", "emp": "ɛmp", "miss": "mɪs",
                }[pref]
                rest_ipa = _transcribe_german_word(rest)
                if rest_ipa and not rest_ipa.startswith("ˈ"):
                    rest_ipa = "ˈ" + rest_ipa
                return pref_ipa + rest_ipa

    # Check -ieren / -iert verb stress
    for suf, suf_ipa in (
        ("ieren", "ˈiːʁən"), ("ierte", "ˈiːɐtə"), ("ierten", "ˈiːɐtən"), ("iert", "ˈiːɐt"),
    ):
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

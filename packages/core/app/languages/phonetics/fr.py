"""Deterministic broad phonemic IPA transcription for French (Parisian standard)."""

from __future__ import annotations

import re

from ._g2p_common import make_ipa_transcriber, match_prefix_table, transcribe_phrase

# Deterministic French broad IPA transcriber
FR_WORD_RE = re.compile(
    r"[A-Za-zÀÂÄÆÇÉÈÊËÎÏÔÖŒÙÛÜŸàâäæçéèêëîïôöœùûüÿ]+(?:['’-][A-Za-zÀÂÄÆÇÉÈÊËÎÏÔÖŒÙÛÜŸàâäæçéèêëîïôöœùûüÿ]+)*"
)
FR_NON_LATIN_RE = re.compile(r"[^\x00-\x7fÀÂÄÆÇÉÈÊËÎÏÔÖŒÙÛÜŸàâäæçéèêëîïôöœùûüÿ¿¡«»“”‘’—–…·]")
_FR_VOWELS = frozenset("aeiouyàâäæéèêëîïôöœùûüÿ")
_FR_FRONT_VOWELS = frozenset("eiéèêëîïyÿ")
FR_SILENT_FINAL = frozenset("dgpstxz")

_FR_PROCLITICS: dict[str, str] = {
    "l'": "l", "d'": "d", "n'": "n", "s'": "s",
    "t'": "t", "m'": "m", "c'": "s", "j'": "ʒ",
    "qu'": "k", "jusqu'": "ʒysk", "lorsqu'": "lɔʁsk", "puisqu'": "pɥisk",
    "quelqu'": "kɛlk",
}

_FR_EXCEPTIONS: dict[str, str] = {
    "a": "a", "à": "a", "ai": "e", "au": "o", "aux": "o", "aujourd'hui": "oʒuʁdɥi",
    "beaucoup": "boku", "bien": "bjɛ̃", "ce": "sə", "ces": "se", "cette": "sɛt",
    "clé": "kle", "clef": "kle", "clefs": "kle", "client": "klijɑ̃", "cœur": "kœʁ", "coeur": "kœʁ",
    "comme": "kɔm", "comment": "kɔmɑ̃", "compact": "kɔ̃pakt", "contact": "kɔ̃takt", "correct": "kɔʁɛkt",
    "dans": "dɑ̃", "de": "də", "des": "de", "deux": "dø", "direct": "diʁɛkt", "dix": "dis",
    "donc": "dɔ̃k", "du": "dy", "eau": "o", "eaux": "o", "elle": "ɛl", "elles": "ɛl",
    "en": "ɑ̃", "es": "ɛ", "est": "ɛ", "et": "e", "été": "ete", "être": "ɛtʁ", "exact": "ɛɡzakt",
    "femme": "fam", "femmes": "fam", "fils": "fis", "gens": "ʒɑ̃", "heure": "œʁ", "heures": "œʁ",
    "hier": "jɛʁ", "homme": "ɔm", "hommes": "ɔm", "huit": "ɥit", "il": "il", "ils": "il",
    "impatient": "ɛ̃pasjɑ̃", "je": "ʒə", "la": "la", "là": "la", "le": "lə", "les": "le",
    "leur": "lœʁ", "leurs": "lœʁ", "lui": "lɥi", "ma": "ma", "mais": "mɛ", "me": "mə",
    "mer": "mɛʁ", "mes": "me", "mille": "mil", "moi": "mwa", "mon": "mɔ̃", "monsieur": "məsjø",
    "ne": "nə", "neuf": "nœf", "non": "nɔ̃", "nos": "no", "nous": "nu", "nuit": "nɥi",
    "œil": "œj", "oeil": "œj", "on": "ɔ̃", "ont": "ɔ̃", "ou": "u", "où": "u", "oui": "wi",
    "par": "paʁ", "pas": "pa", "patient": "pasjɑ̃", "pays": "pei", "peu": "pø", "pied": "pje", "pieds": "pje", "plus": "ply",
    "pour": "puʁ", "puis": "pɥi", "quand": "kɑ̃", "que": "kə", "quel": "kɛl", "quelle": "kɛl",
    "qui": "ki", "quotient": "kɔsjɑ̃", "rien": "ʁjɛ̃", "sa": "sa", "sans": "sɑ̃", "se": "sə",
    "seconde": "səɡɔ̃d", "sept": "sɛt", "ses": "se", "si": "si", "six": "sis", "sœur": "sœʁ", "soeur": "sœʁ", "soi": "swa",
    "son": "sɔ̃", "sont": "sɔ̃", "sous": "su", "strict": "stʁikt", "suis": "sɥi", "sur": "syʁ", "ta": "ta", "te": "tə",
    "temps": "tɑ̃", "tes": "te", "toi": "twa", "ton": "tɔ̃", "toujours": "tuʒuʁ", "tous": "tu", "tout": "tu", "toute": "tut",
    "toutes": "tut", "tranquille": "tʁɑ̃kil", "très": "tʁɛ", "trois": "tʁwa", "trop": "tʁo", "tu": "ty", "un": "œ̃", "une": "yn",
    "vers": "vɛʁ", "ville": "vil", "villes": "vil", "vingt": "vɛ̃", "voir": "vwaʁ", "vos": "vo", "vous": "vu", "y": "i", "yeux": "jø",
    "impact": "ɛ̃pakt", "intact": "ɛ̃takt",
}

_FR_LIAISON_CONSONANT: dict[str, str] = {
    **dict.fromkeys(("les", "des", "ces", "mes", "tes", "ses", "nos", "vos", "leurs", "aux", "deux", "trois", "six", "dix", "nous", "vous", "ils", "elles", "très", "plus", "dans", "sans", "sous", "chez"), "z"),
    **dict.fromkeys(("un", "mon", "ton", "son", "on", "en", "bien", "rien", "aucun"), "n"),
    **dict.fromkeys(("tout", "petit", "grand", "quand", "est", "sont", "c'est"), "t"),
}
_FR_MUTE_H_WORDS = frozenset({"habitude", "herbe", "heure", "heures", "histoire", "hiver", "homme", "hommes", "honneur", "hôpital", "horaire", "hôtel", "huile", "humain", "humble"})

_FR_LATERAL_ILL_WORDS = frozenset(
    "ville villes village villages mille million millions milliard milliards "
    "tranquille tranquilles tranquillement lille osciller distiller".split()
)

# Polysyllabic non-verb words ending in -ent (not -ment) where final -ent is /ɑ̃/.
_FR_PRONOUNCED_ENT_WORDS = frozenset(
    "absent accent accident adjacent adolescent agent ardent argent client clément cohérent "
    "compétent conscient conséquent content continent contingent couvent décent détergent "
    "différent diligent divergent efficient éloquent éminent évident excellent exigent fréquent "
    "imminent impatient imprudent incident incompétent inconscient inconvénient indifférent "
    "indulgent ingrédient inhérent innocent insolent intelligent latent laurent mécontent "
    "négligent omnipotent opulent orient parent patient permanent pertinent polyvalent précédent "
    "présent président proéminent prudent quotient récent récurrent résident résilient sergent "
    "serpent souvent strident subséquent talent torrent transparent turbulent urgent véhément "
    "vincent violent".split()
)

# Common 3rd-person plural verbs ending in -ment where -ent is silent.
_FR_SILENT_MENT_VERBS = frozenset(
    "aiment allument assument calment confirment consomment dorment estiment expriment "
    "ferment forment fument impriment informent nomment résument suppriment transforment".split()
)

# Words ending in -er/-ers where final r is pronounced /ɛʁ/.
_FR_PRONOUNCED_ER_WORDS = frozenset({
    "amer", "amers", "cancer", "cher", "chers", "cuiller", "cuillers", "divers", "enfer", "enfers",
    "envers", "fer", "fers", "fier", "fiers", "hier", "hiver", "hivers", "laser",
    "leader", "mer", "mers", "revers", "super", "tiers", "travers", "univers", "vers",
})

_FR_GREEK_CH_PREFIXES = (
    "archéo", "archeo", "chaos", "chaot", "chœur", "choeur", "cholér",
    "choral", "choré", "echo", "écho", "orchestr", "psych",
)
FR_SILENT_PT_STEMS = ("compt", "prompt", "bapt", "sculpt")

# (suffix, min_index, min_word_len, ipa)
_FR_FIXED_ENDINGS: tuple[tuple[str, int, int, str], ...] = (
    ("aient", 0, 0, "ɛ"), ("ers", 2, 5, "e"), ("er", 2, 4, "e"),
    ("ez", 1, 0, "e"), ("ets", 2, 0, "ɛ"), ("et", 2, 0, "ɛ"),
)

_FR_STATIC_MULTI: tuple[tuple[str, str], ...] = (
    ("eaux", "o"), ("eau", "o"), ("aill", "aj"), ("eill", "ɛj"),
    ("euill", "œj"), ("œill", "œj"), ("ouill", "uj"),
)

_FR_NASAL_TRIGRAPHS: tuple[tuple[str, str], ...] = (
    ("oin", "wɛ̃"), ("ien", "jɛ̃"), ("ain", "ɛ̃"), ("aim", "ɛ̃"), ("ein", "ɛ̃"), ("eim", "ɛ̃"),
)

_FR_FINAL_LIQUIDS: tuple[tuple[str, str], ...] = (("ail", "aj"), ("eil", "ɛj"), ("euil", "œj"))

_FR_CONSONANT_DIGRAPHS: tuple[tuple[str, str], ...] = (
    ("ch", "ʃ"), ("ph", "f"), ("gn", "ɲ"), ("th", "t"), ("qu", "k"),
)

_FR_CONTEXT_CONSONANT_DIGRAPHS: tuple[tuple[str, frozenset[str], str], ...] = (
    ("gu", _FR_FRONT_VOWELS, "ɡ"), ("ge", frozenset("aàâoô"), "ʒ"),
    ("cc", _FR_FRONT_VOWELS, "ks"), ("sc", _FR_FRONT_VOWELS, "s"),
)

_FR_NASAL_DIGRAPHS: tuple[tuple[str, str], ...] = (
    ("an", "ɑ̃"), ("am", "ɑ̃"), ("en", "ɑ̃"), ("em", "ɑ̃"),
    ("in", "ɛ̃"), ("im", "ɛ̃"), ("yn", "ɛ̃"), ("ym", "ɛ̃"),
    ("on", "ɔ̃"), ("om", "ɔ̃"), ("un", "œ̃"), ("um", "œ̃"),
)

_FR_ORAL_DIGRAPHS: tuple[tuple[str, str], ...] = (
    ("au", "o"), ("ou", "u"), ("où", "u"), ("oû", "u"), ("oi", "wa"), ("oî", "wa"),
    ("ai", "ɛ"), ("aî", "ɛ"), ("ei", "ɛ"), ("eî", "ɛ"), ("ui", "ɥi"),
)

_FR_DOUBLE_CONS_MAP: dict[str, str] = {"s": "s", "r": "ʁ", "c": "k", "g": "ɡ"}

_FR_SIMPLE_CHAR_MAP: dict[str, str] = {
    "h": "", "é": "e", "æ": "e", "è": "ɛ", "ê": "ɛ", "ë": "ɛ",
    "a": "a", "à": "a", "â": "a", "ä": "a", "œ": "œ", "ô": "o",
    "u": "y", "û": "y", "ù": "y", "ü": "y",
    "ç": "s", "j": "ʒ", "r": "ʁ", "q": "k", "w": "w",
}


def _is_fr_nasal_boundary(word: str, after_nasal_idx: int) -> bool:
    """Return True when ``n``/``m`` at ``after_nasal_idx - 1`` nasalizes the preceding vowel."""
    if after_nasal_idx >= len(word):
        return True
    nxt = word[after_nasal_idx]
    if nxt in _FR_VOWELS or nxt in ("n", "m", "h"):
        return False
    return True


def _match_fr_ent_ending(word: str, i: int, rem: str) -> tuple[str | None, bool]:
    """Match final ``-ment``, ``-ient``, and verbal/nominal ``-ent`` endings."""
    if rem == "ment" and word not in _FR_SILENT_MENT_VERBS:
        return "mɑ̃", True
    if rem == "ient" and not word.endswith(("tient", "vient")):
        return ("jɑ̃" if word in _FR_PRONOUNCED_ENT_WORDS else "i"), True
    if rem == "ent":
        if word.endswith("mment") and word not in _FR_SILENT_MENT_VERBS:
            return "ɑ̃", True
        if word not in _FR_PRONOUNCED_ENT_WORDS and any(c in _FR_VOWELS for c in word[:i]):
            return None, True
    return None, False


def _is_fr_silent_ending(word: str, i: int, rem: str, out_len: int) -> bool:
    if i <= 0:
        return False
    return (rem in ("e", "es", "ts", "ds") and out_len >= 1) or (rem == "ps" and word[i - 1] in ("m", "r", "n"))


def _match_fr_ending(word: str, i: int, rem: str, out_len: int) -> tuple[str | None, bool]:
    """Match word-final French endings; returns ``(ipa_or_None, matched)``."""
    if _is_fr_silent_ending(word, i, rem, out_len):
        return None, True
    if rem in ("er", "ers") and word in _FR_PRONOUNCED_ER_WORDS:
        return "ɛʁ", True
    if rem in ("ment", "ient", "ent") and i > 0:
        return _match_fr_ent_ending(word, i, rem)
    word_len = len(word)
    for suffix, min_i, min_len, ipa in _FR_FIXED_ENDINGS:
        if rem == suffix and i >= min_i and word_len >= min_len:
            return ipa, True
    return None, False


def _match_fr_nasal_table(word: str, i: int, rem: str, table: tuple[tuple[str, str], ...]) -> tuple[str, int] | None:
    """Match the first nasal vowel sequence in ``table`` at a valid nasal boundary."""
    for seq, ipa in table:
        if rem.startswith(seq) and _is_fr_nasal_boundary(word, i + len(seq)):
            return ipa, len(seq)
    return None


def _match_fr_liquid(word: str, i: int, rem: str, prev: str) -> tuple[str, int] | None:
    """Match French liquid ``ill`` and final ``ail``/``eil``/``euil`` sequences."""
    if rem.startswith("ill") and word not in _FR_LATERAL_ILL_WORDS and i > 0:
        return ("ij" if prev not in _FR_VOWELS else "j"), 3
    n = len(word)
    for seq, ipa in _FR_FINAL_LIQUIDS:
        end = i + len(seq)
        if rem.startswith(seq) and (end == n or word[end] == "s"):
            return ipa, len(seq)
    return None


def _match_fr_ti_suffix(word: str, i: int, rem: str, prev: str) -> tuple[str, int] | None:
    """Match palatalized ``tion``, ``tiel``/``tiell``, ``tial``/``tiaux``, and ``tieux``."""
    if i == 0 or prev == "s":
        return None
    if rem.startswith("tion"):
        return ("sjɔ̃", 4) if _is_fr_nasal_boundary(word, i + 4) else ("sjɔ", 3)
    if rem.startswith("tiel"):
        step = 5 if i + 4 < len(word) and word[i + 4] == "l" else 4
        return "sjɛl", step
    if rem.startswith("tial"):
        return "sjal", 4
    if rem.startswith("tiaux"):
        return "sjo", 5
    if rem.startswith("tieux"):
        return "sjø", 5
    return None


def _match_fr_silent_or_nasal_special(word: str, i: int, rem: str, prev: str) -> tuple[str, int] | None:
    if rem.startswith("pt") and any(s in word for s in FR_SILENT_PT_STEMS):
        return "", 1
    if rem.startswith("gt") and prev in ("n", "i"):
        return "", 1
    if rem.startswith("ienc"):
        return "jɑ̃", 3
    if rem.startswith("éen") and _is_fr_nasal_boundary(word, i + 3):
        return "eɛ̃", 3
    return None


def _match_fr_oy_ay(word: str, i: int, rem: str, after: str) -> tuple[str, int] | None:
    if after not in _FR_VOWELS:
        return None
    if rem.startswith("oy"):
        return ("wajɛ̃", 4) if (rem.startswith("oyen") and _is_fr_nasal_boundary(word, i + 4)) else ("waj", 2)
    return ("ɛj", 2) if rem.startswith("ay") else None


def _match_fr_special_sequence(word: str, i: int, rem: str, prev: str) -> tuple[str, int] | None:
    """Match silent p/g clusters, -ience/-éen(s), Greek ch, and oy/ay before vowels."""
    early = _match_fr_silent_or_nasal_special(word, i, rem, prev)
    if early is not None:
        return early
    after = word[i + 2] if i + 2 < len(word) else ""
    if rem.startswith("ch") and ((after and after in "lnrt") or word.startswith(_FR_GREEK_CH_PREFIXES)):
        return "k", 2
    return _match_fr_oy_ay(word, i, rem, after)


def _match_fr_consonant_digraph(word: str, i: int, rem: str) -> tuple[str, int] | None:
    """Match static and context-sensitive French consonant digraphs."""
    static = match_prefix_table(rem, _FR_CONSONANT_DIGRAPHS)
    if static is not None:
        return static
    n = len(word)
    for seq, after_chars, ipa in _FR_CONTEXT_CONSONANT_DIGRAPHS:
        if rem.startswith(seq) and i + 2 < n and word[i + 2] in after_chars:
            return ipa, 2
    return None


def _match_fr_oral_digraph(word: str, i: int, rem: str) -> tuple[str, int] | None:
    """Match oral vowel digraphs including context-sensitive ``œu``/``eu``/``eû``."""
    static = match_prefix_table(rem, _FR_ORAL_DIGRAPHS)
    if static is not None:
        return static
    if rem.startswith(("œu", "eu", "eû")):
        after = word[i + 2] if i + 2 < len(word) else ""
        return ("ø" if (not after or after in FR_SILENT_FINAL) else "œ"), 2
    return None


def _match_fr_double_consonant(ch: str, nxt: str) -> tuple[str, int] | None:
    """Collapse doubled non-vowel consonants to a single broad IPA phoneme."""
    if nxt == ch and ch not in _FR_VOWELS:
        return _FR_DOUBLE_CONS_MAP.get(ch, ch), 2
    return None


def _match_fr_sequence(word: str, i: int, rem: str, prev: str, ch: str, nxt: str) -> tuple[str, int] | None:
    """Run ordered multi-character matchers at ``word[i]``."""
    return (
        _match_fr_special_sequence(word, i, rem, prev)
        or match_prefix_table(rem, _FR_STATIC_MULTI)
        or _match_fr_nasal_table(word, i, rem, _FR_NASAL_TRIGRAPHS)
        or _match_fr_liquid(word, i, rem, prev)
        or _match_fr_ti_suffix(word, i, rem, prev)
        or _match_fr_consonant_digraph(word, i, rem)
        or _match_fr_nasal_table(word, i, rem, _FR_NASAL_DIGRAPHS)
        or _match_fr_oral_digraph(word, i, rem)
        or _match_fr_double_consonant(ch, nxt)
    )


def _transcribe_fr_e(word: str, i: int) -> str:
    """Transcribe single ``e`` as open ``ɛ`` in closed syllables or ``ə`` otherwise."""
    n = len(word)
    if i + 1 < n and word[i + 1] == "x":
        return "ɛ"
    if i + 2 < n and word[i + 1] not in _FR_VOWELS and word[i + 2] not in _FR_VOWELS:
        return "ɛ"
    if i + 1 == n - 1 and word[i + 1] not in _FR_VOWELS and word[i + 1] not in FR_SILENT_FINAL:
        return "ɛ"
    return "ə"


def _transcribe_fr_i(word: str, i: int, nxt: str) -> str:
    if nxt == "e":
        n = len(word)
        is_silent_final = i + 1 == n - 1 or (i + 2 == n - 1 and word[i + 2] == "s")
        return "i" if is_silent_final else "j"
    return "j" if nxt in _FR_VOWELS else "i"


def _transcribe_fr_context_vowel(word: str, i: int, prev: str, nxt: str) -> str | None:
    """Transcribe context-sensitive single French vowels (``o``, ``ö``, ``i``, ``y``, ``e``)."""
    ch = word[i]
    n = len(word)
    if ch in ("o", "ö"):
        is_closed = i == n - 1 or (i + 2 == n and word[i + 1] in FR_SILENT_FINAL)
        return "o" if is_closed else "ɔ"
    if ch in ("i", "î", "ï"):
        return _transcribe_fr_i(word, i, nxt)
    if ch in ("y", "ÿ"):
        return "j" if (prev in _FR_VOWELS or nxt in _FR_VOWELS) else "i"
    return _transcribe_fr_e(word, i) if ch == "e" else None


def _transcribe_fr_context_consonant(i: int, ch: str, prev: str, nxt: str) -> str:
    """Transcribe context-sensitive single French consonants (``c``, ``g``, ``s``, ``x``)."""
    if ch == "c":
        return "s" if nxt in _FR_FRONT_VOWELS else "k"
    if ch == "g":
        return "ʒ" if nxt in _FR_FRONT_VOWELS else "ɡ"
    if ch == "s":
        return "z" if (prev in _FR_VOWELS and nxt in _FR_VOWELS) else "s"
    if ch == "x":
        return "ɡz" if (i == 1 and prev == "e" and nxt in _FR_VOWELS) else "ks"
    return ch


def _transcribe_fr_single_char(word: str, i: int, prev: str, nxt: str) -> str:
    """Transcribe a single French character at ``word[i]``."""
    ch = word[i]
    if ch in _FR_SIMPLE_CHAR_MAP:
        return _FR_SIMPLE_CHAR_MAP[ch]
    vowel = _transcribe_fr_context_vowel(word, i, prev, nxt)
    if vowel is not None:
        return vowel
    return _transcribe_fr_context_consonant(i, ch, prev, nxt)


def _transcribe_french_simple(word: str) -> str:
    """Transcribe a single lowercase French word without apostrophes or hyphens."""
    if not word:
        return ""
    if word in _FR_EXCEPTIONS:
        return _FR_EXCEPTIONS[word]

    n = len(word)
    out: list[str] = []
    i = 0

    while i < n:
        ch = word[i]
        rem = word[i:]
        nxt = word[i + 1] if i + 1 < n else ""
        prev = word[i - 1] if i > 0 else ""

        ending_ipa, matched_ending = _match_fr_ending(word, i, rem, len(out))
        if matched_ending:
            if ending_ipa:
                out.append(ending_ipa)
            break

        seq_match = _match_fr_sequence(word, i, rem, prev, ch, nxt)
        if seq_match is not None:
            ipa_part, step = seq_match
            out.append(ipa_part)
            i += step
            continue

        if i == n - 1 and ch in FR_SILENT_FINAL:
            break

        single = _transcribe_fr_single_char(word, i, prev, nxt)
        if single:
            out.append(single)
        i += 1

    return "".join(out)


def _transcribe_french_word(word: str) -> str:
    """Transcribe a lowercased French word (including apostrophes and hyphens)."""
    normalized = word.replace("’", "'")
    if normalized in _FR_EXCEPTIONS:
        return _FR_EXCEPTIONS[normalized]

    if "-" in normalized:
        parts = [_transcribe_french_word(part) for part in normalized.split("-") if part]
        return "".join(parts)

    for prefix, ipa_prefix in _FR_PROCLITICS.items():
        if normalized.startswith(prefix) and len(normalized) > len(prefix):
            rest = _transcribe_french_simple(normalized[len(prefix) :])
            return ipa_prefix + rest if rest else ""

    if "'" in normalized:
        parts = [_transcribe_french_simple(part) for part in normalized.split("'") if part]
        return "".join(parts)

    return _transcribe_french_simple(normalized)


def _transcribe_french_words(words: list[str]) -> list[str]:
    transcribed: list[str] = []
    for idx, word in enumerate(words):
        ipa = _transcribe_french_word(word)
        if not ipa:
            continue
        if idx > 0 and (word[0] in _FR_VOWELS or word in _FR_MUTE_H_WORDS):
            liaison = _FR_LIAISON_CONSONANT.get(words[idx - 1].replace("’", "'"))
            if liaison:
                ipa = liaison + ipa
        transcribed.append(ipa)
    return transcribed


def _french_to_raw_ipa(text: str | None) -> str | None:
    """Transcribe a French word or phrase into raw ``/.../`` IPA without re-normalizing."""
    return transcribe_phrase(
        text, non_script_re=FR_NON_LATIN_RE, word_re=FR_WORD_RE, transcribe_words=_transcribe_french_words,
    )


french_to_ipa = make_ipa_transcriber(
    _french_to_raw_ipa, name="french_to_ipa",
    doc="Transcribe a French word or phrase into broad phonemic IPA ``/.../``.",
)

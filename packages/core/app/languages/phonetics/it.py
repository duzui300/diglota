"""Deterministic broad phonemic IPA transcription for Italian."""

from __future__ import annotations

import re

from ._g2p_common import make_ipa_transcriber, syllabify_maximal_onset, transcribe_phrase

IT_WORD_RE = re.compile(r"[A-Za-zÀÈÉÌÍÎÒÓÙÚàèéìíîòóùú]+(?:['’][A-Za-zÀÈÉÌÍÎÒÓÙÚàèéìíîòóùú]+)*")
IT_NON_LATIN_RE = re.compile(r"[^\x00-\x7fÀÈÉÌÍÎÒÓÙÚàèéìíîòóùú«»“”‘’—–…·]")
_IT_WORD_RE = IT_WORD_RE
_NON_IT_RE = IT_NON_LATIN_RE

_IT_UNSTRESSED = frozenset({
    "a", "ad", "che", "chi", "ci", "con", "da", "del", "di", "e", "ed",
    "gli", "i", "il", "in", "la", "le", "li", "lo", "ma", "mi", "ne",
    "non", "o", "per", "se", "si", "su", "ti", "tra", "un", "vi",
})

_VOWELS = frozenset("aeiouàèéìíîòóùú")
_FRONT = frozenset("eièéìíî")
IT_ACCENTED_VOWELS = frozenset("àèéìíîòóùú")
_ACCENTED = IT_ACCENTED_VOWELS
_VOWEL_IPA = {
    "a": "a", "à": "a",
    "e": "e", "é": "e", "è": "ɛ",
    "i": "i", "ì": "i", "í": "i", "î": "i",
    "o": "o", "ó": "o", "ò": "ɔ",
    "u": "u", "ù": "u", "ú": "u",
}
_ONSET_CLUSTERS = frozenset({
    ("p", "r"), ("b", "r"), ("f", "r"), ("t", "r"), ("d", "r"), ("k", "r"), ("ɡ", "r"),
    ("p", "l"), ("b", "l"), ("f", "l"), ("k", "l"), ("ɡ", "l"),
})

Token = tuple[str, bool, bool]  # (symbol, is_vowel, is_accented)

_IT_TRIGRAPH_PALATALS: dict[str, str] = {"gli": "ʎ", "sci": "ʃ"}
_IT_GEM_AFFRICATES: dict[str, tuple[Token, ...]] = {
    "cc": (("t", False, False), ("tʃ", False, False)),
    "gg": (("d", False, False), ("dʒ", False, False)),
}
_IT_STATIC_DIGRAPHS: dict[str, tuple[Token, ...]] = {
    "gn": (("ɲ", False, False),),
    "ch": (("k", False, False),),
    "gh": (("ɡ", False, False),),
    "qu": (("k", False, False), ("w", False, False)),
}
_IT_PALATAL_I_DIGRAPHS: dict[str, str] = {"ci": "tʃ", "gi": "dʒ"}
_IT_FRONT_SOFTENING: dict[str, tuple[str, str]] = {"c": ("tʃ", "k"), "g": ("dʒ", "ɡ")}
_IT_SIMPLE_CONS: dict[str, tuple[Token, ...]] = {
    "z": (("ts", False, False),),
    "q": (("k", False, False),),
    "x": (("k", False, False), ("s", False, False)),
}
_IT_NON_I_VOWELS = _VOWELS - frozenset("iìíî")
_IT_CI_GI_AFTER = _VOWELS - frozenset("iìí")


def _match_it_trigraph(word: str, i: int, n: int) -> tuple[tuple[Token, ...], int] | None:
    if i + 2 >= n:
        return None
    tri = word[i : i + 3]
    if tri in _IT_TRIGRAPH_PALATALS:
        sym = _IT_TRIGRAPH_PALATALS[tri]
        nxt = word[i + 3] if i + 3 < n else ""
        emitted: tuple[Token, ...] = ((sym, False, False),) if nxt in _VOWELS else ((sym, False, False), ("i", True, False))
        return emitted, 3
    bi = word[i : i + 2]
    if bi in _IT_GEM_AFFRICATES and word[i + 2] in _FRONT:
        drop_i = word[i + 2] == "i" and i + 3 < n and word[i + 3] in _IT_NON_I_VOWELS
        return _IT_GEM_AFFRICATES[bi], 3 if drop_i else 2
    return None


def _match_it_digraph(word: str, i: int, n: int) -> tuple[tuple[Token, ...], int] | None:
    if i + 1 >= n:
        return None
    bi = word[i : i + 2]
    if bi in _IT_STATIC_DIGRAPHS:
        return _IT_STATIC_DIGRAPHS[bi], 2
    nxt2 = word[i + 2] if i + 2 < n else ""
    if bi == "sc" and nxt2 in _FRONT:
        return (("ʃ", False, False),), 2
    if bi in _IT_PALATAL_I_DIGRAPHS and nxt2 in _IT_CI_GI_AFTER:
        return ((_IT_PALATAL_I_DIGRAPHS[bi], False, False),), 2
    return None


def _match_it_multi(word: str, i: int, n: int) -> tuple[tuple[Token, ...], int] | None:
    return _match_it_trigraph(word, i, n) or _match_it_digraph(word, i, n)


def _tokenize_it_char(word: str, i: int, n: int) -> tuple[Token, ...]:
    ch = word[i]
    if ch == "h":
        return ()
    if ch in _VOWELS:
        return ((_VOWEL_IPA[ch], True, ch in IT_ACCENTED_VOWELS),)
    if ch in _IT_SIMPLE_CONS:
        return _IT_SIMPLE_CONS[ch]
    nxt = word[i + 1] if i + 1 < n else ""
    if ch in _IT_FRONT_SOFTENING:
        soft, hard = _IT_FRONT_SOFTENING[ch]
        return ((soft if nxt in _FRONT else hard, False, False),)
    if ch == "s":
        prev = word[i - 1] if i > 0 else ""
        return (("z" if (prev in _VOWELS and nxt in _VOWELS) else "s", False, False),)
    return ((ch, False, False),)


def _tokenize_it_word(word: str) -> list[Token]:
    n = len(word)
    tokens: list[Token] = []
    i = 0
    while i < n:
        multi = _match_it_multi(word, i, n)
        if multi is not None:
            emitted, step = multi
            tokens.extend(emitted)
            i += step
        else:
            tokens.extend(_tokenize_it_char(word, i, n))
            i += 1
    return tokens


def _collapse_geminates(tokens: list[Token]) -> list[Token]:
    out: list[Token] = []
    i = 0
    n = len(tokens)
    while i < n:
        if i + 1 < n and not tokens[i][1] and tokens[i][0] == tokens[i + 1][0]:
            out.append((tokens[i][0] + "ː", False, False))
            i += 2
        else:
            out.append(tokens[i])
            i += 1
    return out


def _is_it_rising_glide(tok: Token, nxt_tok: Token, vowel_count: int) -> bool:
    sym, is_vowel, is_acc = tok
    nxt_sym, nxt_vowel, nxt_acc = nxt_tok
    if not is_vowel or is_acc or not nxt_vowel or sym not in ("i", "u") or nxt_sym == sym:
        return False
    # Preserve hiatus in 2-vowel words like mio/tuo/suo/due/via unless the 2nd vowel is accented (e.g. più).
    return not (vowel_count == 2 and not nxt_acc)


def _apply_rising_diphthongs(tokens: list[Token]) -> list[Token]:
    """Convert unstressed i/u before a different vowel into glides /j/ and /w/."""
    vowel_count = sum(1 for tok in tokens if tok[1])
    if vowel_count < 2:
        return tokens
    out = list(tokens)
    for idx in range(len(out) - 1):
        if _is_it_rising_glide(out[idx], out[idx + 1], vowel_count):
            out[idx] = ("j" if out[idx][0] == "i" else "w", False, False)
            vowel_count -= 1
    return out


def _is_it_onset_pair(tok0: Token, tok1: Token) -> bool:
    return (tok0[0].rstrip("ː"), tok1[0].rstrip("ː")) in _ONSET_CLUSTERS


def _it_cluster_boundary(cons: list[Token], end1: int, _start2: int) -> int:
    if len(cons) == 2 and (cons[1][0] in ("j", "w") or _is_it_onset_pair(cons[0], cons[1])):
        return end1
    if len(cons) == 3 and cons[2][0] in ("j", "w") and _is_it_onset_pair(cons[0], cons[1]):
        return end1
    return end1 + 1


def _syllabify_it(tokens: list[Token]) -> list[list[Token]]:
    tokens = _apply_rising_diphthongs(tokens)
    nuclei = [(idx, idx + 1) for idx, tok in enumerate(tokens) if tok[1]]
    return syllabify_maximal_onset(tokens, nuclei, _it_cluster_boundary)


def _tokenize_it_elided(word: str) -> list[Token]:
    parts = re.split(r"['’]", word, maxsplit=1)
    if len(parts) == 2 and parts[0] == "c" and parts[1].startswith("h"):
        return [("tʃ", False, False), *_tokenize_it_word(parts[1][1:])]
    return _tokenize_it_word("".join(parts))


_IT_PENULT_ERE_ROOTS: tuple[str, ...] = (
    "avere", "sapere", "potere", "volere", "dovere", "vedere", "tenere", "sedere",
    "cadere", "piacere", "parere", "rimanere", "temere", "godere", "valere",
    "dolere", "giacere", "tacere", "solere", "persuadere", "dissuadere", "ingegnere",
)
_IT_PENULT_ICO = frozenset({
    "amico", "amica", "amici", "amiche",
    "nemico", "nemica", "nemici", "nemiche",
    "antico", "antica", "antichi", "antiche",
    "fatica", "fatiche", "formica", "formiche",
    "mollica", "vescica", "ortica", "lombrico", "ombelico",
    "pudico", "pudica", "mendico", "mendica",
    "edifici", "benefici", "uffici",
})
_IT_PENULT_OLO = frozenset({
    "parola", "parole", "scuola", "scuole",
    "spagnolo", "spagnola", "spagnoli", "spagnole",
    "figliolo", "figliola", "figlioli", "figliole",
    "lenzuolo", "lenzuola", "fagiolo", "fagioli",
    "pistola", "pistole", "carriola", "usignolo", "usignoli",
    "pignolo", "pignola", "capriolo", "cetriolo", "aiuola",
    "consola", "sorvola",
})
_IT_PENULT_ANO_ONO_INO = frozenset({
    "italiano", "lontano", "anziano", "quotidiano", "umano", "urbano",
    "romano", "americano", "cristiano", "vulcano", "divano", "pantano",
    "sovrano", "capitano", "artigiano", "milano",
    "perdono", "abbandono", "patrono", "colono",
    "bambino", "giardino", "vicino", "cittadino", "mattutino", "persino",
    "camino", "panino", "cappuccino", "finestrino", "destino", "cammino",
    "cugino", "mattino", "mulino", "violino", "carino", "divino", "latino",
    "marino", "torino", "postino", "contadino", "delfino", "pinguino",
    "scontrino", "spuntino", "magazzino", "cucino", "scalino", "tacchino",
    "pulcino", "motorino", "tavolino", "poverino", "piccolino", "assassino",
    "intestino", "palloncino", "tramezzino",
})
_IT_SDRUCCIOLE_RULES: tuple[tuple[tuple[str, ...], frozenset[str]], ...] = (
    (("bile", "bili"), frozenset()),
    (("ico", "ica", "ici", "iche"), _IT_PENULT_ICO),
    (("olo", "ola", "oli", "ole"), _IT_PENULT_OLO),
    (("ano", "ono", "ino"), _IT_PENULT_ANO_ONO_INO),
)


def _is_it_antepenultimate(word: str) -> bool:
    base = re.split(r"['’]", word, maxsplit=1)[-1]
    if base.endswith("ere"):
        return not base.endswith("iere") and not base.endswith(_IT_PENULT_ERE_ROOTS)
    for suffixes, exceptions in _IT_SDRUCCIOLE_RULES:
        if base.endswith(suffixes):
            return base not in exceptions
    return False


def _it_stress_index(syllables: list[list[Token]], word: str = "") -> int:
    for idx, syl in enumerate(syllables):
        if any(acc for _, _, acc in syl):
            return idx
    if len(syllables) >= 3 and word and _is_it_antepenultimate(word):
        return len(syllables) - 3
    return len(syllables) - 2 if len(syllables) >= 2 else 0


def _transcribe_italian_word(word: str) -> str:
    elided = "'" in word or "’" in word
    raw_tokens = _tokenize_it_elided(word) if elided else _tokenize_it_word(word)
    syllables = _syllabify_it(_collapse_geminates(raw_tokens))
    if not syllables:
        return ""
    rendered = ["".join(sym for sym, _, _ in syl) for syl in syllables]
    if not elided and len(rendered) == 1 and word in _IT_UNSTRESSED:
        return rendered[0]
    stress_idx = _it_stress_index(syllables, word)
    rendered[stress_idx] = "ˈ" + rendered[stress_idx]
    return "".join(rendered)


def _italian_to_raw_ipa(text: str | None) -> str | None:
    return transcribe_phrase(
        text,
        non_script_re=IT_NON_LATIN_RE,
        word_re=IT_WORD_RE,
        transcribe_word=_transcribe_italian_word,
    )


italian_to_ipa = make_ipa_transcriber(
    _italian_to_raw_ipa,
    name="italian_to_ipa",
    doc="Transcribe an Italian word or phrase into broad phonemic IPA ``/.../``.",
)

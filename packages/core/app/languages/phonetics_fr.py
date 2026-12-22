"""Deterministic broad phonemic IPA transcription for French (Parisian standard)."""

from __future__ import annotations

import re
import unicodedata

# --------------------------------------------------------------------------- #
# Deterministic French broad IPA transcriber
# --------------------------------------------------------------------------- #

_FR_WORD_RE = re.compile(r"[A-Za-zÀÂÄÆÇÉÈÊËÎÏÔÖŒÙÛÜŸàâäæçéèêëîïôöœùûüÿ]+(?:['’-][A-Za-zÀÂÄÆÇÉÈÊËÎÏÔÖŒÙÛÜŸàâäæçéèêëîïôöœùûüÿ]+)*")
_FR_NON_LATIN_RE = re.compile(r"[^\x00-\x7fÀÂÄÆÇÉÈÊËÎÏÔÖŒÙÛÜŸàâäæçéèêëîïôöœùûüÿ¿¡«»“”‘’—–…·]")
_FR_VOWELS = frozenset("aeiouyàâäæéèêëîïôöœùûüÿ")
_FR_FRONT_VOWELS = frozenset("eiéèêëîïyÿ")
_FR_SILENT_FINAL = frozenset("dgpstxz")

_FR_PROCLITICS: dict[str, str] = {
    "l'": 'l', "d'": 'd', "n'": 'n', "s'": 's',
    "t'": 't', "m'": 'm', "c'": 's', "j'": 'ʒ',
    "qu'": 'k', "jusqu'": 'ʒysk', "lorsqu'": 'lɔʁsk', "puisqu'": 'pɥisk',
    "quelqu'": 'kɛlk',
}

_FR_EXCEPTIONS: dict[str, str] = {
    'a': 'a', 'à': 'a', 'ai': 'e', 'au': 'o',
    'aux': 'o', "aujourd'hui": 'oʒuʁdɥi', 'beaucoup': 'boku', 'bien': 'bjɛ̃',
    'ce': 'sə', 'ces': 'se', 'cette': 'sɛt', 'clé': 'kle',
    'clef': 'kle', 'clefs': 'kle', 'client': 'klijɑ̃', 'cœur': 'kœʁ', 'coeur': 'kœʁ',
    'comme': 'kɔm', 'dans': 'dɑ̃', 'de': 'də', 'des': 'de',
    'deux': 'dø', 'dix': 'dis', 'donc': 'dɔ̃k', 'du': 'dy',
    'eau': 'o', 'eaux': 'o', 'elle': 'ɛl', 'elles': 'ɛl',
    'en': 'ɑ̃', 'es': 'ɛ', 'est': 'ɛ', 'et': 'e',
    'été': 'ete', 'être': 'ɛtʁ', 'femme': 'fam', 'femmes': 'fam',
    'fils': 'fis', 'gens': 'ʒɑ̃', 'heure': 'œʁ', 'heures': 'œʁ',
    'hier': 'jɛʁ', 'homme': 'ɔm', 'hommes': 'ɔm', 'huit': 'ɥit',
    'il': 'il', 'ils': 'il', 'impatient': 'ɛ̃pasjɑ̃', 'je': 'ʒə', 'la': 'la',
    'là': 'la', 'le': 'lə', 'les': 'le', 'leur': 'lœʁ',
    'leurs': 'lœʁ', 'lui': 'lɥi', 'ma': 'ma', 'mais': 'mɛ',
    'me': 'mə', 'mer': 'mɛʁ', 'mes': 'me', 'mille': 'mil',
    'moi': 'mwa', 'mon': 'mɔ̃', 'monsieur': 'məsjø', 'ne': 'nə',
    'neuf': 'nœf', 'non': 'nɔ̃', 'nos': 'no', 'nous': 'nu',
    'nuit': 'nɥi', 'œil': 'œj', 'oeil': 'œj', 'on': 'ɔ̃',
    'ont': 'ɔ̃', 'ou': 'u', 'où': 'u', 'oui': 'wi',
    'par': 'paʁ', 'pas': 'pa', 'patient': 'pasjɑ̃', 'pays': 'pei', 'peu': 'pø',
    'plus': 'ply', 'pour': 'puʁ', 'puis': 'pɥi', 'quand': 'kɑ̃',
    'que': 'kə', 'quel': 'kɛl', 'quelle': 'kɛl', 'qui': 'ki', 'quotient': 'kɔsjɑ̃',
    'rien': 'ʁjɛ̃', 'sa': 'sa', 'sans': 'sɑ̃', 'se': 'sə',
    'seconde': 'səɡɔ̃d', 'sept': 'sɛt', 'ses': 'se', 'si': 'si',
    'six': 'sis', 'sœur': 'sœʁ', 'soeur': 'sœʁ', 'soi': 'swa',
    'son': 'sɔ̃', 'sont': 'sɔ̃', 'sous': 'su', 'suis': 'sɥi',
    'sur': 'syʁ', 'ta': 'ta', 'te': 'tə', 'temps': 'tɑ̃',
    'tes': 'te', 'toi': 'twa', 'ton': 'tɔ̃', 'toujours': 'tuʒuʁ',
    'tous': 'tu', 'tout': 'tu', 'toute': 'tut', 'toutes': 'tut',
    'tranquille': 'tʁɑ̃kil', 'très': 'tʁɛ', 'trois': 'tʁwa', 'trop': 'tʁo',
    'tu': 'ty', 'un': 'œ̃', 'une': 'yn', 'vers': 'vɛʁ',
    'ville': 'vil', 'villes': 'vil', 'vingt': 'vɛ̃', 'voir': 'vwaʁ',
    'vos': 'vo', 'vous': 'vu', 'y': 'i', 'yeux': 'jø',
}

_FR_LATERAL_ILL_WORDS = frozenset({
    "ville", "villes", "village", "villages", "mille", "million", "millions",
    "milliard", "milliards", "tranquille", "tranquilles", "tranquillement",
    "lille", "osciller", "distiller",
})

# Polysyllabic non-verb words ending in -ent (not -ment) where final -ent is
# pronounced /ɑ̃/ rather than being the silent 3rd-person plural verb ending.
_FR_PRONOUNCED_ENT_WORDS = frozenset({
    "absent", "accent", "accident", "adjacent", "adolescent", "agent", "ardent",
    "argent", "client", "clément", "cohérent", "compétent", "conscient",
    "conséquent", "content", "continent", "contingent", "couvent", "décent",
    "détergent", "différent", "diligent", "divergent", "efficient", "éloquent",
    "éminent", "évident", "excellent", "exigent", "fréquent", "imminent",
    "impatient", "imprudent", "incident", "incompétent", "inconscient",
    "inconvénient", "indifférent", "indulgent", "ingrédient", "inhérent",
    "innocent", "insolent", "intelligent", "latent", "laurent", "mécontent",
    "négligent", "omnipotent", "opulent", "orient", "parent", "patient",
    "permanent", "pertinent", "polyvalent", "précédent", "présent",
    "président", "proéminent", "prudent", "quotient", "récent", "récurrent",
    "résident", "résilient", "sergent", "serpent", "souvent", "strident",
    "subséquent", "talent", "torrent", "transparent", "turbulent", "urgent",
    "véhément", "vincent", "violent",
})

# Common 3rd-person plural verbs ending in -ment where -ent is silent.
_FR_SILENT_MENT_VERBS = frozenset({
    "aiment", "allument", "assument", "calment", "confirment", "consomment",
    "dorment", "estiment", "expriment", "ferment", "forment", "fument",
    "impriment", "informent", "nomment", "résument", "suppriment", "transforment",
})


def _is_fr_nasal_boundary(word: str, after_nasal_idx: int) -> bool:
    """Return True when ``n``/``m`` at ``after_nasal_idx - 1`` nasalizes the preceding vowel."""
    if after_nasal_idx >= len(word):
        return True
    nxt = word[after_nasal_idx]
    if nxt in _FR_VOWELS or nxt in ("n", "m", "h"):
        return False
    return True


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

        # Final silent -e / -es (for polysyllabic words)
        if rem == "e" and i > 0 and len(out) >= 1:
            break
        if rem == "es" and i > 0 and len(out) >= 1:
            break
        # Final -aient: imperfect/conditional 3rd-person plural verb ending -> /ɛ/
        if rem == "aient":
            out.append("ɛ")
            break
        # Final -ment: adverbial/nominal -ment -> mɑ̃ (except common -ment 3pl verbs)
        if rem == "ment" and i > 0 and word not in _FR_SILENT_MENT_VERBS:
            out.append("mɑ̃")
            break
        # Final -ient: -tient/-vient fall through to ien -> jɛ̃; pronounced nouns -> jɑ̃;
        # -ier 3rd-person plural verbs (étudient, crient, oublient) -> /i/
        if rem == "ient" and i > 0 and not word.endswith(("tient", "vient")):
            if word in _FR_PRONOUNCED_ENT_WORDS:
                out.append("jɑ̃")
            else:
                out.append("i")
            break
        # Final -ent: silent 3rd-person plural verbal ending in polysyllabic words
        # (monosyllables like cent/vent/lent/dent have no preceding vowel and stay /ɑ̃/;
        # non-verb nouns/adjectives/adverbs in _FR_PRONOUNCED_ENT_WORDS stay /ɑ̃/).
        if (
            rem == "ent"
            and i > 0
            and any(c in _FR_VOWELS for c in word[:i])
            and word not in _FR_PRONOUNCED_ENT_WORDS
        ):
            break
        if rem == "er" and i >= 2 and n >= 4:
            out.append("e")
            break
        if rem == "ez" and i >= 1:
            out.append("e")
            break
        if rem == "et" and i >= 2:
            out.append("ɛ")
            break

        # Trigraphs & special sequences
        if rem.startswith("eaux"):
            out.append("o")
            i += 4
            continue
        if rem.startswith("eau"):
            out.append("o")
            i += 3
            continue
        if rem.startswith("oin") and _is_fr_nasal_boundary(word, i + 3):
            out.append("wɛ̃")
            i += 3
            continue
        if rem.startswith("ien") and _is_fr_nasal_boundary(word, i + 3):
            out.append("jɛ̃")
            i += 3
            continue
        if rem.startswith(("ain", "aim", "ein", "eim")) and _is_fr_nasal_boundary(word, i + 3):
            out.append("ɛ̃")
            i += 3
            continue
        if rem.startswith("œu"):
            # Closed ø before silent/end, open œ before pronounced consonant
            out.append("ø" if i + 3 >= n or word[i + 3] in _FR_SILENT_FINAL else "œ")
            i += 2
            continue
        if rem.startswith("aill"):
            out.append("aj")
            i += 4
            continue
        if rem.startswith("eill"):
            out.append("ɛj")
            i += 4
            continue
        if rem.startswith(("euill", "œill")):
            out.append("œj")
            i += 5 if rem.startswith("euill") else 4
            continue
        if rem.startswith("ouill"):
            out.append("uj")
            i += 5
            continue
        if rem.startswith("ill") and word not in _FR_LATERAL_ILL_WORDS and i > 0:
            out.append("ij" if prev not in _FR_VOWELS else "j")
            i += 3
            continue
        if rem.startswith("ail") and (i + 3 == n or word[i + 3] == "s"):
            out.append("aj")
            i += 3
            continue
        if rem.startswith("eil") and (i + 3 == n or word[i + 3] == "s"):
            out.append("ɛj")
            i += 3
            continue
        if rem.startswith("euil") and (i + 4 == n or word[i + 4] == "s"):
            out.append("œj")
            i += 4
            continue
        if rem.startswith("tion") and i > 0 and prev != "s":
            out.append("sjɔ̃")
            i += 4
            continue
        if rem.startswith("tiel") and i > 0 and prev != "s":
            out.append("sjɛl")
            i += 4
            continue
        if rem.startswith("tieux") and i > 0 and prev != "s":
            out.append("sjø")
            i += 5
            continue

        # Consonant digraphs
        if rem.startswith("ch"):
            out.append("ʃ")
            i += 2
            continue
        if rem.startswith("ph"):
            out.append("f")
            i += 2
            continue
        if rem.startswith("gn"):
            out.append("ɲ")
            i += 2
            continue
        if rem.startswith("th"):
            out.append("t")
            i += 2
            continue
        if rem.startswith("qu"):
            out.append("k")
            i += 2
            continue
        if rem.startswith("gu") and i + 2 < n and word[i + 2] in _FR_FRONT_VOWELS:
            out.append("ɡ")
            i += 2
            continue
        if rem.startswith("ge") and i + 2 < n and word[i + 2] in ("a", "à", "â", "o", "ô"):
            out.append("ʒ")
            i += 2
            continue
        if rem.startswith("cc") and i + 2 < n and word[i + 2] in _FR_FRONT_VOWELS:
            out.append("ks")
            i += 2
            continue
        if rem.startswith("sc") and i + 2 < n and word[i + 2] in _FR_FRONT_VOWELS:
            out.append("s")
            i += 2
            continue

        # Nasal vowel digraphs
        if rem.startswith(("an", "am", "en", "em")) and _is_fr_nasal_boundary(word, i + 2):
            out.append("ɑ̃")
            i += 2
            continue
        if rem.startswith(("in", "im", "yn", "ym")) and _is_fr_nasal_boundary(word, i + 2):
            out.append("ɛ̃")
            i += 2
            continue
        if rem.startswith(("on", "om")) and _is_fr_nasal_boundary(word, i + 2):
            out.append("ɔ̃")
            i += 2
            continue
        if rem.startswith(("un", "um")) and _is_fr_nasal_boundary(word, i + 2):
            out.append("œ̃")
            i += 2
            continue

        # Oral vowel digraphs
        if rem.startswith(("au", "aux")):
            out.append("o")
            i += 3 if rem.startswith("aux") else 2
            continue
        if rem.startswith(("ou", "où", "oû")):
            out.append("u")
            i += 2
            continue
        if rem.startswith(("oi", "oî")):
            out.append("wa")
            i += 2
            continue
        if rem.startswith(("ai", "aî", "ei", "eî")):
            out.append("ɛ")
            i += 2
            continue
        if rem.startswith(("eu", "eû")):
            # Closed ø at word end or before z/silent final; open œ before r/l/f/etc.
            after = word[i + 2] if i + 2 < n else ""
            out.append("ø" if (not after or after in _FR_SILENT_FINAL) else "œ")
            i += 2
            continue
        if rem.startswith("ui"):
            out.append("ɥi")
            i += 2
            continue

        # Double consonants (collapse to single phoneme)
        if nxt == ch and ch not in _FR_VOWELS:
            if ch == "s":
                out.append("s")
            elif ch == "r":
                out.append("ʁ")
            elif ch == "c":
                out.append("k")
            elif ch == "g":
                out.append("ɡ")
            else:
                out.append(ch)
            i += 2
            continue

        # Silent final consonants (d, g, p, s, t, x, z)
        if i == n - 1 and ch in _FR_SILENT_FINAL:
            break

        # Single characters
        if ch == "h":
            i += 1
            continue
        if ch in ("é",):
            out.append("e")
        elif ch in ("è", "ê", "ë"):
            out.append("ɛ")
        elif ch in ("a", "à", "â", "ä"):
            out.append("a")
        elif ch == "æ":
            out.append("e")
        elif ch == "œ":
            out.append("œ")
        elif ch in ("ô",):
            out.append("o")
        elif ch in ("o", "ö"):
            # Open ɔ in closed syllable, closed o in open/final
            out.append("o" if (i == n - 1 or (i + 1 < n and word[i + 1] in _FR_SILENT_FINAL and i + 2 == n)) else "ɔ")
        elif ch in ("i", "î", "ï"):
            if nxt in _FR_VOWELS and nxt != "e":
                out.append("j")
            else:
                out.append("i")
        elif ch in ("u", "û", "ù", "ü"):
            out.append("y")
        elif ch in ("y", "ÿ"):
            if prev in _FR_VOWELS or nxt in _FR_VOWELS:
                out.append("j")
            else:
                out.append("i")
        elif ch == "e":
            # Open ɛ before two consonants or final pronounced consonant; ə otherwise
            if i + 2 < n and word[i + 1] not in _FR_VOWELS and word[i + 2] not in _FR_VOWELS:
                out.append("ɛ")
            elif i + 1 == n - 1 and word[i + 1] not in _FR_VOWELS and word[i + 1] not in _FR_SILENT_FINAL:
                out.append("ɛ")
            else:
                out.append("ə")
        elif ch == "ç":
            out.append("s")
        elif ch == "c":
            out.append("s" if nxt in _FR_FRONT_VOWELS else "k")
        elif ch == "g":
            out.append("ʒ" if nxt in _FR_FRONT_VOWELS else "ɡ")
        elif ch == "j":
            out.append("ʒ")
        elif ch == "r":
            out.append("ʁ")
        elif ch == "s":
            if prev in _FR_VOWELS and nxt in _FR_VOWELS:
                out.append("z")
            else:
                out.append("s")
        elif ch == "x":
            if i == 1 and prev == "e" and nxt in _FR_VOWELS:
                out.append("ɡz")
            else:
                out.append("ks")
        elif ch == "q":
            out.append("k")
        elif ch == "w":
            out.append("w")
        else:
            out.append(ch)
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


def french_to_ipa(text: str | None) -> str | None:
    """Transcribe a French word or phrase into broad phonemic IPA ``/.../``.

    Returns ``None`` if ``text`` is empty, contains no transcribable French
    words, or contains non-Latin script characters.
    """
    if not text or not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFC", text).strip()
    if not normalized or _FR_NON_LATIN_RE.search(normalized):
        return None
    words = _FR_WORD_RE.findall(normalized.lower())
    if not words:
        return None
    transcribed = [t for w in words if (t := _transcribe_french_word(w))]
    from .phonetics import normalize_ipa
    return normalize_ipa(f"/{' '.join(transcribed)}/") if transcribed else None



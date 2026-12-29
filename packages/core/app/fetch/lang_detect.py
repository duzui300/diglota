"""Pure-Python script and function-word content language detector.

Detects Diglota's 11 built-in languages (en, es, fr, de, it, pt, ru, ar, ja,
ko, zh) offline with zero third-party dependencies, reusing the Unicode script
predicates in ``app.languages.scripts``.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from ..languages.scripts import is_pure_kana, script_predicate

SUPPORTED_LANGS: frozenset[str] = frozenset(
    {"en", "es", "fr", "de", "it", "pt", "ru", "ar", "ja", "ko", "zh"}
)

MAX_SAMPLE_CHARS = 4000

_MIN_CJK_CHARS = 12
_MIN_NON_LATIN_CHARS = 20
_MIN_LATIN_CHARS = 30
_MIN_LATIN_WORDS = 6
_MIN_LATIN_HITS = 4
_MIN_LATIN_DENSITY = 0.20
_MIN_LATIN_MARGIN = 0.25

_HIGH_CONF_CJK_CHARS = 25
_HIGH_CONF_NON_LATIN_CHARS = 40
_HIGH_CONF_LATIN_WORDS = 15
_HIGH_CONF_LATIN_DENSITY = 0.30
_HIGH_CONF_LATIN_MARGIN = 0.40

_IS_CJK = script_predicate("cjk")
_IS_HANGUL = script_predicate("hangul")
_IS_CYRILLIC = script_predicate("cyrillic")
_IS_ARABIC = script_predicate("arabic")
_IS_LATIN = script_predicate("latin")

_NON_RUSSIAN_CYRILLIC = frozenset("їєґіђјљњћџқғүұөәһў")
_NON_ARABIC_PERSO_URDU = frozenset("پچژگٹڈڑںےھکگی")
_FOREIGN_LATIN_DIACRITICS = frozenset(
    "łąęśźżćńğşıčřěůőűășțåøđơưệộảắằẳẵặấầẩẫậẻẽếềểễệỉĩỏốồổỗộớờởỡợủũứừửữựỳỷỹ"
)

_APOSTROPHE_TRANSLATION: dict[int, int] = str.maketrans("\u2019\u2018\u02bc", "'''")
_LATIN_WORD_RE = re.compile(r"[A-Za-z\u00c0-\u024f\u1e00-\u1eff]+(?:'[A-Za-z\u00c0-\u024f\u1e00-\u1eff]+)?")
_PRIMARY_SUBTAG_RE = re.compile(r"^[A-Za-z]{2,3}")

# Distinctive function words (weight 2.0) and shared/secondary function words (weight 1.0).
_STRONG_WORDS: dict[str, frozenset[str]] = {
    "en": frozenset({
        "the", "and", "that", "for", "with", "this", "from", "have", "are", "was",
        "were", "been", "will", "would", "which", "their", "about", "into", "they",
        "not", "but", "you", "your", "can", "has", "had", "its", "our", "more",
        "than", "when", "what", "who", "all", "also", "only", "other", "such",
        "these", "those", "because", "through", "between", "during", "without",
        "however", "while", "where", "there", "here", "after", "before", "could",
        "should", "each", "many", "most", "some", "them", "then", "does", "did",
    }),
    "es": frozenset({
        "los", "las", "del", "por", "pero", "más", "sus", "está", "están",
        "también", "sobre", "cuando", "donde", "desde", "hasta", "hacia", "según",
        "sin", "muy", "puede", "pueden", "tiene", "tienen", "fueron", "sido",
        "hacer", "aunque", "mientras", "después", "años", "estos", "estas",
        "unos", "unas", "hay", "era", "al", "el", "y", "ese", "esa", "esos",
        "esas", "otros", "otras", "otro", "otra", "todos", "todas", "todo", "toda",
        "cual", "quien", "quienes", "nuestro", "nuestra", "sino", "además",
    }),
    "fr": frozenset({
        "les", "des", "dans", "pour", "avec", "sur", "pas", "plus", "par", "mais",
        "aux", "est", "sont", "être", "avoir", "fait", "cette", "ces", "tout",
        "tous", "toute", "toutes", "aussi", "nous", "vous", "ils", "elles", "leur",
        "leurs", "dont", "où", "très", "peut", "peuvent", "après", "avant", "sans",
        "sous", "chez", "donc", "encore", "même", "bien", "alors", "depuis",
        "pendant", "ainsi", "autre", "autres", "du", "au", "et", "c'est", "n'est",
        "d'un", "d'une", "qu'il", "qu'elle", "l'on", "quel", "quelle", "cet",
    }),
    "de": frozenset({
        "der", "die", "das", "und", "den", "dem", "ein", "eine", "einer", "einem",
        "einen", "eines", "ist", "sind", "war", "waren", "wird", "werden", "wurde",
        "wurden", "nicht", "auch", "sich", "mit", "auf", "für", "von", "aus",
        "bei", "nach", "über", "unter", "durch", "gegen", "ohne", "oder", "aber",
        "wenn", "dass", "weil", "wie", "noch", "nur", "schon", "mehr", "sehr",
        "kann", "können", "hat", "haben", "hatte", "sein", "seine", "seiner",
        "ihre", "ihrer", "dieser", "diese", "dieses", "zum", "zur", "vom", "beim",
        "wir", "sie", "ich", "man", "als", "bis", "im", "am", "um",
    }),
    "it": frozenset({
        "gli", "della", "delle", "dello", "degli", "dei", "nel", "nella", "nelle",
        "nello", "negli", "nei", "dal", "dalla", "dalle", "dallo", "dagli", "dai",
        "sul", "sulla", "sulle", "sullo", "sugli", "sui", "che", "non", "sono",
        "essere", "stato", "stata", "stati", "state", "anche", "più", "molto",
        "tutto", "tutti", "tutta", "tutte", "questo", "questa", "questi", "queste",
        "quello", "quella", "quelli", "quelle", "perché", "mentre", "dopo", "prima",
        "senza", "verso", "attraverso", "tra", "fra", "cui", "suo", "sua", "suoi",
        "sue", "loro", "può", "possono", "hanno", "aveva", "fatto", "fare", "ogni",
        "altro", "altra", "altri", "altre", "il", "lo", "ed", "all", "dell",
        "nell", "sull", "dall",
    }),
    "pt": frozenset({
        "os", "as", "dos", "das", "uma", "uns", "umas", "não", "mais", "mas",
        "foi", "foram", "são", "está", "estão", "também", "até", "sem", "muito",
        "muita", "muitos", "muitas", "pode", "podem", "tem", "têm", "tinha",
        "fazer", "feito", "embora", "enquanto", "depois", "anos", "isso", "isto",
        "tudo", "outro", "outros", "outra", "outras", "pelo", "pela", "pelos",
        "pelas", "num", "numa", "aos", "às", "ao", "à", "nos", "nas", "do", "da",
        "em", "um", "você", "eles", "elas", "seu", "sua", "seus", "suas", "já",
        "ainda", "só", "bem", "essa", "esse", "essas", "esses", "esta", "este",
    }),
}

_COMMON_WORDS: dict[str, frozenset[str]] = {
    "en": frozenset({"a", "an", "in", "on", "to", "of", "is", "it", "be", "as", "at", "by", "or", "if", "we", "he", "no"}),
    "es": frozenset({"de", "la", "en", "a", "que", "un", "una", "con", "para", "como", "se", "su", "es", "no", "o", "lo", "le", "me", "te", "si", "entre", "antes", "porque", "este", "esta", "uno", "son", "ser"}),
    "fr": frozenset({"de", "la", "le", "en", "a", "à", "un", "une", "que", "qui", "se", "sa", "son", "ne", "ou", "on", "je", "tu", "il", "elle", "ce", "si", "comme", "entre"}),
    "de": frozenset({"in", "zu", "es", "er", "so", "an", "des", "da", "ob", "wo", "ab"}),
    "it": frozenset({"di", "la", "le", "in", "a", "e", "o", "un", "una", "per", "con", "da", "su", "si", "se", "ci", "vi", "ne", "come", "quando", "dove", "al", "alla", "alle", "allo", "agli", "ai"}),
    "pt": frozenset({"de", "a", "o", "e", "ou", "que", "em", "no", "na", "para", "com", "por", "como", "se", "sobre", "entre", "quando", "onde", "desde", "antes", "porque", "todo", "todos", "toda", "todas", "ser", "era", "é"}),
}

_ELISION_PREFIXES: dict[str, frozenset[str]] = {
    "fr": frozenset({"l", "d", "c", "n", "s", "j", "m", "t", "qu", "jusqu", "lorsqu", "puisqu"}),
    "it": frozenset({"l", "d", "un", "all", "dell", "nell", "sull", "dall", "quest", "quell", "c"}),
}

_DIACRITIC_WEIGHTS: dict[str, dict[str, float]] = {
    "de": {"ß": 2.5, "ä": 0.9, "ö": 0.9, "ü": 0.7},
    "pt": {"ã": 2.4, "õ": 2.4, "ç": 0.7, "ê": 0.5, "ô": 0.5, "á": 0.25, "é": 0.25, "í": 0.25, "ó": 0.25, "ú": 0.25, "à": 0.35},
    "es": {"ñ": 2.5, "¿": 2.5, "¡": 2.5, "á": 0.3, "é": 0.3, "í": 0.3, "ó": 0.3, "ú": 0.3},
    "fr": {"œ": 2.5, "æ": 1.5, "ç": 0.7, "ê": 0.5, "î": 0.6, "ô": 0.4, "û": 0.7, "è": 0.6, "à": 0.35, "é": 0.4, "ù": 0.5, "ë": 0.5, "ï": 0.5},
    "it": {"ì": 1.2, "ò": 1.2, "ù": 1.0, "è": 0.6, "à": 0.35, "é": 0.25},
    "en": {},
}

_LATIN_LANGS = ("en", "es", "fr", "de", "it", "pt")


def _build_word_weights() -> dict[str, tuple[tuple[str, float], ...]]:
    merged: dict[str, list[tuple[str, float]]] = {}
    for lang in _LATIN_LANGS:
        for word in _STRONG_WORDS[lang]:
            merged.setdefault(word, []).append((lang, 2.0))
        for word in _COMMON_WORDS[lang]:
            if word not in _STRONG_WORDS[lang]:
                merged.setdefault(word, []).append((lang, 1.0))
    return {word: tuple(entries) for word, entries in merged.items()}


def _build_elision_weights() -> dict[str, tuple[str, ...]]:
    merged: dict[str, list[str]] = {}
    for lang, prefixes in _ELISION_PREFIXES.items():
        for prefix in prefixes:
            merged.setdefault(prefix, []).append(lang)
    return {prefix: tuple(langs) for prefix, langs in merged.items()}


_WORD_WEIGHTS: dict[str, tuple[tuple[str, float], ...]] = _build_word_weights()
_ELISION_WEIGHTS: dict[str, tuple[str, ...]] = _build_elision_weights()


@dataclass(frozen=True, slots=True)
class LangDetection:
    """Result of content-based language detection."""

    lang: str
    confidence: float
    script: str
    is_high_confidence: bool


@dataclass(frozen=True, slots=True)
class _ScriptCounts:
    cjk: int
    kana: int
    hangul: int
    cyrillic: int
    arabic: int
    latin: int
    other_alpha: int
    non_russian_cyr: int
    non_arabic_ar: int
    foreign_latin: int

    @property
    def total(self) -> int:
        return self.cjk + self.kana + self.hangul + self.cyrillic + self.arabic + self.latin + self.other_alpha


def primary_lang_subtag(lang: str | None) -> str:
    """Extract the normalized primary BCP-47 language subtag (e.g. 'es-MX' -> 'es')."""
    if not lang:
        return ""
    cleaned = lang.strip().split(",")[0].strip().replace("_", "-")
    match = _PRIMARY_SUBTAG_RE.match(cleaned)
    return match.group(0).lower() if match else ""


def _count_scripts(char_counts: Counter[str]) -> _ScriptCounts:
    cjk = kana = hangul = cyrillic = arabic = latin = other_alpha = 0
    non_russian_cyr = non_arabic_ar = foreign_latin = 0

    for ch, count in char_counts.items():
        if _IS_LATIN(ch):
            latin += count
            if ch.lower() in _FOREIGN_LATIN_DIACRITICS:
                foreign_latin += count
        elif is_pure_kana(ch):
            kana += count
        elif _IS_CJK(ch):
            cjk += count
        elif _IS_HANGUL(ch):
            hangul += count
        elif _IS_CYRILLIC(ch):
            cyrillic += count
            if ch.lower() in _NON_RUSSIAN_CYRILLIC:
                non_russian_cyr += count
        elif _IS_ARABIC(ch):
            arabic += count
            if ch in _NON_ARABIC_PERSO_URDU:
                non_arabic_ar += count
        elif ch.isalpha():
            other_alpha += count

    return _ScriptCounts(
        cjk=cjk,
        kana=kana,
        hangul=hangul,
        cyrillic=cyrillic,
        arabic=arabic,
        latin=latin,
        other_alpha=other_alpha,
        non_russian_cyr=non_russian_cyr,
        non_arabic_ar=non_arabic_ar,
        foreign_latin=foreign_latin,
    )


def _detect_cjk_family(counts: _ScriptCounts, total: int) -> LangDetection | None:
    ja_chars = counts.kana + counts.cjk
    if counts.kana >= 3 and ja_chars >= _MIN_CJK_CHARS:
        ja_ratio = ja_chars / total
        if ja_ratio >= 0.45 and counts.kana / ja_chars >= 0.04:
            high = ja_chars >= _HIGH_CONF_CJK_CHARS and ja_ratio >= 0.65
            return LangDetection("ja", round(min(1.0, ja_ratio), 3), "kana", high)

    if counts.cjk >= _MIN_CJK_CHARS and counts.cjk / total >= 0.55:
        zh_ratio = counts.cjk / total
        high = counts.cjk >= _HIGH_CONF_CJK_CHARS and zh_ratio >= 0.70
        return LangDetection("zh", round(min(1.0, zh_ratio), 3), "cjk", high)

    if counts.hangul >= _MIN_CJK_CHARS and counts.hangul / total >= 0.40 and (counts.hangul + counts.cjk) / total >= 0.50:
        ko_ratio = counts.hangul / total
        high = counts.hangul >= _HIGH_CONF_CJK_CHARS and ko_ratio >= 0.65
        return LangDetection("ko", round(min(1.0, ko_ratio), 3), "hangul", high)

    return None


def _detect_cyrillic_or_arabic(counts: _ScriptCounts, total: int) -> LangDetection | None:
    if counts.cyrillic >= _MIN_NON_LATIN_CHARS and counts.cyrillic / total >= 0.55:
        if counts.non_russian_cyr >= 2 or counts.non_russian_cyr / counts.cyrillic > 0.015:
            return None
        ru_ratio = counts.cyrillic / total
        high = counts.cyrillic >= _HIGH_CONF_NON_LATIN_CHARS and ru_ratio >= 0.75
        return LangDetection("ru", round(min(1.0, ru_ratio), 3), "cyrillic", high)

    if counts.arabic >= _MIN_NON_LATIN_CHARS and counts.arabic / total >= 0.55:
        if counts.non_arabic_ar >= 2 or counts.non_arabic_ar / counts.arabic > 0.015:
            return None
        ar_ratio = counts.arabic / total
        high = counts.arabic >= _HIGH_CONF_NON_LATIN_CHARS and ar_ratio >= 0.75
        return LangDetection("ar", round(min(1.0, ar_ratio), 3), "arabic", high)

    return None


def _detect_non_latin(counts: _ScriptCounts) -> LangDetection | None:
    total = counts.total
    if total == 0 or counts.other_alpha / total >= 0.30:
        return None
    return _detect_cjk_family(counts, total) or _detect_cyrillic_or_arabic(counts, total)


def _score_latin_words(
    token_counts: Counter[str],
    lower_char_counts: Counter[str],
) -> tuple[dict[str, float], dict[str, int]]:
    scores: dict[str, float] = {lang: 0.0 for lang in _LATIN_LANGS}
    hits: dict[str, int] = {lang: 0 for lang in _LATIN_LANGS}

    for token, count in token_counts.items():
        if "'" in token:
            prefix, rest = token.split("'", 1)
            elision_langs = _ELISION_WEIGHTS.get(prefix)
            if elision_langs:
                for lang in elision_langs:
                    scores[lang] += 1.6 * count
                    hits[lang] += count
            check_tokens = (token, rest) if rest else (token,)
        else:
            check_tokens = (token,)

        for sub in check_tokens:
            entries = _WORD_WEIGHTS.get(sub)
            if entries:
                for lang, weight in entries:
                    scores[lang] += weight * count
                    hits[lang] += count

    for lang, weights in _DIACRITIC_WEIGHTS.items():
        for ch, weight in weights.items():
            ch_count = lower_char_counts.get(ch, 0)
            if ch_count:
                scores[lang] += weight * ch_count

    return scores, hits


def _detect_latin(sample: str, counts: _ScriptCounts) -> LangDetection | None:
    if counts.latin < _MIN_LATIN_CHARS or counts.latin / counts.total < 0.55:
        return None
    if counts.foreign_latin >= 2 and counts.foreign_latin / counts.latin >= 0.01:
        return None

    lower_sample = sample.lower().translate(_APOSTROPHE_TRANSLATION)
    tokens = _LATIN_WORD_RE.findall(lower_sample)
    word_count = len(tokens)
    if word_count < _MIN_LATIN_WORDS:
        return None

    scores, hits = _score_latin_words(Counter(tokens), Counter(lower_sample))
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    best_lang, best_score = ranked[0]
    second_score = ranked[1][1]

    if best_score <= 0 or hits[best_lang] < _MIN_LATIN_HITS:
        return None

    density = best_score / word_count
    margin = (best_score - second_score) / best_score
    if density < _MIN_LATIN_DENSITY or margin < _MIN_LATIN_MARGIN:
        return None

    confidence = round(min(1.0, (margin * 0.65) + min(1.0, density / 0.65) * 0.35), 3)
    high = (
        word_count >= _HIGH_CONF_LATIN_WORDS
        and density >= _HIGH_CONF_LATIN_DENSITY
        and margin >= _HIGH_CONF_LATIN_MARGIN
    )
    return LangDetection(best_lang, confidence, "latin", high)


def detect_language_detail(text: str) -> LangDetection | None:
    """Detect one of Diglota's 11 built-in languages with confidence metadata."""
    if not text or not text.strip():
        return None
    sample = text[:MAX_SAMPLE_CHARS]
    counts = _count_scripts(Counter(sample))
    if counts.total == 0:
        return None

    non_latin = _detect_non_latin(counts)
    if non_latin is not None:
        return non_latin

    return _detect_latin(sample, counts)


def detect_language(text: str) -> str | None:
    """Detect the primary language subtag for ``text``, or ``None`` if uncertain."""
    result = detect_language_detail(text)
    return result.lang if result is not None else None


def detect_blocks_language(
    blocks: list[dict[str, str]],
    *,
    title: str | None = None,
) -> LangDetection | None:
    """Detect language from normalized article blocks (bounded to ``MAX_SAMPLE_CHARS``)."""
    parts: list[str] = []
    total_len = 0

    for block in blocks:
        if block.get("kind") != "p":
            continue
        text = block.get("text", "").strip()
        if not text:
            continue
        parts.append(text)
        total_len += len(text) + 1
        if total_len >= MAX_SAMPLE_CHARS:
            break

    if total_len < 120 and title and title.strip():
        parts.insert(0, title.strip())

    if not parts:
        return None
    return detect_language_detail("\n".join(parts))


def resolve_declared_lang(
    declared_lang: str | None,
    blocks: list[dict[str, str]],
    *,
    title: str | None = None,
) -> str | None:
    """Combine declared HTML metadata language with content detection.

    - When no metadata language is declared, falls back to content detection.
    - When metadata agrees with content detection (or content is inconclusive),
      preserves the declared tag (e.g. ``es-MX``).
    - When content detection reaches high confidence in a different supported
      language, overrides the contradictory metadata tag.
    """
    detected = detect_blocks_language(blocks, title=title)
    if not declared_lang:
        return detected.lang if detected is not None else None

    if detected is None:
        return declared_lang

    declared_primary = primary_lang_subtag(declared_lang)
    if detected.lang == declared_primary:
        return declared_lang

    if detected.is_high_confidence:
        return detected.lang

    return declared_lang

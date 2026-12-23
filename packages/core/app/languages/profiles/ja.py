"""Japanese language profile (``ja``)."""

from __future__ import annotations

import re
import unicodedata

from ..types import LanguageProfile, ReadingAid

# Kanji stem + okurigana (breaking at standalone particles so nouns and particles
# stay separate), Katakana runs, and short Hiragana runs for unspaced prose.
_JA_PARTICLE_BREAK = r"はをにへのもやでとが"
JA_WORD_PATTERN = (
    rf"[\u4e00-\u9fff\u3400-\u4dbf\u3005]+(?:(?![{_JA_PARTICLE_BREAK}])[\u3040-\u309f]){{0,5}}"
    r"|[\u30a0-\u30ff\u30fc]+"
    r"|[\u3040-\u309f\u30fc]{1,3}"
)
_JA_TOKEN_RE = re.compile(JA_WORD_PATTERN)
_JA_KANJI_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\u3005]")

# Ordered longest-first so compound auxiliary endings strip before shorter suffixes.
_JA_CONJUGATION_SUFFIXES = (
    "ませんでした",
    "ていました",
    "でいました",
    "なかったら",
    "ています",
    "でいます",
    "なかった",
    "んでいる",
    "んでいて",
    "ました",
    "ません",
    "ている",
    "でいる",
    "ていて",
    "でいて",
    "だった",
    "でした",
    "ければ",
    "かった",
    "られる",
    "させる",
    "られた",
    "させた",
    "しない",
    "します",
    "くない",
    "ます",
    "ない",
    "なく",
    "たい",
    "たく",
    "った",
    "って",
    "いた",
    "いて",
    "いだ",
    "いで",
    "んだ",
    "んで",
    "した",
    "して",
    "れた",
    "せた",
    "だっ",
    "です",
)

_JA_SHORT_ENDINGS = (
    "だ", "た", "て", "る", "く", "ぐ", "す", "つ", "ぬ", "ぶ", "む", "う", "い",
)


def japanese_tokenize(text: str) -> list[str]:
    """Dependency-free Japanese kanji+okurigana tokenizer for unspaced prose."""
    return _JA_TOKEN_RE.findall(text or "")


def japanese_stem(word: str) -> str:
    """Pure-Python rule-based Japanese de-conjugation stemmer."""
    raw = unicodedata.normalize("NFKC", (word or "").strip())
    if not raw:
        return ""
    tokens = japanese_tokenize(raw)
    if tokens:
        kanji_tokens = [tok for tok in tokens if _JA_KANJI_RE.search(tok)]
        text = max(kanji_tokens, key=len) if kanji_tokens else max(tokens, key=len)
    else:
        text = raw

    if len(text) <= 1:
        return text

    for suffix in _JA_CONJUGATION_SUFFIXES:
        if text.endswith(suffix):
            candidate = text[: -len(suffix)]
            if candidate and (_JA_KANJI_RE.search(candidate) or len(candidate) >= 2):
                return candidate

    for suffix in _JA_SHORT_ENDINGS:
        if text.endswith(suffix):
            candidate = text[: -len(suffix)]
            if candidate and (_JA_KANJI_RE.search(candidate) or len(candidate) >= 2):
                return candidate

    return text


_JA_STEM_RULES = {
    "normalize": "nfkc",
    "suffixes": list(_JA_CONJUGATION_SUFFIXES) + list(_JA_SHORT_ENDINGS),
    "min_stem": 1,
    "min_word_len_for_suffix": 2,
    "max_len": 0,
}

JA_STOPWORDS = frozenset(
    """の に は を た が で て と し れ さ ある いる も する から な こと として
    い や れる など なっ ない この ため その あっ よう また もの という あり まで
    られ なる へ か だ これ によって により おり より による ず なり られる において
    ば なかっ なく しかし について せ だっ その後 できる それ う ので なお のみ でき
    き つ における および いう さらに でも ら たり その他 に関する たち ます です でした
    ました ながら けど けれど だけ ほど ばかり そこ ここ""".split()
)

_JA_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "polite present tense (-ます / です) and core particles (は, が, を, に, で, の); "
            "short everyday clauses connected with そして and でも."
        ),
        "vocabulary": (
            "high-frequency everyday nouns, greetings, time expressions, and concrete verbs "
            "for food, travel, neighborhoods, and daily routines."
        ),
        "gloss_rate": "almost every {target} phrase",
    },
    "A2": {
        "grammar": (
            "past tense (-ました / -た), te-form chaining (-て), ongoing states (-ている), "
            "and everyday connectives (-から, -けど, -たい)."
        ),
        "vocabulary": (
            "common daily verbs, i- and na-adjectives, and frequent compounds "
            "for weather, transit, home, and conversation."
        ),
        "gloss_rate": "most {target} phrases",
    },
    "B1": {
        "grammar": (
            "plain style (-だ / -る), noun-modifying clauses, conditionals (-と, -たら), "
            "and expressing reason or contrast (-ので, -のに, -ことができる)."
        ),
        "vocabulary": (
            "discourse connectors, abstract everyday nouns, and idiomatic expressions "
            "for essays, culture, and short fiction."
        ),
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": (
            "formal written register, passive and causative verbs, nuanced clause endings "
            "(-ながら, -にもかかわらず, -わけではない), and layered subordination."
        ),
        "vocabulary": (
            "editorial, cultural, and academic vocabulary, nuanced adverbs, and "
            "collocations where literal {base} translations diverge."
        ),
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": (
            "full literary and journalistic range, subtle register shifts, and "
            "concise classical-influenced clause compression."
        ),
        "vocabulary": (
            "four-character idioms, figurative expressions, and register-specific "
            "native {target} verbs and mimetics."
        ),
        "gloss_rate": "rarely, and only for true idioms",
    },
}

_JA_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
        "{base} glosses in (*...*) right after phrases whose meaning is not obvious "
        '(attach inline hiragana furigana on kanji compounds like {市場|いちば}).'
    ),
    "sentence": (
        "  Alternate whole {target} sentences with untouched {base} sentences so every "
        "sentence stays cleanly in a single language."
    ),
}

JA_PROFILE = LanguageProfile(
    code="ja",
    name="Japanese",
    native_name="日本語",
    script="kana",
    direction="ltr",
    word_spaced=False,
    cased=False,
    proficiency_scale="JLPT",
    proficiency_levels=("N5", "N4", "N3", "N2", "N1"),
    lemma_guidance="dictionary form (plain non-past form for verbs and adjectives, bare stem for nouns)",
    focus_guidance="include at least two multi-word expressions (such as compound verbs, particle-verb collocations, or set phrases) rather than only single nouns.",
    code_aliases=("jp",),
    cefr_guidance=_JA_CEFR_GUIDANCE,
    weave_examples=_JA_WEAVE_EXAMPLES,
    word_pattern=JA_WORD_PATTERN,
    stopwords=JA_STOPWORDS,
    function_words=JA_STOPWORDS,
    sentence_end_pattern=r"[。！？.!?…]+[」』\"”'’)\]]*",
    sentence_punct="。！？、.!?…「」『』\"'“‘（）()-–—",
    min_word_length=1,
    min_stem_length=1,
    min_source_length=1,
    tts_locales=("ja-JP", "ja"),
    tts_rate=0.95,
    reading_aids=(
        ReadingAid(
            id="furigana",
            label="Furigana",
            kind="ruby",
            default_mode="adaptive",
            applies_to="both",
            modes=("adaptive", "all", "off"),
            prompt_hint="hiragana reading for kanji words (e.g. {市場|いちば})",
        ),
    ),
    tokenizer=japanese_tokenize,
    stemmer=japanese_stem,
    stem_rules=_JA_STEM_RULES,
    explain_headings=("意味", "文法", "注意点"),
    byline_prefix="著者: ",
    fallback_vocab_example="レッスン内で **{term}** を探して文脈の中で読んでみましょう。",
)

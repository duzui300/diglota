"""Japanese language profile (``ja``)."""

from __future__ import annotations

import re

from ..types import LanguageProfile

# Split unspaced Japanese text along script transitions (Kanji, Katakana,
# Hiragana) and chunk long Hiragana runs at 3 characters so unspaced prose
# yields realistic lexical unit counts (~150 units per 300 characters).
JA_WORD_PATTERN = (
    r"[\u4e00-\u9fff\u3400-\u4dbf\u3005]+"
    r"|[\u30a0-\u30ff\u30fc]+"
    r"|[\u3040-\u309f\u30fc]{1,3}"
)
_JA_TOKEN_RE = re.compile(JA_WORD_PATTERN)


def japanese_tokenize(text: str) -> list[str]:
    """Dependency-free Japanese lexical unit tokenizer for unspaced prose."""
    return _JA_TOKEN_RE.findall(text or "")


JA_STOPWORDS = frozenset(
    """の に は を た が で て と し れ さ ある いる も する から な こと として
    い や れる など なっ ない この ため その あっ よう また もの という あり まで
    られ なる へ か だ これ によって により おり より による ず なり られる において
    ば なかっ なく しかし について せ だっ その後 できる それ う ので なお のみ でき
    き つ における および いう さらに でも ら たり その他 に関する たち ます です でした
    ました ながら けど けれど だけ ほど ばかり そこ ここ""".split()
)

JA_PROFILE = LanguageProfile(
    code="ja",
    name="Japanese",
    native_name="日本語",
    script="kana",
    word_spaced=False,
    cased=False,
    proficiency_scale="CEFR",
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
    tokenizer=japanese_tokenize,
)

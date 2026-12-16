"""Korean language profile (``ko``)."""

from __future__ import annotations

import unicodedata

from ..types import LanguageProfile, default_content_word

KO_WORD_PATTERN = r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]+"

# Ordered longest-first so compound particles strip cleanly before 1-char ones.
_KO_PARTICLES = (
    "에서는", "으로는", "에게는", "한테서", "에서도", "으로도",
    "부터", "까지", "에서", "에게", "으로", "에는", "에도", "한테",
    "처럼", "보다", "마저", "조차", "밖에", "이나", "이랑",
    "은", "는", "이", "가", "을", "를", "에", "로", "와", "과", "도", "만", "의",
)


def korean_stem(word: str) -> str:
    """Strip common Korean case/topic particles when a >= 2-char Hangul stem remains."""
    text = unicodedata.normalize("NFKC", default_content_word(word)).strip()
    if len(text) <= 2:
        return text
    for particle in _KO_PARTICLES:
        if text.endswith(particle):
            candidate = text[: -len(particle)]
            if len(candidate) >= 2:
                return candidate
    return text


KO_FUNCTION_WORDS = frozenset(
    """그 이 저 것 수 등 및 더 또 그냥 매우 정말 아주 조금 많이 그리고 그러나 하지만
    그래서 그런데 또는 만약 있다 없다 하다 되다 이다 아니다 있는 없는 하는 되는 있고
    하고 위해 대한 통해 따라 같은 처럼 여기 거기 저기 어디 언제 누구 무엇 어떻게 왜
    우리 나는 저는 그는 그녀는 이미 아직 다시 함께""".split()
)

KO_PROFILE = LanguageProfile(
    code="ko",
    name="Korean",
    native_name="한국어",
    script="hangul",
    word_spaced=True,
    cased=False,
    proficiency_scale="CEFR",
    word_pattern=KO_WORD_PATTERN,
    stopwords=KO_FUNCTION_WORDS,
    function_words=KO_FUNCTION_WORDS,
    sentence_end_pattern=r"[.!?。！？…]+[\"”'’)\]]*",
    sentence_punct=".!?。！？…\"'“‘「」()-–—",
    min_word_length=2,
    min_stem_length=2,
    min_source_length=2,
    tts_locales=("ko-KR", "ko"),
    tts_rate=0.92,
    stemmer=korean_stem,
)

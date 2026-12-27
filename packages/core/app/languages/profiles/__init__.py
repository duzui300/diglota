"""Built-in single-language profiles, each defined once and reusable as base or target."""

from .de import DE_ACCENTS, DE_HMM_SUFFIXES, DE_HMM_WORDS, DE_PROFILE, german_stem
from .en import EN_HMM_SUFFIXES, EN_HMM_WORDS, EN_PROFILE, english_stem
from .es import ES_ACCENTS, ES_HMM_SUFFIXES, ES_HMM_WORDS, ES_PROFILE, spanish_stem
from .fr import FR_ACCENTS, FR_HMM_SUFFIXES, FR_HMM_WORDS, FR_PROFILE, french_stem
from .ja import JA_PROFILE, japanese_stem, japanese_tokenize, set_ja_lexicons_dir
from .ko import KO_PROFILE, korean_stem
from .zh import ZH_PROFILE, chinese_stem, chinese_tokenize, set_zh_lexicons_dir

BUILTIN_PROFILES = (
    EN_PROFILE,
    ES_PROFILE,
    FR_PROFILE,
    JA_PROFILE,
    KO_PROFILE,
    DE_PROFILE,
    ZH_PROFILE,
)

__all__ = [
    "BUILTIN_PROFILES",
    "DE_ACCENTS",
    "DE_HMM_SUFFIXES",
    "DE_HMM_WORDS",
    "DE_PROFILE",
    "EN_HMM_SUFFIXES",
    "EN_HMM_WORDS",
    "EN_PROFILE",
    "ES_ACCENTS",
    "ES_HMM_SUFFIXES",
    "ES_HMM_WORDS",
    "ES_PROFILE",
    "FR_ACCENTS",
    "FR_HMM_SUFFIXES",
    "FR_HMM_WORDS",
    "FR_PROFILE",
    "JA_PROFILE",
    "KO_PROFILE",
    "ZH_PROFILE",
    "chinese_stem",
    "chinese_tokenize",
    "english_stem",
    "french_stem",
    "german_stem",
    "japanese_stem",
    "japanese_tokenize",
    "korean_stem",
    "set_ja_lexicons_dir",
    "set_zh_lexicons_dir",
    "spanish_stem",
]

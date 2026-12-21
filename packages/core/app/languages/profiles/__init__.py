"""Built-in single-language profiles, each defined once and reusable as base or target."""

from .en import EN_HMM_SUFFIXES, EN_HMM_WORDS, EN_PROFILE
from .es import ES_ACCENTS, ES_HMM_SUFFIXES, ES_HMM_WORDS, ES_PROFILE, spanish_stem
from .fr import FR_ACCENTS, FR_HMM_SUFFIXES, FR_HMM_WORDS, FR_PROFILE, french_stem
from .ja import JA_PROFILE, japanese_stem, japanese_tokenize
from .ko import KO_PROFILE, korean_stem

BUILTIN_PROFILES = (
    EN_PROFILE,
    ES_PROFILE,
    FR_PROFILE,
    JA_PROFILE,
    KO_PROFILE,
)

__all__ = [
    "BUILTIN_PROFILES",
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
    "french_stem",
    "japanese_stem",
    "japanese_tokenize",
    "korean_stem",
    "spanish_stem",
]

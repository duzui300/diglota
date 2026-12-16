"""Built-in language pairs shipped with Diglota."""

from .en_es import EN_ES_AMBIGUOUS, EN_ES_PAIR
from .en_fr import EN_FR_AMBIGUOUS, EN_FR_PAIR
from .ja_ko import JA_KO_PAIR

BUILTIN_PAIRS = (
    EN_ES_PAIR,
    EN_FR_PAIR,
    JA_KO_PAIR,
)

__all__ = [
    "BUILTIN_PAIRS",
    "EN_ES_AMBIGUOUS",
    "EN_ES_PAIR",
    "EN_FR_AMBIGUOUS",
    "EN_FR_PAIR",
    "JA_KO_PAIR",
]

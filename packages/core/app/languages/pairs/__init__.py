"""Built-in language pairs shipped with Diglota."""

from .en_de import EN_DE_PAIR
from .en_es import EN_ES_AMBIGUOUS, EN_ES_PAIR
from .en_fr import EN_FR_AMBIGUOUS, EN_FR_PAIR
from .en_ja import EN_JA_PAIR
from .en_ko import EN_KO_PAIR
from .en_zh import EN_ZH_PAIR
from .ja_ko import JA_KO_PAIR

BUILTIN_PAIRS = (
    EN_ES_PAIR,
    EN_FR_PAIR,
    JA_KO_PAIR,
    EN_JA_PAIR,
    EN_KO_PAIR,
    EN_DE_PAIR,
    EN_ZH_PAIR,
)

__all__ = [
    "BUILTIN_PAIRS",
    "EN_DE_PAIR",
    "EN_ES_AMBIGUOUS",
    "EN_ES_PAIR",
    "EN_FR_AMBIGUOUS",
    "EN_FR_PAIR",
    "EN_JA_PAIR",
    "EN_KO_PAIR",
    "EN_ZH_PAIR",
    "JA_KO_PAIR",
]

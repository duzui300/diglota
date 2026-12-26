"""Built-in English -> French (``en-fr``) language pair."""

from __future__ import annotations

from ..builder import EN_FR_AMBIGUOUS, EN_SUFFIXES_FOR_FR, build_pair
from ..profiles import EN_PROFILE, FR_PROFILE

EN_FR_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        '  in:  "Painters feared the camera would replace them, but it forced them to evolve."\n'
        '  out: "Les peintres craignaient que la caméra ne les remplace (*would replace them*), '
        'but it forced them to evolve."\n'
        "  (note: the French takes the first half of that sentence and English keeps the "
        "second. This form may also turn over a whole sentence where that reads better.)"
    ),
    "sentence": (
        '  in:  "The camera did not kill painting. It forced it to evolve. Something '
        'similar is happening now."\n'
        '  out: "La caméra n\'a pas tué la peinture. It forced it to evolve. Quelque chose '
        'de semblable se produit aujourd\'hui."\n'
        "  (note: whole sentences turn over; the English ones stay entirely English)"
    ),
}

EN_FR_PAIR = build_pair(
    EN_PROFILE,
    FR_PROFILE,
    ambiguous_words=EN_FR_AMBIGUOUS,
    base_suffixes=EN_SUFFIXES_FOR_FR,
    accept_language="en-US,en;q=0.9,fr;q=0.8",
    weave_examples=EN_FR_WEAVE_EXAMPLES,
)

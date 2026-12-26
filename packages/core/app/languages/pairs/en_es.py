"""Built-in English -> Spanish (``en-es``) language pair."""

from __future__ import annotations

from ..builder import EN_ES_AMBIGUOUS, build_pair
from ..profiles import EN_PROFILE, ES_PROFILE

EN_ES_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        '  in:  "Painters feared the camera would replace them, but it forced them to evolve."\n'
        '  out: "Los pintores temían que la cámara los reemplazara (*would replace them*), '
        'but it forced them to evolve."\n'
        "  (note: the Spanish takes the first half of that sentence and English keeps the "
        "second. This form may also turn over a whole sentence where that reads better.)"
    ),
    "sentence": (
        '  in:  "The camera did not kill painting. It forced it to evolve. Something '
        'similar is happening now."\n'
        '  out: "La cámara no mató la pintura. It forced it to evolve. Algo parecido '
        'está pasando ahora."\n'
        "  (note: whole sentences turn over; the English ones stay entirely English)"
    ),
}

EN_ES_PAIR = build_pair(
    EN_PROFILE,
    ES_PROFILE,
    ambiguous_words=EN_ES_AMBIGUOUS,
    accept_language="en-US,en;q=0.9,es;q=0.8",
    weave_examples=EN_ES_WEAVE_EXAMPLES,
)

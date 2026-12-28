"""Built-in English -> Portuguese (``en-pt``) language pair."""

from __future__ import annotations

from ..builder import EN_PT_AMBIGUOUS, build_pair
from ..profiles import EN_PROFILE, PT_PROFILE

EN_PT_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        '  in:  "Every morning, Beatriz walks to the small bakery on the corner for warm bread."\n'
        '  out: "Every morning, Beatriz walks to **a pequena padaria** (*the small bakery*) '
        'on the corner for **pão quente** (*warm bread*)."\n'
        "  (note: Portuguese phrases sit naturally inside English sentences with concise "
        "English glosses in (*...*). Whole sentences may also switch to Portuguese where that reads better.)"
    ),
    "sentence": (
        '  in:  "Rain tapped against the window. Beatriz opened her book. The tram moved slowly through the old town."\n'
        '  out: "A chuva batia contra a janela (*Rain tapped against the window*). '
        'Beatriz opened her book. O elétrico avançava devagar pelo bairro antigo."\n'
        "  (note: whole sentences switch cleanly between Portuguese and English; English sentences stay entirely English)"
    ),
}

EN_PT_PAIR = build_pair(
    EN_PROFILE,
    PT_PROFILE,
    ambiguous_words=EN_PT_AMBIGUOUS,
    accept_language="en-US,en;q=0.9,pt;q=0.8",
    weave_examples=EN_PT_WEAVE_EXAMPLES,
)

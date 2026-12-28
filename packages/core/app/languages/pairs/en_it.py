"""Built-in English -> Italian (``en-it``) language pair."""

from __future__ import annotations

from ..builder import EN_IT_AMBIGUOUS, build_pair
from ..profiles import EN_PROFILE, IT_PROFILE

EN_IT_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        '  in:  "Every morning, Sofia walks to the small bakery on the corner for warm bread."\n'
        '  out: "Every morning, Sofia walks to **il piccolo forno** (*the small bakery*) '
        'on the corner for **pane caldo** (*warm bread*)."\n'
        "  (note: Italian phrases sit naturally inside English sentences with concise "
        "English glosses in (*...*). Whole sentences may also switch to Italian where that reads better.)"
    ),
    "sentence": (
        '  in:  "Rain tapped against the window. Sofia opened her book. The train moved slowly through the old town."\n'
        '  out: "La pioggia batteva contro la finestra (*Rain tapped against the window*). '
        'Sofia opened her book. Il treno avanzava lentamente attraverso il centro storico."\n'
        "  (note: whole sentences switch cleanly between Italian and English; English sentences stay entirely English)"
    ),
}

EN_IT_PAIR = build_pair(
    EN_PROFILE,
    IT_PROFILE,
    ambiguous_words=EN_IT_AMBIGUOUS,
    accept_language="en-US,en;q=0.9,it;q=0.8",
    weave_examples=EN_IT_WEAVE_EXAMPLES,
)

"""Built-in English -> German (``en-de``) language pair."""

from __future__ import annotations

from ..builder import EN_DE_AMBIGUOUS, build_pair
from ..profiles import DE_PROFILE, EN_PROFILE

EN_DE_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        '  in:  "Every morning, Lukas walks to the small bakery on the corner for warm bread."\n'
        '  out: "Every morning, Lukas walks to **die kleine Bäckerei** (*the small bakery*) '
        'on the corner for **warmes Brot** (*warm bread*)."\n'
        "  (note: German phrases sit naturally inside English sentences with concise "
        "English glosses in (*...*). Whole sentences may also switch to German where that reads better.)"
    ),
    "sentence": (
        '  in:  "Rain tapped against the window. Lukas opened his book. The tram moved slowly through the old town."\n'
        '  out: "Der Regen klopfte gegen das Fenster (*Rain tapped against the window*). '
        'Lukas opened his book. Die Straßenbahn fuhr langsam durch die Altstadt."\n'
        "  (note: whole sentences switch cleanly between German and English; English sentences stay entirely English)"
    ),
}

EN_DE_PAIR = build_pair(
    EN_PROFILE,
    DE_PROFILE,
    ambiguous_words=EN_DE_AMBIGUOUS,
    accept_language="en-US,en;q=0.9,de;q=0.8",
    weave_examples=EN_DE_WEAVE_EXAMPLES,
)

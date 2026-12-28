"""Built-in English -> Russian (``en-ru``) language pair."""

from __future__ import annotations

from ..builder import build_pair
from ..profiles import EN_PROFILE, RU_PROFILE

EN_RU_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        '  in:  "Every morning, Anna walks to the small bakery on the corner for warm bread."\n'
        '  out: "Every morning, Anna walks to **маленькая пекарня** (*small bakery*) '
        'on the corner for **тёплый хлеб** (*warm bread*)."\n'
        "  (note: Russian Cyrillic phrases sit naturally inside English sentences with concise "
        "English glosses in (*...*). Whole sentences may also switch to Russian where that reads better.)"
    ),
    "sentence": (
        '  in:  "Rain tapped against the window. Anna opened her book. The train moved slowly through the old town."\n'
        '  out: "Дождь стучал по стеклу (*Rain tapped against the window*). '
        'Anna opened her book. Поезд медленно ехал через старый город."\n'
        "  (note: whole sentences switch cleanly between Russian and English; English sentences stay entirely English)"
    ),
}

EN_RU_PAIR = build_pair(
    EN_PROFILE,
    RU_PROFILE,
    accept_language="en-US,en;q=0.9,ru;q=0.8",
    weave_examples=EN_RU_WEAVE_EXAMPLES,
)

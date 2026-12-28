"""Built-in English -> Arabic (``en-ar``) language pair."""

from __future__ import annotations

from ..builder import build_pair
from ..profiles import AR_PROFILE, EN_PROFILE

EN_AR_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        '  in:  "Every morning, Layla walks to the small bakery on the corner for warm bread."\n'
        '  out: "Every morning, Layla walks to **الْمَخْبَز الصَّغِير** (*the small bakery*) '
        'on the corner for **خُبْز دَافِئ** (*warm bread*)."\n'
        "  (note: Arabic phrases sit naturally inside English sentences with concise "
        "English glosses in (*...*). Include inline vocalization/harakat marks directly on Arabic words "
        "without ruby brackets.)"
    ),
    "sentence": (
        '  in:  "Rain tapped against the window. Layla opened her book. The train moved slowly through the old town."\n'
        '  out: "نَقَرَ الْمَطَرُ عَلَى النَّافِذَةِ (*Rain tapped against the window*). '
        'Layla opened her book. تَحَرَّكَ الْقِطَارُ بِبُطْءٍ عَبْرَ الْمَدِينَةِ الْقَدِيمَةِ."\n'
        "  (note: whole sentences switch cleanly between Arabic and English; English sentences stay entirely English)"
    ),
}

EN_AR_PAIR = build_pair(
    EN_PROFILE,
    AR_PROFILE,
    accept_language="en-US,en;q=0.9,ar;q=0.8",
    weave_examples=EN_AR_WEAVE_EXAMPLES,
)

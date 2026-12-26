"""Built-in English -> Japanese (``en-ja``, alias ``en-jp``) language pair."""

from __future__ import annotations

from ..builder import build_pair
from ..profiles import EN_PROFILE, JA_PROFILE

EN_JA_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        '  in:  "On Saturday morning, Kenji walked to the corner bakery for warm bread."\n'
        '  out: "On Saturday morning, Kenji walked to the **角のパン屋** (*corner bakery*) '
        'for **温かいパン** (*warm bread*)."\n'
        "  (note: Japanese phrases sit naturally inside English sentences with concise "
        "English glosses in (*...*). Whole sentences may also switch to Japanese where that reads better.)"
    ),
    "sentence": (
        '  in:  "Rain tapped against the glass. Kenji poured hot tea. The street outside was still quiet."\n'
        '  out: "雨が窓をたたいた (*Rain tapped against the window*)。Kenji poured hot tea. '
        '外の通りはまだ静かだった。"\n'
        "  (note: whole sentences switch cleanly between Japanese and English; English sentences stay entirely English)"
    ),
}

EN_JA_PAIR = build_pair(
    EN_PROFILE,
    JA_PROFILE,
    aliases=("en-jp",),
    accept_language="en-US,en;q=0.9,ja;q=0.8",
    weave_examples=EN_JA_WEAVE_EXAMPLES,
)

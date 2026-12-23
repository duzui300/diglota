"""Built-in English -> Mandarin Chinese (``en-zh``) language pair."""

from __future__ import annotations

from ..builder import build_pair
from ..profiles import EN_PROFILE, ZH_PROFILE

EN_ZH_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        '  in:  "Every morning, Lin walks to the quiet teahouse beside the canal for hot green tea."\n'
        '  out: "Every morning, Lin walks to the quiet **{茶馆|cháguǎn}** (*teahouse*) '
        'beside the canal for **{热茶|rèchá}** (*hot tea*)."\n'
        "  (note: Chinese phrases carry inline Pinyin ruby in {hanzi|pinyin} syntax with concise "
        "English glosses in (*...*). Whole sentences may also switch to Chinese where that reads better.)"
    ),
    "sentence": (
        '  in:  "Lanterns glowed above the canal. Lin opened her notebook. The evening air felt cool."\n'
        '  out: "{运河|yùnhé}上的{灯笼|dēnglong}亮了起来 (*Lanterns lit up above the canal*)。'
        'Lin opened her notebook. 晚上的空气很凉爽。"\n'
        "  (note: whole sentences switch cleanly between Chinese and English; English sentences stay entirely English)"
    ),
}

EN_ZH_PAIR = build_pair(
    EN_PROFILE,
    ZH_PROFILE,
    accept_language="en-US,en;q=0.9,zh;q=0.8",
    weave_examples=EN_ZH_WEAVE_EXAMPLES,
)

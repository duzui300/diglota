"""Built-in English -> Korean (``en-ko``, alias ``en-kr``) language pair."""

from __future__ import annotations

from ..builder import build_pair
from ..profiles import EN_PROFILE, KO_PROFILE

EN_KO_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        '  in:  "Before work, Mina stopped by the corner cafe for a warm cup of coffee."\n'
        '  out: "Before work, Mina stopped by the **동네 카페** (*neighborhood cafe*) '
        'for **따뜻한 커피** (*warm coffee*)."\n'
        "  (note: Korean phrases sit naturally inside English sentences with concise "
        "English glosses in (*...*). Whole sentences may also switch to Korean where that reads better.)"
    ),
    "sentence": (
        '  in:  "Rain tapped against the window. Mina opened her notebook. The river outside was quiet."\n'
        '  out: "빗소리가 창문을 두드렸다 (*Rain tapped the window*). Mina opened her notebook. '
        '밖의 강물은 아직 조용했다."\n'
        "  (note: whole sentences switch cleanly between Korean and English; English sentences stay entirely English)"
    ),
}

EN_KO_PAIR = build_pair(
    EN_PROFILE,
    KO_PROFILE,
    aliases=("en-kr",),
    accept_language="en-US,en;q=0.9,ko;q=0.8",
    weave_examples=EN_KO_WEAVE_EXAMPLES,
)

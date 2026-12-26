"""Built-in Japanese -> Korean (``ja-ko``, alias ``jp-kr``) language pair."""

from __future__ import annotations

from ..builder import build_pair
from ..profiles import JA_PROFILE, KO_PROFILE

JA_KO_SHELVES = (
    ("gentle", 0.00, 0.42, "Mostly Japanese, Korean in short phrases"),
    ("steady", 0.42, 0.62, "Balanced Japanese and Korean weave"),
    ("dense", 0.62, 0.78, "Korean carries whole sentences"),
    ("immersion", 0.78, 1.01, "Korean-dominant"),
)

JA_KO_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        '  in:  "土曜日の朝、まだ街が静かなうちに、ユナは布のバッグを持って角の市場へ向かった。"\n'
        '  out: "土曜日の朝、まだ街が静かなうちに、ユナは **아침 시장** (*朝市*)へ向かって '
        '천 가방을 들고 걸었다 (*布のバッグを持って歩いた*)。"\n'
        "  (note: Korean phrases sit naturally inside Japanese sentences with concise "
        "Japanese glosses in (*...*). Whole sentences may also switch to Korean where that reads better.)"
    ),
    "sentence": (
        '  in:  "雨の音が窓をたたく。ユナは温かいお茶を入れた。駅前の通りはまだ人影が少ない。"\n'
        '  out: "빗소리가 창문을 두드린다 (*雨の音が窓をたたく*)。ユナは温かいお茶を入れた。'
        '역 앞 거리는 아직 인적이 드물다。"\n'
        "  (note: whole sentences switch cleanly between Korean and Japanese; Japanese sentences stay entirely Japanese)"
    ),
}

JA_KO_PAIR = build_pair(
    JA_PROFILE,
    KO_PROFILE,
    aliases=("jp-kr",),
    shelves=JA_KO_SHELVES,
    accept_language="ja-JP,ja;q=0.9,ko;q=0.8",
    cefr_guidance_overrides={
        "A1": {
            "vocabulary": (
                "high-frequency everyday nouns, time expressions, and concrete verbs "
                "for food, travel, family, and daily routines."
            ),
        },
        "A2": {
            "vocabulary": (
                "common daily verbs, descriptive adjectives, and frequent Sino-Korean "
                "compounds that echo Japanese vocabulary."
            ),
        },
        "B1": {
            "grammar": (
                "noun-modifying clauses (-(으)ㄴ, -는, -(으)ㄹ), indirect speech (-다고 하다), "
                "expressing ability/obligation (-(으)ㄹ 수 있다, -아야/어야 하다), and natural plain style (-다)."
            ),
        },
        "B2": {
            "vocabulary": (
                "editorial, cultural, and academic vocabulary, nuanced adverbs, and "
                "collocations where literal Japanese equivalents diverge."
            ),
        },
    },
    weave_examples=JA_KO_WEAVE_EXAMPLES,
)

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

JA_KO_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "polite present tense (-아요/어요) and basic particles (은/는, 이/가, 을/를, 에서); "
            "short everyday clauses with 그리고 and 하지만."
        ),
        "vocabulary": (
            "high-frequency everyday nouns, time expressions, and concrete verbs "
            "for food, travel, family, and daily routines."
        ),
        "gloss_rate": "almost every Korean phrase",
    },
    "A2": {
        "grammar": (
            "past tense (-았/었어요), future intent (-(으)ㄹ 거예요), and everyday connectives "
            "(-고, -지만, -아서/어서, -(으)니까)."
        ),
        "vocabulary": (
            "common daily verbs, descriptive adjectives, and frequent Sino-Korean "
            "compounds that echo Japanese vocabulary."
        ),
        "gloss_rate": "most Korean phrases",
    },
    "B1": {
        "grammar": (
            "noun-modifying clauses (-(으)ㄴ, -는, -(으)ㄹ), indirect speech (-다고 하다), "
            "expressing ability/obligation (-(으)ㄹ 수 있다, -아야/어야 하다), and natural plain style (-다)."
        ),
        "vocabulary": (
            "discourse connectors, idiomatic verb phrases, and abstract nouns "
            "for essays, news, and narratives."
        ),
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": (
            "formal written register, passive and causative verbs, nuanced clause endings "
            "(-는데, -(으)면서, -기 때문에, -(으)ㄹ 뿐만 아니라), and layered subordination."
        ),
        "vocabulary": (
            "editorial, cultural, and academic vocabulary, nuanced adverbs, and "
            "collocations where literal Japanese equivalents diverge."
        ),
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": (
            "full literary and journalistic range, subtle honorific shifts, rhetorical "
            "endings, and idiomatic clause compression."
        ),
        "vocabulary": (
            "four-character idioms, figurative expressions, and register-specific "
            "native Korean verbs and mimetics."
        ),
        "gloss_rate": "rarely, and only for true idioms",
    },
}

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
    cefr_guidance=JA_KO_CEFR_GUIDANCE,
    weave_examples=JA_KO_WEAVE_EXAMPLES,
)

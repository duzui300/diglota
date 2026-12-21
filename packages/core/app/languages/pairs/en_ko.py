"""Built-in English -> Korean (``en-ko``, alias ``en-kr``) language pair."""

from __future__ import annotations

from ..builder import build_pair
from ..profiles import EN_PROFILE, KO_PROFILE

EN_KO_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "polite present tense (-아요/어요) and basic particles (은/는, 이/가, 을/를, 에서); "
            "short everyday clauses with 그리고 and 하지만."
        ),
        "vocabulary": (
            "high-frequency everyday nouns, greetings, time expressions, and concrete verbs "
            "for cafes, markets, travel, and daily routines."
        ),
        "gloss_rate": "almost every Korean phrase",
    },
    "A2": {
        "grammar": (
            "past tense (-았/었어요), future intent (-(으)ㄹ 거예요), and everyday connectives "
            "(-고, -지만, -아서/어서, -(으)니까)."
        ),
        "vocabulary": (
            "common daily verbs, descriptive adjectives, and frequent compounds "
            "for weather, transit, neighborhood life, and conversation."
        ),
        "gloss_rate": "most Korean phrases",
    },
    "B1": {
        "grammar": (
            "noun-modifying clauses (-(으)ㄴ, -는, -(으)ㄹ), indirect speech (-다고 하다), "
            "expressing ability/obligation (-(으)ㄹ 수 있다, -아야/어야 하다), and plain style (-다)."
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
            "collocations where literal English translations diverge."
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
    cefr_guidance=EN_KO_CEFR_GUIDANCE,
    weave_examples=EN_KO_WEAVE_EXAMPLES,
)

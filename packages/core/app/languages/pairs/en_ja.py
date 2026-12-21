"""Built-in English -> Japanese (``en-ja``, alias ``en-jp``) language pair."""

from __future__ import annotations

from ..builder import build_pair
from ..profiles import EN_PROFILE, JA_PROFILE

EN_JA_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "polite present tense (-ます / です) and core particles (は, が, を, に, で, の); "
            "short everyday clauses connected with そして and でも."
        ),
        "vocabulary": (
            "high-frequency everyday nouns, greetings, time expressions, and concrete verbs "
            "for food, travel, neighborhoods, and daily routines."
        ),
        "gloss_rate": "almost every Japanese phrase",
    },
    "A2": {
        "grammar": (
            "past tense (-ました / -た), te-form chaining (-て), ongoing states (-ている), "
            "and everyday connectives (-から, -けど, -たい)."
        ),
        "vocabulary": (
            "common daily verbs, i- and na-adjectives, and frequent compounds "
            "for weather, transit, home, and conversation."
        ),
        "gloss_rate": "most Japanese phrases",
    },
    "B1": {
        "grammar": (
            "plain style (-だ / -る), noun-modifying clauses, conditionals (-と, -たら), "
            "and expressing reason or contrast (-ので, -のに, -ことができる)."
        ),
        "vocabulary": (
            "discourse connectors, abstract everyday nouns, and idiomatic expressions "
            "for essays, culture, and short fiction."
        ),
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": (
            "formal written register, passive and causative verbs, nuanced clause endings "
            "(-ながら, -にもかかわらず, -わけではない), and layered subordination."
        ),
        "vocabulary": (
            "editorial, cultural, and academic vocabulary, nuanced adverbs, and "
            "collocations where literal English translations diverge."
        ),
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": (
            "full literary and journalistic range, subtle register shifts, and "
            "concise classical-influenced clause compression."
        ),
        "vocabulary": (
            "four-character idioms, figurative expressions, and register-specific "
            "native Japanese verbs and mimetics."
        ),
        "gloss_rate": "rarely, and only for true idioms",
    },
}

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
    cefr_guidance=EN_JA_CEFR_GUIDANCE,
    weave_examples=EN_JA_WEAVE_EXAMPLES,
)

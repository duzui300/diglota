"""Built-in English -> French (``en-fr``) language pair."""

from __future__ import annotations

from ..builder import build_pair
from ..profiles import EN_PROFILE, FR_PROFILE

EN_FR_AMBIGUOUS = frozenset(
    "a an on or in to as at by me he son par pour art air fin plan point "
    "simple general real possible impossible important culture history".split()
)

EN_SUFFIXES_FOR_FR = ("ing", "ough", "ness", "ship", "ight", "ould")

EN_FR_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "present tense only; simple subject-verb-object sentences; the "
            "connectors et, mais, parce que, aussi. No subjunctive, no compound tenses."
        ),
        "vocabulary": (
            "the highest-frequency nouns and verbs -- things, people, and everyday "
            "actions. Concrete words a beginner meets in their first weeks."
        ),
        "gloss_rate": "almost every French phrase",
    },
    "A2": {
        "grammar": (
            "present, passé composé and imparfait; the near future with aller + infinitive; "
            "obligation with devoir / il faut. No subjunctive."
        ),
        "vocabulary": (
            "common verbs and nouns, including frequent pronominal verbs such as "
            "se rendre compte de or s'installer. Useful everyday constructions rather than "
            "single rare words."
        ),
        "gloss_rate": "most French phrases",
    },
    "B1": {
        "grammar": (
            "most tenses including future and conditional; the present subjunctive "
            "after common triggers (il faut que, bien que, pour que); object pronouns "
            "(y, en, le/la/lui) in their natural positions."
        ),
        "vocabulary": (
            "verbal periphrases, conjunctive phrases and pronominal constructions -- "
            "the connectors and frames that hold an argument together."
        ),
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": (
            "the subjunctive used freely; passive and impersonal on / il constructions; "
            "relative clauses (dont, auquel, lequel); longer sentences with subordination."
        ),
        "vocabulary": (
            "abstract and academic vocabulary; hedged and impersonal constructions; "
            "idioms that are still transparent from their parts."
        ),
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": (
            "full range, including literary tenses (passé simple) and complex subordination; "
            "deliberate variation in sentence length and rhythm."
        ),
        "vocabulary": (
            "idiomatic and technical register -- set phrases, collocations and "
            "figurative language that a literal reading would get wrong."
        ),
        "gloss_rate": "rarely, and only for true idioms",
    },
}

EN_FR_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        '  in:  "Painters feared the camera would replace them, but it forced them to evolve."\n'
        '  out: "Les peintres craignaient que la caméra ne les remplace (*would replace them*), '
        'but it forced them to evolve."\n'
        "  (note: the French takes the first half of that sentence and English keeps the "
        "second. This form may also turn over a whole sentence where that reads better.)"
    ),
    "sentence": (
        '  in:  "The camera did not kill painting. It forced it to evolve. Something '
        'similar is happening now."\n'
        '  out: "La caméra n\'a pas tué la peinture. It forced it to evolve. Quelque chose '
        'de semblable se produit aujourd\'hui."\n'
        "  (note: whole sentences turn over; the English ones stay entirely English)"
    ),
}

EN_FR_PAIR = build_pair(
    EN_PROFILE,
    FR_PROFILE,
    ambiguous_words=EN_FR_AMBIGUOUS,
    base_suffixes=EN_SUFFIXES_FOR_FR,
    accept_language="en-US,en;q=0.9,fr;q=0.8",
    cefr_guidance=EN_FR_CEFR_GUIDANCE,
    weave_examples=EN_FR_WEAVE_EXAMPLES,
)

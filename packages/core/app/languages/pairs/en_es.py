"""Built-in English -> Spanish (``en-es``) language pair."""

from __future__ import annotations

from ..builder import build_pair
from ..profiles import EN_PROFILE, ES_PROFILE

EN_ES_AMBIGUOUS = frozenset("no a me he son as has sea da la di mi si an".split())

EN_ES_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "present tense only; simple subject-verb-object sentences; the "
            "connectors y, pero, porque, también. No subjunctive, no compound tenses."
        ),
        "vocabulary": (
            "the highest-frequency nouns and verbs -- things, people, and everyday "
            "actions. Concrete words a beginner meets in their first weeks."
        ),
        "gloss_rate": "almost every Spanish phrase",
    },
    "A2": {
        "grammar": (
            "present, preterite and imperfect; the near future with ir a + infinitive; "
            "obligation with tener que. No subjunctive."
        ),
        "vocabulary": (
            "common verbs and nouns, including frequent reflexive verbs such as "
            "quedarse or darse cuenta de. Useful everyday constructions rather than "
            "single rare words."
        ),
        "gloss_rate": "most Spanish phrases",
    },
    "B1": {
        "grammar": (
            "most tenses including future and conditional; the present subjunctive "
            "after common triggers (esperar que, aunque, para que); object pronouns "
            "in their natural positions."
        ),
        "vocabulary": (
            "periphrastic verbs, conjunctive phrases and reflexive constructions -- "
            "the connectors and frames that hold an argument together."
        ),
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": (
            "the subjunctive used freely; passive and impersonal se; relative clauses; "
            "longer sentences with subordinate clauses."
        ),
        "vocabulary": (
            "abstract and academic vocabulary; hedged and impersonal constructions; "
            "idioms that are still transparent from their parts."
        ),
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": (
            "full range, including literary tenses and complex subordination; "
            "deliberate variation in sentence length and rhythm."
        ),
        "vocabulary": (
            "idiomatic and technical register -- set phrases, collocations and "
            "figurative language that a literal reading would get wrong."
        ),
        "gloss_rate": "rarely, and only for true idioms",
    },
}

EN_ES_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        '  in:  "Painters feared the camera would replace them, but it forced them to evolve."\n'
        '  out: "Los pintores temían que la cámara los reemplazara (*would replace them*), '
        'but it forced them to evolve."\n'
        "  (note: the Spanish takes the first half of that sentence and English keeps the "
        "second. This form may also turn over a whole sentence where that reads better.)"
    ),
    "sentence": (
        '  in:  "The camera did not kill painting. It forced it to evolve. Something '
        'similar is happening now."\n'
        '  out: "La cámara no mató la pintura. It forced it to evolve. Algo parecido '
        'está pasando ahora."\n'
        "  (note: whole sentences turn over; the English ones stay entirely English)"
    ),
}

EN_ES_PAIR = build_pair(
    EN_PROFILE,
    ES_PROFILE,
    ambiguous_words=EN_ES_AMBIGUOUS,
    accept_language="en-US,en;q=0.9,es;q=0.8",
    cefr_guidance=EN_ES_CEFR_GUIDANCE,
    weave_examples=EN_ES_WEAVE_EXAMPLES,
)

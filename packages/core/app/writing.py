"""Writing practice, and the part of it that needs no model at all.

Producing Spanish is the skill the app was least able to help with. It grades
translations and drills vocabulary, but nothing asked the reader to *write*, and
writing is where the gaps show up: a word you recognise on the page but cannot
reach for is not yours yet.

Two halves, and they are deliberately separate.

**The prompt comes from the reader's own material.** The app knows what they keep
looking up and never save, what they have already read, and what they chose to
keep. A writing prompt assembled from those is worth more than a generic
"describe your weekend", and it is the only kind of prompt that can also be
marked: the app knows which words went in, so it can say which ones came out.

**The offline half is real feedback.** Before any model is involved, the app can
say how long the piece is, whether it is actually Spanish, and how many of the
prompted words the writer reached for. That is measured with the same segmenter
the reader uses, and for a learner it is genuinely useful -- "60% of this is
English" is the single most common thing wrong with a first attempt at free
writing.

**The model half is the corrections.** A reader of meaning is required to tell
someone their grammar is wrong, and there is no honest local substitute -- so
when no model is configured, feedback says so and the measurements still stand.
Pretending a word-overlap score could review a paragraph would be the same
mistake this app already made once with grading.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from .diglot import parse_spans
from .languages import DEFAULT_PAIR, LanguagePair
from .vocab import fold, stem

# Enough to be a piece of writing, short enough to finish in one sitting. The
# prompt asks for a range and the counters say where the piece sits, because a
# target nobody states is a target nobody hits.
MIN_WORDS = 40
COMFORTABLE_WORDS = 120

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_SENTENCE = re.compile(r"[.!?…]+")


@dataclass
class Prompt:
    """What to write about, and which words to reach for."""

    topic: str
    words: list[str]
    instruction: str
    source: str = ""          # where the topic came from, for the UI to credit

    def to_dict(self) -> dict[str, Any]:
        return {"topic": self.topic, "words": self.words,
                "instruction": self.instruction, "source": self.source}


@dataclass
class Reading:
    """What can be said about a piece of writing without asking a model."""

    words: int = 0
    sentences: int = 0
    distinct: int = 0
    spanish_words: int = 0
    english_words: int = 0
    used: list[str] = field(default_factory=list)
    missed: list[str] = field(default_factory=list)

    @property
    def spanish_share(self) -> float:
        total = self.spanish_words + self.english_words
        return round(self.spanish_words / total, 3) if total else 0.0

    @property
    def target_words(self) -> int:
        return self.spanish_words

    @property
    def base_words(self) -> int:
        return self.english_words

    @property
    def target_share(self) -> float:
        return self.spanish_share

    @property
    def enough(self) -> bool:
        """Whether the piece reached the length the prompt asked for."""
        return self.words >= MIN_WORDS

    def to_dict(self) -> dict[str, Any]:
        return {
            "words": self.words,
            "sentences": self.sentences,
            "distinct": self.distinct,
            "spanish_words": self.spanish_words,
            "english_words": self.english_words,
            "spanish_share": self.spanish_share,
            "target_words": self.spanish_words,
            "base_words": self.english_words,
            "target_share": self.spanish_share,
            "used": self.used,
            "missed": self.missed,
            "enough": self.enough,
        }


# --------------------------------------------------------------------------- #
# The prompt
# --------------------------------------------------------------------------- #


def fingerprint(text: str) -> str:
    """A stable hash of a piece, so its review can be cached against the text."""
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()[:16]


def title_for(text: str, *, limit: int = 6) -> str:
    """A name for a piece, taken from how it opens.

    Asking someone to title their practice writing is friction they do not need,
    and a list of pieces with no names is unusable. The opening words are what
    the piece is about often enough to be worth using, and they are stable: the
    title is fixed when the piece is created, so revising the text does not
    rename the thing you were working on.
    """
    body = " ".join((text or "").split())
    if not body:
        return "Untitled"
    first = re.split(r"(?<=[.!?…])\s", body)[0]
    words = first.split()
    if len(words) <= limit:
        return first.rstrip(".") or "Untitled"
    return " ".join(words[:limit]).rstrip(",;:") + "…"


# --------------------------------------------------------------------------- #
# Improving a draft
# --------------------------------------------------------------------------- #

# What "improve this" can mean. Four kinds of help, deliberately distinct: a
# learner asking for a revision should be able to say *which* thing they want
# changed, because "make it better" hands the decision to a model that does not
# know what they are working on.
#
# None of them replaces the writing. Each produces a suggestion shown beside it
# -- a better piece than the one they wrote is not feedback, it is a different
# piece, and the comparison is the lesson.
MODES: tuple[dict[str, str], ...] = (
    {
        "id": "grammar",
        "label": "Fix the grammar only",
        "blurb": "Nothing else changes. Not the wording, not the order, not the length.",
        "instruction": "Correct only what is grammatically wrong -- agreement, tense, "
                       "articles, prepositions, accents that change the meaning. Keep the "
                       "learner's wording and sentence order wherever the Spanish allows it. "
                       "Change as little as possible.",
    },
    {
        "id": "natural",
        "label": "Make it sound native",
        "blurb": "The same meaning, phrased the way a Spanish speaker would.",
        "instruction": "Rewrite it so a native speaker would write it naturally, keeping the "
                       "meaning exactly. Replace English-shaped phrasing with Spanish-shaped "
                       "phrasing, and use connectors and structures a Spanish speaker would "
                       "reach for.",
    },
    {
        "id": "expressive",
        "label": "Make it richer",
        "blurb": "More vivid, using the words you are learning.",
        "instruction": "Make it richer and more vivid without changing what it says: stronger "
                       "verbs, more precise nouns, a metaphor where one fits. Use the "
                       "vocabulary listed below wherever it belongs naturally -- but do not "
                       "force a word in.",
    },
    {
        "id": "minimal",
        "label": "Keep my words",
        "blurb": "The smallest change that makes it correct.",
        "instruction": "Keep the learner's exact words wherever they can possibly stand. Change "
                       "only what must change to make the Spanish correct, and prefer a "
                       "smaller change to a larger one every time. If a phrase is already "
                       "correct, leave it completely alone.",
    },
)

MODE_IDS: tuple[str, ...] = tuple(mode["id"] for mode in MODES)
BY_MODE: dict[str, dict[str, str]] = {mode["id"]: mode for mode in MODES}

# How many annotations to accept. A wall of highlights stops being feedback: past
# about a dozen, a learner reads none of them.
MAX_NOTES = 12
NOTE_KINDS = ("good", "fix", "style")


def _adapt_mode(mode: dict[str, str], pair: LanguagePair) -> dict[str, str]:
    if pair.id == DEFAULT_PAIR.id:
        return dict(mode)
    target_name = pair.target.name
    base_name = pair.base.name
    return {
        key: value.replace("Spanish", target_name).replace("English", base_name)
        for key, value in mode.items()
    }


def mode_for(mode_id: str, *, pair: LanguagePair | None = None) -> dict[str, str]:
    resolved = pair or DEFAULT_PAIR
    return _adapt_mode(BY_MODE.get(mode_id) or MODES[0], resolved)


def mode_options(*, pair: LanguagePair | None = None) -> list[dict[str, str]]:
    resolved = pair or DEFAULT_PAIR
    return [_adapt_mode(mode, resolved) for mode in MODES]


def keep_notes(text: str, notes: Any) -> list[dict[str, str]]:
    """Filter a model's annotations down to ones that can be shown.

    Two things are enforced, both because a broken annotation is worse than a
    missing one. A fragment that is not in the text cannot be highlighted, and a
    highlight in the wrong place teaches the wrong thing -- so the fragment has
    to appear. And the list is capped, because the useful annotations are always
    fewer than the available ones.
    """
    if not isinstance(notes, list):
        return []
    out: list[dict[str, str]] = []
    for item in notes:
        if not isinstance(item, dict):
            continue
        fragment = str(item.get("fragment") or "").strip()
        if not fragment or fragment not in text:
            continue
        kind = str(item.get("kind") or "fix").strip().lower()
        if kind not in NOTE_KINDS:
            kind = "fix"
        message = str(item.get("why") or item.get("message") or "").strip()
        suggestion = str(item.get("suggestion") or "").strip()
        if not message and not suggestion:
            continue
        out.append({"fragment": fragment, "kind": kind, "why": message,
                    "issue": str(item.get("issue") or "").strip(), "suggestion": suggestion})
        if len(out) >= MAX_NOTES:
            break
    return out


def prompt_for(
    *,
    topics: list[str] | None = None,
    shaky: list[str] | None = None,
    saved: list[str] | None = None,
    quotes: list[str] | None = None,
    pair: LanguagePair | None = None,
) -> Prompt:
    """Assemble something worth writing about out of what the reader already has."""
    words = _pick_words([*(shaky or []), *(saved or []), *(quotes or [])], pair=pair)
    topic = (topics or [""])[0].strip()
    source = ""
    if shaky:
        source = "the words you keep looking up"
    elif saved:
        source = "words you saved recently"
    elif quotes:
        source = "a sentence you kept"

    if topic and words:
        instruction = (f"Write about {topic}, using these words: "
                       f"{', '.join(words)}. {MIN_WORDS}–{COMFORTABLE_WORDS} words.")
    elif topic:
        instruction = (f"Write about {topic}. {MIN_WORDS}–{COMFORTABLE_WORDS} words. "
                       "Do not use a dictionary: reach for what you have.")
    elif words:
        instruction = (f"Write a short piece using these words: {', '.join(words)}. "
                       f"{MIN_WORDS}–{COMFORTABLE_WORDS} words.")
    else:
        instruction = (f"Write about anything you have read this week. "
                       f"{MIN_WORDS}–{COMFORTABLE_WORDS} words.")
    return Prompt(topic=topic, words=words, instruction=instruction, source=source)


def _pick_words(
    candidates: list[str], *, limit: int = 3, pair: LanguagePair | None = None,
) -> list[str]:
    """Distinct, non-overlapping words, in the order they were offered."""
    resolved = pair or DEFAULT_PAIR
    out: list[str] = []
    stems: set[str] = set()
    for candidate in candidates:
        term = str(candidate or "").strip()
        if not term or len(term) < 3:
            continue
        key = resolved.target.stem(term)
        if key in stems:
            continue
        stems.add(key)
        out.append(term)
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------- #
# Reading it back
# --------------------------------------------------------------------------- #


def read(
    text: str, *, prompt: Prompt | None = None, pair: LanguagePair | None = None,
) -> Reading:
    """Measure a piece of writing with no model and no guessing."""
    resolved = pair or DEFAULT_PAIR
    body = (text or "").strip()
    result = Reading()
    if not body:
        return result

    target_code = resolved.target.code
    target_bucket: list[str] = []
    base_bucket: list[str] = []
    for span in parse_spans(body.replace("\n", " "), pair=resolved):
        is_target = span.lang == target_code
        profile = resolved.target if is_target else resolved.base
        tokens = _WORD.findall(span.text) if profile.word_spaced else profile.tokenize(span.text)
        (target_bucket if is_target else base_bucket).extend(tokens)

    result.spanish_words = len(target_bucket)
    result.english_words = len(base_bucket)
    result.words = len(target_bucket) + len(base_bucket)
    result.distinct = len({resolved.target.fold(word) for word in target_bucket + base_bucket})
    result.sentences = len([s for s in _SENTENCE.split(body) if s.strip()])

    if prompt and prompt.words:
        written = {resolved.target.stem(word) for word in target_bucket + base_bucket}
        result.used = [term for term in prompt.words if resolved.target.stem(term) in written]
        result.missed = [term for term in prompt.words if resolved.target.stem(term) not in written]
    return result


def usage_note(reading: Reading, *, pair: LanguagePair | None = None) -> str:
    """One sentence about the piece, chosen by what is most worth saying."""
    resolved = pair or DEFAULT_PAIR
    target_name = resolved.target.name
    base_name = resolved.base.name
    if reading.words == 0:
        return "Nothing written yet."
    if reading.target_share < 0.5:
        return (f"{round((1 - reading.target_share) * 100)}% of this is {base_name}. "
                f"That is a normal first attempt. Try again and push the {target_name} share up.")
    if not reading.enough:
        return (f"{reading.words} words. Worth going further: the interesting problems "
                f"appear after the first easy sentences.")
    if reading.missed and not reading.used:
        return "None of the prompted words made it in. Try weaving one of them in."
    if reading.used and not reading.missed:
        return "Every prompted word, used. That is the exercise done."
    if reading.used:
        return f"Good: {', '.join(reading.used)} used. Missing: {', '.join(reading.missed)}."
    return f"{reading.words} words, {round(reading.target_share * 100)}% {target_name}."

"""Tests for the tutor's output shaping.

Almost all of this is about *length*. The model is a reasoning model with a
tendency to over-deliver: asked to explain a word it will give the complete
morphology, the regional variants, and a closing summary. In a 344px popover
mid-article that is unusable, so the prompt pins a shape and a guard catches the
cases where the prompt is ignored.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.tutor import Tutor, _trim_answer  # noqa: E402


class RecordingClient:
    """Answers with one canned payload and keeps every prompt it was given."""

    def __init__(self, payload):
        self.payload = payload
        self.prompts: list[str] = []

    def complete_json(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return self.payload, None


# --------------------------------------------------------------- trimming --


def test_a_short_answer_is_left_alone():
    answer = "- **Means:** a referral\n- **Watch out:** not “derivation”"
    assert _trim_answer(answer) == answer


def test_a_long_answer_is_cut_at_a_line_boundary():
    """The answer is bullets, so cutting between them keeps every surviving line
    whole."""
    answer = "\n".join(f"- **Point {i}:** " + "word " * 15 for i in range(12))
    trimmed = _trim_answer(answer, max_words=60)
    assert len(trimmed.split()) <= 60
    assert trimmed.startswith("- **Point 0:**")
    assert all(line.startswith("- **Point") for line in trimmed.splitlines())


def test_a_single_runaway_line_is_cut_at_a_sentence():
    answer = "- **Means:** " + ". ".join(f"sentence number {i} about the word" for i in range(20)) + "."
    trimmed = _trim_answer(answer, max_words=40)
    assert len(trimmed.split()) <= 45
    assert trimmed.endswith("."), "should not end mid-clause"


def test_trimming_never_returns_nothing():
    answer = "word " * 400
    trimmed = _trim_answer(answer, max_words=20)
    assert trimmed.strip(), "a pathological answer must still yield something"


def test_empty_input_is_handled():
    assert _trim_answer("") == ""
    assert _trim_answer("   ") == "   "


def test_the_guard_is_loose_enough_not_to_fire_normally():
    """The prompt asks for 60 words; the guard sits well above that so it only
    catches a genuine ramble rather than reshaping ordinary answers."""
    ordinary = "\n".join([
        "- **Means:** a referral that leads to an appointment on the same day, "
        "rather than just advice to come back later",
        "- **Grammar:** conllevar takes a plain noun here -- conlleva una visita -- "
        "with no preposition, so it reads as entails or involves",
        "- **Watch out:** derivación is not \"derivation\" in clinical Spanish, and "
        "el mismo día takes no en",
    ])
    assert 50 < len(ordinary.split()) < 100, "that is the length the prompt asks for"
    assert _trim_answer(ordinary) == ordinary

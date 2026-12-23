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

from app.tutor import _trim_answer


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


# ----------------------------------------- cloze_candidates & sentence_translation --


def test_cloze_candidates_exact_match_missing_empty_and_llm_error():
    from app.llm import LLMError
    from app.tutor import Tutor

    class ClozeClient:
        def __init__(self, response=None, error: Exception | None = None):
            self.response = response
            self.error = error
            self.calls: list[tuple[str, dict]] = []

        def complete_json(self, prompt: str, **kwargs):
            self.calls.append((prompt, kwargs))
            if self.error is not None:
                raise self.error
            return self.response, None

    # Exact substring blanking (only first occurrence replaced)
    ok_client = ClozeClient(response={"surface": "volverse"})
    tutor = Tutor(ok_client)  # type: ignore[arg-type]
    sentence = "Al volverse hacia la puerta, pudo volverse a reír."
    blanked = tutor.cloze_candidates(word="volver", sentence=sentence)
    assert blanked == "Al _____ hacia la puerta, pudo volverse a reír."
    assert len(ok_client.calls) == 1
    assert '"volver"' in ok_client.calls[0][0]
    assert ok_client.calls[0][1]["attempts"] == 1

    # Non-matching surface -> None
    nomatch_client = ClozeClient(response={"surface": "inexistente"})
    assert Tutor(nomatch_client).cloze_candidates(word="volver", sentence=sentence) is None  # type: ignore[arg-type]

    # Empty surface -> None
    empty_client = ClozeClient(response={"surface": "   "})
    assert Tutor(empty_client).cloze_candidates(word="volver", sentence=sentence) is None  # type: ignore[arg-type]

    # LLMError -> fallback to None
    err_client = ClozeClient(error=LLMError("upstream timeout"))
    assert Tutor(err_client).cloze_candidates(word="volver", sentence=sentence) is None  # type: ignore[arg-type]


def test_sentence_translation_prompt_dispatch_and_whitespace_trimming():
    from app.llm import LLMResult
    from app.tutor import GLOSS_TIMEOUT, Tutor

    class TranslateClient:
        def __init__(self, text: str):
            self.text = text
            self.calls: list[tuple[str, dict]] = []

        def complete(self, prompt: str, **kwargs):
            self.calls.append((prompt, kwargs))
            return LLMResult(text=self.text, model="test-model", latency_ms=10)

    client = TranslateClient("   The train arrives at midnight. \n  ")
    tutor = Tutor(client)  # type: ignore[arg-type]
    translated = tutor.sentence_translation(
        sentence="El tren llega a medianoche.",
        target="English",
    )
    assert translated == "The train arrives at midnight."
    assert len(client.calls) == 1
    prompt, kwargs = client.calls[0]
    assert "English" in prompt
    assert "El tren llega a medianoche." in prompt
    assert kwargs["max_tokens"] == 600
    assert kwargs["temperature"] == 0.0
    assert kwargs["timeout"] == GLOSS_TIMEOUT
    assert kwargs["attempts"] == 2
    assert kwargs["system"] == tutor.pair.translation_system_prompt("English")


def test_tutor_helper_edge_cases():
    from app.tutor import _as_dict, _count_answer_units

    assert _as_dict({"a": 1}) == {"a": 1}
    assert _as_dict([1, 2]) == {"items": [1, 2]}
    assert _as_dict("scalar") == {}

    assert _count_answer_units("", None) == 0
    assert _count_answer_units("日本語の文章を読む", None) >= 4


"""LLM prompt templates parameterized by language pair."""

from __future__ import annotations


def tutor_system_prompt(base_name: str, target_name: str) -> str:
    """Tutor system prompt parameterized for a base/target language pair."""
    return (
        f"You are the tutor inside a diglot reader: an app where a {base_name} speaker "
        f"learns {target_name} by reading articles that weave {target_name} into "
        f"{base_name} prose. You are precise, you never pad, and you always answer in "
        f"the JSON shape you are asked for. Glosses and explanations are in {base_name}; "
        f"target-language material stays in {target_name}."
    )


def translation_system_prompt(target_name: str) -> str:
    """System prompt for direct sentence translation into an arbitrary target language."""
    return (
        f"You are a precise translator inside a language-learning reader. "
        f"Translate faithfully into {target_name} and return only the translation, "
        f"with no commentary or extra markup."
    )

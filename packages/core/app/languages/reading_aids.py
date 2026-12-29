"""Declarative script and phonetic reading-aid specification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

_READING_AID_STR_FIELDS = (
    "prompt_hint",
    "prompt_rule",
    "strip_pattern",
    "card_field",
    "card_label",
    "card_placeholder",
    "card_lang",
    "hydrate_script_pattern",
    "aid_script_pattern",
    "base_script_pattern",
)


@dataclass(frozen=True)
class ReadingAid:
    """Declarative script or phonetic reading-aid capability for a language."""

    id: str
    label: str
    kind: str  # "ruby" | "inline" | "phonetic"
    default_mode: str = "off"  # "adaptive" | "all" | "off" | "on"
    applies_to: str = "target"  # "base" | "target" | "both"
    modes: tuple[str, ...] = ("adaptive", "all", "off")
    prompt_hint: str = ""
    prompt_rule: str = ""
    strip_pattern: str = ""
    card_field: str = ""
    card_label: str = ""
    card_placeholder: str = ""
    card_lang: str = ""
    hydrate_script_pattern: str = ""
    split_trailing_okurigana: bool = False
    aid_script_pattern: str = ""
    base_script_pattern: str = ""

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "kind": self.kind,
            "default_mode": self.default_mode,
            "applies_to": self.applies_to,
            "modes": list(self.modes),
        }

    def to_dict(self) -> dict[str, Any]:
        out = self.to_summary_dict()
        for name in _READING_AID_STR_FIELDS:
            val = getattr(self, name)
            if val:
                out[name] = val
        if self.split_trailing_okurigana:
            out["split_trailing_okurigana"] = True
        return out


__all__ = ["ReadingAid"]

"""Tests for CEFR guidance inheritance and field-level overrides in ``build_pair``."""

from __future__ import annotations

import copy
import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
CORE = ROOT / "packages" / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from app.languages import (  # noqa: E402
    EN_ES_PAIR,
    EN_FR_PAIR,
    EN_JA_PAIR,
    EN_KO_PAIR,
    JA_KO_PAIR,
    JA_PROFILE,
    KO_PROFILE,
    build_pair,
)
from app.languages.pairs import en_es, en_fr, en_ja, en_ko, ja_ko  # noqa: E402
from app.levels import level_for  # noqa: E402

CEFR_CODES = ("A1", "A2", "B1", "B2", "C1")
GUIDANCE_FIELDS = ("grammar", "vocabulary", "gloss_rate")


def test_removed_pair_level_cefr_guidance_constants() -> None:
    assert not hasattr(en_es, "EN_ES_CEFR_GUIDANCE")
    assert not hasattr(en_fr, "EN_FR_CEFR_GUIDANCE")
    assert not hasattr(en_ja, "EN_JA_CEFR_GUIDANCE")
    assert not hasattr(en_ko, "EN_KO_CEFR_GUIDANCE")
    assert not hasattr(ja_ko, "JA_KO_CEFR_GUIDANCE")


@pytest.mark.parametrize(
    ("pair", "expected_a1_gloss", "expected_a2_gloss"),
    [
        (EN_ES_PAIR, "almost every Spanish phrase", "most Spanish phrases"),
        (EN_FR_PAIR, "almost every French phrase", "most French phrases"),
        (EN_JA_PAIR, "almost every Japanese phrase", "most Japanese phrases"),
        (EN_KO_PAIR, "almost every Korean phrase", "most Korean phrases"),
    ],
)
def test_builtin_pairs_inherit_target_cefr_guidance_with_zero_output_diffs(
    pair,
    expected_a1_gloss: str,
    expected_a2_gloss: str,
) -> None:
    # Pair inherits exact raw guidance templates from its target profile.
    assert pair.cefr_guidance == pair.target.cefr_guidance
    assert pair.cefr_guidance is not pair.target.cefr_guidance

    # level_for() output matches a freshly inherited pair across all 15 level fields.
    inherited = build_pair(pair.base, pair.target)
    for code in CEFR_CODES:
        actual = level_for(code, pair=pair)
        expected = level_for(code, pair=inherited)
        for field in GUIDANCE_FIELDS:
            value = getattr(actual, field)
            assert value == getattr(expected, field), f"{pair.id} {code}.{field} mismatch"
            assert "{base}" not in value and "{target}" not in value

    assert level_for("A1", pair=pair).gloss_rate == expected_a1_gloss
    assert level_for("A2", pair=pair).gloss_rate == expected_a2_gloss


def test_ja_ko_inherits_ko_profile_and_preserves_prior_overrides() -> None:
    expected_overrides = {
        ("A1", "vocabulary"): (
            "high-frequency everyday nouns, time expressions, and concrete verbs "
            "for food, travel, family, and daily routines."
        ),
        ("A2", "vocabulary"): (
            "common daily verbs, descriptive adjectives, and frequent Sino-Korean "
            "compounds that echo Japanese vocabulary."
        ),
        ("B1", "grammar"): (
            "noun-modifying clauses (-(으)ㄴ, -는, -(으)ㄹ), indirect speech (-다고 하다), "
            "expressing ability/obligation (-(으)ㄹ 수 있다, -아야/어야 하다), and natural plain style (-다)."
        ),
        ("B2", "vocabulary"): (
            "editorial, cultural, and academic vocabulary, nuanced adverbs, and "
            "collocations where literal Japanese equivalents diverge."
        ),
    }

    inherited = build_pair(JA_PROFILE, KO_PROFILE)
    for code in CEFR_CODES:
        actual = level_for(code, pair=JA_KO_PAIR)
        expected = level_for(code, pair=inherited)
        for field in GUIDANCE_FIELDS:
            value = getattr(actual, field)
            assert "{base}" not in value
            assert "{target}" not in value
            if (code, field) in expected_overrides:
                assert value == expected_overrides[(code, field)], (
                    f"ja-ko {code}.{field} should preserve prior override"
                )
                assert value != getattr(expected, field)
            else:
                assert value == getattr(expected, field), (
                    f"ja-ko {code}.{field} should inherit KO_PROFILE"
                )


def test_cefr_guidance_overrides_propagates_profile_updates() -> None:
    updated_guidance = copy.deepcopy(KO_PROFILE.cefr_guidance)
    updated_guidance["B1"]["grammar"] = "updated Korean B1 grammar rule"
    updated_ko = replace(KO_PROFILE, cefr_guidance=updated_guidance)

    override_vocab = "Sino-Korean override for A2"
    pair = build_pair(
        JA_PROFILE,
        updated_ko,
        cefr_guidance_overrides={"A2": {"vocabulary": override_vocab}},
    )

    assert level_for("B1", pair=pair).grammar == "updated Korean B1 grammar rule"
    assert level_for("A2", pair=pair).vocabulary == override_vocab
    assert level_for("A2", pair=pair).grammar == level_for("A2", pair=build_pair(JA_PROFILE, updated_ko)).grammar


def test_cefr_guidance_overrides_does_not_mutate_target_profile_or_caller_dict() -> None:
    original_ko_guidance = copy.deepcopy(KO_PROFILE.cefr_guidance)
    overrides = {
        "A2": {"vocabulary": "custom A2 vocabulary"},
        "C2": {"grammar": "custom C2 grammar", "vocabulary": "custom C2 vocabulary"},
    }
    original_overrides = copy.deepcopy(overrides)

    pair = build_pair(JA_PROFILE, KO_PROFILE, cefr_guidance_overrides=overrides)

    assert KO_PROFILE.cefr_guidance == original_ko_guidance
    assert pair.cefr_guidance["A2"]["vocabulary"] == "custom A2 vocabulary"
    assert pair.cefr_guidance["A2"]["grammar"] == original_ko_guidance["A2"]["grammar"]
    assert pair.cefr_guidance["C2"] == {
        "grammar": "custom C2 grammar",
        "vocabulary": "custom C2 vocabulary",
    }

    # Mutating the resulting pair must not leak back to target profile or caller overrides.
    pair.cefr_guidance["A2"]["vocabulary"] = "mutated"
    pair.cefr_guidance["B1"]["grammar"] = "mutated"
    pair.cefr_guidance["C2"]["grammar"] = "mutated"
    assert KO_PROFILE.cefr_guidance == original_ko_guidance
    assert overrides == original_overrides


def test_cefr_guidance_overrides_works_when_target_guidance_is_empty() -> None:
    empty_target = replace(KO_PROFILE, cefr_guidance={})
    pair = build_pair(
        JA_PROFILE,
        empty_target,
        cefr_guidance_overrides={"A1": {"vocabulary": "starter vocab"}},
    )
    assert pair.cefr_guidance == {"A1": {"vocabulary": "starter vocab"}}
    assert empty_target.cefr_guidance == {}


def test_build_pair_rejects_conflicting_cefr_guidance_and_overrides() -> None:
    with pytest.raises(ValueError, match="cefr_guidance"):
        build_pair(
            JA_PROFILE,
            KO_PROFILE,
            cefr_guidance={"A1": {"grammar": "full replacement"}},
            cefr_guidance_overrides={"A2": {"vocabulary": "override"}},
        )

    with pytest.raises(ValueError, match="cefr_guidance"):
        build_pair(
            JA_PROFILE,
            KO_PROFILE,
            cefr_guidance={},
            cefr_guidance_overrides={},
        )


def test_build_pair_full_cefr_guidance_replacement_is_preserved_and_copied() -> None:
    original_ko_guidance = copy.deepcopy(KO_PROFILE.cefr_guidance)
    replacement = {"A1": {"grammar": "custom only"}}
    pair = build_pair(JA_PROFILE, KO_PROFILE, cefr_guidance=replacement)

    assert pair.cefr_guidance == {"A1": {"grammar": "custom only"}}
    assert KO_PROFILE.cefr_guidance == original_ko_guidance

    pair.cefr_guidance["A1"]["grammar"] = "mutated"
    assert replacement["A1"]["grammar"] == "custom only"

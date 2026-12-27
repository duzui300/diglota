"""Tests for the import difficulty settings.

Three dials that must stay independent: the *level* decides what kind of Spanish
a lesson may contain, the *amount* decides how much of it there is, and the
*weave* decides what unit it arrives in. Most of these tests are about that
independence holding, because it is the thing that would quietly break if one
were folded into another.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import levels

# ------------------------------------------------------------------ lookup --


def test_every_level_is_known():
    for level in levels.LEVELS:
        assert levels.resolve_level(level.code) is level


def test_lookup_is_case_insensitive():
    assert levels.resolve_level("b1").code == "B1"
    assert levels.resolve_level("B2").code == "B2"


def test_unknown_levels_fall_back_to_auto():
    for value in (None, "", "Z9", "advanced", "  "):
        assert levels.resolve_level(value).code == "auto"


def test_auto_is_offered_as_a_choice():
    codes = [level["code"] for level in levels.options()["levels"]]
    assert "auto" in codes
    assert codes[-1] == "auto", "auto goes last, as the fallback"


# ------------------------------------------------------------------ amount --


def test_amount_defaults_to_the_levels_suggestion():
    for code in ("A1", "A2", "B1", "B2", "C1"):
        level = levels.resolve_level(code)
        assert levels.clamp_ratio(None, level) == pytest.approx(level.suggested_ratio)


def test_choices_are_ordered_by_difficulty():
    ratios = [level.suggested_ratio for level in levels.LEVELS]
    assert ratios == sorted(ratios)
    assert ratios[0] < ratios[-1]


def test_an_explicit_amount_overrides_the_level():
    """Someone reading B2 but wanting a light weave must get a light weave."""
    level = levels.resolve_level("B2")
    assert levels.clamp_ratio(0.22, level) == pytest.approx(0.22)
    assert levels.clamp_ratio(0.22, level) != pytest.approx(level.suggested_ratio)


def test_amounts_are_clamped_to_a_usable_range():
    level = levels.resolve_level("B1")
    assert levels.clamp_ratio(0.01, level) == pytest.approx(levels.MIN_RATIO)
    assert levels.clamp_ratio(0.99, level) == pytest.approx(levels.MAX_RATIO)
    assert levels.clamp_ratio(-3, level) == pytest.approx(levels.MIN_RATIO)


def test_a_percentage_is_accepted_as_well_as_a_fraction():
    """A slider sends 40; an API client might send 0.40. Both mean the same."""
    level = levels.resolve_level("auto")
    assert levels.clamp_ratio(40, level) == pytest.approx(0.40)
    assert levels.clamp_ratio(0.40, level) == pytest.approx(0.40)


def test_nonsense_amounts_fall_back_to_the_suggestion():
    level = levels.resolve_level("B1")
    assert levels.clamp_ratio("half", level) == pytest.approx(level.suggested_ratio)


def test_tolerance_scales_with_the_target():
    """±0.14 is most of a light weave and a fraction of an immersion one, so a
    fixed tolerance would be too slack in one case and too strict in the other."""
    light = levels.tolerance_for(0.22)
    heavy = levels.tolerance_for(0.68)
    assert light < heavy
    assert levels.tolerance_for(0.05) >= 0.06, "never so tight it cannot be hit"
    assert levels.tolerance_for(0.95) <= 0.14, "never so slack it means nothing"


# ------------------------------------------------------------- description --


def test_description_names_the_amount_and_the_feel():
    level = levels.resolve_level("A1")
    text = levels.describe(level, level.suggested_ratio)
    assert "22%" in text
    assert "Beginner" in text
    assert len(text) < 220, "it is a caption, not a paragraph"


def test_description_for_auto_does_not_pretend_to_be_a_level():
    text = levels.describe(levels.resolve_level(None), 0.38)
    assert "auto" not in text.lower() or "app will" in text
    assert "The app will judge" in text


def test_the_description_names_what_is_being_woven():
    """The same three controls serve an imported article and a piece the reader
    wrote themselves, and a dialog about someone's own writing calling it "the
    article" is the kind of small wrongness that makes an app feel careless."""
    level = levels.resolve_level("auto")
    assert "from the article itself" in levels.describe(level, 0.38)
    assert "from the piece itself" in levels.describe(level, 0.38, what="piece")


def test_description_changes_with_the_amount():
    level = levels.resolve_level("B1")
    assert levels.describe(level, 0.20) != levels.describe(level, 0.68)


# -------------------------------------------------------- the two are free --


def test_every_level_can_be_paired_with_every_amount():
    """The dials are meant to be independent: a light weave of advanced Spanish
    is a legitimate thing to ask for."""
    seen = set()
    for level in levels.LEVELS:
        for ratio in (levels.MIN_RATIO, 0.38, levels.MAX_RATIO):
            resolved = levels.clamp_ratio(ratio, level)
            assert levels.MIN_RATIO <= resolved <= levels.MAX_RATIO
            seen.add((level.code, round(resolved, 2)))
    assert len(seen) == len(levels.LEVELS) * 3, "some combination was collapsed"


def test_options_payload_is_serialisable():
    import json

    payload = levels.options()
    assert json.loads(json.dumps(payload)) == payload
    for level in payload["levels"]:
        assert {"code", "name", "grammar", "vocabulary", "gloss_rate", "suggested_ratio"} <= set(level)
    assert payload["min_ratio"] < payload["max_ratio"]
    assert len(payload["amounts"]) >= 3
    # The dialog renders the grain from this payload, so it has to be complete
    # enough to choose between the forms without any other data.
    assert [w["code"] for w in payload["weaves"]] == list(levels.BY_WEAVE)
    for weave in payload["weaves"]:
        assert {"code", "name", "blurb", "example"} <= set(weave)


# -------------------------------------------------------------------- grain --


def test_there_are_two_ways_for_the_languages_to_mix():
    assert len(levels.WEAVES) == 2
    assert set(levels.BY_WEAVE) == {"chunk", "sentence"}
    for weave in levels.WEAVES:
        assert len(weave.name) > 5, weave
        assert len(weave.blurb) > 40, weave
        assert len(weave.instruction) > 80, weave
        assert "in:" in weave.example and "out:" in weave.example, weave


def test_only_one_form_forbids_mixing_inside_a_sentence():
    """The permission runs one way: the strict form forbids something the mixed
    form allows, and the mixed form forbids nothing the strict form does. A
    reader choosing between them is choosing whether the two languages may share
    a sentence -- not choosing a difficulty."""
    mixed = levels.resolve_weave("chunk")
    strict = levels.resolve_weave("sentence")
    assert mixed.mixes_within_a_sentence is True
    assert strict.mixes_within_a_sentence is False
    assert "never mix the two languages inside" in strict.instruction
    assert "Mixed sentences are allowed here" in mixed.instruction


def test_the_mixed_form_permits_sentences_and_paragraphs_too():
    """It is the form that lets the weaver choose the unit, so it must not read
    as a rule that every sentence has to be half English. An earlier version said
    "swap a single short phrase and leave the rest alone", which forbade
    translating a whole sentence -- a perfectly good way to spend 22% of a
    paragraph, and the reader does not care which unit the Spanish arrived in."""
    mixed = levels.resolve_weave("chunk")
    assert "translate the whole sentence" in mixed.instruction
    assert "whole sentence" in mixed.example.lower()
    assert "leave the rest alone" not in mixed.instruction


def test_the_two_examples_are_different_and_show_their_own_form():
    """Shown side by side in the import dialog, so identical examples would
    teach nothing -- and the mixed one has to actually demonstrate a mixed
    sentence, which is the whole difference."""
    mixed, strict = levels.resolve_weave("chunk"), levels.resolve_weave("sentence")
    assert mixed.example != strict.example
    assert "but it forced them to evolve" in mixed.example, "a sentence half Spanish"
    assert "stay entirely English" in strict.example


def test_the_grain_is_chosen_not_guessed():
    assert levels.resolve_weave("sentence").code == "sentence"
    assert levels.resolve_weave("chunk").code == "chunk"
    assert levels.resolve_weave("  sentence  ").code == "sentence"
    # ...and the name is accepted, because the name is what goes in the file
    assert levels.resolve_weave("Whole sentences only").code == "sentence"
    assert levels.resolve_weave("Mixed, as it reads best").code == "chunk"
    # Anything unrecognised falls back to the default rather than raising: the
    # front matter is a format people edit by hand, and a typo in one line of it
    # should not make a lesson unreadable.
    assert levels.resolve_weave(None).code == levels.DEFAULT_WEAVE
    assert levels.resolve_weave("").code == levels.DEFAULT_WEAVE
    assert levels.resolve_weave("junk").code == levels.DEFAULT_WEAVE
    # A fragment that fits both names is genuinely ambiguous and is not guessed
    # at -- picking one silently is how "whole sentences" turns into a mixed
    # weave, which is the failure this whole dial exists to prevent.
    assert levels.resolve_weave("e").code == levels.DEFAULT_WEAVE


def test_a_weave_object_passes_through_the_resolver():
    """Every function threads "a code or a weave" through to the next one, so
    this has to accept what it just returned. The version that only understood
    strings returned the *default* for a weave -- so asking for whole sentences
    quietly produced mixed ones, and the prompts were identical."""
    strict = levels.resolve_weave("sentence")
    assert levels.resolve_weave(strict) is strict
    assert levels.tolerance_for(0.30, strict) != levels.tolerance_for(0.30, levels.resolve_weave("chunk"))


def test_sentence_grain_is_allowed_to_miss_by_more():
    """Because the amount is quantised by sentences: a five-sentence paragraph
    can be 0%, 20% or 40% Spanish and nothing in between, so a tolerance tight
    enough to be meaningful at phrase level is unattainable here, and the retry
    loop would spin."""
    for target in (0.22, 0.38, 0.60):
        loose = levels.tolerance_for(target, "sentence")
        tight = levels.tolerance_for(target, "chunk")
        assert loose > tight, target
        assert 0.10 <= loose <= 0.20, (target, loose)


def test_the_description_says_what_the_grain_feels_like():
    level = levels.resolve_level("auto")
    mixed = levels.describe(level, 0.22, "chunk")
    strict = levels.describe(level, 0.22, "sentence")
    assert "bursts" in mixed, mixed
    assert "a Spanish sentence every few lines" in strict, strict
    assert mixed != strict
    # At a high amount the sentence form is described as Spanish throughout,
    # not as a scattering of sentences.
    assert "nearly every sentence is Spanish" in levels.describe(level, 0.70, "sentence")


def test_the_grain_does_not_change_the_amount():
    """Three dials, independent. Choosing whole sentences must not quietly move
    the number the reader set."""
    level = levels.resolve_level("B1")
    for _weave in levels.BY_WEAVE:
        assert levels.clamp_ratio(0.45, level) == 0.45
        assert levels.clamp_ratio(None, level) == level.suggested_ratio


# ------------------------------------------- native proficiency scales --


def test_c2_and_native_scale_resolution_and_normalization():
    from app.languages import EN_ES_PAIR, EN_JA_PAIR, EN_KO_PAIR, EN_ZH_PAIR

    # C2 works with and without pair
    assert levels.resolve_level("C2").code == "C2"
    assert levels.resolve_level("c2", pair=EN_ES_PAIR).code == "C2"
    assert levels.resolve_level("C2", pair=EN_ES_PAIR).name == "Mastery"

    # Native scales keep native codes, normalize case/spacing, and inherit CEFR band guidance
    ja_n3 = levels.resolve_level("  n3  ", pair=EN_JA_PAIR)
    assert ja_n3.code == "N3"
    assert ja_n3.name == "Intermediate"
    assert ja_n3.grammar == levels.level_for("B1", pair=EN_JA_PAIR).grammar
    assert ja_n3.vocabulary == levels.level_for("B1", pair=EN_JA_PAIR).vocabulary
    assert ja_n3.gloss_rate == levels.level_for("B1", pair=EN_JA_PAIR).gloss_rate
    assert ja_n3.suggested_ratio == pytest.approx(levels.level_for("B1", pair=EN_JA_PAIR).suggested_ratio)

    ko_t3 = levels.resolve_level("topik  ii-3", pair=EN_KO_PAIR)
    assert ko_t3.code == "TOPIK II-3"
    assert ko_t3.grammar == levels.level_for("B1", pair=EN_KO_PAIR).grammar
    assert levels.resolve_level("TOPIK II 6", pair=EN_KO_PAIR).code == "TOPIK II-6"

    zh_h4 = levels.resolve_level("hsk  4", pair=EN_ZH_PAIR)
    assert zh_h4.code == "HSK 4"
    assert zh_h4.grammar == levels.level_for("B2", pair=EN_ZH_PAIR).grammar
    assert levels.resolve_level("HSK4", pair=EN_ZH_PAIR).code == "HSK 4"

    # Cross-scale codes or missing pair fall back safely to auto
    assert levels.resolve_level("N3").code == "auto"
    assert levels.resolve_level("N3", pair=EN_ES_PAIR).code == "auto"
    assert levels.resolve_level("N3", pair=EN_KO_PAIR).code == "auto"
    assert levels.resolve_level("B1", pair=EN_JA_PAIR).code == "auto"

    # Passing a native Level instance through describe/level_for preserves its native code
    desc = levels.describe(ja_n3, ja_n3.suggested_ratio, pair=EN_JA_PAIR)
    assert "Japanese" in desc
    assert "Intermediate" in desc


def test_options_emits_native_proficiency_scales_for_each_pair():
    from app.languages import EN_ES_PAIR, EN_JA_PAIR, EN_KO_PAIR, EN_ZH_PAIR

    assert [lvl["code"] for lvl in levels.options(pair=EN_JA_PAIR)["levels"]] == [
        "N5", "N4", "N3", "N2", "N1", "auto",
    ]
    assert [lvl["code"] for lvl in levels.options(pair=EN_KO_PAIR)["levels"]] == [
        "TOPIK I-1", "TOPIK I-2", "TOPIK II-3", "TOPIK II-4", "TOPIK II-5", "TOPIK II-6", "auto",
    ]
    assert [lvl["code"] for lvl in levels.options(pair=EN_ZH_PAIR)["levels"]] == [
        "HSK 1", "HSK 2", "HSK 3", "HSK 4", "HSK 5", "HSK 6", "auto",
    ]
    assert [lvl["code"] for lvl in levels.options(pair=EN_ES_PAIR)["levels"]] == [
        "A1", "A2", "B1", "B2", "C1", "auto",
    ]


def test_validate_profile_level_strictly_validates_against_target_profile():
    from app.languages import EN_JA_PAIR, EN_KO_PAIR, EN_ZH_PAIR

    assert levels.validate_profile_level("n3", pair=EN_JA_PAIR) == "N3"
    assert levels.validate_profile_level("topik  ii-4", pair=EN_KO_PAIR) == "TOPIK II-4"
    assert levels.validate_profile_level("hsk4", pair=EN_ZH_PAIR) == "HSK 4"

    # Rejects cross-scale, unknown, empty, or non-string values
    assert levels.validate_profile_level("B1", pair=EN_JA_PAIR) is None
    assert levels.validate_profile_level("N9", pair=EN_JA_PAIR) is None
    assert levels.validate_profile_level("intermediate", pair=EN_ZH_PAIR) is None
    assert levels.validate_profile_level("", pair=EN_KO_PAIR) is None
    assert levels.validate_profile_level(None, pair=EN_KO_PAIR) is None
    assert levels.validate_profile_level(4, pair=EN_ZH_PAIR) is None


def test_import_api_routes_and_service_handle_native_scales(tmp_path):
    from fastapi.testclient import TestClient

    from app.api import create_app
    from app.config import Settings
    from app.runtime import App

    settings = Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data")
    app_state = App(settings)
    client = TestClient(create_app(app_state))

    for pair_id, expected_codes, sample_level in (
        ("en-ja", ["N5", "N4", "N3", "N2", "N1", "auto"], "N3"),
        ("en-ko", ["TOPIK I-1", "TOPIK I-2", "TOPIK II-3", "TOPIK II-4", "TOPIK II-5", "TOPIK II-6", "auto"], "TOPIK II-3"),
        ("en-zh", ["HSK 1", "HSK 2", "HSK 3", "HSK 4", "HSK 5", "HSK 6", "auto"], "HSK 4"),
        ("en-es", ["A1", "A2", "B1", "B2", "C1", "auto"], "B2"),
    ):
        switch_res = client.post(
            "/api/import/pair",
            json={"active_pair": pair_id, "level": sample_level},
        )
        assert switch_res.status_code == 200
        body = switch_res.json()
        assert [lvl["code"] for lvl in body["options"]["levels"]] == expected_codes
        assert body["preview"]["level"] == sample_level

        opts_res = client.get("/api/import/options")
        assert opts_res.status_code == 200
        assert [lvl["code"] for lvl in opts_res.json()["levels"]] == expected_codes

        prev_res = client.post("/api/import/preview", json={"level": sample_level})
        assert prev_res.status_code == 200
        assert prev_res.json()["level"] == sample_level


def test_import_service_start_import_resolves_native_level_with_pair(tmp_path):
    from app.config import Settings
    from app.runtime import App
    from app.services.imports import ImportService

    settings = Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data")
    application = App(settings)

    submitted: list[dict] = []

    class FakeJobs:
        active = 1

        def submit(self, **kwargs):
            submitted.append(kwargs)
            return type("FakeJob", (), {"id": "j1", "status": "queued"})()

    service = ImportService(
        settings=settings,
        store=application.store,
        library=application.library,
        jobs=FakeJobs(),  # type: ignore[arg-type]
        weave_cache=application.weave_cache,
        get_active_pair=lambda: application.active_pair,
        get_weave_tutor=lambda: object(),  # type: ignore[return-value]
    )
    service.start_import(
        None,
        "Tokyo Walk",
        level="n3",
        ratio=None,
        weave="chunk",
        text="Walking through a quiet neighborhood in Tokyo at dusk.",
        language_pair="en-ja",
    )
    assert len(submitted) == 1
    assert submitted[0]["language_pair"] == "en-ja"
    assert submitted[0]["retry_params"]["level"] == "N3"
    assert "N3," in submitted[0]["title"]


def test_choose_focus_vocabulary_and_pipeline_persist_inferred_native_level(tmp_path):
    from app import ingest
    from app.config import Settings
    from app.languages import EN_JA_PAIR, EN_ZH_PAIR
    from app.llm import LLMResult

    class FakeClient:
        model = "fake-model"
        is_local = False

        def __init__(self, returned_level: str, woven_text: str) -> None:
            self.returned_level = returned_level
            self.woven_text = woven_text

        def complete_json(self, prompt: str, **kwargs):
            if '"items"' in prompt:
                return (
                    {
                        "items": [
                            {"target": "茶馆", "gloss": "teahouse", "kind": "noun", "why": "central"},
                            {"target": "市场", "gloss": "market", "kind": "noun", "why": "common"},
                        ],
                        "level": self.returned_level,
                    },
                    LLMResult(text="{}"),
                )
            return (
                {
                    "vocab": [{"term": "茶馆", "gloss": "teahouse", "examples": ["老茶馆 (old teahouse)"]}],
                    "grammar": [{"title": "Measure words", "example": "茶馆", "explanation": "Basic usage."}],
                },
                LLMResult(text="{}"),
            )

        def complete(self, prompt: str, **kwargs):
            return LLMResult(text=self.woven_text)

    # Direct choose_focus_vocabulary validation
    valid_focus = ingest.choose_focus_vocabulary(
        FakeClient("hsk 4", ""), title="Tea", text="The quiet teahouse opens at dawn.", pair=EN_ZH_PAIR
    )
    assert isinstance(valid_focus, list)
    assert valid_focus.inferred_level == "HSK 4"

    invalid_focus = ingest.choose_focus_vocabulary(
        FakeClient("B2", ""), title="Tea", text="The quiet teahouse opens at dawn.", pair=EN_ZH_PAIR
    )
    assert invalid_focus.inferred_level is None

    # Full pipeline with level="auto" persists validated native level
    source_text = (
        "Morning Tea\n\n"
        + ("Every morning the neighborhood wakes slowly around the quiet wooden teahouse near the river. " * 6)
    )
    woven_zh = (
        "Every morning the neighborhood wakes slowly around the quiet **茶馆** (*teahouse*) near the **市场** (*market*). "
        "在老茶馆里，人们喝茶聊天，享受安静的早晨时光。 "
        "Neighbors gather with warm cups before the busy streets fill with bicycles and voices."
    )
    settings = Settings(corpus_dir=tmp_path / "c1", data_dir=tmp_path / "d1")
    report_valid = ingest.import_article(
        text=source_text,
        settings=settings,
        tutor=FakeClient("hsk 4", woven_zh),
        level_code="auto",
        pair=EN_ZH_PAIR,
        min_words=10,
    )
    assert report_valid["level"] == "HSK 4"
    assert report_valid["level_estimated"] is True

    # Invalid LLM-inferred level falls back to None rather than storing unvalidated text
    settings_invalid = Settings(corpus_dir=tmp_path / "c2", data_dir=tmp_path / "d2")
    report_invalid = ingest.import_article(
        text=source_text,
        settings=settings_invalid,
        tutor=FakeClient("NOT A REAL LEVEL", woven_zh),
        level_code="auto",
        pair=EN_ZH_PAIR,
        min_words=10,
    )
    assert report_invalid["level"] is None

    # Explicit native level on en-ja persists N3
    woven_ja = (
        "Every morning the neighborhood wakes slowly around the quiet **茶館** (*teahouse*) near the **市場** (*market*). "
        "朝の静かな通りで人々が集まり、温かいお茶を飲みながら話します。 "
        "Neighbors gather with warm cups before the busy streets fill with bicycles and voices."
    )
    settings_ja = Settings(corpus_dir=tmp_path / "c3", data_dir=tmp_path / "d3")
    report_ja = ingest.import_article(
        text=source_text,
        settings=settings_ja,
        tutor=FakeClient("N5", woven_ja),
        level_code="N3",
        pair=EN_JA_PAIR,
        min_words=10,
    )
    assert report_ja["level"] == "N3"
    assert report_ja["requested"]["level"] == "N3"
    assert report_ja["level_estimated"] is False

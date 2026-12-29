"""Tests for declarative ReadingAid metadata, synthetic profiles, and Southeast Asian script predicates."""

from __future__ import annotations

import re
from pathlib import Path

from app.ingest.prompts import _reading_aid_rules
from app.languages import LanguagePair, LanguageProfile, ReadingAid, get_pair
from app.languages.scripts import script_predicate
from app.languages.segmenters import CrossScriptSegmenter

ROOT = Path(__file__).resolve().parents[3]


def _make_pair(base: LanguageProfile, target: LanguageProfile) -> LanguagePair:
    return LanguagePair(
        id=f"{base.code}-{target.code}",
        base=base,
        target=target,
        segmenter=CrossScriptSegmenter(base.code, target.code, base.script, target.script),
        shelves=(("steady", 0.0, 1.0, "Steady reading"),),
    )


def test_reading_aid_serializes_declarative_fields() -> None:
    aid = ReadingAid(
        id="niqqud",
        label="Niqqud",
        kind="inline",
        default_mode="adaptive",
        applies_to="target",
        modes=("adaptive", "all", "off"),
        prompt_hint="Hebrew vowel points (e.g. שָׁלוֹם)",
        prompt_rule="- For Hebrew words, include inline niqqud vowel marks directly on consonants.",
        strip_pattern=r"[\u0591-\u05c7]",
        card_field="reading",
        card_label="Transliteration",
        card_placeholder="Latin transliteration (e.g. shalom)",
        card_lang="he-Latn",
        hydrate_script_pattern=r"[\u0590-\u05ff]",
        split_trailing_okurigana=True,
        aid_script_pattern=r"[A-Za-z]",
        base_script_pattern=r"[\u0590-\u05ff]",
    )
    summary = aid.to_summary_dict()
    assert set(summary.keys()) == {"id", "label", "kind", "default_mode", "applies_to", "modes"}

    full = aid.to_dict()
    assert full["prompt_rule"].startswith("- For Hebrew")
    assert full["strip_pattern"] == r"[\u0591-\u05c7]"
    assert full["card_field"] == "reading"
    assert full["card_label"] == "Transliteration"
    assert full["card_placeholder"] == "Latin transliteration (e.g. shalom)"
    assert full["card_lang"] == "he-Latn"
    assert full["hydrate_script_pattern"] == r"[\u0590-\u05ff]"
    assert full["split_trailing_okurigana"] is True
    assert full["aid_script_pattern"] == r"[A-Za-z]"
    assert full["base_script_pattern"] == r"[\u0590-\u05ff]"


def test_synthetic_inline_and_ruby_profiles_generate_prompt_rules_declaratively() -> None:
    en = get_pair("en-es").base

    he_profile = LanguageProfile(
        code="he",
        name="Hebrew",
        native_name="עברית",
        script="hebrew",
        direction="rtl",
        word_spaced=True,
        cased=False,
        word_pattern=r"[\u0590-\u05ff]+",
        reading_aids=(
            ReadingAid(
                id="niqqud",
                label="Niqqud",
                kind="inline",
                default_mode="adaptive",
                applies_to="target",
                modes=("adaptive", "all", "off"),
                prompt_hint="Hebrew vowel points directly on consonants (e.g. שָׁלוֹם)",
                strip_pattern=r"[\u0591-\u05c7]",
                card_field="reading",
                card_label="Transliteration",
                card_placeholder="e.g. shalom",
            ),
        ),
    )
    he_pair = _make_pair(en, he_profile)
    he_rules = _reading_aid_rules(he_pair)
    assert "Niqqud" in he_rules
    assert "שָׁלוֹם" in he_rules
    assert "{base|aid}" in he_rules

    th_profile = LanguageProfile(
        code="th",
        name="Thai",
        native_name="ไทย",
        script="thai",
        direction="ltr",
        word_spaced=False,
        cased=False,
        word_pattern=r"[\u0e00-\u0e7f]+",
        reading_aids=(
            ReadingAid(
                id="rtgs",
                label="RTGS",
                kind="ruby",
                default_mode="adaptive",
                applies_to="target",
                modes=("adaptive", "all", "off"),
                prompt_rule="- Attach RTGS phonetic romanization on Thai words using {thai|rtgs} syntax (e.g. {สวัสดี|sawatdi}).",
                card_field="reading",
                card_label="Thai romanization",
                card_placeholder="RTGS (e.g. sawatdi)",
            ),
        ),
    )
    th_pair = _make_pair(en, th_profile)
    th_rules = _reading_aid_rules(th_pair)
    assert "{thai|rtgs}" in th_rules
    assert "sawatdi" in th_rules


def test_southeast_asian_script_predicates_in_sync() -> None:
    assert script_predicate("thai")("ก") is True
    assert script_predicate("thai")("a") is False
    assert script_predicate("lao")("ກ") is True
    assert script_predicate("lao")("ก") is False
    assert script_predicate("khmer")("ក") is True
    assert script_predicate("khmer")("a") is False
    assert script_predicate("myanmar")("က") is True
    assert script_predicate("myanmar")("a") is False


def test_shared_modules_have_zero_hardcoded_aid_id_branches() -> None:
    hardcoded_re = re.compile(
        r"""(?:aid_id\s*==|aid\.id\s*===|aidId\s*===|aidIds\.has\(|includes\(|body\.aid-|body\[data-aid-)['"]?(?:furigana|pinyin|hanja|tashkeel)""",
        re.IGNORECASE,
    )
    targets = [
        ROOT / "packages/core/app/ingest/prompts.py",
        ROOT / "packages/ui/static/style.css",
        ROOT / "packages/ui/static/js/views/reader/prose-renderer.js",
        ROOT / "packages/ui/static/js/views/cards.js",
        ROOT / "packages/ui/static/js/views/cards/templates.js",
        ROOT / "packages/ui/static/js/lib/markdown.js",
        ROOT / "packages/ui/static/js/views/reader/aid-hydration.js",
    ]
    for path in targets:
        text = path.read_text(encoding="utf-8")
        match = hardcoded_re.search(text)
        assert match is None, f"Found hardcoded aid branch in {path.relative_to(ROOT)}: {match.group(0)}"

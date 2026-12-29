"""Tests for declarative ReadingAid metadata, synthetic profiles, and Southeast Asian script predicates."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.api.schemas.common import ReadingAidInfo
from app.config import Settings
from app.ingest.prompts import _reading_aid_rules
from app.languages import LanguagePair, LanguageProfile, ReadingAid, get_pair, list_profiles
from app.languages.scripts import script_predicate
from app.languages.segmenters import CrossScriptSegmenter
from app.runtime import App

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
        ROOT / "packages/ui/static/js/lib/language-reading-aids.js",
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

    aids_js = (ROOT / "packages/ui/static/js/lib/language-reading-aids.js").read_text(encoding="utf-8")
    assert "BUILTIN_READING_AID_DEFAULTS" not in aids_js
    assert "defaultReadingAids" not in aids_js
    assert re.search(r"\b(?:furigana|pinyin|hanja|tashkeel|ipa)\s*:", aids_js) is None


def test_all_builtin_reading_aids_have_complete_metadata_and_schema_parity() -> None:
    profiles = list_profiles()
    assert len(profiles) == 11
    for profile in profiles:
        assert profile.reading_aids, f"Expected reading aids on profile {profile.code}"
        for aid in profile.reading_aids:
            assert aid.card_field, f"{profile.code}.{aid.id} missing card_field"
            assert aid.card_label, f"{profile.code}.{aid.id} missing card_label"
            assert aid.card_placeholder, f"{profile.code}.{aid.id} missing card_placeholder"
            if aid.kind == "inline":
                assert aid.strip_pattern, f"{profile.code}.{aid.id} missing strip_pattern"
            if aid.kind == "ruby":
                assert aid.aid_script_pattern, f"{profile.code}.{aid.id} missing aid_script_pattern"
            raw = aid.to_dict()
            validated = ReadingAidInfo.model_validate(raw).model_dump(exclude_unset=True)
            assert validated == raw, f"ReadingAidInfo dropped fields for {profile.code}.{aid.id}"

    synthetic = ReadingAid(
        id="niqqud",
        label="Niqqud",
        kind="inline",
        default_mode="adaptive",
        applies_to="target",
        modes=("adaptive", "all", "off"),
        prompt_hint="Hebrew vowel points (e.g. שָׁלוֹם)",
        prompt_rule="- Include inline niqqud vowel marks.",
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
    raw_syn = synthetic.to_dict()
    assert ReadingAidInfo.model_validate(raw_syn).model_dump(exclude_unset=True) == raw_syn


def test_api_status_and_languages_preserve_all_declarative_reading_aid_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    application = App(settings)
    application.library.refresh()
    fastapi_app = create_app(application)

    with TestClient(fastapi_app) as client:
        langs_resp = client.get("/api/languages")
        assert langs_resp.status_code == 200
        langs_payload = langs_resp.json()
        profiles_by_code = {p["code"]: p for p in langs_payload["profiles"]}
        for profile in list_profiles():
            assert profile.code in profiles_by_code
            api_aids = {a["id"]: a for a in profiles_by_code[profile.code]["reading_aids"]}
            for aid in profile.reading_aids:
                assert api_aids[aid.id] == aid.to_dict(), (
                    f"/api/languages dropped or altered fields for {profile.code}.{aid.id}"
                )

        status_resp = client.get("/api/status")
        assert status_resp.status_code == 200
        status_payload = status_resp.json()
        es_ipa = status_payload["language"]["reading_aids"][0]
        assert es_ipa["id"] == "ipa"
        assert es_ipa["card_field"] == "ipa"
        assert es_ipa["card_label"] == "IPA"
        assert es_ipa["card_placeholder"] == "/.../"
        # ReadingAidSummary on StatusResponse.profiles remains compact
        summary_keys = {"id", "label", "kind", "default_mode", "applies_to", "modes"}
        for prof_summary in status_payload["profiles"]:
            for aid_summary in prof_summary["reading_aids"]:
                assert set(aid_summary.keys()) == summary_keys

        # Synthetic profile with all 10 declarative fields round-trips through /api/status and /api/languages
        en = get_pair("en-es").base
        syn_aid = ReadingAid(
            id="niqqud",
            label="Niqqud",
            kind="inline",
            default_mode="adaptive",
            applies_to="target",
            modes=("adaptive", "all", "off"),
            prompt_hint="Hebrew vowel points (e.g. שָׁלוֹם)",
            prompt_rule="- Include inline niqqud vowel marks.",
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
        syn_profile = LanguageProfile(
            code="he",
            name="Hebrew",
            native_name="עברית",
            script="hebrew",
            direction="rtl",
            word_spaced=True,
            cased=False,
            word_pattern=r"[\u0590-\u05ff]+",
            reading_aids=(syn_aid,),
        )
        syn_pair = _make_pair(en, syn_profile)

        from app.api.routes import system as system_routes

        monkeypatch.setattr(type(application), "active_pair", property(lambda _self: syn_pair))
        monkeypatch.setattr(system_routes, "list_pairs", lambda: [syn_pair])
        monkeypatch.setattr(system_routes, "list_profiles", lambda: [en, syn_profile])

        syn_status = client.get("/api/status")
        assert syn_status.status_code == 200
        status_syn_aid = syn_status.json()["language"]["reading_aids"][0]
        expected_pair_aid = {**syn_aid.to_dict(), "lang": "he", "role": "target"}
        assert status_syn_aid == expected_pair_aid

        syn_langs = client.get("/api/languages")
        assert syn_langs.status_code == 200
        he_api = next(p for p in syn_langs.json()["profiles"] if p["code"] == "he")
        assert he_api["reading_aids"][0] == syn_aid.to_dict()

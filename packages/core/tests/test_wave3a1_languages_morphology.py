"""Comprehensive tests for Wave 3A-1: lazy pair composition, script-aware morphology, and declarative profile metadata."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[3]
CORE = ROOT / "packages" / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from app import diglot, ingest, server, tutor, vocab  # noqa: E402
from app.config import Settings  # noqa: E402
from app.languages import (  # noqa: E402
    BUILTIN_PROFILES,
    EN_ES_PAIR,
    EN_PROFILE,
    ES_PROFILE,
    FR_PROFILE,
    JA_KO_PAIR,
    JA_PROFILE,
    KO_PROFILE,
    LanguageProfile,
    LanguageRegistry,
    build_pair,
    french_stem,
    japanese_stem,
    korean_stem,
    spanish_stem,
)
from app.languages.types import _script_predicate  # noqa: E402
from app.llm import LLMResult  # noqa: E402

# --------------------------------------------------------------------------- #
# 1. Lazy Pair Composition & Settings / DIGLOT_PAIR (ba3dc7ff)
# --------------------------------------------------------------------------- #


def test_lazy_pair_composition_unlocks_all_42_pairs_and_rejects_invalid() -> None:
    reg = LanguageRegistry()
    # Startup registers only built-in pairs, not all 110.
    assert len(reg.list_pairs()) == 11

    codes = [p.code for p in BUILTIN_PROFILES]
    composed_count = 0
    for base_code in codes:
        for target_code in codes:
            pair_id = f"{base_code}-{target_code}"
            if base_code == target_code:
                assert reg.has(pair_id) is False
                with pytest.raises(KeyError):
                    reg.get(pair_id)
                with pytest.raises(ValueError):
                    reg.create_pair(base_code, target_code)
                assert reg.get_or_default(pair_id).id == "en-es"
            else:
                assert reg.has(pair_id) is True
                pair = reg.get(pair_id)
                assert pair.id == pair_id
                assert pair.base.code == base_code
                assert pair.target.code == target_code
                # Subsequent calls return the cached instance.
                assert reg.get(pair_id) is pair
                assert reg.get_or_default(pair_id) is pair
                composed_count += 1

    assert composed_count == 110
    # Built-in overrides and aliases are preserved.
    assert reg.get("jp-kr") is reg.get("ja-ko")
    assert reg.get("ja-ko").aliases == ("jp-kr",)
    assert reg.get("en-es").cefr_guidance
    # Unknown codes are rejected.
    assert reg.has("en-zz") is False
    with pytest.raises(KeyError):
        reg.get("en-zz")
    assert reg.get_or_default("en-zz").id == "en-es"


def test_settings_api_and_diglot_pair_startup_support_composed_pairs(tmp_path: Path) -> None:
    settings = Settings(corpus_dir=ROOT / "corpus", data_dir=tmp_path / "data", active_pair="en-ja")
    app_instance = server.App(settings)
    assert app_instance.active_pair.id == "en-ja"
    assert app_instance.active_pair.base.code == "en"
    assert app_instance.active_pair.target.code == "ja"

    client = TestClient(server.create_app(app_instance))

    # /api/status exposes profiles and active composed pair.
    status_resp = client.get("/api/status")
    assert status_resp.status_code == 200
    status_data = status_resp.json()
    assert status_data["active_pair"] == "en-ja"
    profile_codes = {p["code"] for p in status_data["profiles"]}
    assert {"en", "es", "fr", "ja", "ko"}.issubset(profile_codes)

    # POST /api/settings accepts composed pairs and updates /api/status.
    for pair_id in ("en-ko", "es-en", "fr-ja"):
        resp = client.post("/api/settings", json={"active_pair": pair_id})
        assert resp.status_code == 200, resp.text
        assert resp.json()["active_pair"] == pair_id
        assert client.get("/api/status").json()["active_pair"] == pair_id

    # Identical pairs return HTTP 400; unknown pairs return HTTP 422.
    bad_same = client.post("/api/settings", json={"active_pair": "en-en"})
    assert bad_same.status_code == 400
    assert "differ" in bad_same.json()["detail"].lower()

    bad_unknown = client.post("/api/settings", json={"active_pair": "en-zz"})
    assert bad_unknown.status_code == 422
    assert "unknown language pair" in bad_unknown.json()["detail"].lower()


# --------------------------------------------------------------------------- #
# 2. Han Disambiguation & Pure-Python Morphology (12fbf916)
# --------------------------------------------------------------------------- #


def test_zh_ja_han_disambiguation_does_not_tag_pure_chinese_as_japanese() -> None:
    zh_profile = LanguageProfile(
        code="zh",
        name="Chinese",
        native_name="中文",
        script="cjk",
        word_spaced=False,
        cased=False,
        proficiency_scale="HSK",
        proficiency_levels=("HSK 1", "HSK 2", "HSK 3", "HSK 4", "HSK 5", "HSK 6"),
        word_pattern=r"[\u4e00-\u9fff\u3400-\u4dbf]+",
        min_word_length=1,
        min_stem_length=1,
        min_source_length=1,
    )
    zh_ja = build_pair(zh_profile, JA_PROFILE)

    # Pure Chinese Han text leans base (not scored as target Japanese).
    assert zh_ja.segmenter.word_score("今天天气很好") <= 0.0
    assert zh_ja.segmenter.has_target_language("今天天气很好") is False
    spans_pure_zh = diglot.parse_spans("今天天气很好，我们在公园散步。", pair=zh_ja)
    assert all(s.lang == "zh" for s in spans_pure_zh)

    # Japanese with kana is recognized as target Japanese.
    assert zh_ja.segmenter.word_score("食べました") > 0
    assert zh_ja.segmenter.has_target_language("猫を食べました") is True
    spans_mixed = diglot.parse_spans("今天早上 **食べました** (*吃了*)。", pair=zh_ja)
    assert any(s.lang == "ja" and "食べました" in s.text for s in spans_mixed)
    assert any(s.lang == "zh" and "今天早上" in s.text for s in spans_mixed)


def test_japanese_korean_french_spanish_morphological_probes() -> None:
    # Japanese: kanji+okurigana tokenizer, de-conjugation stemmer, kanji-preferring content_word.
    assert JA_PROFILE.tokenize("猫を食べました") == ["猫", "を", "食べました"]
    assert JA_PROFILE.tokenize("電車で行く") == ["電車", "で", "行く"]
    assert JA_PROFILE.tokenize("公園で歩く") == ["公園", "で", "歩く"]
    assert JA_PROFILE.tokenize("読んで") == ["読んで"]
    assert JA_PROFILE.tokenize("泳いで") == ["泳いで"]
    assert JA_PROFILE.tokenize("飲んでいる") == ["飲んでいる"]
    assert JA_PROFILE.tokenize("静かです") == ["静かです"]
    assert JA_PROFILE.tokenize("書きませんでした") == ["書きませんでした"]
    assert JA_PROFILE.tokenize("飲んでいました") == ["飲んでいました"]
    assert japanese_stem("食べました") == japanese_stem("食べる")
    assert japanese_stem("食べない") == japanese_stem("食べる")
    assert japanese_stem("起きます") == japanese_stem("起きる")
    assert japanese_stem("起きない") == japanese_stem("起きる")
    assert japanese_stem("起きた") == japanese_stem("起きる")
    assert japanese_stem("書きます") == japanese_stem("書く")
    assert japanese_stem("書かない") == japanese_stem("書く")
    assert japanese_stem("書きませんでした") == japanese_stem("書く")
    assert japanese_stem("話します") == japanese_stem("話す")
    assert japanese_stem("話さない") == japanese_stem("話す")
    assert japanese_stem("読みます") == japanese_stem("読む")
    assert japanese_stem("読まない") == japanese_stem("読む")
    assert japanese_stem("読んで") == japanese_stem("読む")
    assert japanese_stem("飲んでいる") == japanese_stem("飲む")
    assert japanese_stem("飲んでいました") == japanese_stem("飲む")
    assert japanese_stem("泳いで") == japanese_stem("泳ぐ")
    assert japanese_stem("注目する") == "注目"
    assert japanese_stem("注目します") == "注目"
    assert japanese_stem("注目しない") == "注目"
    assert japanese_stem("注目した") == "注目"
    assert japanese_stem("新しくて") == japanese_stem("新しい") == "新し"
    assert japanese_stem("歩いた") == japanese_stem("歩く")
    assert japanese_stem("静かだった") == japanese_stem("静か")
    assert japanese_stem("静かです") == japanese_stem("静か")
    assert japanese_stem("猫") == "猫"
    assert JA_PROFILE.content_word("を猫") == "猫"

    # Korean: verbs, irregulars, 1-char noun particles, -하다 verbs, compound particles, plural -들, guard against mis-stemming 바라보다 / 바다.
    assert KO_PROFILE.min_stem_length == 1
    assert KO_PROFILE.min_source_length == 1
    assert korean_stem("걸었다") == korean_stem("걷다") == "걷"
    assert korean_stem("마셨다") == korean_stem("마시다") == "마시"
    assert korean_stem("집에") == "집"
    assert korean_stem("집에서") == "집"
    assert korean_stem("바라보다") == "바라보"
    assert korean_stem("바라보다") != "바라"
    assert korean_stem("바다") == "바다"
    assert korean_stem("마다") == "마다"
    assert korean_stem("소다") == "소다"
    # 2-syllable CV+다 core irregular verbs match all 24 conjugated forms
    for lemma, stem, forms in (
        ("되다", "되", ("됐다", "됐어요", "돼요", "됩니다")),
        ("가다", "가", ("갔다", "갔어요", "가요", "갑니다")),
        ("오다", "오", ("왔다", "왔어요", "와요", "옵니다")),
        ("보다", "보", ("봤다", "봤어요", "봐요", "봅니다")),
        ("하다", "하", ("했다", "했어요", "해요", "합니다")),
        ("쓰다", "쓰", ("썼다", "썼어요", "써요", "씁니다")),
    ):
        assert korean_stem(lemma) == stem
        for form in forms:
            assert korean_stem(form) == stem
    # Regular 2-syllable CV+다 verbs and adjectives strip to 1-char stems
    for lemma, stem in (
        ("타다", "타"),
        ("서다", "서"),
        ("사다", "사"),
        ("주다", "주"),
        ("쉬다", "쉬"),
        ("자다", "자"),
        ("피다", "피"),
        ("크다", "크"),
        ("이다", "이"),
        ("깨다", "깨"),
        ("내다", "내"),
    ):
        assert korean_stem(lemma) == stem
    assert (
        korean_stem("파악하다")
        == korean_stem("파악했다")
        == korean_stem("파악해요")
        == korean_stem("파악해서")
        == korean_stem("파악합니다")
        == "파악"
    )
    assert korean_stem("학생들이") == "학생"
    assert korean_stem("상인들은") == "상인"
    assert korean_stem("책들") == "책"
    assert korean_stem("평범한") == korean_stem("평범하다") == "평범"
    assert korean_stem("아름다웠다") == korean_stem("아름다운") == "아름답"
    assert korean_stem("올랐다") == korean_stem("오르다") == "오르"
    assert korean_stem("빨간") == korean_stem("빨갛다") == "빨갛"
    assert korean_stem("지은") == korean_stem("짓다") == "짓"

    # Korean 1-char stems accepted by Glossary.keys_for, vocab._word_forms_and_stems, and PairLexicon.
    from app.glossary import Glossary
    from app.lexicon import LexiconManager

    ko_glossary = Glossary(pair=JA_KO_PAIR)
    assert "s:집" in ko_glossary.keys_for("집에서", pair=JA_KO_PAIR)
    assert "s:걷" in ko_glossary.keys_for("걸었다", pair=JA_KO_PAIR)
    _, _, ko_stems = vocab._word_forms_and_stems("집에서", KO_PROFILE)
    assert "집" in ko_stems

    ko_lex_mgr = LexiconManager(ROOT / "lexicons")
    try:
        maeul = ko_lex_mgr.lookup("마을의", pair=JA_KO_PAIR)
        assert maeul is not None and maeul.term == "마을"
        jip = ko_lex_mgr.lookup("집에서", pair=JA_KO_PAIR)
        assert jip is not None and jip.term == "집"
        batch_ko = ko_lex_mgr.lookup_many(["마을의", "집에서", "도로를"], pair=JA_KO_PAIR)
        assert "w:마을의" in batch_ko and batch_ko["w:마을의"].term == "마을"
        assert "w:집에서" in batch_ko and batch_ko["w:집에서"].term == "집"
        assert "w:도로를" in batch_ko and batch_ko["w:도로를"].term == "도로"
    finally:
        ko_lex_mgr.close()

    # French: internal apostrophes preserved, proclitics stripped, irregulars & feminine participles.
    assert FR_PROFILE.tokenize("aujourd'hui l'eau") == ["aujourd'hui", "l'eau"]
    assert french_stem("l'eau") == "eau"
    assert french_stem("aujourd'hui") != "hui"
    assert french_stem("pris") == french_stem("prendre")
    assert french_stem("parlée") == french_stem("parler")
    assert french_stem("sûre") == french_stem("sûr")
    assert french_stem("habitants") == french_stem("habitant")
    assert french_stem("relie") == french_stem("relier")

    # Proclitic tokens resolve directly in bundled SQLite lexicon (single & batch lookup).
    from app.languages import EN_FR_PAIR
    from app.lexicon import LexiconManager

    lex_mgr = LexiconManager(ROOT / "lexicons")
    try:
        assert lex_mgr.lookup("l'atelier", pair=EN_FR_PAIR) is not None
        ete_entry = lex_mgr.lookup("d'été", pair=EN_FR_PAIR)
        assert ete_entry is not None and ete_entry.term == "été"
        batch = lex_mgr.lookup_many(["l'atelier", "d'été"], pair=EN_FR_PAIR)
        assert "w:l'atelier" in batch and "w:d'ete" in batch
    finally:
        lex_mgr.close()

    # Spanish: imperfect, preterite, irregulars, orthographic qu->c.
    assert spanish_stem("hablaba") == spanish_stem("hablar")
    assert spanish_stem("hablaron") == spanish_stem("hablar")
    assert spanish_stem("tuvo") == spanish_stem("tener")
    assert spanish_stem("hizo") == spanish_stem("hacer")
    assert spanish_stem("dijo") == spanish_stem("decir")
    assert spanish_stem("busqué") == spanish_stem("buscar")

    # German: bare lemmas preserved, irregular plurals match singular fixed points, early ß->ss.
    from app.languages import german_stem

    assert german_stem("Haus") == "haus"
    assert german_stem("Hauses") == german_stem("Haus")
    assert german_stem("Häuser") == german_stem("Haus")
    assert german_stem("Licht") == "licht"
    assert german_stem("Lichter") == german_stem("Licht")
    assert german_stem("klein") == "klein"
    assert german_stem("kleine") == german_stem("klein")
    assert german_stem("Stadt") == "stadt"
    assert german_stem("Städte") == german_stem("Stadt")
    assert german_stem("Mann") == "mann"
    assert german_stem("Männer") == german_stem("Mann")
    assert german_stem("Buch") == "buch"
    assert german_stem("Bücher") == german_stem("Buch")
    assert german_stem("gut") == "gut"
    assert german_stem("besser") == german_stem("gut")
    assert german_stem("groß") == "gross"
    assert german_stem("gross") == german_stem("groß")
    assert german_stem("große") == german_stem("groß")
    assert german_stem("großen") == german_stem("groß")
    assert german_stem("heiß") == "heiss"
    assert german_stem("heiss") == german_stem("heiß")
    assert german_stem("Straße") == german_stem("Strasse")

    # Non-regression on is_inflection.
    assert ES_PROFILE.is_inflection("hablando", "hablar") is True
    assert ES_PROFILE.is_inflection("rápidamente", "rápido") is False
    assert FR_PROFILE.is_inflection("parlée", "parler") is True
    assert KO_PROFILE.is_inflection("시장에서", "시장") is True


# --------------------------------------------------------------------------- #
# 3. Declarative Metadata, Symmetric Accents, Scripts & Prompts (8d62a81f)
# --------------------------------------------------------------------------- #


def test_symmetric_accent_scoring_and_union_regex_for_accented_base_pairs() -> None:
    fr_en = build_pair(FR_PROFILE, EN_PROFILE)
    es_en = build_pair(ES_PROFILE, EN_PROFILE)
    es_fr = build_pair(ES_PROFILE, FR_PROFILE)

    # Union regex keeps accented base words intact instead of splitting on diacritics.
    assert fr_en.same_script_word_re is not None
    assert fr_en.same_script_word_re.findall("café aujourd'hui garçon") == ["café", "aujourd'hui", "garçon"]
    assert es_en.same_script_word_re is not None
    assert es_en.same_script_word_re.findall("español mañana") == ["español", "mañana"]
    assert es_fr.same_script_word_re is not None
    assert es_fr.same_script_word_re.findall("español garçon") == ["español", "garçon"]

    # Symmetric accent scoring: base-only accents score negative, target-only accents score positive.
    assert fr_en.segmenter.word_score("café") < 0
    assert fr_en.segmenter.word_score("garçon") < 0
    assert es_en.segmenter.word_score("mañana") < 0
    assert es_fr.segmenter.word_score("mañana") < 0  # ñ is ES-only (base)
    assert es_fr.segmenter.word_score("garçon") > 0  # ç is FR-only (target)
    assert es_fr.segmenter.has_target_language("mañana") is False

    # parse_spans classifies accented base prose as base language.
    spans = diglot.parse_spans("Le café était très bon, **the morning** (*le matin*) was bright.", pair=fr_en)
    assert any(s.lang == "fr" and "café" in s.text for s in spans)
    assert any(s.lang == "en" and "morning" in s.text for s in spans)


def test_script_predicates_profile_to_dict_and_proper_nouns() -> None:
    assert _script_predicate("devanagari")("न") is True
    assert _script_predicate("devanagari")("a") is False
    assert _script_predicate("thai")("ก") is True
    assert _script_predicate("thai")("a") is False
    assert _script_predicate("hebrew")("ש") is True
    assert _script_predicate("hebrew")("a") is False

    # LanguageProfile.to_dict() exports declarative metadata.
    es_dict = ES_PROFILE.to_dict()
    for key in (
        "direction",
        "proficiency_levels",
        "min_word_length",
        "min_stem_length",
        "min_source_length",
        "nouns_capitalized",
        "derived_suffixes",
        "stem_rules",
    ):
        assert key in es_dict
    assert es_dict["direction"] == "ltr"
    assert es_dict["stem_rules"]["irregulars"]["tuvo"] == "ten"

    # RTL profile exports direction="rtl".
    ar_profile = LanguageProfile(code="ar", name="Arabic", native_name="العربية", script="arabic", direction="rtl")
    assert ar_profile.to_dict()["direction"] == "rtl"

    # is_proper_noun wired in vocab.article_vocabulary: filters mid-sentence proper nouns
    # when nouns_capitalized=False, keeps capitalized nouns when nouns_capitalized=True.
    article_es = diglot.parse_article(
        "# Title\n\n**La ciudad de Madrid tiene calles largas.**\n",
        fallback_slug="madrid-test",
        pair=EN_ES_PAIR,
    )
    es_vocab = vocab.article_vocabulary(article_es, pair=EN_ES_PAIR)
    assert "ciudad" in es_vocab
    assert "madrid" not in es_vocab

    de_profile = LanguageProfile(
        code="de",
        name="German",
        native_name="Deutsch",
        script="latin",
        nouns_capitalized=True,
        accent_chars=frozenset("äöüßÄÖÜ"),
        hmm_words=frozenset({"das", "und", "der", "sind", "schön", "haus", "garten"}),
        word_pattern=r"[A-Za-zÄÖÜßäöü]+",
    )
    en_de = build_pair(EN_PROFILE, de_profile)
    article_de = diglot.parse_article(
        "# Title\n\n**Das Haus und der Garten sind schön.**\n",
        fallback_slug="de-test",
        pair=en_de,
    )
    de_vocab = vocab.article_vocabulary(article_de, pair=en_de)
    assert "haus" in de_vocab
    assert "garten" in de_vocab


def test_tutor_cjk_trim_answer_and_ingest_proficiency_scale() -> None:
    assert "singular masculine" not in tutor._GLOSS_SYSTEM_TEMPLATE

    long_ja = "これは日本語の文法についての最初の説明です。" * 15
    trimmed = tutor._trim_answer(long_ja, max_words=20, pair=JA_KO_PAIR)
    assert trimmed.endswith("。")
    assert len(trimmed) < len(long_ja)

    # ingest.choose_focus_vocabulary emits the active profile's proficiency_scale & levels.
    captured_prompts: list[str] = []

    class FakeClient:
        def complete_json(self, prompt: str, **kwargs: Any):
            captured_prompts.append(prompt)
            return {"items": [{"target": "食べる", "gloss": "to eat"}], "level": "N5"}, LLMResult(text="{}")

    class FakeTutor:
        def __init__(self, pair):
            self.client = FakeClient()
            self.pair = pair

    en_ja = build_pair(EN_PROFILE, JA_PROFILE)
    ingest.choose_focus_vocabulary(
        FakeTutor(en_ja),
        title="Test",
        text="猫が魚を食べました。",
        pair=en_ja,
    )
    assert captured_prompts
    prompt = captured_prompts[0]
    assert "JLPT" in prompt
    assert "N5-N1" in prompt
    assert "masculine and feminine" not in prompt


# --------------------------------------------------------------------------- #
# 4. Frontend Declarative Rules, RTL, Speech, Sorting & Zero Hardcoded Branches
# --------------------------------------------------------------------------- #


def test_frontend_profile_driven_metadata_and_no_hardcoded_language_branches() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node executable not available on PATH")

    # Verify zero hardcoded es/fr/ko language branches across the 5 frontend modules.
    for rel in (
        "packages/ui/static/js/lib/language.js",
        "packages/ui/static/js/views/reader.js",
        "packages/ui/static/js/components/overlays.js",
        "packages/ui/static/js/lib/speech.js",
        "packages/ui/static/js/views/review.js",
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "=== 'ko'" not in src, f"hardcoded ko branch in {rel}"
        assert "=== 'fr'" not in src, f"hardcoded fr branch in {rel}"
        if not rel.endswith("speech.js"):
            assert "=== 'es'" not in src, f"hardcoded es branch in {rel}"
        else:
            assert "targetCode() === 'es'" not in src, f"hardcoded es branch in {rel}"
        assert "DEFAULT_BLANK_STOPWORDS" not in src, f"Spanish fallback in {rel}"

    import json

    profiles_json = json.dumps([p.to_dict() for p in BUILTIN_PROFILES], ensure_ascii=False)
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const profiles = JSON.parse(Buffer.concat(chunks).toString('utf8'));

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const elements = new Map();
const makeEl = (id) => {
  const el = { id, dataset: {}, innerHTML: '', value: '', textContent: '', title: '' };
  elements.set(id, el);
  return el;
};
makeEl('pair-base');
makeEl('pair-target');

globalThis.document = {
  title: '',
  documentElement: { lang: 'en' },
  getElementById: (id) => elements.get(id) || null,
};

const lang = await importLocal('packages/ui/static/js/lib/language.js');
const { syncLanguageLabels } = await importLocal('packages/ui/static/js/components/shell.js');
const byCode = Object.fromEntries(profiles.map((p) => [p.code, p]));

// 1. hydrateLanguage stores payload.profiles and syncLanguageLabels populates inline selectors.
lang.hydrateLanguage({
  active: 'en-ja',
  profiles,
  language: { id: 'en-ja', base: byCode.en, target: byCode.ja },
});
syncLanguageLabels();
assert.equal(lang.getAvailableProfiles().length, 11);
assert.equal(elements.get('pair-base').value, 'en');
assert.equal(elements.get('pair-target').value, 'ja');
assert.equal(lang.minWordLength(), 1);
assert.equal(lang.minStemLength(), 1);
assert.equal(lang.isWordSpaced('target'), false);
assert.equal(lang.stemWord('食べました'), '食べ');
assert.equal(lang.stemWord('歩いた'), '歩');

// 2. Korean declarative stem_rules.
lang.setLanguagePair({ id: 'ja-ko', base: byCode.ja, target: byCode.ko });
assert.equal(lang.minWordLength(), 2);
assert.equal(lang.minStemLength(), 1);
assert.equal(lang.minSourceLength(), 1);
assert.equal(lang.stemWord('걸었다'), '걷');
assert.equal(lang.stemWord('집에'), '집');
assert.equal(lang.stemWord('집에서'), '집');
assert.equal(lang.stemWord('파악하다'), '파악');
assert.equal(lang.stemWord('파악했다'), '파악');
assert.equal(lang.stemWord('학생들이'), '학생');
assert.equal(lang.stemWord('바라보다'), '바라보');
assert.equal(lang.stemWord('바다'), '바다');
assert.equal(lang.stemWord('마다'), '마다');
assert.equal(lang.stemWord('소다'), '소다');
assert.equal(lang.stemWord('되다'), '되');
assert.equal(lang.stemWord('됐다'), '되');
assert.equal(lang.stemWord('가다'), '가');
assert.equal(lang.stemWord('갔어요'), '가');
assert.equal(lang.stemWord('오다'), '오');
assert.equal(lang.stemWord('와요'), '오');
assert.equal(lang.stemWord('보다'), '보');
assert.equal(lang.stemWord('봤어요'), '보');
assert.equal(lang.stemWord('하다'), '하');
assert.equal(lang.stemWord('합니다'), '하');
assert.equal(lang.stemWord('쓰다'), '쓰');
assert.equal(lang.stemWord('썼어요'), '쓰');
assert.equal(lang.stemWord('자다'), '자');
assert.equal(lang.stemWord('크다'), '크');

// 3. French & Spanish declarative stem_rules + no Spanish stopword leakage to English.
lang.setLanguagePair({ id: 'en-fr', base: byCode.en, target: byCode.fr });
assert.equal(lang.stemWord("l'eau"), 'eau');
assert.equal(lang.stemWord('pris'), 'prend');
assert.equal(lang.stemWord('parlée'), 'parl');

lang.setLanguagePair({ id: 'fr-en', base: byCode.fr, target: byCode.en });
// Spanish stopword 'el' must NOT be treated as a stopword when target is English.
assert.equal(lang.isTargetStopword('el'), false);
assert.equal(lang.isTargetStopword('the'), true);
// Symmetric accents in selectionTarget: French accented word translates into English (target).
assert.equal(lang.selectionTarget('café'), 'English');

// 4. zh-ja Han disambiguation in selectionTarget.
const zh = { code: 'zh', name: 'Chinese', script: 'cjk', word_spaced: false, direction: 'ltr', stopwords: [] };
lang.setLanguagePair({ id: 'zh-ja', base: zh, target: byCode.ja });
assert.equal(lang.selectionTarget('今天天气很好'), 'Japanese');
assert.equal(lang.selectionTarget('食べました'), 'Chinese');

// 5. RTL direction attribute.
const ar = { code: 'ar', name: 'Arabic', script: 'arabic', direction: 'rtl', word_spaced: true, stopwords: [] };
lang.setLanguagePair({ id: 'en-ar', base: byCode.en, target: ar });
assert.equal(lang.targetDirection(), 'rtl');
assert.equal(lang.targetDirAttr(), ' dir="rtl"');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        input=profiles_json,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def test_wave11c_english_target_morphology_and_contractions() -> None:
    from app.languages import EN_PROFILE, english_stem

    # 9 required inflection pairs
    assert english_stem("walked") == english_stem("walking") == english_stem("walk")
    assert english_stem("studies") == english_stem("studied") == english_stem("study")
    assert english_stem("running") == english_stem("ran") == english_stem("run")
    assert english_stem("went") == english_stem("go")
    assert english_stem("bought") == english_stem("buy")
    assert english_stem("children") == english_stem("child")
    assert english_stem("better") == english_stem("good")
    assert english_stem("cities") == english_stem("city")
    assert english_stem("stopped") == english_stem("stopping") == english_stem("stop")

    # Contraction-aware tokenization & stopword filtering
    tokens = EN_PROFILE.tokenize("Don't worry, it's what I'll say when we've checked it isn't broken.")
    for contraction in ("Don't", "it's", "I'll", "we've", "isn't"):
        assert contraction in tokens
        assert EN_PROFILE.is_stopword(contraction)

    # Reading aid & prompt guidance
    aid_ids = [a.id for a in EN_PROFILE.reading_aids]
    assert "ipa" in aid_ids
    assert EN_PROFILE.lemma_guidance
    assert EN_PROFILE.focus_guidance


def test_wave11c_de_zh_profiles_cross_script_and_latin_extended() -> None:
    from app.languages import DE_PROFILE, ZH_PROFILE, chinese_stem, german_stem, get_pair
    from app.languages.scripts import _is_latin

    assert DE_PROFILE.nouns_capitalized is True
    assert DE_PROFILE.script == "latin"
    assert german_stem("gingen") == german_stem("gehen")
    assert any(a.id == "ipa" for a in DE_PROFILE.reading_aids)

    assert ZH_PROFILE.script == "cjk"
    assert ZH_PROFILE.word_spaced is False
    assert ZH_PROFILE.cased is False
    assert ZH_PROFILE.proficiency_scale == "HSK"
    assert any(a.id == "pinyin" and a.kind == "ruby" for a in ZH_PROFILE.reading_aids)
    assert chinese_stem("时间") == "时间"

    # HanOverlapSegmenter ja-zh vs zh-ja disambiguation
    ja_zh = get_pair("ja-zh")
    assert ja_zh.segmenter.word_score("你好") > 0.0
    assert ja_zh.segmenter.has_target_language("今天天气很好") is True
    assert ja_zh.segmenter.has_target_language("食べました") is False

    zh_ja = get_pair("zh-ja")
    assert zh_ja.segmenter.has_target_language("食べました") is True
    assert zh_ja.segmenter.has_target_language("今天天气很好") is False

    # Latin Extended Additional (U+1E00..U+1EFF, 256 code points)
    for cp in range(0x1E00, 0x1F00):
        assert _is_latin(chr(cp)) is True, f"U+{cp:04X} should be recognized as Latin"


def test_wave11c_legacy_aliases_and_inherited_guidance() -> None:
    from app.levels import level_for, weave_for

    reg = LanguageRegistry()
    expected_aliases = {
        "jp-kr": "ja-ko",
        "jp-en": "ja-en",
        "kr-en": "ko-en",
        "kr-jp": "ko-ja",
        "es-jp": "es-ja",
        "fr-kr": "fr-ko",
        "es-kr": "es-ko",
        "fr-jp": "fr-ja",
        "jp-es": "ja-es",
        "jp-fr": "ja-fr",
        "kr-es": "ko-es",
        "kr-fr": "ko-fr",
    }
    for alias, canonical in expected_aliases.items():
        assert reg.has(alias) is True, f"alias {alias} should be recognized"
        pair = reg.get(alias)
        assert pair.id == canonical, f"{alias} resolved to {pair.id}, expected {canonical}"

    # Inherited CEFR guidance & formatted {base}/{target} placeholders on composed pairs
    for pid in ("fr-es", "es-fr", "ko-ja", "ja-es", "es-en", "en-de", "en-zh"):
        pair = reg.get(pid)
        assert pair.cefr_guidance, f"{pid} missing inherited cefr_guidance"
        lvl = level_for("B1", pair=pair)
        assert "{base}" not in lvl.gloss_rate and "{target}" not in lvl.gloss_rate
        weave_obj = weave_for("chunk", pair=pair)
        assert "{base}" not in weave_obj.example and "{target}" not in weave_obj.example
        assert pair.base.name in weave_obj.example or pair.target.name in weave_obj.example


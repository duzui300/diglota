"""Unit tests for RTL infrastructure, combining-mark handling, and it/pt/ru/ar profiles."""

from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CORE = ROOT / "packages" / "core"
sys.path.insert(0, str(CORE))

from app.languages import (  # noqa: E402
    AR_PROFILE,
    BUILTIN_PROFILES,
    IT_PROFILE,
    PT_PROFILE,
    RU_PROFILE,
    CrossScriptSegmenter,
    LanguageProfile,
    LanguageRegistry,
    SameScriptHMMSegmenter,
    arabic_has_tashkeel,
    arabic_stem,
    arabic_strip_tashkeel,
    arabic_transliterate,
    deterministic_ipa,
    get_pair,
    get_profile,
    has_deterministic_ipa,
    italian_stem,
    italian_to_ipa,
    normalize_ipa,
    portuguese_stem,
    portuguese_to_ipa,
    russian_stem,
    russian_to_ipa,
)
from app.languages.builder import SAME_SCRIPT_AMBIGUOUS_WORDS  # noqa: E402


def test_all_11_builtin_profiles_register_and_compose_cleanly() -> None:
    codes = {p.code for p in BUILTIN_PROFILES}
    assert codes == {"en", "es", "fr", "ja", "ko", "de", "zh", "it", "pt", "ru", "ar"}
    assert len(BUILTIN_PROFILES) == 11

    reg = LanguageRegistry()
    for base in codes:
        for target in codes:
            if base == target:
                continue
            pair = reg.get(f"{base}-{target}")
            assert pair.base.code == base
            assert pair.target.code == target

    # Same-script Latin pairs use HMM segmenter and have ambiguous word lists
    for a, b in (
        ("en", "it"), ("es", "it"), ("fr", "it"), ("de", "it"),
        ("en", "pt"), ("es", "pt"), ("fr", "pt"), ("de", "pt"), ("it", "pt"),
    ):
        assert (a, b) in SAME_SCRIPT_AMBIGUOUS_WORDS
        assert isinstance(get_pair(f"{a}-{b}").segmenter, SameScriptHMMSegmenter)

    # Cross-script pairs for Russian (Cyrillic) and Arabic (Arabic) use CrossScriptSegmenter
    for pid in ("en-ru", "ru-en", "en-ar", "ar-en", "it-ru", "pt-ar", "ru-ar"):
        assert isinstance(get_pair(pid).segmenter, CrossScriptSegmenter)


def test_sentence_splitting_arabic_indic_and_custom_profile_patterns() -> None:
    ar_text = "مَرْحَباً بِكَ؟ كَيْفَ حَالُكَ؛ أَنَا بِخَيْرٍ."
    assert AR_PROFILE.split_sentences(ar_text) == [
        "مَرْحَباً بِكَ؟",
        "كَيْفَ حَالُكَ؛",
        "أَنَا بِخَيْرٍ.",
    ]

    en_ar = get_pair("en-ar")
    mixed = "Welcome friend. كَيْفَ حَالُكَ؟ Everything is fine؛ thanks."
    assert en_ar.split_sentences(mixed) == [
        "Welcome friend.",
        "كَيْفَ حَالُكَ؟",
        "Everything is fine؛",
        "thanks.",
    ]

    # Indic danda (।) and double danda (॥)
    hi_profile = LanguageProfile(
        code="hi",
        name="Hindi",
        native_name="हिन्दी",
        script="devanagari",
        sentence_end_pattern=r"[।॥.!?…]+[\"”'’)\]]*",
        sentence_punct="।॥.!?…\"'“‘-–—(",
    )
    assert hi_profile.split_sentences("नमस्ते। कैसे हैं आप॥ धन्यवाद.") == [
        "नमस्ते।",
        "कैसे हैं आप॥",
        "धन्यवाद.",
    ]

    # Custom profile sentence_end_pattern is respected and serialized in to_dict()
    custom = LanguageProfile(
        code="xx",
        name="Custom",
        native_name="Custom",
        sentence_end_pattern=r"[.!?…‽]+[\"”'’)\]]*",
    )
    assert custom.split_sentences("What happened‽ Nothing much.") == [
        "What happened‽",
        "Nothing much.",
    ]
    serialized = AR_PROFILE.to_dict()
    assert serialized["direction"] == "rtl"
    assert "؟" in serialized["sentence_end_pattern"]
    assert "؛" in serialized["sentence_end_pattern"]
    assert "؟" in serialized["sentence_punct"]


def test_new_profile_tokenization_and_stemming_parity() -> None:
    # Italian
    assert italian_stem("parlando") == "parl"
    assert italian_stem("l'acqua") == "acqu"
    assert italian_stem("fatto") == "fac"
    assert IT_PROFILE.is_stopword("della")

    # Portuguese
    assert portuguese_stem("falando") == "fal"
    assert portuguese_stem("feito") == "faz"
    assert portuguese_stem("casas") == "cas"
    assert PT_PROFILE.is_stopword("não")

    # Russian
    assert russian_stem("читали") == "чит"
    assert russian_stem("сказал") == "сказ"
    assert russian_stem("городами") == "город"
    assert RU_PROFILE.is_stopword("очень")

    # Arabic: vocalized tokens stay intact as single words, prefix/suffix stripping works
    assert AR_PROFILE.tokenize("مَرْحَباً بِكَ في الكِتَابِ") == ["مَرْحَباً", "بِكَ", "في", "الكِتَابِ"]
    assert arabic_stem("الكِتَابِ") == "كتاب"
    assert arabic_stem("المدرسة") == "مدرس"
    assert arabic_stem("المعلمون") == "معلم"
    assert arabic_stem("الله") == "الله"
    assert AR_PROFILE.is_stopword("في")

    # Verify Python <-> JS stemmer parity for all 4 new profiles
    node = shutil.which("node")
    if node:
        cases = [
            ("it", ["parlando", "l'acqua", "fatto", "città"]),
            ("pt", ["falando", "feito", "casas", "coração"]),
            ("ru", ["читали", "сказал", "городами", "люди"]),
            ("ar", ["الكِتَابِ", "المدرسة", "المعلمون", "الله"]),
        ]
        payload = [
            {"profile": get_profile(code).to_dict(), "words": words}
            for code, words in cases
        ]
        script = r"""
import fs from 'node:fs';
import { pathToFileURL } from 'node:url';
const data = JSON.parse(fs.readFileSync(0, 'utf8'));
const mod = await import(pathToFileURL('packages/ui/static/js/lib/language-stemmer.js').href);
const out = {};
for (const entry of data) {
  const pair = { id: `en-${entry.profile.code}`, base: { code: 'en', script: 'latin' }, target: entry.profile };
  out[entry.profile.code] = entry.words.map((w) => mod.stemWord(w, pair));
}
process.stdout.write(JSON.stringify(out));
"""
        proc = subprocess.run(
            [node, "--input-type=module", "-e", script],
            cwd=ROOT,
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=30,
        )
        js_out = json.loads(proc.stdout)
        for code, words in cases:
            profile = get_profile(code)
            assert js_out[code] == [profile.stem(w) for w in words], f"Stem parity mismatch for {code}"


def test_deterministic_ipa_for_it_pt_ru_and_arabic_reading_aid() -> None:
    for code in ("es", "fr", "de", "en", "it", "pt", "ru"):
        assert has_deterministic_ipa(code) is True

    # Italian IPA
    it_casa = italian_to_ipa("casa")
    it_figlio = italian_to_ipa("figlio")
    it_gnocchi = italian_to_ipa("gnocchi")
    it_scena = italian_to_ipa("scena")
    assert it_casa == "/ˈkaza/"
    assert it_figlio is not None and "ʎ" in it_figlio
    assert it_gnocchi is not None and "ɲ" in it_gnocchi and "kː" in it_gnocchi
    assert it_scena is not None and "ʃ" in it_scena
    assert deterministic_ipa("ciao", "it") == italian_to_ipa("ciao")
    assert italian_to_ipa("") is None
    assert italian_to_ipa("مرحبا") is None

    # Portuguese IPA
    pt_coracao = portuguese_to_ipa("coração")
    pt_filho = portuguese_to_ipa("filho")
    pt_manha = portuguese_to_ipa("manhã")
    pt_carro = portuguese_to_ipa("carro")
    assert pt_coracao is not None and "ɐ̃w" in pt_coracao and normalize_ipa(pt_coracao) == pt_coracao
    assert pt_filho is not None and "ʎ" in pt_filho
    assert pt_manha is not None and "ɲ" in pt_manha
    assert pt_carro is not None and "ʁ" in pt_carro
    assert deterministic_ipa("olá", "pt") == portuguese_to_ipa("olá")
    assert portuguese_to_ipa("") is None
    assert portuguese_to_ipa("привет") is None

    # Russian IPA
    ru_privet = russian_to_ipa("привет")
    ru_god = russian_to_ipa("год")
    ru_yozh = russian_to_ipa("ёж")
    ru_shchi = russian_to_ipa("щи")
    assert ru_privet is not None and "ʲ" in ru_privet and normalize_ipa(ru_privet) == ru_privet
    assert ru_god is not None and ru_god.endswith("t/")
    assert ru_yozh is not None and "j" in ru_yozh and ru_yozh.endswith("ʂ/")
    assert ru_shchi is not None and "ɕː" in ru_shchi
    assert deterministic_ipa("мир", "ru") == russian_to_ipa("мир")
    assert russian_to_ipa("") is None
    assert russian_to_ipa("hello") is None

    # Arabic vocalization and transliteration reading aid
    assert arabic_has_tashkeel("مَرْحَباً") is True
    assert arabic_has_tashkeel("مرحبا") is False
    assert arabic_strip_tashkeel("مَرْحَباً") == "مرحبا"
    trans = arabic_transliterate("مَرْحَباً بِالْكِتَابِ؟")
    assert trans is not None
    assert "marḥab" in trans and "?" in trans
    assert arabic_transliterate("Al-kitab: الكِتَاب") is not None
    assert arabic_transliterate("hello world") is None
    assert arabic_transliterate("") is None


def test_cross_script_and_same_script_segmentation_for_new_profiles() -> None:
    from app import diglot

    en_ru = get_pair("en-ru")
    ru_spans = diglot.parse_spans("The morning was quiet и город просыпался медленно.", pair=en_ru)
    langs = {span.lang for span in ru_spans}
    assert langs == {"en", "ru"}

    en_ar = get_pair("en-ar")
    ar_spans = diglot.parse_spans("He opened الكِتَاب الجَدِيد on the table.", pair=en_ar)
    ar_langs = {span.lang for span in ar_spans}
    assert ar_langs == {"en", "ar"}

    en_it = get_pair("en-it")
    it_spans = diglot.parse_spans("We walked through la città vecchia and drank un caffè molto buono.", pair=en_it)
    it_langs = {span.lang for span in it_spans}
    assert it_langs == {"en", "it"}

    en_pt = get_pair("en-pt")
    pt_spans = diglot.parse_spans("She read uma história muito bonita about the city.", pair=en_pt)
    pt_langs = {span.lang for span in pt_spans}
    assert pt_langs == {"en", "pt"}


def test_new_modules_are_pure_python_and_pyinstaller_compatible() -> None:
    """Verify new profile and phonetics modules import only Python stdlib + internal app modules."""
    stdlib = sys.stdlib_module_names
    targets = [
        CORE / "app" / "languages" / "profiles" / "it.py",
        CORE / "app" / "languages" / "profiles" / "pt.py",
        CORE / "app" / "languages" / "profiles" / "ru.py",
        CORE / "app" / "languages" / "profiles" / "ar.py",
        CORE / "app" / "languages" / "phonetics" / "it.py",
        CORE / "app" / "languages" / "phonetics" / "pt.py",
        CORE / "app" / "languages" / "phonetics" / "ru.py",
        CORE / "app" / "languages" / "phonetics" / "ar.py",
    ]
    for path in targets:
        assert path.is_file(), f"missing expected module {path}"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top in stdlib or top == "app", f"Non-stdlib import {alias.name!r} in {path}"
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".")[0]
                assert top in stdlib or top == "app", f"Non-stdlib import {node.module!r} in {path}"

    # Verify PyInstaller spec references packages/core and packages/ui/static and excludes native bloat
    spec_text = (ROOT / "packages" / "win" / "diglota.spec").read_text(encoding="utf-8")
    assert "packages/ui/static" in spec_text
    assert 'ROOT / "packages" / "core"' in spec_text
    assert "Analysis(" in spec_text


def test_arabic_inline_tashkeel_profile_prompts_and_tutor_fallback() -> None:
    from app.ingest.prompts import _reading_aid_rules
    from app.tutor import Tutor

    # AR_PROFILE declares tashkeel as inline reading aid
    tashkeel_aids = [aid for aid in AR_PROFILE.reading_aids if aid.id == "tashkeel"]
    assert len(tashkeel_aids) == 1
    assert tashkeel_aids[0].kind == "inline"
    assert tashkeel_aids[0].modes == ("adaptive", "all", "off")

    # _reading_aid_rules emits inline Arabic vocalization rules without ruby brackets
    en_ar = get_pair("en-ar")
    ar_rules = _reading_aid_rules(en_ar)
    assert "harakat" in ar_rules.lower() or "tashkeel" in ar_rules.lower()
    assert "{base|aid}" in ar_rules
    # Existing ruby aids keep working
    assert "{kanji|kana}" in _reading_aid_rules(get_pair("en-ja"))
    assert "{hanzi|pinyin}" in _reading_aid_rules(get_pair("en-zh"))
    assert "{hangul|hanja}" in _reading_aid_rules(get_pair("en-ko"))

    # Tutor.gloss_word requests Latin transliteration and falls back to arabic_transliterate
    captured_systems: list[str] = []

    class _FakeLLM:
        is_local = False

        def __init__(self, payload: dict[str, object]) -> None:
            self._payload = payload

        def complete_json(self, prompt: str, *, system: str, **kwargs: object) -> tuple[dict[str, object], dict[str, int]]:
            captured_systems.append(system)
            return dict(self._payload), {}

    tutor_empty = Tutor(_FakeLLM({"display": "كِتَابٌ", "lemma": "كِتَاب", "gloss": "book", "reading": ""}), pair=en_ar)  # type: ignore[arg-type]
    res_empty = tutor_empty.gloss_word(word="كِتَابٌ", sentence="قَرَأْتُ كِتَابٌ.", article_title="Test")
    assert captured_systems and "transliteration" in captured_systems[0].lower()
    assert res_empty["reading"] == arabic_transliterate("كِتَابٌ")
    assert res_empty["reading"]

    tutor_provided = Tutor(_FakeLLM({"display": "كِتَابٌ", "lemma": "كِتَاب", "gloss": "book", "reading": "kitābun"}), pair=en_ar)  # type: ignore[arg-type]
    res_provided = tutor_provided.gloss_word(word="كِتَابٌ", sentence="قَرَأْتُ كِتَابٌ.", article_title="Test")
    assert res_provided["reading"] == "kitābun"


def test_arabic_headline_detection_and_arabic_cjk_lookup_normalization() -> None:
    from app.fetch.blocks import _looks_like_headline
    from app.services.lookup import LookupService

    # Arabic question mark and semicolon must not be treated as headlines
    assert _looks_like_headline("هل تحب القهوة؟") is False
    assert _looks_like_headline("هذا مثال؛") is False
    # Plain Arabic headline still detected
    assert _looks_like_headline("القهوة في الصباح") is True

    # LookupService._normalize_term strips Arabic and CJK punctuation and preserves fallback
    svc = LookupService.__new__(LookupService)
    svc._get_active_pair = lambda: get_pair("en-ar")  # type: ignore[method-assign]

    en_ar = get_pair("en-ar")
    assert svc._normalize_term("«الْكِتَابُ»؟", pair=en_ar)[0] == "الْكِتَابُ"
    assert svc._normalize_term("مَرْحَباً،؛", pair=en_ar)[0] == "مَرْحَباً"
    # Punctuation-only fallback stays non-empty
    assert svc._normalize_term("؟؛،", pair=en_ar)[0] == "؟؛،"

    en_ja = get_pair("en-ja")
    assert svc._normalize_term("「市場」！", pair=en_ja)[0] == "市場"
    assert svc._normalize_term("『茶館』、。", pair=en_ja)[0] == "茶館"
    assert svc._normalize_term("「」", pair=en_ja)[0] == "「」"


def test_arabic_definite_indefinite_stemming_and_two_letter_guards() -> None:
    import sqlite3

    from app.api.schemas.common import StemRulesInfo
    from app.glossary.index import Glossary
    from app.lexicon import LexiconManager
    from app.vocab import known_stage_map, known_stems

    en_ar = get_pair("en-ar")

    # Profile rules & schema serialization
    assert AR_PROFILE.stem_rules["min_proclitic_stem"] == 2
    assert AR_PROFILE.stem_rules["min_stem"] == 3
    assert AR_PROFILE.min_stem_length == 2
    assert AR_PROFILE.min_source_length == 2
    validated = StemRulesInfo.model_validate(AR_PROFILE.stem_rules)
    assert validated.min_proclitic_stem == 2
    assert validated.min_stem == 3

    # Root-initial و / ب / ف / ي words retain their root letters across bare and definite forms
    assert arabic_stem("بائع") == arabic_stem("الْبَائِع") == arabic_stem("الْبَائِعُون") == "بايع"
    assert arabic_stem("وادي") == arabic_stem("الْوَادِي") == "واد"
    assert arabic_stem("بارد") == arabic_stem("الْبَارِد") == "بارد"
    assert arabic_stem("بداية") == arabic_stem("البداية") == "بداي"
    assert arabic_stem("فناء") == arabic_stem("الفناء") == "فناء"
    assert arabic_stem("يوم") == arabic_stem("اليوم") == "يوم"

    # Two-letter definite nouns strip ال / بال down to 2-letter stems
    assert arabic_stem("حي") == arabic_stem("الحي") == arabic_stem("الْحَي") == arabic_stem("بِالْحَي") == "حي"
    assert arabic_stem("أب") == arabic_stem("الأب") == "اب"
    assert arabic_stem("يد") == arabic_stem("اليد") == "يد"

    # Preserved ال words stay intact
    for word, expected in (
        ("الله", "الله"),
        ("الذي", "الذي"),
        ("التي", "التي"),
        ("الآن", "الان"),
        ("إلى", "الي"),
        ("ألف", "الف"),
        ("ألم", "الم"),
    ):
        assert arabic_stem(word) == expected

    # Two-letter Arabic stems pass vocab.py, glossary/index.py, and app/lexicon/ guards
    deck = [
        {"term": "حي", "lemma": "حي", "stage": "mature"},
        {"term": "بائع", "lemma": "بائع", "stage": "young"},
    ]
    stems = known_stems(deck, pair=en_ar)
    assert "حي" in stems
    assert "بايع" in stems

    stage_map = known_stage_map(deck, pair=en_ar)
    assert stage_map["stems"]["حي"] == "mature"
    assert stage_map["stems"]["بايع"] == "young"

    assert "s:حي" in Glossary.keys_for("حي", pair=en_ar)
    assert "s:حي" in Glossary.keys_for("الْحَي", pair=en_ar)

    # Rebuilt pivot.db terms_ar matches updated stems and resolves all 6 starter lesson bolded definite tokens
    db_path = ROOT / "lexicons" / "pivot.db"
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT term, stem FROM terms_ar").fetchall()
    finally:
        conn.close()
    stems_by_term = {AR_PROFILE.fold(term): stem for term, stem in rows}
    for term, stored_stem in rows:
        assert stored_stem == AR_PROFILE.stem(term), f"Stale stem in en-ar.db for {term!r}"

    for token, bare_headword in (
        ("الْبَائِع", "بائع"),
        ("الْبَائِعُون", "بائع"),
        ("الْوَادِي", "وادي"),
        ("الْحَي", "حي"),
        ("الْبَارِد", "بارد"),
    ):
        assert AR_PROFILE.stem(token) == stems_by_term[AR_PROFILE.fold(bare_headword)]

    mgr = LexiconManager(ROOT / "lexicons")
    try:
        for surface in ("الْحَي", "بِالْحَي", "الْبَائِع", "الْبَائِعُون", "الْوَادِي", "الْبَارِد"):
            assert mgr.lookup(surface, pair=en_ar) is not None, f"en-ar lexicon missed {surface!r}"
    finally:
        mgr.close()

    # Frontend reader vocab-state.js matches definite tokens against bare headword mastery
    node = shutil.which("node")
    if node:
        script = r"""
import fs from 'node:fs';
import { pathToFileURL } from 'node:url';
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const { normalizeKnownStages, wordMastery } = await import(
  pathToFileURL('packages/ui/static/js/views/reader/vocab-state.js').href
);
const stages = normalizeKnownStages(input.stageMap);
const out = Object.fromEntries(
  input.tokens.map((tok) => [tok, wordMastery(tok, stages, null, input.pair).stage])
);
process.stdout.write(JSON.stringify(out));
"""
        proc = subprocess.run(
            [node, "--input-type=module", "-e", script],
            cwd=ROOT,
            input=json.dumps(
                {
                    "pair": en_ar.to_dict(),
                    "stageMap": stage_map,
                    "tokens": ["الْحَي", "بِالْحَي", "الْبَائِع", "الْبَائِعُون"],
                },
                ensure_ascii=False,
            ),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=30,
        )
        js_stages = json.loads(proc.stdout)
        assert js_stages == {
            "الْحَي": "mature",
            "بِالْحَي": "mature",
            "الْبَائِع": "young",
            "الْبَائِعُون": "young",
        }


def test_russian_combining_acute_stress_marks_and_inline_reading_aid() -> None:
    from app.lexicon import LexiconManager

    # RU_PROFILE declares inline stress ReadingAid matching Arabic tashkeel modes
    stress_aids = [aid for aid in RU_PROFILE.reading_aids if aid.id == "stress"]
    assert len(stress_aids) == 1
    aid = stress_aids[0]
    assert aid.kind == "inline"
    assert aid.applies_to == "target"
    assert aid.default_mode == "adaptive"
    assert aid.modes == ("adaptive", "all", "off")
    assert aid.strip_pattern == r"\u0301"

    # Tokenization preserves combining acute U+0301 without splitting words
    assert RU_PROFILE.tokenize("молоко\u0301, у\u0301тром и трамва\u0301й!") == [
        "молоко\u0301",
        "у\u0301тром",
        "и",
        "трамва\u0301й",
    ]

    # Folding strips U+0301; NFC stemmer strips U+0301 while preserving й distinct from и
    assert RU_PROFILE.fold("молоко\u0301") == "молоко"
    assert RU_PROFILE.fold("за\u0301мок") == "замок"
    assert RU_PROFILE.fold("замо\u0301к") == "замок"
    assert RU_PROFILE.stem("трамва\u0301й") == "трамва" or "й" in RU_PROFILE.stem("ма\u0301й")
    assert RU_PROFILE.stem("ма\u0301й") == "май"
    assert RU_PROFILE.stem("ма\u0301й") != RU_PROFILE.stem("ма\u0301и")

    # Explicit U+0301 stress marks are honored by russian_to_ipa (e.g. замок homograph)
    ipa_castle = russian_to_ipa("за\u0301мок")
    ipa_lock = russian_to_ipa("замо\u0301к")
    assert ipa_castle is not None and ipa_lock is not None
    assert ipa_castle != ipa_lock

    # Offline en-ru lexicon resolves stressed Cyrillic surface forms
    en_ru = get_pair("en-ru")
    mgr = LexiconManager(ROOT / "lexicons")
    try:
        for surface in ("молоко\u0301", "у\u0301тро", "библиоте\u0301ка", "трамва\u0301й"):
            assert mgr.lookup(surface, pair=en_ru) is not None, f"en-ru lexicon missed {surface!r}"
    finally:
        mgr.close()




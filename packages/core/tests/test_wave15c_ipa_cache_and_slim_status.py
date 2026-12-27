"""Regression tests for Wave 15C: IPA memoization, glossary dedup, and slim /api/status."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import glossary as glossary_module
from app.api import create_app
from app.api.schemas.system import (
    LanguagePairSummary,
    LanguageProfileSummary,
    ReadingAidSummary,
)
from app.config import Settings
from app.diglot import parse_article
from app.glossary import Glossary
from app.languages import (
    EN_DE_PAIR,
    EN_ES_PAIR,
    LanguageRegistry,
    get_pair,
    list_pairs,
    list_profiles,
    phonetics,
)
from app.runtime import App

DUPLICATE_SPANISH_ARTICLE = """### Article Identification & Preview

- **Article Title:** Duplicate Vocab Article
- **Author:** Tester

# Duplicate Vocab Article

**By Tester**

El arte **pinta** (*paints*) y **pinta** (*paints*) cada día, mientras **hablar** (*to speak*)
y **hablar** (*to speak*) ayudan a aprender.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **caminar** / **caminar** (*to walk*)
- **caminar** (*to walk*)
"""


def _make_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[App, TestClient]:
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "dup-article.md").write_text(DUPLICATE_SPANISH_ARTICLE, encoding="utf-8")
    settings = Settings(corpus_dir=corpus, data_dir=tmp_path / "data")
    application = App(settings)
    application.library.refresh()
    return application, TestClient(create_app(application))


# --------------------------------------------------------------------------- #
# 1. IPA regex equivalence, memoization, and single-pass normalize_ipa
# --------------------------------------------------------------------------- #


def test_valid_ipa_regex_matches_char_predicate_across_bmp() -> None:
    for cp in range(0x10000):
        ch = chr(cp)
        assert bool(phonetics._VALID_IPA_RE.fullmatch(ch)) == phonetics._is_valid_ipa_char(ch)
    assert phonetics.normalize_ipa("/kaˈfe/\n") == "/kaˈfe/"
    assert phonetics.normalize_ipa("kaˈfe\n") == "/kaˈfe/"
    assert phonetics.normalize_ipa("ka\nfe") == "/ka fe/"
    assert phonetics.normalize_ipa("ah-BLAR") is None


def test_deterministic_ipa_caches_and_normalizes_once_per_miss(monkeypatch: pytest.MonkeyPatch) -> None:
    phonetics._deterministic_ipa_cached.cache_clear()
    calls: list[str | None] = []
    real_normalize = phonetics.normalize_ipa

    def spy_normalize(raw: str | None) -> str | None:
        calls.append(raw)
        return real_normalize(raw)

    monkeypatch.setattr(phonetics, "normalize_ipa", spy_normalize)

    es1 = phonetics.deterministic_ipa("hablar", "es")
    assert es1 == "/aˈblaɾ/"
    assert len(calls) == 1

    # Cache hit with different case / whitespace on lang_code does not re-run normalize_ipa.
    es2 = phonetics.deterministic_ipa("hablar", " ES ")
    assert es2 == es1
    assert len(calls) == 1

    fr1 = phonetics.deterministic_ipa("bonjour", "fr")
    assert fr1 is not None and fr1.startswith("/") and fr1.endswith("/")
    assert len(calls) == 2

    fr2 = phonetics.deterministic_ipa("bonjour", "FR")
    assert fr2 == fr1
    assert len(calls) == 2

    info = phonetics._deterministic_ipa_cached.cache_info()
    assert info.maxsize == 8192
    assert info.hits == 2
    assert info.misses == 2

    # Unsupported languages, empty strings, and non-strings never raise or pollute the cache.
    assert phonetics.deterministic_ipa("시간", "ko") is None
    assert phonetics.deterministic_ipa("", "es") is None
    assert phonetics.deterministic_ipa(None, "es") is None
    assert phonetics.deterministic_ipa(["hablar"], "es") is None  # type: ignore[arg-type]
    assert phonetics._deterministic_ipa_cached.cache_info().currsize == 2


# --------------------------------------------------------------------------- #
# 2. Glossary deduplication before deterministic_ipa & donor propagation
# --------------------------------------------------------------------------- #


def test_glossary_build_skips_deterministic_ipa_for_duplicates_and_existing_ipa(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    article = parse_article(DUPLICATE_SPANISH_ARTICLE, fallback_slug="dup-article")
    invoked: list[tuple[str | None, str | None]] = []
    real_det = glossary_module.deterministic_ipa

    def spy_det(text: str | None, lang_code: str | None) -> str | None:
        invoked.append((text, lang_code))
        return real_det(text, lang_code)

    monkeypatch.setattr(glossary_module, "deterministic_ipa", spy_det)

    deck = [
        {"term": "libro", "lemma": "libro", "gloss": "book", "ipa": "/ˈli.βɾo/", "language_pair": "en-es"},
        {"term": "libro", "lemma": "libro", "gloss": "book", "ipa": "/ˈli.βɾo/", "language_pair": "en-es"},
        {"term": "casa", "lemma": "casa", "gloss": "house", "language_pair": "en-es"},
        {"term": "casa", "lemma": "casa", "gloss": "house", "language_pair": "en-es"},
    ]

    glossary = Glossary(pair=EN_ES_PAIR).build([article], deck)

    # Duplicate article terms ("pinta", "hablar", "caminar") and duplicate deck word ("casa")
    # must each be transcribed only once; "libro" already had stored IPA so must be skipped.
    terms_called = [term for term, _ in invoked]
    assert terms_called.count("pinta") == 1
    assert terms_called.count("hablar") == 1
    assert terms_called.count("caminar") == 1
    assert terms_called.count("casa") == 1
    assert "libro" not in terms_called

    # Eager Entry.ipa population is preserved on surviving entries.
    assert glossary.lookup("pinta") is not None and glossary.lookup("pinta").ipa == "/ˈpinta/"
    assert glossary.lookup("casa") is not None and glossary.lookup("casa").ipa == "/ˈkasa/"
    assert glossary.lookup("libro") is not None and glossary.lookup("libro").ipa == "/ˈli.βɾo/"


def test_glossary_build_preserves_exact_surface_donor_propagation() -> None:
    article_md = """# German Sample

Ich lese ein **Buch** (*book*) und viele **Bücher** (*books*).
"""
    article = parse_article(article_md, fallback_slug="de-sample", pair=EN_DE_PAIR)
    deck = [
        {"term": "Buch", "lemma": "Buch", "gloss": "book (deck)", "ipa": "/buːx/", "language_pair": "en-de"},
    ]
    glossary = Glossary(pair=EN_DE_PAIR).build([article], deck)
    buch = glossary.lookup("Buch", article=article.slug, pair=EN_DE_PAIR)
    buecher = glossary.lookup("Bücher", article=article.slug, pair=EN_DE_PAIR)
    assert buch is not None and buch.ipa == "/buːx/"
    assert buecher is not None and buecher.ipa == "/ˈbyːçɐ/" and buecher.ipa != buch.ipa


# --------------------------------------------------------------------------- #
# 3. Separate _composed_pairs cache & slim /api/status payload
# --------------------------------------------------------------------------- #


def test_registry_caches_composed_pairs_without_mutating_list_pairs() -> None:
    reg = LanguageRegistry()
    initial_ids = [p.id for p in reg.list_pairs()]

    fr_ja_1 = reg.get("fr-ja")
    fr_ja_2 = reg.get("fr-ja")
    ko_de_1 = reg.get_or_default("ko-de")
    ko_de_2 = reg.get_or_default("ko-de")
    jp_de = reg.get("jp-de")
    ja_de = reg.get("ja-de")

    assert fr_ja_1 is fr_ja_2
    assert ko_de_1 is ko_de_2
    assert jp_de is ja_de
    assert fr_ja_1.id == "fr-ja"
    assert ko_de_1.id == "ko-de"
    assert [p.id for p in reg.list_pairs()] == initial_ids
    assert "fr-ja" in reg._composed_pairs
    assert "ko-de" in reg._composed_pairs
    assert "ja-de" in reg._composed_pairs


def test_summary_schemas_forbid_extra_nlp_fields() -> None:
    with pytest.raises(ValidationError):
        ReadingAidSummary.model_validate({
            "id": "furigana",
            "label": "Furigana",
            "kind": "ruby",
            "default_mode": "adaptive",
            "applies_to": "target",
            "modes": ["adaptive", "all", "off"],
            "prompt_hint": "LLM-only hint",
        })

    with pytest.raises(ValidationError):
        LanguageProfileSummary.model_validate({
            "code": "en",
            "name": "English",
            "native_name": "English",
            "script": "latin",
            "direction": "ltr",
            "word_spaced": True,
            "min_word_length": 3,
            "min_stem_length": 3,
            "min_source_length": 4,
            "tts_locales": ["en-US"],
            "tts_rate": 1.0,
            "reading_aids": [],
            "stopwords": ["the"],
        })

    with pytest.raises(ValidationError):
        LanguagePairSummary.model_validate({
            "id": "en-es",
            "label": "Spanish in English",
            "aliases": [],
            "base_code": "en",
            "target_code": "es",
            "base": {"code": "en", "name": "English", "stem_rules": {}},
            "target": {"code": "es", "name": "Spanish"},
        })


def test_status_payload_is_slim_and_bounded_after_composing_pairs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application, client = _make_client(tmp_path, monkeypatch)
    try:
        initial_pair_count = len(list_pairs())

        resp = client.get("/api/status")
        assert resp.status_code == 200
        raw_before = resp.content
        data = resp.json()

        # Payload size under 20 KiB at startup (11 built-in profile summaries).
        assert len(raw_before) < 20_480

        # Slim pair summaries omit heavy NLP fields.
        assert len(data["languages"]) == initial_pair_count
        for pair_summary in data["languages"]:
            assert set(pair_summary.keys()) == {
                "id", "label", "aliases", "base_code", "target_code", "base", "target",
            }
            assert set(pair_summary["base"].keys()) == {"code", "name"}
            assert set(pair_summary["target"].keys()) == {"code", "name"}
            for forbidden in ("stem_rules", "stopwords", "derived_suffixes", "abbreviations", "reading_aids", "shelves"):
                assert forbidden not in pair_summary
                assert forbidden not in pair_summary["base"]
                assert forbidden not in pair_summary["target"]

        # Slim profile summaries preserve lightweight cross-pair UI metadata
        # while omitting heavy NLP tables (stem_rules, stopwords, etc.).
        expected_profile_keys = {
            "code",
            "name",
            "native_name",
            "script",
            "direction",
            "word_spaced",
            "min_word_length",
            "min_stem_length",
            "min_source_length",
            "tts_locales",
            "tts_rate",
            "reading_aids",
        }
        profiles_by_code = {}
        for prof_summary in data["profiles"]:
            assert set(prof_summary.keys()) == expected_profile_keys
            for forbidden in ("stem_rules", "stopwords", "derived_suffixes", "abbreviations", "accent_chars"):
                assert forbidden not in prof_summary
            for aid in prof_summary["reading_aids"]:
                assert "prompt_hint" not in aid
            profiles_by_code[prof_summary["code"]] = prof_summary

        assert any(aid["id"] == "ipa" for aid in profiles_by_code["fr"]["reading_aids"])
        assert any(aid["id"] == "furigana" for aid in profiles_by_code["ja"]["reading_aids"])
        assert profiles_by_code["ja"]["word_spaced"] is False
        assert profiles_by_code["ja"]["min_word_length"] == 1
        assert profiles_by_code["ja"]["min_stem_length"] == 1
        assert profiles_by_code["ja"]["min_source_length"] == 1
        assert profiles_by_code["ko"]["min_word_length"] == 2
        assert profiles_by_code["ko"]["min_stem_length"] == 1
        assert profiles_by_code["ko"]["min_source_length"] == 1
        assert profiles_by_code["ja"]["tts_locales"] == ["ja-JP", "ja"]

        # Active language pair preserves full metadata (including stem_rules & stopwords).
        active = data["language"]
        assert active["id"] == data["active_pair"]
        assert "stem_rules" in active["target"]
        assert "stopwords" in active["target"] and len(active["target"]["stopwords"]) > 0
        assert "shelves" in active

        # Resolve composed pairs (including fr-ja, ko-de, and all 42 cross-profile pairs).
        assert get_pair("fr-ja").id == "fr-ja"
        assert get_pair("ko-de").id == "ko-de"
        profiles = list_profiles()
        for base in profiles:
            for target in profiles:
                if base.code != target.code:
                    assert get_pair(f"{base.code}-{target.code}").id == f"{base.code}-{target.code}"

        # list_pairs() and /api/status must stay bounded and under 20 KiB.
        assert len(list_pairs()) == initial_pair_count
        resp_after = client.get("/api/status")
        assert resp_after.status_code == 200
        data_after = resp_after.json()
        assert len(data_after["languages"]) == initial_pair_count
        assert len(resp_after.content) < 20_480
        assert len(json.dumps(data_after, separators=(",", ":")).encode("utf-8")) < 20_480

        # GET /api/languages continues to expose full metadata.
        langs_resp = client.get("/api/languages")
        assert langs_resp.status_code == 200
        langs_data = langs_resp.json()
        assert len(langs_data["pairs"]) == initial_pair_count
        assert "stopwords" in langs_data["pairs"][0]["target"]
        assert "stem_rules" in langs_data["pairs"][0]["target"]
        assert "stopwords" in langs_data["profiles"][0]
    finally:
        application.jobs.stop()
        application.store.close()


def test_real_status_payload_hydrates_cross_pair_ui_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    application, client = _make_client(tmp_path, monkeypatch)
    try:
        resp = client.get("/api/status")
        assert resp.status_code == 200
        status_json = resp.text
    finally:
        application.jobs.stop()
        application.store.close()

    repo_root = Path(__file__).resolve().parents[3]
    lang_module = (repo_root / "packages/ui/static/js/lib/language.js").as_uri()
    status_path = tmp_path / "status_payload.json"
    status_path.write_text(status_json, encoding="utf-8")
    script_path = tmp_path / "verify_status_hydration.mjs"
    script_path.write_text(
        f"""
import assert from 'node:assert/strict';
import {{ readFileSync }} from 'node:fs';
import {{
  activeReadingAids,
  foldForCompare,
  hydrateLanguage,
  isWordSpaced,
  minStemLength,
  minWordLength,
  resolveLanguagePair,
  ttsLangFor,
}} from {json.dumps(lang_module)};

const status = JSON.parse(readFileSync(process.argv[2], 'utf8'));
hydrateLanguage(status);

const frPair = resolveLanguagePair('en-fr');
assert.ok(frPair.target.reading_aids.some((a) => a.id === 'ipa'));
assert.ok(activeReadingAids(frPair).some((a) => a.id === 'ipa' && a.lang === 'fr'));
assert.equal(ttsLangFor('target', null, frPair), 'fr-FR');

const jaPair = resolveLanguagePair('en-ja');
assert.ok(jaPair.target.reading_aids.some((a) => a.id === 'furigana'));
assert.ok(activeReadingAids(jaPair).some((a) => a.id === 'furigana' && a.kind === 'ruby' && a.lang === 'ja'));
assert.equal(minWordLength(jaPair), 1);
assert.equal(minStemLength(jaPair), 1);
assert.equal(isWordSpaced('target', jaPair), false);
assert.equal(ttsLangFor('target', null, jaPair), 'ja-JP');
assert.equal(foldForCompare('ＴＥＳＴ', jaPair), 'test');

const composed = resolveLanguagePair('fr-ja');
assert.ok(activeReadingAids(composed).some((a) => a.id === 'furigana' && a.lang === 'ja'));
assert.equal(isWordSpaced('target', composed), false);
assert.equal(minWordLength(composed), 1);
assert.equal(ttsLangFor('target', null, composed), 'ja-JP');
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [node, str(script_path), str(status_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Node verification failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def test_real_status_payload_lazily_hydrates_full_cross_pair_nlp_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    application, client = _make_client(tmp_path, monkeypatch)
    try:
        status_resp = client.get("/api/status")
        assert status_resp.status_code == 200
        assert len(status_resp.content) < 20_480
        status_json = status_resp.text

        langs_resp = client.get("/api/languages")
        assert langs_resp.status_code == 200
        langs_json = langs_resp.text
    finally:
        application.jobs.stop()
        application.store.close()

    repo_root = Path(__file__).resolve().parents[3]
    lang_module = (repo_root / "packages/ui/static/js/lib/language.js").as_uri()
    lang_state_module = (repo_root / "packages/ui/static/js/lib/language-state.js").as_uri()
    vocab_actions_module = (repo_root / "packages/ui/static/js/views/reader/vocab-actions.js").as_uri()
    status_path = tmp_path / "status_payload.json"
    langs_path = tmp_path / "languages_payload.json"
    status_path.write_text(status_json, encoding="utf-8")
    langs_path.write_text(langs_json, encoding="utf-8")
    script_path = tmp_path / "verify_lazy_nlp_hydration.mjs"
    script_path.write_text(
        f"""
import assert from 'node:assert/strict';
import {{ readFileSync }} from 'node:fs';
import {{
  ensureLanguagePairDetails,
  getLanguagePair,
  hasFullLanguagePairMetadata,
  hydrateLanguage,
  isTargetStopword,
  resolveLanguagePair,
  selectionTarget,
  splitSentencePieces,
  stemWord,
}} from {json.dumps(lang_module)};
import {{ onLanguagePairChange }} from {json.dumps(lang_state_module)};
import {{
  isSpanMature,
  normalizeKnownStages,
  wordMastery,
}} from {json.dumps(vocab_actions_module)};

const status = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const languages = JSON.parse(readFileSync(process.argv[3], 'utf8'));

hydrateLanguage(status);

// Active pair (en-es) and its reverse (es-en) already have full profiles from status.language.
assert.equal(getLanguagePair().id, 'en-es');
assert.equal(hasFullLanguagePairMetadata('en-es'), true);
assert.equal(hasFullLanguagePairMetadata('es-en'), true);
assert.equal(hasFullLanguagePairMetadata('en-fr'), false);
assert.equal(hasFullLanguagePairMetadata('fr-ja'), false);

let fetchCount = 0;
const fetcher = async (url) => {{
  assert.equal(url, '/api/languages');
  fetchCount += 1;
  return languages;
}};

// Same-pair open must not fetch /api/languages.
const samePair = await ensureLanguagePairDetails('en-es', fetcher);
assert.equal(samePair.id, 'en-es');
assert.equal(fetchCount, 0);

// Concurrent cross-pair resolutions must deduplicate into a single /api/languages fetch
// and must not mutate activePair or trigger pair-change listeners.
let pairChangeEvents = 0;
const unsub = onLanguagePairChange(() => {{ pairChangeEvents += 1; }});
const [frPair, frJaPair] = await Promise.all([
  ensureLanguagePairDetails('en-fr', fetcher),
  ensureLanguagePairDetails('fr-ja', fetcher),
]);
unsub();

assert.equal(fetchCount, 1);
assert.equal(getLanguagePair().id, 'en-es');
assert.equal(pairChangeEvents, 0);
assert.equal(hasFullLanguagePairMetadata('en-fr'), true);
assert.equal(hasFullLanguagePairMetadata('fr-ja'), true);

// Verify full French NLP metadata & reader behaviors match full /api/languages profiles.
assert.ok(frPair.target.stopwords.length > 100);
assert.ok(Object.keys(frPair.target.stem_rules).length > 0);
assert.ok(frPair.target.abbreviations.length > 0);
assert.ok(frPair.target.accent_chars.length > 0);

assert.equal(stemWord('pris', frPair), 'prend');
assert.equal(isTargetStopword('pour', frPair), true);
assert.deepEqual(
  splitSentencePieces('Dr. Martin arrive. Il part.', frPair),
  ['Dr. Martin arrive.', 'Il part.'],
);
assert.equal(selectionTarget('Il écrit', frPair), 'English');
assert.deepEqual(
  wordMastery('pris', normalizeKnownStages({{ stems: {{ prend: 'mature' }} }}), new Set(), frPair),
  {{ stage: 'mature', due: false }},
);
assert.equal(
  isSpanMature('Cette chat', normalizeKnownStages({{ lemmas: {{ chat: 'mature' }} }}), new Set(), frPair),
  true,
);

// Composed cross-pair (fr-ja) also receives full base & target metadata.
assert.equal(stemWord('食べました', frJaPair), '食べ');
assert.ok(frJaPair.base.abbreviations.length > 0);

// Subsequent slim /api/status re-hydration (e.g. refreshDuePill) must preserve full profiles
// and avoid re-fetching /api/languages.
hydrateLanguage(status);
const frAfterStatus = resolveLanguagePair('en-fr');
assert.equal(stemWord('pris', frAfterStatus), 'prend');
assert.equal(isTargetStopword('pour', frAfterStatus), true);
assert.deepEqual(
  splitSentencePieces('Dr. Martin arrive. Il part.', frAfterStatus),
  ['Dr. Martin arrive.', 'Il part.'],
);
assert.equal(selectionTarget('Il écrit', frAfterStatus), 'English');

const dePair = await ensureLanguagePairDetails('en-de', fetcher);
assert.equal(fetchCount, 1);
assert.ok(dePair.target.stopwords.length > 0);
assert.ok(Object.keys(dePair.target.stem_rules).length > 0);
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [node, str(script_path), str(status_path), str(langs_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Node verification failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


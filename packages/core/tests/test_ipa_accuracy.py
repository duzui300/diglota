"""Regression tests for IPA accuracy, normalization, and cross-word contamination fixes."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.config import Settings
from app.diglot import parse_article
from app.glossary import Glossary
from app.languages import (
    EN_ES_PAIR,
    EN_FR_PAIR,
    deterministic_ipa,
    deterministic_pronunciation_note,
    english_to_ipa,
    french_pronunciation_note,
    french_to_ipa,
    german_to_ipa,
    has_deterministic_ipa,
    normalize_ipa,
    spanish_to_ipa,
)
from app.lexicon import LexiconManager
from app.runtime import App
from app.services import LookupService
from app.tutor import Tutor, cache_key

# --------------------------------------------------------------------------- #
# 1. Deterministic Spanish broad IPA transcriber: spanish_to_ipa()
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        # Explicit acute accents (final, penultimate, antepenultimate)
        ("habló", "/aˈblo/"),
        ("café", "/kaˈfe/"),
        ("música", "/ˈmusika/"),
        ("teléfono", "/teˈlefono/"),
        ("árbol", "/ˈaɾbol/"),
        ("lápiz", "/ˈlapis/"),
        # Penultimate stress (ends in vowel, n, or s)
        ("casa", "/ˈkasa/"),
        ("hablo", "/ˈablo/"),
        ("hablan", "/ˈablan/"),
        ("hablaba", "/aˈblaba/"),
        ("joven", "/ˈxoben/"),
        ("lunes", "/ˈlunes/"),
        ("esta", "/ˈesta/"),
        ("está", "/esˈta/"),
        # Final stress (ends in consonant other than n/s)
        ("hablar", "/aˈblaɾ/"),
        ("ciudad", "/sjuˈdad/"),
        ("reloj", "/reˈlox/"),
        ("feliz", "/feˈlis/"),
        ("papel", "/paˈpel/"),
        ("personal", "/peɾsoˈnal/"),
        ("Paraguay", "/paɾaˈɡwaj/"),
        # Unstressed monosyllabic function words vs stressed monosyllables
        ("de", "/de/"),
        ("la", "/la/"),
        ("el", "/el/"),
        ("se", "/se/"),
        ("y", "/i/"),
        ("que", "/ke/"),
        ("sol", "/ˈsol/"),
        ("sí", "/ˈsi/"),
        ("más", "/ˈmas/"),
        ("qué", "/ˈke/"),
        ("muy", "/ˈmuj/"),
        ("hoy", "/ˈoj/"),
        # Diphthongs vs hiatus (including accented í/ú and silent h)
        ("tierra", "/ˈtjera/"),
        ("bueno", "/ˈbweno/"),
        ("agua", "/ˈaɡwa/"),
        ("nación", "/naˈsjon/"),
        ("aire", "/ˈajɾe/"),
        ("Europa", "/ewˈɾopa/"),
        ("cuidado", "/kwiˈdado/"),
        ("país", "/paˈis/"),
        ("día", "/ˈdia/"),
        ("río", "/ˈrio/"),
        ("búho", "/ˈbuo/"),
        ("había", "/aˈbia/"),
        ("oír", "/oˈiɾ/"),
        ("poeta", "/poˈeta/"),
        ("leer", "/leˈeɾ/"),
        ("ahora", "/aˈoɾa/"),
        # -mente adverbs vs non-adverbs ending in -mente
        ("rápidamente", "/ˌrapidaˈmente/"),
        ("fácilmente", "/ˌfasilˈmente/"),
        ("profundamente", "/pɾoˌfundaˈmente/"),
        ("lentamente", "/ˌlentaˈmente/"),
        ("mente", "/ˈmente/"),
        ("comente", "/koˈmente/"),
        ("demente", "/deˈmente/"),
        # Digraphs & context-sensitive consonants
        ("chico", "/ˈtʃiko/"),
        ("mucho", "/ˈmutʃo/"),
        ("llamar", "/ʝaˈmaɾ/"),
        ("calle", "/ˈkaʝe/"),
        ("niño", "/ˈniɲo/"),
        ("español", "/espaˈɲol/"),
        ("perro", "/ˈpero/"),
        ("pero", "/ˈpeɾo/"),
        ("rojo", "/ˈroxo/"),
        ("alrededor", "/alredeˈdoɾ/"),
        ("Enrique", "/enˈrike/"),
        ("Israel", "/israˈel/"),
        ("queso", "/ˈkeso/"),
        ("quiero", "/ˈkjeɾo/"),
        ("guerra", "/ˈɡera/"),
        ("guitarra", "/ɡiˈtara/"),
        ("seguir", "/seˈɡiɾ/"),
        ("pingüino", "/pinˈɡwino/"),
        ("vergüenza", "/beɾˈɡwensa/"),
        ("gente", "/ˈxente/"),
        ("girar", "/xiˈɾaɾ/"),
        ("gato", "/ˈɡato/"),
        ("jugar", "/xuˈɡaɾ/"),
        ("cielo", "/ˈsjelo/"),
        ("hacer", "/aˈseɾ/"),
        ("acción", "/akˈsjon/"),
        ("zapato", "/saˈpato/"),
        ("vida", "/ˈbida/"),
        ("vuelve", "/ˈbwelbe/"),
        ("hola", "/ˈola/"),
        ("huevo", "/ˈwebo/"),
        ("examen", "/ekˈsamen/"),
        ("éxito", "/ˈeksito/"),
        ("xilófono", "/siˈlofono/"),
        ("yo", "/ˈʝo/"),
        ("ayer", "/aˈʝeɾ/"),
        # Multi-word phrases and punctuation
        ("se vuelve", "/se ˈbwelbe/"),
        ("la casa", "/la ˈkasa/"),
        ("el niño", "/el ˈniɲo/"),
        ("más personal", "/ˈmas peɾsoˈnal/"),
        ("sin embargo", "/sin emˈbaɾɡo/"),
        ("¿Cómo estás?", "/ˈkomo esˈtas/"),
    ],
)
def test_spanish_to_ipa_rules(word: str, expected: str) -> None:
    assert spanish_to_ipa(word) == expected


def test_spanish_to_ipa_rejects_empty_and_non_latin() -> None:
    assert spanish_to_ipa("") is None
    assert spanish_to_ipa("   ") is None
    assert spanish_to_ipa(None) is None
    assert spanish_to_ipa("12345!?") is None
    assert spanish_to_ipa("商店街") is None
    assert spanish_to_ipa("안녕하세요") is None


# --------------------------------------------------------------------------- #
# 2. IPA sanitizer / validator: normalize_ipa()
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("/aˈblaɾ/", "/aˈblaɾ/"),
        ("[aˈblaɾ]", "/aˈblaɾ/"),
        ("aˈblaɾ", "/aˈblaɾ/"),
        ("  /bɔ̃.ʒuʁ/  ", "/bɔ̃.ʒuʁ/"),
        ("[wa.zo]", "/wa.zo/"),
        ("/ɕoːteŋɡai/", "/ɕoːteŋɡai/"),
        ("/se  ˈbwelbe/", "/se ˈbwelbe/"),
        ("/ˌrapidaˈmente/", "/ˌrapidaˈmente/"),
    ],
)
def test_normalize_ipa_accepts_valid_inputs(raw: str, expected: str) -> None:
    assert normalize_ipa(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "   ",
        "//",
        "[]",
        "ah-BLAR",
        "/ah-BLAR/",
        "ka-sa",
        "OH-lah",
        "Pronounced ah-blar",
        "IPA: /aˈblaɾ/",
        "stress on the second syllable",
        "n/a",
        "none",
        "123",
        "/aˈblaɾ/ or /aˈbla/",
        "...",
        "ˈ",
        "a" * 150,
    ],
)
def test_normalize_ipa_rejects_invalid_inputs(raw: str | None) -> None:
    assert normalize_ipa(raw) is None


# --------------------------------------------------------------------------- #
# 3. Glossary.build() cross-word IPA contamination regression tests
# --------------------------------------------------------------------------- #


def test_glossary_build_does_not_contaminate_stem_or_minimal_pairs() -> None:
    doc = """### Article Identification & Preview

- **Article Title:** Verb Forms
- **Language Pair:** en-es

# Verb Forms

Ayer **habló** (*he spoke*) mucho,
y antes **hablaba** (*used to speak*) despacio para **hablar** (*to speak*) bien.
También **esta** (*this*) casa **está** (*is*) cerca.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **hablo** (*I speak*)
- **esta** (*this*)
"""
    article = parse_article(doc, fallback_slug="verb-forms")
    assert article is not None
    deck = [
        {
            "term": "hablar",
            "lemma": "hablar",
            "gloss": "to speak",
            "ipa": "/aˈblaɾ/",
            "pronunciation_note": "Silent h; final stress",
        },
        {
            "term": "habló",
            "lemma": "hablar",
            "gloss": "spoke",
            "ipa": "/aˈblo/",
            "pronunciation_note": "Accent on final o",
        },
        {
            "term": "está",
            "lemma": "estar",
            "gloss": "is",
            "ipa": "/esˈta/",
            "pronunciation_note": "Accent on final a",
        },
    ]
    g = Glossary(pair=EN_ES_PAIR).build([article], deck)

    # Exact surface matches receive the deck donor's IPA.
    hablar = g.lookup("hablar")
    assert hablar is not None and hablar.ipa == "/aˈblaɾ/"
    hablo_accented = g.lookup("habló")
    assert hablo_accented is not None and hablo_accented.ipa == "/aˈblo/"
    esta_accented = g.lookup("está")
    assert esta_accented is not None and esta_accented.ipa == "/esˈta/"

    # Different inflections sharing stem s:habl must NOT receive hablar's or habló's IPA;
    # they receive their own deterministic surface IPA and no stale pronunciation note.
    hablaba = g.lookup("hablaba")
    assert hablaba is not None
    assert hablaba.term == "hablaba"
    assert hablaba.ipa == "/aˈblaba/"
    assert hablaba.ipa not in {hablar.ipa, hablo_accented.ipa}
    assert hablaba.pronunciation_note is None

    # Accent minimal pairs sharing folded key w:hablo / w:esta must NOT contaminate each other.
    hablo_entries = [e for e in g.entries["w:hablo"] if e.term.lower() == "hablo"]
    assert hablo_entries
    assert all(e.ipa == "/ˈablo/" for e in hablo_entries)
    assert all(e.pronunciation_note is None for e in hablo_entries)

    esta_entries = [e for e in g.entries["w:esta"] if e.term.lower() == "esta"]
    assert esta_entries
    assert all(e.ipa == "/ˈesta/" for e in esta_entries)
    assert all(e.pronunciation_note is None for e in esta_entries)


def test_glossary_absorb_deck_word_does_not_copy_inflected_ipa_to_lemma() -> None:
    deck = [
        {
            "term": "hablaba",
            "lemma": "hablar",
            "gloss": "used to speak",
            "ipa": "/aˈblaba/",
            "pronunciation_note": "Penultimate stress on bla",
        },
    ]
    g = Glossary(pair=EN_ES_PAIR).build([], deck)
    inflected = g.lookup("hablaba")
    lemma = g.lookup("hablar")
    assert inflected is not None and inflected.ipa == "/aˈblaba/"
    assert lemma is not None and lemma.term == "hablar"
    assert lemma.ipa == "/aˈblaɾ/"
    assert lemma.ipa != inflected.ipa
    assert lemma.pronunciation_note is None


# --------------------------------------------------------------------------- #
# 4. LookupService cache contamination & deterministic Spanish IPA tests
# --------------------------------------------------------------------------- #


def _make_app(tmp_path: Path) -> App:
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(data_dir=tmp_path / "data", corpus_dir=corpus_dir)
    application = App(settings)
    application.library.refresh()
    return application


def test_lookup_service_does_not_leak_ipa_across_fold_lemma_stem_cache(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    try:
        pair = EN_ES_PAIR

        class StubTutor:
            def __init__(self) -> None:
                self.pair = pair
                self.client = SimpleNamespace(model="stub-model")

            def gloss_word(self, *, word: str, sentence: str, article_title: str) -> dict[str, Any]:
                return {
                    "lemma": "hablar",
                    "display": word,
                    "pos": "verb",
                    "gloss": "spoke",
                    "ipa": spanish_to_ipa(word) or "",
                    "pronunciation_note": f"note specific to {word}",
                }

        tutor = StubTutor()
        service = LookupService(
            store=application.store,
            library=application.library,
            lexicons=application.lexicons,
            get_active_pair=lambda: pair,
            get_lookup_tutor=lambda: tutor,  # type: ignore[arg-type]
            ensure_glossary=application.ensure_glossary,
        )

        # 1. Look up "habló" -> caches exact, fold:hablo, lemma:hablar (without inflected IPA), stem:habl
        res_hablo_acc = service.resolve_word("habló", "Él habló ayer.", None)
        assert res_hablo_acc["ipa"] == "/aˈblo/"
        assert res_hablo_acc["pronunciation_note"] == "note specific to habló"

        # Lemma cache entry written from inflected "habló" must NOT store "habló"'s surface IPA/note.
        lemma_cached = application.store.cache_get(cache_key("gloss", "lemma", "hablar", pair=pair))
        assert lemma_cached is not None
        assert "ipa" not in lemma_cached
        assert "pronunciation_note" not in lemma_cached

        # 2. Look up accent minimal pair "hablo" -> hits fold:hablo cache, must NOT get /aˈblo/ or habló's note!
        res_hablo = service.resolve_word("hablo", "Yo hablo español.", None)
        assert res_hablo["ipa"] == "/ˈablo/"
        assert "pronunciation_note" not in res_hablo

        # 3. Look up lemma "hablar" -> hits lemma:hablar cache, gets deterministic /aˈblaɾ/ and no stale note.
        res_hablar = service.resolve_word("hablar", "Quiero hablar.", None)
        assert res_hablar["ipa"] == "/aˈblaɾ/"
        assert "pronunciation_note" not in res_hablar

        # 4. Look up related inflection "hablaba" -> hits stem:habl cache, must NOT get /aˈblo/ or habló's note!
        res_hablaba = service.resolve_word("hablaba", "Ella hablaba.", None)
        assert res_hablaba["ipa"] == "/aˈblaba/"
        assert "pronunciation_note" not in res_hablaba
    finally:
        application.store.close()


def test_lookup_service_does_not_overwrite_lemma_cache_with_inflection_and_strips_for_french(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    try:
        pair = EN_FR_PAIR

        class StubFrenchTutor:
            def __init__(self) -> None:
                self.pair = pair
                self.client = SimpleNamespace(model="stub-fr")
                self.responses: dict[str, dict[str, Any]] = {
                    "parler": {
                        "lemma": "parler",
                        "display": "parler",
                        "pos": "verb",
                        "gloss": "to speak",
                        "ipa": "/paʁ.le/",
                        "pronunciation_note": "Silent final r",
                    },
                    "parlons": {
                        "lemma": "parler",
                        "display": "parlons",
                        "pos": "verb",
                        "gloss": "we speak",
                        "ipa": "/paʁ.lɔ̃/",
                        "pronunciation_note": "Nasal -ons ending",
                    },
                }

            def gloss_word(self, *, word: str, sentence: str, article_title: str) -> dict[str, Any]:
                return dict(self.responses[word])

        tutor = StubFrenchTutor()
        service = LookupService(
            store=application.store,
            library=application.library,
            lexicons=LexiconManager(tmp_path / "empty-lexicons"),
            get_active_pair=lambda: pair,
            get_lookup_tutor=lambda: tutor,  # type: ignore[arg-type]
            ensure_glossary=application.ensure_glossary,
        )

        # Cache lemma "parler" first.
        res_lemma = service.resolve_word("parler", "Je veux parler.", None)
        assert res_lemma["ipa"] == "/paʁ.le/"

        # Look up inflected "parlons" with deep=True so it hits tutor and writes caches.
        res_infl = service.resolve_word("parlons", "Nous parlons.", None, deep=True)
        assert res_infl["ipa"] == "/paʁ.lɔ̃/"

        # gloss:lemma:parler must STILL hold parler's IPA, NOT parlons's IPA.
        lemma_cached = application.store.cache_get(cache_key("gloss", "lemma", "parler", pair=pair))
        assert lemma_cached is not None
        assert lemma_cached["ipa"] == "/paʁ.le/"

        # Looking up another inflection "parlent" via stem cache must strip parlons's stale IPA/note
        # and recompute deterministic French surface IPA for "parlent".
        res_other = service.resolve_word("parlent", "Ils parlent.", None)
        assert res_other["ipa"] == french_to_ipa("parlent")
        assert res_other["ipa"] != "/paʁ.lɔ̃/"
        assert "pronunciation_note" not in res_other
    finally:
        application.store.close()


def test_lookup_service_populates_spanish_ipa_on_glossary_and_lexicon_hits(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    try:
        doc = """### Article Identification & Preview

- **Article Title:** Cafe Story
- **Language Pair:** en-es

# Cafe Story

Tomamos **café** (*coffee*) en **la ciudad** (*the city*) y vimos **volverse** (*to become*).
"""
        article = parse_article(doc, fallback_slug="cafe-story")
        assert article is not None
        deck = [
            {
                "term": "volverse",
                "lemma": "volverse",
                "gloss": "to become",
                "ipa": "/bolˈbeɾse/",
                "pronunciation_note": "Stress on ber",
            }
        ]
        g = Glossary(pair=EN_ES_PAIR).build([article], deck)

        service = LookupService(
            store=application.store,
            library=application.library,
            lexicons=application.lexicons,
            get_active_pair=lambda: EN_ES_PAIR,
            get_lookup_tutor=lambda: None,
            ensure_glossary=lambda: g,
        )

        # Glossary hit with no stored IPA gets deterministic Spanish IPA.
        cafe = service.resolve_word("café", "Tomamos café.", "cafe-story")
        assert cafe["gloss"] == "coffee"
        assert cafe["ipa"] == "/kaˈfe/"

        # Non-exact stem hit in glossary ("vuelve" -> "volverse") strips stale IPA and computes surface IPA.
        vuelve = service.resolve_word("vuelve", "Se vuelve.", "cafe-story")
        assert vuelve["gloss"] == "to become"
        assert vuelve["ipa"] == "/ˈbwelbe/"
        assert "pronunciation_note" not in vuelve

        # Bundled offline Spanish lexicon hit also receives deterministic Spanish IPA.
        if application.lexicons.get("en-es") is not None:
            lex_hit = service.resolve_word("tiempo", "Hace buen tiempo.", "cafe-story")
            assert lex_hit["source"] == "lexicon"
            assert lex_hit["ipa"] == "/ˈtjempo/"
    finally:
        application.store.close()


# --------------------------------------------------------------------------- #
# 5. Tutor.gloss_word() prompt, sanitization, and deterministic Spanish IPA
# --------------------------------------------------------------------------- #


def test_tutor_gloss_word_overrides_spanish_ipa_and_sanitizes_french_ipa() -> None:
    class FakeClient:
        is_local = False

        def __init__(self, payload: dict[str, Any]) -> None:
            self.payload = payload
            self.last_system = ""

        def complete_json(self, prompt: str, *, system: str = "", **_kwargs: Any) -> tuple[dict[str, Any], None]:
            self.last_system = system
            return dict(self.payload), None

    # Spanish: even when LLM hallucinates English respelling, Tutor outputs deterministic Spanish IPA.
    es_client = FakeClient({"lemma": "hablar", "display": "habló", "gloss": "spoke", "ipa": "ah-BLOH"})
    es_tutor = Tutor(es_client, pair=EN_ES_PAIR)  # type: ignore[arg-type]
    es_res = es_tutor.gloss_word(word="habló", sentence="Él habló ayer.", article_title="Test")
    assert es_res["ipa"] == "/aˈblo/"
    assert "exact queried surface word" in es_client.last_system
    assert "never English respellings" in es_client.last_system

    # French: registered deterministic transcriber overrides raw LLM IPA (valid or respelling).
    fr_valid_client = FakeClient({"lemma": "oiseau", "display": "oiseau", "gloss": "bird", "ipa": "[wa.zo]"})
    fr_valid = Tutor(fr_valid_client, pair=EN_FR_PAIR).gloss_word(  # type: ignore[arg-type]
        word="oiseau", sentence="Un oiseau.", article_title=""
    )
    assert fr_valid["ipa"] == "/wazo/"

    fr_bad_client = FakeClient({"lemma": "oiseau", "display": "oiseau", "gloss": "bird", "ipa": "wah-ZOH"})
    fr_bad = Tutor(fr_bad_client, pair=EN_FR_PAIR).gloss_word(  # type: ignore[arg-type]
        word="oiseau", sentence="Un oiseau.", article_title=""
    )
    assert fr_bad["ipa"] == "/wazo/"


# --------------------------------------------------------------------------- #
# 6. Deterministic French IPA (french_to_ipa / deterministic_ipa) & API hydration
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("word", "expected_substrings"),
    [
        ("bonjour", ("bɔ̃", "ʒuʁ")),
        ("oiseau", ("w", "zo")),
        ("château", ("ʃ", "to")),
        ("mémoire", ("me", "mwaʁ")),
        ("beaucoup", ("bo", "ku")),
        ("parler", ("paʁ", "le")),
        ("parlent", ("paʁl",)),
        ("nation", ("na", "sjɔ̃")),
        ("temps", ("tɑ̃",)),
        ("fleur", ("fl", "ʁ")),
        ("lecture", ("lɛk", "tyʁ")),
        ("fenêtre", ("f", "nɛtʁ")),
    ],
)
def test_french_to_ipa_produces_valid_normalized_ipa(word: str, expected_substrings: tuple[str, ...]) -> None:
    ipa = french_to_ipa(word)
    assert ipa is not None
    assert ipa.startswith("/") and ipa.endswith("/")
    assert normalize_ipa(ipa) == ipa
    for sub in expected_substrings:
        assert sub in ipa, f"Expected {sub!r} in french_to_ipa({word!r}) -> {ipa!r}"


@pytest.mark.parametrize(
    ("word", "expected_ipa"),
    [
        # Verbal 3rd-person plural -ent and imperfect/conditional -aient (silent -ent)
        ("parlent", "/paʁl/"),
        ("étaient", "/etɛ/"),
        ("lisaient", "/lizɛ/"),
        ("mangeaient", "/mɑ̃ʒɛ/"),
        ("mangeons", "/mɑ̃ʒɔ̃/"),
        ("mangeait", "/mɑ̃ʒɛ/"),
        ("entrent", "/ɑ̃tʁ/"),
        ("offrent", "/ɔfʁ/"),
        ("ouvrent", "/uvʁ/"),
        ("fournissent", "/fuʁnis/"),
        ("répondent", "/ʁepɔ̃d/"),
        ("cédaient", "/sedɛ/"),
        ("rentraient", "/ʁɑ̃tʁɛ/"),
        ("arrivent", "/aʁiv/"),
        ("prennent", "/pʁɛn/"),
        ("étudient", "/etydi/"),
        ("aiment", "/ɛm/"),
        ("dorment", "/dɔʁm/"),
        # Pronounced -ent exceptions (monosyllables, -ment adverbs/nouns, non-verb -ent)
        ("souvent", "/suvɑ̃/"),
        ("cent", "/sɑ̃/"),
        ("vent", "/vɑ̃/"),
        ("lent", "/lɑ̃/"),
        ("dent", "/dɑ̃/"),
        ("précédent", "/pʁesedɑ̃/"),
        ("récent", "/ʁesɑ̃/"),
        ("cohérent", "/kɔeʁɑ̃/"),
        ("argent", "/aʁʒɑ̃/"),
        ("moment", "/mɔmɑ̃/"),
        ("seulement", "/sœləmɑ̃/"),
        ("patient", "/pasjɑ̃/"),
        ("impatient", "/ɛ̃pasjɑ̃/"),
        ("convient", "/kɔ̃vjɛ̃/"),
        ("client", "/klijɑ̃/"),
    ],
)
def test_french_to_ipa_verbal_ent_aient_and_pronounced_exceptions(word: str, expected_ipa: str) -> None:
    ipa = french_to_ipa(word)
    assert ipa == expected_ipa, f"french_to_ipa({word!r}) -> {ipa!r}, expected {expected_ipa!r}"
    assert normalize_ipa(ipa) == ipa


def test_compiled_en_fr_lexicon_has_accurate_verbal_ent_aient_ipa() -> None:
    import sqlite3

    db_path = Path(__file__).resolve().parents[3] / "lexicons" / "en-fr.db"
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = dict(
            conn.execute(
                "SELECT term, ipa FROM entries WHERE term IN "
                "('lisaient', 'cédaient', 'rentraient', 'entrent', 'fournissent', 'répondent', 'souvent', 'précédent', 'récent')"
            ).fetchall()
        )
    finally:
        conn.close()
    assert rows["lisaient"] == "/lizɛ/"
    assert rows["cédaient"] == "/sedɛ/"
    assert rows["rentraient"] == "/ʁɑ̃tʁɛ/"
    assert rows["entrent"] == "/ɑ̃tʁ/"
    assert rows["fournissent"] == "/fuʁnis/"
    assert rows["répondent"] == "/ʁepɔ̃d/"
    assert rows["souvent"] == "/suvɑ̃/"
    assert rows["précédent"] == "/pʁesedɑ̃/"
    assert rows["récent"] == "/ʁesɑ̃/"


def test_deterministic_ipa_dispatches_es_and_fr_and_returns_none_for_others() -> None:
    assert deterministic_ipa("café", "es") == "/kaˈfe/"
    assert deterministic_ipa("bonjour", "fr") == french_to_ipa("bonjour")
    assert deterministic_ipa("时间", "zh") is None
    assert deterministic_ipa("시간", "ko") is None
    assert deterministic_ipa("", "fr") is None


@pytest.mark.parametrize(
    ("lang_code", "expected"),
    [
        ("es", True),
        ("fr", True),
        ("de", True),
        ("en", True),
        ("ES", True),
        ("Fr", True),
        (" De ", True),
        ("\ten\n", True),
        ("zh", False),
        ("ko", False),
        ("ja", False),
        ("xx", False),
        ("", False),
        ("   ", False),
        (None, False),
        (123, False),
        (["es"], False),
    ],
)
def test_has_deterministic_ipa_capability_helper(lang_code: Any, expected: bool) -> None:
    from app.languages import phonetics

    assert has_deterministic_ipa(lang_code) is expected
    assert phonetics.has_deterministic_ipa(lang_code) is expected


def test_has_deterministic_ipa_reflects_registered_transcribers(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.languages import phonetics

    assert has_deterministic_ipa("nl") is False
    monkeypatch.setitem(phonetics._TRANSCRIBERS, "nl", lambda text: "/ˈboːk/" if text == "boek" else None)
    assert has_deterministic_ipa("nl") is True
    assert has_deterministic_ipa(" NL ") is True


@pytest.mark.parametrize(
    ("word", "expected_ipa"),
    [
        # Bug fix 1: œu lookahead at i + 2 (open œ before pronounced consonant, closed ø before silent/end)
        ("œuf", "/œf/"),
        ("bœuf", "/bœf/"),
        ("mœurs", "/mœʁ/"),
        ("vœu", "/vø/"),
        ("nœud", "/nø/"),
        ("œuvre", "/œvʁ/"),
        # Bug fix 2: tion nasal boundary check (preserving prev != "s")
        ("nation", "/nasjɔ̃/"),
        ("national", "/nasjɔnal/"),
        ("dictionnaire", "/diksjɔnɛʁ/"),
        ("question", "/kɛstjɔ̃/"),
        ("gestion", "/ʒɛstjɔ̃/"),
        # Bug fix 3: tiel / -tielle without doubling l
        ("essentiel", "/ɛsɑ̃sjɛl/"),
        ("essentiels", "/ɛsɑ̃sjɛl/"),
        ("essentielle", "/ɛsɑ̃sjɛl/"),
        ("essentielles", "/ɛsɑ̃sjɛl/"),
        # Bug fix 4: aux mid-word preserves x while word-final x stays silent
        ("auxiliaire", "/oksiljɛʁ/"),
        ("chevaux", "/ʃəvo/"),
        ("faux", "/fo/"),
    ],
)
def test_french_to_ipa_bugfix_rules(word: str, expected_ipa: str) -> None:
    ipa = french_to_ipa(word)
    assert ipa == expected_ipa, f"french_to_ipa({word!r}) -> {ipa!r}, expected {expected_ipa!r}"
    assert normalize_ipa(ipa) == ipa


@pytest.mark.parametrize(
    ("word", "expected_ipa"),
    [
        # Final endings: -es, -ient (verbal & nominal), -ez, -et
        ("tables", "/tabl/"),
        ("crient", "/kʁi/"),
        ("oublient", "/ubli/"),
        ("orient", "/ɔʁjɑ̃/"),
        ("parlez", "/paʁle/"),
        ("assez", "/ase/"),
        ("poulet", "/pulɛ/"),
        ("sujet", "/syʒɛ/"),
        # Trigraphs & liquids: eaux, oin, aill, eill, euill/œill, ouill, ill, ail, eil, euil, tieux
        ("châteaux", "/ʃato/"),
        ("loin", "/lwɛ̃/"),
        ("travailler", "/tʁavaje/"),
        ("meilleur", "/mɛjœʁ/"),
        ("feuille", "/fœj/"),
        ("œillet", "/œjɛ/"),
        ("bouillir", "/bujiʁ/"),
        ("famille", "/famij/"),
        ("village", "/vilaʒ/"),
        ("travail", "/tʁavaj/"),
        ("travails", "/tʁavaj/"),
        ("soleil", "/sɔlɛj/"),
        ("soleils", "/sɔlɛj/"),
        ("seuil", "/sœj/"),
        ("seuils", "/sœj/"),
        ("ambitieux", "/ɑ̃bisjø/"),
        # Consonant digraphs: ph, gn, th, qu, gu, cc, sc
        ("photo", "/fɔto/"),
        ("montagne", "/mɔ̃taɲ/"),
        ("théâtre", "/teatʁ/"),
        ("quatre", "/katʁ/"),
        ("guitare", "/ɡitaʁ/"),
        ("guerre", "/ɡɛʁ/"),
        ("accent", "/aksɑ̃/"),
        ("scène", "/sɛn/"),
        # Nasal & oral digraphs: in/im/yn/ym, un/um, au, ui
        ("matin", "/matɛ̃/"),
        ("important", "/ɛ̃pɔʁtɑ̃/"),
        ("syntaxe", "/sɛ̃taks/"),
        ("symbole", "/sɛ̃bɔl/"),
        ("lundi", "/lœ̃di/"),
        ("humble", "/œ̃bl/"),
        ("chaud", "/ʃo/"),
        ("suite", "/sɥit/"),
        # Double consonants: cc, gg, ss, rr
        ("accord", "/akɔʁ/"),
        ("aggraver", "/aɡʁave/"),
        ("passer", "/pase/"),
        ("terre", "/tɛʁ/"),
        # Single-character rules: æ, œ, ô, i, y, e, ç, x, q, w
        ("æquo", "/eko/"),
        ("cœlacanthe", "/kœlakɑ̃t/"),
        ("côté", "/kote/"),
        ("lion", "/ljɔ̃/"),
        ("yoga", "/jɔɡa/"),
        ("stylo", "/stilo/"),
        ("sec", "/sɛk/"),
        ("garçon", "/ɡaʁsɔ̃/"),
        ("exemple", "/ɛɡzɑ̃pl/"),
        ("taxi", "/taksi/"),
        ("coq", "/kɔk/"),
        ("wagon", "/waɡɔ̃/"),
        # Hyphens, proclitics, and generic apostrophes
        ("peut-être", "/pøɛtʁ/"),
        ("l'ami", "/lami/"),
        ("d'accord", "/dakɔʁ/"),
        ("jusqu'ici", "/ʒyskisi/"),
        ("entr'acte", "/ɑ̃tʁakt/"),
    ],
)
def test_french_to_ipa_branch_coverage(word: str, expected_ipa: str) -> None:
    ipa = french_to_ipa(word)
    assert ipa == expected_ipa, f"french_to_ipa({word!r}) -> {ipa!r}, expected {expected_ipa!r}"
    assert normalize_ipa(ipa) == ipa


@pytest.mark.parametrize("raw", [None, "", "   ", "12345!?", "商店街", "안녕하세요"])
def test_french_to_ipa_rejects_empty_and_non_latin(raw: str | None) -> None:
    assert french_to_ipa(raw) is None


def test_phonetics_registry_dispatcher_and_decomposed_matchers(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.languages import phonetics
    from app.languages.phonetics import es as es_mod
    from app.languages.phonetics import fr as fr_mod

    # Registry contains built-in transcribers and dispatches case/whitespace-insensitively.
    assert set(phonetics._TRANSCRIBERS.keys()) == {"es", "fr", "de", "en", "it", "pt", "ru"}
    assert phonetics._TRANSCRIBERS["es"] is spanish_to_ipa
    assert phonetics._TRANSCRIBERS["fr"] is french_to_ipa
    assert phonetics._TRANSCRIBERS["de"] is german_to_ipa
    assert phonetics._TRANSCRIBERS["en"] is english_to_ipa
    assert deterministic_ipa("hablar", " ES ") == "/aˈblaɾ/"
    assert deterministic_ipa("nation", " FR ") == "/nasjɔ̃/"
    assert deterministic_ipa("Buch", " DE ") == "/buːx/"
    assert deterministic_ipa("water", " EN ") == english_to_ipa("water")
    assert deterministic_ipa("hablar", None) is None

    # Inputs exceeding _MAX_CACHEABLE_INPUT_LEN bypass the LRU cache without error.
    long_text = " ".join(["casa"] * 80)
    assert len(long_text) > phonetics._MAX_CACHEABLE_INPUT_LEN
    assert deterministic_ipa(long_text, "es") is None  # exceeds _MAX_IPA_LEN cleanly

    # Registering a custom transcriber in _TRANSCRIBERS works without modifying built-in logic.
    monkeypatch.setitem(phonetics._TRANSCRIBERS, "nl", lambda text: "/ˈboːk/" if text == "boek" else None)
    phonetics._deterministic_ipa_cached.cache_clear()
    assert deterministic_ipa("boek", "nl") == "/ˈboːk/"
    assert deterministic_ipa("other", "nl") is None

    # Decomposed ES & FR helpers behave predictably in isolation.
    assert es_mod._match_es_digraph("chico", 0, 5) == ((("tʃ", False, False),), 2)
    assert es_mod._match_es_digraph("pingüino", 3, 8) == ((("ɡ", False, False), ("u", True, False)), 2)
    assert es_mod._match_es_digraph("casa", 0, 4) is None
    assert fr_mod._match_fr_ti_suffix("national", 2, "tional", "a") == ("sjɔ", 3)
    assert fr_mod._match_fr_ti_suffix("nation", 2, "tion", "a") == ("sjɔ̃", 4)
    assert fr_mod._match_fr_ti_suffix("essentielle", 5, "tielle", "n") == ("sjɛl", 5)
    assert fr_mod._match_fr_ti_suffix("question", 4, "tion", "s") is None
    assert fr_mod._match_fr_oral_digraph("œuf", 0, "œuf") == ("œ", 2)
    assert fr_mod._match_fr_oral_digraph("vœu", 1, "œu") == ("ø", 2)



def test_glossary_and_article_glossary_endpoints_expose_ipa_for_es_and_fr(tmp_path: Path) -> None:
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    (corpus_dir / "fr-rain.md").write_text(
        """### Article Identification & Preview

- **Article Title:** Rainy Cafe
- **Language Pair:** en-fr
- **Register:** conversation
- **Level:** A1
- **Weave:** Mixed

# Rainy Cafe

We ordered **bonjour** (*hello*) and **mémoire** (*memory*). Nous aimons la lecture au café.
""",
        encoding="utf-8",
    )
    settings = Settings(
        data_dir=tmp_path / "data",
        corpus_dir=corpus_dir,
        active_pair="en-fr",
    )
    application = App(settings)
    try:
        client = TestClient(create_app(application))

        # Global glossary exposes deterministic French IPA
        g_res = client.get("/api/glossary")
        assert g_res.status_code == 200
        entries = g_res.json()["entries"]
        assert entries["w:bonjour"][0]["ipa"] == french_to_ipa("bonjour")
        assert entries["w:memoire"][0]["ipa"] == french_to_ipa("mémoire")

        # Article-scoped glossary exposes deterministic French IPA for uncovered lexicon words
        art_res = client.get("/api/glossary/article/fr-rain")
        assert art_res.status_code == 200
        art_entries = art_res.json()["entries"]
        assert art_entries["w:lecture"][0]["ipa"] == french_to_ipa("lecture")
    finally:
        application.lexicons.close()
        application.jobs.stop()
        application.store.close()


# --------------------------------------------------------------------------- #
# 7. German G2P, English offline IPA, French audited fixes & pronunciation notes
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("word", "expected_substrings"),
    [
        ("Buch", ("buːx",)),
        ("Bücher", ("ˈbyːçɐ",)),
        ("Haus", ("haʊs",)),
        ("Häuser", ("ˈhɔʏzɐ",)),
        ("Straße", ("ˈʃtʁaːsə",)),
        ("Sprache", ("ˈʃpʁaːxə",)),
        ("Tag", ("taːk",)),
        ("Freund", ("fʁɔʏnt",)),
        ("Schule", ("ʃuːlə",)),
        ("nicht", ("nɪçt",)),
        ("ich", ("ɪç",)),
        ("verstehen", ("fɛɐˈ",)),
        ("studieren", ("ˈiːʁən",)),
        ("Bäckerei", ("bɛkəˈʁaɪ",)),
    ],
)
def test_german_to_ipa_rules_and_normalization(word: str, expected_substrings: tuple[str, ...]) -> None:
    ipa = german_to_ipa(word)
    assert ipa is not None
    assert normalize_ipa(ipa) == ipa
    for sub in expected_substrings:
        assert sub in ipa, f"Expected {sub!r} in german_to_ipa({word!r}) -> {ipa!r}"
    assert deterministic_ipa(word, "de") == ipa


def test_german_to_ipa_rejects_empty_and_non_latin() -> None:
    assert german_to_ipa("") is None
    assert german_to_ipa(None) is None
    assert german_to_ipa("12345") is None
    assert german_to_ipa("中文") is None


@pytest.mark.parametrize(
    ("word", "expected_substrings"),
    [
        ("water", ("wɔtɚ",)),
        ("thought", ("θɔt",)),
        ("colonel", ("kɝnəl",)),
        ("island", ("aɪlənd",)),
        ("information", ("ɪnfɚˈmeɪʃən",)),
        ("high-speed", ("haɪ", "spid")),
        ("watched", ("t",)),
        ("dogs", ("z",)),
        ("watches", ("ɪz",)),
        ("running", ("ɪŋ",)),
        ("busan", ("buˈsɑn",)),
        ("hangzhou", ("hɑŋˈdʒoʊ",)),
    ],
)
def test_english_to_ipa_table_and_inflections(word: str, expected_substrings: tuple[str, ...]) -> None:
    ipa = english_to_ipa(word)
    assert ipa is not None
    assert normalize_ipa(ipa) == ipa
    for sub in expected_substrings:
        assert sub in ipa, f"Expected {sub!r} in english_to_ipa({word!r}) -> {ipa!r}"
    assert deterministic_ipa(word, "en") == ipa


def test_english_to_ipa_returns_none_for_oov_and_non_latin() -> None:
    assert english_to_ipa("Xyzzyplugh") is None
    assert english_to_ipa("Qwertzuiop") is None
    assert english_to_ipa("") is None
    assert english_to_ipa(None) is None
    assert english_to_ipa("日本語") is None


def test_compiled_de_and_en_lexicons_meet_ipa_coverage_targets() -> None:
    import sqlite3

    lex_dir = Path(__file__).resolve().parents[3] / "lexicons"
    de_total = de_ipa = 0
    for db_path in sorted(lex_dir.glob("*-de.db")):
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            for (ipa,) in conn.execute("SELECT ipa FROM entries"):
                de_total += 1
                if ipa and normalize_ipa(ipa) == ipa:
                    de_ipa += 1
        finally:
            conn.close()
    assert de_total > 0 and de_ipa == de_total

    en_total = en_ipa = 0
    for db_path in sorted(lex_dir.glob("*-en.db")):
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            for (ipa,) in conn.execute("SELECT ipa FROM entries"):
                en_total += 1
                if ipa and normalize_ipa(ipa) == ipa:
                    en_ipa += 1
        finally:
            conn.close()
    assert en_total > 0 and (en_ipa / en_total) >= 0.95


@pytest.mark.parametrize(
    ("word", "expected_ipa"),
    [
        ("chalutiers", "/ʃalytje/"),
        ("entiers", "/ɑ̃tje/"),
        ("feuillets", "/fœjɛ/"),
        ("rochers", "/ʁɔʃe/"),
        ("travers", "/tʁavɛʁ/"),
        ("volontiers", "/vɔlɔ̃tje/"),
        ("hiver", "/ivɛʁ/"),
        ("l'hiver", "/livɛʁ/"),
        ("dernier", "/dɛʁnje/"),
        ("papier", "/papje/"),
        ("quartier", "/kaʁtje/"),
        ("pierre", "/pjɛʁ/"),
        ("ancienne", "/ɑ̃sjɛn/"),
        ("maintiennent", "/mɛ̃tjɛn/"),
        ("corps", "/kɔʁ/"),
        ("longtemps", "/lɔ̃tɑ̃/"),
        ("printemps", "/pʁɛ̃tɑ̃/"),
        ("compte", "/kɔ̃t/"),
        ("expérience", "/ɛkspeʁjɑ̃s/"),
        ("science", "/sjɑ̃s/"),
        ("européen", "/œʁɔpeɛ̃/"),
        ("chronique", "/kʁɔnik/"),
        ("psychologie", "/psikɔlɔʒi/"),
        ("technologie", "/tɛknɔlɔʒi/"),
        ("initial", "/inisjal/"),
        ("voyage", "/vwajaʒ/"),
        ("citoyen", "/sitwajɛ̃/"),
        ("payer", "/pɛje/"),
        ("aujourd'hui", "/oʒuʁdɥi/"),
    ],
)
def test_french_to_ipa_audited_rule_fixes(word: str, expected_ipa: str) -> None:
    ipa = french_to_ipa(word)
    assert ipa == expected_ipa, f"french_to_ipa({word!r}) -> {ipa!r}, expected {expected_ipa!r}"
    assert normalize_ipa(ipa) == ipa


def test_french_pronunciation_notes_and_lexicon_hygiene() -> None:
    import sqlite3

    for word in ("aujourd'hui", "longtemps", "chalutiers", "compte", "l'hiver", "science"):
        note = french_pronunciation_note(word)
        assert note is not None
        assert 1 <= len(note.split()) <= 12
        assert deterministic_pronunciation_note(word, "fr") == note

    assert deterministic_pronunciation_note("hablar", "es") is not None
    assert deterministic_pronunciation_note("Buch", "de") is not None
    assert deterministic_pronunciation_note("water", "en") is not None
    assert deterministic_pronunciation_note("時間", "ja") is None
    assert deterministic_pronunciation_note("时间", "zh") is None
    assert deterministic_pronunciation_note("시간", "ko") is None
    assert french_pronunciation_note("") is None
    assert french_pronunciation_note("中文") is None

    for mono in ("eau", "beau", "fils"):
        mono_note = french_pronunciation_note(mono)
        assert mono_note is not None
        assert "final-syllable stress" not in mono_note.lower()
        assert 1 <= len(mono_note.split()) <= 12

    lex_dir = Path(__file__).resolve().parents[3] / "lexicons"
    for db_path in sorted(lex_dir.glob("*-fr.db")):
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            split_rows = conn.execute(
                "SELECT term FROM entries WHERE term IN ('aujourd', 'hui')"
            ).fetchall()
            assert not split_rows, f"Found split aujourd/hui rows in {db_path.name}: {split_rows}"
            if db_path.name == "en-fr.db":
                row = conn.execute(
                    "SELECT ipa, pronunciation_note FROM entries WHERE term = \"aujourd'hui\""
                ).fetchone()
                assert row is not None
                assert row[0] == "/oʒuʁdɥi/"
                assert row[1] and len(row[1].split()) <= 12
                total, with_notes = conn.execute(
                    "SELECT COUNT(*), SUM(CASE WHEN pronunciation_note != '' THEN 1 ELSE 0 END) FROM entries"
                ).fetchone()
                assert total > 0 and with_notes == total
        finally:
            conn.close()


@pytest.mark.parametrize(
    ("word", "expected_substrings"),
    [
        # 6 audited German double-stress words -> single primary stress
        ("Ergebnis", ("ɛɐˈ",)),
        ("vergessen", ("fɛɐˈɡɛsən",)),
        ("Gegenwart", ("ˈɡeːɡ",)),
        ("verbessern", ("fɛɐˈbɛsɐn",)),
        ("begegnet", ("bəˈɡ",)),
        ("Begegnung", ("bəˈɡ", "ʊŋ")),
        # 4 audited false be-/ge- prefix splits
        ("Beitrag", ("ˈbaɪtʁa",)),
        ("Beispiel", ("ˈbaɪʃpiːl",)),
        ("gestern", ("ˈɡɛstɐn",)),
        ("Berge", ("ˈbɛɐɡə",)),
        # Unstressed -ig- uses short /ɪ/
        ("einige", ("ˈaɪnɪɡə",)),
        ("weniger", ("ˈveːnɪɡɐ",)),
        ("Genehmigungen", ("ɡəˈneːmɪɡʊŋən",)),
        ("einzigartig", ("ˈaɪntsɪɡaɐtɪç",)),
        ("nachhaltige", ("ɪɡə",)),
        ("vielfältige", ("ɪɡə",)),
        ("überschüssiger", ("ɪɡɐ",)),
        # -s+chen diminutives & stressed e in bequem
        ("bisschen", ("ˈbɪsçən",)),
        ("Häuschen", ("ˈhɔʏsçən",)),
        ("Röschen", ("sçən",)),
        ("Döschen", ("sçən",)),
        ("Näschen", ("sçən",)),
        ("Höschen", ("sçən",)),
        ("bequem", ("bəˈkveːm",)),
        # Non-prefix words with impossible 2-consonant remainder onsets (nt, ns, lt)
        ("ernten", ("ˈɛɐntən",)),
        ("Ernte", ("ˈɛɐntə",)),
        ("ernsthaft", ("ˈɛɐnst",)),
        ("gelten", ("ˈɡɛltən",)),
    ],
)
def test_german_to_ipa_audited_fixes(word: str, expected_substrings: tuple[str, ...]) -> None:
    ipa = german_to_ipa(word)
    assert ipa is not None
    assert normalize_ipa(ipa) == ipa
    assert ipa.count("ˈ") == 1, f"Expected single primary stress in german_to_ipa({word!r}) -> {ipa!r}"
    for sub in expected_substrings:
        assert sub in ipa, f"Expected {sub!r} in german_to_ipa({word!r}) -> {ipa!r}"


@pytest.mark.parametrize(
    ("phrase", "expected_ipa"),
    [
        ("vêtements", "/vɛtəmɑ̃/"),
        ("enfants", "/ɑ̃fɑ̃/"),
        ("comment", "/kɔmɑ̃/"),
        ("exemple", "/ɛɡzɑ̃pl/"),
        ("exister", "/ɛɡziste/"),
        ("exiger", "/ɛɡziʒe/"),
        ("pied", "/pje/"),
        ("enfer", "/ɑ̃fɛʁ/"),
        ("direct", "/diʁɛkt/"),
        ("contact", "/kɔ̃takt/"),
        ("exact", "/ɛɡzakt/"),
        ("les amis", "/le zami/"),
        ("un ami", "/œ̃ nami/"),
        ("nous avons", "/nu zavɔ̃/"),
    ],
)
def test_french_to_ipa_audited_wave26_fixes_and_liaison(phrase: str, expected_ipa: str) -> None:
    ipa = french_to_ipa(phrase)
    assert ipa == expected_ipa, f"french_to_ipa({phrase!r}) -> {ipa!r}, expected {expected_ipa!r}"
    assert normalize_ipa(ipa) == ipa


@pytest.mark.parametrize(
    "word",
    [
        "women",
        "doubt",
        "vision",
        "chef",
        "chaos",
        "blood",
        "poor",
        "prove",
        "guitar",
        "interesting",
        "castle",
        "ghost",
        "stomach",
        "receipt",
    ],
)
def test_english_to_ipa_covers_common_words_beyond_starter_set(word: str) -> None:
    ipa = english_to_ipa(word)
    assert ipa is not None
    assert normalize_ipa(ipa) == ipa
    assert deterministic_ipa(word, "en") == ipa


@pytest.mark.parametrize(
    "word",
    [
        "overcaffeinated",
        "microblogging",
        "bramblewood",
        "unfriendliness",
        "flabbergasting",
    ],
)
def test_english_to_ipa_oov_morphological_and_g2p_fallback(word: str) -> None:
    ipa = english_to_ipa(word)
    assert ipa is not None
    assert normalize_ipa(ipa) == ipa


def test_european_pronunciation_notes_and_recompiled_lexicons() -> None:
    import sqlite3

    samples = {
        "en": ("doubt", "thought", "castle", "vision", "knight", "water", "cat"),
        "es": ("hablar", "niño", "perro", "calle", "queso", "pingüino", "sol"),
        "de": ("Buch", "ich", "Schule", "Straße", "Häuser", "Tag", "verstehen", "Ergebnis"),
        "fr": ("bonjour", "vêtements", "comment", "eau", "beau", "fils"),
    }
    for lang, words in samples.items():
        for word in words:
            note = deterministic_pronunciation_note(word, lang)
            assert note is not None, f"Missing note for ({word!r}, {lang!r})"
            assert 1 <= len(note.split()) <= 12, f"Note too long for ({word!r}, {lang!r}): {note!r}"
        assert deterministic_pronunciation_note("", lang) is None
        assert deterministic_pronunciation_note("12345", lang) is None
        assert deterministic_pronunciation_note("日本語", lang) is None

    lex_dir = Path(__file__).resolve().parents[3] / "lexicons"
    for lang in ("en", "es", "de", "fr"):
        total = with_notes = 0
        for db_path in sorted(lex_dir.glob(f"*-{lang}.db")):
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                for term, ipa, note in conn.execute("SELECT term, ipa, pronunciation_note FROM entries"):
                    total += 1
                    assert ipa and normalize_ipa(ipa) == ipa, f"Invalid IPA in {db_path.name}: {term} -> {ipa}"
                    if lang == "de":
                        assert ipa.count("ˈ") <= 1, f"Double stress in {db_path.name}: {term} -> {ipa}"
                    if note:
                        with_notes += 1
                        assert len(note.split()) <= 12, f"Long note in {db_path.name}: {term} -> {note}"
            finally:
                conn.close()
        assert total > 0 and (with_notes / total) >= 0.95, (
            f"Low note coverage for *-{lang}.db: {with_notes}/{total}"
        )


def test_en_de_fr_pronunciation_note_rule_regressions() -> None:
    import sqlite3

    # 1. English affricates vs standalone fricatives
    for word in ("job", "language", "bridge", "energy"):
        note = deterministic_pronunciation_note(word, "en")
        assert note is not None
        assert "j sound (/dʒ/)" in note.lower(), f"Unexpected EN note for {word!r}: {note!r}"
        assert "soft /ʒ/" not in note.lower()
        assert len(note.split()) <= 12

    for word in ("chair", "teach", "child", "church", "change"):
        note = deterministic_pronunciation_note(word, "en")
        assert note is not None
        assert "ch sound (/tʃ/)" in note.lower(), f"Unexpected EN note for {word!r}: {note!r}"
        assert "soft /ʒ/" not in note.lower()
        assert "sh sound (/ʃ/)" not in note.lower()
        assert len(note.split()) <= 12

    vision_note = deterministic_pronunciation_note("vision", "en")
    assert vision_note is not None and "soft /ʒ/ sound" in vision_note.lower()
    nation_note = deterministic_pronunciation_note("nation", "en")
    assert nation_note is not None and "sh sound (/ʃ/)" in nation_note.lower()

    # 2. German non-initial sp/st, -tion vs z, and inseparable prefix alignment
    for word in ("verstehen", "Beispiel", "bestehen", "entsteht", "Verständnis"):
        note = deterministic_pronunciation_note(word, "de")
        assert note is not None
        assert "sp/st pronounced /ʃ/" in note.lower(), f"Unexpected DE note for {word!r}: {note!r}"
        assert "sch pronounced /ʃ/" not in note.lower()
        assert len(note.split()) <= 12

    schule_note = deterministic_pronunciation_note("Schule", "de")
    assert schule_note is not None and "sch pronounced /ʃ/" in schule_note.lower()
    strasse_note = deterministic_pronunciation_note("Straße", "de")
    assert strasse_note is not None and "initial sp/st pronounced /ʃ/" in strasse_note.lower()

    for word in ("Tradition", "Information", "Generation", "Generationen"):
        note = deterministic_pronunciation_note(word, "de")
        assert note is not None
        assert "z pronounced /ts/" not in note.lower(), f"False z cue for {word!r}: {note!r}"
        assert "-tion pronounced /ts" in note.lower(), f"Missing -tion cue for {word!r}: {note!r}"
        assert "unstressed prefix" not in note.lower(), f"False prefix cue for {word!r}: {note!r}"
        assert "stress on marked syllable" in note.lower(), f"Unexpected stress cue for {word!r}: {note!r}"
        assert len(note.split()) <= 12

    gen_ipa = german_to_ipa("Generator")
    assert gen_ipa is not None and not gen_ipa.startswith("/ɡəˈ")

    geniessen_note = deterministic_pronunciation_note("genießen", "de")
    assert geniessen_note is not None
    assert "unstressed prefix; root stress" in geniessen_note.lower()

    # 3. French pronounced final x vs silent final x
    for word in ("six", "dix"):
        note = deterministic_pronunciation_note(word, "fr")
        assert note is not None
        assert "silent final x" not in note.lower(), f"False silent x cue for {word!r}: {note!r}"
        assert len(note.split()) <= 12

    for word in ("deux", "yeux"):
        note = deterministic_pronunciation_note(word, "fr")
        assert note is not None
        assert "silent final x" in note.lower(), f"Missing silent x cue for {word!r}: {note!r}"
        assert len(note.split()) <= 12

    # 4. Verify rebuilt shipped SQLite lexicons match the fixed rules
    lex_dir = Path(__file__).resolve().parents[3] / "lexicons"
    for db_path in sorted(lex_dir.glob("*-en.db")):
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            for term, ipa, note in conn.execute("SELECT term, ipa, pronunciation_note FROM entries"):
                ipa_no_aff = ipa.replace("dʒ", "").replace("tʃ", "")
                if "ʒ" not in ipa_no_aff:
                    assert "soft /ʒ/" not in note.lower(), f"False /ʒ/ note in {db_path.name}: {term} -> {note}"
        finally:
            conn.close()

    for db_path in sorted(lex_dir.glob("*-de.db")):
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            for term, _ipa, note in conn.execute("SELECT term, ipa, pronunciation_note FROM entries"):
                low_term = term.lower()
                low_note = note.lower()
                if "sch pronounced /ʃ/" in low_note:
                    assert "sch" in low_term, f"False sch note in {db_path.name}: {term} -> {note}"
                if "z pronounced /ts/" in low_note:
                    assert "z" in low_term, f"False z note in {db_path.name}: {term} -> {note}"
                if low_term in ("generation", "generationen"):
                    assert "unstressed prefix" not in low_note, f"False prefix note in {db_path.name}: {term} -> {note}"
        finally:
            conn.close()

    for db_path in sorted(lex_dir.glob("*-fr.db")):
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            for term, ipa, note in conn.execute("SELECT term, ipa, pronunciation_note FROM entries"):
                if term.lower() in ("six", "dix"):
                    assert "silent final x" not in note.lower(), (
                        f"False silent x note in {db_path.name}: {term} ({ipa}) -> {note}"
                    )
        finally:
            conn.close()




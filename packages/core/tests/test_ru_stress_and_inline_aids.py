"""Regression tests for Russian stress backfill, inline-aid normalization, tutor guidance, and TTS."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.glossary import Glossary
from app.languages import EN_RU_PAIR, get_pair_or_default, russian_to_ipa
from app.languages.phonetics.ru import russian_stress_aid
from app.lexicon import LexiconManager
from app.library import Library
from app.net import HttpResponse
from app.services.lookup import LookupService
from app.services.vocabulary import _collect_uncovered_article_tokens, article_lexicon_entries
from app.store import Store
from app.surface_aids import apply_surface_aids, is_exact_surface, normalize_surface_term
from app.tts import client as tts_client
from app.tts.disk_cache import TTSDiskCache
from app.tutor import Tutor

ROOT = Path(__file__).resolve().parents[3]
CORPUS_DIR = ROOT / "corpus"
LEXICONS_DIR = ROOT / "lexicons"


def test_inline_aid_normalization_and_exact_surface_matching() -> None:
    # Russian U+0301 combining acute stripped declaratively when target_code='ru'
    assert normalize_surface_term("молоко́", target_code="ru") == "молоко"
    assert is_exact_surface("молоко́", "молоко", target_code="ru") is True
    assert is_exact_surface("Молоко́,", "молоко", target_code="ru") is True
    assert is_exact_surface("«пека́рня»", "пекарня", target_code="ru") is True
    assert is_exact_surface("молока́", "молоко", target_code="ru") is False

    # Arabic tashkeel stripped declaratively when target_code='ar'
    assert is_exact_surface("مَدِينَة", "مدينة", target_code="ar") is True
    assert is_exact_surface("بالمدينة", "مدينة", target_code="ar") is False

    # Languages without inline reading aids keep diacritics distinct
    assert is_exact_surface("esta", "está", target_code="es") is False
    assert is_exact_surface("esta", "está") is False
    assert is_exact_surface("Abre", "abre", target_code="es") is True


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Unstressed polysyllabic words resolved from offline stress table
        ("молоко", "молоко́"),
        ("Молоко", "Молоко́"),
        ("Москва", "Москва́"),
        # Explicit U+0301 stress preserved (including homographs)
        ("молоко́", "молоко́"),
        ("за́мок", "за́мок"),
        ("замо́к", "замо́к"),
        ("За́мок", "За́мок"),
        # Monosyllables omit U+0301
        ("дом", None),
        ("до́м", None),
        ("в", None),
        # Words containing ё omit U+0301
        ("ребёнок", None),
        ("ещё", None),
        ("ещё́", None),
        ("лёгкий", None),
        # Multi-word phrases preserve monosyllables and ё while stressing polysyllables
        ("свежий хлеб", "све́жий хлеб"),
        ("ещё молоко", "ещё молоко́"),
        # Unknown polysyllabic words fall back cleanly without guessing
        ("абвгдейканеизвестная", None),
        # Non-Cyrillic / empty inputs return None
        ("", None),
        ("   ", None),
        ("hello", None),
    ],
)
def test_russian_stress_aid_rules(raw: str, expected: str | None) -> None:
    assert russian_stress_aid(raw) == expected


def test_russian_homographs_preserve_explicit_stress_in_ipa_and_reading() -> None:
    ipa_castle = russian_to_ipa("за́мок")
    ipa_lock = russian_to_ipa("замо́к")
    assert ipa_castle is not None and ipa_lock is not None
    assert ipa_castle != ipa_lock
    assert ipa_castle.startswith("/ˈ")
    assert "ˈm" in ipa_lock

    castle_payload: dict[str, Any] = {"term": "за́мок", "gloss": "castle"}
    lock_payload: dict[str, Any] = {"term": "замо́к", "gloss": "lock"}
    apply_surface_aids(castle_payload, term="за́мок", target_code="ru", exact_surface=True)
    apply_surface_aids(lock_payload, term="замо́к", target_code="ru", exact_surface=True)
    assert castle_payload["reading"] == "за́мок"
    assert lock_payload["reading"] == "замо́к"
    assert castle_payload["ipa"] == ipa_castle
    assert lock_payload["ipa"] == ipa_lock


def test_apply_surface_aids_russian_reading_and_pronunciation_note_backfill() -> None:
    # Unstressed word gets stress reading from table and deterministic pronunciation_note
    unstressed: dict[str, Any] = {"term": "молоко", "gloss": "milk"}
    apply_surface_aids(unstressed, term="молоко", target_code="ru", exact_surface=True)
    assert unstressed["reading"] == "молоко́"
    assert unstressed["pronunciation_note"]

    # Non-exact Russian inflected hit still backfills deterministic pronunciation_note
    inflected: dict[str, Any] = {"term": "молока́", "gloss": "milk"}
    apply_surface_aids(inflected, term="молока́", target_code="ru", exact_surface=False)
    assert inflected["reading"] == "молока́"
    assert inflected["pronunciation_note"]

    # Exact-surface stressed display backfills unstressed term
    from_display: dict[str, Any] = {"term": "замок", "gloss": "castle"}
    apply_surface_aids(
        from_display,
        term="замок",
        target_code="ru",
        exact_surface=True,
        display="за́мок",
    )
    assert from_display["reading"] == "за́мок"

    # Punctuated stressed surface strips punctuation from reading
    punctuated: dict[str, Any] = {"term": "молоко́,", "gloss": "milk"}
    apply_surface_aids(punctuated, term="молоко́,", target_code="ru", exact_surface=True)
    assert punctuated["reading"] == "молоко́"


def test_en_ru_starter_lessons_retain_pronunciation_notes_and_backfill_stress_reading(
    tmp_path: Path,
) -> None:
    store = Store(tmp_path / "ru_app.db")
    lib = Library(CORPUS_DIR, tmp_path / "ru_user_lib", pair_id="en-ru")
    lexicons = LexiconManager(LEXICONS_DIR)
    try:
        articles = [entry.article for entry in lib.all(pair_id="en-ru")]
        assert len(articles) == 5

        empty_glossary = Glossary(pair=EN_RU_PAIR)
        svc = LookupService(
            store=store,
            library=lib,
            lexicons=lexicons,
            get_active_pair=lambda: EN_RU_PAIR,
            get_lookup_tutor=lambda: None,
            ensure_glossary=lambda pair=None: empty_glossary,
        )

        exact_stressed_hits = 0
        preload_stressed_hits = 0

        for article in articles:
            _tokens, folded_to_token = _collect_uncovered_article_tokens(
                article,
                target=EN_RU_PAIR.target,
                target_code="ru",
            )
            lex_map = article_lexicon_entries(lib, lexicons, "en-ru", article.slug)
            for key, bucket in lex_map.items():
                payload = bucket[0]
                surface = folded_to_token.get(key[2:]) if key.startswith("w:") else None
                if not surface:
                    continue
                assert payload.get("pronunciation_note"), (
                    f"{article.slug}: missing pronunciation_note for {surface!r}: {payload}"
                )
                if "\u0301" in surface and is_exact_surface(surface, payload["term"], target_code="ru"):
                    preload_stressed_hits += 1
                    assert payload.get("reading") == russian_stress_aid(surface), (
                        f"{article.slug}: expected stressed reading for {surface!r}, got {payload.get('reading')!r}"
                    )

            for surface in folded_to_token.values():
                lex_entry = lexicons.lookup(surface, pair=EN_RU_PAIR)
                if lex_entry is None:
                    continue
                res = svc.resolve_word(surface, surface, article.slug, pair="en-ru")
                assert res.get("source") == "lexicon"
                assert res.get("pronunciation_note"), (
                    f"{article.slug}: lookup dropped pronunciation_note for {surface!r}: {res}"
                )
                if "\u0301" in surface and is_exact_surface(surface, lex_entry.term, target_code="ru"):
                    exact_stressed_hits += 1
                    assert res.get("reading") == russian_stress_aid(surface)

        # Starter lessons have hundreds of stressed exact-lemma hits
        assert exact_stressed_hits >= 150
        assert preload_stressed_hits >= 150

        # Unstressed Russian word lookup also populates Stress reading offline
        unstressed_res = svc.resolve_word("молоко", "Я пью молоко.", None, pair="en-ru")
        assert unstressed_res.get("source") == "lexicon"
        assert unstressed_res.get("reading") == "молоко́"
        assert unstressed_res.get("pronunciation_note")
    finally:
        lexicons.close()
        store.close()


def test_tutor_gloss_word_includes_russian_stress_guidance() -> None:
    captured: dict[str, str] = {}

    class _StubClient:
        is_local = False

        def complete_json(self, prompt: str, *, system: str = "", **_kwargs: Any) -> tuple[dict[str, Any], None]:
            captured["system"] = system
            captured["prompt"] = prompt
            return {
                "lemma": "пекарня",
                "display": "пека́рня",
                "pos": "noun",
                "gloss": "bakery",
                "reading": "",
                "hanja": "",
                "ipa": "",
                "pronunciation_note": "",
                "sense": "place where bread is baked",
                "note": "",
                "example": "Пека́рня открыва́ется ра́но.",
                "example_en": "The bakery opens early.",
                "related": [],
            }, None

    en_ru = get_pair_or_default("en-ru")
    result = Tutor(_StubClient(), pair=en_ru).gloss_word(  # type: ignore[arg-type]
        word="пекарня",
        sentence="Мы зашли в пекарню.",
        article_title="Morning Bakery",
    )
    system_prompt = captured["system"]
    assert "combining acute stress mark (U+0301)" in system_prompt
    assert "пека́рня" in system_prompt
    assert "phonetic or script reading if helpful, otherwise empty string" not in system_prompt
    assert result["reading"] == "пека́рня"
    assert result["pronunciation_note"]


def test_tts_client_strips_combining_acute_before_cache_key_and_dispatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent_payloads: list[dict[str, Any]] = []

    def _fake_http_request(
        url: str,
        *,
        method: str = "POST",
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        policy: Any = None,
    ) -> HttpResponse:
        assert body is not None
        sent_payloads.append(json.loads(body.decode("utf-8")))
        return HttpResponse(
            status=200,
            headers={"content-type": "audio/mpeg"},
            body=b"ID3fakeaudio",
            url=url,
            content_type="audio/mpeg",
            charset_hint=None,
        )

    monkeypatch.setattr(tts_client.net, "http_request", _fake_http_request)
    cache = TTSDiskCache(tmp_path / "tts_cache")

    stressed = tts_client.synthesize_speech(
        base_url="http://127.0.0.1:8880",
        api_key="",
        model="tts-1",
        voice="alloy",
        text="молоко́ и пека́рня",
        lang="ru",
        cache=cache,
    )
    assert stressed.cached is False
    assert len(sent_payloads) == 1
    assert sent_payloads[0]["input"] == "молоко и пекарня"
    assert "\u0301" not in sent_payloads[0]["input"]

    bare = tts_client.synthesize_speech(
        base_url="http://127.0.0.1:8880",
        api_key="",
        model="tts-1",
        voice="alloy",
        text="молоко и пекарня",
        lang="ru",
        cache=cache,
    )
    assert bare.cached is True
    assert bare.cache_key == stressed.cache_key
    assert len(sent_payloads) == 1

    # Text consisting solely of combining acute marks is rejected as empty
    with pytest.raises(tts_client.TTSError):
        tts_client.synthesize_speech(
            base_url="http://127.0.0.1:8880",
            api_key="",
            model="tts-1",
            voice="alloy",
            text=" \u0301 ",
            lang="ru",
        )

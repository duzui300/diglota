"""Tests for unified LanguageProfile registration and concept-pivot SQLite lexicon."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tools.build_lexicons import build_pair_lexicon, build_pivot_lexicon

from app.api import create_app
from app.config import Settings
from app.fetch.lang_detect import detect_language, supported_langs
from app.languages import get_pair
from app.languages.phonetics import (
    deterministic_ipa,
    deterministic_pronunciation_note,
    has_deterministic_ipa,
)
from app.languages.registry import get_registry, register_profile
from app.languages.types import LanguageProfile
from app.lexicon import LexiconManager, PivotLexicon
from app.runtime import App
from app.tts.presets import (
    TTSError,
    default_voice_for_lang,
    is_kokoro_lang_supported,
    sample_sentence_for,
)


@contextmanager
def _temporary_profile(profile: LanguageProfile) -> Iterator[LanguageProfile]:
    """Register ``profile`` for a test block and cleanly restore registry state."""
    reg = get_registry()
    with reg._lock:
        saved_profiles = dict(reg._profiles)
        saved_aliases = dict(reg._profile_aliases)
        saved_composed = dict(reg._composed_pairs)
    try:
        register_profile(profile)
        yield profile
    finally:
        with reg._lock:
            reg._profiles = saved_profiles
            reg._profile_aliases = saved_aliases
            reg._composed_pairs = saved_composed
            reg._version += 1


def _make_polish_profile() -> LanguageProfile:
    return LanguageProfile(
        code="pl",
        name="Polish",
        native_name="Polski",
        script="latin",
        detect_strong_words=frozenset(
            {"jest", "się", "nie", "oraz", "przez", "który", "która", "będzie", "bardzo", "wszystko"}
        ),
        detect_common_words=frozenset({"w", "z", "na", "do", "i", "to", "od", "po"}),
        detect_diacritic_weights={"ł": 2.5, "ą": 2.0, "ę": 2.0, "ś": 1.5, "ć": 1.5, "ź": 1.5, "ż": 1.5},
        kokoro_default_voice="pf_dora",
        kokoro_voice_prefixes=("pf_", "pm_"),
        tts_sample_sentence="Dzień dobry, jak się masz?",
        starter_presets=(
            {
                "id": "pl-sample",
                "title": "Przykładowy tekst",
                "level": "A1",
                "summary": "Krótki tekst startowy po polsku",
                "text": "To jest krótki tekst startowy dla nowego profilu języka.",
            },
        ),
        ipa_transcriber=lambda text: f"/{(text or '').strip().lower()}/" if text else None,
        pronunciation_noter=lambda term, base_code="en": f"PL({base_code}): {term}",
    )


def test_dynamic_profile_registration_wires_detection_phonetics_tts_and_api(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Registering a new LanguageProfile activates detection, phonetics, TTS, and API presets."""
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    settings = Settings(corpus_dir=corpus, data_dir=tmp_path / "data")
    application = App(settings)
    client = TestClient(create_app(application))

    pl_text = (
        "To jest bardzo piękny dzień oraz wszystko będzie dobrze. "
        "Który człowiek nie lubi czytać książek przez całe popołudnie?"
    )
    # Before registration, Polish diacritics (ł, ą, ę) are unrecognized foreign Latin characters.
    assert "pl" not in supported_langs()
    assert detect_language(pl_text) is None
    assert not has_deterministic_ipa("pl")
    assert not is_kokoro_lang_supported("pl")
    with pytest.raises(TTSError):
        default_voice_for_lang("kokoro", "pl")

    profile = _make_polish_profile()
    with _temporary_profile(profile):
        assert "pl" in supported_langs()

        assert detect_language(pl_text) == "pl"

        # Phonetics dispatch via registered profile hooks
        assert has_deterministic_ipa("pl")
        assert deterministic_ipa("dzień", "pl") == "/dzień/"
        assert deterministic_pronunciation_note("dzień", "pl", base_code="en") == "PL(en): dzień"

        # TTS presets dispatch via registered profile metadata
        assert default_voice_for_lang("kokoro", "pl") == "pf_dora"
        assert is_kokoro_lang_supported("pl")
        assert sample_sentence_for("pl") == "Dzień dobry, jak się masz?"

        # /api/languages exposes starter_presets for the new profile
        langs_resp = client.get("/api/languages")
        assert langs_resp.status_code == 200
        langs_payload = langs_resp.json()
        assert langs_payload["starter_presets"]["pl"][0]["id"] == "pl-sample"

        # /api/status exposes starter_presets when active pair is a zero-starter pair
        set_resp = client.post("/api/settings", json={"active_pair": "pl-es"})
        assert set_resp.status_code == 200
        status_resp = client.get("/api/status")
        assert status_resp.status_code == 200
        status_payload = status_resp.json()
        assert status_payload["active_pair"] == "pl-es"
        assert status_payload["starter_presets"]["pl"][0]["id"] == "pl-sample"

    # After teardown, registry returns to built-in languages and invalidates cached detection index
    assert "pl" not in supported_langs()
    assert detect_language(pl_text) is None
    assert not has_deterministic_ipa("pl")


def test_pivot_lexicon_linear_scaling_and_cross_pair_lookup(tmp_path: Path) -> None:
    """Pivot DB stores N term tables (not N*(N-1) files) and resolves cross-language glosses."""
    small_db = tmp_path / "pivot_4.db"
    large_db = tmp_path / "pivot_8.db"

    _, counts_4 = build_pivot_lexicon(
        output_path=small_db, languages=("en", "es", "fr", "de")
    )
    _, counts_8 = build_pivot_lexicon(
        output_path=large_db,
        languages=("en", "es", "fr", "de", "it", "pt", "ru", "ja"),
    )

    assert len(counts_4) == 4 and all(c > 0 for c in counts_4.values())
    assert len(counts_8) == 8 and all(c > 0 for c in counts_8.values())

    # Verify table count scales linearly: exactly N terms_<lang> tables.
    for db_path, expected_n in ((small_db, 4), (large_db, 8)):
        conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
        try:
            term_tables = [
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'terms_%'"
                ).fetchall()
            ]
            assert len(term_tables) == expected_n
        finally:
            conn.close()

    # Doubling N from 4 to 8 (4x as many pairs: 12 -> 56) keeps DB size well below 4x.
    ratio = large_db.stat().st_size / max(small_db.stat().st_size, 1)
    assert ratio < 3.5, f"Expected sub-quadratic growth, got {ratio:.2f}x"

    # Cross-language lookups work via PivotLexicon + PivotPairView
    pivot = PivotLexicon(small_db)
    try:
        assert pivot.languages == frozenset({"en", "es", "fr", "de"})
        assert pivot.supports_pair("en", "es")
        assert pivot.supports_pair("es", "fr")
        assert pivot.supports_pair("fr", "en")
        assert not pivot.supports_pair("en", "en")
        assert not pivot.supports_pair("", "es")
        assert not pivot.supports_pair("en", "ja")

        es_fr = pivot.pair_view("es", "fr")
        fr_en = pivot.pair_view("fr", "en")
        assert es_fr.lookup("maison", pair=get_pair("es-fr")) is not None
        assert fr_en.lookup("house", pair=get_pair("fr-en")) is not None
        # pair_view.close() is a no-op that does not close the shared PivotLexicon
        es_fr.close()
        assert fr_en.lookup("house", pair=get_pair("fr-en")) is not None
    finally:
        pivot.close()


def test_lexicon_manager_override_dir_precedence_over_pivot_db(tmp_path: Path) -> None:
    """Per-pair SQLite in override_dir takes precedence over bundled pivot.db and hot-reloads."""
    bundled_dir = tmp_path / "bundled"
    override_dir = tmp_path / "override"
    bundled_dir.mkdir()
    override_dir.mkdir()

    pivot_path = bundled_dir / "pivot.db"
    build_pivot_lexicon(output_path=pivot_path, languages=("en", "es"))
    en_es = get_pair("en-es")

    mgr = LexiconManager(bundled_dir=bundled_dir, override_dir=override_dir)
    try:
        assert mgr.get("en-es") is not None
        bundled_hit = mgr.lookup("casa", pair=en_es)
        assert bundled_hit is not None

        # Build a per-pair TSV override DB using build_pair_lexicon
        tsv_path = tmp_path / "custom.tsv"
        tsv_path.write_text("casa\tcustom mansion override\tcasa\tnoun\t1\n", encoding="utf-8")
        override_db, _ = build_pair_lexicon(
            pair_id="en-es",
            output_dir=override_dir,
            input_path=tsv_path,
            fmt="tsv",
            include_seed=False,
        )

        # Override takes precedence over bundled pivot.db
        override_hit = mgr.lookup("casa", pair=en_es)
        assert override_hit is not None
        assert override_hit.gloss == "custom mansion override"

        # Updating the override DB in-place triggers mtime hot-reload (works on Windows where
        # os.replace cannot overwrite a SQLite file held open by another handle).
        prev_reader = mgr.get("en-es")
        assert prev_reader is not None
        conn = sqlite3.connect(override_db)
        try:
            conn.execute(
                "UPDATE entries SET gloss = ? WHERE term = ?",
                ("updated villa override", "casa"),
            )
            conn.commit()
        finally:
            conn.close()
        future_mtime = override_db.stat().st_mtime + 10.0
        os.utime(override_db, (future_mtime, future_mtime))

        reloaded_reader = mgr.get("en-es")
        assert reloaded_reader is not None
        assert reloaded_reader is not prev_reader
        reloaded_hit = mgr.lookup("casa", pair=en_es)
        assert reloaded_hit is not None
        assert reloaded_hit.gloss == "updated villa override"
    finally:
        mgr.close()


def test_pivot_lexicon_handles_missing_optional_tables(tmp_path: Path) -> None:
    """PivotLexicon gracefully handles a minimal pivot DB without term_concepts or pair_overrides."""
    db_path = tmp_path / "minimal_pivot.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE terms_es (
                id INTEGER PRIMARY KEY,
                term TEXT NOT NULL,
                folded TEXT NOT NULL,
                lemma TEXT NOT NULL DEFAULT '',
                lemma_folded TEXT NOT NULL DEFAULT '',
                pos TEXT NOT NULL DEFAULT '',
                reading TEXT NOT NULL DEFAULT '',
                hanja TEXT NOT NULL DEFAULT '',
                ipa TEXT NOT NULL DEFAULT '',
                en_gloss TEXT NOT NULL DEFAULT '',
                freq_rank INTEGER NOT NULL DEFAULT 100000
            );
            CREATE TABLE terms_en (
                id INTEGER PRIMARY KEY,
                term TEXT NOT NULL,
                folded TEXT NOT NULL,
                lemma TEXT NOT NULL DEFAULT '',
                lemma_folded TEXT NOT NULL DEFAULT '',
                pos TEXT NOT NULL DEFAULT '',
                reading TEXT NOT NULL DEFAULT '',
                hanja TEXT NOT NULL DEFAULT '',
                ipa TEXT NOT NULL DEFAULT '',
                en_gloss TEXT NOT NULL DEFAULT '',
                freq_rank INTEGER NOT NULL DEFAULT 100000
            );
            INSERT INTO terms_es (id, term, folded, lemma, lemma_folded, pos, en_gloss, freq_rank)
            VALUES (1, 'sol', 'sol', 'sol', 'sol', 'noun', 'sun', 10);
            """
        )
        conn.commit()
    finally:
        conn.close()

    pivot = PivotLexicon(db_path)
    try:
        assert pivot.resolve_glosses(base_code="fr", target_code="es", term_ids=[1]) == {}
        assert pivot.resolve_glosses(base_code="fr", target_code="es", term_ids=[]) == {}
        view = pivot.pair_view("en", "es")
        hit = view.lookup("sol", pair=get_pair("en-es"))
        assert hit is not None
        assert hit.gloss == "sun"
    finally:
        pivot.close()

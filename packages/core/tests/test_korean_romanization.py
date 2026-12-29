"""Unit and integration tests for Korean Revised Romanization and declarative ReadingAid hydration."""

from __future__ import annotations

import unicodedata
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.config import Settings
from app.diglot import Article, Block, Span
from app.glossary import Glossary, LayeredGlossary
from app.languages import (
    EN_KO_PAIR,
    JA_KO_PAIR,
    KO_PROFILE,
    get_pair,
    korean_has_hangul,
    korean_reading_aid,
    korean_romanize,
)
from app.lexicon import LexiconManager
from app.library import Library
from app.runtime import App
from app.services.lookup import LookupService
from app.services.vocabulary import (
    article_base_lexicon_entries,
    article_glossary_entries,
    article_lexicon_entries,
)
from app.store import Store

ROOT = Path(__file__).resolve().parents[3]
CORPUS_DIR = ROOT / "corpus"
LEXICONS_DIR = ROOT / "lexicons"


# --------------------------------------------------------------------------- #
# 1. Deterministic Revised Romanization phonological rules
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("hangul", "expected"),
    [
        # Basic syllables & word-final coda neutralization (k/t/p/n/l/m/ng)
        ("가다", "gada"),
        ("서울", "seoul"),
        ("부산", "busan"),
        ("한국", "hanguk"),
        ("도서관", "doseogwan"),
        ("경제", "gyeongje"),
        ("학교", "hakgyo"),
        ("집", "jip"),
        ("물", "mul"),
        ("책", "chaek"),
        ("꽃", "kkot"),
        ("부엌", "bueok"),
        ("밖", "bak"),
        ("앞", "ap"),
        ("낮", "nat"),
        ("옷", "ot"),
        ("있다", "itda"),
        ("없다", "eopda"),
        # Liaison (연음): single coda + silent ㅇ
        ("한국어", "hangugeo"),
        ("먹어요", "meogeoyo"),
        ("있어요", "isseoyo"),
        ("서울에", "seoure"),
        ("음악", "eumak"),
        ("집에", "jibe"),
        ("꽃이", "kkochi"),
        # Silent ㅇ coda (ng) does NOT liaise across ㅇ
        ("영어", "yeongeo"),
        ("강아지", "gangaji"),
        # Liaison (연음): double codas (겹받침) + silent ㅇ
        ("앉아", "anja"),
        ("읽어요", "ilgeoyo"),
        ("없어요", "eopseoyo"),
        ("삶이", "salmi"),
        ("넓어", "neolbeo"),
        ("값이", "gapsi"),
        # Nasalization (비음화): obstruent + ㄴ/ㅁ, ㅁ/ㅇ + ㄹ, obstruent + ㄹ
        ("감사합니다", "gamsahamnida"),
        ("입니다", "imnida"),
        ("한국말", "hangungmal"),
        ("국민", "gungmin"),
        ("작년", "jangnyeon"),
        ("있는", "inneun"),
        ("듣는", "deunneun"),
        ("종로", "jongno"),
        ("심리", "simni"),
        ("강릉", "gangneung"),
        ("독립", "dongnip"),
        ("국립", "gungnip"),
        ("협력", "hyeomnyeok"),
        # Liquidization (유음화): ㄴ+ㄹ / ㄹ+ㄴ -> ll, and ㄹ+ㄹ -> ll
        ("신라", "silla"),
        ("연락", "yeollak"),
        ("원래", "wollae"),
        ("설날", "seollal"),
        ("실내", "sillae"),
        ("빨리", "ppalli"),
        ("몰라요", "mollayo"),
        # Palatalization (구개음화): ㄷ/ㅌ/ㄾ + 이, ㄷ + 히 -> j/ch
        ("같이", "gachi"),
        ("굳이", "guji"),
        ("해돋이", "haedoji"),
        ("붙이다", "buchida"),
        ("묻히다", "muchida"),
        ("닫히다", "dachida"),
        # ㅎ-deletion and aspiration (ㅎ 탈락 / 격음화)
        ("좋아요", "joayo"),
        ("많아요", "manayo"),
        ("싫어", "sireo"),
        ("좋다", "jota"),
        ("좋고", "joko"),
        ("좋지", "jochi"),
        ("많다", "manta"),
        ("축하", "chuka"),
        ("입학", "ipak"),
        ("잡히다", "japida"),
        ("앉히다", "anchida"),
        ("놓는", "nonneun"),
        # Greetings & everyday phrases
        ("안녕하세요", "annyeonghaseyo"),
        ("안녕하세요!", "annyeonghaseyo!"),
        ("서울 (Seoul)", "seoul (Seoul)"),
    ],
)
def test_korean_romanize_revised_romanization_rules(hangul: str, expected: str) -> None:
    assert korean_romanize(hangul) == expected


def test_korean_romanize_handles_nfd_empty_and_non_hangul_inputs() -> None:
    nfd = unicodedata.normalize("NFD", "한국어")
    assert korean_has_hangul(nfd) is True
    assert korean_romanize(nfd) == "hangugeo"
    assert korean_reading_aid(nfd) == "hangugeo"

    assert korean_romanize("") == ""
    assert korean_romanize("hello 123!") == "hello 123!"
    assert korean_has_hangul("") is False
    assert korean_has_hangul(None) is False
    assert korean_has_hangul("Seoul 2026") is False
    assert korean_reading_aid("") is None
    assert korean_reading_aid(None) is None
    assert korean_reading_aid("Seoul 2026") is None


# --------------------------------------------------------------------------- #
# 2. Declarative ReadingAid metadata on KO_PROFILE & pairs
# --------------------------------------------------------------------------- #


def test_ko_profile_declares_toggleable_romanization_and_hanja_aids() -> None:
    aids = {aid.id: aid for aid in KO_PROFILE.reading_aids}
    assert "romanization" in aids
    assert "hanja" in aids

    rom = aids["romanization"]
    assert rom.label == "Romanization"
    assert rom.kind == "ruby"
    assert rom.default_mode == "off"
    assert rom.applies_to == "both"
    assert rom.modes == ("adaptive", "all", "off")
    assert rom.card_field == "reading"
    assert rom.card_label == "Romanization"
    assert rom.card_lang == "ko-Latn"
    assert rom.hydrate_script_pattern
    assert rom.aid_script_pattern
    assert rom.base_script_pattern

    rom_dict = rom.to_dict()
    assert rom_dict["id"] == "romanization"
    assert rom_dict["card_field"] == "reading"
    assert rom_dict["card_lang"] == "ko-Latn"

    # Works as target aid in en-ko and ja-ko
    en_ko_aids = EN_KO_PAIR.to_dict()["reading_aids"]
    assert [(a["id"], a["lang"], a["role"]) for a in en_ko_aids] == [
        ("romanization", "ko", "target"),
        ("hanja", "ko", "target"),
    ]
    ja_ko_aids = JA_KO_PAIR.to_dict()["reading_aids"]
    assert [(a["id"], a["lang"], a["role"]) for a in ja_ko_aids] == [
        ("furigana", "ja", "base"),
        ("romanization", "ko", "target"),
        ("hanja", "ko", "target"),
    ]

    # Works as base aid in ko-en and ko-es
    ko_en = get_pair("ko-en")
    assert any(
        a["id"] == "romanization" and a["lang"] == "ko" and a["role"] == "base"
        for a in ko_en.to_dict()["reading_aids"]
    )
    ko_es = get_pair("ko-es")
    assert any(
        a["id"] == "romanization" and a["lang"] == "ko" and a["role"] == "base"
        for a in ko_es.to_dict()["reading_aids"]
    )


# --------------------------------------------------------------------------- #
# 3. Offline lookup & article hydration (target *-ko and base ko-*)
# --------------------------------------------------------------------------- #


def test_offline_lookup_populates_korean_romanization_for_exact_and_inflected_forms(
    tmp_path: Path,
) -> None:
    store = Store(tmp_path / "app.db")
    lib = Library(CORPUS_DIR, tmp_path / "user_lib", pair_id="en-ko")
    lexicons = LexiconManager(LEXICONS_DIR)
    try:
        empty_glossary = Glossary(pair=EN_KO_PAIR)
        svc = LookupService(
            store=store,
            library=lib,
            lexicons=lexicons,
            get_active_pair=lambda: EN_KO_PAIR,
            get_lookup_tutor=lambda: None,
            ensure_glossary=lambda pair=None: empty_glossary,
        )

        # Exact lexicon headword gets deterministic Revised Romanization
        exact = svc.resolve_word("도서관", "도서관에 가요.", None, pair="en-ko")
        assert exact.get("gloss")
        assert exact.get("reading") == "doseogwan"

        # Inflected/particle-attached surface gets exact surface romanization (not lemma's)
        inflected = svc.resolve_word("도서관에", "도서관에 가요.", None, pair="en-ko")
        assert inflected.get("gloss")
        assert inflected.get("reading") == "doseogwane"
    finally:
        lexicons.close()
        store.close()


def test_en_ko_starter_lessons_preload_romanization_in_lexicon_and_glossary(
    tmp_path: Path,
) -> None:
    lib = Library(CORPUS_DIR, tmp_path / "user_lib", pair_id="en-ko")
    lexicons = LexiconManager(LEXICONS_DIR)
    try:
        articles = [entry.article for entry in lib.all(pair_id="en-ko")]
        assert len(articles) >= 5
        layered = LayeredGlossary(EN_KO_PAIR, lexicons=lexicons)
        layered.sync_corpus(articles)

        sample_article = articles[0]
        lex_hits = article_lexicon_entries(lib, lexicons, "en-ko", sample_article.slug)
        assert lex_hits
        for key, bucket in lex_hits.items():
            payload = bucket[0]
            assert payload.get("reading"), f"Missing Korean romanization for {key}: {payload}"

        g_hits = article_glossary_entries(lib, sample_article.slug, EN_KO_PAIR, layered.glossary.entries)
        assert g_hits
        for key, bucket in g_hits.items():
            payload = bucket[0]
            if korean_has_hangul(str(payload.get("term") or "")):
                assert payload.get("reading"), f"Missing glossary romanization for {key}: {payload}"
    finally:
        lexicons.close()


def test_article_glossary_endpoint_hydrates_korean_target_and_base_romanization(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    application = App(Settings(corpus_dir=CORPUS_DIR, data_dir=data_dir))
    fastapi_app = create_app(application)
    client = TestClient(fastapi_app, headers={"X-Diglota-Request": "1"})
    try:
        # Synthetic ko-es article where Korean is the base language
        ko_es_article = Article(
            slug="syn-ko-es",
            title="Synthetic ko-es",
            author=None,
            url=None,
            preview=None,
            date=None,
            day=None,
            blocks=[
                Block(
                    kind="p",
                    spans=[
                        Span(lang="ko", text="한국어 공부와 집 앞 도서관에서 책을 읽어요."),
                        Span(lang="es", text="El libro es interesante."),
                    ],
                )
            ],
            vocab=[],
            grammar=[],
            source="test",
            language_pair="ko-es",
            base_lang="ko",
            target_lang="es",
        )
        dummy_path = tmp_path / "syn-ko-es.md"
        dummy_path.write_text("# Synthetic\n", encoding="utf-8")
        application.library.add_article("syn-ko-es", ko_es_article, imported=True, path=dummy_path)

        base_hits = article_base_lexicon_entries(
            application.library, application.lexicons, "ko-es", "syn-ko-es"
        )
        assert base_hits["w:한국어"][0]["reading"] == "hangugeo"
        assert base_hits["w:집"][0]["reading"] == "jip"
        assert base_hits["w:읽어요"][0]["reading"] == "ilgeoyo"

        resp = client.get("/api/glossary/article/syn-ko-es")
        assert resp.status_code == 200
        body = resp.json()
        assert body["base_entries"]["w:한국어"][0]["reading"] == "hangugeo"
        assert body["base_entries"]["w:도서관에서"][0]["reading"] == "doseogwaneseo"

        # Active en-ko glossary endpoint enriches corpus entries with romanization
        assert client.post("/api/settings", json={"active_pair": "en-ko"}).status_code == 200
        g_resp = client.get("/api/glossary")
        assert g_resp.status_code == 200
        g_entries = g_resp.json()["entries"]
        hangul_entries = [
            bucket[0]
            for bucket in g_entries.values()
            if bucket and korean_has_hangul(str(bucket[0].get("term") or ""))
        ]
        assert hangul_entries
        assert all(item.get("reading") for item in hangul_entries)
    finally:
        client.close()
        application.jobs.stop()
        application.store.close()

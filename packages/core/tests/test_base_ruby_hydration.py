"""Tests for base-language ruby hydration payload (`base_entries`) in /api/glossary/article/{slug}."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api import create_app
from app.config import Settings
from app.diglot import Article, Block, Span
from app.lexicon import LexiconManager
from app.runtime import App
from app.services.vocabulary import article_base_lexicon_entries

CORPUS_DIR = Path(__file__).resolve().parents[3] / "corpus"

_HIRAGANA_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")
_LATIN_RE = re.compile(r"[A-Za-z\u00c0-\u024f\u1e00-\u1eff]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")


def _make_app_client(tmp_path: Path) -> tuple[App, TestClient]:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(corpus_dir=CORPUS_DIR, data_dir=data_dir)
    application = App(settings)
    fastapi_app = create_app(application)
    client = TestClient(fastapi_app, headers={"X-Diglota-Request": "1"})
    return application, client


def _close_app_client(state: App, client: TestClient) -> None:
    client.close()
    state.jobs.stop()
    state.store.close()


def _register_synthetic_article(
    state: App,
    *,
    slug: str,
    pair_id: str,
    base_lang: str,
    target_lang: str,
    spans: list[Span],
    tmp_path: Path,
) -> None:
    article = Article(
        slug=slug,
        title=f"Synthetic {pair_id}",
        author=None,
        url=None,
        preview=None,
        date=None,
        day=None,
        blocks=[Block(kind="p", spans=spans)],
        vocab=[],
        grammar=[],
        source="test",
        language_pair=pair_id,
        base_lang=base_lang,
        target_lang=target_lang,
    )
    dummy_path = tmp_path / f"{slug}.md"
    dummy_path.write_text("# Synthetic\n", encoding="utf-8")
    state.library.add_article(slug, article, imported=True, path=dummy_path)


def test_article_glossary_returns_base_entries_for_ja_zh_and_zh_ja_without_cross_language_bleed(
    tmp_path: Path,
) -> None:
    state, client = _make_app_client(tmp_path)
    try:
        _register_synthetic_article(
            state,
            slug="syn-ja-zh",
            pair_id="ja-zh",
            base_lang="ja",
            target_lang="zh",
            spans=[
                Span(lang="ja", text="世界の市場と経済と文化は大きいです。"),
                Span(lang="zh", text="世界的市场和文化很大。"),
            ],
            tmp_path=tmp_path,
        )
        _register_synthetic_article(
            state,
            slug="syn-zh-ja",
            pair_id="zh-ja",
            base_lang="zh",
            target_lang="ja",
            spans=[
                Span(lang="zh", text="世界和市场和文化都很重要。"),
                Span(lang="ja", text="世界の市場と文化は大切です。"),
            ],
            tmp_path=tmp_path,
        )

        # ja-zh: base_entries must have Japanese hiragana furigana and target entries Chinese pinyin
        ja_zh_resp = client.get("/api/glossary/article/syn-ja-zh")
        assert ja_zh_resp.status_code == 200
        ja_zh_body = ja_zh_resp.json()
        ja_base = ja_zh_body["base_entries"]
        for word in ("世界", "市場", "経済", "文化"):
            key = f"w:{word}"
            assert key in ja_base, f"Expected {key} in ja-zh base_entries"
            reading = ja_base[key][0].get("reading") or ""
            assert _HIRAGANA_RE.search(reading), f"Expected hiragana reading for {word}, got {reading!r}"
            assert not _LATIN_RE.search(reading), f"Unexpected pinyin in ja-zh base_entries for {word}: {reading!r}"
        # Shared Han character 世界 has pinyin in target entries and hiragana in base_entries
        assert _LATIN_RE.search(ja_zh_body["entries"]["w:世界"][0]["reading"])
        assert _HIRAGANA_RE.search(ja_base["w:世界"][0]["reading"])

        # zh-ja: base_entries must have Chinese pinyin and target entries Japanese hiragana
        zh_ja_resp = client.get("/api/glossary/article/syn-zh-ja")
        assert zh_ja_resp.status_code == 200
        zh_ja_body = zh_ja_resp.json()
        zh_base = zh_ja_body["base_entries"]
        for word in ("世界", "市场", "文化"):
            key = f"w:{word}"
            assert key in zh_base, f"Expected {key} in zh-ja base_entries"
            reading = zh_base[key][0].get("reading") or ""
            assert _LATIN_RE.search(reading), f"Expected pinyin reading for {word}, got {reading!r}"
            assert not _HIRAGANA_RE.search(reading), f"Unexpected hiragana in zh-ja base_entries for {word}: {reading!r}"
        assert _HIRAGANA_RE.search(zh_ja_body["entries"]["w:世界"][0]["reading"])
        assert _LATIN_RE.search(zh_base["w:世界"][0]["reading"])
    finally:
        _close_app_client(state, client)


def test_article_glossary_returns_base_entries_for_ja_en_zh_en_and_ko_en(tmp_path: Path) -> None:
    state, client = _make_app_client(tmp_path)
    try:
        _register_synthetic_article(
            state,
            slug="syn-ja-en",
            pair_id="ja-en",
            base_lang="ja",
            target_lang="en",
            spans=[
                Span(lang="ja", text="日本の市場で買い物をする。"),
                Span(lang="en", text="Shopping at the market."),
            ],
            tmp_path=tmp_path,
        )
        _register_synthetic_article(
            state,
            slug="syn-zh-en",
            pair_id="zh-en",
            base_lang="zh",
            target_lang="en",
            spans=[
                Span(lang="zh", text="世界和市场很重要。"),
                Span(lang="en", text="The market is important."),
            ],
            tmp_path=tmp_path,
        )
        _register_synthetic_article(
            state,
            slug="syn-ko-en",
            pair_id="ko-en",
            base_lang="ko",
            target_lang="en",
            spans=[
                Span(lang="ko", text="한국 경제와 도서관"),
                Span(lang="en", text="economy and library"),
            ],
            tmp_path=tmp_path,
        )

        ja_en = client.get("/api/glossary/article/syn-ja-en").json()["base_entries"]
        assert "w:日本" in ja_en and _HIRAGANA_RE.search(ja_en["w:日本"][0]["reading"])

        zh_en = client.get("/api/glossary/article/syn-zh-en").json()["base_entries"]
        assert "w:世界" in zh_en and _LATIN_RE.search(zh_en["w:世界"][0]["reading"])
        assert "w:市场" in zh_en and _LATIN_RE.search(zh_en["w:市场"][0]["reading"])

        ko_en = client.get("/api/glossary/article/syn-ko-en").json()["base_entries"]
        assert any(
            _CJK_RE.search(items[0].get("hanja") or "")
            for items in ko_en.values()
            if items
        ), f"Expected at least one Korean hanja entry in ko-en base_entries, got {ko_en!r}"
    finally:
        _close_app_client(state, client)


def test_article_glossary_skips_base_entries_for_non_ruby_base_pairs(tmp_path: Path) -> None:
    state, client = _make_app_client(tmp_path)
    try:
        es_slug = state.library.all(pair_id="en-es")[0].article.slug
        ja_slug = state.library.all(pair_id="en-ja")[0].article.slug

        # Track whether lexicons.lookup_many is called for the reverse pair on en-es
        called_pairs: list[str] = []
        orig_lookup_many = state.lexicons.lookup_many

        def spy_lookup_many(terms: Any, *, pair: Any) -> Any:
            called_pairs.append(pair.id)
            return orig_lookup_many(terms, pair=pair)

        state.lexicons.lookup_many = spy_lookup_many  # type: ignore[method-assign]

        es_resp = client.get(f"/api/glossary/article/{es_slug}")
        assert es_resp.status_code == 200
        assert es_resp.json()["base_entries"] == {}
        assert "es-en" not in called_pairs

        ja_resp = client.get(f"/api/glossary/article/{ja_slug}")
        assert ja_resp.status_code == 200
        assert ja_resp.json()["base_entries"] == {}
        assert "ja-en" not in called_pairs
    finally:
        _close_app_client(state, client)


def test_article_base_lexicon_entries_returns_empty_when_reverse_db_missing(tmp_path: Path) -> None:
    state, client = _make_app_client(tmp_path)
    try:
        _register_synthetic_article(
            state,
            slug="syn-ja-missing-db",
            pair_id="ja-en",
            base_lang="ja",
            target_lang="en",
            spans=[
                Span(lang="ja", text="日本の市場"),
                Span(lang="en", text="market"),
            ],
            tmp_path=tmp_path,
        )
        empty_dir = tmp_path / "empty-lexicons"
        empty_dir.mkdir()
        empty_lexicons = LexiconManager(bundled_dir=empty_dir)
        result = article_base_lexicon_entries(
            state.library,
            empty_lexicons,
            "ja-en",
            "syn-ja-missing-db",
        )
        assert result == {}
    finally:
        _close_app_client(state, client)

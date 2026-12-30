"""CI tests for starter corpus metadata, coverage, Article.register, and strict QA."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CORE = ROOT / "packages" / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from app import diglot  # noqa: E402
from app.config import corpus_dir  # noqa: E402
from app.languages import BUILTIN_PAIRS, EN_JA_PAIR, EN_KO_PAIR, get_pair  # noqa: E402
from app.library import Library  # noqa: E402


def _load_segment_qa():
    spec = importlib.util.spec_from_file_location("segment_qa", ROOT / "tools" / "segment_qa.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["segment_qa"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_parse_article_exposes_register_and_to_dict():
    sample = """### Article Identification & Preview

- **Article Title:** Morning Light
- **Language Pair:** en-es
- **Register:** Fiction
- **Level:** A1
- **Weave:** Mixed, as it reads best

# Morning Light

Good morning, **buenos días** (*good morning*).
"""
    art = diglot.parse_article(sample, fallback_slug="morning-light")
    assert art is not None
    assert art.register == "fiction"
    assert art.to_dict(with_blocks=False)["register"] == "fiction"

    without_reg = sample.replace("- **Register:** Fiction\n", "")
    art2 = diglot.parse_article(without_reg, fallback_slug="morning-light-no-reg")
    assert art2 is not None
    assert art2.register is None
    assert art2.to_dict(with_blocks=False)["register"] is None


def test_builtin_pairs_include_en_ja_and_en_ko():
    pair_ids = {p.id for p in BUILTIN_PAIRS}
    assert {"en-es", "en-fr", "ja-ko", "en-ja", "en-ko", "en-de", "en-zh"}.issubset(pair_ids)
    assert get_pair("en-ja") is EN_JA_PAIR
    assert get_pair("en-ko") is EN_KO_PAIR


def test_library_catalogue_non_empty_for_all_builtin_pairs(tmp_path):
    lib = Library(corpus_dir(), tmp_path)
    for pair_id in ("en-es", "en-fr", "ja-ko", "en-ja", "en-ko", "en-de", "en-zh"):
        cat = lib.catalogue([], {}, pair_id=pair_id)
        assert len(cat) >= 5, f"{pair_id} catalogue unexpectedly thin: {len(cat)}"


def test_corpus_passes_strict_segment_qa():
    qa = _load_segment_qa()
    report = qa.run_qa(corpus_dir(), strict=True)
    assert report.errors == [], "Strict corpus QA failed:\n" + "\n".join(report.errors)
    assert report.lesson_count >= 40
    assert report.suspect_rate <= qa.TOLERANCE


def test_strict_segment_qa_catches_missing_header_and_coverage(tmp_path):
    qa = _load_segment_qa()
    bad_lesson = tmp_path / "missing-register.md"
    bad_lesson.write_text(
        """### Article Identification & Preview

- **Article Title:** Incomplete Lesson
- **Language Pair:** en-es
- **Level:** A1
- **Weave:** Mixed, as it reads best

# Incomplete Lesson

Hello **hola** (*hello*) world.
""",
        encoding="utf-8",
    )
    report = qa.run_qa(tmp_path, strict=True, check_coverage=True)
    assert any("missing required front-matter key 'Register'" in e for e in report.errors)
    assert any("missing CEFR levels" in e for e in report.errors)
    assert any("missing shelves" in e for e in report.errors)
    assert any("missing registers" in e for e in report.errors)


def test_strict_segment_qa_catches_gloss_dumps_and_punctuation_hosts(tmp_path):
    qa = _load_segment_qa()
    lesson = tmp_path / "dumped-gloss.md"
    lesson.write_text(
        """### Article Identification & Preview

- **Article Title:** Gloss Dump
- **Language Pair:** en-es
- **Register:** essay
- **Level:** A1
- **Weave:** Mixed

# Gloss Dump

This is the (*dumped gloss*) sentence in English.
""",
        encoding="utf-8",
    )
    report = qa.run_qa(tmp_path, strict=True, check_coverage=False)
    assert any("literal dumped gloss" in e or "gloss count mismatch" in e for e in report.errors), report.errors

    # Also verify punctuation-only gloss host detection directly via _audit_article_glosses.
    pair = get_pair("en-es")
    fake_article = diglot.Article(
        slug="punct-host",
        title="Punct Host",
        author=None,
        url=None,
        preview=None,
        date=None,
        day=None,
        blocks=[diglot.Block(kind="p", spans=[diglot.Span(lang="es", text=", ", gloss="broken")])],
        vocab=[],
        grammar=[],
        source="punct-host",
        language_pair="en-es",
        base_lang="en",
        target_lang="es",
    )
    errs = qa._audit_article_glosses(fake_article, pair, None)
    assert any("punctuation-only gloss host" in e for e in errs), errs


def test_strict_segment_qa_audits_short_1_and_2_word_spans(tmp_path, monkeypatch):
    qa = _load_segment_qa()
    assert qa.SAME_SCRIPT_MIN_WORDS == 1

    # Construct a lesson whose parsed spans contain mislabeled 1-word and 2-word spans.
    mislabeled_article = diglot.Article(
        slug="short-span-bad",
        title="Short Span Bad",
        author=None,
        url=None,
        preview=None,
        date=None,
        day=None,
        blocks=[
            diglot.Block(
                kind="p",
                spans=[
                    diglot.Span(lang="es", text="the "),
                    diglot.Span(lang="es", text="with them "),
                    diglot.Span(lang="en", text="nosotros "),
                ],
            )
        ],
        vocab=[],
        grammar=[],
        source="short-span-bad",
        language_pair="en-es",
        base_lang="en",
        target_lang="es",
        level="A1",
        register="essay",
    )
    lesson = tmp_path / "short-span-bad.md"
    lesson.write_text(
        """### Article Identification & Preview

- **Article Title:** Short Span Bad
- **Language Pair:** en-es
- **Register:** essay
- **Level:** A1
- **Weave:** Mixed

# Short Span Bad

the with them nosotros.
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(diglot, "parse_corpus", lambda _p: [mislabeled_article])
    report = qa.run_qa(tmp_path, strict=True, check_coverage=False)
    assert report.total_spans == 3
    assert report.total_bad == 3
    assert any("suspect span rate" in e for e in report.errors), report.errors


def test_strict_segment_qa_catches_bloated_vocab_box(tmp_path):
    qa = _load_segment_qa()
    items = "\n".join(f"- **palabra{i}** (*word {i}*)" for i in range(1, 15))
    lesson = tmp_path / "bloated-box.md"
    lesson.write_text(
        f"""### Article Identification & Preview

- **Article Title:** Bloated Box
- **Language Pair:** en-es
- **Register:** essay
- **Level:** A1
- **Weave:** Mixed

# Bloated Box

Good morning, **buenos días** (*good morning*).

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

{items}
""",
        encoding="utf-8",
    )
    report = qa.run_qa(tmp_path, strict=True, check_coverage=False)
    assert any("Recycled Vocabulary Box" in e for e in report.errors), report.errors


def test_strict_segment_qa_enforces_ruby_annotations_and_catches_malformed(tmp_path):
    qa = _load_segment_qa()
    missing_ruby = tmp_path / "en-ja-no-ruby.md"
    missing_ruby.write_text(
        """### Article Identification & Preview

- **Article Title:** No Ruby Lesson
- **Language Pair:** en-ja
- **Register:** conversation
- **Level:** A1
- **Weave:** Mixed

# No Ruby Lesson

Every morning I walk to the **駅** (*station*).
""",
        encoding="utf-8",
    )
    report = qa.run_qa(tmp_path, strict=True, check_coverage=False)
    assert any("ruby annotations" in e for e in report.errors), report.errors

    malformed = tmp_path / "en-ko-bad-ruby.md"
    malformed.write_text(
        """### Article Identification & Preview

- **Article Title:** Bad Ruby Lesson
- **Language Pair:** en-ko
- **Register:** conversation
- **Level:** A1
- **Weave:** Mixed

# Bad Ruby Lesson

We walked past **{공원|公園}** (*park*) and **{시간|}** (*time*).
""",
        encoding="utf-8",
    )
    missing_ruby.unlink()
    report2 = qa.run_qa(tmp_path, strict=True, check_coverage=False)
    assert any("malformed ruby delimiter" in e for e in report2.errors), report2.errors


def test_strict_segment_qa_catches_declared_target_ratio_shelf_mismatch(tmp_path):
    qa = _load_segment_qa()
    mismatched = tmp_path / "en-de-ratio-mismatch.md"
    mismatched.write_text(
        """### Article Identification & Preview

- **Article Title:** Ratio Mismatch
- **Language Pair:** en-de
- **Register:** news
- **Level:** B1
- **Weave:** Mixed
- **Target German:** about 55% (Steady Weave)

# Ratio Mismatch

This article is written almost entirely in English so that its parsed target ratio falls far below the declared shelf, with only one **Haus** (*house*) in the entire paragraph.
""",
        encoding="utf-8",
    )
    report = qa.run_qa(tmp_path, strict=True, check_coverage=False)
    assert any("declared target ratio" in e for e in report.errors), report.errors


PRIORITIZED_COMPOSED_STARTER_PAIRS = (
    "es-en",
    "fr-en",
    "de-en",
    "ja-en",
    "ko-en",
    "zh-en",
    "ko-ja",
    "ja-zh",
    "zh-ja",
    "ko-zh",
    "zh-ko",
)


def test_library_catalogue_covers_prioritized_composed_starter_pairs(tmp_path):
    lib = Library(corpus_dir(), tmp_path)
    starter_ids = set(lib.starter_pair_ids())
    for pair_id in PRIORITIZED_COMPOSED_STARTER_PAIRS:
        assert pair_id in starter_ids, f"{pair_id} missing from Library.starter_pair_ids()"
        cat = lib.catalogue([], {}, pair_id=pair_id)
        assert len(cat) >= 3, f"{pair_id} expected at least 3 starter lessons, got {len(cat)}"
        levels = {item["level"] for item in cat}
        assert {"A1", "A2", "B1"}.issubset(levels), f"{pair_id} missing CEFR levels: {levels}"


def test_offline_lexicon_and_status_starter_pairs_for_composed_pairs(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.lexicon import LexiconManager
    from app.server import app

    lex = LexiconManager(ROOT / "lexicons")
    sample_probes = {
        "es-en": "coffee",
        "fr-en": "morning",
        "de-en": "house",
        "ja-en": "book",
        "ko-en": "water",
        "zh-en": "time",
        "ko-ja": "駅",
        "ja-zh": "咖啡",
        "zh-ja": "本",
        "ko-zh": "时间",
        "zh-ko": "커피",
    }
    for pair_id, probe in sample_probes.items():
        pair = get_pair(pair_id)
        entry = lex.lookup(probe, pair=pair)
        assert entry is not None, f"Offline lexicon lookup returned None for {pair_id} ({probe})"

    monkeypatch.setenv("DIGLOT_DATA", str(tmp_path))
    with TestClient(app) as client:
        resp = client.get("/api/status")
    assert resp.status_code == 200
    payload = resp.json()
    starter_pairs = set(payload.get("starter_pairs") or [])
    for pair_id in PRIORITIZED_COMPOSED_STARTER_PAIRS:
        assert pair_id in starter_pairs, f"{pair_id} missing from /api/status starter_pairs"


def test_strict_segment_qa_rejects_noop_and_non_hanja_hangul_rubies(tmp_path):
    qa = _load_segment_qa()
    lesson = tmp_path / "ko-en-bad-hangul-ruby.md"
    lesson.write_text(
        """### Article Identification & Preview

- **Article Title:** Bad Hangul Ruby
- **Language Pair:** ko-en
- **Register:** fiction
- **Level:** A2
- **Weave:** Mixed

# Bad Hangul Ruby

{저녁|저녁}에 {벤치|변치} 옆에서 **a cool breeze moved across the river** (*시원한 바람이 불어왔다*).
""",
        encoding="utf-8",
    )
    report = qa.run_qa(tmp_path, strict=True, check_coverage=False)
    assert any("no-op ruby annotation {저녁|저녁}" in e for e in report.errors), report.errors
    assert any("non-Hanja Hangul ruby annotation {벤치|변치}" in e for e in report.errors), report.errors


def test_strict_segment_qa_enforces_100_percent_zh_pinyin_and_proficiency(tmp_path):
    qa = _load_segment_qa()
    lesson = tmp_path / "ja-zh-incomplete-pinyin.md"
    lesson.write_text(
        """### Article Identification & Preview

- **Article Title:** Incomplete Pinyin
- **Language Pair:** ja-zh
- **Register:** essay
- **Level:** B1
- **Chinese:** about 75% (Immersion)
- **Weave:** Mixed

# Incomplete Pinyin

{今日|きょう}は **{读者|dúzhě}在{图书馆|túshūguǎn}里{读|dú}书** (*読者は図書館で本を読む*)。
""",
        encoding="utf-8",
    )
    report = qa.run_qa(tmp_path, strict=True, check_coverage=False)
    assert any("incomplete Pinyin coverage" in e for e in report.errors), report.errors
    assert any("header shelf label (Immersion)" in e for e in report.errors), report.errors
    assert any("missing or invalid CJK proficiency label" in e for e in report.errors), report.errors


def test_composed_pairs_cover_b2_and_zh_ja_core_particles():
    from app.lexicon import LexiconManager

    qa = _load_segment_qa()
    assert qa.DECLARED_RATIO_TOLERANCE == 0.10

    lex = LexiconManager(ROOT / "lexicons")
    try:
        zh_ja = get_pair("zh-ja")
        for particle in ("が", "を", "は", "で"):
            entry = lex.lookup(particle, pair=zh_ja)
            assert entry is not None and entry.gloss.strip(), (
                f"zh-ja lexicon missing gloss for core particle {particle!r}"
            )
    finally:
        lex.close()

    by_pair_levels: dict[str, set[str]] = {}
    for art in diglot.parse_corpus(corpus_dir()):
        if art.level:
            by_pair_levels.setdefault(art.language_pair, set()).add(art.level.strip().upper())
    for pair_id in PRIORITIZED_COMPOSED_STARTER_PAIRS:
        assert {"A1", "A2", "B1", "B2"}.issubset(by_pair_levels.get(pair_id, set())), (
            f"{pair_id} missing B2 curriculum coverage: {by_pair_levels.get(pair_id)}"
        )


def test_strict_segment_qa_dynamically_gates_all_starter_pairs_at_90_percent(tmp_path):
    qa = _load_segment_qa()
    assert not hasattr(qa, "COMPOSED_STARTER_PAIRS")
    assert len(qa.CORE_EN_FUNCTION_WORDS) == 25

    lesson = tmp_path / "ru-en-low-coverage.md"
    lesson.write_text(
        """### Article Identification & Preview

- **Article Title:** Low Coverage Russian English
- **Language Pair:** ru-en
- **Register:** fiction
- **Level:** A1
- **Weave:** Mixed

# Low Coverage Russian English

Утром мы увидели **zqxjkvp qwrtypl mnbvcxz fghjklp asdfghj** (*неизвестные слова*).
""",
        encoding="utf-8",
    )
    report = qa.run_qa(tmp_path, strict=True, check_coverage=True)
    assert any("ru-en: offline lexicon hit rate" in e for e in report.errors), report.errors


def test_strict_segment_qa_requires_ru_stress_marks_on_en_ru_lessons(tmp_path):
    qa = _load_segment_qa()
    lesson = tmp_path / "en-ru-unstressed.md"
    lesson.write_text(
        """### Article Identification & Preview

- **Article Title:** Unstressed Russian Lesson
- **Language Pair:** en-ru
- **Register:** conversation
- **Level:** A1
- **Weave:** Mixed

# Unstressed Russian Lesson

Every morning she buys **теплый хлеб и молоко** (*warm bread and milk*) at the corner bakery.
""",
        encoding="utf-8",
    )
    report = qa.run_qa(tmp_path, strict=True, check_coverage=False)
    assert any("missing Russian combining acute stress marks" in e for e in report.errors), report.errors


def test_expanded_c1_pairs_and_european_composed_packs_registered_in_qa():
    qa = _load_segment_qa()
    expanded_c1_pairs = ("en-it", "en-pt", "en-ru", "en-ar", "it-en", "pt-en", "ru-en", "ar-en")
    for pair_id in expanded_c1_pairs:
        reqs = qa.PAIR_COVERAGE_MINIMUMS[pair_id]
        assert reqs["levels"] == qa.FULL_CEFR_LEVELS, f"{pair_id} missing FULL_CEFR_LEVELS"
        assert reqs["shelves"] == qa.ALL_SHELVES, f"{pair_id} missing ALL_SHELVES"
        assert reqs["registers"] == qa.ALL_REGISTERS, f"{pair_id} missing ALL_REGISTERS"

    european_composed_pairs = (
        "es-fr", "fr-es", "es-pt", "pt-es", "fr-it", "it-fr",
        "es-it", "it-es", "de-fr", "fr-de", "de-it", "de-es",
    )
    for pair_id in european_composed_pairs:
        reqs = qa.PAIR_COVERAGE_MINIMUMS[pair_id]
        assert reqs["levels"] == qa.COMPOSED_CEFR_LEVELS, f"{pair_id} missing COMPOSED_CEFR_LEVELS"
        assert reqs["shelves"] == qa.ALL_SHELVES, f"{pair_id} missing ALL_SHELVES"
        assert reqs["registers"] == qa.COMPOSED_REGISTERS, f"{pair_id} missing COMPOSED_REGISTERS"


def test_strict_segment_qa_rejects_inverted_b1_b2_target_density(tmp_path):
    qa = _load_segment_qa()
    b1_dense = tmp_path / "en-es-b1-essay.md"
    b1_dense.write_text(
        """### Article Identification & Preview

- **Article Title:** Inverted High B1
- **Language Pair:** en-es
- **Register:** essay
- **Level:** B1
- **Spanish:** about 85% (Immersion)
- **Weave:** Mixed

# Inverted High B1

Today **el mercado del barrio abre temprano con frutas frescas, pan caliente, flores de temporada y vecinos que conversan tranquilamente** (*the neighborhood market opens early with fresh fruit, warm bread, seasonal flowers, and neighbors chatting calmly*).
""",
        encoding="utf-8",
    )
    b2_lighter = tmp_path / "en-es-b2-news.md"
    b2_lighter.write_text(
        """### Article Identification & Preview

- **Article Title:** Inverted Lower B2
- **Language Pair:** en-es
- **Register:** news
- **Level:** B2
- **Spanish:** about 70% (Dense)
- **Weave:** Mixed

# Inverted Lower B2

City planners noted that **los techos solares, los árboles altos y los parques urbanos reducen el calor durante el verano** (*solar roofs, tall trees, and urban parks reduce heat during the summer*) downtown.
""",
        encoding="utf-8",
    )
    report = qa.run_qa(tmp_path, strict=True, check_coverage=False)
    assert any(
        "en-es: non-monotonic parsed target_ratio (B1" in e and "> B2" in e for e in report.errors
    ), report.errors
    assert any(
        "en-es: non-monotonic declared target percentage (B1 85.0% > B2 70.0%)" in e
        for e in report.errors
    ), report.errors


def test_strict_segment_qa_accepts_monotonic_b1_b2_target_density(tmp_path):
    qa = _load_segment_qa()
    b1_news = tmp_path / "en-es-b1-news.md"
    b1_news.write_text(
        """### Article Identification & Preview

- **Article Title:** Monotonic B1 News
- **Language Pair:** en-es
- **Register:** news
- **Level:** B1
- **Spanish:** about 70% (Dense)
- **Weave:** Mixed

# Monotonic B1 News

City planners noted that **los techos solares, los árboles altos y los parques urbanos reducen el calor durante el verano** (*solar roofs, tall trees, and urban parks reduce heat during the summer*) downtown.
""",
        encoding="utf-8",
    )
    b2_essay = tmp_path / "en-es-b2-essay.md"
    b2_essay.write_text(
        """### Article Identification & Preview

- **Article Title:** Monotonic B2 Essay
- **Language Pair:** en-es
- **Register:** essay
- **Level:** B2
- **Spanish:** about 85% (Immersion)
- **Weave:** Mixed

# Monotonic B2 Essay

Today **el mercado del barrio abre temprano con frutas frescas, pan caliente, flores de temporada y vecinos que conversan tranquilamente** (*the neighborhood market opens early with fresh fruit, warm bread, seasonal flowers, and neighbors chatting calmly*).
""",
        encoding="utf-8",
    )
    report = qa.run_qa(tmp_path, strict=True, check_coverage=False)
    assert report.errors == [], report.errors









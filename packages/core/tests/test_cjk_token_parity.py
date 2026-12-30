"""Cross-runtime parity tests for precomputed CJK tokens and JS Korean splits."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[3]
CORE_DIR = ROOT / "packages" / "core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from app import diglot  # noqa: E402
from app.api import create_app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.diglot.models import Span  # noqa: E402
from app.languages import JA_PROFILE, KO_PROFILE, ZH_PROFILE, get_pair, japanese_tokenize  # noqa: E402
from app.languages.profiles.ja import _load_ja_vocab  # noqa: E402
from app.runtime import App  # noqa: E402


def _require_node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node executable not available on PATH")
    return node


def test_japanese_tokenize_preserves_long_hiragana_and_separates_particles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dictionary-guided JA tokenizer preserves 4+-char hiragana words and separates particles."""
    assert japanese_tokenize("おはようございます") == ["おはようございます"]
    assert japanese_tokenize("おいしい") == ["おいしい"]
    assert japanese_tokenize("おいしいです") == ["おいしい", "です"]
    assert japanese_tokenize("ありがとう") == ["ありがとう"]
    assert japanese_tokenize("ください") == ["ください"]
    assert japanese_tokenize("をゆっくり") == ["を", "ゆっくり"]
    assert japanese_tokenize("ができた") == ["が", "できた"]
    assert japanese_tokenize("にあった") == ["に", "あった"]
    assert japanese_tokenize("だったが") == ["だった", "が"]
    assert japanese_tokenize("電車で行く") == ["電車", "で", "行く"]
    assert japanese_tokenize("猫を食べました") == ["猫", "を", "食べました"]

    # Built-in core vocabulary works even when bundled SQLite lexicons are absent.
    empty_lex = tmp_path / "empty-lexicons"
    empty_lex.mkdir()
    monkeypatch.setenv("DIGLOT_LEXICONS", str(empty_lex))
    _load_ja_vocab.cache_clear()
    try:
        assert japanese_tokenize("おはようございます") == ["おはようございます"]
        assert japanese_tokenize("おいしい") == ["おいしい"]
        assert japanese_tokenize("をゆっくり") == ["を", "ゆっくり"]
    finally:
        monkeypatch.delenv("DIGLOT_LEXICONS", raising=False)
        _load_ja_vocab.cache_clear()


def test_api_article_emits_token_offsets_for_non_spaced_targets_only(tmp_path: Path) -> None:
    """GET /api/article/{slug} includes valid token offsets only on ja/zh target spans."""
    data_dir = tmp_path / "data"
    (data_dir / "library").mkdir(parents=True)
    settings = Settings(corpus_dir=ROOT / "corpus", data_dir=data_dir)
    application = App(settings)
    application.library.refresh()
    fastapi_app = create_app(application)
    client = TestClient(fastapi_app)
    try:
        non_spaced_slugs = [
            ("en-ja-morning-bakery-conversation", JA_PROFILE),
            ("en-zh-morning-tea-conversation", ZH_PROFILE),
        ]
        for slug, profile in non_spaced_slugs:
            resp = client.get(f"/api/article/{slug}")
            assert resp.status_code == 200, (slug, resp.text)
            payload = resp.json()
            target_lang = payload["target_lang"]
            checked_target = 0
            for block in payload["blocks"]:
                for span in block["spans"]:
                    if span["lang"] == target_lang:
                        checked_target += 1
                        tokens = span["tokens"]
                        assert isinstance(tokens, list)
                        expected = [list(m.span()) for m in profile.word_matches(span["text"])]
                        assert tokens == expected
                        # Verify valid monotonic bounds and lossless text reconstruction.
                        cursor = 0
                        rebuilt: list[str] = []
                        for start, end in tokens:
                            assert 0 <= cursor <= start < end <= len(span["text"])
                            if start > cursor:
                                rebuilt.append(span["text"][cursor:start])
                            rebuilt.append(span["text"][start:end])
                            cursor = end
                        if cursor < len(span["text"]):
                            rebuilt.append(span["text"][cursor:])
                        assert "".join(rebuilt) == span["text"]
                    else:
                        assert span["tokens"] is None
            assert checked_target > 0

        spaced_slugs = [
            "en-ko-corner-cafe-conversation",
            "ja-ko-bilingual-reading-academic",
            "es-morning-market-conversation",
        ]
        for slug in spaced_slugs:
            resp = client.get(f"/api/article/{slug}")
            assert resp.status_code == 200, (slug, resp.text)
            payload = resp.json()
            for block in payload["blocks"]:
                for span in block["spans"]:
                    assert span["tokens"] is None, (slug, span["lang"], span["tokens"])
    finally:
        client.close()
        application.jobs.stop()


def test_starter_lesson_python_js_cjk_and_korean_token_parity(tmp_path: Path) -> None:
    """100% Python-vs-JS span token parity across en-ja, en-zh, en-ko, and ja-ko starter lessons."""
    node = _require_node()
    corpus_dir = ROOT / "corpus"

    cjk_lessons: list[dict[str, Any]] = []
    ko_spans: list[dict[str, Any]] = []

    for pair_id in ("en-ja", "en-zh"):
        pair = get_pair(pair_id)
        files = sorted(corpus_dir.glob(f"*{pair_id}*.md"))
        assert len(files) >= 5
        for path in files:
            art = diglot.parse_article(path.read_text(encoding="utf-8"), fallback_slug=path.stem, pair=pair)
            art_dict = art.to_dict(with_blocks=True)
            spans_payload: list[dict[str, Any]] = []
            for block in art_dict["blocks"]:
                if block["kind"] != "p":
                    continue
                for span in block["spans"]:
                    if span["lang"] != pair.target.code:
                        continue
                    py_tokens = [m.group(0) for m in pair.target.word_matches(span["text"])]
                    spans_payload.append({
                        "span": span,
                        "pyTokens": py_tokens,
                    })
            cjk_lessons.append({
                "pairId": pair_id,
                "slug": path.stem,
                "pair": pair.to_dict(),
                "spans": spans_payload,
            })

    for pair_id in ("en-ko", "ja-ko"):
        pair = get_pair(pair_id)
        files = sorted(corpus_dir.glob(f"*{pair_id}*.md"))
        assert len(files) >= 5
        for path in files:
            art = diglot.parse_article(path.read_text(encoding="utf-8"), fallback_slug=path.stem, pair=pair)
            for block in art.blocks:
                if block.kind != "p":
                    continue
                for span in block.spans:
                    if span.lang != "ko":
                        continue
                    ko_spans.append({
                        "pairId": pair_id,
                        "slug": path.stem,
                        "pair": pair.to_dict(),
                        "text": span.text,
                        "pyHangulTokens": KO_PROFILE.tokenize(span.text),
                    })

    total_ja = sum(len(x["spans"]) for x in cjk_lessons if x["pairId"] == "en-ja")
    total_zh = sum(len(x["spans"]) for x in cjk_lessons if x["pairId"] == "en-zh")
    assert total_ja == 455
    assert total_zh == 503
    assert len(ko_spans) == 702

    extra_zh_span = Span(lang="zh", text="公共汽车和博物馆。").to_dict(token_profile=ZH_PROFILE)
    data_file = tmp_path / "parity_payload.json"
    data_file.write_text(
        json.dumps(
            {
                "cjkLessons": cjk_lessons,
                "koSpans": ko_spans,
                "extraZhSpan": extra_zh_span,
                "enZhPair": get_pair("en-zh").to_dict(),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    prose_url = (ROOT / "packages/ui/static/js/views/reader/prose-renderer.js").as_uri()
    lang_url = (ROOT / "packages/ui/static/js/lib/language.js").as_uri()
    vocab_url = (ROOT / "packages/ui/static/js/views/reader/vocab-actions.js").as_uri()

    node_script = tmp_path / "verify_parity.mjs"
    node_script.write_text(
        f"""
import fs from 'node:fs';
import {{ renderParagraph, sliceRunTokens }} from '{prose_url}';
import {{ blankOut, setLanguagePair, tokenizeWords }} from '{lang_url}';
import {{ normalizeKnownStages }} from '{vocab_url}';

const data = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));

function decodeHtml(str) {{
  return str
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'");
}}

const cjkMismatches = [];
const rubyMismatches = [];
const textLoss = [];
const zhWordsSeen = new Set();
const jaWordsSeen = new Set();

for (const lesson of data.cjkLessons) {{
  setLanguagePair(lesson.pair);
  const stages = normalizeKnownStages({{ lemmas: {{}}, stems: {{}} }});
  for (const item of lesson.spans) {{
    const span = item.span;
    const preTokens = sliceRunTokens(span, 0, span.text.length, span.text);
    const jsWordTokens = preTokens.filter((s) => s.isWord).map((s) => s.word);
    if (JSON.stringify(jsWordTokens) !== JSON.stringify(item.pyTokens)) {{
      cjkMismatches.push({{
        pairId: lesson.pairId,
        slug: lesson.slug,
        text: span.text,
        py: item.pyTokens,
        js: jsWordTokens,
      }});
    }}
    if (preTokens.map((s) => s.text).join('') !== span.text) {{
      textLoss.push({{ pairId: lesson.pairId, slug: lesson.slug, text: span.text }});
    }}

    const html = renderParagraph({{ kind: 'p', spans: [span] }}, stages, new Set(), lesson.pair);
    const renderedWords = [...html.matchAll(/data-word="([^"]+)"/g)].map((m) => decodeHtml(m[1]));
    for (const w of renderedWords) {{
      if (lesson.pairId === 'en-zh') zhWordsSeen.add(w);
      if (lesson.pairId === 'en-ja') jaWordsSeen.add(w);
    }}
    if (Array.isArray(span.annotations) && span.annotations.length > 0) {{
      const rubyCount = (html.match(/<ruby /g) || []).length;
      if (rubyCount !== span.annotations.length) {{
        rubyMismatches.push({{
          pairId: lesson.pairId,
          slug: lesson.slug,
          text: span.text,
          expected: span.annotations.length,
          actual: rubyCount,
        }});
      }}
    }}
  }}
}}

const koGlued = [];
const koHangulMismatches = [];
const cjkPunctRe = /[。、！？]/;
const hangulRe = /^[\\uac00-\\ud7af\\u1100-\\u11ff\\u3130-\\u318f]+$/;

for (const item of data.koSpans) {{
  setLanguagePair(item.pair);
  const jsTokens = tokenizeWords(item.text, 'target', item.pair);
  for (const tok of jsTokens) {{
    if (cjkPunctRe.test(tok)) {{
      koGlued.push({{ pairId: item.pairId, slug: item.slug, text: item.text, tok }});
    }}
  }}
  const jsHangul = jsTokens.filter((tok) => hangulRe.test(tok));
  if (JSON.stringify(jsHangul) !== JSON.stringify(item.pyHangulTokens)) {{
    koHangulMismatches.push({{
      pairId: item.pairId,
      slug: item.slug,
      text: item.text,
      py: item.pyHangulTokens,
      js: jsHangul,
    }});
  }}
}}

// Check lexicon Chinese compounds serialized with token_profile stay intact in prose-renderer.js
setLanguagePair(data.enZhPair);
const extraZhHtml = renderParagraph(
  {{ kind: 'p', spans: [data.extraZhSpan] }},
  normalizeKnownStages({{ lemmas: {{ 公共汽车: 'mature', 博物馆: 'mature' }}, stems: {{}} }}),
  new Set(),
  data.enZhPair,
);
const extraZhWords = [...extraZhHtml.matchAll(/data-word="([^"]+)"/g)].map((m) => decodeHtml(m[1]));

// Check blankOut on ja-ko sentences with CJK punctuation
const jaKoPair = data.koSpans.find((s) => s.pairId === 'ja-ko').pair;
setLanguagePair(jaKoPair);
const blank1 = blankOut('정착하는 경향이 확인되었다。독자가 문장의 흐름 속에서', '확인되었다');
const blank2 = blankOut('정확하게 파악했다。이는 독해가 단순한 해독이 아니라', '파악했다');

process.stdout.write(JSON.stringify({{
  cjkMismatches,
  rubyMismatches,
  textLoss,
  zhCompounds: {{
    '灰墙': zhWordsSeen.has('灰墙'),
    '茶馆': zhWordsSeen.has('茶馆'),
    '公共汽车': extraZhWords.includes('公共汽车'),
    '博物馆': extraZhWords.includes('博物馆'),
  }},
  jaLongHiragana: {{
    'おはようございます': jaWordsSeen.has('おはようございます'),
    'おいしい': jaWordsSeen.has('おいしい'),
    'ありがとう': jaWordsSeen.has('ありがとう'),
    'ください': jaWordsSeen.has('ください'),
    'ゆっくり': jaWordsSeen.has('ゆっくり'),
  }},
  koGlued,
  koHangulMismatches,
  blank1,
  blank2,
}}));
""",
        encoding="utf-8",
    )

    proc = subprocess.run(
        [node, str(node_script), str(data_file)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"Node parity check failed:\n{proc.stdout}\n{proc.stderr}"
    res = json.loads(proc.stdout)

    assert res["cjkMismatches"] == [], f"CJK token mismatches: {res['cjkMismatches'][:5]}"
    assert res["rubyMismatches"] == [], f"Ruby projection mismatches: {res['rubyMismatches'][:5]}"
    assert res["textLoss"] == [], f"Character loss in token reconstruction: {res['textLoss'][:5]}"
    assert res["zhCompounds"] == {"灰墙": True, "茶馆": True, "公共汽车": True, "博物馆": True}
    assert res["jaLongHiragana"] == {
        "おはようございます": True,
        "おいしい": True,
        "ありがとう": True,
        "ください": True,
        "ゆっくり": True,
    }
    assert res["koGlued"] == [], f"Glued Korean tokens across CJK punct: {res['koGlued'][:5]}"
    assert res["koHangulMismatches"] == [], f"Korean Hangul mismatches: {res['koHangulMismatches'][:5]}"
    assert res["blank1"] == {
        "sentence": "정착하는 경향이 _____。독자가 문장의 흐름 속에서",
        "kind": "word",
        "surface": "확인되었다",
    }
    assert res["blank2"] == {
        "sentence": "정확하게 _____。이는 독해가 단순한 해독이 아니라",
        "kind": "word",
        "surface": "파악했다",
    }


def test_span_to_dict_memoizes_non_spaced_token_offsets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Span.to_dict lazily caches non-spaced token offsets while preserving equality and isolation."""
    from dataclasses import replace

    from app.languages.types import LanguageProfile

    calls: list[tuple[LanguageProfile, str]] = []
    original_token_spans = LanguageProfile.token_spans

    def counting_token_spans(self: LanguageProfile, text: str) -> list[tuple[int, int]]:
        calls.append((self, text))
        return original_token_spans(self, text)

    monkeypatch.setattr(LanguageProfile, "token_spans", counting_token_spans)

    span = Span(lang="zh", text="公共汽车和博物馆。")
    cold_twin = Span(lang="zh", text="公共汽车和博物馆。")

    first = span.to_dict(token_profile=ZH_PROFILE)
    second = span.to_dict(token_profile=ZH_PROFILE)

    assert first == second
    assert len(calls) == 1
    assert span.tokens is None
    assert span == cold_twin
    assert repr(span) == repr(cold_twin)

    # Caller mutations to serialized tokens must not corrupt cached offsets.
    first["tokens"][0][0] = 999
    first["tokens"].append([0, 1])
    third = span.to_dict(token_profile=ZH_PROFILE)
    assert third == second
    assert len(calls) == 1

    # Calling without a profile or with a word-spaced profile must not leak cached tokens.
    assert "tokens" not in span.to_dict(token_profile=None)
    assert "tokens" not in span.to_dict(token_profile=KO_PROFILE)
    assert len(calls) == 1

    # Recompute when span.text changes.
    span.text = "茶馆里的灰墙。"
    after_text_change = span.to_dict(token_profile=ZH_PROFILE)
    assert len(calls) == 2
    assert after_text_change["tokens"] == [list(m.span()) for m in ZH_PROFILE.word_matches(span.text)]
    assert span.to_dict(token_profile=ZH_PROFILE) == after_text_change
    assert len(calls) == 2

    # Recompute when token_profile instance changes.
    alt_zh_profile = replace(ZH_PROFILE)
    assert alt_zh_profile is not ZH_PROFILE
    after_profile_change = span.to_dict(token_profile=alt_zh_profile)
    assert len(calls) == 3
    assert after_profile_change == after_text_change
    assert span.to_dict(token_profile=alt_zh_profile) == after_profile_change
    assert len(calls) == 3

    # Explicit span.tokens bypasses token_spans and cache completely.
    explicit_span = Span(lang="zh", text="茶馆", tokens=[(0, 2)])
    assert explicit_span.to_dict(token_profile=ZH_PROFILE)["tokens"] == [[0, 2]]
    assert len(calls) == 3


def test_api_article_repeated_reads_memoize_cjk_token_offsets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repeated GET /api/article/{slug} calls tokenize each non-spaced target span only once."""
    from app.languages.types import LanguageProfile

    data_dir = tmp_path / "data"
    (data_dir / "library").mkdir(parents=True)
    settings = Settings(corpus_dir=ROOT / "corpus", data_dir=data_dir)
    application = App(settings)
    application.library.refresh()
    fastapi_app = create_app(application)
    client = TestClient(fastapi_app)

    calls: list[tuple[str, str]] = []
    original_token_spans = LanguageProfile.token_spans

    def counting_token_spans(self: LanguageProfile, text: str) -> list[tuple[int, int]]:
        calls.append((self.code, text))
        return original_token_spans(self, text)

    monkeypatch.setattr(LanguageProfile, "token_spans", counting_token_spans)
    try:
        for slug in ("en-ja-morning-bakery-conversation", "en-zh-morning-tea-conversation"):
            calls.clear()
            first_resp = client.get(f"/api/article/{slug}")
            assert first_resp.status_code == 200, (slug, first_resp.text)
            first_payload = first_resp.json()
            target_lang = first_payload["target_lang"]
            target_span_count = sum(
                1
                for block in first_payload["blocks"]
                for span in block["spans"]
                if span["lang"] == target_lang
            )
            assert target_span_count > 0
            assert len(calls) == target_span_count

            second_resp = client.get(f"/api/article/{slug}")
            assert second_resp.status_code == 200, (slug, second_resp.text)
            assert second_resp.json() == first_payload
            assert len(calls) == target_span_count
    finally:
        client.close()
        application.jobs.stop()


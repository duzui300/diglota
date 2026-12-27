"""Wave 22D tests: ruby corpus verification, cloze TTL/error handling, and article IPA map."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.cache_keys import PROMPT_VERSION, cache_key
from app.config import Settings
from app.diglot import parse_article
from app.languages import deterministic_ipa, get_pair
from app.llm import LLMError
from app.runtime import App
from app.tutor import ClozeOutcome, Tutor

REPO_ROOT = Path(__file__).resolve().parents[3]
CORPUS_DIR = REPO_ROOT / "corpus"


def _make_app_client(tmp_path: Path) -> tuple[App, TestClient]:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(corpus_dir=CORPUS_DIR, data_dir=data_dir)
    application = App(settings)
    fastapi_app = create_app(application)
    client = TestClient(fastapi_app, headers={"X-Diglota-Request": "1"})
    return application, client


def _close_app_client(application: App, client: TestClient) -> None:
    client.close()
    application.jobs.stop()
    application.store.close()


class _FakeClozeClient:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls = 0

    def complete_json(self, *_args: Any, **_kwargs: Any) -> tuple[Any, Any]:
        self.calls += 1
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item, {}


# ---------------------------------------------------------------------------
# 1. Partial-word ruby projection corpus audit (7bd64316)
# ---------------------------------------------------------------------------

def test_corpus_ruby_projection_zero_fractured_words(tmp_path: Path) -> None:
    """All bundled en-ja, en-ko, ja-ko, and en-zh lessons render with 0 fractured ruby words."""
    lesson_paths = sorted(
        p for p in CORPUS_DIR.glob("*.md")
        if p.name.startswith(("en-ja-", "en-ko-", "ja-ko-", "en-zh-"))
    )
    assert len(lesson_paths) >= 18

    payload: list[dict[str, Any]] = []
    for path in lesson_paths:
        article = parse_article(path.read_text(encoding="utf-8"), fallback_slug=path.stem)
        pair = get_pair(article.language_pair)
        spans_data: list[dict[str, Any]] = []
        for block in article.blocks:
            if block.kind != "p":
                continue
            for span in block.spans:
                if span.lang == pair.target.code and span.annotations:
                    spans_data.append({
                        "text": span.text,
                        "lang": span.lang,
                        "annotations": list(span.annotations),
                    })
        article_dict = article.to_dict()
        payload.append({
            "slug": path.stem,
            "pair": pair.to_dict(),
            "focus": [str(f.get("es") or "") for f in article_dict.get("focus", []) if f.get("es")],
            "spans": spans_data,
        })

    data_file = tmp_path / "corpus_spans.json"
    data_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    node_script = tmp_path / "verify_ruby.mjs"
    prose_renderer_url = (
        REPO_ROOT / "packages/ui/static/js/views/reader/prose-renderer.js"
    ).as_uri()
    lang_tokenize_url = (
        REPO_ROOT / "packages/ui/static/js/lib/language-tokenize.js"
    ).as_uri()
    vocab_actions_url = (
        REPO_ROOT / "packages/ui/static/js/views/reader/vocab-actions.js"
    ).as_uri()

    node_script.write_text(
        f"""
import fs from 'node:fs';
import {{ renderAnnotatedText }} from '{prose_renderer_url}';
import {{ splitTargetTokens }} from '{lang_tokenize_url}';
import {{ normalizeKnownStages }} from '{vocab_actions_url}';

const lessons = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
let fractured = 0;
let splitMultiToken = 0;
let brokenFocus = 0;
let checkedSpans = 0;

for (const lesson of lessons) {{
  const lemmas = {{}};
  for (const term of lesson.focus) lemmas[term.toLowerCase()] = 'mature';
  const stages = normalizeKnownStages({{ lemmas, stems: {{}} }});

  for (const span of lesson.spans) {{
    checkedSpans += 1;
    const html = renderAnnotatedText(span.text, span.annotations, {{
      isTarget: true,
      lang: span.lang,
      knownStages: stages,
      savedSet: new Set(),
      pair: lesson.pair,
    }});

    // Check every annotation base appears intact inside a single <ruby> within a single .w span
    const rubyCount = (html.match(/<ruby /g) || []).length;
    if (rubyCount !== span.annotations.length) splitMultiToken += 1;

    // Check plain tokens that contain partial-word ruby are not fractured into multiple .w spans
    const baseTokens = splitTargetTokens(span.text, lesson.pair);
    let offset = 0;
    const renderedWords = [...html.matchAll(/<span class="([^"]+)" data-word="([^"]+)"/g)]
      .map((m) => ({{ cls: m[1], word: m[2] }}));
    for (const tok of baseTokens) {{
      const start = offset;
      const end = start + tok.text.length;
      offset = end;
      if (!tok.isWord) continue;
      const partialAnns = span.annotations.filter(
        (a) => a.start >= start && a.end <= end && (a.end - a.start) < (end - start)
      );
      if (partialAnns.length > 0) {{
        const matched = renderedWords.find((w) => w.word === tok.word);
        if (!matched) fractured += 1;
        if (lemmas[tok.word.toLowerCase()] && matched && !matched.cls.includes('stage-mature')) {{
          brokenFocus += 1;
        }}
      }}
    }}
  }}
}}

console.log(JSON.stringify({{ checkedSpans, fractured, splitMultiToken, brokenFocus }}));
""",
        encoding="utf-8",
    )

    proc = subprocess.run(
        ["node", str(node_script), str(data_file)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    report = json.loads(proc.stdout.strip())
    assert report["checkedSpans"] > 0
    assert report["fractured"] == 0, f"Found fractured ruby words: {report}"
    assert report["splitMultiToken"] == 0, f"Found split multi-token ruby: {report}"
    assert report["brokenFocus"] == 0, f"Found broken focus mastery matches: {report}"


# ---------------------------------------------------------------------------
# 2. Typed cloze caching & LLMError resilience (a49cbc05)
# ---------------------------------------------------------------------------

def test_tutor_cloze_candidates_result_distinguishes_error_from_non_match() -> None:
    sentence = "Ella vuelve al mercado cada mañana."

    err_tutor = Tutor(_FakeClozeClient([LLMError("timeout"), LLMError("timeout")]))  # type: ignore[arg-type]
    err_outcome = err_tutor.cloze_candidates_result(word="volver", sentence=sentence)
    assert err_outcome == ClozeOutcome(sentence=None, error=True)
    assert err_tutor.cloze_candidates(word="volver", sentence=sentence) is None

    miss_tutor = Tutor(_FakeClozeClient([{"surface": ""}]))  # type: ignore[arg-type]
    miss_outcome = miss_tutor.cloze_candidates_result(word="volver", sentence=sentence)
    assert miss_outcome == ClozeOutcome(sentence=None, error=False)

    hit_tutor = Tutor(_FakeClozeClient([{"surface": "vuelve"}]))  # type: ignore[arg-type]
    hit_outcome = hit_tutor.cloze_candidates_result(word="volver", sentence=sentence)
    assert hit_outcome == ClozeOutcome(
        sentence="Ella _____ al mercado cada mañana.",
        error=False,
        surface="vuelve",
    )


def test_review_cloze_skips_caching_llm_error_and_uses_ttl_for_non_matches(tmp_path: Path) -> None:
    assert PROMPT_VERSION["cloze"] >= 2

    state, client = _make_app_client(tmp_path)
    try:
        sentence = "Ella vuelve al mercado cada mañana."
        # Seed a legacy poisoned cloze:v1 entry — must be ignored by v2 cache key
        import hashlib
        digest = hashlib.sha1(sentence.encode("utf-8")).hexdigest()[:16]
        v1_key = f"cloze:v1:volver:{digest}"
        v2_key = cache_key("cloze", "volver", digest, pair=state.active_pair.id)
        assert v2_key != v1_key
        state.store.cache_put(v1_key, {"sentence": None})

        # 1. Transient LLMError -> returns sentence=None, cached=False, does NOT write cache
        fake_client = _FakeClozeClient([
            LLMError("rate limited"),
            {"surface": "vuelve"},
        ])
        state.tutor = Tutor(fake_client, pair=state.active_pair)  # type: ignore[arg-type]

        r1 = client.post("/api/review/cloze", json={"word": "volver", "sentence": sentence})
        assert r1.status_code == 200
        assert r1.json() == {"sentence": None, "surface": None, "cached": False}
        assert state.store.cache_get(v2_key) is None

        # 2. Next call retries and succeeds, then caches positive result with surface
        r2 = client.post("/api/review/cloze", json={"word": "volver", "sentence": sentence})
        assert r2.status_code == 200
        assert r2.json() == {
            "sentence": "Ella _____ al mercado cada mañana.",
            "surface": "vuelve",
            "cached": False,
        }
        assert fake_client.calls == 2

        r3 = client.post("/api/review/cloze", json={"word": "volver", "sentence": sentence})
        assert r3.status_code == 200
        assert r3.json() == {
            "sentence": "Ella _____ al mercado cada mañana.",
            "surface": "vuelve",
            "cached": True,
        }
        assert fake_client.calls == 2

        # 3. Genuine non-match caches with bounded TTL, serves cached until expired, retries after expiry
        miss_sentence = "El tren sale a las ocho."
        miss_digest = hashlib.sha1(miss_sentence.encode("utf-8")).hexdigest()[:16]
        miss_key = cache_key("cloze", "mercado", miss_digest, pair=state.active_pair.id)
        miss_client = _FakeClozeClient([
            {"surface": ""},
            {"surface": "tren"},
        ])
        state.tutor = Tutor(miss_client, pair=state.active_pair)  # type: ignore[arg-type]

        m1 = client.post("/api/review/cloze", json={"word": "mercado", "sentence": miss_sentence})
        assert m1.json() == {"sentence": None, "surface": None, "cached": False}
        assert miss_client.calls == 1

        m2 = client.post("/api/review/cloze", json={"word": "mercado", "sentence": miss_sentence})
        assert m2.json() == {"sentence": None, "surface": None, "cached": True}
        assert miss_client.calls == 1

        # Backdate created_at beyond TTL (25 hours ago) -> forces retry
        expired_iso = (datetime.now(UTC) - timedelta(hours=25)).isoformat()
        with state.store.write() as conn:
            conn.execute("UPDATE cache SET created_at = ? WHERE key = ?", (expired_iso, miss_key))

        m3 = client.post("/api/review/cloze", json={"word": "mercado", "sentence": miss_sentence})
        assert m3.json() == {"sentence": "El _____ sale a las ocho.", "surface": "tren", "cached": False}
        assert miss_client.calls == 2
    finally:
        _close_app_client(state, client)


# ---------------------------------------------------------------------------
# 3. Article IPA map in /api/glossary/article/{slug} (fa845140)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("pair_id", ["en-es", "en-fr"])
def test_article_glossary_provides_complete_ipa_coverage_for_es_and_fr(
    tmp_path: Path, pair_id: str
) -> None:
    state, client = _make_app_client(tmp_path)
    try:
        lessons = state.library.all(pair_id=pair_id)
        assert len(lessons) >= 6

        for lib_entry in lessons:
            slug = lib_entry.article.slug
            resp = client.get(f"/api/glossary/article/{slug}")
            assert resp.status_code == 200
            body = resp.json()
            entries = body["entries"]
            ipa_map = body["ipa"]

            # entries must never contain gloss-free placeholder items
            for key, items in entries.items():
                for item in items:
                    assert item.get("gloss"), f"Gloss-free placeholder in entries for {slug} {key}"

            # Check 100% coverage of all unique target tokens (including 1- and 2-char tokens)
            article = lib_entry.article
            pair = state.pair_for_slug(slug)
            global_compact = state.ensure_glossary(pair=pair).compact()
            target = pair.target
            target_code = getattr(article, "target_lang", target.code)

            short_tokens_checked = 0
            for block in article.blocks:
                for span in block.spans:
                    if span.lang != target_code:
                        continue
                    for token in target.tokenize(span.text):
                        folded = target.fold(token)
                        if not folded:
                            continue
                        if len(folded) < target.min_word_length:
                            short_tokens_checked += 1
                        key = f"w:{folded}"
                        expected_det = deterministic_ipa(token, target.code)
                        if not expected_det:
                            continue
                        has_global = any(e.get("ipa") for e in global_compact.get(key, ()))
                        has_lex = any(e.get("ipa") for e in entries.get(key, ()))
                        has_ipa_map = bool(ipa_map.get(key))
                        assert has_global or has_lex or has_ipa_map, (
                            f"Missing IPA for token {token!r} ({key}) in {slug}"
                        )
            assert short_tokens_checked > 0
    finally:
        _close_app_client(state, client)


def test_article_glossary_ipa_precedence_and_unsupported_pair(tmp_path: Path) -> None:
    state, client = _make_app_client(tmp_path)
    try:
        # Unsupported pair (en-ja) returns empty ipa map
        ja_slug = state.library.all(pair_id="en-ja")[0].article.slug
        ja_resp = client.get(f"/api/glossary/article/{ja_slug}")
        assert ja_resp.status_code == 200
        assert ja_resp.json()["ipa"] == {}

        # Saved deck entry with explicit IPA takes precedence (omitted from fallback ipa map)
        es_slug = state.library.all(pair_id="en-es")[0].article.slug
        state.store.add_word(
            term="la",
            lemma="la",
            gloss="the",
            ipa="/custom/",
            article_slug=es_slug,
            language_pair="en-es",
        )
        es_resp = client.get(f"/api/glossary/article/{es_slug}")
        assert es_resp.status_code == 200
        assert "w:la" not in es_resp.json()["ipa"]
    finally:
        _close_app_client(state, client)

"""Tests for GET /api/article/{slug} next_lesson selection and removal of redundant frontend fetches."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api import create_app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.runtime import App  # noqa: E402


def _make_lesson(title: str, pair: str | None = None) -> str:
    pair_line = f"- **Language Pair:** {pair}\n" if pair else ""
    return f"""### Article Identification & Preview

- **Article Title:** {title}
- **Author:** Tester
- **Direct URL:** https://example.com/{title.lower().replace(' ', '-')}
{pair_line}- **Preview:** Preview for {title}.

# {title}

Every reader notices that **el idioma** (*the language*) becomes clearer with practice.
"""


@pytest.fixture()
def multi_lesson_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for var in (
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "LOOKUP_LLM_BASE_URL",
        "LOOKUP_LLM_API_KEY",
        "LOOKUP_LLM_MODEL",
        "WEAVE_LLM_BASE_URL",
        "WEAVE_LLM_API_KEY",
        "WEAVE_LLM_MODEL",
        "DIGLOT_PAIR",
    ):
        monkeypatch.delenv(var, raising=False)

    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)

    (corpus_dir / "01-alpha.md").write_text(_make_lesson("Alpha Lesson"), encoding="utf-8")
    (corpus_dir / "02-beta.md").write_text(_make_lesson("Beta Lesson"), encoding="utf-8")
    (corpus_dir / "03-gamma.md").write_text(_make_lesson("Gamma Lesson"), encoding="utf-8")
    (corpus_dir / "04-french.md").write_text(_make_lesson("French Lesson", pair="en-fr"), encoding="utf-8")

    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir)
    application = App(settings)
    application.library.refresh()
    client = TestClient(create_app(application))
    try:
        yield application, client
    finally:
        client.close()
        application.jobs.stop()
        application.store.close()


def test_article_next_lesson_precedence_and_pair_isolation(multi_lesson_env):
    application, client = multi_lesson_env
    entries = application.library.all(pair_id="en-es")
    assert len(entries) == 3
    first, second, third = [e.article for e in entries]

    # Case 2: No sibling is in progress -> picks first unfinished sibling (second).
    resp = client.get(f"/api/article/{first.slug}")
    assert resp.status_code == 200
    assert resp.json()["next_lesson"] == {"slug": second.slug, "title": second.title}

    # Position <= 0.02 is NOT considered in-progress; still picks earlier unread sibling (second).
    application.store.save_progress(third.slug, position=0.02, completed=False, language_pair="en-es")
    resp = client.get(f"/api/article/{first.slug}")
    assert resp.status_code == 200
    assert resp.json()["next_lesson"] == {"slug": second.slug, "title": second.title}

    # Case 1: In-progress sibling (position > 0.02 and unfinished) takes precedence over earlier unread sibling.
    application.store.save_progress(third.slug, position=0.25, completed=False, language_pair="en-es")
    resp = client.get(f"/api/article/{first.slug}")
    assert resp.status_code == 200
    assert resp.json()["next_lesson"] == {"slug": third.slug, "title": third.title}

    # Completing the in-progress sibling falls back to the remaining unread sibling (second).
    application.store.save_progress(third.slug, position=1.0, completed=True, language_pair="en-es")
    resp = client.get(f"/api/article/{first.slug}")
    assert resp.status_code == 200
    assert resp.json()["next_lesson"] == {"slug": second.slug, "title": second.title}

    # Case 3: All other siblings in the pair are finished -> next_lesson is None (and does not leak en-fr).
    application.store.save_progress(second.slug, position=1.0, completed=True, language_pair="en-es")
    resp = client.get(f"/api/article/{first.slug}")
    assert resp.status_code == 200
    assert resp.json()["next_lesson"] is None


def test_article_endpoint_does_not_call_catalogue(multi_lesson_env, monkeypatch: pytest.MonkeyPatch):
    application, client = multi_lesson_env
    entries = application.library.all(pair_id="en-es")
    first, second = entries[0].article, entries[1].article

    def fail_catalogue(*args, **kwargs):
        raise AssertionError("GET /api/article/{slug} must not call application.library.catalogue()")

    monkeypatch.setattr(application.library, "catalogue", fail_catalogue)

    resp = client.get(f"/api/article/{first.slug}")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["slug"] == first.slug
    assert payload["next_lesson"] == {"slug": second.slug, "title": second.title}


def test_frontend_source_regression_no_languages_in_refresh_or_library_in_reader():
    state_js = (REPO_ROOT / "packages/ui/static/js/lib/state.js").read_text(encoding="utf-8")
    reader_js = (REPO_ROOT / "packages/ui/static/js/views/reader.js").read_text(encoding="utf-8")

    # refreshDuePill and switchLanguagePair in state.js must not call /api/languages or loadLanguagePair.
    refresh_match = re.search(
        r"export async function refreshDuePill\b.*?\n\}", state_js, flags=re.DOTALL
    )
    assert refresh_match is not None
    assert "/api/languages" not in refresh_match.group(0)
    assert "loadLanguagePair" not in refresh_match.group(0)

    switch_match = re.search(
        r"export async function switchLanguagePair\b.*?\n\}", state_js, flags=re.DOTALL
    )
    assert switch_match is not None
    assert "/api/languages" not in switch_match.group(0)
    assert "loadLanguagePair" not in switch_match.group(0)

    # viewReader in reader.js must not fetch /api/library and starts ensureGlossary before article fetch.
    reader_match = re.search(
        r"export async function viewReader\b.*?\n\}", reader_js, flags=re.DOTALL
    )
    assert reader_match is not None
    reader_body = reader_match.group(0)
    assert "/api/library" not in reader_body
    assert "article.next_lesson" in reader_body
    assert reader_body.index("ensureGlossary(slug)") < reader_body.index("/api/article/${encodeURIComponent(slug)}")

    # main.js boot gates initial route() on refreshDuePill() with a bounded timeout fallback,
    # reconciles the Reader cross-pair badge in place on delayed hydration, and does not call loadJobs().
    main_js = (REPO_ROOT / "packages/ui/static/js/main.js").read_text(encoding="utf-8")
    assert "loadJobs" not in main_js
    assert "STATUS_HYDRATION_TIMEOUT_MS" in main_js
    assert "const statusReady = refreshDuePill();" in main_js
    assert "syncReaderCrossPairBadge()" in main_js

    # glossary-cache.js ensureGlossary fetches global and article glossaries concurrently with Promise.all.
    glossary_cache_js = (REPO_ROOT / "packages/ui/static/js/lib/glossary-cache.js").read_text(encoding="utf-8")
    assert "Promise.all" in glossary_cache_js

    # jobs.js connectJobStream has an SSE snapshot timeout fallback.
    jobs_js = (REPO_ROOT / "packages/ui/static/js/components/jobs.js").read_text(encoding="utf-8")
    assert "SNAPSHOT_TIMEOUT_MS" in jobs_js


def test_refresh_due_pill_and_switch_pair_runtime_fetch_counts():
    node = shutil.which("node")
    if not node:
        pytest.skip("node executable not available on PATH")

    script = f"""
import assert from 'node:assert/strict';
import {{ pathToFileURL }} from 'node:url';

const calls = [];
const pill = {{ hidden: true, textContent: '', title: '' }};
const switcher = {{ dataset: {{}}, innerHTML: '', value: '' }};

globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.document = {{
  title: '',
  documentElement: {{ dataset: {{}}, style: {{ setProperty: () => {{}} }} }},
  body: {{ classList: {{ toggle: () => {{}} }} }},
  querySelector: (sel) => (sel === '#due-pill' ? pill : null),
  querySelectorAll: () => [],
  getElementById: (id) => (id === 'pair-switcher' ? switcher : null),
}};
const dispatched = [];
globalThis.window = {{
  dispatchEvent: (ev) => dispatched.push(ev.type),
}};
globalThis.CustomEvent = class CustomEvent {{
  constructor(type, init = {{}}) {{ this.type = type; this.detail = init.detail; }}
}};

const frPair = {{
  id: 'en-fr',
  label: 'English -> French',
  base: {{ code: 'en', name: 'English', native_name: 'English', script: 'latin', word_spaced: true, cased: true, tts_locales: ['en-US'], tts_rate: 1.0, stopwords: [] }},
  target: {{ code: 'fr', name: 'French', native_name: 'Français', script: 'latin', word_spaced: true, cased: true, tts_locales: ['fr-FR'], tts_rate: 0.92, stopwords: [] }},
}};
const esPair = {{
  id: 'en-es',
  label: 'English -> Spanish',
  base: frPair.base,
  target: {{ code: 'es', name: 'Spanish', native_name: 'Español', script: 'latin', word_spaced: true, cased: true, tts_locales: ['es-ES'], tts_rate: 0.92, stopwords: [] }},
}};

let activePair = esPair;

globalThis.fetch = async (url, opts = {{}}) => {{
  const method = (opts.method || 'GET').toUpperCase();
  calls.push(`${{method}} ${{url}}`);
  if (url === '/api/settings' && method === 'POST') {{
    const body = JSON.parse(opts.body);
    if (body.active_pair === 'en-fr') activePair = frPair;
    return {{ ok: true, status: 200, text: async () => JSON.stringify({{ active_pair: activePair.id }}) }};
  }}
  if (url === '/api/status') {{
    return {{
      ok: true,
      status: 200,
      text: async () => JSON.stringify({{
        due: 4,
        active_pair: activePair.id,
        language: activePair,
        languages: [esPair, frPair],
      }}),
    }};
  }}
  throw new Error(`Unexpected fetch: ${{method}} ${{url}}`);
}};

const stateMod = await import(pathToFileURL({json.dumps(str(REPO_ROOT / "packages/ui/static/js/lib/state.js"))}).href);
const langMod = await import(pathToFileURL({json.dumps(str(REPO_ROOT / "packages/ui/static/js/lib/language.js"))}).href);
await import(pathToFileURL({json.dumps(str(REPO_ROOT / "packages/ui/static/js/components/shell.js"))}).href);

// 1. refreshDuePill() must call only GET /api/status and never GET /api/languages.
await stateMod.refreshDuePill();
assert.deepEqual(calls, ['GET /api/status']);
assert.equal(pill.hidden, false);
assert.equal(pill.textContent, 4);
assert.equal(pill.title, '4 due for review');
assert.equal(langMod.getLanguagePair().id, 'en-es');
assert.equal(langMod.getAvailablePairs().length, 2);

// 2. switchLanguagePair() must call POST /api/settings then GET /api/status and never GET /api/languages.
calls.length = 0;
await stateMod.switchLanguagePair('en-fr');
assert.deepEqual(calls, ['POST /api/settings', 'GET /api/status']);
assert.equal(langMod.getLanguagePair().id, 'en-fr');
assert.equal(switcher.value, 'en-fr');
assert.deepEqual(dispatched, ['diglota:pair-changed']);
console.log('node state fetch regression passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    assert "node state fetch regression passed" in proc.stdout

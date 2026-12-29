"""Unit and DOM tests for centralized BCP 47 HTML lang helpers across Latin and CJK pairs."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _require_node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node executable not available on PATH")
    return node


def test_html_lang_helpers_and_weave_examples_across_latin_and_cjk_pairs() -> None:
    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const elements = new Map();
const makeEl = (id = '') => {
  const attrs = new Map();
  const el = {
    id,
    textContent: '',
    title: '',
    innerHTML: '',
    value: '',
    dataset: {},
    setAttribute(name, value) { attrs.set(name, String(value)); },
    getAttribute(name) { return attrs.has(name) ? attrs.get(name) : null; },
    removeAttribute(name) { attrs.delete(name); },
  };
  if (id) elements.set(id, el);
  return el;
};

makeEl('btn-mode-fade');
makeEl('btn-mode-target');
makeEl('player-target-only');
makeEl('pair-switcher');

globalThis.document = {
  title: '',
  documentElement: { lang: 'en' },
  getElementById: (id) => elements.get(id) || null,
};

const {
  baseCode,
  baseLangAttr,
  baseTextAttrs,
  dictionaryForm,
  setLanguagePair,
  setTargetLang,
  targetCode,
  targetLangAttr,
  targetTextAttrs,
} = await importLocal('packages/ui/static/js/lib/language.js');

const {
  syncLanguageLabels,
} = await importLocal('packages/ui/static/js/components/shell.js');

const {
  renderWeaveControlsHtml,
  weaveExampleHtml,
} = await importLocal('packages/ui/static/js/lib/weave-controls.js');

const PAIRS = [
  {
    id: 'en-es',
    label: 'English → Spanish',
    base: { code: 'en', name: 'English', script: 'latin' },
    target: { code: 'es', name: 'Spanish', script: 'latin' },
    card: { term: 'hablando', lemma: 'hablar', pos: 'verb' },
    labelText: 'infinitive',
    example: 'I saw **la casa** (*the house*) today.',
    expectedTarget: 'la casa',
    expectedGloss: 'the house',
  },
  {
    id: 'en-fr',
    label: 'English → French',
    base: { code: 'en', name: 'English', script: 'latin' },
    target: { code: 'fr', name: 'French', script: 'latin' },
    card: { term: 'parlons', lemma: 'parler', pos: 'verb' },
    labelText: 'infinitive',
    example: 'We walked to **la gare** (*the station*).',
    expectedTarget: 'la gare',
    expectedGloss: 'the station',
  },
  {
    id: 'en-ja',
    label: 'English → Japanese',
    base: { code: 'en', name: 'English', script: 'latin' },
    target: { code: 'ja', name: 'Japanese', script: 'kana', word_spaced: false },
    card: { term: '食べました', lemma: '食べる', pos: 'verb' },
    labelText: 'infinitive',
    example: 'She drank **お茶** (*tea*) slowly.',
    expectedTarget: 'お茶',
    expectedGloss: 'tea',
  },
  {
    id: 'en-ko',
    label: 'English → Korean',
    base: { code: 'en', name: 'English', script: 'latin' },
    target: { code: 'ko', name: 'Korean', script: 'hangul' },
    card: { term: '먹었어요', lemma: '먹다', pos: 'noun' },
    labelText: 'dictionary form',
    example: 'He read **책** (*book*) at home.',
    expectedTarget: '책',
    expectedGloss: 'book',
  },
  {
    id: 'ja-ko',
    label: 'Japanese → Korean',
    base: { code: 'ja', name: 'Japanese', script: 'kana', word_spaced: false },
    target: { code: 'ko', name: 'Korean', script: 'hangul' },
    card: { term: '갔어요', lemma: '가다', pos: 'verb' },
    labelText: 'infinitive',
    example: '駅で **친구** (*友達*) に会った。',
    expectedTarget: '친구',
    expectedGloss: '友達',
  },
];

for (const pair of PAIRS) {
  setLanguagePair(pair);
  syncLanguageLabels();

  assert.equal(document.documentElement.lang, 'en');
  assert.equal(baseCode(), pair.base.code);
  assert.equal(targetCode(), pair.target.code);
  assert.equal(targetLangAttr(), `lang="${pair.target.code}"`);
  assert.equal(baseLangAttr(), `lang="${pair.base.code}"`);
  assert.equal(targetTextAttrs(), `lang="${pair.target.code}" dir="ltr"`);
  assert.equal(baseTextAttrs(), `lang="${pair.base.code}" dir="ltr"`);

  const targetEl = makeEl();
  assert.equal(setTargetLang(targetEl), targetEl);
  assert.equal(targetEl.getAttribute('lang'), pair.target.code);
  assert.equal(targetEl.getAttribute('dir'), 'ltr');
  assert.equal(setTargetLang(null), null);

  const formHtml = dictionaryForm(pair.card);
  assert.equal(
    formHtml,
    `<div class="form-of">${pair.labelText} <b lang="${pair.target.code}" dir="ltr">${pair.card.lemma}</b></div>`,
  );

  const exampleHtml = weaveExampleHtml(pair.example, targetCode());
  assert.ok(
    exampleHtml.includes(`<strong lang="${pair.target.code}">${pair.expectedTarget}</strong>`),
    `expected target strong with lang in ${exampleHtml}`,
  );
  assert.ok(
    exampleHtml.includes(`(<em>${pair.expectedGloss}</em>)`),
    `expected gloss outside lang scope in ${exampleHtml}`,
  );
  assert.ok(
    !exampleHtml.includes(`<em lang=`),
    `gloss <em> must not carry target lang in ${exampleHtml}`,
  );

  const controlsHtml = renderWeaveControlsHtml(
    {
      default_level: 'B1',
      levels: [{ code: 'B1', name: 'Intermediate', grammar: 'Core', suggested_ratio: 0.4 }],
      amounts: [{ label: 'Balanced', ratio: 0.4, note: 'Default' }],
      weaves: [
        { code: 'chunk', name: 'Mixed', blurb: 'Phrases', example: pair.example },
        { code: 'sentence', name: 'Whole', blurb: 'Sentences', example: `**${pair.expectedTarget}**` },
      ],
    },
    { level: 'B1', ratio: 0.4, weave: 'chunk' },
    { targetLabel: pair.target.name, targetLang: targetCode() },
  );
  assert.ok(
    controlsHtml.includes(`<strong lang="${pair.target.code}">${pair.expectedTarget}</strong>`),
    `expected renderWeaveControlsHtml to tag example for ${pair.id}`,
  );
}

// Verify HTML escaping of language codes in helpers and weaveExampleHtml.
setLanguagePair({
  id: 'custom',
  base: { code: 'en"x', name: 'Base' },
  target: { code: 'es"><script>', name: 'Target' },
});
assert.equal(targetLangAttr(), 'lang="es&quot;&gt;&lt;script&gt;"');
assert.equal(baseLangAttr(), 'lang="en&quot;x"');
assert.equal(
  weaveExampleHtml('**hola** (*hello*)', 'es"><img src=x>'),
  '<bdi><strong lang="es&quot;&gt;&lt;img src=x&gt;">hola</strong></bdi> (<em>hello</em>)',
);

// Verify default weaveExampleHtml behavior when targetLang is omitted.
assert.equal(
  weaveExampleHtml('**hola** (*hello*)'),
  '<bdi><strong>hola</strong></bdi> (<em>hello</em>)',
);

console.log('html lang a11y unit checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"node script failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "html lang a11y unit checks passed" in proc.stdout


def test_prose_direction_bdi_isolation_and_reader_audio_labels() -> None:
    node = _require_node()
    index_html = (ROOT / "packages" / "ui" / "static" / "index.html").read_text(encoding="utf-8")
    reader_js = (ROOT / "packages" / "ui" / "static" / "js" / "views" / "reader.js").read_text(encoding="utf-8")
    prose_renderer_js = (
        ROOT / "packages" / "ui" / "static" / "js" / "views" / "reader" / "prose-renderer.js"
    ).read_text(encoding="utf-8")
    speech_js = (ROOT / "packages" / "ui" / "static" / "js" / "lib" / "speech.js").read_text(encoding="utf-8")
    speech_presenter_js = (
        ROOT / "packages" / "ui" / "static" / "js" / "lib" / "speech-presenter.js"
    ).read_text(encoding="utf-8")
    read_player_js = (ROOT / "packages" / "ui" / "static" / "js" / "components" / "read-player.js").read_text(
        encoding="utf-8"
    )

    # Static accessible names in index.html match visible text and label icon-like buttons.
    assert 'id="font-down" title="Smaller text" aria-label="Decrease text size"><svg ' in index_html
    assert 'id="font-up" title="Larger text" aria-label="Increase text size"><svg ' in index_html
    assert 'id="btn-read-aloud" aria-pressed="false" aria-controls="read-player"' in index_html
    assert 'id="player-pos"></span>' in index_html
    assert 'id="player-prev" title="Previous sentence" aria-label="Previous sentence"><span aria-hidden="true">‹</span> Previous' in index_html
    assert 'id="player-stop" title="Stop reading aloud (Esc)" aria-label="Close read aloud">Close' in index_html
    assert 'id="player-rate" title="Playback speed (- / +)" aria-label="Playback speed 1.0×">1.0×' in index_html

    # Dynamic player aria-label sync defined canonically in speech-presenter.js and re-exported by read-player.js and speech.js.
    assert "'Play read aloud (R)'" in speech_presenter_js
    assert "'Pause read aloud (R)'" in speech_presenter_js
    assert "'Cancel loading read aloud'" in speech_presenter_js
    assert "`Playback speed ${label}`" in speech_presenter_js
    assert "PLAYER_TOGGLE_ARIA_LABELS" in read_player_js
    assert "formatPlaybackSpeedAriaLabel" in read_player_js
    assert "PLAYER_TOGGLE_ARIA_LABELS" in speech_js
    assert "formatPlaybackSpeedAriaLabel" in speech_js

    # <bdi> isolation in prose-renderer.js and reading-mode-scoped #prose dir in reader.js.
    assert '<bdi class="${classes}" ${targetTextAttrs(p)}>${body}</bdi>' in prose_renderer_js
    assert '<bdi class="en" ${baseTextAttrs(p)}>${body}</bdi>' in prose_renderer_js
    assert 'id="prose" dir="${proseDirection(prefs.readingMode, articlePair)}"' in reader_js
    assert "diglota:reading-mode-changed" in reader_js

    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const {
  proseDirection,
  setLanguagePair,
  targetDirAttr,
} = await importLocal('packages/ui/static/js/lib/language.js');

// LTR base + LTR target -> always ltr
setLanguagePair({
  id: 'en-es',
  base: { code: 'en', name: 'English', direction: 'ltr' },
  target: { code: 'es', name: 'Spanish', direction: 'ltr' },
});
assert.equal(proseDirection('bilingual'), 'ltr');
assert.equal(proseDirection('fade'), 'ltr');
assert.equal(proseDirection('target'), 'ltr');
assert.equal(targetDirAttr(), '');

// LTR base + RTL target -> ltr in Diglot/Fade, rtl only in Target-only
setLanguagePair({
  id: 'en-ar',
  base: { code: 'en', name: 'English', direction: 'ltr' },
  target: { code: 'ar', name: 'Arabic', direction: 'rtl' },
});
assert.equal(proseDirection('bilingual'), 'ltr');
assert.equal(proseDirection('fade'), 'ltr');
assert.equal(proseDirection('target'), 'rtl');
assert.equal(targetDirAttr(), ' dir="rtl"');

// RTL base + LTR target -> rtl in Diglot/Fade, ltr in Target-only
setLanguagePair({
  id: 'ar-en',
  base: { code: 'ar', name: 'Arabic', direction: 'rtl' },
  target: { code: 'en', name: 'English', direction: 'ltr' },
});
assert.equal(proseDirection('bilingual'), 'rtl');
assert.equal(proseDirection('fade'), 'rtl');
assert.equal(proseDirection('target'), 'ltr');
assert.equal(targetDirAttr(), '');

console.log('proseDirection unit checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"node script failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "proseDirection unit checks passed" in proc.stdout


def test_clip_excerpt_lang_and_dir_auto_in_extension_popup() -> None:
    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const { createPopupCaptureController } = await importLocal('packages/extension/lib/popup-capture.js');

function makeNode(id) {
  const attrs = new Map();
  return {
    id,
    hidden: false,
    value: '',
    textContent: '',
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    removeAttribute(k) { attrs.delete(k); },
  };
}

const excerptBox = makeNode('excerpt-box');
const editBox = makeNode('edit-box');
const excerptEl = makeNode('clip-excerpt');
const clipTitle = makeNode('clip-title');
const clipText = makeNode('clip-text');
const clipMeta = makeNode('clip-meta');
const els = {
  '#excerpt-box': excerptBox,
  '#edit-box': editBox,
  '#clip-excerpt': excerptEl,
  '#clip-title': clipTitle,
  '#clip-text': clipText,
  '#clip-meta': clipMeta,
};

const doc = {
  querySelector: (sel) => els[sel] || null,
  querySelectorAll: () => [],
};

const state = {
  api: async () => ({}),
  mode: 'page',
  status: null,
  capture: { title: 'Demo', url: 'https://example.com' },
  inspect: null,
};

const ctrl = createPopupCaptureController({
  state,
  doc,
  chromeApi: null,
  announceOnce: () => {},
  moveFocusIfLost: () => {},
  onStateChange: () => {},
});

// 1. Detected language sets primaryLangSubtag and dir="auto"
ctrl.renderInspectMeta({
  ok: true,
  title: 'Un article',
  words: 120,
  paragraphs: 3,
  excerpt: 'Bonjour le monde',
  lang: 'fr-FR',
});
assert.equal(excerptEl.getAttribute('lang'), 'fr');
assert.equal(excerptEl.getAttribute('dir'), 'auto');

// 2. Clearing/unknown lang removes lang attribute and preserves dir="auto"
ctrl.renderInspectMeta({
  ok: true,
  title: 'Unknown',
  words: 50,
  paragraphs: 1,
  excerpt: 'Hello world',
  lang: '',
});
assert.equal(excerptEl.getAttribute('lang'), null);
assert.equal(excerptEl.getAttribute('dir'), 'auto');

// 3. Switching to edit mode removes lang and dir attributes from #clip-excerpt
excerptEl.setAttribute('lang', 'ar');
ctrl.setMode('edit');
assert.equal(excerptEl.getAttribute('lang'), null);
assert.equal(excerptEl.getAttribute('dir'), null);

console.log('clip-excerpt lang/dir checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"node script failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "clip-excerpt lang/dir checks passed" in proc.stdout



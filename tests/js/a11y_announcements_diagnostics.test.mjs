import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  clearRecentErrors,
  logError,
  logWarn,
  renderDiagnosticsListHtml,
} from '../../packages/ui/static/js/lib/diag.js';
import {
  renderDiagnosticsListHtml as renderExtDiagnosticsListHtml,
} from '../../packages/extension/vendor/diag.js';
import { announce, resetAnnouncer, setStatusBanner } from '../../packages/ui/static/js/lib/dom.js';
import {
  announce as extAnnounce,
  resetAnnouncer as resetExtAnnouncer,
} from '../../packages/extension/vendor/dom.js';
import {
  bindWeaveControls,
  renderWeaveControlsHtml,
  resolveSelectedLevel,
} from '../../packages/ui/static/js/lib/weave-controls.js';
import {
  bindWeaveControls as extBindWeaveControls,
  renderWeaveControlsHtml as extRenderWeaveControlsHtml,
  resolveSelectedLevel as extResolveSelectedLevel,
} from '../../packages/extension/vendor/weave-controls.js';
import {
  importChoice,
  importControlsHtml,
  reconcileImportLevel,
} from '../../packages/ui/static/js/components/import-controls.js';
import { openSettings } from '../../packages/ui/static/js/modals/settings-modal.js';
import { renderPreflightResult } from '../../packages/ui/static/js/modals/import-preflight.js';
import { createFileImportController } from '../../packages/ui/static/js/modals/import-file.js';
import { openImport } from '../../packages/ui/static/js/modals/import-modal.js';
import { createPopupCaptureController } from '../../packages/extension/lib/popup-capture.js';
import { createPopupPairController } from '../../packages/extension/lib/popup-pair.js';
import { createPopupSubmitController } from '../../packages/extension/lib/popup-submit.js';
import { createPopupStore, POPUP_EVENTS } from '../../packages/extension/lib/popup-store.js';
import { createPopupFeedback } from '../../packages/extension/lib/popup-feedback.js';
import { createPopupJobsController } from '../../packages/extension/lib/popup-jobs.js';
import { ACTIONS } from '../../packages/extension/lib/contracts.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import { DEFAULT_PAIR } from '../../packages/ui/static/js/lib/default-pair.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

function createMockElement(tag = 'div', id = '') {
  const attrs = new Map();
  const listeners = new Map();
  const classes = new Set();
  const children = [];
  return {
    tagName: tag.toUpperCase(),
    id,
    value: '',
    hidden: false,
    disabled: false,
    textContent: '',
    innerHTML: '',
    className: '',
    dataset: {},
    children,
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type);
      if (!list) return;
      listeners.set(type, list.filter((f) => f !== fn));
    },
    async dispatch(type, event = {}) {
      for (const fn of [...(listeners.get(type) || [])]) {
        await fn({ target: this, ...event });
      }
    },
    async click() {
      await this.dispatch('click', {});
    },
    append(...nodes) { children.push(...nodes); },
    appendChild(node) { children.push(node); return node; },
    remove() {},
    focus() {},
    contains(other) { return other === this; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    classList: {
      add(c) { classes.add(c); },
      remove(c) { classes.delete(c); },
      toggle(c, force) {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (force) {
          classes.add(c);
        } else {
          classes.delete(c);
        }
      },
      contains(c) { return classes.has(c); },
    },
  };
}

function createTrackingLiveRegion(id) {
  const el = createMockElement('div', id);
  const writes = [];
  let text = '';
  Object.defineProperty(el, 'textContent', {
    get() { return text; },
    set(val) {
      text = String(val ?? '');
      if (text) writes.push(text);
    },
  });
  el.writes = writes;
  return el;
}

const waitForAnnounce = () => new Promise((resolve) => setTimeout(resolve, 40));

describe('Centralized status announcements & shared accessible Diagnostics', () => {
  const origDocument = globalThis.document;
  const origWindow = globalThis.window;
  const origFetch = globalThis.fetch;
  const origNavigator = globalThis.navigator;

  beforeEach(() => {
    clearRecentErrors();
    hydrateLanguage({ active: DEFAULT_PAIR.id, pairs: [DEFAULT_PAIR] });
  });

  afterEach(() => {
    resetAnnouncer();
    resetExtAnnouncer();
    if (origDocument === undefined) delete globalThis.document;
    else globalThis.document = origDocument;
    if (origWindow === undefined) delete globalThis.window;
    else globalThis.window = origWindow;
    globalThis.fetch = origFetch;
    if (origNavigator === undefined) {
      Object.defineProperty(globalThis, 'navigator', { value: undefined, configurable: true });
    } else {
      Object.defineProperty(globalThis, 'navigator', { value: origNavigator, configurable: true });
    }
    clearRecentErrors();
  });

  it('renders shared Diagnostics list with focusable region landmark when non-empty and omits tabindex when empty', () => {
    for (const render of [renderDiagnosticsListHtml, renderExtDiagnosticsListHtml]) {
      const emptyHtml = render([]);
      assert.match(emptyHtml, /No recent errors recorded\./);
      assert.doesNotMatch(emptyHtml, /tabindex=/);
      assert.doesNotMatch(emptyHtml, /role="region"/);

      const nonEmptyHtml = render([
        {
          ts: Date.UTC(2026, 0, 1, 12, 34, 56),
          level: 'error',
          scope: 'reader',
          message: 'LongErrorTokenWithoutSpaces_1234567890 <script>',
          error: { message: 'Upstream 502', requestId: 'req-99' },
        },
      ]);
      assert.match(
        nonEmptyHtml,
        /<div class="diag-region" tabindex="0" role="region" aria-label="Recent diagnostics"><ul class="diag-items">/,
      );
      assert.match(nonEmptyHtml, /<\/ul><\/div>$/);
      assert.doesNotMatch(nonEmptyHtml, /<ul[^>]*role=/);
      assert.doesNotMatch(nonEmptyHtml, /<ul[^>]*tabindex=/);
      assert.doesNotMatch(nonEmptyHtml, /<ul[^>]*aria-label=/);
      assert.match(nonEmptyHtml, /class="diag-item"/);
      assert.match(nonEmptyHtml, /class="diag-badge err"/);
      assert.match(nonEmptyHtml, /req:req-99/);
      assert.match(nonEmptyHtml, /&lt;script&gt;/);
    }
  });

  it('defines shared Diagnostics wrapping and :focus-visible styles and removes aria-live from Diagnostics containers', () => {
    const componentsCss = fs.readFileSync(path.join(ROOT, 'packages/ui/static/components.css'), 'utf8');
    const vendorComponentsCss = fs.readFileSync(path.join(ROOT, 'packages/extension/vendor/components.css'), 'utf8');
    assert.equal(componentsCss, vendorComponentsCss);
    assert.match(componentsCss, /\.diag-region\s*\{[^}]*max-height:\s*220px;[^}]*overflow:\s*auto;[^}]*overflow-wrap:\s*anywhere;/s);
    assert.match(componentsCss, /\.diag-region:focus-visible\s*\{[^}]*outline:\s*2px solid var\(--focus-line\);/s);
    assert.match(componentsCss, /\.diag-items\s*\{[^}]*list-style:\s*none;[^}]*display:\s*grid;/s);
    assert.doesNotMatch(componentsCss, /\.diag-items:focus-visible/);

    const optionsHtml = fs.readFileSync(path.join(ROOT, 'packages/extension/options.html'), 'utf8');
    assert.match(optionsHtml, /<link rel="stylesheet" href="vendor\/components\.css">/);
    const diagListLine = optionsHtml.split('\n').find((ln) => ln.includes('id="diag-list"')) || '';
    assert.ok(diagListLine, 'options.html should contain #diag-list');
    assert.doesNotMatch(diagListLine, /aria-live=/);

    const popupHtml = fs.readFileSync(path.join(ROOT, 'packages/extension/popup.html'), 'utf8');
    const clipWarningsLine = popupHtml.split('\n').find((ln) => ln.includes('id="clip-warnings"')) || '';
    assert.ok(clipWarningsLine, 'popup.html should contain #clip-warnings');
    assert.doesNotMatch(clipWarningsLine, /role="alert"|aria-live=/);
  });

  it('standardizes Settings status banners without aria-live and emits a single announcement for probes, Copy, and Clear', async () => {
    logError('reader', 'Lookup failed', { message: 'Timeout', requestId: 'req-1' });
    logWarn('speech', 'Voice fallback');

    const polite = createTrackingLiveRegion('live-polite');
    const assertive = createTrackingLiveRegion('live-assertive');
    const toasts = createMockElement('div', 'toasts');

    const modalEl = createMockElement('div', 'modal');
    modalEl.hidden = true;
    const modalTitle = createMockElement('h2', 'modal-title');
    const modalBody = createMockElement('div', 'modal-body');
    const cardEl = createMockElement('div', 'modal-card');
    modalEl.querySelector = (sel) => (sel === '.modal-card' ? cardEl : null);

    const elements = new Map([
      ['#modal', modalEl],
      ['#modal-title', modalTitle],
      ['#modal-body', modalBody],
      ['#toasts', toasts],
      ['#set-base-url', Object.assign(createMockElement('input', 'set-base-url'), { value: 'http://localhost:11434/v1' })],
      ['#set-model', Object.assign(createMockElement('input', 'set-model'), { value: 'qwen2.5:7b' })],
      ['#set-key', createMockElement('input', 'set-key')],
      ['#set-lookup-base-url', createMockElement('input', 'set-lookup-base-url')],
      ['#set-lookup-model', createMockElement('input', 'set-lookup-model')],
      ['#set-lookup-key', createMockElement('input', 'set-lookup-key')],
      ['#settings-test', createMockElement('button', 'settings-test')],
      ['#settings-test-result', Object.assign(createMockElement('div', 'settings-test-result'), { hidden: true })],
      ['#settings-lookup-test', createMockElement('button', 'settings-lookup-test')],
      ['#settings-lookup-test-result', Object.assign(createMockElement('div', 'settings-lookup-test-result'), { hidden: true })],
      ['#settings-diag-list', createMockElement('div', 'settings-diag-list')],
      ['#settings-diag-count', createMockElement('div', 'settings-diag-count')],
      ['#settings-diag-status', Object.assign(createMockElement('div', 'settings-diag-status'), { hidden: true })],
      ['#settings-diag-copy', createMockElement('button', 'settings-diag-copy')],
      ['#settings-diag-clear', createMockElement('button', 'settings-diag-clear')],
      ['#settings-save', createMockElement('button', 'settings-save')],
      ['#settings-clear', createMockElement('button', 'settings-clear')],
      ['#set-lookup-clear', createMockElement('button', 'set-lookup-clear')],
      ['#settings-quit', createMockElement('button', 'settings-quit')],
    ]);

    globalThis.document = {
      activeElement: null,
      body: { children: [modalEl], appendChild(el) { return el; } },
      getElementById: (id) => (id === 'live-polite' ? polite : id === 'live-assertive' ? assertive : null),
      createElement: (tag) => createMockElement(tag),
      querySelector: (sel) => elements.get(sel) || null,
      querySelectorAll: () => [],
    };
    Object.defineProperty(globalThis, 'navigator', {
      value: { clipboard: { async writeText() {} } },
      configurable: true,
    });

    let probeShouldFail = false;
    globalThis.fetch = async (url) => {
      if (String(url).includes('/api/settings/test')) {
        if (probeShouldFail) {
          return {
            ok: false,
            status: 502,
            headers: { get: () => null },
            async text() { return JSON.stringify({ detail: 'Bad gateway' }); },
          };
        }
        return {
          ok: true,
          status: 200,
          headers: { get: () => null },
          async text() { return JSON.stringify({ latency_ms: 42, model: 'qwen2.5:7b' }); },
        };
      }
      if (String(url).includes('/api/tts/voices')) {
        return { ok: true, status: 200, headers: { get: () => null }, async text() { return JSON.stringify({ provider: 'browser', voices: [] }); } };
      }
      return {
        ok: true,
        status: 200,
        headers: { get: () => null },
        async text() {
          return JSON.stringify({
            llm: { ready: false },
            lookup_llm: { override: false },
            tts: { provider: 'browser', ready: true, voices: {} },
          });
        },
      };
    };

    await openSettings();

    // Markup checks: no aria-live on Diagnostics list or hidden status banners
    for (const id of ['settings-diag-list', 'settings-test-result', 'settings-lookup-test-result', 'settings-diag-status']) {
      const match = modalBody.innerHTML.match(new RegExp(`<div[^>]*id="${id}"[^>]*>`));
      assert.ok(match, `expected #${id} in rendered Settings modal`);
      assert.doesNotMatch(match[0], /aria-live=/, `#${id} must not have aria-live`);
    }
    assert.match(
      modalBody.innerHTML,
      /<div class="diag-region" tabindex="0" role="region" aria-label="Recent diagnostics"><ul class="diag-items">/,
    );

    // First click on Test connection queues progress and result via #live-polite without dropping either
    await elements.get('#settings-test').click();
    await new Promise((resolve) => setTimeout(resolve, 130));
    assert.equal(elements.get('#settings-test-result').hidden, false);
    assert.equal(elements.get('#settings-test-result').className, 'settings-test-result ok');
    assert.equal(polite.writes.length, 2);
    assert.match(polite.writes[0], /Testing endpoint/);
    assert.match(polite.writes[1], /Connected in 42 ms/);

    // Probe error announces via #live-assertive
    probeShouldFail = true;
    await elements.get('#settings-lookup-test').click();
    await waitForAnnounce();
    assert.equal(elements.get('#settings-lookup-test-result').className, 'settings-test-result err');
    assert.equal(assertive.writes.length, 1);
    assert.match(assertive.writes[0], /Bad gateway/);

    // Copy diagnostics emits exactly one polite announcement via toast
    polite.writes.length = 0;
    assertive.writes.length = 0;
    await elements.get('#settings-diag-copy').click();
    await waitForAnnounce();
    assert.equal(elements.get('#settings-diag-status').className, 'settings-test-result ok');
    assert.equal(polite.writes.length, 1);
    assert.equal(assertive.writes.length, 0);

    // Clear diagnostics emits exactly one polite announcement via toast and removes tabindex from empty list
    polite.writes.length = 0;
    await elements.get('#settings-diag-clear').click();
    await waitForAnnounce();
    assert.equal(polite.writes.length, 1);
    assert.equal(assertive.writes.length, 0);
    assert.doesNotMatch(elements.get('#settings-diag-list').innerHTML, /tabindex=/);
  });

  it('setStatusBanner supports visual-only updates when politeness is null', async () => {
    const polite = createTrackingLiveRegion('live-polite');
    globalThis.document = {
      body: { appendChild(el) { return el; } },
      getElementById: (id) => (id === 'live-polite' ? polite : null),
    };
    const banner = createMockElement('div', 'banner');
    banner.hidden = true;
    setStatusBanner(banner, '✓ Saved', { kind: 'ok', politeness: null });
    await waitForAnnounce();
    assert.equal(banner.hidden, false);
    assert.equal(banner.className, 'settings-test-result ok');
    assert.equal(banner.textContent, '✓ Saved');
    assert.equal(polite.writes.length, 0);
  });

  it('silences #import-file-status on local file extraction error and announces once via toast', async () => {
    const polite = createTrackingLiveRegion('live-polite');
    const assertive = createTrackingLiveRegion('live-assertive');
    const toasts = createMockElement('div', 'toasts');
    const fileStatus = createMockElement('div', 'import-file-status');
    fileStatus.setAttribute('aria-live', 'polite');
    const fileInput = createMockElement('input', 'import-file-input');
    const dropzone = createMockElement('div', 'import-dropzone');

    const elements = new Map([
      ['#import-dropzone', dropzone],
      ['#import-file-input', fileInput],
      ['#import-file-status', fileStatus],
      ['#import-chapter-field', createMockElement('div', 'import-chapter-field')],
      ['#import-chapter', createMockElement('select', 'import-chapter')],
      ['#import-chapter-preview', createMockElement('p', 'import-chapter-preview')],
      ['#import-diglot-callout', createMockElement('div', 'import-diglot-callout')],
      ['#toasts', toasts],
    ]);

    globalThis.document = {
      body: { appendChild(el) { return el; } },
      getElementById: (id) => (id === 'live-polite' ? polite : id === 'live-assertive' ? assertive : null),
      createElement: (tag) => createMockElement(tag),
      querySelector: (sel) => elements.get(sel) || null,
      querySelectorAll: () => [],
    };
    globalThis.fetch = async () => ({
      ok: false,
      status: 400,
      headers: { get: () => null },
      async text() { return JSON.stringify({ detail: 'Corrupt EPUB archive' }); },
    });

    createFileImportController({
      applyImportMode() {},
      resetSubmitButton() {},
      findPairById: () => null,
    });

    fileInput.files = [{
      name: 'broken.epub',
      async arrayBuffer() { return new Uint8Array([1, 2, 3]).buffer; },
    }];
    await fileInput.dispatch('change');
    await waitForAnnounce();

    assert.equal(fileStatus.getAttribute('aria-live'), 'off');
    assert.match(fileStatus.innerHTML, /Corrupt EPUB archive/);
    assert.equal(assertive.writes.length, 1);
    assert.equal(assertive.writes[0], 'Corrupt EPUB archive');
    assert.equal(polite.writes.length, 0);
  });

  it('includes inspected.warnings in the single polite announce call of renderPreflightResult', async () => {
    const polite = createTrackingLiveRegion('live-polite');
    const host = createMockElement('div', 'import-link-preflight');
    globalThis.document = {
      body: { appendChild(el) { return el; } },
      getElementById: (id) => (id === 'live-polite' ? polite : null),
      querySelector: (sel) => (sel === '#import-link-preflight' ? host : null),
      querySelectorAll: () => [],
    };

    renderPreflightResult('link', {
      title: 'Long Essay',
      words: 1200,
      paragraphs: 10,
      lang: 'en',
      warnings: ['Article was truncated at 500,000 characters.', 'Some tables were omitted.'],
    });
    await waitForAnnounce();

    assert.equal(polite.writes.length, 1);
    assert.match(polite.writes[0], /Long Essay: 1,200 words, 10 paragraphs, ready to weave\./);
    assert.match(polite.writes[0], /Article was truncated at 500,000 characters\./);
    assert.match(polite.writes[0], /Some tables were omitted\./);
  });

  it('exposes role="status" and sr-only loading text in openImport initial loading state', async () => {
    let resolveOptions;
    const optionsDeferred = new Promise((resolve) => { resolveOptions = resolve; });

    const modalEl = createMockElement('div', 'modal');
    modalEl.hidden = true;
    const modalTitle = createMockElement('h2', 'modal-title');
    const modalBody = createMockElement('div', 'modal-body');
    const cardEl = createMockElement('div', 'modal-card');
    modalEl.querySelector = (sel) => (sel === '.modal-card' ? cardEl : null);
    const importForm = createMockElement('div', 'import-form');
    const assertive = createTrackingLiveRegion('live-assertive');

    globalThis.document = {
      activeElement: null,
      body: { children: [modalEl], appendChild(el) { return el; } },
      getElementById: (id) => (id === 'live-assertive' ? assertive : null),
      createElement: (tag) => createMockElement(tag),
      querySelector: (sel) => {
        if (sel === '#modal') return modalEl;
        if (sel === '#modal-title') return modalTitle;
        if (sel === '#modal-body') return modalBody;
        if (sel === '#import-form') return importForm;
        return null;
      },
      querySelectorAll: () => [],
    };
    globalThis.fetch = async () => {
      await optionsDeferred;
      return {
        ok: false,
        status: 500,
        headers: { get: () => null },
        async text() { return JSON.stringify({ detail: 'boom' }); },
      };
    };

    const pending = openImport();
    assert.match(
      modalBody.innerHTML,
      /<div id="import-form"><div class="empty" role="status"><span class="spinner" aria-hidden="true"><\/span><span class="sr-only">Loading import options…<\/span><\/div><\/div>/,
    );
    resolveOptions();
    await pending;
    await waitForAnnounce();
    assert.match(importForm.innerHTML, /<p[^>]*role="alert"[^>]*>boom<\/p>/);
    assert.equal(assertive.writes.length, 1);
    assert.equal(assertive.writes[0], 'boom');
  });

  it('announces truncation warnings and duplicate notices via announceOnce in popup-capture.js', () => {
    const warningsEl = createMockElement('div', 'clip-warnings');
    warningsEl.hidden = true;
    const metaEl = createMockElement('div', 'clip-meta');
    const announcements = [];
    const state = {
      baseUrl: 'http://127.0.0.1:8787',
      mode: 'page',
      lastAnnouncements: new Map(),
    };
    const controller = createPopupCaptureController({
      state,
      doc: {
        querySelector: (sel) => (sel === '#clip-warnings' ? warningsEl : sel === '#clip-meta' ? metaEl : null),
        querySelectorAll: () => [],
      },
      chromeApi: { tabs: { create() {} } },
      announceOnce: (key, message, opts) => {
        state.lastAnnouncements.set(key, message);
        announcements.push({ key, message, politeness: opts?.politeness || 'polite' });
      },
    });

    controller.renderInspectMeta(
      {
        words: 500,
        paragraphs: 5,
        warnings: ['Page was truncated.'],
        duplicate: { slug: 'dup-1', title: 'Dup Article' },
      },
      'https://example.com/a',
    );

    assert.equal(warningsEl.hidden, false);
    assert.deepEqual(
      announcements.map((a) => ({ key: a.key, politeness: a.politeness })),
      [
        { key: 'clip-duplicate', politeness: 'polite' },
        { key: 'clip-warnings', politeness: 'assertive' },
      ],
    );
    assert.match(announcements[1].message, /Page was truncated\./);

    // Clearing warnings removes both announcement keys
    controller.renderInspectMeta({ words: 100, paragraphs: 2, warnings: [] }, 'https://example.com/a');
    assert.equal(warningsEl.hidden, true);
    assert.equal(state.lastAnnouncements.has('clip-warnings'), false);
    assert.equal(state.lastAnnouncements.has('clip-duplicate'), false);
  });

  it('does not call announce() alongside toast() on autoplay-blocked in speech-reader.js', () => {
    const src = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/lib/speech-reader.js'), 'utf8');
    const block = src.slice(src.indexOf("if (result.status === 'autoplay-blocked')"), src.indexOf('} else {', src.indexOf("if (result.status === 'autoplay-blocked')")));
    assert.match(block, /toast\(msg,\s*'err'\)/);
    assert.doesNotMatch(block, /\bannounce\(/);
  });
});

describe('Scale-aware proficiency level reconciliation (web & extension)', () => {
  const jlptOptions = {
    default_level: 'N4',
    min_ratio: 0.15,
    max_ratio: 0.75,
    levels: [
      { code: 'auto', name: 'Auto', grammar: 'Match profile' },
      { code: 'N5', name: 'Beginner', grammar: 'Basic kana & kanji', suggested_ratio: 0.2 },
      { code: 'N4', name: 'Elementary', grammar: 'Everyday Japanese', suggested_ratio: 0.32 },
      { code: 'N3', name: 'Intermediate', grammar: 'News & essays', suggested_ratio: 0.45 },
    ],
    amounts: [{ label: 'Balanced', ratio: 0.32, note: '32%' }],
    weaves: [{ code: 'chunk', name: 'Phrase weave', blurb: 'Phrases', example: 'Test' }],
  };

  const topikOptions = {
    default_level: 'TOPIK 2',
    min_ratio: 0.15,
    max_ratio: 0.75,
    levels: [
      { code: 'TOPIK 1', name: 'Beginner', grammar: 'Hangul basics', suggested_ratio: 0.22 },
      { code: 'TOPIK 2', name: 'Elementary', grammar: 'Daily Korean', suggested_ratio: 0.34 },
    ],
    amounts: [],
    weaves: [{ code: 'chunk', name: 'Phrase weave', blurb: 'Phrases', example: 'Test' }],
  };

  const hskOptions = {
    default_level: 'missing-default',
    min_ratio: 0.15,
    max_ratio: 0.75,
    levels: [
      { code: 'HSK 1', name: 'Beginner', grammar: 'Core words', suggested_ratio: 0.2 },
      { code: 'HSK 2', name: 'Elementary', grammar: 'Short clauses', suggested_ratio: 0.3 },
    ],
    amounts: [],
    weaves: [{ code: 'chunk', name: 'Phrase weave', blurb: 'Phrases', example: 'Test' }],
  };

  it('resolveSelectedLevel validates membership and falls back to default_level, auto, or first level code', () => {
    for (const resolve of [resolveSelectedLevel, extResolveSelectedLevel]) {
      assert.equal(resolve({ level: 'N3' }, jlptOptions), 'N3');
      assert.equal(resolve({ level: 'B1' }, jlptOptions), 'N4');
      assert.equal(resolve({ level: 'B1' }, { ...jlptOptions, default_level: 'B2' }), 'auto');
      assert.equal(resolve({ level: 'B1' }, topikOptions), 'TOPIK 2');
      assert.equal(resolve({ level: 'B1' }, hskOptions), 'HSK 1');
      assert.equal(resolve({ level: 'B1' }, { levels: [] }), 'B1');
      assert.equal(resolve({}, { default_level: 'A2', levels: [] }), 'A2');
    }
  });

  it('reconciles stale CEFR level in renderWeaveControlsHtml and bindWeaveControls across JLPT, TOPIK, and HSK', async () => {
    const pairs = [
      [renderWeaveControlsHtml, bindWeaveControls],
      [extRenderWeaveControlsHtml, extBindWeaveControls],
    ];
    for (const [renderHtml, bindControls] of pairs) {
      for (const [opts, expectedCode, expectedRatio] of [
        [jlptOptions, 'N4', 0.32],
        [topikOptions, 'TOPIK 2', 0.34],
        [hskOptions, 'HSK 1', 0.2],
      ]) {
        const choice = { level: 'B1', ratio: 0.4, weave: 'chunk' };
        const html = renderHtml(opts, choice, { targetLabel: 'Target', targetLang: 'ja' });
        assert.equal(choice.level, expectedCode);
        assert.equal(choice.ratio, expectedRatio);

        const pressedMatches = html.match(/data-level="[^"]+" aria-pressed="true"/g) || [];
        assert.equal(pressedMatches.length, 1, 'exactly one level chip should have aria-pressed="true"');
        assert.match(
          html,
          new RegExp(`class="choice active"\\s+data-level="${expectedCode}" aria-pressed="true"`),
        );

        // Also verify bindWeaveControls reconciles a stale choice directly and sends valid level to fetchPreview
        const staleChoice = { level: 'B1', ratio: 0.4, weave: 'chunk' };
        const buttons = opts.levels.map((lvl) => {
          const btn = createMockElement('button');
          btn.dataset.level = lvl.code;
          return btn;
        });
        const ratioLabel = createMockElement('span', 'ratio-value');
        const slider = createMockElement('input', 'import-ratio');
        const previewBox = createMockElement('p', 'import-preview');
        const root = {
          querySelector: (sel) => ({
            '#ratio-value': ratioLabel,
            '#import-ratio': slider,
            '#import-preview': previewBox,
          }[sel] || null),
          querySelectorAll: (sel) => (sel === '[data-level]' ? buttons : []),
        };
        const previewBodies = [];
        const onChanges = [];
        bindControls(root, opts, staleChoice, {
          fetchPreview: async (body) => {
            previewBodies.push(body);
            return { description: `Preview for ${body.level}`, ratio: body.ratio };
          },
          onChange: (next) => onChanges.push({ ...next }),
        });
        await new Promise((r) => setTimeout(r, 10));

        assert.equal(staleChoice.level, expectedCode);
        assert.equal(staleChoice.ratio, expectedRatio);
        assert.equal(onChanges.length, 0);
        assert.equal(previewBodies.length, 1);
        assert.equal(previewBodies[0].level, expectedCode);
        const activeButtons = buttons.filter((b) => b.getAttribute('aria-pressed') === 'true');
        assert.equal(activeButtons.length, 1);
        assert.equal(activeButtons[0].dataset.level, expectedCode);
        assert.equal(activeButtons[0].classList.contains('active'), true);
      }
    }
  });

  it('reconciles web import-controls.js via resolveSelectedLevel when switching from CEFR to JLPT', () => {
    const prevLevel = importChoice.level;
    const prevRatio = importChoice.ratio;
    try {
      importChoice.level = 'B1';
      importChoice.ratio = 0.4;
      const resolved = reconcileImportLevel(jlptOptions);
      assert.equal(resolved, 'N4');
      assert.equal(importChoice.level, 'N4');
      assert.equal(importChoice.ratio, 0.32);

      importChoice.level = 'B1';
      const html = importControlsHtml(topikOptions);
      assert.equal(importChoice.level, 'TOPIK 2');
      assert.equal((html.match(/aria-pressed="true"/g) || []).length, 1);
    } finally {
      importChoice.level = prevLevel;
      importChoice.ratio = prevRatio;
    }
  });

  it('reconciles and persists extension choice across CEFR -> JLPT pair switch in popup-pair.js and popup-submit.js', async () => {
    const store = createPopupStore();
    store.setChoice({ level: 'B1', ratio: 0.4, weave: 'chunk' });
    store.setStatus({
      active_pair: 'en-es',
      weave_ready: true,
      language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
      profiles: [{ code: 'en', name: 'English' }, { code: 'es', name: 'Spanish' }, { code: 'ja', name: 'Japanese' }],
    });

    const previewRequests = [];
    const savedChoices = [];
    const api = async (url, opts = {}) => {
      if (url === '/api/import/pair') {
        return {
          active_pair: 'en-ja',
          weave_ready: true,
          language: { base: { code: 'en', name: 'English' }, target: { code: 'ja', name: 'Japanese' } },
          options: jlptOptions,
          preview: { description: 'Stale B1 preview', ratio: 0.4 },
        };
      }
      if (url === '/api/import/preview') {
        previewRequests.push(opts.body);
        return { description: `Preview ${opts.body.level}`, ratio: 0.32 };
      }
      return {};
    };
    store.setApi(api);
    store.setBaseUrl('http://127.0.0.1:8787');

    const host = createMockElement('div', 'weave-controls-host');
    const previewBox = createMockElement('p', 'import-preview');
    host.querySelector = (sel) => (sel === '#import-preview' ? previewBox : null);
    host.querySelectorAll = () => [];
    const submitBtn = createMockElement('button', 'btn-submit');
    const doc = {
      activeElement: null,
      querySelector: (sel) => ({
        '#weave-controls-host': host,
        '#btn-submit': submitBtn,
      }[sel] || null),
      querySelectorAll: () => [],
    };
    const sendBg = async (payload) => {
      if (payload?.action === ACTIONS.SAVE_CHOICE) {
        savedChoices.push({ ...payload.choice });
      }
      return { ok: true };
    };

    const feedback = createPopupFeedback({ doc, store });
    const submitCtrl = createPopupSubmitController({ store, feedback, doc, sendBg });
    const pairCtrl = createPopupPairController({ store, feedback, doc });

    store.on(POPUP_EVENTS.STATUS_REFRESHED, ({ initialPreview = null } = {}) => {
      submitCtrl.renderWeaveSection({ initialPreview });
    });

    // Initial Spanish render records B1 baseline without extra SAVE_CHOICE
    store.setOptions({
      default_level: 'B1',
      levels: [{ code: 'B1', name: 'Intermediate', grammar: 'Past', suggested_ratio: 0.4 }],
      amounts: [],
      weaves: [{ code: 'chunk', name: 'Phrase weave', blurb: 'Phrases', example: 'Test' }],
    });
    submitCtrl.renderWeaveSection({ initialPreview: { description: 'Spanish B1', ratio: 0.4 } });
    assert.equal(savedChoices.length, 0);

    // Switch to Japanese (JLPT)
    await pairCtrl.handlePairChange('en-ja', { source: 'target' });
    await new Promise((r) => setTimeout(r, 15));

    assert.equal(store.getChoice().level, 'N4');
    assert.equal(store.getChoice().ratio, 0.32);
    assert.equal((host.innerHTML.match(/data-level="[^"]+" aria-pressed="true"/g) || []).length, 1);
    assert.match(host.innerHTML, /class="choice active"\s+data-level="N4" aria-pressed="true"/);
    assert.equal(savedChoices.length, 1);
    assert.equal(savedChoices[0].level, 'N4');
    assert.equal(previewRequests.length, 1);
    assert.equal(previewRequests[0].level, 'N4');
  });
});

describe('Queued per-politeness live-region announcer (web & extension)', () => {
  const origDocument = globalThis.document;

  afterEach(() => {
    resetAnnouncer();
    resetExtAnnouncer();
    if (origDocument === undefined) delete globalThis.document;
    else globalThis.document = origDocument;
  });

  function setupLiveDoc() {
    const polite = createTrackingLiveRegion('live-polite');
    const assertive = createTrackingLiveRegion('live-assertive');
    globalThis.document = {
      body: { appendChild(el) { return el; } },
      getElementById: (id) => (id === 'live-polite' ? polite : id === 'live-assertive' ? assertive : null),
      createElement: (tag) => createMockElement(tag),
      querySelector: () => null,
      querySelectorAll: () => [],
    };
    return { polite, assertive };
  }

  function withFakeTimers(fn) {
    const origSetTimeout = globalThis.setTimeout;
    const origClearTimeout = globalThis.clearTimeout;
    let now = 0;
    let nextId = 1;
    const scheduled = new Map();

    globalThis.setTimeout = (cb, delay = 0, ...args) => {
      const id = nextId++;
      const due = now + Math.max(0, Number(delay) || 0);
      scheduled.set(id, { id, due, cb, args });
      return id;
    };
    globalThis.clearTimeout = (id) => {
      scheduled.delete(id);
    };

    const advanceBy = (ms) => {
      const target = now + ms;
      while (scheduled.size > 0) {
        let next = null;
        for (const entry of scheduled.values()) {
          if (entry.due <= target && (!next || entry.due < next.due || (entry.due === next.due && entry.id < next.id))) {
            next = entry;
          }
        }
        if (!next) break;
        scheduled.delete(next.id);
        now = next.due;
        next.cb(...next.args);
      }
      now = target;
    };

    const drainAll = (maxSteps = 200) => {
      let steps = 0;
      while (scheduled.size > 0) {
        if (++steps > maxSteps) throw new Error(`drainAll exceeded ${maxSteps} timer steps`);
        let next = null;
        for (const entry of scheduled.values()) {
          if (!next || entry.due < next.due || (entry.due === next.due && entry.id < next.id)) {
            next = entry;
          }
        }
        scheduled.delete(next.id);
        now = next.due;
        next.cb(...next.args);
      }
    };

    try {
      return fn({ advanceBy, drainAll });
    } finally {
      globalThis.setTimeout = origSetTimeout;
      globalThis.clearTimeout = origClearTimeout;
    }
  }

  it('delivers simultaneous polite messages in FIFO order without drops and deduplicates adjacent duplicates', () => {
    withFakeTimers(({ drainAll }) => {
      for (const [announceFn, resetFn] of [
        [announce, resetAnnouncer],
        [extAnnounce, resetExtAnnouncer],
      ]) {
        const { polite } = setupLiveDoc();
        announceFn('Already in library: Duplicate Article', { politeness: 'polite' });
        announceFn('Already in library: Duplicate Article', { politeness: 'polite' });
        announceFn('Detected source language fr, but active pair expects English.', { politeness: 'polite' });
        announceFn('Detected source language fr, but active pair expects English.', { politeness: 'polite' });
        announceFn('Weaving finished: Story 1', { politeness: 'polite' });

        drainAll();
        assert.deepEqual(polite.writes, [
          'Already in library: Duplicate Article',
          'Detected source language fr, but active pair expects English.',
          'Weaving finished: Story 1',
        ]);
        resetFn();
      }
    });
  });

  it('delivers assertive announcements independently without waiting behind queued polite messages', () => {
    withFakeTimers(({ advanceBy, drainAll }) => {
      const { polite, assertive } = setupLiveDoc();
      announce('Polite 1', { politeness: 'polite' });
      announce('Polite 2', { politeness: 'polite' });
      announce('Polite 3', { politeness: 'polite' });
      announce('Critical connection error', { politeness: 'assertive' });

      advanceBy(20);
      assert.deepEqual(assertive.writes, ['Critical connection error']);
      assert.deepEqual(polite.writes, ['Polite 1']);

      drainAll();
      assert.deepEqual(polite.writes, ['Polite 1', 'Polite 2', 'Polite 3']);
    });
  });

  it('bounds the polite queue to 8 pending entries by dropping oldest stale queued messages', () => {
    withFakeTimers(({ drainAll }) => {
      const { polite } = setupLiveDoc();
      // Message 0 starts flushing immediately; messages 1..10 exceed the 8-item queue cap so 1 & 2 are dropped
      for (let i = 0; i <= 10; i += 1) {
        announce(`Job update ${i}`, { politeness: 'polite' });
      }
      drainAll();
      assert.equal(polite.writes.length, 9);
      assert.equal(polite.writes[0], 'Job update 0');
      assert.equal(polite.writes[1], 'Job update 3');
      assert.equal(polite.writes[8], 'Job update 10');
    });
  });

  it('delivers all simultaneous multi-job polite transitions from popup-jobs.js without dropping earlier notices', () => {
    withFakeTimers(({ drainAll }) => {
      const { polite } = setupLiveDoc();
      const store = createPopupStore();
      const jobsList = createMockElement('div', 'jobs-list');
      const jobsSection = createMockElement('section', 'jobs-section');
      const doc = {
        querySelector: (sel) => (sel === '#jobs-list' ? jobsList : sel === '#jobs-section' ? jobsSection : null),
        querySelectorAll: () => [],
      };
      const feedback = createPopupFeedback({ doc, store, announceImpl: extAnnounce });
      const jobsCtrl = createPopupJobsController({
        store,
        feedback,
        doc,
        sendBg: async () => ({ ok: true }),
      });

      store.setJobs([
        { id: 'j1', title: 'Alpha', status: 'running' },
        { id: 'j2', title: 'Beta', status: 'running' },
      ]);
      jobsCtrl.renderJobs();

      // Both jobs finish in the same poll tick
      store.setJobs([
        { id: 'j1', title: 'Alpha', status: 'done', slug: 'alpha' },
        { id: 'j2', title: 'Beta', status: 'done', slug: 'beta' },
      ]);
      jobsCtrl.renderJobs();

      drainAll();
      assert.equal(polite.writes.length, 2);
      assert.match(polite.writes[0], /Alpha/);
      assert.match(polite.writes[1], /Beta/);
    });
  });
});

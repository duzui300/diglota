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
import { setStatusBanner } from '../../packages/ui/static/js/lib/dom.js';
import { openSettings } from '../../packages/ui/static/js/modals/settings-modal.js';
import { renderPreflightResult } from '../../packages/ui/static/js/modals/import-preflight.js';
import { createFileImportController } from '../../packages/ui/static/js/modals/import-file.js';
import { openImport } from '../../packages/ui/static/js/modals/import-modal.js';
import { createPopupCaptureController } from '../../packages/extension/lib/popup-capture.js';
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
        /<ul class="diag-items" tabindex="0" role="region" aria-label="Recent diagnostics">/,
      );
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
    assert.match(componentsCss, /\.diag-items\s*\{[^}]*overflow:\s*auto;[^}]*overflow-wrap:\s*anywhere;/s);
    assert.match(componentsCss, /\.diag-items:focus-visible\s*\{[^}]*outline:\s*2px solid var\(--focus-line\);/s);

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
    assert.match(modalBody.innerHTML, /<ul class="diag-items" tabindex="0" role="region" aria-label="Recent diagnostics">/);

    // First click on Test connection announces result via #live-polite
    await elements.get('#settings-test').click();
    await waitForAnnounce();
    assert.equal(elements.get('#settings-test-result').hidden, false);
    assert.equal(elements.get('#settings-test-result').className, 'settings-test-result ok');
    assert.equal(polite.writes.length, 1);
    assert.match(polite.writes[0], /Connected in 42 ms/);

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

    globalThis.document = {
      activeElement: null,
      body: { children: [modalEl] },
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

import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  extractPasteRecoveryContext,
  normalizePasteRecoveryContext,
} from '../../packages/ui/static/js/lib/job-card.js';
import {
  extractPasteRecoveryContext as vendorExtractPasteRecoveryContext,
  normalizePasteRecoveryContext as vendorNormalizePasteRecoveryContext,
} from '../../packages/extension/vendor/job-card.js';
import { hydrateLanguage, getLanguagePair } from '../../packages/ui/static/js/lib/language.js';
import { emitSwitchToPaste } from '../../packages/ui/static/js/lib/events.js';
import { initJobs, jobState, openActivity } from '../../packages/ui/static/js/components/jobs.js';
import {
  applyImportChoice,
  importChoice,
  invalidateImportOptions,
} from '../../packages/ui/static/js/components/import-controls.js';
import { openImport } from '../../packages/ui/static/js/modals/import-modal.js';
import { createPopupStore } from '../../packages/extension/lib/popup-store.js';
import { createPopupController } from '../../packages/extension/popup.js';

async function waitForCondition(predicate, { maxTicks = 50 } = {}) {
  for (let i = 0; i < maxTicks; i += 1) {
    if (predicate()) return;
    await new Promise((resolve) => setImmediate(resolve));
  }
  assert.ok(predicate(), 'condition was not satisfied within microtask/tick budget');
}

function makeMockEl(id = '', extra = {}) {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const el = {
    id,
    hidden: false,
    disabled: false,
    value: '',
    textContent: '',
    innerHTML: '',
    title: '',
    dataset: {},
    style: {},
    children: [],
    focused: false,
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (force) {
          classes.add(c);
        } else {
          classes.delete(c);
        }
      },
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type);
      if (!list) return;
      const idx = list.indexOf(fn);
      if (idx >= 0) list.splice(idx, 1);
    },
    async trigger(type, event = {}) {
      for (const fn of [...(listeners.get(type) || [])]) {
        await fn({ target: el, ...event });
      }
    },
    querySelector: () => null,
    querySelectorAll: () => [],
    appendChild(child) {
      el.children.push(child);
      return child;
    },
    contains: (other) => other === el || el.children.includes(other),
    closest: () => null,
    scrollIntoView() {},
    focus() { el.focused = true; },
    ...extra,
  };
  return el;
}

describe('Wave 50C: shared paste-recovery context helpers', () => {
  it('extracts and normalizes full recovery context in both UI lib and extension vendor mirror', () => {
    const failedJob = {
      id: 'job-42',
      title: 'Fallback Title · Daily — Edition',
      language_pair: 'en-es',
      retry_params: {
        title_hint: 'Recovered Headline',
        text: 'Paragraph one.\n\nParagraph two.',
        url: 'https://news.example/story',
        source_url: 'https://fallback.example/story',
        language_pair: 'en-fr',
        level: 'B2',
        ratio: 0.55,
        weave: 'sentence',
      },
    };

    const uiCtx = extractPasteRecoveryContext(failedJob);
    const extCtx = vendorExtractPasteRecoveryContext(failedJob);
    assert.deepEqual(uiCtx, {
      jobId: 'job-42',
      title: 'Recovered Headline',
      text: 'Paragraph one.\n\nParagraph two.',
      sourceUrl: 'https://news.example/story',
      languagePair: 'en-fr',
      level: 'B2',
      ratio: 0.55,
      weave: 'sentence',
    });
    assert.deepEqual(extCtx, uiCtx);

    const fallbackCtx = extractPasteRecoveryContext(
      {
        id: 'job-99',
        title: 'Site · Section — Piece',
        language_pair: 'en-ja',
        retry_params: {
          source_url: 'https://source-only.example/p',
          ratio: 'not-a-number',
        },
      },
      { jobId: 'job-99' },
    );
    assert.deepEqual(fallbackCtx, {
      jobId: 'job-99',
      title: 'Site, Section. Piece',
      text: '',
      sourceUrl: 'https://source-only.example/p',
      languagePair: 'en-ja',
      level: '',
      ratio: null,
      weave: '',
    });

    const legacy = normalizePasteRecoveryContext({
      url: 'https://legacy.example/a',
      title: 'Legacy Title',
    });
    assert.deepEqual(legacy, {
      jobId: '',
      title: 'Legacy Title',
      text: '',
      sourceUrl: 'https://legacy.example/a',
      languagePair: '',
      level: '',
      ratio: null,
      weave: '',
    });
    assert.deepEqual(vendorNormalizePasteRecoveryContext({ job: failedJob }), uiCtx);
  });
});

describe('Wave 50C: web app Switch-to-Paste recovery propagation', () => {
  function createWebImportHarness() {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;
    const prevCustomEvent = globalThis.CustomEvent;

    const pairs = [
      { id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
      { id: 'en-fr', base: { code: 'en', name: 'English' }, target: { code: 'fr', name: 'French' } },
    ];
    let currentPairId = 'en-es';
    hydrateLanguage({ active: currentPairId, pairs });

    const optionsByPair = {
      'en-es': {
        default_level: 'B1',
        min_ratio: 0.15,
        max_ratio: 0.75,
        levels: [
          { code: 'auto', name: 'Auto', suggested_ratio: 0.35 },
          { code: 'A2', name: 'Elementary', suggested_ratio: 0.25 },
          { code: 'B1', name: 'Intermediate', suggested_ratio: 0.4 },
        ],
        amounts: [
          { label: 'Light', ratio: 0.25, note: 'Gentle' },
          { label: 'Balanced', ratio: 0.4, note: 'Balanced' },
        ],
        weaves: [
          { code: 'chunk', name: 'Phrases', blurb: 'Chunk mix', example: '**hola**' },
          { code: 'sentence', name: 'Sentences', blurb: 'Sentence mix', example: '**buenos días**' },
        ],
      },
      'en-fr': {
        default_level: 'B1',
        min_ratio: 0.15,
        max_ratio: 0.75,
        levels: [
          { code: 'auto', name: 'Auto', suggested_ratio: 0.35 },
          { code: 'B1', name: 'Intermediate', suggested_ratio: 0.4 },
          { code: 'B2', name: 'Upper Intermediate', suggested_ratio: 0.55 },
        ],
        amounts: [
          { label: 'Balanced', ratio: 0.4, note: 'Balanced' },
          { label: 'Deep', ratio: 0.55, note: 'Deep' },
        ],
        weaves: [
          { code: 'chunk', name: 'Phrases', blurb: 'Chunk mix', example: '**bonjour**' },
          { code: 'sentence', name: 'Sentences', blurb: 'Sentence mix', example: '**bonne journée**' },
        ],
      },
    };

    const nodes = {};
    const register = (sel, extra = {}) => {
      const id = sel.startsWith('#') ? sel.slice(1) : sel;
      const el = makeMockEl(id, extra);
      nodes[sel] = el;
      return el;
    };

    let activeElement = null;
    for (const sel of [
      '#modal', '#modal-title', '#modal-body', '#modal-close', '#modal-scrim',
      '#import-form', '#import-lede', '#import-link-fields', '#import-file-fields',
      '#import-paste-fields', '#import-source-field', '#import-url', '#import-url-error',
      '#import-dropzone', '#import-file-input', '#import-file-error', '#import-file-status',
      '#import-diglot-callout', '#import-chapter-field', '#import-chapter', '#import-chapter-preview',
      '#import-text', '#import-text-error', '#import-title', '#import-title-note', '#import-title-error',
      '#import-source-url', '#import-source-url-error', '#import-link-preflight', '#import-paste-preflight',
      '#import-controls-host', '#import-go', '#import-job', '#import-pair-base', '#import-pair-target',
      '#import-pair-swap', '#import-preview-btn', '#import-paste-preview-btn', '#sr-live', '#toast-host',
      '#activity', '#activity-layer', '#activity-scrim', '#activity-list', '#activity-status',
      '#activity-clear', '#activity-close', '#btn-activity', '#job-pill',
    ]) {
      register(sel, {
        focus() {
          this.focused = true;
          activeElement = this;
        },
      });
    }
    nodes['#modal'].hidden = true;
    nodes['#activity'].hidden = true;

    const ways = {
      link: makeMockEl('way-link', { dataset: { way: 'link' } }),
      file: makeMockEl('way-file', { dataset: { way: 'file' } }),
      paste: makeMockEl('way-paste', { dataset: { way: 'paste' } }),
    };

    const winListeners = new Map();
    const dispatched = [];
    const apiCalls = [];

    globalThis.CustomEvent = class CustomEvent {
      constructor(type, init = {}) {
        this.type = type;
        this.detail = init.detail;
      }
    };

    globalThis.window = {
      addEventListener(type, fn) {
        if (!winListeners.has(type)) winListeners.set(type, []);
        winListeners.get(type).push(fn);
      },
      removeEventListener(type, fn) {
        const list = winListeners.get(type);
        if (!list) return;
        const idx = list.indexOf(fn);
        if (idx >= 0) list.splice(idx, 1);
      },
      dispatchEvent(ev) {
        dispatched.push(ev);
        for (const fn of [...(winListeners.get(ev.type) || [])]) {
          fn(ev);
        }
        return true;
      },
    };

    globalThis.document = {
      get activeElement() { return activeElement; },
      set activeElement(el) { activeElement = el; },
      body: makeMockEl('body'),
      querySelector: (sel) => nodes[sel] || null,
      querySelectorAll: (sel) => (sel === '[data-way]' ? [ways.link, ways.file, ways.paste] : []),
      getElementById: (id) => nodes[`#${id}`] || null,
      addEventListener() {},
      removeEventListener() {},
      createElement: () => makeMockEl('div'),
    };

    const jsonResp = (obj, status = 200) => ({
      ok: status >= 200 && status < 300,
      status,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify(obj),
      json: async () => obj,
    });

    globalThis.fetch = async (url, init = {}) => {
      const path = String(url);
      const body = init.body ? JSON.parse(init.body) : null;
      apiCalls.push({ url: path, method: init.method || 'GET', body });
      if (path === '/api/settings' && init.method === 'POST' && body?.active_pair) {
        currentPairId = body.active_pair;
        return jsonResp({ ok: true, active_pair: currentPairId });
      }
      if (path === '/api/status') {
        return jsonResp({ active: currentPairId, pairs, llm: { weave: { ready: true } } });
      }
      if (path === '/api/import/options') {
        return jsonResp(optionsByPair[currentPairId] || optionsByPair['en-es']);
      }
      if (path === '/api/import/preview') {
        return jsonResp({ description: 'Preview', ratio: body?.ratio ?? 0.4 });
      }
      return jsonResp({ ok: true });
    };

    invalidateImportOptions();
    applyImportChoice({ level: 'B1', ratio: 0.4, weave: 'chunk' }, optionsByPair['en-es']);

    return {
      nodes,
      ways,
      dispatched,
      apiCalls,
      restore() {
        invalidateImportOptions();
        jobState.clear();
        globalThis.document = prevDoc;
        globalThis.window = prevWin;
        globalThis.fetch = prevFetch;
        globalThis.CustomEvent = prevCustomEvent;
      },
    };
  }

  it('emits full recovery context from jobs.js and restores all fields in closed and open import modals', async () => {
    const h = createWebImportHarness();
    try {
      // 1. Verify jobs.js triggerSwitchToPaste emits full normalized recovery payload
      jobState.clear();
      jobState.set('job-web-1', {
        id: 'job-web-1',
        status: 'failed',
        title: 'Old Job Title',
        language_pair: 'en-fr',
        retry_params: {
          title_hint: 'French Essay Title',
          text: 'Première phrase.\n\nDeuxième phrase.',
          url: 'https://french.example/essay',
          language_pair: 'en-fr',
          level: 'B2',
          ratio: 0.55,
          weave: 'sentence',
        },
      });

      initJobs();
      openActivity();
      const pasteBtn = makeMockEl('paste-btn', { dataset: { jobPaste: 'job-web-1' } });
      pasteBtn.closest = (sel) => (sel === '[data-job-paste]' ? pasteBtn : null);
      h.nodes['#activity-list'].children.push(pasteBtn);

      // Register import-modal listener on this window by opening once then closing
      await openImport('', '', { mode: 'link' });
      h.nodes['#modal'].hidden = true;
      h.apiCalls.length = 0;
      h.dispatched.length = 0;

      // Trigger Switch to Paste while modal is CLOSED
      await h.nodes['#activity-list'].trigger('click', { target: pasteBtn });
      await waitForCondition(() => h.nodes['#modal'].hidden === false && h.nodes['#import-text'].value === 'Première phrase.\n\nDeuxième phrase.');

      const emitted = h.dispatched.find((ev) => ev.type === 'diglota:switch-to-paste');
      assert.ok(emitted, 'jobs.js must emit diglota:switch-to-paste');
      assert.equal(emitted.detail.jobId, 'job-web-1');
      assert.equal(emitted.detail.title, 'French Essay Title');
      assert.equal(emitted.detail.text, 'Première phrase.\n\nDeuxième phrase.');
      assert.equal(emitted.detail.sourceUrl, 'https://french.example/essay');
      assert.equal(emitted.detail.languagePair, 'en-fr');
      assert.equal(emitted.detail.level, 'B2');
      assert.equal(emitted.detail.ratio, 0.55);
      assert.equal(emitted.detail.weave, 'sentence');

      assert.equal(getLanguagePair().id, 'en-fr', 'closed modal recovery must restore failed job language pair');
      assert.equal(importChoice.level, 'B2');
      assert.equal(importChoice.ratio, 0.55);
      assert.equal(importChoice.weave, 'sentence');
      assert.equal(h.nodes['#import-title'].value, 'French Essay Title');
      assert.equal(h.nodes['#import-source-url'].value, 'https://french.example/essay');
      assert.equal(h.nodes['#import-paste-fields'].hidden, false);
      assert.equal(globalThis.document.activeElement, h.nodes['#import-text']);

      // 2. While modal is OPEN with stale fields and a prior failed #import-job card,
      //    Switch to Paste on a URL-only failed job with empty text clears stale text & #import-job
      h.nodes['#import-job'].innerHTML = '<div data-job-detail="stale-job">Failed card</div>';
      h.nodes['#import-title'].value = 'Stale Title';
      h.nodes['#import-text'].value = 'Stale article text that must be cleared';
      h.nodes['#import-source-url'].value = 'https://stale.example/old';

      emitSwitchToPaste({
        jobId: 'job-web-2',
        title: 'Fresh Spanish URL Job',
        text: '',
        sourceUrl: 'https://spanish.example/article',
        languagePair: 'en-es',
        level: 'A2',
        ratio: 0.25,
        weave: 'chunk',
      });

      assert.equal(h.nodes['#import-job'].innerHTML, '', 'open modal recovery must clear prior #import-job');
      assert.equal(h.nodes['#import-title'].value, 'Fresh Spanish URL Job');
      assert.equal(h.nodes['#import-text'].value, '', 'empty recovered text must clear stale #import-text');
      assert.equal(h.nodes['#import-source-url'].value, 'https://spanish.example/article');
      assert.equal(globalThis.document.activeElement, h.nodes['#import-text']);

      await waitForCondition(() => getLanguagePair().id === 'en-es' && importChoice.level === 'A2');
      assert.equal(importChoice.ratio, 0.25);
      assert.equal(importChoice.weave, 'chunk');

      // 3. Unsupported languagePair and unsupported level fall back gracefully without blocking recovery
      emitSwitchToPaste({
        jobId: 'job-web-3',
        title: 'Unsupported Pair Job',
        text: 'Still recovered cleanly.',
        sourceUrl: '',
        languagePair: 'zz-yy',
        level: 'Z9',
        ratio: 0.4,
        weave: 'unknown-weave',
      });
      assert.equal(h.nodes['#import-title'].value, 'Unsupported Pair Job');
      assert.equal(h.nodes['#import-text'].value, 'Still recovered cleanly.');
      assert.equal(h.nodes['#import-source-url'].value, '', 'empty sourceUrl must clear stale #import-source-url');
      assert.equal(getLanguagePair().id, 'en-es', 'unsupported pair must keep active valid pair');
      assert.equal(importChoice.level, 'A2', 'unsupported level must keep current valid level');
      assert.equal(importChoice.ratio, 0.4);
      assert.equal(importChoice.weave, 'chunk', 'unsupported weave must keep current valid weave');
    } finally {
      h.restore();
    }
  });
});

describe('Wave 50C: Diglota Clipper Switch-to-Paste recovery context', () => {
  function createPopupHarness() {
    const byId = new Map();
    let activeElement = null;
    const register = (id, extra = {}) => {
      const el = makeMockEl(id, {
        focus() {
          el.focused = true;
          activeElement = el;
        },
        ...extra,
      });
      if (id) byId.set(id, el);
      return el;
    };

    for (const id of [
      'btn-theme', 'status-pill', 'status-text', 'status-sr', 'llm-warning',
      'btn-submit', 'submit-error', 'offline-panel', 'offline-title', 'offline-desc',
      'capture-section', 'weave-section', 'weave-controls-host', 'jobs-section',
      'jobs-list', 'jobs-error', 'btn-open-library', 'capture-loading',
      'capture-error', 'capture-error-text', 'capture-ready', 'clip-title',
      'clip-meta', 'clip-warnings', 'clip-lang-mismatch', 'excerpt-box',
      'clip-excerpt', 'edit-text-field', 'clip-text', 'mode-chips',
      'selection-hint', 'clip-pair-row', 'clip-pair-base', 'clip-pair-target',
      'clip-pair-swap',
    ]) {
      register(id);
    }

    byId.get('submit-error').hidden = true;
    byId.get('jobs-error').hidden = true;
    byId.get('llm-warning').hidden = true;
    byId.get('offline-panel').hidden = true;
    byId.get('capture-error').hidden = true;

    const modePage = makeMockEl('', { dataset: { mode: 'page' } });
    const modeSel = makeMockEl('', { dataset: { mode: 'selection' } });
    const modeEdit = makeMockEl('', { dataset: { mode: 'edit' } });
    byId.get('mode-chips').querySelector = (s) => (s === '[data-mode="selection"]' ? modeSel : null);
    byId.get('mode-chips').querySelectorAll = (s) => (s === '[data-mode]' ? [modePage, modeSel, modeEdit] : []);

    const doc = {
      get activeElement() { return activeElement; },
      set activeElement(el) { activeElement = el; },
      documentElement: { dataset: {} },
      getElementById: (id) => byId.get(id) || null,
      querySelector: (sel) => (sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null),
      querySelectorAll: () => [],
    };

    return { doc, byId, modePage, modeSel, modeEdit };
  }

  it('tracks recoveryContext in popup-store separately from active capture', () => {
    const store = createPopupStore();
    const capture = { ok: true, url: 'https://tab.example/page', title: 'Active Tab' };
    store.setCapture(capture);
    assert.equal(store.getRecoveryContext(), null);

    store.setRecoveryContext({
      jobId: 'j1',
      title: 'Failed Job',
      sourceUrl: 'https://failed.example/article',
    });
    const copy = store.getRecoveryContext();
    copy.sourceUrl = 'https://mutated.example';
    assert.equal(store.getRecoveryContext().sourceUrl, 'https://failed.example/article');
    assert.equal(store.getCapture().url, 'https://tab.example/page');

    const facade = store.createStateFacade();
    assert.equal(facade.recoveryContext.jobId, 'j1');
    store.clearRecoveryContext();
    assert.equal(store.getRecoveryContext(), null);
    assert.equal(store.getCapture().url, 'https://tab.example/page');
  });

  it('preserves failed job URL, language pair, weave settings, and empty-text semantics across tabs, and clears on submit or mode switch', async () => {
    const { doc, byId } = createPopupHarness();
    const submittedBodies = [];
    const pairSwitchCalls = [];

    const optionsByPair = {
      'en-es': {
        default_level: 'B1',
        min_ratio: 0.15,
        max_ratio: 0.75,
        levels: [
          { code: 'auto', name: 'Auto', suggested_ratio: 0.35 },
          { code: 'B1', name: 'Intermediate', suggested_ratio: 0.4 },
        ],
        amounts: [{ label: 'Balanced', ratio: 0.4, note: 'Balanced' }],
        weaves: [
          { code: 'chunk', name: 'Phrases', blurb: 'Chunk', example: '**hola**' },
          { code: 'sentence', name: 'Sentences', blurb: 'Sentence', example: '**buenos días**' },
        ],
      },
      'en-fr': {
        default_level: 'B1',
        min_ratio: 0.15,
        max_ratio: 0.75,
        levels: [
          { code: 'auto', name: 'Auto', suggested_ratio: 0.35 },
          { code: 'B1', name: 'Intermediate', suggested_ratio: 0.4 },
          { code: 'B2', name: 'Upper Intermediate', suggested_ratio: 0.55 },
        ],
        amounts: [{ label: 'Deep', ratio: 0.55, note: 'Deep' }],
        weaves: [
          { code: 'chunk', name: 'Phrases', blurb: 'Chunk', example: '**bonjour**' },
          { code: 'sentence', name: 'Sentences', blurb: 'Sentence', example: '**bonne journée**' },
        ],
      },
    };

    const apiClient = async (endpoint, init = {}) => {
      if (endpoint === '/api/import/pair') {
        const pairId = init.body.active_pair;
        pairSwitchCalls.push(pairId);
        const [b, t] = pairId.split('-');
        const names = { en: 'English', es: 'Spanish', fr: 'French' };
        return {
          ok: true,
          active_pair: pairId,
          language: { base: { code: b, name: names[b] }, target: { code: t, name: names[t] } },
          weave_ready: true,
          options: optionsByPair[pairId],
        };
      }
      if (endpoint === '/api/import/inspect') {
        return {
          ok: true,
          title: 'Active Tab Title',
          words: 180,
          paragraphs: 3,
          lang: 'en',
          plain_text: 'Active tab extracted text.',
          excerpt: 'Active tab excerpt.',
          source_url: 'https://active-tab.example/news',
        };
      }
      if (endpoint === '/api/import/preview') {
        return { description: 'Preview', ratio: init.body?.ratio ?? 0.4 };
      }
      return { ok: true };
    };

    const popup = createPopupController({
      doc,
      win: { matchMedia: () => ({ matches: true }), addEventListener() {} },
      chromeApi: {
        storage: { local: { get: async () => ({}), set: async () => {} } },
        runtime: { sendMessage: async () => ({ ok: true, jobs: [] }) },
      },
      submitImportAndTrackImpl: async ({ body, titleFallback }) => {
        submittedBodies.push({ body, titleFallback });
        return { queued: { job_id: 'queued-1' }, job: { id: 'queued-1', status: 'queued' }, jobs: [] };
      },
    });

    popup.store.setConnection({
      baseUrl: 'http://127.0.0.1:8787',
      api: apiClient,
      status: {
        weave_ready: true,
        mode: 'web',
        active_pair: 'en-es',
        language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
        profiles: [
          { code: 'en', name: 'English' },
          { code: 'es', name: 'Spanish' },
          { code: 'fr', name: 'French' },
        ],
      },
    });
    popup.store.setOptions(optionsByPair['en-es']);
    popup.store.setCapture({
      ok: true,
      url: 'https://active-tab.example/news',
      title: 'Active Tab Title',
      html: '<article><p>Active tab body</p></article>',
      fallbackText: 'Active tab fallback text',
      selectionText: 'Active tab selection text',
      fullCaptured: true,
    });
    popup.store.setInspect({
      ok: true,
      title: 'Active Tab Title',
      plain_text: 'Active tab extracted text.',
    });
    popup.store.setJobs([
      {
        id: 'fail-with-text',
        status: 'failed',
        title: 'Failed French Article',
        language_pair: 'en-fr',
        retry_params: {
          title_hint: 'Failed French Article',
          text: 'Recovered French article body.',
          url: 'https://failed-french.example/story',
          language_pair: 'en-fr',
          level: 'B2',
          ratio: 0.55,
          weave: 'sentence',
        },
      },
      {
        id: 'fail-empty-text',
        status: 'failed',
        title: 'Paywalled URL Only',
        language_pair: 'en-es',
        retry_params: {
          title_hint: 'Paywalled URL Only',
          text: '',
          url: 'https://paywalled.example/locked',
        },
      },
    ]);

    // 1. Switch to Paste on failed job with text from another tab
    const btn1 = {
      dataset: { jobPaste: 'fail-with-text' },
      closest: (sel) => (sel === '[data-job-id]' ? { dataset: { jobId: 'fail-with-text' } } : null),
    };
    await popup.triggerSwitchToPaste(btn1);
    await waitForCondition(() => popup.store.getStatus().active_pair === 'en-fr' && popup.store.getChoice().level === 'B2');

    assert.equal(popup.store.getMode(), 'edit');
    assert.equal(byId.get('clip-title').value, 'Failed French Article');
    assert.equal(byId.get('clip-text').value, 'Recovered French article body.');
    assert.match(byId.get('clip-meta').textContent, /failed-french\.example/);
    assert.doesNotMatch(byId.get('clip-meta').textContent, /active-tab\.example/);
    assert.deepEqual(pairSwitchCalls, ['en-fr']);
    assert.equal(popup.store.getChoice().ratio, 0.55);
    assert.equal(popup.store.getChoice().weave, 'sentence');
    assert.equal(doc.activeElement, byId.get('clip-text'));

    // Submit must attribute source_url to the failed job URL and clear recoveryContext
    await popup.handleSubmit();
    assert.equal(submittedBodies.length, 1);
    assert.equal(submittedBodies[0].body.source_url, 'https://failed-french.example/story');
    assert.equal(submittedBodies[0].body.text, 'Recovered French article body.');
    assert.equal(submittedBodies[0].body.level, 'B2');
    assert.equal(submittedBodies[0].body.ratio, 0.55);
    assert.equal(submittedBodies[0].body.weave, 'sentence');
    assert.equal(popup.store.getRecoveryContext(), null, 'successful submit must clear recoveryContext');

    // 2. Switch to Paste on failed URL job with empty text clears stale #clip-text and does NOT auto-seed active tab text
    byId.get('clip-text').value = 'Old leftover text';
    const btn2 = {
      dataset: { jobPaste: 'fail-empty-text' },
      closest: (sel) => (sel === '[data-job-id]' ? { dataset: { jobId: 'fail-empty-text' } } : null),
    };
    await popup.triggerSwitchToPaste(btn2);
    assert.equal(byId.get('clip-title').value, 'Paywalled URL Only');
    assert.equal(byId.get('clip-text').value, '', 'empty recovered text must clear stale #clip-text without auto-seeding active tab');
    assert.match(byId.get('clip-meta').textContent, /paywalled\.example/);
    assert.ok(popup.store.getRecoveryContext(), 'recoveryContext must be active');

    // 3. Abandon recovery by switching back to Whole page mode
    popup.setMode('page');
    assert.equal(popup.store.getRecoveryContext(), null, 'switching to page mode must clear recoveryContext');
    assert.equal(popup.store.getCapture().url, 'https://active-tab.example/news', 'active tab capture must be preserved');
    await waitForCondition(() => byId.get('clip-title').value === 'Active Tab Title');
    assert.equal(byId.get('clip-text').value, 'Active tab extracted text.');

    // Submitting in page mode uses active tab URL
    await popup.handleSubmit();
    assert.equal(submittedBodies.length, 2);
    assert.equal(submittedBodies[1].body.source_url, 'https://active-tab.example/news');
    popup.stopPopupPolling();
  });
});

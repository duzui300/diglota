import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { targetLabelForJob as uiTargetLabelForJob } from '../../packages/ui/static/js/lib/job-status.js';
import { targetLabelForJob as extTargetLabelForJob } from '../../packages/extension/vendor/job-status.js';
import { createPopupController } from '../../packages/extension/popup.js';
import { ACTIONS } from '../../packages/extension/lib/contracts.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '../..');

const FIVE_PROFILES = [
  { code: 'en', name: 'English' },
  { code: 'es', name: 'Spanish' },
  { code: 'fr', name: 'French' },
  { code: 'ja', name: 'Japanese' },
  { code: 'ko', name: 'Korean' },
];

const BUILTIN_PAIRS = [
  { id: 'en-es', label: 'English → Spanish', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
  { id: 'en-fr', label: 'English → French', base: { code: 'en', name: 'English' }, target: { code: 'fr', name: 'French' } },
  { id: 'ja-ko', label: 'Japanese → Korean', base: { code: 'ja', name: 'Japanese' }, target: { code: 'ko', name: 'Korean' } },
  { id: 'en-ja', label: 'English → Japanese', base: { code: 'en', name: 'English' }, target: { code: 'ja', name: 'Japanese' } },
  { id: 'en-ko', label: 'English → Korean', base: { code: 'en', name: 'English' }, target: { code: 'ko', name: 'Korean' } },
];

function createPopupDomStub() {
  const byId = new Map();
  let activeEl = null;

  const makeEl = (id = '', tag = 'div', extra = {}) => {
    const classes = new Set();
    const attrs = new Map();
    const listeners = new Map();
    const el = {
      id,
      tagName: tag.toUpperCase(),
      hidden: false,
      disabled: false,
      value: '',
      textContent: '',
      innerHTML: '',
      title: '',
      dataset: {},
      focusedCount: 0,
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
      setAttribute(k, v) { attrs.set(k, String(v)); },
      getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
      removeAttribute(k) { attrs.delete(k); },
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      removeEventListener(type, fn) {
        listeners.set(type, (listeners.get(type) || []).filter((f) => f !== fn));
      },
      async trigger(type, event = {}) {
        for (const fn of [...(listeners.get(type) || [])]) {
          await fn({ target: this, ...event });
        }
      },
      focus() {
        this.focusedCount += 1;
        activeEl = this;
      },
      contains(other) { return other === this; },
      closest() { return null; },
      querySelector() { return null; },
      querySelectorAll() { return []; },
      scrollIntoView() {},
      ...extra,
    };
    if (id) byId.set(id, el);
    return el;
  };

  for (const id of [
    'status-pill', 'status-text', 'status-sr', 'btn-theme', 'btn-options',
    'btn-offline-options', 'btn-retry', 'btn-open-app-settings', 'btn-open-library',
    'btn-switch-edit', 'btn-submit', 'offline-panel', 'offline-title', 'offline-desc',
    'llm-warning', 'capture-section', 'weave-section', 'jobs-section', 'jobs-list',
    'jobs-error', 'capture-loading', 'capture-error', 'capture-error-text',
    'capture-ready', 'clip-title', 'clip-meta', 'clip-warnings', 'clip-lang-mismatch',
    'excerpt-box', 'clip-excerpt', 'edit-text-field', 'clip-text', 'weave-controls-host',
    'submit-error', 'mode-chips', 'selection-hint', 'clip-pair-row',
    'live-polite', 'live-assertive',
  ]) {
    makeEl(id);
  }
  makeEl('clip-pair-base', 'select');
  makeEl('clip-pair-target', 'select');
  makeEl('clip-pair-swap', 'button');

  const modePage = makeEl('', 'button', { dataset: { mode: 'page' } });
  const modeSel = makeEl('', 'button', { dataset: { mode: 'selection' } });
  const modeEdit = makeEl('', 'button', { dataset: { mode: 'edit' } });
  byId.get('mode-chips').querySelector = (sel) => (sel === '[data-mode="selection"]' ? modeSel : null);
  byId.get('mode-chips').querySelectorAll = (sel) => (sel === '[data-mode]' ? [modePage, modeSel, modeEdit] : []);

  let switchBtn = null;
  const mismatchBox = byId.get('clip-lang-mismatch');
  Object.defineProperty(mismatchBox, 'innerHTML', {
    get() { return this._html || ''; },
    set(val) {
      this._html = String(val);
      const match = this._html.match(/data-switch-pair="([^"]+)"/);
      switchBtn = match ? makeEl('', 'button', { dataset: { switchPair: match[1] } }) : null;
    },
  });
  mismatchBox.querySelector = (sel) => (sel === '[data-switch-pair]' ? switchBtn : null);
  mismatchBox.contains = (other) => other === mismatchBox || (switchBtn !== null && other === switchBtn);

  const doc = {
    body: makeEl('body', 'body'),
    documentElement: { dataset: {} },
    get activeElement() { return activeEl || this.body; },
    set activeElement(v) { activeEl = v; },
    getElementById: (id) => byId.get(id) || null,
    querySelector: (sel) => (sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null),
    querySelectorAll: () => [],
    _byId: byId,
    _getSwitchBtn: () => switchBtn,
  };
  return doc;
}

describe('Wave 16B Part 1: Import modal live feedback, spinners, and chapter ARIA contracts', () => {
  it('hides every decorative .spinner with aria-hidden="true" across import modal modules', () => {
    for (const rel of [
      'packages/ui/static/js/modals/import-modal.js',
      'packages/ui/static/js/modals/import-preflight.js',
      'packages/ui/static/js/modals/import-file.js',
    ]) {
      const src = fs.readFileSync(path.join(REPO_ROOT, rel), 'utf8');
      const spinners = [...src.matchAll(/<span\b[^>]*class="[^"]*\bspinner\b[^"]*"[^>]*>/g)];
      assert.ok(spinners.length > 0, `Expected at least one .spinner in ${rel}`);
      for (const m of spinners) {
        assert.match(m[0], /aria-hidden="true"/, `Spinner missing aria-hidden="true" in ${rel}: ${m[0]}`);
      }
    }
  });

  it('keeps #import-file-status and #import-chapter-preview as polite status regions and #import-diglot-callout role-free', () => {
    const src = fs.readFileSync(path.join(REPO_ROOT, 'packages/ui/static/js/modals/import-modal.js'), 'utf8');
    assert.match(src, /id="import-file-status"[^>]*role="status"[^>]*aria-live="polite"/);
    assert.match(src, /id="import-chapter-preview"[^>]*role="status"[^>]*aria-live="polite"/);
    assert.match(src, /id="import-chapter"[^>]*aria-describedby="import-chapter-preview"/);
    const calloutLine = src.split('\n').find((ln) => ln.includes('id="import-diglot-callout"')) || '';
    assert.doesNotMatch(calloutLine, /role="status"|role="alert"|aria-live=/);
  });
});

describe('Wave 16B Part 2: Profile-based targetLabelForJob & extension dual pair pickers', () => {
  it('resolves target profile name for unregistered composed pairs in both UI and extension vendor job-status.js', () => {
    for (const fn of [uiTargetLabelForJob, extTargetLabelForJob]) {
      assert.equal(
        fn(
          { language_pair: 'fr-ja', targetLabel: '' },
          {
            pairs: BUILTIN_PAIRS,
            activePair: BUILTIN_PAIRS[0],
            profiles: FIVE_PROFILES,
            fallback: 'Spanish',
          },
        ),
        'Japanese',
      );
      assert.equal(
        fn(
          { result: { language_pair: 'ko-fr' } },
          {
            pairs: BUILTIN_PAIRS,
            activePair: BUILTIN_PAIRS[0],
            profiles: FIVE_PROFILES,
            fallback: 'Spanish',
          },
        ),
        'French',
      );
      // Falls back to job.targetLabel or fallback when profiles do not match
      assert.equal(
        fn(
          { language_pair: 'de-it', targetLabel: 'Italian' },
          { pairs: BUILTIN_PAIRS, profiles: FIVE_PROFILES, fallback: 'Spanish' },
        ),
        'Italian',
      );
      assert.equal(
        fn(
          { language_pair: 'de-it' },
          { pairs: BUILTIN_PAIRS, profiles: FIVE_PROFILES, fallback: 'Spanish' },
        ),
        'Spanish',
      );
    }
  });

  it('populates dual base/target pickers from status.profiles, auto-swaps, swaps, disables during request, and restores on failure', async () => {
    const doc = createPopupDomStub();
    const pairPosts = [];
    let currentPair = {
      id: 'en-es',
      base: { code: 'en', name: 'English' },
      target: { code: 'es', name: 'Spanish' },
    };
    let failNextPairPost = false;
    let releasePairPost = null;

    const statusFor = (pair) => ({
      app: 'diglota',
      mode: 'web',
      weave_ready: true,
      active_pair: pair.id,
      language: pair,
      languages: BUILTIN_PAIRS,
      profiles: FIVE_PROFILES,
    });

    const chromeApi = {
      storage: { local: { get: async () => ({}), set: async () => {} } },
      tabs: { query: async () => [{ id: 1, url: 'https://example.com/a', title: 'Article' }] },
      scripting: {
        executeScript: async () => [{
          result: { ok: true, url: 'https://example.com/a', title: 'Article', html: '<p>Hello</p>', selectionText: '', fallbackText: '' },
        }],
      },
      runtime: {
        openOptionsPage() {},
        sendMessage: async (msg) => {
          if (msg.action === ACTIONS.GET_STATE) return { ok: true, jobs: [], choice: {} };
          if (msg.action === ACTIONS.DISCOVER) {
            return { ok: true, baseUrl: 'http://127.0.0.1:8787', status: statusFor(currentPair) };
          }
          if (msg.action === ACTIONS.POLL_NOW) return { ok: true, jobs: [] };
          return { ok: true };
        },
      },
    };

    const apiClient = async (endpoint, init = {}) => {
      if (endpoint === '/api/import/options') {
        return { default_level: 'B1', levels: [{ code: 'B1', name: 'B1', grammar: '', suggested_ratio: 0.35 }], amounts: [], weaves: [] };
      }
      if (endpoint === '/api/import/preview') {
        return { description: 'Preview', ratio: 0.35 };
      }
      if (endpoint === '/api/import/inspect') {
        return { ok: true, title: 'Article', words: 200, paragraphs: 3, lang: currentPair.base.code, plain_text: 'Hello', excerpt: 'Hello' };
      }
      if (endpoint === '/api/import/pair' && init.method === 'POST') {
        pairPosts.push(init.body.active_pair);
        if (releasePairPost === 'HOLD') {
          await new Promise((resolve) => { releasePairPost = resolve; });
        }
        if (failNextPairPost) {
          failNextPairPost = false;
          throw new Error('Pair switch failed');
        }
        const [b, t] = init.body.active_pair.split('-');
        currentPair = {
          id: init.body.active_pair,
          base: FIVE_PROFILES.find((p) => p.code === b),
          target: FIVE_PROFILES.find((p) => p.code === t),
        };
        return { ok: true };
      }
      if (endpoint === '/api/status') {
        return statusFor(currentPair);
      }
      throw new Error(`Unexpected endpoint: ${endpoint}`);
    };

    const ctrl = createPopupController({
      doc,
      win: { matchMedia: () => ({ matches: false }), addEventListener() {} },
      chromeApi,
      createApiClientImpl: () => apiClient,
    });
    ctrl.bind();
    await ctrl.boot();

    const baseSelect = doc._byId.get('clip-pair-base');
    const targetSelect = doc._byId.get('clip-pair-target');
    const swapBtn = doc._byId.get('clip-pair-swap');
    const row = doc._byId.get('clip-pair-row');

    assert.equal(row.hidden, false);
    assert.equal(baseSelect.value, 'en');
    assert.equal(targetSelect.value, 'es');
    for (const p of FIVE_PROFILES) {
      assert.ok(baseSelect.innerHTML.includes(`value="${p.code}"`), `base missing ${p.code}`);
      assert.ok(targetSelect.innerHTML.includes(`value="${p.code}"`), `target missing ${p.code}`);
    }

    // Selecting a composed pair: es -> fr
    baseSelect.value = 'es';
    await baseSelect.trigger('change');
    // Since base became es === target es, target auto-swapped to previous base (en) -> es-en
    assert.equal(pairPosts.at(-1), 'es-en');
    assert.equal(baseSelect.value, 'es');
    assert.equal(targetSelect.value, 'en');

    // Now set target to fr -> es-fr
    targetSelect.value = 'fr';
    await targetSelect.trigger('change');
    assert.equal(pairPosts.at(-1), 'es-fr');
    assert.equal(baseSelect.value, 'es');
    assert.equal(targetSelect.value, 'fr');

    // Selecting target equal to current base auto-swaps base to previous target -> fr-es
    targetSelect.value = 'es';
    await targetSelect.trigger('change');
    assert.equal(pairPosts.at(-1), 'fr-es');
    assert.equal(baseSelect.value, 'fr');
    assert.equal(targetSelect.value, 'es');

    // Swap button switches fr-es -> es-fr and marks all 3 controls aria-disabled/aria-busy while in-flight
    releasePairPost = 'HOLD';
    swapBtn.focus();
    const swapPromise = swapBtn.trigger('click');
    await Promise.resolve();
    assert.equal(baseSelect.disabled, false);
    assert.equal(targetSelect.disabled, false);
    assert.equal(swapBtn.disabled, false);
    assert.equal(baseSelect.getAttribute('aria-disabled'), 'true');
    assert.equal(targetSelect.getAttribute('aria-disabled'), 'true');
    assert.equal(swapBtn.getAttribute('aria-disabled'), 'true');
    assert.equal(swapBtn.getAttribute('aria-busy'), 'true');
    releasePairPost();
    await swapPromise;
    assert.equal(pairPosts.at(-1), 'es-fr');
    assert.equal(baseSelect.getAttribute('aria-disabled'), null);
    assert.equal(targetSelect.getAttribute('aria-disabled'), null);
    assert.equal(swapBtn.getAttribute('aria-disabled'), null);
    assert.equal(swapBtn.getAttribute('aria-busy'), null);
    assert.equal(doc.activeElement, swapBtn);

    // Failed POST /api/import/pair restores previous active pair selection
    failNextPairPost = true;
    baseSelect.value = 'ko';
    await baseSelect.trigger('change');
    assert.equal(pairPosts.at(-1), 'ko-fr');
    assert.equal(baseSelect.value, 'es');
    assert.equal(targetSelect.value, 'fr');
    assert.equal(doc._byId.get('submit-error').hidden, false);
  });

  it('synthesizes mismatch switch targets from status.profiles for es, fr, ko, and ja when en-ja is active', async () => {
    const doc = createPopupDomStub();
    let detectedLang = 'es';
    const pairPosts = [];
    let currentPair = {
      id: 'en-ja',
      base: { code: 'en', name: 'English' },
      target: { code: 'ja', name: 'Japanese' },
    };

    const statusFor = (pair) => ({
      app: 'diglota',
      mode: 'web',
      weave_ready: true,
      active_pair: pair.id,
      language: pair,
      languages: BUILTIN_PAIRS,
      profiles: FIVE_PROFILES,
    });

    const chromeApi = {
      storage: { local: { get: async () => ({}), set: async () => {} } },
      tabs: { query: async () => [{ id: 1, url: 'https://example.com/a', title: 'Article' }] },
      scripting: {
        executeScript: async () => [{
          result: { ok: true, url: 'https://example.com/a', title: 'Article', html: '<p>Hello</p>', selectionText: '', fallbackText: '' },
        }],
      },
      runtime: {
        openOptionsPage() {},
        sendMessage: async (msg) => {
          if (msg.action === ACTIONS.GET_STATE) return { ok: true, jobs: [], choice: {} };
          if (msg.action === ACTIONS.DISCOVER) {
            return { ok: true, baseUrl: 'http://127.0.0.1:8787', status: statusFor(currentPair) };
          }
          if (msg.action === ACTIONS.POLL_NOW) return { ok: true, jobs: [] };
          return { ok: true };
        },
      },
    };

    const apiClient = async (endpoint, init = {}) => {
      if (endpoint === '/api/import/options') {
        return { default_level: 'B1', levels: [{ code: 'B1', name: 'B1', grammar: '', suggested_ratio: 0.35 }], amounts: [], weaves: [] };
      }
      if (endpoint === '/api/import/preview') return { description: 'Preview', ratio: 0.35 };
      if (endpoint === '/api/import/inspect') {
        return { ok: true, title: 'Article', words: 200, paragraphs: 3, lang: detectedLang, plain_text: 'Hello', excerpt: 'Hello' };
      }
      if (endpoint === '/api/import/pair' && init.method === 'POST') {
        pairPosts.push(init.body.active_pair);
        const [b, t] = init.body.active_pair.split('-');
        currentPair = {
          id: init.body.active_pair,
          base: FIVE_PROFILES.find((p) => p.code === b),
          target: FIVE_PROFILES.find((p) => p.code === t),
        };
        return { ok: true };
      }
      if (endpoint === '/api/status') return statusFor(currentPair);
      throw new Error(`Unexpected endpoint: ${endpoint}`);
    };

    const ctrl = createPopupController({
      doc,
      win: { matchMedia: () => ({ matches: false }), addEventListener() {} },
      chromeApi,
      createApiClientImpl: () => apiClient,
    });
    ctrl.bind();

    for (const [lang, expectedPair, expectedLabel] of [
      ['es', 'es-ja', 'Spanish → Japanese'],
      ['fr', 'fr-ja', 'French → Japanese'],
      ['ko', 'ko-ja', 'Korean → Japanese'],
      ['ja', 'ja-en', 'Japanese → English'],
    ]) {
      detectedLang = lang;
      currentPair = {
        id: 'en-ja',
        base: { code: 'en', name: 'English' },
        target: { code: 'ja', name: 'Japanese' },
      };
      await ctrl.boot();
      const box = doc._byId.get('clip-lang-mismatch');
      assert.equal(box.hidden, false, `Expected mismatch banner for ${lang}`);
      assert.ok(box.innerHTML.includes(`data-switch-pair="${expectedPair}"`), `Expected ${expectedPair} for ${lang}, got: ${box.innerHTML}`);
      assert.ok(box.innerHTML.includes(`Switch to ${expectedLabel}`), `Expected label ${expectedLabel}, got: ${box.innerHTML}`);
    }

    // Clicking the synthesized mismatch button activates ja-en
    await doc._getSwitchBtn().trigger('click');
    assert.equal(pairPosts.at(-1), 'ja-en');
    assert.equal(doc._byId.get('clip-pair-base').value, 'ja');
    assert.equal(doc._byId.get('clip-pair-target').value, 'en');

    // Background job card for unregistered composed pair fr-ja resolves Japanese via profiles
    ctrl.state.jobs = [{
      id: 'job-composed',
      status: 'done',
      title: 'Le Figaro',
      language_pair: 'fr-ja',
      targetLabel: '',
      result: { slug: 'le-figaro', words: 300, target_ratio: 0.3, language_pair: 'fr-ja' },
    }];
    ctrl.renderJobs();
    assert.match(doc._byId.get('jobs-list').innerHTML, /30% Japanese/);
  });
});

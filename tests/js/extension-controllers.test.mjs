import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

import {
  ACTIONS,
  DEFAULT_CHOICE,
  MIN_SELECTION_WORDS,
  STORAGE_KEYS,
  UNSUPPORTED_PROTOCOLS,
  isUnsupportedUrl,
  isWeaveReady,
  pairCodeFromStatus,
  targetLabelFromStatus,
} from '../../packages/extension/lib/contracts.js';
import { submitImportAndTrack } from '../../packages/extension/lib/import-pipeline.js';
import { createServiceWorkerController } from '../../packages/extension/service-worker.js';
import { createPopupController } from '../../packages/extension/popup.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '../..');

function createChromeMock(initialStorage = {}) {
  const store = { ...initialStorage };
  const notifications = [];
  const alarms = new Map();
  let badgeText = '';
  let badgeColor = '';
  const listeners = {
    onInstalled: [],
    onStartup: [],
    onMessage: [],
    onAlarm: [],
    onContextClick: [],
    onNotifClick: [],
  };
  const chromeApi = {
    _store: store,
    _notifications: notifications,
    _alarms: alarms,
    _getBadge: () => ({ text: badgeText, color: badgeColor }),
    _listeners: listeners,
    storage: {
      local: {
        async get(keys) {
          if (Array.isArray(keys)) {
            const out = {};
            for (const k of keys) {
              if (k in store) out[k] = store[k];
            }
            return out;
          }
          if (typeof keys === 'string') {
            return keys in store ? { [keys]: store[keys] } : {};
          }
          return { ...store };
        },
        async set(obj) {
          Object.assign(store, obj);
        },
      },
    },
    action: {
      async setBadgeText({ text }) {
        badgeText = text;
      },
      async setBadgeBackgroundColor({ color }) {
        badgeColor = color;
      },
    },
    alarms: {
      async get(name) {
        return alarms.get(name) || null;
      },
      async create(name, info) {
        alarms.set(name, { name, ...info });
      },
      async clear(name) {
        alarms.delete(name);
      },
      onAlarm: { addListener: (fn) => listeners.onAlarm.push(fn) },
    },
    notifications: {
      async create(id, opts) {
        notifications.push({ id, ...opts });
      },
      async clear() {},
      onClicked: { addListener: (fn) => listeners.onNotifClick.push(fn) },
    },
    contextMenus: {
      removeAll(cb) {
        cb?.();
      },
      create() {},
      onClicked: { addListener: (fn) => listeners.onContextClick.push(fn) },
    },
    tabs: {
      async create(opts) {
        return { id: 1, ...opts };
      },
      async query() {
        return [{ id: 1, url: 'https://example.com/article', title: 'Example' }];
      },
    },
    runtime: {
      id: 'test-ext-id',
      getURL: (p) => `chrome-extension://test-ext-id/${p}`,
      openOptionsPage() {},
      onInstalled: { addListener: (fn) => listeners.onInstalled.push(fn) },
      onStartup: { addListener: (fn) => listeners.onStartup.push(fn) },
      onMessage: { addListener: (fn) => listeners.onMessage.push(fn) },
    },
  };
  return chromeApi;
}

describe('extension lib/contracts.js & capture.js parity', () => {
  it('checks unsupported protocols, weave readiness, and status labels', () => {
    assert.equal(MIN_SELECTION_WORDS, 120);
    assert.equal(DEFAULT_CHOICE.weave, 'chunk');
    assert.equal(STORAGE_KEYS.jobs, 'diglota.jobs');
    assert.equal(ACTIONS.TRACK_JOB, 'trackJob');

    assert.equal(isUnsupportedUrl('chrome://extensions'), true);
    assert.equal(isUnsupportedUrl('vivaldi://settings'), true);
    assert.equal(isUnsupportedUrl('https://example.com/story'), false);
    assert.equal(isUnsupportedUrl(''), false);

    assert.equal(isWeaveReady({ weave_ready: true }), true);
    assert.equal(isWeaveReady({ llm: { weave: { ready: true } } }), true);
    assert.equal(isWeaveReady({ llm: { ready: false } }), false);

    assert.equal(targetLabelFromStatus({ language: { target: { name: 'Spanish' } } }), 'Spanish');
    assert.equal(targetLabelFromStatus({}), 'target language');
    assert.equal(
      pairCodeFromStatus({ language: { base: { code: 'en' }, target: { code: 'es' } } }),
      'EN → ES',
    );
    assert.equal(pairCodeFromStatus({ active_pair: 'en-fr' }), 'EN-FR');
  });

  it('keeps capture.js classic non-module and in exact 11-protocol parity with contracts.js', () => {
    const capturePath = path.join(REPO_ROOT, 'packages/extension/capture.js');
    const src = fs.readFileSync(capturePath, 'utf8');
    assert.equal(/^\s*(?:import|export)\b/m.test(src), false, 'capture.js must remain a classic non-module script');

    const sandbox = {
      globalThis: {},
      TextEncoder,
      URL,
      module: { exports: {} },
    };
    sandbox.globalThis = sandbox;
    const exported = vm.runInNewContext(src, sandbox, { filename: 'capture.js' });

    assert.equal(UNSUPPORTED_PROTOCOLS.size, 11);
    assert.deepEqual([...exported.UNSUPPORTED_PROTOCOLS].sort(), [...UNSUPPORTED_PROTOCOLS].sort());
    assert.equal(typeof exported.cloneHeadNode, 'function');
    assert.equal(typeof exported.cloneJsonLdScript, 'function');
    assert.equal(typeof exported.cloneBodyElement, 'function');
    assert.equal(typeof exported.resolveShadowChildren, 'function');
    assert.equal(typeof exported.stripRubyAnnotations, 'function');

    // Test unified stripRubyAnnotations on a plain childNodes tree
    const tree = {
      nodeType: 1,
      tagName: 'RUBY',
      childNodes: [
        { nodeType: 3, nodeValue: '東京' },
        { nodeType: 1, tagName: 'RP', childNodes: [] },
        { nodeType: 1, tagName: 'RT', childNodes: [] },
        { nodeType: 1, tagName: 'RP', childNodes: [] },
      ],
    };
    exported.stripRubyAnnotations(tree);
    assert.equal(tree.childNodes.length, 1);
    assert.equal(tree.childNodes[0].nodeValue, '東京');
  });
});

describe('extension lib/import-pipeline.js', () => {
  it('submits import, tracks initial stub, and enriches with GET /api/jobs/:id', async () => {
    const apiCalls = [];
    const trackedCalls = [];
    const jobUpdates = [];

    const apiClient = async (url, opts) => {
      apiCalls.push({ url, opts });
      if (url === '/api/import') {
        return { job_id: 'job-42', status: 'queued' };
      }
      if (url === '/api/jobs/job-42') {
        return { id: 'job-42', status: 'running', title: 'Enriched Title' };
      }
      throw new Error(`Unexpected url: ${url}`);
    };

    const result = await submitImportAndTrack({
      apiClient,
      body: { text: 'Hello world', title_hint: 'Hint Title' },
      activePair: 'en-es',
      baseUrl: 'http://127.0.0.1:8787',
      targetLabel: 'Spanish',
      trackJob: async (job, opts) => {
        trackedCalls.push({ job: { ...job }, opts });
        return [job];
      },
      onJobsUpdate: (jobs) => jobUpdates.push(jobs.map((j) => `${j.id}:${j.status}`)),
    });

    assert.equal(result.queued.job_id, 'job-42');
    assert.equal(result.job.status, 'running');
    assert.equal(result.job.title, 'Enriched Title');
    assert.equal(apiCalls.length, 2);
    assert.equal(trackedCalls.length, 2);
    assert.deepEqual(jobUpdates, [['job-42:queued'], ['job-42:running']]);
  });

  it('gracefully returns queued stub when enrichment fails', async () => {
    const apiClient = async (url) => {
      if (url === '/api/import') return { job_id: 'job-99', status: 'queued' };
      throw new Error('network blip');
    };

    const result = await submitImportAndTrack({
      apiClient,
      body: { text: 'Fallback text' },
      titleFallback: 'Fallback Title',
      trackJob: async (job) => [job],
    });

    assert.equal(result.job.id, 'job-99');
    assert.equal(result.job.status, 'queued');
    assert.equal(result.job.title, 'Fallback Title');
    assert.equal(result.jobs.length, 1);
  });
});

describe('extension service-worker.js createServiceWorkerController', () => {
  it('routes supported actions and rejects removed saveServerUrl action', async () => {
    const chromeApi = createChromeMock();
    const ctrl = createServiceWorkerController({
      chromeApi,
      discoverServerImpl: async () => ({
        ok: true,
        baseUrl: 'http://127.0.0.1:8787',
        status: { weave_ready: true },
      }),
    });

    const initialState = await ctrl.handleAction({ action: ACTIONS.GET_STATE });
    assert.equal(initialState.ok, true);
    assert.deepEqual(initialState.jobs, []);
    assert.equal(initialState.choice.weave, 'chunk');

    const saved = await ctrl.handleAction({
      action: ACTIONS.SAVE_CHOICE,
      choice: { level: 'B1', weave: 'sentence' },
    });
    assert.equal(saved.ok, true);
    const updatedState = await ctrl.handleAction({ action: ACTIONS.GET_STATE });
    assert.equal(updatedState.choice.level, 'B1');
    assert.equal(updatedState.choice.weave, 'sentence');

    const tracked = await ctrl.handleAction({
      action: ACTIONS.TRACK_JOB,
      job: { id: 'j1', status: 'running', title: 'Story' },
      baseUrl: 'http://127.0.0.1:8787',
      targetLabel: 'Spanish',
    });
    assert.equal(tracked.ok, true);
    assert.equal(tracked.jobs.length, 1);
    assert.equal(tracked.jobs[0].id, 'j1');

    const dismissed = await ctrl.handleAction({ action: ACTIONS.DISMISS_JOB, jobId: 'j1' });
    assert.equal(dismissed.ok, true);
    assert.equal(dismissed.jobs.length, 0);

    const unknown = await ctrl.handleAction({ action: 'saveServerUrl', url: 'http://localhost:8787' });
    assert.equal(unknown.ok, false);
    assert.equal(unknown.error, 'Unknown action: saveServerUrl');
  });
});

describe('extension popup.js createPopupController', () => {
  function createFakePopupDoc() {
    const elements = new Map();
    const makeEl = (id, extra = {}) => {
      const classes = new Set();
      const el = {
        id,
        hidden: false,
        disabled: false,
        textContent: '',
        innerHTML: '',
        value: '',
        title: '',
        dataset: {},
        children: [],
        classList: {
          toggle(name, force) {
            if (force === undefined) {
              if (classes.has(name)) classes.delete(name);
              else classes.add(name);
            } else if (force) {
              classes.add(name);
            } else {
              classes.delete(name);
            }
          },
          contains: (name) => classes.has(name),
        },
        setAttribute(k, v) {
          this[`attr:${k}`] = v;
        },
        removeAttribute(k) {
          delete this[`attr:${k}`];
        },
        addEventListener() {},
        querySelector() {
          return null;
        },
        querySelectorAll() {
          return [];
        },
        contains() {
          return false;
        },
        scrollIntoView() {},
        focus() {},
        ...extra,
      };
      elements.set(`#${id}`, el);
      return el;
    };

    for (const id of [
      'btn-theme',
      'status-pill',
      'status-text',
      'status-sr',
      'llm-warning',
      'btn-submit',
      'submit-error',
      'offline-panel',
      'offline-title',
      'offline-desc',
      'capture-section',
      'weave-section',
      'weave-controls-host',
      'jobs-section',
      'jobs-list',
      'clip-title',
      'clip-text',
      'clip-meta',
      'mode-chips',
    ]) {
      makeEl(id);
    }

    return {
      activeElement: null,
      documentElement: { dataset: {} },
      querySelector: (sel) => elements.get(sel) || null,
      querySelectorAll: () => [],
      _elements: elements,
    };
  }

  it('isolates state per controller instance and handles offline boot cleanly', async () => {
    const doc1 = createFakePopupDoc();
    const doc2 = createFakePopupDoc();
    const chrome1 = createChromeMock();
    chrome1.runtime.sendMessage = async (msg) => {
      if (msg.action === ACTIONS.GET_STATE) return { ok: true, jobs: [], choice: { level: 'B2' } };
      if (msg.action === ACTIONS.DISCOVER) return { ok: false, error: 'Server offline' };
      return { ok: true };
    };
    const chrome2 = createChromeMock();
    chrome2.runtime.sendMessage = async () => ({ ok: true });

    const ctrl1 = createPopupController({ doc: doc1, win: {}, chromeApi: chrome1 });
    const ctrl2 = createPopupController({ doc: doc2, win: {}, chromeApi: chrome2 });

    await ctrl1.boot();
    assert.equal(ctrl1.state.choice.level, 'B2');
    assert.equal(ctrl2.state.choice.level, 'auto');
    assert.equal(doc1._elements.get('#offline-panel').hidden, false);
    assert.equal(doc1._elements.get('#capture-section').hidden, true);
    assert.equal(doc1._elements.get('#status-text').textContent, 'Offline');
  });

  it('delegates handleSubmit through submitImportAndTrackImpl in edit mode', async () => {
    const doc = createFakePopupDoc();
    doc._elements.get('#clip-title').value = 'My Article';
    doc._elements.get('#clip-text').value = 'Some edited article prose to weave.';
    const chromeApi = createChromeMock();
    chromeApi.runtime.sendMessage = async () => ({ ok: true, jobs: [] });

    let capturedArgs = null;
    const ctrl = createPopupController({
      doc,
      win: {},
      chromeApi,
      submitImportAndTrackImpl: async (args) => {
        capturedArgs = args;
        args.onJobsUpdate?.([{ id: 'j-edit', status: 'queued', title: 'My Article' }]);
        return { queued: { job_id: 'j-edit' }, job: { id: 'j-edit', status: 'queued' }, jobs: [] };
      },
    });
    ctrl.state.api = async () => ({});
    ctrl.state.baseUrl = 'http://127.0.0.1:8787';
    ctrl.state.status = { weave_ready: true, active_pair: 'en-es', language: { target: { name: 'Spanish' } } };
    ctrl.state.mode = 'edit';

    await ctrl.handleSubmit();
    assert.equal(capturedArgs.body.text, 'Some edited article prose to weave.');
    assert.equal(capturedArgs.body.title_hint, 'My Article');
    assert.equal(capturedArgs.targetLabel, 'Spanish');
    assert.equal(doc._elements.get('#btn-submit').textContent, 'Queued in Diglota');
    assert.equal(ctrl.state.jobs.length, 1);
  });
});

describe('Wave 20E: probeServer, context-menu ruby/truncation, CJK Edit mode, lazy capture & consolidated pair switch', () => {
  it('sends GET /api/status as a CORS simple request without X-Diglota-Request', async () => {
    const { probeServer } = await import('../../packages/extension/lib/server.js');
    let capturedInit = null;
    const res = await probeServer('http://127.0.0.1:8787', {
      fetchImpl: async (_url, init) => {
        capturedInit = init;
        return { ok: true, status: 200, json: async () => ({ app: 'diglota', mode: 'web' }) };
      },
    });
    assert.equal(res.ok, true);
    assert.equal(capturedInit.method, 'GET');
    assert.equal(capturedInit.headers, undefined, 'probeServer must not send custom headers that trigger CORS preflight');
  });

  it('strips <rt>/<rp> ruby nodes in context-menu selection and appends truncation notice to notifications', async () => {
    const {
      MENU_PAGE,
      MENU_SELECTION,
      createContextMenuWeaveHandler,
      readRubyStrippedSelection,
    } = await import('../../packages/extension/lib/sw-context-menu.js');
    const { MAX_TEXT_CHARS } = await import('../../packages/extension/lib/payload.js');

    // 1. Test readRubyStrippedSelection directly with ruby DOM nodes
    const origWin = globalThis.window;
    const origDoc = globalThis.document;
    try {
      const rtNode = { tagName: 'RT', removed: false, remove() { this.removed = true; } };
      const rpNode = { tagName: 'RP', removed: false, remove() { this.removed = true; } };
      const fakeContainer = {
        appended: [],
        appendChild(frag) { this.appended.push(frag); },
        querySelectorAll(sel) {
          assert.equal(sel, 'rt, rp');
          return [rtNode, rpNode];
        },
        get innerText() {
          return rtNode.removed && rpNode.removed ? '東京に行く' : '東京(とうきょう)に行く';
        },
      };
      globalThis.document = { createElement: () => fakeContainer };
      globalThis.window = {
        getSelection: () => ({
          rangeCount: 1,
          getRangeAt: () => ({ cloneContents: () => ({ ok: true }) }),
          toString: () => '東京(とうきょう)に行く',
        }),
      };
      assert.equal(readRubyStrippedSelection(), '東京に行く');

      // 2. Fallback to sel.toString() when rangeCount is 0
      globalThis.window = {
        getSelection: () => ({ rangeCount: 0, toString: () => 'Fallback selection text' }),
      };
      assert.equal(readRubyStrippedSelection(), 'Fallback selection text');
    } finally {
      globalThis.window = origWin;
      globalThis.document = origDoc;
    }

    // 3. Context-menu selection fallback to info.selectionText + truncation notice on oversized text
    const notifications = [];
    const chromeApi = createChromeMock();
    chromeApi.scripting = {
      executeScript: async ({ files }) => {
        if (files) {
          return [{
            result: {
              ok: true,
              url: 'https://example.com/big',
              title: 'Big Page',
              html: '<article><p>Content</p></article>',
              fallbackText: '',
              truncated: true,
            },
          }];
        }
        throw new Error('blocked');
      },
    };
    const jobsManager = {
      discoverCurrentServer: async () => ({ ok: true, baseUrl: 'http://127.0.0.1:8787', status: { weave_ready: true } }),
      getSavedChoice: async () => ({ level: 'auto', ratio: null, weave: 'chunk' }),
      notify: async (id, title, message) => notifications.push({ id, title, message }),
      trackJob: async (job) => [job],
    };
    const handler = createContextMenuWeaveHandler({
      chromeApi,
      jobsManager,
      submitImportAndTrackImpl: async ({ body }) => ({
        queued: { job_id: 'j-1' },
        job: { id: 'j-1', status: 'running', title: body.title_hint || 'Current page' },
        jobs: [],
      }),
    });

    await handler(
      { menuItemId: MENU_SELECTION, selectionText: `${'word '.repeat(130)}${'x'.repeat(MAX_TEXT_CHARS)}` },
      { id: 7, url: 'https://example.com/ja', title: 'Japanese Essay' },
    );
    assert.match(notifications.at(-1).message, /truncated due to length/i);

    await handler(
      { menuItemId: MENU_PAGE },
      { id: 7, url: 'https://example.com/big', title: 'Big Page' },
    );
    assert.match(notifications.at(-1).message, /truncated due to length/i);
  });

  it('uses countSelectionWords in Edit mode, skips capture.js in selection mode, and consolidates pair switches', async () => {
    const { MAX_TEXT_CHARS } = await import('../../packages/extension/lib/payload.js');
    const byId = new Map();
    const makeEl = (id, extra = {}) => {
      const listeners = new Map();
      const classes = new Set();
      const el = {
        id,
        hidden: false,
        disabled: false,
        value: '',
        textContent: '',
        innerHTML: '',
        dataset: {},
        classList: {
          toggle(c, f) { if (f) classes.add(c); else classes.delete(c); },
          contains: (c) => classes.has(c),
        },
        setAttribute() {},
        removeAttribute() {},
        addEventListener(t, fn) {
          if (!listeners.has(t)) listeners.set(t, []);
          listeners.get(t).push(fn);
        },
        async trigger(t, e = {}) {
          for (const fn of listeners.get(t) || []) await fn({ target: el, ...e });
        },
        focus() { doc.activeElement = el; },
        contains: (other) => other === el,
        closest: () => null,
        querySelector: () => null,
        querySelectorAll: () => [],
        scrollIntoView() {},
        ...extra,
      };
      if (id) byId.set(id, el);
      return el;
    };

    for (const id of [
      'btn-theme', 'status-pill', 'status-text', 'status-sr', 'llm-warning',
      'btn-submit', 'submit-error', 'offline-panel', 'offline-title', 'offline-desc',
      'capture-section', 'weave-section', 'weave-controls-host', 'jobs-section', 'jobs-list',
      'capture-loading', 'capture-error', 'capture-error-text', 'capture-ready',
      'clip-title', 'clip-meta', 'clip-warnings', 'clip-lang-mismatch',
      'excerpt-box', 'clip-excerpt', 'edit-text-field', 'clip-text',
      'mode-chips', 'selection-hint', 'clip-pair-row',
      'clip-pair-base', 'clip-pair-target', 'clip-pair-swap',
    ]) makeEl(id);

    const modePage = makeEl('', { dataset: { mode: 'page' } });
    const modeSel = makeEl('', { dataset: { mode: 'selection' } });
    const modeEdit = makeEl('', { dataset: { mode: 'edit' } });
    byId.get('mode-chips').querySelector = (s) => (s === '[data-mode="selection"]' ? modeSel : null);
    byId.get('mode-chips').querySelectorAll = (s) => (s === '[data-mode]' ? [modePage, modeSel, modeEdit] : []);

    const doc = {
      activeElement: null,
      documentElement: { dataset: {} },
      querySelector: (sel) => (sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null),
      querySelectorAll: () => [],
    };

    const scriptCalls = [];
    const apiCalls = [];
    const chromeApi = createChromeMock();
    chromeApi.scripting = {
      executeScript: async (args) => {
        scriptCalls.push(args);
        if (args.files) {
          return [{
            result: {
              ok: true,
              url: 'https://example.com/article',
              title: 'Article',
              html: '<article><p>Full HTML</p></article>',
              selectionText: 'word '.repeat(130).trim(),
              selectionCharCount: 650,
              fallbackText: '',
              truncated: true,
            },
          }];
        }
        return [{
          result: {
            ok: true,
            url: 'https://example.com/article',
            title: 'Article',
            html: '',
            selectionText: 'word '.repeat(130).trim(),
            selectionCharCount: 650,
            fallbackText: '',
            truncated: false,
            fullCaptured: false,
          },
        }];
      },
    };
    chromeApi.runtime.sendMessage = async (msg) => {
      if (msg.action === ACTIONS.GET_STATE) return { ok: true, jobs: [], choice: { level: 'B1', ratio: 0.35, weave: 'chunk' } };
      if (msg.action === ACTIONS.DISCOVER) {
        return {
          ok: true,
          baseUrl: 'http://127.0.0.1:8787',
          status: {
            app: 'diglota',
            mode: 'web',
            weave_ready: true,
            active_pair: 'en-es',
            language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
            profiles: [
              { code: 'en', name: 'English' },
              { code: 'es', name: 'Spanish' },
              { code: 'ja', name: 'Japanese' },
            ],
          },
        };
      }
      if (msg.action === ACTIONS.POLL_NOW) return { ok: true, jobs: [] };
      return { ok: true };
    };

    let releaseInspect = null;
    const apiClient = async (endpoint, init = {}) => {
      apiCalls.push({ endpoint, method: init.method || 'GET', body: init.body });
      if (endpoint === '/api/import/options') {
        return { default_level: 'B1', levels: [{ code: 'B1', name: 'B1', grammar: '', suggested_ratio: 0.35 }], amounts: [], weaves: [] };
      }
      if (endpoint === '/api/import/preview') {
        return { description: 'Initial preview', ratio: 0.35 };
      }
      if (endpoint === '/api/import/inspect') {
        if (releaseInspect === 'HOLD') {
          await new Promise((resolve) => { releaseInspect = resolve; });
        }
        return { ok: true, title: 'Article', words: 130, paragraphs: 2, lang: 'en', plain_text: 'Body text', excerpt: 'Body' };
      }
      if (endpoint === '/api/import/pair') {
        const [b, t] = init.body.active_pair.split('-');
        const names = { en: 'English', es: 'Spanish', ja: 'Japanese' };
        return {
          ok: true,
          active_pair: init.body.active_pair,
          language: { base: { code: b, name: names[b] }, target: { code: t, name: names[t] } },
          weave_ready: true,
          options: { default_level: 'B1', levels: [{ code: 'B1', name: 'B1', grammar: '', suggested_ratio: 0.35 }], amounts: [], weaves: [] },
          preview: { level: 'B1', ratio: 0.35, weave: 'chunk', weave_name: 'Mixed', description: `Consolidated ${init.body.active_pair}` },
        };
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

    // 1. Two-phase lazy capture: valid selection skips capture.js injection
    assert.equal(ctrl.state.mode, 'selection');
    assert.equal(scriptCalls.length, 1);
    assert.equal(typeof scriptCalls[0].func, 'function');
    assert.equal(scriptCalls[0].files, undefined);

    // 2. Switching to page mode lazily injects capture.js and surfaces capture.truncated warning
    ctrl.setMode('page');
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(scriptCalls.length, 2);
    assert.deepEqual(scriptCalls[1].files, ['capture.js']);
    assert.equal(byId.get('clip-warnings').hidden, false);
    assert.match(byId.get('clip-warnings').innerHTML, /very large/i);

    // 3. Target-only pair switch (en-es -> en-ja): 1 HTTP request, zero /api/status, /options, /preview, /inspect
    apiCalls.length = 0;
    byId.get('clip-pair-target').value = 'ja';
    await byId.get('clip-pair-target').trigger('change');
    assert.deepEqual(apiCalls.map((c) => c.endpoint), ['/api/import/pair']);
    assert.equal(byId.get('status-text').textContent, 'EN → JA · web');

    // 4. Base-language pair switch (en-ja -> ja-en): unlocks pair controls immediately while inspect is in-flight
    apiCalls.length = 0;
    releaseInspect = 'HOLD';
    await ctrl.handleSwapPair();
    assert.equal(byId.get('clip-pair-base').disabled, false, 'pair controls must unlock before inspect finishes');
    assert.equal(byId.get('clip-pair-target').disabled, false);
    assert.equal(byId.get('clip-pair-swap').disabled, false);
    assert.deepEqual(apiCalls.map((c) => c.endpoint), ['/api/import/pair', '/api/import/inspect']);
    releaseInspect();
    await new Promise((r) => setTimeout(r, 10));

    // 5. Edit mode CJK word counting on mode entry and input + text-cap truncation warning
    const clipText = byId.get('clip-text');
    clipText.value = '日本語の長い文章をスペースなしで入力したときの単語数を正しく数えます。';
    ctrl.setMode('edit');
    assert.match(byId.get('clip-meta').textContent, /^17 words \(edited\)/);

    clipText.value = '这是一段没有空格的中文测试文章用来验证编辑模式下的字数统计是否正确。';
    await clipText.trigger('input');
    assert.match(byId.get('clip-meta').textContent, /^16 words \(edited\)/);

    clipText.value = 'a'.repeat(MAX_TEXT_CHARS + 10);
    await clipText.trigger('input');
    assert.equal(byId.get('clip-warnings').hidden, false);
    assert.match(byId.get('clip-warnings').innerHTML, /480,000/);

    clipText.value = '   ';
    await clipText.trigger('input');
    assert.match(byId.get('clip-meta').textContent, /^0 words \(edited\)/);
    assert.equal(byId.get('clip-warnings').hidden, true);
  });
});

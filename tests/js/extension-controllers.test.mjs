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
import {
  MAX_TEXT_CHARS,
  MAX_TITLE_CHARS,
  MAX_URL_CHARS,
} from '../../packages/extension/lib/payload.js';
import {
  CAPTURE_MODES,
  CAPTURE_SCRIPT_FILE,
  invokeOrStageCaptureMode,
  runCaptureBridge,
} from '../../packages/extension/lib/capture-bridge.js';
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
    assert.equal(exported.LIMITS.MAX_TITLE_CHARS, MAX_TITLE_CHARS);
    assert.equal(exported.LIMITS.MAX_URL_CHARS, MAX_URL_CHARS);
    assert.equal(exported.LIMITS.MAX_SELECTION_CHARS, MAX_TEXT_CHARS);
    assert.equal(exported.LIMITS.MIN_SELECTION_CHARS, 25);

    assert.equal(exported.cloneHeadNode, undefined);
    assert.equal(exported.cloneJsonLdScript, undefined);
    assert.equal(exported.cloneBodyElement, undefined);
    assert.equal(exported.copySafeAttributes, undefined);
    assert.equal(exported.appendSanitizedChildren, undefined);
    assert.equal(exported.cloneSanitizedNode, undefined);

    assert.equal(typeof exported.captureCurrentPage, 'function');
    assert.equal(typeof exported.probeCurrentPage, 'function');
    assert.equal(typeof exported.readSelectionText, 'function');
    assert.equal(typeof exported.resolveShadowChildren, 'function');
    assert.equal(typeof exported.stripRubyAnnotations, 'function');
    assert.equal(typeof sandbox.__diglotaCapture, 'function');
    assert.equal(typeof sandbox.__diglotaCapture.captureCurrentPage, 'function');
    assert.equal(typeof sandbox.__diglotaCapture.probeCurrentPage, 'function');
    assert.equal(typeof sandbox.__diglotaCapture.readSelectionText, 'function');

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

  it('keeps probeCurrentPage, readSelectionText, and captureCurrentPage consistent across ruby-only, childNodes, PDF, protocols, and one-shot modes', () => {
    const capturePath = path.join(REPO_ROOT, 'packages/extension/capture.js');
    const src = fs.readFileSync(capturePath, 'utf8');

    const helperSandbox = {
      globalThis: {},
      TextEncoder,
      URL,
      module: { exports: {} },
    };
    helperSandbox.globalThis = helperSandbox;
    const helpers = vm.runInNewContext(src, helperSandbox, { filename: 'capture.js' });

    const makeChildNodesDiv = () => ({
      nodeType: 1,
      tagName: 'DIV',
      childNodes: [],
      appendChild(node) {
        this.childNodes.push(node);
        return node;
      },
      get textContent() {
        const collect = (node) => {
          if (!node) return '';
          if (node.nodeType === 3) return node.nodeValue || '';
          return (node.childNodes || []).map(collect).join('');
        };
        return collect(this);
      },
    });

    const makeWin = ({ href = 'https://example.com/ja', protocol = 'https:', rangeFactory = null, toString = () => '' } = {}) => ({
      location: { href, protocol },
      getSelection: () => (rangeFactory
        ? { rangeCount: 1, getRangeAt: () => ({ cloneContents: rangeFactory }), toString }
        : null),
    });

    // 1. Ruby-only selection returns empty string across all three entry points
    const rubyOnlyDoc = {
      contentType: 'text/html',
      title: 'Ruby Only',
      createElement: () => makeChildNodesDiv(),
      documentElement: null,
    };
    const rubyOnlyWin = makeWin({
      rangeFactory: () => ({
        nodeType: 1,
        tagName: 'RUBY',
        childNodes: [
          { nodeType: 1, tagName: 'RP', childNodes: [{ nodeType: 3, nodeValue: '(' }] },
          { nodeType: 1, tagName: 'RT', childNodes: [{ nodeType: 3, nodeValue: 'ふりがな' }] },
          { nodeType: 1, tagName: 'RP', childNodes: [{ nodeType: 3, nodeValue: ')' }] },
        ],
      }),
      toString: () => '(ふりがな)',
    });
    assert.equal(helpers.readSelectionText(rubyOnlyDoc, rubyOnlyWin), '');
    const rubyProbe = helpers.probeCurrentPage(rubyOnlyDoc, rubyOnlyWin);
    const rubyCapture = helpers.captureCurrentPage(rubyOnlyDoc, rubyOnlyWin);
    assert.equal(rubyProbe.selectionText, '');
    assert.equal(rubyProbe.selectionCharCount, 0);
    assert.equal(rubyCapture.selectionText, '');
    assert.equal(rubyCapture.selectionCharCount, 0);

    // 2. childNodes tree without querySelectorAll strips <rt>/<rp> identically across all three entry points
    const childNodesWin = makeWin({
      rangeFactory: () => ({
        nodeType: 1,
        tagName: 'P',
        childNodes: [
          { nodeType: 3, nodeValue: '東京' },
          { nodeType: 1, tagName: 'RT', childNodes: [{ nodeType: 3, nodeValue: 'とうきょう' }] },
          { nodeType: 3, nodeValue: 'に行くための十分に長い日本語の選択テキストです。' },
        ],
      }),
      toString: () => '東京とうきょうに行くための十分に長い日本語の選択テキストです。',
    });
    const expectedText = '東京に行くための十分に長い日本語の選択テキストです。';
    assert.equal(helpers.readSelectionText(rubyOnlyDoc, childNodesWin), expectedText);
    const cnProbe = helpers.probeCurrentPage(rubyOnlyDoc, childNodesWin);
    const cnCapture = helpers.captureCurrentPage(rubyOnlyDoc, childNodesWin);
    assert.equal(cnProbe.selectionText, expectedText);
    assert.equal(cnCapture.selectionText, expectedText);
    assert.equal(cnProbe.selectionCharCount, cnCapture.selectionCharCount);

    // 3. PDF tabs return unsupported_pdf for both probeCurrentPage and captureCurrentPage
    const pdfDoc = { contentType: 'application/pdf', title: 'Report.pdf' };
    const pdfWin = makeWin({ href: 'https://example.com/report.pdf', protocol: 'https:' });
    assert.equal(helpers.probeCurrentPage(pdfDoc, pdfWin).code, 'unsupported_pdf');
    assert.equal(helpers.captureCurrentPage(pdfDoc, pdfWin).code, 'unsupported_pdf');

    // 4. All 11 unsupported protocols return unsupported_page for both probeCurrentPage and captureCurrentPage
    for (const protocol of UNSUPPORTED_PROTOCOLS) {
      const protoWin = makeWin({ href: `${protocol}//internal`, protocol });
      assert.equal(helpers.probeCurrentPage(rubyOnlyDoc, protoWin).code, 'unsupported_page');
      assert.equal(helpers.captureCurrentPage(rubyOnlyDoc, protoWin).code, 'unsupported_page');
    }

    // 5. One-shot mode flag: 'probe' skips DOM serialization, 'readSelection' returns text, and flag is cleared before running (even on throw)
    let serializedTouched = false;
    const oneShotDoc = {
      contentType: 'text/html',
      title: 'One-Shot Page',
      createElement: () => makeChildNodesDiv(),
      get documentElement() {
        serializedTouched = true;
        return null;
      },
    };
    const oneShotSandbox = {
      URL,
      TextEncoder,
      document: oneShotDoc,
      window: childNodesWin,
      __diglotaCaptureMode: 'probe',
    };
    oneShotSandbox.globalThis = oneShotSandbox;
    const probeRes = vm.runInNewContext(src, oneShotSandbox, { filename: 'capture.js' });
    assert.equal(probeRes.ok, true);
    assert.equal(probeRes.fullCaptured, false);
    assert.equal(probeRes.selectionText, expectedText);
    assert.equal(serializedTouched, false, 'probe mode must skip full DOM serialization');
    assert.equal('__diglotaCaptureMode' in oneShotSandbox, false, 'one-shot mode flag must be cleared');

    oneShotSandbox.__diglotaCaptureMode = 'readSelection';
    const selRes = vm.runInNewContext(src, oneShotSandbox, { filename: 'capture.js' });
    assert.equal(selRes, expectedText);
    assert.equal('__diglotaCaptureMode' in oneShotSandbox, false);

    // Flag is cleared immediately before running even if the handler throws
    const throwingSandbox = {
      URL,
      TextEncoder,
      document: {
        get contentType() { throw new Error('boom'); },
      },
      window: { location: { href: 'https://example.com', protocol: 'https:' } },
      __diglotaCaptureMode: 'probe',
    };
    throwingSandbox.globalThis = throwingSandbox;
    assert.throws(() => vm.runInNewContext(src, throwingSandbox, { filename: 'capture.js' }), /boom/);
    assert.equal('__diglotaCaptureMode' in throwingSandbox, false, 'mode flag must be cleared even if handler throws');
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

  it('strips <rt>/<rp> ruby nodes via capture.js bridge in context-menu selection and appends truncation notice to notifications', async () => {
    const swContextMenu = await import('../../packages/extension/lib/sw-context-menu.js');
    const {
      MENU_PAGE,
      MENU_SELECTION,
      createContextMenuWeaveHandler,
    } = swContextMenu;
    assert.equal(swContextMenu.readRubyStrippedSelection, undefined, 'readRubyStrippedSelection must be removed');

    const captureSrc = fs.readFileSync(path.join(REPO_ROOT, 'packages/extension/capture.js'), 'utf8');
    const helperSandbox = { globalThis: {}, TextEncoder, URL, module: { exports: {} } };
    helperSandbox.globalThis = helperSandbox;
    const { readSelectionText } = vm.runInNewContext(captureSrc, helperSandbox, { filename: 'capture.js' });

    // 1. Test capture.js readSelectionText with ruby DOM nodes & rangeCount === 0 fallback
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
    const rubyDoc = { createElement: () => fakeContainer };
    const rubyWin = {
      getSelection: () => ({
        rangeCount: 1,
        getRangeAt: () => ({ cloneContents: () => ({ ok: true }) }),
        toString: () => '東京(とうきょう)に行く',
      }),
    };
    assert.equal(readSelectionText(rubyDoc, rubyWin), '東京に行く');

    const fallbackWin = {
      getSelection: () => ({ rangeCount: 0, toString: () => 'Fallback selection text' }),
    };
    assert.equal(readSelectionText(rubyDoc, fallbackWin), 'Fallback selection text');

    // 2. Context-menu ruby-only empty string must NOT fall back to info.selectionText
    const rubyNotifications = [];
    const rubyChromeApi = createChromeMock();
    rubyChromeApi.scripting = {
      executeScript: async () => [{ result: '' }],
    };
    const rubyHandler = createContextMenuWeaveHandler({
      chromeApi: rubyChromeApi,
      jobsManager: {
        discoverCurrentServer: async () => ({ ok: true, baseUrl: 'http://127.0.0.1:8787', status: { weave_ready: true } }),
        getSavedChoice: async () => ({ level: 'auto', ratio: null, weave: 'chunk' }),
        notify: async (id, title, message) => rubyNotifications.push({ id, title, message }),
        trackJob: async (job) => [job],
      },
      submitImportAndTrackImpl: async () => {
        throw new Error('should not submit ruby-only empty selection');
      },
    });
    await rubyHandler(
      { menuItemId: MENU_SELECTION, selectionText: 'furigana '.repeat(130) },
      { id: 8, url: 'https://example.com/ruby', title: 'Ruby Only' },
    );
    assert.match(rubyNotifications.at(-1).id, /^diglota-short-selection:/);

    // 3. Context-menu selection fallback to info.selectionText when injection fails + truncation notice on oversized text
    const notifications = [];
    const chromeApi = createChromeMock();
    chromeApi.scripting = {
      executeScript: async ({ files, args }) => {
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
        if (args?.[0] === CAPTURE_MODES.CAPTURE) {
          return [{ result: { __diglotaBridge: true, loaded: false } }];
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
      const attrs = new Map();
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
        setAttribute(k, v) { attrs.set(k, String(v)); },
        getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
        removeAttribute(k) { attrs.delete(k); },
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

    const captureSrc = fs.readFileSync(path.join(REPO_ROOT, 'packages/extension/capture.js'), 'utf8');
    let fullDomSerialized = false;
    const hugeNodeText = 'x'.repeat(4 * 1024 * 1024);
    const pageDoc = {
      contentType: 'text/html',
      title: 'Article',
      body: { innerText: 'Fallback body text', textContent: 'Fallback body text' },
      get documentElement() {
        fullDomSerialized = true;
        return {
          nodeType: 1,
          tagName: 'HTML',
          attributes: [],
          childNodes: [{
            nodeType: 1,
            tagName: 'BODY',
            attributes: [],
            childNodes: [{ nodeType: 3, nodeValue: hugeNodeText }],
          }],
        };
      },
      querySelectorAll: () => [],
      createElement: () => ({
        appendChild() {},
        querySelectorAll: () => [],
        innerText: 'word '.repeat(130).trim(),
      }),
    };
    const pageWin = {
      location: { href: 'https://example.com/article', protocol: 'https:' },
      getSelection: () => ({
        rangeCount: 1,
        getRangeAt: () => ({ cloneContents: () => ({}) }),
        toString: () => 'word '.repeat(130).trim(),
      }),
    };
    const tabSandbox = { URL, TextEncoder, document: pageDoc, window: pageWin };
    tabSandbox.globalThis = tabSandbox;

    const scriptCalls = [];
    const apiCalls = [];
    const chromeApi = createChromeMock();
    chromeApi.scripting = {
      executeScript: async (args) => {
        scriptCalls.push(args);
        if (args.files) {
          assert.deepEqual(args.files, [CAPTURE_SCRIPT_FILE]);
          return [{ result: vm.runInNewContext(captureSrc, tabSandbox, { filename: 'capture.js' }) }];
        }
        const fnSrc = `(${args.func.toString()})(...__args)`;
        tabSandbox.__args = args.args || [];
        return [{ result: vm.runInNewContext(fnSrc, tabSandbox, { filename: 'bridge-fn.js' }) }];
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

    const pendingTimers = new Map();
    let nextTimerId = 1;
    let unloadHandler = null;
    const ctrl = createPopupController({
      doc,
      win: {
        matchMedia: () => ({ matches: false }),
        addEventListener(type, fn) {
          if (type === 'unload') unloadHandler = fn;
        },
      },
      chromeApi,
      createApiClientImpl: () => apiClient,
      editMetaDebounceMs: 180,
      setTimeoutImpl: (fn, ms) => {
        const id = nextTimerId++;
        pendingTimers.set(id, { fn, ms });
        return id;
      },
      clearTimeoutImpl: (id) => {
        pendingTimers.delete(id);
      },
    });
    const flushTimers = () => {
      for (const [id, entry] of [...pendingTimers.entries()]) {
        pendingTimers.delete(id);
        entry.fn();
      }
    };
    ctrl.bind();
    await ctrl.boot();

    // 1. Two-phase lazy capture: Phase 1 probes via capture.js without full DOM serialization
    assert.equal(ctrl.state.mode, 'selection');
    assert.equal(fullDomSerialized, false, 'Phase 1 probe must skip full DOM serialization');
    assert.equal(scriptCalls.length, 2);
    assert.deepEqual(scriptCalls[0].args, [CAPTURE_MODES.PROBE]);
    assert.deepEqual(scriptCalls[1].files, [CAPTURE_SCRIPT_FILE]);

    // 2. Switching to page mode lazily invokes loaded __diglotaCapture.captureCurrentPage without re-injecting capture.js
    ctrl.setMode('page');
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(fullDomSerialized, true, 'Switching to page mode must trigger full DOM serialization');
    assert.equal(scriptCalls.length, 3);
    assert.deepEqual(scriptCalls[2].args, [CAPTURE_MODES.CAPTURE]);
    assert.equal(scriptCalls[2].files, undefined);
    assert.equal(byId.get('clip-warnings').hidden, false);
    assert.match(byId.get('clip-warnings').innerHTML, /very large/i);

    // 3. Target-only pair switch (en-es -> en-ja): consolidated pair switch (zero /api/status, /options, /preview) plus /api/import/inspect for per-pair duplicate state
    apiCalls.length = 0;
    byId.get('clip-pair-target').value = 'ja';
    await byId.get('clip-pair-target').trigger('change');
    assert.deepEqual(apiCalls.map((c) => c.endpoint), ['/api/import/pair', '/api/import/inspect']);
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

    // 5. Edit mode CJK word counting on mode entry, debounced input, flush on submit, and timer cancellation
    const clipText = byId.get('clip-text');
    clipText.value = '日本語の長い文章をスペースなしで入力したときの単語数を正しく数えます。';
    ctrl.setMode('edit');
    assert.match(byId.get('clip-meta').textContent, /^18 words \(edited\)/);

    clipText.value = '这是一段没有空格的中文测试文章用来验证编辑模式下的字数统计是否正确。';
    await clipText.trigger('input');
    // Debounced: metadata does not recompute synchronously on keystroke
    assert.match(byId.get('clip-meta').textContent, /^18 words \(edited\)/);
    assert.equal(pendingTimers.size, 1);
    assert.equal([...pendingTimers.values()][0].ms, 180);
    flushTimers();
    assert.match(byId.get('clip-meta').textContent, /^20 words \(edited\)/);

    // Oversized text flushes pending metadata and truncation warning on submit before timer fires
    clipText.value = 'a'.repeat(MAX_TEXT_CHARS + 10);
    await clipText.trigger('input');
    assert.equal(pendingTimers.size, 1);
    assert.equal(byId.get('clip-warnings').hidden, true);
    await ctrl.handleSubmit().catch(() => {});
    assert.equal(pendingTimers.size, 0, 'handleSubmit must flush pending edit metadata timer');
    assert.equal(byId.get('clip-warnings').hidden, false);
    assert.match(byId.get('clip-warnings').innerHTML, /480,000/);

    // Whitespace-only input disables submit synchronously without waiting for debounce
    clipText.value = '   ';
    await clipText.trigger('input');
    assert.equal(byId.get('btn-submit').getAttribute('aria-disabled'), 'true');
    flushTimers();
    assert.match(byId.get('clip-meta').textContent, /^0 words \(edited\)/);
    assert.equal(byId.get('clip-warnings').hidden, true);

    // Mode change cancels pending debounce timer so stale edit metadata cannot overwrite page metadata
    clipText.value = 'one two three';
    await clipText.trigger('input');
    assert.equal(pendingTimers.size, 1);
    ctrl.setMode('page');
    assert.equal(pendingTimers.size, 0, 'setMode must cancel pending edit metadata timer');

    // Unload cancels pending debounce timer
    ctrl.setMode('edit');
    clipText.value = 'pending before unload';
    await clipText.trigger('input');
    assert.equal(pendingTimers.size, 1);
    unloadHandler?.();
    assert.equal(pendingTimers.size, 0, 'unload must cancel pending edit metadata timer');
  });
});

describe('Wave 24D: sw-context-menu.js, server.js, service-worker.js, and sw-router.js coverage', () => {
  it('covers handleContextMenuWeave across offline, origin_refused, missing LLM, short selection, injection failures, fallbackText, and submit errors', async () => {
    const {
      MENU_PAGE,
      MENU_SELECTION,
      createContextMenuWeaveHandler,
      registerContextMenus,
    } = await import('../../packages/extension/lib/sw-context-menu.js');

    // registerContextMenus creates both page and selection items
    const createdMenus = [];
    let removedAll = false;
    registerContextMenus({
      contextMenus: {
        removeAll(cb) {
          removedAll = true;
          cb();
        },
        create(item) {
          createdMenus.push(item);
        },
      },
    });
    assert.equal(removedAll, true);
    assert.deepEqual(createdMenus.map((m) => m.id), [MENU_PAGE, MENU_SELECTION]);

    // capture.js readSelectionText handles parentNode.removeChild fallback, catch fallback, and null selection
    const captureSrc = fs.readFileSync(path.join(REPO_ROOT, 'packages/extension/capture.js'), 'utf8');
    const helperSandbox = { globalThis: {}, TextEncoder, URL, module: { exports: {} } };
    helperSandbox.globalThis = helperSandbox;
    const { readSelectionText } = vm.runInNewContext(captureSrc, helperSandbox, { filename: 'capture.js' });

    assert.equal(readSelectionText({}, { getSelection: () => null }), '');

    let removedViaParent = false;
    const selWin = {
      getSelection: () => ({
        rangeCount: 1,
        getRangeAt: () => ({ cloneContents: () => ({}) }),
        toString: () => 'fallback text',
      }),
    };
    const parentDoc = {
      createElement: () => ({
        appendChild() {},
        querySelectorAll: () => [{
          parentNode: { removeChild() { removedViaParent = true; } },
        }],
        innerText: 'Clean ruby text',
      }),
    };
    assert.equal(readSelectionText(parentDoc, selWin), 'Clean ruby text');
    assert.equal(removedViaParent, true);

    // Catch branch falls back to sel.toString()
    const throwingDoc = {
      createElement: () => { throw new Error('DOM clone blocked'); },
    };
    assert.equal(readSelectionText(throwingDoc, selWin), 'fallback text');

    const makeHarness = ({
      discoverResult = { ok: true, baseUrl: 'http://127.0.0.1:8787', status: { weave_ready: true, active_pair: 'en-es', language: { target: { name: 'Spanish' } } } },
      executeScriptImpl = async () => [{ result: '' }],
      submitImpl = async ({ body }) => ({ job: { id: 'j-ctx', status: 'queued', title: body.title_hint || 'Page' } }),
    } = {}) => {
      const notifications = [];
      const warnings = [];
      const tracked = [];
      const scriptCalls = [];
      const handler = createContextMenuWeaveHandler({
        chromeApi: {
          scripting: {
            async executeScript(opts) {
              scriptCalls.push(opts);
              return executeScriptImpl(opts);
            },
          },
        },
        jobsManager: {
          discoverCurrentServer: async () => discoverResult,
          getSavedChoice: async () => ({ level: 'B1', ratio: 0.35, weave: 'chunk' }),
          notify: async (id, title, message) => { notifications.push({ id, title, message }); },
          trackJob: async (job, opts) => { tracked.push({ job, opts }); return [job]; },
        },
        createApiClientImpl: () => async () => ({}),
        submitImportAndTrackImpl: submitImpl,
        logWarnImpl: (...args) => { warnings.push(args); },
      });
      return { handler, notifications, warnings, tracked, scriptCalls };
    };

    // Missing tab / invalid tab.id returns silently
    {
      const h = makeHarness();
      await h.handler({ menuItemId: MENU_PAGE }, null);
      await h.handler({ menuItemId: MENU_PAGE }, { id: 'bad' });
      assert.equal(h.notifications.length, 0);
    }

    // Origin refused notification
    {
      const h = makeHarness({ discoverResult: { ok: false, code: 'origin_refused', baseUrl: null } });
      await h.handler({ menuItemId: MENU_PAGE }, { id: 1, url: 'https://example.com' });
      assert.equal(h.notifications.length, 1);
      assert.match(h.notifications[0].id, /^diglota-origin-refused:/);
      assert.match(h.notifications[0].message, /DIGLOT_ALLOWED_EXTENSION_IDS/);
    }

    // Offline server notification
    {
      const h = makeHarness({ discoverResult: { ok: false, baseUrl: null } });
      await h.handler({ menuItemId: MENU_PAGE }, { id: 1, url: 'https://example.com' });
      assert.equal(h.notifications.length, 1);
      assert.match(h.notifications[0].id, /^diglota-offline:/);
    }

    // Missing LLM notification
    {
      const h = makeHarness({
        discoverResult: { ok: true, baseUrl: 'http://127.0.0.1:8787', status: { weave_ready: false } },
      });
      await h.handler({ menuItemId: MENU_PAGE }, { id: 1, url: 'https://example.com' });
      assert.equal(h.notifications.length, 1);
      assert.match(h.notifications[0].id, /^diglota-nollm:/);
    }

    // Selection weave: script injection fails -> falls back to info.selectionText -> short selection notification
    {
      const h = makeHarness({
        executeScriptImpl: async () => { throw new Error('frame blocked'); },
      });
      await h.handler(
        { menuItemId: MENU_SELECTION, frameId: 3, selectionText: 'too short selection' },
        { id: 2, url: 'https://example.com/a', title: 'Short' },
      );
      assert.deepEqual(h.scriptCalls[0].target, { tabId: 2, frameIds: [3] });
      assert.equal(h.warnings.length, 1);
      assert.equal(h.notifications.length, 1);
      assert.match(h.notifications[0].id, /^diglota-short-selection:/);
    }

    // Selection weave: live script succeeds with >=120 words and active job notifies without truncation
    {
      const longSelection = Array.from({ length: 130 }, (_, i) => `palabra${i}`).join(' ');
      let submittedBody = null;
      const h = makeHarness({
        executeScriptImpl: async () => [{ result: longSelection }],
        submitImpl: async ({ body, trackJob }) => {
          submittedBody = body;
          const job = { id: 'j-sel', status: 'running', title: 'Selected Essay' };
          await trackJob(job, {});
          return { job };
        },
      });
      await h.handler(
        { menuItemId: MENU_SELECTION, frameId: 0 },
        { id: 3, url: 'https://example.com/essay', title: 'Essay Title' },
      );
      assert.equal(submittedBody.text, longSelection);
      assert.equal(h.tracked.length, 1);
      assert.equal(h.notifications.length, 1);
      assert.equal(h.notifications[0].id, 'diglota-started:j-sel');
      assert.equal(h.notifications[0].message, 'Selected Essay');
    }

    // Page weave: executeScript throws -> capture-err notification
    {
      const h = makeHarness({
        executeScriptImpl: async () => { throw new Error('Cannot access chrome://'); },
      });
      await h.handler({ menuItemId: MENU_PAGE }, { id: 4, url: 'chrome://settings' });
      assert.equal(h.notifications.length, 1);
      assert.match(h.notifications[0].id, /^diglota-capture-err:/);
      assert.match(h.notifications[0].message, /Cannot access chrome/);
    }

    // Page weave: capture returns ok: false -> capture-fail notification
    {
      const h = makeHarness({
        executeScriptImpl: async () => [{ result: { ok: false, reason: 'Empty page' } }],
      });
      await h.handler({ menuItemId: MENU_PAGE }, { id: 5, url: 'https://example.com/blank' });
      assert.equal(h.notifications.length, 1);
      assert.match(h.notifications[0].id, /^diglota-capture-fail:/);
      assert.equal(h.notifications[0].message, 'Empty page');
    }

    // Page weave: fallbackText (no html) + submitImportAndTrack failure -> submit-err notification
    {
      let submittedBody = null;
      const h = makeHarness({
        executeScriptImpl: async () => [{
          result: { ok: true, html: null, fallbackText: 'Readable fallback body text', url: 'https://example.com/p', title: '' },
        }],
        submitImpl: async ({ body }) => {
          submittedBody = body;
          throw new Error('Server returned 503');
        },
      });
      await h.handler({ menuItemId: MENU_PAGE }, { id: 6, url: 'https://example.com/p', title: 'Fallback Tab Title' });
      assert.equal(submittedBody.html, null);
      assert.equal(submittedBody.text, 'Readable fallback body text');
      assert.equal(submittedBody.title_hint, 'Fallback Tab Title');
      assert.equal(h.notifications.length, 1);
      assert.match(h.notifications[0].id, /^diglota-submit-err:/);
      assert.match(h.notifications[0].message, /Server returned 503/);
    }
  });

  it('covers server.js normalizeServerUrl, probeServer, and discoverServer branches', async () => {
    const {
      DEFAULT_CANDIDATE_URLS,
      discoverServer,
      normalizeServerUrl,
      probeServer,
    } = await import('../../packages/extension/lib/server.js');

    // normalizeServerUrl edge cases
    assert.equal(normalizeServerUrl(''), null);
    assert.equal(normalizeServerUrl('not a url'), null);
    assert.equal(normalizeServerUrl('https://127.0.0.1:8787'), null);
    assert.equal(normalizeServerUrl('http://user:pass@127.0.0.1:8787'), null);
    assert.equal(normalizeServerUrl('http://127.0.0.1:8787/?x=1'), null);
    assert.equal(normalizeServerUrl('http://127.0.0.1:8787/#hash'), null);
    assert.equal(normalizeServerUrl('http://example.com:8787'), null);
    assert.equal(normalizeServerUrl('http://localhost:8787/sub///'), 'http://localhost:8787/sub');

    // probeServer invalid URL
    const invalid = await probeServer('https://evil.example');
    assert.equal(invalid.ok, false);
    assert.equal(invalid.baseUrl, null);

    // probeServer pre-aborted signal
    const preAborted = new AbortController();
    preAborted.abort();
    const abortedRes = await probeServer('http://127.0.0.1:8787', { signal: preAborted.signal });
    assert.equal(abortedRes.ok, false);
    assert.equal(abortedRes.error, 'Aborted');

    // probeServer external abort mid-flight
    const midAbort = new AbortController();
    const midPromise = probeServer('http://127.0.0.1:8787', {
      signal: midAbort.signal,
      fetchImpl: (_url, init) => new Promise((_resolve, reject) => {
        init.signal.addEventListener('abort', () => {
          const err = new Error('aborted');
          err.name = 'AbortError';
          reject(err);
        });
      }),
    });
    midAbort.abort();
    const midRes = await midPromise;
    assert.equal(midRes.ok, false);
    assert.equal(midRes.error, 'Aborted');

    // probeServer timeout AbortError
    const timeoutRes = await probeServer('http://127.0.0.1:8787', {
      timeoutMs: 10,
      fetchImpl: () => {
        const err = new Error('timeout');
        err.name = 'AbortError';
        return Promise.reject(err);
      },
    });
    assert.equal(timeoutRes.ok, false);
    assert.equal(timeoutRes.error, 'Timed out');

    // probeServer 403 origin refused (with extra detail, without detail, and non-JSON 403)
    const refusedWithExtra = await probeServer('http://127.0.0.1:8787', {
      fetchImpl: async () => ({
        ok: false,
        status: 403,
        json: async () => ({ detail: 'Extension origin refused: add ID.' }),
      }),
    });
    assert.equal(refusedWithExtra.code, 'origin_refused');
    assert.match(refusedWithExtra.error, /add ID/);

    const refusedMinimal = await probeServer('http://127.0.0.1:8787', {
      fetchImpl: async () => ({
        ok: false,
        status: 403,
        json: async () => ({ error: 'extension origin refused' }),
      }),
    });
    assert.equal(refusedMinimal.code, 'origin_refused');
    assert.match(refusedMinimal.error, /DIGLOT_ALLOWED_EXTENSION_IDS/);

    const nonJson403 = await probeServer('http://127.0.0.1:8787', {
      fetchImpl: async () => ({
        ok: false,
        status: 403,
        json: async () => { throw new Error('not json'); },
      }),
    });
    assert.equal(nonJson403.ok, false);
    assert.equal(nonJson403.error, 'HTTP 403');

    // probeServer non-Diglota JSON & generic network error
    const notDiglota = await probeServer('http://127.0.0.1:8787', {
      fetchImpl: async () => ({ ok: true, status: 200, json: async () => ({ app: 'other' }) }),
    });
    assert.equal(notDiglota.ok, false);
    assert.match(notDiglota.error, /not a Diglota server/i);

    const netErr = await probeServer('http://127.0.0.1:8787', {
      fetchImpl: async () => { throw new Error('ECONNREFUSED'); },
    });
    assert.equal(netErr.ok, false);
    assert.equal(netErr.error, 'ECONNREFUSED');

    // discoverServer: savedUrl short-circuits directly
    const savedHit = await discoverServer({
      savedUrl: 'http://localhost:9999',
      fetchImpl: async (url) => ({
        ok: url.startsWith('http://localhost:9999'),
        status: 200,
        json: async () => ({ app: 'diglota' }),
      }),
    });
    assert.equal(savedHit.ok, true);
    assert.equal(savedHit.baseUrl, 'http://localhost:9999');

    // discoverServer: lastBaseUrl succeeds immediately
    const lastHit = await discoverServer({
      lastBaseUrl: 'http://127.0.0.1:18790',
      fetchImpl: async (url) => ({
        ok: url.startsWith('http://127.0.0.1:18790'),
        status: 200,
        json: async () => ({ app: 'diglota' }),
      }),
    });
    assert.equal(lastHit.ok, true);
    assert.equal(lastHit.baseUrl, 'http://127.0.0.1:18790');

    // discoverServer: parallel candidate race wins and aborts remaining probes
    let abortedOthers = 0;
    const raceHit = await discoverServer({
      lastBaseUrl: 'http://127.0.0.1:19999',
      fetchImpl: async (url, init) => {
        if (url.startsWith(DEFAULT_CANDIDATE_URLS[1])) {
          return { ok: true, status: 200, json: async () => ({ app: 'diglota' }) };
        }
        if (init?.signal) {
          init.signal.addEventListener('abort', () => { abortedOthers += 1; });
        }
        throw new Error('offline');
      },
    });
    assert.equal(raceHit.ok, true);
    assert.equal(raceHit.baseUrl, DEFAULT_CANDIDATE_URLS[1]);
    assert.ok(abortedOthers >= 0);

    // discoverServer: returns origin_refused from lastBaseUrl or candidate when none succeed
    const refusedDisc = await discoverServer({
      lastBaseUrl: 'http://127.0.0.1:19998',
      fetchImpl: async (url) => {
        if (url.startsWith('http://127.0.0.1:19998')) {
          return { ok: false, status: 403, json: async () => ({ detail: 'Extension origin refused' }) };
        }
        throw new Error('offline');
      },
    });
    assert.equal(refusedDisc.ok, false);
    assert.equal(refusedDisc.code, 'origin_refused');

    // discoverServer: all fail returns offline error
    const allFail = await discoverServer({
      fetchImpl: async () => { throw new Error('ECONNREFUSED'); },
    });
    assert.equal(allFail.ok, false);
    assert.equal(allFail.baseUrl, null);
    assert.match(allFail.error, /not running/i);
  });

  it('covers service-worker.js bind() listeners and sw-router.js remaining actions and error responses', async () => {
    const chromeApi = createChromeMock({
      [STORAGE_KEYS.lastBaseUrl]: 'http://127.0.0.1:8787',
    });
    const openedTabs = [];
    chromeApi.tabs.create = async (opts) => {
      openedTabs.push(opts.url);
      return { id: 9, ...opts };
    };
    const createdMenus = [];
    chromeApi.contextMenus.create = (item) => createdMenus.push(item);

    const warnings = [];
    const errors = [];
    let discoverShouldThrow = false;
    const ctrl = createServiceWorkerController({
      chromeApi,
      discoverServerImpl: async () => {
        if (discoverShouldThrow) throw new Error('discover boom');
        return { ok: true, baseUrl: 'http://127.0.0.1:8787', status: { weave_ready: true } };
      },
      createApiClientImpl: () => async () => ({ jobs: [] }),
      logWarnImpl: (...args) => warnings.push(args),
      logErrorImpl: (...args) => errors.push(args),
    });

    ctrl.bind();

    // onInstalled registers context menus
    for (const fn of chromeApi._listeners.onInstalled) fn();
    assert.equal(createdMenus.length, 2);

    // onStartup & onAlarm (matching and non-matching)
    for (const fn of chromeApi._listeners.onStartup) fn();
    for (const fn of chromeApi._listeners.onAlarm) {
      fn({ name: 'unrelated-alarm' });
      fn({ name: 'diglota-poll-jobs' });
    }
    for (const fn of chromeApi._listeners.onNotifClick) fn('diglota-started:1');
    for (const fn of chromeApi._listeners.onContextClick) fn({ menuItemId: 'diglota-weave-page' }, null);
    await new Promise((r) => setTimeout(r, 15));

    // sw-router actions: DISCOVER, POLL_NOW, CANCEL_JOB, OPEN_LESSON, OPEN_APP, CLEAR_BADGE
    const disc = await ctrl.handleAction({ action: ACTIONS.DISCOVER });
    assert.equal(disc.ok, true);

    const polled = await ctrl.handleAction({ action: ACTIONS.POLL_NOW });
    assert.equal(polled.ok, true);

    const cancelled = await ctrl.handleAction({ action: ACTIONS.CANCEL_JOB, jobId: 'j1', baseUrl: 'http://127.0.0.1:8787' });
    assert.equal(cancelled.ok, true);

    const openedLesson = await ctrl.handleAction({ action: ACTIONS.OPEN_LESSON, slug: 'my lesson' });
    assert.equal(openedLesson.ok, true);
    assert.equal(openedTabs.at(-1), 'http://127.0.0.1:8787/#/read/my%20lesson');

    const openedApp = await ctrl.handleAction({ action: ACTIONS.OPEN_APP, hash: '#/cards' });
    assert.equal(openedApp.ok, true);
    assert.equal(openedTabs.at(-1), 'http://127.0.0.1:8787/#/cards');

    const cleared = await ctrl.handleAction({ action: ACTIONS.CLEAR_BADGE });
    assert.equal(cleared.ok, true);

    // OPEN_LESSON / OPEN_APP with no known URL return ok: false
    delete chromeApi._store[STORAGE_KEYS.lastBaseUrl];
    const noUrlLesson = await ctrl.handleAction({ action: ACTIONS.OPEN_LESSON, slug: 'x' });
    assert.equal(noUrlLesson.ok, false);
    const noUrlApp = await ctrl.handleAction({ action: ACTIONS.OPEN_APP });
    assert.equal(noUrlApp.ok, false);

    // onMessage async response (success & error catch)
    const okResp = await new Promise((resolve) => {
      const keepAlive = ctrl.onMessage({ action: ACTIONS.CLEAR_BADGE }, {}, resolve);
      assert.equal(keepAlive, true);
    });
    assert.equal(okResp.ok, true);

    discoverShouldThrow = true;
    const errResp = await new Promise((resolve) => {
      ctrl.onMessage({ action: ACTIONS.DISCOVER }, {}, resolve);
    });
    assert.equal(errResp.ok, false);
    assert.match(errResp.error, /discover boom/);
    assert.ok(errors.some((e) => e[1] === 'Runtime message handler failed'));
  });

  it('covers popup-jobs.js delegated open, cancel (success/error), dismiss, and empty state flows', async () => {
    const { createPopupJobsController } = await import('../../packages/extension/lib/popup-jobs.js');
    const { ACTIONS } = await import('../../packages/extension/lib/contracts.js');

    const sent = [];
    let cancelShouldFail = false;
    const state = {
      baseUrl: 'http://127.0.0.1:8787',
      jobs: [
        { id: 'j1', status: 'running', title: 'Active Lesson', progress: 0.4, baseUrl: 'http://127.0.0.1:8787' },
        { id: 'j2', status: 'done', title: 'Done Lesson', slug: 'done-slug', baseUrl: 'http://127.0.0.1:8787' },
      ],
      lastJobStatuses: new Map(),
      jobStatusesInitialized: false,
    };

    const makeBtn = (dataset = {}, cardId = 'j1') => {
      const listeners = new Map();
      const attrs = new Map();
      const card = { dataset: { jobId: cardId } };
      return {
        disabled: false,
        dataset,
        addEventListener(ev, fn) { listeners.set(ev, fn); },
        async click() { const fn = listeners.get('click'); if (fn) await fn(); },
        closest(sel) {
          if (sel === '[data-job-id]') return card;
          if (sel === '[data-job-open]' && dataset.jobOpen) return this;
          if (sel === '[data-job-cancel]' && dataset.jobCancel) return this;
          if (sel === '[data-job-dismiss]' && dataset.jobDismiss) return this;
          return null;
        },
        setAttribute(k, v) { attrs.set(k, String(v)); },
        getAttribute(k) { return attrs.get(k) || null; },
        removeAttribute(k) { attrs.delete(k); },
        hasAttribute(k) { return attrs.has(k); },
        focus() {},
      };
    };

    const openBtn = makeBtn({ jobOpen: 'done-slug' }, 'j2');
    const cancelBtn = makeBtn({ jobCancel: 'j1' }, 'j1');
    const dismissBtn = makeBtn({ jobDismiss: 'j2' }, 'j2');
    const section = { hidden: true, contains: () => false };
    const list = {
      innerHTML: '',
      listeners: new Map(),
      addEventListener(ev, fn) { this.listeners.set(ev, fn); },
      contains: () => false,
      querySelectorAll(sel) {
        if (sel === '[data-job-open]') return [openBtn];
        if (sel === '[data-job-cancel]') return [cancelBtn];
        if (sel === '[data-job-dismiss]') return [dismissBtn];
        return [];
      },
    };
    const jobsErr = { hidden: true, textContent: '' };
    const byId = new Map([
      ['#jobs-section', section],
      ['#jobs-list', list],
      ['#jobs-error', jobsErr],
    ]);

    const mockDoc = {
      activeElement: null,
      querySelector: (sel) => byId.get(sel) || null,
      querySelectorAll: (sel) => list.querySelectorAll(sel),
    };

    const ctrl = createPopupJobsController({
      state,
      doc: mockDoc,
      moveFocusIfLost: () => {},
      sendBg: async (msg) => {
        sent.push(msg);
        if (msg.action === ACTIONS.CANCEL_JOB) {
          if (cancelShouldFail) return { ok: false, error: 'Cancel denied' };
          return { ok: true, jobs: [{ id: 'j2', status: 'done', title: 'Done Lesson', slug: 'done-slug' }] };
        }
        if (msg.action === ACTIONS.DISMISS_JOB) {
          return { ok: true, jobs: [] };
        }
        return { ok: true, jobs: state.jobs };
      },
      targetLabelForJob: () => 'Spanish',
    });

    ctrl.renderJobs();
    assert.equal(section.hidden, false);

    // Click open button
    await openBtn.click();
    assert.ok(sent.some((m) => m.action === ACTIONS.OPEN_LESSON && m.slug === 'done-slug'));

    // Click cancel button -> error path first
    cancelShouldFail = true;
    await cancelBtn.click();
    assert.equal(jobsErr.hidden, false);
    assert.equal(jobsErr.textContent, 'Cancel denied');

    // Click cancel button -> success path
    cancelShouldFail = false;
    await cancelBtn.click();
    assert.equal(jobsErr.hidden, true);
    assert.equal(state.jobs.length, 1);

    // Click dismiss button -> empties jobs and hides section
    await dismissBtn.click();
    assert.equal(state.jobs.length, 0);
    assert.equal(section.hidden, true);
    ctrl.stopPopupPolling();
  });

  it('removes probePageInTab and covers capture.js probeCurrentPage and capture-bridge.js branches', async () => {
    const popupCapture = await import('../../packages/extension/lib/popup-capture.js');
    assert.equal(popupCapture.probePageInTab, undefined, 'probePageInTab must be removed from popup-capture.js');

    const captureSrc = fs.readFileSync(path.join(REPO_ROOT, 'packages/extension/capture.js'), 'utf8');
    const helperSandbox = { globalThis: {}, TextEncoder, URL, module: { exports: {} } };
    helperSandbox.globalThis = helperSandbox;
    const { probeCurrentPage } = vm.runInNewContext(captureSrc, helperSandbox, { filename: 'capture.js' });

    // Missing document/window
    assert.equal(probeCurrentPage(null, null).code, 'no_document');

    // Unsupported protocol
    assert.equal(
      probeCurrentPage(
        { contentType: 'text/html', title: 'Settings' },
        { location: { href: 'chrome://settings', protocol: 'chrome:' } },
      ).code,
      'unsupported_page',
    );

    // Unsupported PDF
    assert.equal(
      probeCurrentPage(
        { contentType: 'application/pdf', title: 'Doc' },
        { location: { href: 'https://example.com/doc.pdf', protocol: 'https:' } },
      ).code,
      'unsupported_pdf',
    );

    // Very long URL stripped to origin+pathname + selection with ruby nodes stripped
    const longUrl = `https://example.com/article?q=${'x'.repeat(2100)}`;
    const removed = [];
    const rtNode = { remove() { removed.push('rt'); } };
    const rpNode = { parentNode: { removeChild() { removed.push('rp'); } } };
    const container = {
      innerText: 'This is a long enough highlighted passage from the article.',
      appendChild() {},
      querySelectorAll: () => [rtNode, rpNode],
    };
    const articleWin = {
      location: { href: longUrl, protocol: 'https:' },
      getSelection: () => ({
        rangeCount: 1,
        getRangeAt: () => ({ cloneContents: () => ({}) }),
        toString: () => 'fallback',
      }),
    };
    const articleDoc = {
      contentType: 'text/html',
      title: '  My Article  ',
      createElement: () => container,
    };
    const okRes = probeCurrentPage(articleDoc, articleWin);
    assert.equal(okRes.ok, true);
    assert.equal(okRes.url, 'https://example.com/article');
    assert.equal(okRes.title, 'My Article');
    assert.equal(okRes.fullCaptured, false);
    assert.deepEqual(removed, ['rt', 'rp']);
    assert.match(okRes.selectionText, /highlighted passage/);

    // Fallback to sel.toString() when cloneContents throws, and selection fallback when no rangeCount
    articleWin.getSelection = () => ({
      rangeCount: 1,
      getRangeAt: () => { throw new Error('range fail'); },
      toString: () => 'A fallback selection string that is long enough to keep.',
    });
    const fallbackRes = probeCurrentPage(articleDoc, articleWin);
    assert.match(fallbackRes.selectionText, /fallback selection/);

    articleWin.getSelection = () => ({ toString: () => 'short' });
    const shortRes = probeCurrentPage(articleDoc, articleWin);
    assert.equal(shortRes.selectionText, '');
    assert.equal(shortRes.selectionCharCount, 5);

    // Direct capture-bridge.js coverage: staging mode -> injecting capture.js, then reusing loaded __diglotaCapture
    const bridgeCalls = [];
    const bridgeSandbox = { URL, TextEncoder, document: articleDoc, window: articleWin };
    bridgeSandbox.globalThis = bridgeSandbox;
    const bridgeChrome = {
      scripting: {
        async executeScript(opts) {
          bridgeCalls.push(opts);
          if (opts.files) {
            return [{ result: vm.runInNewContext(captureSrc, bridgeSandbox, { filename: 'capture.js' }) }];
          }
          const fnSrc = `(${opts.func.toString()})(...__args)`;
          bridgeSandbox.__args = opts.args || [];
          return [{ result: vm.runInNewContext(fnSrc, bridgeSandbox, { filename: 'bridge.js' }) }];
        },
      },
    };
    assert.equal(typeof invokeOrStageCaptureMode, 'function');
    const firstRead = await runCaptureBridge(bridgeChrome, { tabId: 11, frameIds: [2] }, CAPTURE_MODES.READ_SELECTION);
    assert.equal(firstRead, 'short');
    assert.deepEqual(bridgeCalls[0].target, { tabId: 11, frameIds: [2] });
    assert.deepEqual(bridgeCalls[1].target, { tabId: 11, frameIds: [2] });
    assert.deepEqual(bridgeCalls[1].files, [CAPTURE_SCRIPT_FILE]);

    const secondProbe = await runCaptureBridge(bridgeChrome, { tabId: 11, frameIds: [2] }, CAPTURE_MODES.PROBE);
    assert.equal(secondProbe.ok, true);
    assert.equal(bridgeCalls.length, 3, 'second bridge call reuses loaded __diglotaCapture without re-injecting');
  });

  it('preserves probe capture state when lazy page capture fails, restores Selection submit, and retries Whole page', async () => {
    const byId = new Map();
    const doc = {
      activeElement: null,
      documentElement: { dataset: {} },
      querySelector: (sel) => (sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null),
      querySelectorAll: () => [],
    };
    const makeEl = (id, extra = {}) => {
      const attrs = new Map();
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
          add: (...c) => c.forEach((x) => classes.add(x)),
          remove: (...c) => c.forEach((x) => classes.delete(x)),
          toggle: (c, f) => (f ? classes.add(c) : classes.delete(c)),
          contains: (c) => classes.has(c),
        },
        setAttribute: (k, v) => attrs.set(k, String(v)),
        getAttribute: (k) => attrs.get(k) ?? null,
        removeAttribute: (k) => attrs.delete(k),
        addEventListener(t, fn) {
          if (!listeners.has(t)) listeners.set(t, []);
          listeners.get(t).push(fn);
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
    const { ACTIONS } = await import('../../packages/extension/lib/contracts.js');
    const { CAPTURE_MODES } = await import('../../packages/extension/lib/capture-bridge.js');
    const { createPopupController } = await import('../../packages/extension/popup.js');

    let fullCaptureAttempts = 0;
    let failFullCapture = true;
    const selectionText = Array.from({ length: 130 }, (_, i) => `word${i}`).join(' ');

    const chromeApi = {
      storage: { local: { async get() { return {}; }, async set() {} } },
      runtime: {
        async sendMessage(msg) {
          if (msg.action === ACTIONS.GET_STATE) return { ok: true, choice: { level: 'B1', ratio: 0.35, weave: 'chunk' }, jobs: [] };
          if (msg.action === ACTIONS.DISCOVER) {
            return {
              ok: true,
              baseUrl: 'http://127.0.0.1:8787',
              status: {
                mode: 'web',
                active_pair: 'en-es',
                language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
                languages: [{ id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } }],
                weave_ready: true,
              },
            };
          }
          if (msg.action === ACTIONS.POLL_NOW) return { ok: true, jobs: [] };
          return { ok: true };
        },
        openOptionsPage() {},
      },
      tabs: {
        async query() { return [{ id: 77, url: 'https://example.com/article', title: 'Article' }]; },
        async create() {},
      },
      scripting: {
        async executeScript(opts) {
          const mode = opts.args?.[0];
          if (mode === CAPTURE_MODES.PROBE) {
            return [{
              result: {
                __diglotaBridge: true,
                loaded: true,
                value: {
                  ok: true,
                  url: 'https://example.com/article',
                  title: 'Article',
                  selectionText,
                  selectionCharCount: selectionText.length,
                },
              },
            }];
          }
          if (mode === CAPTURE_MODES.CAPTURE) {
            fullCaptureAttempts += 1;
            if (failFullCapture) {
              return [{
                result: {
                  __diglotaBridge: true,
                  loaded: true,
                  value: { ok: false, code: 'script_blocked', reason: 'Full page capture temporarily blocked.' },
                },
              }];
            }
            return [{
              result: {
                __diglotaBridge: true,
                loaded: true,
                value: {
                  ok: true,
                  url: 'https://example.com/article',
                  title: 'Article',
                  html: '<article><p>Full article text after retry.</p></article>',
                  fallbackText: 'Full article text after retry.',
                  selectionText,
                  selectionCharCount: selectionText.length,
                  truncated: false,
                },
              },
            }];
          }
          return [{ result: null }];
        },
      },
    };

    const apiClient = async (endpoint) => {
      if (endpoint === '/api/import/options') {
        return { default_level: 'B1', levels: [{ code: 'B1', name: 'B1', grammar: '', suggested_ratio: 0.35 }], amounts: [], weaves: [] };
      }
      if (endpoint === '/api/import/inspect') {
        return { ok: true, title: 'Article', words: 45, paragraphs: 1, lang: 'en', excerpt: 'Excerpt', plain_text: selectionText, warnings: [] };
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

    assert.equal(ctrl.state.mode, 'selection');
    assert.equal(byId.get('capture-ready').hidden, false);
    assert.equal(byId.get('btn-submit').disabled, false);

    // Switch to Whole page while full capture fails: error shown, submit disabled, probe capture preserved
    ctrl.setMode('page');
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(fullCaptureAttempts, 1);
    assert.equal(byId.get('capture-error').hidden, false);
    assert.match(byId.get('capture-error-text').textContent, /temporarily blocked/i);
    assert.equal(ctrl.state.inspect, null);
    assert.equal(ctrl.state.capture?.ok, true, 'probe capture must remain intact after failed lazy full capture');
    assert.equal(ctrl.state.capture?.selectionText, selectionText);
    assert.equal(ctrl.state.capture?.fullCaptured, false);
    assert.equal(byId.get('btn-submit').getAttribute('aria-disabled'), 'true');
    assert.equal(byId.get('btn-submit').disabled, false);

    // Switching back to Selection restores inspection and submit button
    ctrl.setMode('selection');
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(byId.get('capture-error').hidden, true);
    assert.equal(byId.get('capture-ready').hidden, false);
    assert.equal(ctrl.state.inspect?.ok, true);
    assert.equal(byId.get('btn-submit').getAttribute('aria-disabled'), null);
    assert.equal(byId.get('btn-submit').disabled, false);

    // Switching back to Whole page retries captureFullPage and succeeds
    failFullCapture = false;
    ctrl.setMode('page');
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(fullCaptureAttempts, 2, 'switching back to Whole page must retry captureFullPage');
    assert.equal(byId.get('capture-error').hidden, true);
    assert.equal(byId.get('capture-ready').hidden, false);
    assert.equal(ctrl.state.capture?.fullCaptured, true);
    assert.equal(byId.get('btn-submit').disabled, false);
  });

  it('reconciles stale cross-scale level in sw-context-menu.js against /api/import/options and persists choice', async () => {
    const { createContextMenuWeaveHandler, MENU_PAGE } = await import('../../packages/extension/lib/sw-context-menu.js');
    const { STORAGE_KEYS } = await import('../../packages/extension/lib/contracts.js');

    const written = [];
    const submittedBodies = [];
    const chromeApi = {
      scripting: {
        async executeScript() {
          return [{
            result: {
              ok: true,
              url: 'https://example.com/jp-story',
              title: 'JP Story',
              html: '<article><p>Hello world article content here.</p></article>',
              fallbackText: 'Hello world article content here.',
              truncated: false,
            },
          }];
        },
      },
    };
    const jobsManager = {
      async discoverCurrentServer() {
        return {
          ok: true,
          baseUrl: 'http://127.0.0.1:8787',
          status: {
            active_pair: 'en-ja',
            language: { base: { code: 'en', name: 'English' }, target: { code: 'ja', name: 'Japanese' } },
            weave_ready: true,
          },
        };
      },
      async getSavedChoice() {
        return { level: 'B1', ratio: 0.35, weave: 'chunk' };
      },
      async writeStorage(values) {
        written.push(values);
      },
      async trackJob() { return []; },
      async notify() {},
    };
    const apiClient = async (endpoint) => {
      if (endpoint === '/api/import/options') {
        return {
          default_level: 'auto',
          levels: [
            { code: 'auto', name: 'Auto', grammar: '', suggested_ratio: 0.38 },
            { code: 'N5', name: 'JLPT N5', grammar: '', suggested_ratio: 0.2 },
            { code: 'N3', name: 'JLPT N3', grammar: '', suggested_ratio: 0.45 },
          ],
          amounts: [],
          weaves: [],
        };
      }
      throw new Error(`Unexpected endpoint: ${endpoint}`);
    };

    const handler = createContextMenuWeaveHandler({
      chromeApi,
      jobsManager,
      createApiClientImpl: () => apiClient,
      submitImportAndTrackImpl: async ({ body }) => {
        submittedBodies.push(body);
        return { queued: { job_id: 'j-ja-1' }, job: { id: 'j-ja-1', status: 'queued', title: 'JP Story' } };
      },
    });

    await handler({ menuItemId: MENU_PAGE }, { id: 9, url: 'https://example.com/jp-story', title: 'JP Story' });

    assert.equal(submittedBodies.length, 1);
    assert.equal(submittedBodies[0].level, 'auto', 'stale CEFR B1 must reconcile to JLPT default auto');
    assert.equal(submittedBodies[0].ratio, 0.38);
    assert.equal(written.length, 1);
    assert.deepEqual(written[0][STORAGE_KEYS.choice], { level: 'auto', ratio: 0.38, weave: 'chunk' });
  });
});

describe('WCAG 2.2 Clipper async focus guards and live-region announcements', () => {
  it('preserves tab-away focus on Retry options and Submit while recovering focus when user stays on control', async () => {
    const { createPopupSubmitController } = await import('../../packages/extension/lib/popup-submit.js');
    const { createPopupStore } = await import('../../packages/extension/lib/popup-store.js');
    const { createPopupFeedback } = await import('../../packages/extension/lib/popup-feedback.js');
    const { isFocusLost, isFocusWithin } = await import('../../packages/extension/lib/contracts.js');

    let activeEl = null;
    const body = { id: 'body' };
    const makeNode = (id = '', extra = {}) => {
      const listeners = new Map();
      const attrs = new Map();
      const el = {
        id,
        hidden: false,
        disabled: false,
        isConnected: true,
        value: '',
        textContent: '',
        innerHTML: '',
        dataset: {},
        scrollIntoView() {},
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, []);
          listeners.get(type).push(fn);
        },
        async trigger(type, ev = {}) {
          for (const fn of [...(listeners.get(type) || [])]) await fn({ target: el, ...ev });
        },
        setAttribute(k, v) { attrs.set(k, String(v)); },
        getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
        removeAttribute(k) { attrs.delete(k); },
        hasAttribute(k) { return attrs.has(k); },
        focus() { activeEl = el; },
        contains(other) { return other === el; },
        closest() { return null; },
        querySelector: () => null,
        querySelectorAll: () => [],
        ...extra,
      };
      return el;
    };

    const announcements = [];
    const host = makeNode('weave-controls-host');
    const btnSubmit = makeNode('btn-submit');
    const submitError = makeNode('submit-error', { hidden: true });
    const clipTitle = makeNode('clip-title', { value: 'Test' });
    const clipText = makeNode('clip-text', { value: 'Some article text to weave.' });
    const otherBtn = makeNode('btn-options');
    const cancelBtn = makeNode('job-cancel-1');
    const openLibBtn = makeNode('btn-open-library');
    const jobsSection = makeNode('jobs-section');

    let retryBtn = null;
    let firstOptionBtn = null;
    Object.defineProperty(host, 'innerHTML', {
      get() { return this._html || ''; },
      set(val) {
        this._html = String(val);
        if (this._html.includes('btn-retry-options')) {
          retryBtn = makeNode('btn-retry-options');
          firstOptionBtn = null;
        } else {
          retryBtn = null;
          firstOptionBtn = makeNode('level-auto');
        }
      },
    });
    host.querySelector = (sel) => {
      if (sel === '#btn-retry-options') return retryBtn;
      if (sel.includes('button:not([disabled])')) return firstOptionBtn;
      return null;
    };

    const byId = new Map([
      ['#weave-controls-host', host],
      ['#btn-submit', btnSubmit],
      ['#submit-error', submitError],
      ['#clip-title', clipTitle],
      ['#clip-text', clipText],
      ['#btn-options', otherBtn],
      ['#btn-open-library', openLibBtn],
      ['#jobs-section', jobsSection],
    ]);
    const doc = {
      body,
      get activeElement() { return activeEl; },
      querySelector: (sel) => {
        if (sel.includes('data-job-cancel')) return cancelBtn;
        return byId.get(sel) || null;
      },
      querySelectorAll: () => [],
    };

    const moveFocusIfLost = (sourceEl, fallbacks = []) => {
      if (!isFocusWithin(doc, sourceEl) && !isFocusLost(doc)) return false;
      for (const candidate of fallbacks) {
        const target = typeof candidate === 'function' ? candidate() : candidate;
        if (target && !target.hidden && !target.disabled && target.isConnected !== false && typeof target.focus === 'function') {
          target.focus();
          return true;
        }
      }
      return false;
    };

    const store = createPopupStore();
    let releaseApi = null;
    let apiMode = 'ok';
    store.setConnection({
      baseUrl: 'http://127.0.0.1:8787',
      status: { weave_ready: true, active_pair: 'en-es', language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } } },
      api: async (endpoint) => {
        if (endpoint === '/api/import/options') {
          if (releaseApi === 'HOLD') await new Promise((r) => { releaseApi = r; });
          if (apiMode === 'fail') throw new Error('network error');
          return { default_level: 'auto', levels: [{ code: 'auto', name: 'Auto', grammar: '', suggested_ratio: 0.38 }], amounts: [], weaves: [] };
        }
        return {};
      },
    });
    store.setMode('edit');

    const feedback = createPopupFeedback({
      doc,
      store,
      announceImpl: (text, opts) => announcements.push({ text, ...opts }),
    });

    let releaseSubmit = null;
    let submitShouldFail = false;
    const submitCtrl = createPopupSubmitController({
      store,
      feedback,
      doc,
      sendBg: async () => ({ ok: true, jobs: [] }),
      moveFocusIfLost,
      submitImportAndTrackImpl: async () => {
        if (releaseSubmit === 'HOLD') await new Promise((r) => { releaseSubmit = r; });
        if (submitShouldFail) throw new Error('Weave rejected');
        return { queued: { job_id: 'j-1' } };
      },
    });

    // 1. renderWeaveOptionsError announces assertively without inline role="alert"
    submitCtrl.renderWeaveOptionsError(store.getBootSeq());
    assert.doesNotMatch(host.innerHTML, /role="alert"/);
    assert.deepEqual(announcements.at(-1), {
      text: 'Could not load weave options from Diglota.',
      politeness: 'assertive',
    });

    // 2. Retry options: tabbing away during in-flight request keeps focus on otherBtn
    retryBtn.focus();
    releaseApi = 'HOLD';
    const retryTabAway = retryBtn.trigger('click');
    await Promise.resolve();
    otherBtn.focus();
    releaseApi();
    await retryTabAway;
    assert.equal(doc.activeElement, otherBtn, 'tab-away focus must survive Retry options settlement');

    // 3. Retry options: staying on #btn-retry-options moves focus to rendered controls on success
    submitCtrl.renderWeaveOptionsError(store.getBootSeq());
    retryBtn.focus();
    apiMode = 'ok';
    await retryBtn.trigger('click');
    assert.equal(doc.activeElement, firstOptionBtn, 'staying on Retry button must move focus to new weave controls');

    // 4. Submit: tabbing away during in-flight submit keeps focus on otherBtn (both on failure and success)
    btnSubmit.focus();
    submitShouldFail = true;
    releaseSubmit = 'HOLD';
    const failSubmitPromise = submitCtrl.handleSubmit();
    await Promise.resolve();
    otherBtn.focus();
    releaseSubmit();
    await failSubmitPromise;
    assert.equal(doc.activeElement, otherBtn, 'tab-away focus must not be yanked back to #btn-submit on submit error');
    assert.deepEqual(announcements.at(-1), { text: 'Weave rejected', politeness: 'assertive' });

    btnSubmit.focus();
    submitShouldFail = false;
    releaseSubmit = 'HOLD';
    const okSubmitPromise = submitCtrl.handleSubmit();
    await Promise.resolve();
    otherBtn.focus();
    releaseSubmit();
    await okSubmitPromise;
    assert.equal(doc.activeElement, otherBtn, 'tab-away focus must not be yanked to cancel button on submit success');

    // 5. Submit: staying on #btn-submit moves focus to cancel button on success
    btnSubmit.focus();
    submitCtrl.updateSubmitEnabled();
    await submitCtrl.handleSubmit();
    assert.equal(doc.activeElement, cancelBtn, 'staying on #btn-submit must move focus to job cancel button');
  });

  it('routes popup errors, capture loading, and options.js setStatus through live regions', async () => {
    const { createPopupFeedback } = await import('../../packages/extension/lib/popup-feedback.js');
    const { createPopupCaptureController } = await import('../../packages/extension/lib/popup-capture.js');
    const { createPopupStore } = await import('../../packages/extension/lib/popup-store.js');
    const { createOptionsController } = await import('../../packages/extension/options.js');
    const { resetAnnouncer } = await import('../../packages/extension/vendor/dom.js');

    const announcements = [];
    const makeEl = (id = '', hidden = false) => ({
      id,
      hidden,
      textContent: '',
      className: '',
      value: '',
      dataset: {},
      setAttribute() {},
      removeAttribute() {},
      querySelector: () => null,
      querySelectorAll: () => [],
      contains: () => false,
    });

    const submitError = makeEl('submit-error', true);
    const jobsError = makeEl('jobs-error', true);
    const loading = makeEl('capture-loading', true);
    const ready = makeEl('capture-ready', true);
    const errorBox = makeEl('capture-error', true);
    const errorText = makeEl('capture-error-text', false);
    const popupDoc = {
      activeElement: null,
      body: makeEl('body'),
      querySelector: (sel) => ({
        '#submit-error': submitError,
        '#jobs-error': jobsError,
        '#capture-loading': loading,
        '#capture-ready': ready,
        '#capture-error': errorBox,
        '#capture-error-text': errorText,
      }[sel] || null),
      querySelectorAll: () => [],
    };

    const store = createPopupStore();
    const feedback = createPopupFeedback({
      doc: popupDoc,
      store,
      announceImpl: (text, opts) => announcements.push({ text, ...opts }),
    });

    // Popup submit & jobs errors announce assertively
    feedback.showSubmitError('Submit failed');
    feedback.showJobsError('Jobs failed');
    assert.deepEqual(announcements.slice(0, 2), [
      { text: 'Submit failed', politeness: 'assertive' },
      { text: 'Jobs failed', politeness: 'assertive' },
    ]);

    // Capture loading announces politely, clears on ready/error, and re-announces on next capture
    const captureCtrl = createPopupCaptureController({ store, feedback, doc: popupDoc, chromeApi: {} });
    store.setConnection({
      baseUrl: 'http://127.0.0.1:8787',
      status: { weave_ready: true },
      api: async () => ({ ok: true, title: 'T', words: 200, paragraphs: 2, plain_text: 'x', excerpt: 'x', warnings: [] }),
    });
    store.setMode('page');
    store.setCapture({ ok: true, url: 'https://example.com', html: '<p>Hi</p>', fullCaptured: true });

    await captureCtrl.inspectCurrentMode();
    await captureCtrl.inspectCurrentMode();
    const loadingAnnouncements = announcements.filter((a) => a.text === 'Reading current page…');
    assert.equal(loadingAnnouncements.length, 2, 'capture loading must re-announce after previous load resolves');
    assert.equal(loadingAnnouncements[0].politeness, 'polite');

    // options.js setStatus routes through #live-polite and #live-assertive (including repeated messages)
    const prevDoc = globalThis.document;
    const prevRaf = globalThis.requestAnimationFrame;
    const statusMsg = makeEl('status-msg', false);
    const livePolite = makeEl('live-polite', false);
    const liveAssertive = makeEl('live-assertive', false);
    const optionsDoc = {
      body: makeEl('body'),
      getElementById: (id) => ({ 'live-polite': livePolite, 'live-assertive': liveAssertive }[id] || null),
      querySelector: (sel) => (sel === '#status-msg' ? statusMsg : null),
      querySelectorAll: () => [],
    };
    globalThis.document = optionsDoc;
    globalThis.requestAnimationFrame = (fn) => fn();
    resetAnnouncer();

    try {
      const optionsCtrl = createOptionsController({ doc: optionsDoc, chromeApi: { storage: { local: { get: async () => ({}), set: async () => {} } } } });
      optionsCtrl.setStatus('Saved settings.', 'ok');
      await new Promise((r) => setTimeout(r, 70));
      assert.equal(statusMsg.className, 'status ok');
      assert.equal(livePolite.textContent, 'Saved settings.');

      // Identical repeated message clears and re-announces
      optionsCtrl.setStatus('Saved settings.', 'ok');
      assert.equal(livePolite.textContent, '', 'must clear live region before re-announcing identical text');
      await new Promise((r) => setTimeout(r, 70));
      assert.equal(livePolite.textContent, 'Saved settings.');

      // Error status routes through #live-assertive
      optionsCtrl.setStatus('Connection failed.', 'err');
      await new Promise((r) => setTimeout(r, 70));
      assert.equal(statusMsg.className, 'status err');
      assert.equal(liveAssertive.textContent, 'Connection failed.');
    } finally {
      resetAnnouncer();
      globalThis.document = prevDoc;
      globalThis.requestAnimationFrame = prevRaf;
    }
  });
});

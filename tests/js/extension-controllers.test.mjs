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

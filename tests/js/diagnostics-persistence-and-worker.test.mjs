import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';

import {
  MAX_RECENT_ERRORS,
  addDiagnosticsListener,
  clearRecentErrors,
  getRecentErrors,
  logError,
  logWarn,
  recordExternalEntry,
} from '../../packages/ui/static/js/lib/diag.js';
import {
  clearRecentErrors as clearExtErrors,
  getRecentErrors as getExtErrors,
  logError as logExtError,
  logWarn as logExtWarn,
} from '../../packages/extension/vendor/diag.js';
import {
  STORAGE_KEYS,
  appendStoredDiagnostic,
  clearStoredDiagnostics,
  installExtensionDiagnosticsSink,
  mergeDiagnosticsEntries,
  readStoredDiagnostics,
} from '../../packages/extension/lib/contracts.js';
import { createOptionsController } from '../../packages/extension/options.js';
import {
  resetBrowserNeuralForTests,
  setBrowserNeuralWorkerFactory,
  preloadBrowserNeuralModel,
} from '../../packages/ui/static/js/lib/browser-neural-tts.js';

function createMockElement(id = '') {
  const attrs = new Map();
  const listeners = new Map();
  return {
    id,
    value: '',
    hidden: false,
    disabled: false,
    textContent: '',
    innerHTML: '',
    className: '',
    dataset: {},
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
      const fns = listeners.get(type) || [];
      for (const fn of fns) {
        await fn(event);
      }
    },
    async click() {
      await this.dispatch('click', {});
    },
    focus() {},
    classList: {
      toggle() {},
      add() {},
      remove() {},
    },
  };
}

function createMockChromeStorage(initial = {}) {
  const backing = { ...initial };
  const onChangedListeners = new Set();
  const storage = {
    local: {
      async get(keys) {
        const list = Array.isArray(keys) ? keys : [keys];
        const out = {};
        for (const k of list) {
          if (k in backing) out[k] = structuredClone(backing[k]);
        }
        return out;
      },
      async set(values) {
        const changes = {};
        for (const [k, v] of Object.entries(values)) {
          const oldValue = k in backing ? structuredClone(backing[k]) : undefined;
          backing[k] = structuredClone(v);
          changes[k] = { oldValue, newValue: structuredClone(v) };
        }
        for (const fn of [...onChangedListeners]) {
          fn(changes, 'local');
        }
      },
    },
    onChanged: {
      addListener(fn) { onChangedListeners.add(fn); },
      removeListener(fn) { onChangedListeners.delete(fn); },
      emit(changes, areaName = 'local') {
        for (const fn of [...onChangedListeners]) fn(changes, areaName);
      },
    },
  };
  return { backing, storage, onChangedListeners };
}

describe('diag.js listener hooks and external entry ingestion', () => {
  beforeEach(() => {
    clearRecentErrors();
  });

  it('notifies listeners with cloned entries, isolates listener errors, and supports unsubscribe', () => {
    const received = [];
    const unsubGood = addDiagnosticsListener((entry) => {
      entry.message = 'mutated-by-listener';
      received.push(entry);
    });
    const unsubBad = addDiagnosticsListener(() => {
      throw new Error('listener exploded');
    });
    const noopUnsub = addDiagnosticsListener(null);
    noopUnsub();

    logWarn('test-scope', 'First warning', { detail: 'ok', token: 'secret-token' });
    assert.equal(received.length, 1);
    assert.equal(received[0].scope, 'test-scope');
    assert.equal(received[0].meta?.detail, 'ok');
    assert.equal(received[0].meta?.token, undefined);

    // Original stored entry must not be mutated by listener
    const stored = getRecentErrors();
    assert.equal(stored.length, 1);
    assert.equal(stored[0].message, 'First warning');

    unsubGood();
    unsubBad();
    logError('test-scope', 'Second error');
    assert.equal(received.length, 1);
    assert.equal(getRecentErrors().length, 2);
  });

  it('ingests sanitized external entries without duplicate console spam or listener echo', () => {
    const origWarn = console.warn;
    const origError = console.error;
    let consoleCalls = 0;
    let listenerCalls = 0;
    const unsub = addDiagnosticsListener(() => { listenerCalls += 1; });
    console.warn = () => { consoleCalls += 1; };
    console.error = () => { consoleCalls += 1; };
    try {
      assert.equal(recordExternalEntry(null), null);
      assert.equal(recordExternalEntry('invalid'), null);

      const ingested = recordExternalEntry({
        ts: 1700000000123,
        level: 'error',
        scope: 'kokoro-worker',
        message: 'Uncaught error',
        error: { name: 'TypeError', message: 'WASM trap', requestId: 'req-w1' },
        meta: {
          filename: 'https://example.com/worker.js?secret=1#hash',
          lineno: 42,
          text: 'PRIVATE ARTICLE BODY',
          selectionText: 'PRIVATE SELECTION',
          password: 'hunter2',
        },
      });
      assert.equal(consoleCalls, 0, 'recordExternalEntry must not spam console');
      assert.equal(listenerCalls, 0, 'recordExternalEntry must not echo into listeners');
      assert.equal(ingested.scope, 'kokoro-worker');
      assert.equal(ingested.error?.requestId, 'req-w1');
      assert.equal(ingested.meta?.filename, 'https://example.com/worker.js');
      assert.equal(ingested.meta?.lineno, 42);
      assert.equal(ingested.meta?.text, undefined);
      assert.equal(ingested.meta?.selectionText, undefined);
      assert.equal(ingested.meta?.password, undefined);

      // Ring buffer stays bounded to MAX_RECENT_ERRORS
      for (let i = 0; i < MAX_RECENT_ERRORS + 10; i += 1) {
        recordExternalEntry({ ts: 1700000001000 + i, level: 'warn', scope: 'worker', message: `evt-${i}` });
      }
      const recent = getRecentErrors();
      assert.equal(recent.length, MAX_RECENT_ERRORS);
      assert.equal(recent[0].message, 'evt-10');
      assert.equal(recent[recent.length - 1].message, `evt-${MAX_RECENT_ERRORS + 9}`);
    } finally {
      unsub();
      console.warn = origWarn;
      console.error = origError;
    }
  });
});

describe('Extension diagnostics persistence across MV3 contexts', () => {
  beforeEach(() => {
    clearExtErrors();
  });

  it('truncates persisted ring buffer to 50 entries, serializes concurrent writes, and handles clear & storage failures silently', async () => {
    assert.equal(STORAGE_KEYS.diagnostics, 'diglota.diagnostics');
    const { backing, storage } = createMockChromeStorage();
    const chromeApi = { storage };

    // Fire 60 concurrent writes without awaiting each one
    const writes = [];
    for (let i = 0; i < 60; i += 1) {
      writes.push(appendStoredDiagnostic(chromeApi, {
        ts: 1000 + i,
        level: i % 2 === 0 ? 'error' : 'warn',
        scope: i % 2 === 0 ? 'extension-sw' : 'extension-popup',
        message: `concurrent-event-${i}`,
      }));
    }
    await Promise.all(writes);

    const stored = await readStoredDiagnostics(chromeApi);
    assert.equal(stored.length, MAX_RECENT_ERRORS);
    assert.equal(stored[0].message, 'concurrent-event-10');
    assert.equal(stored[stored.length - 1].message, 'concurrent-event-59');
    assert.equal(backing[STORAGE_KEYS.diagnostics].length, MAX_RECENT_ERRORS);

    // Clear empties storage
    await clearStoredDiagnostics(chromeApi);
    assert.deepEqual(await readStoredDiagnostics(chromeApi), []);
    assert.deepEqual(backing[STORAGE_KEYS.diagnostics], []);

    // Failing storage does not throw or trigger recursive logging
    const failingChrome = {
      storage: {
        local: {
          async get() { throw new Error('storage read failed'); },
          async set() { throw new Error('storage write failed'); },
        },
      },
    };
    const countBefore = getExtErrors().length;
    assert.deepEqual(await appendStoredDiagnostic(failingChrome, { ts: 1, level: 'error', scope: 'sw', message: 'x' }), []);
    assert.deepEqual(await readStoredDiagnostics(failingChrome), []);
    await clearStoredDiagnostics(failingChrome);
    assert.equal(getExtErrors().length, countBefore);
  });

  it('persists popup/SW diagnostics into storage and renders, live-updates, copies, and clears them in options.js', async () => {
    const { backing, storage, onChangedListeners } = createMockChromeStorage();
    const chromeApi = { runtime: { id: 'ext-persist-1' }, storage };

    // Simulate popup and service worker logging into shared storage via sink, then closing (clearing in-memory buffer)
    const teardownSink = installExtensionDiagnosticsSink(chromeApi);
    try {
      logExtWarn('popup', 'Popup discover timed out', { attempt: 1 });
      logExtError('sw', 'Background job poll failed', new Error('503 upstream'));
      await readStoredDiagnostics(chromeApi);
    } finally {
      teardownSink();
    }

    // Clear in-memory recentErrors to simulate opening Options after popup closed & SW terminated
    clearExtErrors();
    assert.equal(getExtErrors().length, 0);

    let copiedText = '';
    const elements = new Map([
      ['#server-url', createMockElement('server-url')],
      ['#status-msg', createMockElement('status-msg')],
      ['#ext-id', createMockElement('ext-id')],
      ['#btn-save', createMockElement('btn-save')],
      ['#btn-test', createMockElement('btn-test')],
      ['#btn-reset', createMockElement('btn-reset')],
      ['#btn-copy-id', createMockElement('btn-copy-id')],
      ['#diag-count', createMockElement('diag-count')],
      ['#diag-list', createMockElement('diag-list')],
      ['#btn-copy-diag', createMockElement('btn-copy-diag')],
      ['#btn-clear-diag', createMockElement('btn-clear-diag')],
      ['#diag-status-msg', createMockElement('diag-status-msg')],
    ]);
    let unloadCb = null;
    const controller = createOptionsController({
      doc: {
        documentElement: { dataset: {} },
        querySelector: (sel) => elements.get(sel) || null,
      },
      win: {
        matchMedia: () => ({ matches: false }),
        addEventListener(type, fn) {
          if (type === 'unload') unloadCb = fn;
        },
      },
      chromeApi,
      nav: {
        clipboard: {
          async writeText(text) { copiedText = text; },
        },
      },
    });
    controller.bind();
    await controller.init();

    // Persisted popup + SW entries render in Options even though Options in-memory buffer was empty
    assert.equal(elements.get('#diag-count').textContent, '(2 events)');
    assert.match(elements.get('#diag-list').innerHTML, /Popup discover timed out/);
    assert.match(elements.get('#diag-list').innerHTML, /Background job poll failed/);

    // Live storage.onChanged update adds new background event
    await appendStoredDiagnostic(chromeApi, {
      ts: Date.now() + 10,
      level: 'error',
      scope: 'extension-sw',
      message: 'Context menu weave failed',
    });
    assert.equal(elements.get('#diag-count').textContent, '(3 events)');
    assert.match(elements.get('#diag-list').innerHTML, /Context menu weave failed/);

    // Unrelated storage area/key changes are ignored
    storage.onChanged.emit({ [STORAGE_KEYS.diagnostics]: { newValue: [] } }, 'sync');
    assert.equal(elements.get('#diag-count').textContent, '(3 events)');

    // Copy diagnostics includes all 3 cross-context entries
    await elements.get('#btn-copy-diag').click();
    const parsed = JSON.parse(copiedText);
    assert.equal(parsed.source, 'extension-options');
    assert.equal(parsed.count, 3);
    assert.deepEqual(
      parsed.entries.map((e) => e.message),
      ['Popup discover timed out', 'Background job poll failed', 'Context menu weave failed'],
    );

    // Clear diagnostics clears both in-memory array and chrome.storage.local
    await elements.get('#btn-clear-diag').click();
    assert.equal(getExtErrors().length, 0);
    assert.deepEqual(backing[STORAGE_KEYS.diagnostics], []);
    assert.equal(elements.get('#diag-count').textContent, '(0 events)');
    assert.match(elements.get('#diag-list').innerHTML, /No recent errors recorded/);

    // Unload detaches storage.onChanged listener
    assert.equal(onChangedListeners.size, 1);
    unloadCb?.();
    assert.equal(onChangedListeners.size, 0);

    // mergeDiagnosticsEntries deduplicates identical entries
    const sample = { ts: 1234, level: 'warn', scope: 'popup', message: 'dup' };
    assert.equal(mergeDiagnosticsEntries([sample], [sample]).length, 1);
  });
});

describe('Kokoro Web Worker diagnostics forwarding to main thread and Settings modal', () => {
  const origDocument = globalThis.document;
  const origNavigator = globalThis.navigator;
  const origFetch = globalThis.fetch;

  beforeEach(() => {
    clearRecentErrors();
  });

  afterEach(() => {
    resetBrowserNeuralForTests();
    if (origDocument === undefined) delete globalThis.document;
    else globalThis.document = origDocument;
    if (origNavigator === undefined) {
      Object.defineProperty(globalThis, 'navigator', { value: undefined, configurable: true });
    } else {
      Object.defineProperty(globalThis, 'navigator', { value: origNavigator, configurable: true });
    }
    globalThis.fetch = origFetch;
  });

  it('forwards kokoro-worker uncaught error & unhandledrejection via postMessage into browser-neural-worker and Settings modal', async () => {
    const postedFromWorker = [];
    const workerSelfListeners = new Map();
    const origSelf = globalThis.self;
    globalThis.self = {
      addEventListener(type, fn) {
        workerSelfListeners.set(type, fn);
      },
      postMessage(msg) {
        postedFromWorker.push(msg);
      },
    };
    try {
      const workerUrl = new URL('../../packages/ui/static/js/lib/kokoro-worker.js?diag-bridge-test=1', import.meta.url);
      await import(workerUrl.href);

      const onError = workerSelfListeners.get('error');
      const onRejection = workerSelfListeners.get('unhandledrejection');
      assert.equal(typeof onError, 'function');
      assert.equal(typeof onRejection, 'function');

      onError({
        error: new TypeError('ONNX session crashed'),
        filename: 'https://localhost:8787/static/js/lib/kokoro-worker.js?v=1',
        lineno: 77,
        colno: 12,
      });
      onRejection({
        reason: new Error('Kokoro model fetch rejected'),
      });
    } finally {
      if (origSelf === undefined) delete globalThis.self;
      else globalThis.self = origSelf;
    }

    const diagMsgs = postedFromWorker.filter((m) => m?.type === 'diag');
    assert.equal(diagMsgs.length, 2, 'worker should post diag messages for uncaught error and unhandled rejection');
    assert.equal(diagMsgs[0].entry.scope, 'kokoro-worker');
    assert.equal(diagMsgs[0].entry.message, 'Uncaught error');
    assert.equal(diagMsgs[0].entry.error?.name, 'TypeError');
    assert.equal(diagMsgs[1].entry.scope, 'kokoro-worker');
    assert.equal(diagMsgs[1].entry.message, 'Unhandled promise rejection');

    // Clear main-thread buffer to simulate separate worker vs main-thread realms
    clearRecentErrors();
    assert.equal(getRecentErrors().length, 0);

    // Deliver worker diag messages to browser-neural-worker.js
    const mainWorkerListeners = new Map();
    setBrowserNeuralWorkerFactory(() => ({
      addEventListener(type, fn) { mainWorkerListeners.set(type, fn); },
      postMessage(msg) {
        if (msg.type === 'load') {
          mainWorkerListeners.get('message')?.({ data: { type: 'loaded', id: msg.id, model: 'kokoro', device: 'wasm' } });
        }
      },
      terminate() {},
    }));
    await preloadBrowserNeuralModel();

    const onWorkerMsg = mainWorkerListeners.get('message');
    assert.equal(typeof onWorkerMsg, 'function');
    // Malformed diag message is safely ignored
    onWorkerMsg({ data: { type: 'diag', entry: null } });
    assert.equal(getRecentErrors().length, 0);

    for (const msg of diagMsgs) {
      onWorkerMsg({ data: msg });
    }

    const bridged = getRecentErrors();
    assert.equal(bridged.length, 2);
    assert.ok(bridged.some((e) => e.scope === 'kokoro-worker' && e.error?.message === 'ONNX session crashed'));
    assert.ok(bridged.some((e) => e.scope === 'kokoro-worker' && e.error?.message === 'Kokoro model fetch rejected'));

    // Verify Settings modal renders, copies, and clears the forwarded worker diagnostics
    let copied = '';
    Object.defineProperty(globalThis, 'navigator', {
      value: { clipboard: { async writeText(text) { copied = text; } } },
      configurable: true,
    });
    const elements = new Map();
    const modalEl = createMockElement('modal');
    modalEl.hidden = true;
    const modalBody = createMockElement('modal-body');
    const cardEl = createMockElement('modal-card');
    cardEl.querySelectorAll = () => [];
    modalEl.querySelector = (sel) => (sel === '.modal-card' ? cardEl : null);
    for (const id of [
      'modal-title', 'settings-diag-list', 'settings-diag-count', 'settings-diag-status',
      'settings-diag-copy', 'settings-diag-clear', 'settings-save', 'settings-clear',
      'set-lookup-clear', 'settings-quit',
    ]) {
      elements.set(`#${id}`, createMockElement(id));
    }
    elements.set('#modal', modalEl);
    elements.set('#modal-body', modalBody);
    const liveRegions = new Map();
    globalThis.document = {
      activeElement: null,
      body: {
        children: [modalEl],
        appendChild(el) { if (el?.id) liveRegions.set(el.id, el); return el; },
      },
      getElementById: (id) => liveRegions.get(id) || elements.get(`#${id}`) || null,
      createElement: () => createMockElement(''),
      querySelector: (sel) => elements.get(sel) || null,
      querySelectorAll: () => [],
    };
    globalThis.fetch = async (url) => ({
      ok: true,
      status: 200,
      headers: { get: () => null },
      async text() {
        if (String(url).includes('/api/tts/voices')) {
          return JSON.stringify({ provider: 'browser', voices: [] });
        }
        return JSON.stringify({
          llm: { ready: false },
          lookup_llm: { override: false },
          tts: { provider: 'browser', ready: true, voices: {} },
        });
      },
    });

    const { openSettings } = await import('../../packages/ui/static/js/modals/settings-modal.js');
    await openSettings();

    assert.match(modalBody.innerHTML, /kokoro-worker/);
    assert.match(modalBody.innerHTML, /ONNX session crashed/);
    assert.match(modalBody.innerHTML, /Kokoro model fetch rejected/);

    await elements.get('#settings-diag-copy').click();
    const bundle = JSON.parse(copied);
    assert.equal(bundle.count, 2);
    assert.ok(bundle.entries.every((e) => e.scope === 'kokoro-worker'));

    await elements.get('#settings-diag-clear').click();
    assert.equal(getRecentErrors().length, 0);
    assert.match(elements.get('#settings-diag-count').innerHTML, /0 events/);
  });
});

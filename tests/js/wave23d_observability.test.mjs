import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';

import {
  clearRecentErrors,
  getRecentErrors,
  logError,
  logWarn,
} from '../../packages/ui/static/js/lib/diag.js';
import {
  clearRecentErrors as clearExtErrors,
  getRecentErrors as getExtErrors,
  logError as logExtError,
} from '../../packages/extension/vendor/diag.js';
import { streamSse } from '../../packages/ui/static/js/lib/sse.js';
import { fetchTtsAudioUrl } from '../../packages/ui/static/js/lib/speech-neural.js';
import { syncTtsConfig } from '../../packages/ui/static/js/lib/speech.js';
import { runRemoteTtsTest } from '../../packages/ui/static/js/modals/settings-tts/preview.js';
import { store } from '../../packages/ui/static/js/lib/state.js';
import { closeModal, openModal } from '../../packages/ui/static/js/components/modal-shell.js';
import {
  resetBrowserNeuralForTests,
  setBrowserNeuralWorkerFactory,
  preloadBrowserNeuralModel,
  synthesizeBrowserNeural,
} from '../../packages/ui/static/js/lib/browser-neural-tts.js';
import { createOptionsController } from '../../packages/extension/options.js';
import { createPopupController } from '../../packages/extension/popup.js';

function createHeaders(map = {}) {
  const normalized = new Map(Object.entries(map).map(([k, v]) => [k.toLowerCase(), v]));
  return {
    get(name) {
      return normalized.get(String(name).toLowerCase()) ?? null;
    },
  };
}

function createSseBody(chunks) {
  const encoder = new TextEncoder();
  let idx = 0;
  return {
    getReader() {
      return {
        async read() {
          if (idx >= chunks.length) return { value: undefined, done: true };
          const chunk = chunks[idx++];
          return { value: encoder.encode(chunk), done: false };
        },
        releaseLock() {},
      };
    },
  };
}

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

describe('Wave 23D: Request correlation & diagnostics panel', () => {
  const origFetch = globalThis.fetch;
  const origLocalStorage = globalThis.localStorage;
  const origDocument = globalThis.document;
  const origWindow = globalThis.window;
  const origNavigator = globalThis.navigator;

  beforeEach(() => {
    clearRecentErrors();
    clearExtErrors();
  });

  afterEach(() => {
    globalThis.fetch = origFetch;
    if (origLocalStorage === undefined) delete globalThis.localStorage;
    else globalThis.localStorage = origLocalStorage;
    if (origDocument === undefined) delete globalThis.document;
    else globalThis.document = origDocument;
    if (origWindow === undefined) delete globalThis.window;
    else globalThis.window = origWindow;
    if (origNavigator === undefined) {
      Object.defineProperty(globalThis, 'navigator', { value: undefined, configurable: true });
    } else {
      Object.defineProperty(globalThis, 'navigator', { value: origNavigator, configurable: true });
    }
    resetBrowserNeuralForTests();
  });

  it('sse.js attaches error.requestId on HTTP errors and SSE error frames', async () => {
    globalThis.fetch = async () => ({
      ok: false,
      status: 502,
      headers: createHeaders({ 'X-Request-ID': 'req-sse-http-1' }),
      async text() {
        return JSON.stringify({ detail: 'Bad gateway' });
      },
    });

    await assert.rejects(
      () => streamSse('/api/explain/stream', { text: 'hola' }),
      (err) => {
        assert.equal(err.message, 'Bad gateway');
        assert.equal(err.status, 502);
        assert.equal(err.requestId, 'req-sse-http-1');
        return true;
      },
    );

    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: createHeaders({
        'content-type': 'text/event-stream',
        'X-Request-ID': 'req-sse-hdr-2',
      }),
      body: createSseBody([
        'event: error\ndata: {"detail":"Model timed out","request_id":"req-sse-frame-3"}\n\n',
      ]),
    });

    await assert.rejects(
      () => streamSse('/api/explain/stream', { text: 'hola' }),
      (err) => {
        assert.equal(err.message, 'Model timed out');
        assert.equal(err.requestId, 'req-sse-frame-3');
        return true;
      },
    );

    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: createHeaders({
        'content-type': 'text/event-stream',
        'X-Request-ID': 'req-sse-hdr-fallback',
      }),
      body: createSseBody([
        'event: error\ndata: {"detail":"Stream broken"}\n\n',
      ]),
    });

    await assert.rejects(
      () => streamSse('/api/explain/stream', { text: 'hola' }),
      (err) => {
        assert.equal(err.requestId, 'req-sse-hdr-fallback');
        return true;
      },
    );
  });

  it('speech-neural.js attaches requestId from X-Request-ID and records it in diag.js', async () => {
    syncTtsConfig({ provider: 'openai', ready: true, voices: {} });
    globalThis.fetch = async () => ({
      ok: false,
      status: 503,
      headers: createHeaders({ 'X-Request-ID': 'req-tts-99' }),
      async json() {
        return { detail: 'TTS upstream unavailable' };
      },
    });

    await assert.rejects(
      () => fetchTtsAudioUrl('hola mundo', 'target'),
      (err) => {
        assert.equal(err.message, 'TTS upstream unavailable');
        assert.equal(err.status, 503);
        assert.equal(err.requestId, 'req-tts-99');
        return true;
      },
    );

    const recent = getRecentErrors();
    assert.ok(recent.some((e) => e.scope === 'speech' && e.error?.requestId === 'req-tts-99'));
  });

  it('settings-tts preview runRemoteTtsTest logs JSON parse failure and preserves requestId in diag.js', async () => {
    const resultEl = createMockElement('settings-tts-test-result');
    const btnEl = createMockElement('settings-tts-test');
    btnEl.textContent = 'Test voice';
    globalThis.document = {
      querySelector: () => null,
      querySelectorAll: () => [],
    };
    globalThis.fetch = async () => ({
      ok: false,
      status: 500,
      headers: createHeaders({ 'X-Request-ID': 'req-tts-test-42' }),
      async json() {
        throw new SyntaxError('Unexpected token <');
      },
    });

    await runRemoteTtsTest('openai', 'target', 'alloy', 'es', 'Hola', btnEl, resultEl);

    assert.match(resultEl.textContent, /HTTP 500/);
    const recent = getRecentErrors();
    assert.ok(
      recent.some((e) => e.scope === 'settings-tts' && /parse TTS test error/.test(e.message)),
      'should logWarn on JSON parse failure instead of silent catch',
    );
    assert.ok(
      recent.some((e) => e.scope === 'settings-tts' && e.error?.requestId === 'req-tts-test-42'),
      'should record requestId from X-Request-ID on preview failure',
    );
  });

  it('kokoro-worker.js forwards error name and truncated stack on load and synthesis failures', async () => {
    const posted = [];
    const listeners = new Map();
    const origSelf = globalThis.self;
    globalThis.self = {
      addEventListener(type, fn) {
        listeners.set(type, fn);
      },
      postMessage(msg) {
        posted.push(msg);
      },
    };
    try {
      const workerUrl = new URL('../../packages/ui/static/js/lib/kokoro-worker.js', import.meta.url);
      await import(`${workerUrl.href}?wave23d=${Date.now()}`);
      const onMessage = listeners.get('message');
      assert.equal(typeof onMessage, 'function');

      await onMessage({
        data: {
          type: 'load',
          id: 10,
          moduleUrl: 'https://evil.example/kokoro.js',
        },
      });
      const loadErr = posted.find((m) => m.type === 'error' && m.id === 10);
      assert.ok(loadErr, 'expected error message for load');
      assert.equal(loadErr.name, 'Error');
      assert.equal(typeof loadErr.stack, 'string');
      assert.ok(loadErr.stack.length > 0 && loadErr.stack.length <= 800);

      await onMessage({
        data: {
          type: 'synthesize',
          id: 11,
          text: '   ',
          voice: 'af_heart',
        },
      });
      const synthErr = posted.find((m) => m.type === 'error' && m.id === 11);
      assert.ok(synthErr, 'expected error message for synthesize');
      assert.equal(synthErr.name, 'Error');
      assert.equal(typeof synthErr.stack, 'string');
      assert.ok(synthErr.stack.length > 0 && synthErr.stack.length <= 800);
    } finally {
      if (origSelf === undefined) delete globalThis.self;
      else globalThis.self = origSelf;
    }
  });

  it('browser-neural-tts.js logs abandoned/stale worker errors and messageerror events to diag.js', async () => {
    const workerListeners = new Map();
    const sent = [];
    const fakeWorker = {
      addEventListener(type, fn) {
        workerListeners.set(type, fn);
      },
      postMessage(msg) {
        sent.push(msg);
      },
      terminate() {},
    };
    setBrowserNeuralWorkerFactory(() => fakeWorker);

    const controller = new AbortController();
    const synthPromise = synthesizeBrowserNeural('Hola', {
      voice: 'ef_dora',
      lang: 'es',
      signal: controller.signal,
    });
    const reqId = sent[0].id;
    controller.abort();
    await assert.rejects(() => synthPromise, { name: 'AbortError' });

    // Worker finishes with an error after request was abandoned.
    workerListeners.get('message')({
      data: {
        type: 'error',
        id: reqId,
        error: 'ONNX runtime OOM',
        name: 'RangeError',
        stack: 'RangeError: ONNX runtime OOM\n    at generate',
      },
    });

    // Stale unsolicited error for unknown request id.
    workerListeners.get('message')({
      data: {
        type: 'error',
        id: 9999,
        error: 'Stale synthesis crash',
        name: 'RuntimeError',
      },
    });

    // Trigger messageerror event.
    const loadPromise = preloadBrowserNeuralModel();
    assert.equal(typeof workerListeners.get('messageerror'), 'function');
    workerListeners.get('messageerror')({ data: 'deserialization failure' });
    await assert.rejects(() => loadPromise, /could not be deserialized/i);

    const recent = getRecentErrors();
    assert.ok(
      recent.some((e) => e.scope === 'browser-neural-tts' && /Abandoned/.test(e.message) && e.error?.name === 'RangeError'),
      'should log abandoned worker error',
    );
    assert.ok(
      recent.some((e) => e.scope === 'browser-neural-tts' && /Stale/.test(e.message) && e.error?.name === 'RuntimeError'),
      'should log stale worker error',
    );
    assert.ok(
      recent.some((e) => e.scope === 'browser-neural-tts' && /deserialized/i.test(e.message)),
      'should log messageerror event',
    );
  });

  it('state.js and modal-shell.js log caught errors via diag.js instead of swallowing them', () => {
    globalThis.localStorage = {
      getItem() {
        throw new Error('storage read blocked');
      },
      setItem() {
        throw new Error('QuotaExceededError');
      },
    };
    assert.equal(store.get('theme', 'paper'), 'paper');
    store.set('theme', 'night');

    const modalEl = createMockElement('modal');
    modalEl.hidden = true;
    const titleEl = createMockElement('modal-title');
    const bodyEl = createMockElement('modal-body');
    const cardEl = createMockElement('modal-card');
    cardEl.querySelectorAll = () => [];
    modalEl.querySelector = (sel) => (sel === '.modal-card' ? cardEl : null);

    globalThis.document = {
      activeElement: null,
      body: { children: [modalEl] },
      querySelector(sel) {
        if (sel === '#modal') return modalEl;
        if (sel === '#modal-title') return titleEl;
        if (sel === '#modal-body') return bodyEl;
        return null;
      },
      querySelectorAll: () => [],
    };

    openModal('Test', '<p>hi</p>', {
      onClose: () => {
        throw new Error('onClose exploded');
      },
    });
    closeModal({ restore: false });

    const recent = getRecentErrors();
    assert.ok(recent.some((e) => e.scope === 'state' && /read preference/.test(e.message)));
    assert.ok(recent.some((e) => e.scope === 'state' && /save preference/.test(e.message)));
    assert.ok(recent.some((e) => e.scope === 'modal-shell' && /onClose/.test(e.message)));
  });

  it('extension options.js catches async DOM rejections and supports Diagnostics render/copy/clear', async () => {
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

    const doc = {
      documentElement: { dataset: {} },
      querySelector: (sel) => elements.get(sel) || null,
    };
    const chromeApi = {
      runtime: { id: 'ext-123' },
      storage: {
        local: {
          async get() { return {}; },
          async set() { throw new Error('storage write failure'); },
        },
      },
    };
    const nav = {
      clipboard: {
        async writeText(text) { copiedText = text; },
      },
    };

    const controller = createOptionsController({
      doc,
      win: { matchMedia: () => ({ matches: false }) },
      chromeApi,
      nav,
    });
    controller.bind();
    await controller.init();

    assert.match(elements.get('#diag-list').innerHTML, /No recent errors recorded/);

    // Trigger an async DOM handler rejection (#btn-reset calls storage.local.set which throws).
    await elements.get('#btn-reset').click();
    assert.ok(
      getExtErrors().some((e) => e.scope === 'extension-options' && /Reset settings failed/.test(e.message)),
      'async DOM handler rejection should be caught and recorded in diag.js',
    );
    assert.match(elements.get('#diag-count').textContent, /1 event/);
    assert.match(elements.get('#diag-list').innerHTML, /Reset settings failed/);

    // Copy diagnostics bundle.
    await elements.get('#btn-copy-diag').click();
    const parsed = JSON.parse(copiedText);
    assert.equal(parsed.source, 'extension-options');
    assert.equal(parsed.count, 1);
    assert.equal(parsed.entries[0].scope, 'extension-options');

    // Clear diagnostics.
    await elements.get('#btn-clear-diag').click();
    assert.equal(getExtErrors().length, 0);
    assert.match(elements.get('#diag-list').innerHTML, /No recent errors recorded/);
    assert.match(elements.get('#diag-count').textContent, /0 events/);
  });

  it('extension popup.js catches async DOM listener rejections in diag.js', async () => {
    const elements = new Map([
      ['#btn-theme', createMockElement('btn-theme')],
      ['#btn-retry', createMockElement('btn-retry')],
    ]);
    const doc = {
      documentElement: { dataset: {} },
      querySelector: (sel) => elements.get(sel) || null,
      querySelectorAll: () => [],
    };
    const chromeApi = {
      runtime: {
        sendMessage: async () => { throw new Error('bg unreachable'); },
        openOptionsPage: async () => { throw new Error('options unavailable'); },
      },
      storage: {
        local: {
          async get() { return {}; },
          async set() { throw new Error('theme storage failed'); },
        },
      },
    };

    const controller = createPopupController({
      doc,
      win: { addEventListener() {} },
      chromeApi,
    });
    controller.bind();

    await elements.get('#btn-theme').click();
    assert.ok(
      getExtErrors().some((e) => e.scope === 'extension-popup' && /Cycle theme failed/.test(e.message)),
      'popup async click handler should catch rejection and log to diag.js',
    );
  });

  it('web Settings modal Diagnostics section displays, copies, and clears buffered errors', async () => {
    const err = new Error('Explain timed out');
    err.requestId = 'req-web-diag-7';
    logError('reader', 'Grammar explanation failed', err);
    logWarn('speech', 'Fallback voice used');

    let copied = '';
    Object.defineProperty(globalThis, 'navigator', {
      value: {
        clipboard: {
          async writeText(text) { copied = text; },
        },
      },
      configurable: true,
    });

    const elements = new Map();
    const modalBody = createMockElement('modal-body');
    const modalEl = createMockElement('modal');
    modalEl.hidden = true;
    const modalTitle = createMockElement('modal-title');
    const cardEl = createMockElement('modal-card');
    cardEl.querySelectorAll = () => [];
    modalEl.querySelector = (sel) => (sel === '.modal-card' ? cardEl : null);

    // Capture innerHTML when openModal renders Settings and wire mock sub-elements.
    const diagList = createMockElement('settings-diag-list');
    const diagCount = createMockElement('settings-diag-count');
    const diagStatus = createMockElement('settings-diag-status');
    const diagCopy = createMockElement('settings-diag-copy');
    const diagClear = createMockElement('settings-diag-clear');
    const saveBtn = createMockElement('settings-save');
    const clearKeyBtn = createMockElement('settings-clear');
    const clearLookupBtn = createMockElement('set-lookup-clear');
    const quitBtn = createMockElement('settings-quit');

    elements.set('#modal', modalEl);
    elements.set('#modal-title', modalTitle);
    elements.set('#modal-body', modalBody);
    elements.set('#settings-diag-list', diagList);
    elements.set('#settings-diag-count', diagCount);
    elements.set('#settings-diag-status', diagStatus);
    elements.set('#settings-diag-copy', diagCopy);
    elements.set('#settings-diag-clear', diagClear);
    elements.set('#settings-save', saveBtn);
    elements.set('#settings-clear', clearKeyBtn);
    elements.set('#set-lookup-clear', clearLookupBtn);
    elements.set('#settings-quit', quitBtn);

    const liveRegions = new Map();
    globalThis.document = {
      activeElement: null,
      body: {
        children: [modalEl],
        appendChild(el) {
          if (el?.id) liveRegions.set(el.id, el);
          return el;
        },
      },
      getElementById: (id) => liveRegions.get(id) || elements.get(`#${id}`) || null,
      createElement: () => createMockElement(''),
      querySelector: (sel) => elements.get(sel) || null,
      querySelectorAll: () => [],
    };
    globalThis.fetch = async (url) => ({
      ok: true,
      status: 200,
      headers: createHeaders(),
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

    assert.match(modalBody.innerHTML, /Diagnostics/);
    assert.match(modalBody.innerHTML, /req:req-web-diag-7/);
    assert.match(modalBody.innerHTML, /Grammar explanation failed/);

    await diagCopy.click();
    const bundle = JSON.parse(copied);
    assert.equal(bundle.source, 'web-ui');
    assert.equal(bundle.count, 2);
    assert.ok(bundle.entries.some((e) => e.error?.requestId === 'req-web-diag-7'));

    await diagClear.click();
    assert.equal(getRecentErrors().length, 0);
    assert.match(diagList.innerHTML, /No recent errors recorded/);
    assert.match(diagCount.innerHTML, /0 events/);
  });
});

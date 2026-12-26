import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  STORAGE_SERVER_KEY,
  STORAGE_THEME_KEY,
  bootOptionsPage,
  createOptionsController,
} from '../../packages/extension/options.js';

function createMockElement(id, { value = '', hidden = false } = {}) {
  const attrs = new Map();
  const listeners = new Map();
  return {
    id,
    value,
    hidden,
    disabled: false,
    textContent: '',
    className: '',
    focused: false,
    setAttribute(name, val) {
      attrs.set(name, String(val));
    },
    getAttribute(name) {
      return attrs.has(name) ? attrs.get(name) : null;
    },
    removeAttribute(name) {
      attrs.delete(name);
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type);
      if (!list) return;
      listeners.set(type, list.filter((item) => item !== fn));
    },
    async click() {
      const fns = listeners.get('click') || [];
      for (const fn of fns) await fn();
    },
    async dispatch(type, event = {}) {
      const fns = listeners.get(type) || [];
      for (const fn of fns) await fn(event);
    },
    focus() {
      this.focused = true;
    },
  };
}

function createHarness({
  stored = {},
  darkMode = false,
  runtimeId = 'abcdefghijklmnop',
  runtimeUrl = null,
  includeForm = false,
  includeCopyStatus = false,
  clipboardShouldFail = false,
  probeServerImpl,
  discoverServerImpl,
} = {}) {
  const storage = { ...stored };
  const serverUrlInput = createMockElement('server-url');
  serverUrlInput.setAttribute('aria-describedby', 'server-url-help');
  const elements = new Map([
    ['#server-url', serverUrlInput],
    ['#status-msg', createMockElement('status-msg', { hidden: true })],
    ['#ext-id', createMockElement('ext-id')],
    ['#btn-save', createMockElement('btn-save')],
    ['#btn-test', createMockElement('btn-test')],
    ['#btn-reset', createMockElement('btn-reset')],
    ['#btn-copy-id', createMockElement('btn-copy-id')],
  ]);
  if (includeForm) {
    elements.set('#server-form', createMockElement('server-form'));
  }
  if (includeCopyStatus) {
    elements.set('#copy-status-msg', createMockElement('copy-status-msg', { hidden: true }));
  }

  const doc = {
    documentElement: { dataset: {} },
    querySelector(sel) {
      return elements.get(sel) || null;
    },
  };
  const win = {
    matchMedia: () => ({ matches: darkMode }),
  };
  const runtime = { id: runtimeId };
  if (typeof runtimeUrl === 'function') {
    runtime.getURL = runtimeUrl;
  } else if (typeof runtimeUrl === 'string') {
    runtime.getURL = () => runtimeUrl;
  }
  const chromeApi = {
    runtime,
    storage: {
      local: {
        async get(keys) {
          const out = {};
          for (const key of keys) {
            if (key in storage) out[key] = storage[key];
          }
          return out;
        },
        async set(values) {
          Object.assign(storage, values);
        },
      },
    },
  };
  const copied = [];
  const nav = {
    clipboard: {
      async writeText(text) {
        if (clipboardShouldFail) throw new Error('clipboard denied');
        copied.push(text);
      },
    },
  };

  const controller = createOptionsController({
    doc,
    win,
    chromeApi,
    nav,
    probeServerImpl,
    discoverServerImpl,
  });
  controller.bind();

  return { controller, doc, elements, storage, copied };
}

describe('packages/extension/options.js controller', () => {
  it('initializes theme, saved server URL, and extension ID', async () => {
    const h = createHarness({
      stored: { [STORAGE_SERVER_KEY]: 'http://127.0.0.1:8787', [STORAGE_THEME_KEY]: 'sepia' },
      runtimeId: 'ext-1234',
    });
    await h.controller.init();
    assert.equal(h.doc.documentElement.dataset.theme, 'sepia');
    assert.equal(h.elements.get('#server-url').value, 'http://127.0.0.1:8787');
    assert.equal(h.elements.get('#ext-id').textContent, 'ext-1234');

    const hDark = createHarness({ darkMode: true, runtimeId: '' });
    await hDark.controller.init();
    assert.equal(hDark.doc.documentElement.dataset.theme, 'night');
    assert.equal(hDark.elements.get('#ext-id').textContent, '(unavailable)');
  });

  it('rejects non-loopback or insecure URLs and normalizes valid loopback URLs on save', async () => {
    const h = createHarness();
    const input = h.elements.get('#server-url');
    const status = h.elements.get('#status-msg');

    for (const badUrl of [
      'https://127.0.0.1:8787',
      'http://example.com:8787',
      'http://user:pass@127.0.0.1:8787',
      'http://127.0.0.1:8787/?q=1',
      'javascript:alert(1)',
    ]) {
      input.value = badUrl;
      await h.elements.get('#btn-save').click();
      assert.equal(input.getAttribute('aria-invalid'), 'true');
      assert.equal(status.className, 'status err');
      assert.match(status.textContent, /local loopback URL/i);
      assert.equal(h.storage[STORAGE_SERVER_KEY], undefined);
    }

    input.value = '  http://localhost:18787///  ';
    await h.elements.get('#btn-save').click();
    assert.equal(input.getAttribute('aria-invalid'), null);
    assert.equal(input.value, 'http://localhost:18787');
    assert.equal(h.storage[STORAGE_SERVER_KEY], 'http://localhost:18787');
    assert.equal(status.className, 'status ok');
    assert.match(status.textContent, /Saved custom server: http:\/\/localhost:18787/);

    input.value = '   ';
    await h.elements.get('#btn-save').click();
    assert.equal(h.storage[STORAGE_SERVER_KEY], '');
    assert.match(status.textContent, /automatic local server discovery/i);
  });

  it('probes custom server URLs and handles ok, origin_refused, and error states', async () => {
    const responses = [
      { ok: true, baseUrl: 'http://127.0.0.1:8787', status: { mode: 'desktop', active_pair: 'en-ja' } },
      { ok: false, code: 'origin_refused', error: 'Refused.' },
      { ok: false, error: 'Timed out' },
    ];
    let idx = 0;
    const h = createHarness({
      probeServerImpl: async () => responses[idx++],
    });
    const input = h.elements.get('#server-url');
    const status = h.elements.get('#status-msg');

    input.value = 'http://127.0.0.1:8787';
    await h.elements.get('#btn-test').click();
    assert.equal(status.className, 'status ok');
    assert.equal(status.textContent, 'Connected to http://127.0.0.1:8787 (desktop, en-ja).');

    await h.elements.get('#btn-test').click();
    assert.equal(status.className, 'status err');
    assert.match(status.textContent, /DIGLOT_ALLOWED_EXTENSION_IDS/);

    await h.elements.get('#btn-test').click();
    assert.equal(status.className, 'status err');
    assert.equal(status.textContent, 'Timed out');
  });

  it('auto-discovers local servers when server URL input is blank', async () => {
    const responses = [
      { ok: true, baseUrl: 'http://127.0.0.1:18787', status: { mode: 'web', language_pair: 'en-es' } },
      { ok: false, code: 'origin_refused', error: 'Origin blocked.' },
      { ok: false, error: '' },
    ];
    let idx = 0;
    const h = createHarness({
      discoverServerImpl: async () => responses[idx++],
    });
    const status = h.elements.get('#status-msg');

    await h.elements.get('#btn-test').click();
    assert.equal(status.className, 'status ok');
    assert.equal(status.textContent, 'Auto-discovered http://127.0.0.1:18787 (web, en-es).');

    await h.elements.get('#btn-test').click();
    assert.equal(status.className, 'status err');
    assert.match(status.textContent, /DIGLOT_ALLOWED_EXTENSION_IDS/);

    await h.elements.get('#btn-test').click();
    assert.equal(status.className, 'status err');
    assert.equal(status.textContent, 'No running Diglota server found.');
  });

  it('resets saved server URL and copies extension ID with clipboard fallback', async () => {
    const h = createHarness({
      stored: { [STORAGE_SERVER_KEY]: 'http://127.0.0.1:8787' },
      runtimeId: 'ext-copy-id',
    });
    const input = h.elements.get('#server-url');
    const status = h.elements.get('#status-msg');
    input.value = 'http://127.0.0.1:8787';

    await h.elements.get('#btn-reset').click();
    assert.equal(input.value, '');
    assert.equal(h.storage[STORAGE_SERVER_KEY], '');
    assert.equal(status.className, 'status ok');
    assert.match(status.textContent, /Reset to automatic discovery/);

    await h.elements.get('#btn-copy-id').click();
    assert.deepEqual(h.copied, ['ext-copy-id']);
    assert.equal(status.className, 'status ok');
    assert.match(status.textContent, /Copied extension ID/);

    const hFail = createHarness({ runtimeId: 'ext-copy-id', clipboardShouldFail: true });
    await hFail.elements.get('#btn-copy-id').click();
    assert.equal(hFail.elements.get('#status-msg').className, 'status');
    assert.match(hFail.elements.get('#status-msg').textContent, /Select and copy/);
  });

  it('extracts Firefox per-profile UUID from chrome.runtime.getURL("") and falls back to runtime.id', async () => {
    const firefoxUuid = '12345678-9abc-4def-8123-456789abcdef';
    const hFx = createHarness({
      runtimeId: 'clipper@diglota.local',
      runtimeUrl: `moz-extension://${firefoxUuid}/`,
      includeCopyStatus: true,
    });
    await hFx.controller.init();
    assert.equal(hFx.elements.get('#ext-id').textContent, firefoxUuid);
    await hFx.elements.get('#btn-copy-id').click();
    assert.deepEqual(hFx.copied, [firefoxUuid]);
    assert.equal(hFx.elements.get('#copy-status-msg').className, 'status ok');
    assert.match(hFx.elements.get('#copy-status-msg').textContent, /Copied extension ID/);
    assert.equal(hFx.elements.get('#status-msg').textContent, '');

    const chromeId = 'abcdefghijklmnopabcdefghijklmnop';
    const hChrome = createHarness({
      runtimeId: chromeId,
      runtimeUrl: `chrome-extension://${chromeId}/`,
    });
    await hChrome.controller.init();
    assert.equal(hChrome.elements.get('#ext-id').textContent, chromeId);

    const hThrow = createHarness({
      runtimeId: 'fallback-id',
      runtimeUrl: () => { throw new Error('getURL unavailable'); },
    });
    await hThrow.controller.init();
    assert.equal(hThrow.elements.get('#ext-id').textContent, 'fallback-id');
  });

  it('handles #server-form submit, #btn-test busy state, and setFieldError on failed custom probes', async () => {
    let resolveProbe;
    const probeStarted = new Promise((resolve) => { resolveProbe = resolve; });
    let releaseProbe;
    const probeGate = new Promise((resolve) => { releaseProbe = resolve; });

    const h = createHarness({
      includeForm: true,
      probeServerImpl: async () => {
        resolveProbe();
        await probeGate;
        return {
          ok: false,
          code: 'origin_refused',
          error: 'Diglota refused this extension origin. Firefox sends a per-profile UUID; copy the runtime ID from Clipper Settings into DIGLOT_ALLOWED_EXTENSION_IDS.',
        };
      },
    });
    const form = h.elements.get('#server-form');
    const input = h.elements.get('#server-url');
    const status = h.elements.get('#status-msg');
    const testBtn = h.elements.get('#btn-test');

    // Enter / form submit saves and prevents default navigation
    let prevented = false;
    input.value = 'http://127.0.0.1:9000';
    await form.dispatch('submit', { preventDefault: () => { prevented = true; } });
    assert.equal(prevented, true);
    assert.equal(h.storage[STORAGE_SERVER_KEY], 'http://127.0.0.1:9000');

    // handleTest sets aria-disabled="true" + aria-busy="true" while probing (preserving focus) and calls setFieldError on failure
    const testPromise = testBtn.click();
    await probeStarted;
    assert.equal(testBtn.disabled, false);
    assert.equal(testBtn.getAttribute('aria-disabled'), 'true');
    assert.equal(testBtn.getAttribute('aria-busy'), 'true');

    releaseProbe();
    await testPromise;
    assert.equal(testBtn.disabled, false);
    assert.equal(testBtn.getAttribute('aria-disabled'), null);
    assert.equal(testBtn.getAttribute('aria-busy'), null);
    assert.equal(input.getAttribute('aria-invalid'), 'true');
    assert.equal(input.getAttribute('aria-describedby'), 'server-url-help status-msg');
    assert.equal(status.className, 'status err');
    assert.match(status.textContent, /per-profile UUID/i);
    assert.match(status.textContent, /DIGLOT_ALLOWED_EXTENSION_IDS/);
  });

  it('installs global error handlers and logs init failures via diag.js during browser boot', async () => {
    const { clearRecentErrors, getRecentErrors } = await import('../../packages/extension/vendor/diag.js');
    clearRecentErrors();

    const prevDocument = globalThis.document;
    const prevChrome = globalThis.chrome;
    const prevAddEventListener = globalThis.addEventListener;
    const prevRemoveEventListener = globalThis.removeEventListener;
    const listeners = new Map();

    globalThis.addEventListener = (type, fn) => {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    };
    globalThis.removeEventListener = (type, fn) => {
      const list = listeners.get(type);
      if (list) listeners.set(type, list.filter((item) => item !== fn));
    };
    globalThis.document = {
      documentElement: { dataset: {} },
      querySelector: () => null,
    };
    globalThis.chrome = {
      runtime: { id: 'ext-boot-test' },
      storage: {
        local: {
          async get() {
            throw new Error('storage boom');
          },
          async set() {},
        },
      },
    };

    try {
      await bootOptionsPage();

      assert.equal(typeof listeners.get('error')?.[0], 'function', 'options boot should install error listener');
      assert.equal(typeof listeners.get('unhandledrejection')?.[0], 'function', 'options boot should install unhandledrejection listener');

      const entries = getRecentErrors();
      assert.ok(
        entries.some((e) => e.level === 'error' && e.scope === 'extension-options' && e.error?.message === 'storage boom'),
        `expected extension-options init error in diag log, got ${JSON.stringify(entries)}`,
      );
    } finally {
      globalThis.document = prevDocument;
      globalThis.chrome = prevChrome;
      globalThis.addEventListener = prevAddEventListener;
      globalThis.removeEventListener = prevRemoveEventListener;
      clearRecentErrors();
    }
  });

  it('renders, copies, and clears diagnostics and handles clipboard/storage error paths', async () => {
    const { clearRecentErrors, logError, logWarn } = await import('../../packages/extension/vendor/diag.js');
    clearRecentErrors();

    const diagList = createMockElement('diag-list');
    diagList.innerHTML = '';
    const diagCount = createMockElement('diag-count');
    const diagStatus = createMockElement('diag-status-msg', { hidden: true });
    const copyDiagBtn = createMockElement('btn-copy-diag');
    const clearDiagBtn = createMockElement('btn-clear-diag');

    const storage = {};
    let failSet = false;
    const elements = new Map([
      ['#server-url', createMockElement('server-url')],
      ['#status-msg', createMockElement('status-msg', { hidden: true })],
      ['#ext-id', createMockElement('ext-id')],
      ['#btn-save', createMockElement('btn-save')],
      ['#btn-reset', createMockElement('btn-reset')],
      ['#btn-copy-id', createMockElement('btn-copy-id')],
      ['#diag-count', diagCount],
      ['#diag-list', diagList],
      ['#diag-status-msg', diagStatus],
      ['#btn-copy-diag', copyDiagBtn],
      ['#btn-clear-diag', clearDiagBtn],
      ['#server-form', createMockElement('server-form')],
    ]);

    const copied = [];
    let clipboardMode = 'ok';
    const doc = {
      documentElement: { dataset: {} },
      querySelector: (sel) => elements.get(sel) || null,
    };
    const chromeApi = {
      runtime: { id: '' },
      storage: {
        local: {
          async get() { return { ...storage }; },
          async set(values) {
            if (failSet) throw new Error('storage write failed');
            Object.assign(storage, values);
          },
        },
      },
    };
    const nav = {
      get clipboard() {
        if (clipboardMode === 'missing') return undefined;
        return {
          async writeText(text) {
            if (clipboardMode === 'throw') throw new Error('denied');
            copied.push(text);
          },
        };
      },
    };

    const controller = createOptionsController({
      doc,
      win: { matchMedia: () => ({ matches: false }) },
      chromeApi,
      nav,
      discoverServerImpl: async () => ({ ok: true, baseUrl: 'http://127.0.0.1:8787', status: {} }),
    });
    controller.bind();

    // Empty diagnostics state
    controller.renderDiagnostics();
    assert.equal(diagCount.textContent, '(0 events)');
    assert.match(diagList.innerHTML, /No recent errors recorded/);

    // Single error + warn entry with requestId and different error message
    const reqErr = new Error('gateway timeout');
    reqErr.requestId = 'req-42';
    logError('extension-options', 'Probe failed', reqErr);
    controller.renderDiagnostics();
    assert.equal(diagCount.textContent, '(1 event)');
    assert.match(diagList.innerHTML, /req:req-42/);
    assert.match(diagList.innerHTML, /gateway timeout/);
    assert.match(diagList.innerHTML, /diag-badge err/);

    logWarn('sw', 'Minor warning');
    controller.renderDiagnostics();
    assert.equal(diagCount.textContent, '(2 events)');
    assert.match(diagList.innerHTML, /Minor warning/);

    // Copy diagnostics success
    await copyDiagBtn.click();
    assert.equal(copied.length, 1);
    const parsed = JSON.parse(copied[0]);
    assert.equal(parsed.source, 'extension-options');
    assert.equal(parsed.count, 2);
    assert.equal(diagStatus.className, 'status ok');

    // Copy diagnostics when clipboard API is missing
    clipboardMode = 'missing';
    await copyDiagBtn.click();
    assert.equal(diagStatus.className, 'status err');
    assert.match(diagStatus.textContent, /Could not copy diagnostics/);

    // Copy diagnostics when clipboard writeText throws
    clipboardMode = 'throw';
    await copyDiagBtn.click();
    assert.equal(diagStatus.className, 'status err');

    // Clear diagnostics
    await clearDiagBtn.click();
    assert.equal(diagCount.textContent, '(0 events)');
    assert.equal(diagStatus.textContent, 'Diagnostics cleared.');

    // handleCopyId returns early when extension ID is empty
    await controller.handleCopyId();
    assert.equal(copied.length, 1);

    // handleTest without #btn-test falls back to direct runProbe()
    await controller.handleTest();
    assert.match(elements.get('#status-msg').textContent, /Auto-discovered http:\/\/127\.0\.0\.1:8787 \(web\)\./);

    // Form submit catch path and runAsync catch path when storage.set fails
    failSet = true;
    await elements.get('#server-form').dispatch('submit', { preventDefault() {} });
    assert.equal(elements.get('#status-msg').className, 'status err');
    assert.match(elements.get('#status-msg').textContent, /storage write failed/);

    await elements.get('#btn-reset').click();
    assert.equal(elements.get('#status-msg').className, 'status err');
    assert.match(elements.get('#status-msg').textContent, /storage write failed/);

    // setStatus with missing element is a safe no-op
    controller.setStatus('ignored', 'ok', '#nonexistent-only');
    clearRecentErrors();
  });
});

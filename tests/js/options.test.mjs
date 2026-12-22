import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  STORAGE_SERVER_KEY,
  STORAGE_THEME_KEY,
  createOptionsController,
} from '../../packages/extension/options.js';

function createMockElement(id, { value = '', hidden = false } = {}) {
  const attrs = new Map();
  const listeners = new Map();
  return {
    id,
    value,
    hidden,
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
    focus() {
      this.focused = true;
    },
  };
}

function createHarness({
  stored = {},
  darkMode = false,
  runtimeId = 'abcdefghijklmnop',
  clipboardShouldFail = false,
  probeServerImpl,
  discoverServerImpl,
} = {}) {
  const storage = { ...stored };
  const elements = new Map([
    ['#server-url', createMockElement('server-url')],
    ['#status-msg', createMockElement('status-msg', { hidden: true })],
    ['#ext-id', createMockElement('ext-id')],
    ['#btn-save', createMockElement('btn-save')],
    ['#btn-test', createMockElement('btn-test')],
    ['#btn-reset', createMockElement('btn-reset')],
    ['#btn-copy-id', createMockElement('btn-copy-id')],
  ]);

  const doc = {
    documentElement: { dataset: {} },
    querySelector(sel) {
      return elements.get(sel) || null;
    },
  };
  const win = {
    matchMedia: () => ({ matches: darkMode }),
  };
  const chromeApi = {
    runtime: { id: runtimeId },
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
});

import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { DEFAULT_PAIR } from '../../packages/ui/static/js/lib/default-pair.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import { openImport } from '../../packages/ui/static/js/modals/import-modal.js';
import {
  MAX_TEXT_CHARS,
  MAX_TITLE_CHARS,
  MAX_URL_CHARS,
} from '../../packages/ui/static/js/modals/import-file.js';

function createNode(tag = 'div', { id = '', value = '', hidden = false, dataset = {} } = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set();
  return {
    tagName: tag.toUpperCase(),
    id,
    value,
    hidden,
    disabled: false,
    textContent: '',
    innerHTML: '',
    placeholder: '',
    className: '',
    focused: false,
    inert: false,
    isConnected: true,
    files: [],
    dataset: { ...dataset },
    style: { setProperty() {}, removeProperty() {} },
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => (force === undefined
        ? (classes.has(c) ? (classes.delete(c), false) : (classes.add(c), true))
        : (force ? (classes.add(c), true) : (classes.delete(c), false))),
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type);
      if (list) listeners.set(type, list.filter((f) => f !== fn));
    },
    async trigger(type, event = {}) {
      for (const fn of [...(listeners.get(type) || [])]) {
        await fn(event);
      }
    },
    focus() { this.focused = true; },
    blur() { this.focused = false; },
    closest() { return null; },
    contains(other) { return other === this; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
}

function jsonResponse(payload, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => 'application/json' },
    async json() { return payload; },
    async text() { return JSON.stringify(payload); },
  };
}

function createImportModalHarness(fetchHandler) {
  hydrateLanguage({ active: 'en-es', pairs: [DEFAULT_PAIR] });
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const prevFetch = globalThis.fetch;

  const wayLink = createNode('button', { dataset: { way: 'link' } });
  const wayFile = createNode('button', { dataset: { way: 'file' } });
  const wayPaste = createNode('button', { dataset: { way: 'paste' } });

  const nodes = {
    '#view': createNode('main', { id: 'view' }),
    '#modal': createNode('div', { id: 'modal', hidden: true }),
    '#modal-title': createNode('h2', { id: 'modal-title' }),
    '#modal-body': createNode('div', { id: 'modal-body' }),
    '#modal-close': createNode('button', { id: 'modal-close' }),
    '#popover': createNode('div', { id: 'popover', hidden: true }),
    '#selection-bar': createNode('div', { id: 'selection-bar', hidden: true }),
    '#activity': createNode('div', { id: 'activity', hidden: true }),
    '#palette': createNode('div', { id: 'palette', hidden: true }),
    '#toast': createNode('div', { id: 'toast', hidden: true }),
    '#import-form': createNode('div', { id: 'import-form' }),
    '#import-link-fields': createNode('div', { id: 'import-link-fields' }),
    '#import-file-fields': createNode('div', { id: 'import-file-fields', hidden: true }),
    '#import-paste-fields': createNode('div', { id: 'import-paste-fields', hidden: true }),
    '#import-source-field': createNode('div', { id: 'import-source-field', hidden: true }),
    '#import-lede': createNode('p', { id: 'import-lede' }),
    '#import-title-note': createNode('span', { id: 'import-title-note' }),
    '#import-url': createNode('input', { id: 'import-url' }),
    '#import-url-error': createNode('p', { id: 'import-url-error', hidden: true }),
    '#import-link-preflight': createNode('div', { id: 'import-link-preflight' }),
    '#import-preview-btn': createNode('button', { id: 'import-preview-btn' }),
    '#import-file-input': createNode('input', { id: 'import-file-input' }),
    '#import-dropzone': createNode('div', { id: 'import-dropzone' }),
    '#import-file-status': createNode('div', { id: 'import-file-status' }),
    '#import-file-error': createNode('p', { id: 'import-file-error', hidden: true }),
    '#import-diglot-callout': createNode('div', { id: 'import-diglot-callout', hidden: true }),
    '#import-chapter-field': createNode('div', { id: 'import-chapter-field', hidden: true }),
    '#import-chapter': createNode('select', { id: 'import-chapter' }),
    '#import-chapter-preview': createNode('p', { id: 'import-chapter-preview', hidden: true }),
    '#import-text': createNode('textarea', { id: 'import-text' }),
    '#import-text-error': createNode('p', { id: 'import-text-error', hidden: true }),
    '#import-paste-preflight': createNode('div', { id: 'import-paste-preflight' }),
    '#import-paste-preview-btn': createNode('button', { id: 'import-paste-preview-btn' }),
    '#import-title': createNode('input', { id: 'import-title' }),
    '#import-title-error': createNode('p', { id: 'import-title-error', hidden: true }),
    '#import-source-url': createNode('input', { id: 'import-source-url' }),
    '#import-source-url-error': createNode('p', { id: 'import-source-url-error', hidden: true }),
    '#import-pair-base': createNode('select', { id: 'import-pair-base', value: 'en' }),
    '#import-pair-target': createNode('select', { id: 'import-pair-target', value: 'es' }),
    '#import-pair-swap': createNode('button', { id: 'import-pair-swap' }),
    '#import-go': createNode('button', { id: 'import-go' }),
    '#import-job': createNode('div', { id: 'import-job' }),
  };
  const bySelector = new Map(Object.entries(nodes));
  const body = createNode('body');
  body.children = [nodes['#modal'], nodes['#view']];
  body.contains = () => true;
  body.appendChild = (el) => {
    body.children.push(el);
    if (el?.id) bySelector.set(`#${el.id}`, el);
    return el;
  };
  body.removeChild = (el) => {
    body.children = body.children.filter((c) => c !== el);
    return el;
  };

  const doc = {
    body,
    documentElement: createNode('html'),
    activeElement: null,
    getElementById: (id) => bySelector.get(`#${id}`) || null,
    querySelector: (sel) => bySelector.get(sel) || null,
    querySelectorAll: (sel) => (sel === '[data-way]' ? [wayLink, wayFile, wayPaste] : []),
    addEventListener() {},
    removeEventListener() {},
    createElement: (tag) => createNode(tag),
  };

  const calls = [];
  globalThis.document = doc;
  globalThis.window = new EventTarget();
  globalThis.fetch = async (url, opts = {}) => {
    if (url === '/api/import/options') {
      return jsonResponse({
        default_level: 'B1',
        min_ratio: 0.15,
        max_ratio: 0.75,
        levels: [{ code: 'B1', name: 'Intermediate', grammar: 'Past', suggested_ratio: 0.35 }],
        amounts: [],
        weaves: [],
      });
    }
    if (url === '/api/import/preview') {
      return jsonResponse({ level: 'B1', ratio: 0.35, weave: 'default', weave_name: 'Default', description: '' });
    }
    calls.push({ url, opts });
    if (fetchHandler) return fetchHandler(url, opts);
    return jsonResponse({});
  };

  return {
    nodes,
    wayLink,
    wayFile,
    wayPaste,
    calls,
    restore() {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    },
  };
}

describe('Web import modal upper-bound validation', () => {
  it('renders maxlength attributes on #import-url, #import-title, and #import-source-url', async () => {
    const h = createImportModalHarness();
    try {
      await openImport('', '', { mode: 'link' });
      const html = h.nodes['#import-form'].innerHTML;
      assert.match(html, new RegExp(`id="import-url"[^>]*maxlength="${MAX_URL_CHARS}"`));
      assert.match(html, new RegExp(`id="import-title"[^>]*maxlength="${MAX_TITLE_CHARS}"`));
      assert.match(html, new RegExp(`id="import-source-url"[^>]*maxlength="${MAX_URL_CHARS}"`));
      assert.match(html, /id="import-title-error"/);
      assert.match(html, /id="import-source-url-error"/);
    } finally {
      h.restore();
    }
  });

  it('blocks oversized pasted text on both preview and submit with an inline character-count error', async () => {
    const h = createImportModalHarness();
    try {
      await openImport('', '', { mode: 'paste' });
      h.nodes['#import-text'].value = 'a'.repeat(MAX_TEXT_CHARS + 25);

      await h.nodes['#import-paste-preview-btn'].trigger('click');
      assert.equal(h.calls.length, 0, 'preflight must not call /api/import/inspect for oversized paste');
      assert.equal(h.nodes['#import-text-error'].hidden, false);
      assert.match(h.nodes['#import-text-error'].textContent, /500,025/);
      assert.match(h.nodes['#import-text-error'].textContent, /500,000/);

      await h.nodes['#import-go'].trigger('click');
      assert.equal(h.calls.length, 0, 'submit must not call /api/import for oversized paste');
      assert.equal(h.nodes['#import-text-error'].hidden, false);
      assert.equal(h.nodes['#import-text'].getAttribute('aria-invalid'), 'true');
    } finally {
      h.restore();
    }
  });

  it('blocks oversized URL, title, and source URL before calling /api/import or /api/import/inspect', async () => {
    const h = createImportModalHarness();
    try {
      await openImport('', '', { mode: 'link' });

      // 1) Oversized URL in link mode
      h.nodes['#import-url'].value = `https://example.com/${'x'.repeat(MAX_URL_CHARS)}`;
      await h.nodes['#import-preview-btn'].trigger('click');
      assert.equal(h.calls.length, 0);
      assert.equal(h.nodes['#import-url-error'].hidden, false);
      assert.match(h.nodes['#import-url-error'].textContent, /2,048/);

      await h.nodes['#import-go'].trigger('click');
      assert.equal(h.calls.length, 0);

      // 2) Oversized title in link mode
      h.nodes['#import-url'].value = 'https://example.com/ok';
      h.nodes['#import-title'].value = 'T'.repeat(MAX_TITLE_CHARS + 5);
      await h.nodes['#import-preview-btn'].trigger('click');
      assert.equal(h.calls.length, 0);
      assert.equal(h.nodes['#import-title-error'].hidden, false);
      assert.match(h.nodes['#import-title-error'].textContent, /405/);
      assert.match(h.nodes['#import-title-error'].textContent, /400/);

      await h.nodes['#import-go'].trigger('click');
      assert.equal(h.calls.length, 0);

      // 3) Oversized source URL in paste mode
      await h.wayPaste.trigger('click');
      h.nodes['#import-title'].value = 'Valid Title';
      h.nodes['#import-text'].value = 'Readable prose paragraph with plenty of words. '.repeat(20);
      h.nodes['#import-source-url'].value = `https://example.com/${'y'.repeat(MAX_URL_CHARS)}`;

      await h.nodes['#import-paste-preview-btn'].trigger('click');
      assert.equal(h.calls.length, 0);
      assert.equal(h.nodes['#import-source-url-error'].hidden, false);
      assert.match(h.nodes['#import-source-url-error'].textContent, /2,048/);

      await h.nodes['#import-go'].trigger('click');
      assert.equal(h.calls.length, 0);
    } finally {
      h.restore();
    }
  });

  it('defensively warns and blocks submit when an extracted file chapter exceeds MAX_TEXT_CHARS', async () => {
    const oversizedChapter = 'word '.repeat(100_050); // 500,250 chars
    const h = createImportModalHarness(async (url) => {
      if (url === '/api/import/extract') {
        return jsonResponse({
          title: 'Oversized Doc',
          kind: 'txt',
          is_diglot: false,
          chapters: [
            {
              index: 0,
              title: 'Huge Chapter',
              words: 100_050,
              preview: 'word word word ...',
              text: oversizedChapter,
            },
          ],
        });
      }
      return jsonResponse({});
    });

    try {
      await openImport('', '', { mode: 'file' });
      const fakeFile = {
        name: 'huge.txt',
        async arrayBuffer() {
          return new TextEncoder().encode('placeholder').buffer;
        },
      };
      h.nodes['#import-file-input'].files = [fakeFile];
      await h.nodes['#import-file-input'].trigger('change');
      await new Promise((r) => setTimeout(r, 20));

      assert.equal(h.calls.length, 1);
      assert.equal(h.calls[0].url, '/api/import/extract');
      assert.equal(h.nodes['#import-chapter-preview'].hidden, false);
      assert.match(h.nodes['#import-chapter-preview'].innerHTML, /import-chapter-warn/);
      assert.match(h.nodes['#import-chapter-preview'].innerHTML, /500,000/);
      assert.equal(h.nodes['#import-go'].getAttribute('aria-disabled'), 'true');

      await h.nodes['#import-go'].trigger('click');
      assert.equal(h.calls.length, 1, 'submit must stay blocked and not call /api/import');
    } finally {
      h.restore();
    }
  });
});

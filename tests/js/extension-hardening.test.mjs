import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

import { discoverServer, probeServer } from '../../packages/extension/lib/server.js';
import { patchActiveJobCard, renderJobCardHtml } from '../../packages/extension/vendor/job-card.js';

describe('Wave 10E: lib/server.js custom savedUrl & Firefox 403 diagnostics', () => {
  it('probes only normalizedSaved when savedUrl is non-empty and valid without falling back', async () => {
    const probedUrls = [];
    const res = await discoverServer({
      savedUrl: 'http://127.0.0.1:9000/',
      lastBaseUrl: 'http://127.0.0.1:18787',
      fetchImpl: async (url) => {
        probedUrls.push(url);
        if (url === 'http://127.0.0.1:9000/api/status') {
          throw new Error('ECONNREFUSED');
        }
        return { ok: true, status: 200, json: async () => ({ app: 'diglota', mode: 'web' }) };
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.baseUrl, 'http://127.0.0.1:9000');
    assert.equal(res.error, 'ECONNREFUSED');
    assert.deepEqual(probedUrls, ['http://127.0.0.1:9000/api/status']);
  });

  it('preserves Firefox UUID diagnostic hint from HTTP 403 response detail', async () => {
    const serverDetail = (
      'extension origin refused: Firefox sends a per-profile UUID rather than the '
      + 'manifest add-on ID; copy the runtime ID from Clipper Settings into '
      + 'DIGLOT_ALLOWED_EXTENSION_IDS.'
    );
    const res = await probeServer('http://127.0.0.1:8787', {
      fetchImpl: async () => ({
        ok: false,
        status: 403,
        json: async () => ({ detail: serverDetail }),
      }),
    });
    assert.equal(res.ok, false);
    assert.equal(res.code, 'origin_refused');
    assert.equal(res.detail, serverDetail);
    assert.match(res.error, /per-profile UUID/i);
    assert.match(res.error, /DIGLOT_ALLOWED_EXTENSION_IDS/);
  });
});

describe('Wave 10E: popup.html ARIA & options.html markup invariants', () => {
  it('has zero <button> descendants inside role="alert" or role="status" in popup.html', () => {
    const html = fs.readFileSync(path.resolve('packages/extension/popup.html'), 'utf8');
    // Verify outer containers with buttons no longer carry role="alert" or role="status"
    assert.doesNotMatch(html, /id="offline-panel"[^>]*role="(alert|status)"/);
    assert.doesNotMatch(html, /id="llm-warning"[^>]*role="(alert|status)"/);
    assert.doesNotMatch(html, /id="capture-error"[^>]*role="(alert|status)"/);
    assert.doesNotMatch(html, /id="clip-lang-mismatch"[^>]*role="(alert|status)"/);
    assert.match(html, /id="status-dot"[^>]*aria-hidden="true"/);
    assert.match(html, /id="status-sr"/);
    assert.match(html, /id="selection-hint"[^>]*hidden/);
  });

  it('has form wrapper, aria-describedby, no aria-labelledby on code, and copy-status-msg in options.html', () => {
    const html = fs.readFileSync(path.resolve('packages/extension/options.html'), 'utf8');
    assert.match(html, /<form id="server-form" novalidate>/);
    assert.match(html, /id="server-url"[^>]*aria-describedby="server-url-help"/);
    assert.match(html, /id="server-url-help"/);
    assert.match(html, /<button type="submit" class="btn primary" id="btn-save">/);
    assert.doesNotMatch(html, /id="ext-id"[^>]*aria-labelledby=/);
    assert.match(html, /id="btn-copy-id">Copy extension ID<\/button>/);
    assert.match(html, /id="copy-status-msg"/);
    assert.doesNotMatch(html, /id="copy-status-msg"[^>]*role="status"/);
    assert.match(html, /id="live-polite"[^>]*role="status"[^>]*aria-live="polite"/);
    assert.match(html, /id="live-assertive"[^>]*role="alert"[^>]*aria-live="assertive"/);
    assert.match(html, /per-profile UUID/i);
  });

  it('wraps inline code, uses semantic h2 section headings, and defines forced-colors styles in options.html', () => {
    const html = fs.readFileSync(path.resolve('packages/extension/options.html'), 'utf8');
    assert.match(html, /\bcode\s*\{[^}]*overflow-wrap:\s*anywhere;[^}]*word-break:\s*break-word;/s);
    assert.match(html, /\.field\s+\.field-label\s*\{[^}]*margin-top:\s*0;/s);
    assert.match(html, /<section class="card" aria-labelledby="ext-id-label">/);
    assert.match(html, /<h2 class="field-label" id="ext-id-label">Extension ID<\/h2>/);
    assert.match(html, /<h2 class="field-label" id="diag-heading">Diagnostics\s*<span class="muted" id="diag-count">\(0 events\)<\/span><\/h2>/);

    const fcIdx = html.indexOf('@media (forced-colors: active)');
    assert.ok(fcIdx >= 0, 'options.html must define @media (forced-colors: active)');
    const fcBlock = html.slice(fcIdx, html.indexOf('</style>', fcIdx));
    assert.doesNotMatch(fcBlock, /\.btn\.primary\s*\{/);
    assert.match(fcBlock, /\.card,\s*code\.id-box,\s*\.diag-item\s*\{[^}]*border-color:\s*CanvasText;/s);
    assert.match(fcBlock, /\.field input\[aria-invalid="true"\]\s*\{[^}]*border-color:\s*Mark;/s);
    assert.match(fcBlock, /\.diag-badge\.err\s*\{[^}]*Mark/s);
  });

  it('unsticks header.head and resets scroll-padding-top on short or narrow viewports in popup.css', () => {
    const css = fs.readFileSync(path.resolve('packages/extension/popup.css'), 'utf8');
    assert.match(
      css,
      /@media\s*\(max-width:\s*376px\)\s*\{[^}]*\.head\s*\{[^}]*position:\s*static;[^}]*top:\s*auto;/s,
    );
    assert.match(
      css,
      /@media\s*\(max-width:\s*376px\)\s*\{\s*html,\s*body\s*\{\s*scroll-padding-top:\s*12px;\s*\}\s*\}/,
    );
    assert.match(
      css,
      /@media\s*\(max-height:\s*500px\)\s*\{[\s\S]*html,\s*body\s*\{\s*scroll-padding-top:\s*12px;\s*\}[\s\S]*\.head\s*\{[^}]*position:\s*static;[^}]*top:\s*auto;/,
    );
  });
});

describe('Wave 10E: vendor/job-card.js in-place patching', () => {
  it('patches running job card elapsed, step, progressbar aria-valuenow, and bar width without replacing node', () => {
    const html = renderJobCardHtml({
      id: 'j1',
      status: 'running',
      title: 'Long Essay Title',
      step: 'Weaving',
      detail: 'Chunk 1/4',
      fraction: 0.25,
      elapsed: 12,
    });
    assert.match(html, /data-job-step/);
    assert.match(html, /data-job-progress/);
    assert.match(html, /data-job-progress-fill/);
    assert.match(html, /data-job-elapsed/);

    const elapsedEl = { textContent: '12s' };
    const stepEl = { textContent: 'Weaving. Chunk 1/4' };
    const progressAttrs = new Map([['aria-valuenow', '25']]);
    const progressEl = {
      setAttribute: (k, v) => progressAttrs.set(k, String(v)),
      getAttribute: (k) => progressAttrs.get(k) || null,
    };
    const fillEl = { style: { width: '25%' } };
    const cardNode = {
      dataset: { jobStatus: 'running' },
      querySelector(sel) {
        if (sel === '[data-job-elapsed]') return elapsedEl;
        if (sel === '[data-job-step]') return stepEl;
        if (sel === '[data-job-progress]') return progressEl;
        if (sel === '[data-job-progress-fill]') return fillEl;
        return null;
      },
    };

    const patched = patchActiveJobCard(cardNode, {
      id: 'j1',
      status: 'running',
      title: 'Long Essay Title',
      step: 'Weaving',
      detail: 'Chunk 3/4',
      fraction: 0.75,
      elapsed: 45,
    });
    assert.equal(patched, true);
    assert.equal(elapsedEl.textContent, '45s');
    assert.equal(stepEl.textContent, 'Weaving. Chunk 3/4');
    assert.equal(progressEl.getAttribute('aria-valuenow'), '75');
    assert.equal(fillEl.style.width, '75%');

    // Status change returns false so caller replaces node
    const notPatched = patchActiveJobCard(cardNode, {
      id: 'j1',
      status: 'done',
      title: 'Long Essay Title',
      elapsed: 50,
    });
    assert.equal(notPatched, false);
  });
});

describe('Wave 10E: popup.js selection gating, options retry, focus handoffs, and live announcements', () => {
  it('gates selection-mode submit on inspect.ok, links #selection-hint, retries failed options, and announces #llm-warning', async () => {
    const { execFileSync } = await import('node:child_process');
    const script = `
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const importLocal = (rel) => import(pathToFileURL(path.resolve(rel)).href);

const byId = new Map();
let activeEl = null;

function makeEl(id = '', tag = 'div', attrs = {}) {
  const listeners = new Map();
  const attrMap = new Map(Object.entries(attrs));
  const classSet = new Set();
  const el = {
    id,
    tagName: tag.toUpperCase(),
    hidden: false,
    disabled: false,
    value: '',
    textContent: '',
    _innerHTML: '',
    dataset: {},
    children: [],
    parentNode: null,
    style: {},
    classList: {
      add: (c) => classSet.add(c),
      remove: (c) => classSet.delete(c),
      toggle: (c, f) => (f ? classSet.add(c) : classSet.delete(c)),
      contains: (c) => classSet.has(c),
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type);
      if (list) listeners.set(type, list.filter((x) => x !== fn));
    },
    async trigger(type, event = {}) {
      for (const fn of listeners.get(type) || []) await fn({ target: el, ...event });
    },
    setAttribute(k, v) { attrMap.set(k, String(v)); },
    getAttribute(k) { return attrMap.has(k) ? attrMap.get(k) : null; },
    removeAttribute(k) { attrMap.delete(k); },
    focus() { activeEl = el; },
    contains(other) {
      if (other === el) return true;
      return el.children.some((c) => c.contains && c.contains(other));
    },
    closest(sel) {
      let cur = el;
      while (cur) {
        if (sel === '[hidden]' && cur.hidden) return cur;
        if (sel === '[data-job-id]' && cur.dataset?.jobId) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    appendChild(child) {
      child.parentNode = el;
      el.children.push(child);
      return child;
    },
    insertBefore(child, ref) {
      const idx = el.children.indexOf(child);
      if (idx >= 0) el.children.splice(idx, 1);
      child.parentNode = el;
      const refIdx = ref ? el.children.indexOf(ref) : -1;
      if (refIdx >= 0) el.children.splice(refIdx, 0, child);
      else el.children.push(child);
      return child;
    },
    replaceChild(next, old) {
      el.replaceChildCount = (el.replaceChildCount || 0) + 1;
      const idx = el.children.indexOf(old);
      if (idx >= 0) {
        old.parentNode = null;
        next.parentNode = el;
        el.children[idx] = next;
      }
      return old;
    },
    replaceChildren() {
      for (const c of el.children) c.parentNode = null;
      el.children = [];
    },
    remove() {
      if (el.parentNode) {
        const idx = el.parentNode.children.indexOf(el);
        if (idx >= 0) el.parentNode.children.splice(idx, 1);
        el.parentNode = null;
      }
    },
    scrollIntoView() {},
    querySelector(sel) {
      if (sel.startsWith('#')) {
        const target = byId.get(sel.slice(1)) || null;
        return target && el.contains(target) ? target : null;
      }
      if (sel === '[data-mode="selection"]') return modeSel;
      if (sel === '[data-mode].active') return [modePage, modeSel, modeEdit].find((b) => b.classList.contains('active')) || null;
      if (sel === '[data-mode]') return modePage;
      for (const c of el.children) {
        if (sel === '[data-job-elapsed]' && c.dataset?.jobElapsed !== undefined) return c;
        if (sel === '[data-job-step]' && c.dataset?.jobStep !== undefined) return c;
        if (sel === '[data-job-progress]' && c.dataset?.jobProgress !== undefined) return c;
        if (sel === '[data-job-progress-fill]' && c.dataset?.jobProgressFill !== undefined) return c;
        if (sel === '[data-job-cancel]' && c.dataset?.jobCancel) return c;
        if (sel === '[data-job-dismiss]' && c.dataset?.jobDismiss) return c;
        if (sel === '#btn-retry-options' && c.id === 'btn-retry-options') return c;
        const found = c.querySelector ? c.querySelector(sel) : null;
        if (found) return found;
      }
      return null;
    },
    querySelectorAll(sel) {
      if (sel === '[data-mode]') return [modePage, modeSel, modeEdit];
      return [];
    },
    get innerHTML() { return el._innerHTML; },
    set innerHTML(val) {
      el._innerHTML = String(val);
      el.replaceChildren();
      if (el.id === 'weave-controls-host' && val.includes('btn-retry-options')) {
        const retry = makeEl('btn-retry-options', 'button');
        byId.set('btn-retry-options', retry);
        el.appendChild(retry);
      }
      if (val.includes('data-job-id="')) {
        const idMatch = val.match(/data-job-id="([^"]+)"/);
        const statusMatch = val.match(/data-job-status="([^"]+)"/);
        const card = makeEl('', 'div');
        card.dataset.jobId = idMatch ? idMatch[1] : '';
        card.dataset.jobStatus = statusMatch ? statusMatch[1] : '';
        const step = makeEl('', 'div'); step.dataset.jobStep = '';
        const prog = makeEl('', 'div'); prog.dataset.jobProgress = '';
        const fill = makeEl('', 'i'); fill.dataset.jobProgressFill = '';
        const elapsed = makeEl('', 'div'); elapsed.dataset.jobElapsed = '';
        const cancel = makeEl('', 'button'); cancel.dataset.jobCancel = card.dataset.jobId;
        prog.appendChild(fill);
        card.appendChild(step);
        card.appendChild(prog);
        card.appendChild(elapsed);
        card.appendChild(cancel);
        el.appendChild(card);
      }
    },
    get firstElementChild() { return el.children[0] || null; },
  };
  if (id) byId.set(id, el);
  return el;
}

const modePage = makeEl('', 'button'); modePage.dataset.mode = 'page'; modePage.classList.add('active');
const modeSel = makeEl('', 'button'); modeSel.dataset.mode = 'selection'; modeSel.disabled = true;
const modeEdit = makeEl('', 'button'); modeEdit.dataset.mode = 'edit';

const ids = [
  'status-pill', 'status-text', 'status-sr', 'btn-theme', 'btn-options',
  'offline-panel', 'offline-title', 'offline-desc', 'btn-retry', 'btn-offline-options',
  'llm-warning', 'btn-open-app-settings', 'capture-section', 'mode-chips', 'selection-hint',
  'capture-loading', 'capture-error', 'capture-error-text', 'btn-switch-edit',
  'capture-ready', 'clip-title', 'clip-meta', 'clip-warnings', 'clip-lang-mismatch',
  'excerpt-box', 'clip-excerpt', 'edit-text-field', 'clip-text',
  'weave-section', 'clip-pair-row', 'clip-pair-select', 'weave-controls-host',
  'btn-submit', 'submit-error', 'jobs-section', 'btn-open-library', 'jobs-error', 'jobs-list',
  'live-polite', 'live-assertive',
];
for (const id of ids) makeEl(id);
byId.get('offline-panel').appendChild(byId.get('btn-retry'));
byId.get('capture-error').appendChild(byId.get('btn-switch-edit'));
byId.get('capture-ready').appendChild(byId.get('clip-title'));
byId.get('capture-ready').appendChild(byId.get('edit-text-field'));
byId.get('edit-text-field').appendChild(byId.get('clip-text'));
byId.get('capture-section').appendChild(byId.get('mode-chips'));
byId.get('capture-section').appendChild(byId.get('capture-error'));
byId.get('capture-section').appendChild(byId.get('capture-ready'));
byId.get('mode-chips').appendChild(modePage);
byId.get('mode-chips').appendChild(modeSel);
byId.get('mode-chips').appendChild(modeEdit);
byId.get('jobs-section').appendChild(byId.get('jobs-list'));

const windowListeners = new Map();
globalThis.window = {
  matchMedia: () => ({ matches: false }),
  addEventListener: (t, fn) => {
    if (!windowListeners.has(t)) windowListeners.set(t, []);
    windowListeners.get(t).push(fn);
  },
};
globalThis.document = {
  documentElement: { dataset: {} },
  body: makeEl('body', 'body'),
  get activeElement() { return activeEl || this.body; },
  getElementById: (id) => byId.get(id) || null,
  querySelector: (sel) => {
    if (sel.startsWith('#')) return byId.get(sel.slice(1)) || null;
    if (sel === '[data-job-cancel]') return byId.get('jobs-list').querySelector('[data-job-cancel]');
    return null;
  },
  querySelectorAll: (sel) => (sel === '[data-mode]' ? [modePage, modeSel, modeEdit] : []),
  createElement: (tag) => makeEl('', tag),
};

let optionsAttempts = 0;
let inspectShouldFail = true;
let discoverOnline = false;
let pollJobs = [];

globalThis.chrome = {
  storage: { local: { get: async () => ({}), set: async () => {} } },
  tabs: { query: async () => [{ id: 1, url: 'https://example.com/a', title: 'Test Page' }] },
  scripting: {
    executeScript: async () => [{
      result: {
        ok: true,
        url: 'https://example.com/a',
        title: 'Test Page',
        html: '<html><body><p>Hello</p></body></html>',
        selectionText: 'word '.repeat(130).trim(),
        selectionCharCount: 650,
        fallbackText: '',
      },
    }],
  },
  runtime: {
    openOptionsPage: () => {},
    sendMessage: async (msg) => {
      if (msg.action === 'getState') return { ok: true, jobs: pollJobs, choice: {} };
      if (msg.action === 'discover') {
        if (!discoverOnline) return { ok: false, error: 'Offline' };
        return {
          ok: true,
          baseUrl: 'http://127.0.0.1:8787',
          status: {
            app: 'diglota',
            mode: 'web',
            weave_ready: false,
            active_pair: 'en-es',
            language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
          },
        };
      }
      if (msg.action === 'pollNow') return { ok: true, jobs: pollJobs };
      return { ok: true };
    },
  },
};

globalThis.fetch = async (url) => {
  if (url.endsWith('/api/import/options')) {
    optionsAttempts += 1;
    if (optionsAttempts === 1) return { ok: false, status: 500, text: async () => JSON.stringify({ detail: 'boom' }) };
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({
        default_level: 'B1',
        levels: [{ code: 'B1', name: 'Intermediate', grammar: '', suggested_ratio: 0.35 }],
        amounts: [],
        weaves: [],
      }),
    };
  }
  if (url.endsWith('/api/import/inspect')) {
    if (inspectShouldFail) return { ok: false, status: 422, text: async () => JSON.stringify({ detail: 'Too short' }) };
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ ok: true, title: 'Test Page', words: 130, paragraphs: 1, plain_text: 'text', excerpt: 'text' }),
    };
  }
  throw new Error('Unexpected fetch: ' + url);
};

await importLocal('packages/extension/popup.js');
await new Promise((r) => setTimeout(r, 40));

// 1. Offline boot announces via #live-assertive; clicking #btn-retry moves focus out of hidden #offline-panel
assert.equal(byId.get('offline-panel').hidden, false);
assert.match(byId.get('live-assertive').textContent, /Diglota is not running/);

byId.get('btn-retry').focus();
discoverOnline = true;
await byId.get('btn-retry').trigger('click');
await new Promise((r) => setTimeout(r, 50));

assert.equal(byId.get('offline-panel').hidden, true);
assert.notEqual(document.activeElement, byId.get('btn-retry'), 'Focus must move out of hidden #offline-panel');
assert.notEqual(document.activeElement, document.body, 'Focus must not drop to document.body');

// 2. #llm-warning unhiding announces text via #live-assertive; #status-sr exposes server URL
assert.equal(byId.get('llm-warning').hidden, false);
assert.match(byId.get('live-assertive').textContent, /Connect an AI model|Too short/);
assert.match(byId.get('status-sr').textContent, /127\.0\.0\.1:8787/);

// 3. Failing /api/import/inspect in selection mode keeps #btn-submit aria-disabled (preserving focus)
assert.equal(modeSel.classList.contains('active'), true);
assert.equal(byId.get('btn-submit').getAttribute('aria-disabled'), 'true');
assert.equal(byId.get('btn-submit').disabled, false);

// 4. Clicking #btn-switch-edit moves focus from hidden #capture-error to #clip-text
byId.get('btn-switch-edit').focus();
await byId.get('btn-switch-edit').trigger('click');
assert.equal(document.activeElement, byId.get('clip-text'), 'Switching from capture-error to edit must focus #clip-text');

// 5. Failed /api/import/options renders error box without inline role="alert" (announces via #live-assertive) + Retry button, and clicking Retry recovers
assert.doesNotMatch(byId.get('weave-controls-host').innerHTML, /role="alert"/);
assert.match(byId.get('weave-controls-host').innerHTML, /Could not load weave options from Diglota\./);
assert.ok(byId.get('btn-retry-options'), 'Retry button must render on options failure');
await byId.get('btn-retry-options').trigger('click');
await new Promise((r) => setTimeout(r, 30));
assert.match(byId.get('weave-controls-host').innerHTML, /level-chips/);

for (const fn of windowListeners.get('unload') || []) fn();
console.log('popup behavioral tests passed');
`;
    const out = execFileSync(process.execPath, ['--input-type=module', '-e', script], {
      cwd: path.resolve('.'),
      encoding: 'utf8',
    });
    assert.match(out, /popup behavioral tests passed/);
  });
});

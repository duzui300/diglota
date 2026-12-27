import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { openShortcutsModal } from '../../packages/ui/static/js/modals/shortcuts-modal.js';
import { prefs } from '../../packages/ui/static/js/lib/state.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

function createClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...names) { names.forEach((n) => set.add(n)); },
    remove(...names) { names.forEach((n) => set.delete(n)); },
    toggle(name, force) {
      const next = force === undefined ? !set.has(name) : Boolean(force);
      if (next) set.add(name); else set.delete(name);
      return next;
    },
    contains(name) { return set.has(name); },
  };
}

function makeStubElement(id, extra = {}) {
  const listeners = new Map();
  const attrs = new Map();
  return {
    id,
    hidden: false,
    checked: false,
    textContent: '',
    innerHTML: '',
    style: {},
    classList: createClassList(),
    focus() {},
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      for (const fn of listeners.get(evt.type) || []) fn(evt);
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    appendChild() {},
    append() {},
    remove() {},
    ...extra,
  };
}

describe('Wave 23C: shortcuts modal semantic per-row disabled states', () => {
  const origDoc = globalThis.document;
  const origNav = globalThis.navigator;
  const origShortcutsEnabled = prefs.shortcutsEnabled;

  let modalBody;
  let toggleEl;
  let gridEl;

  beforeEach(() => {
    modalBody = makeStubElement('modal-body');
    toggleEl = makeStubElement('shortcuts-enabled-toggle');
    gridEl = makeStubElement('shortcuts-grid');
    const modal = makeStubElement('modal', {
      hidden: true,
      querySelector(sel) {
        if (sel === '#modal-title') return makeStubElement('modal-title');
        if (sel === '#modal-body') return modalBody;
        return null;
      },
    });
    const toasts = makeStubElement('toasts');

    const bySelector = {
      '#modal': modal,
      '#modal-title': makeStubElement('modal-title'),
      '#modal-body': modalBody,
      '#popover': makeStubElement('popover', { hidden: true }),
      '#shortcuts-enabled-toggle': toggleEl,
      '#shortcuts-grid': gridEl,
      '#toasts': toasts,
    };

    globalThis.document = {
      body: { children: [], classList: createClassList(), appendChild() {} },
      activeElement: null,
      getElementById(id) { return bySelector[`#${id}`] || null; },
      querySelector(sel) { return bySelector[sel] || null; },
      querySelectorAll() { return []; },
      createElement(tag) { return makeStubElement(tag); },
    };
    Object.defineProperty(globalThis, 'navigator', {
      value: { platform: 'Linux', userAgent: 'Linux' },
      configurable: true,
    });
  });

  afterEach(() => {
    prefs.shortcutsEnabled = origShortcutsEnabled;
    globalThis.document = origDoc;
    Object.defineProperty(globalThis, 'navigator', {
      value: origNav,
      configurable: true,
    });
  });

  it('marks single-key shortcut rows with is-single-key and Off status while leaving Ctrl+K and Esc unmarked', () => {
    prefs.shortcutsEnabled = false;
    openShortcutsModal();

    const html = modalBody.innerHTML;
    assert.match(html, /class="shortcuts-grid is-muted" id="shortcuts-grid"/);

    const rows = [...html.matchAll(/<tr([^>]*)>([\s\S]*?)<\/tr>/g)].map((m) => ({
      attrs: m[1],
      body: m[2],
    }));
    assert.ok(rows.length >= 15, `expected >= 15 shortcut rows, got ${rows.length}`);

    const ctrlK = rows.find((r) => r.body.includes('Open quick switcher'));
    const esc = rows.find((r) => r.body.includes('Close palette, dialog, popover'));
    const shiftClick = rows.find((r) => r.body.includes('Quick-save a word'));
    const altClick = rows.find((r) => r.body.includes('Read aloud from that sentence'));
    assert.ok(ctrlK && esc && shiftClick && altClick);

    for (const activeRow of [ctrlK, esc, shiftClick, altClick]) {
      assert.ok(
        !activeRow.attrs.includes('is-single-key'),
        `always-active row should not be marked is-single-key: ${activeRow.body}`,
      );
      assert.ok(
        !activeRow.body.includes('shortcut-status'),
        `always-active row should not contain Off status badge: ${activeRow.body}`,
      );
    }

    const singleKeyDescs = [
      'Show keyboard shortcuts',
      'Cycle inline glosses',
      'Play or pause read aloud',
      'Speak selected text',
      'Reveal answer',
      'Rate card: Again, Hard, Good, Easy',
      'Hear pronunciation',
      'Undo last rating',
    ];
    for (const desc of singleKeyDescs) {
      const row = rows.find((r) => r.body.includes(desc));
      assert.ok(row, `missing row for ${desc}`);
      assert.match(row.attrs, /class="is-single-key"/);
      assert.match(row.body, /<span class="shortcut-status">Off<\/span>/);
    }
  });

  it('toggles is-muted on #shortcuts-grid when checkbox changes', () => {
    prefs.shortcutsEnabled = true;
    openShortcutsModal();

    assert.match(modalBody.innerHTML, /class="shortcuts-grid" id="shortcuts-grid"/);

    toggleEl.checked = false;
    toggleEl.dispatchEvent({ type: 'change' });
    assert.equal(gridEl.classList.contains('is-muted'), true);

    toggleEl.checked = true;
    toggleEl.dispatchEvent({ type: 'change' });
    assert.equal(gridEl.classList.contains('is-muted'), false);
  });
});

describe('Wave 23C: stylesheet forced-colors, shortcut, and focus-ring contracts', () => {
  const componentsCss = fs.readFileSync(path.join(ROOT, 'packages/ui/static/components.css'), 'utf8');
  const vendorComponentsCss = fs.readFileSync(path.join(ROOT, 'packages/extension/vendor/components.css'), 'utf8');
  const styleCss = fs.readFileSync(path.join(ROOT, 'packages/ui/static/style.css'), 'utf8');
  const popupCss = fs.readFileSync(path.join(ROOT, 'packages/extension/popup.css'), 'utf8');

  it('keeps components.css and vendor/components.css byte-identical with forced-colors chip descendants', () => {
    assert.equal(componentsCss, vendorComponentsCss);
    const fcBlock = componentsCss.slice(componentsCss.indexOf('@media (forced-colors: active)'));
    assert.match(fcBlock, /\.chips \.choice\.active/);
    assert.match(fcBlock, /\.choice\.active \*/);
    assert.match(fcBlock, /\.choice\.active \.choice-code/);
    assert.match(fcBlock, /\.choice\.active \.choice-name/);
    assert.match(fcBlock, /\.choice\.active \.muted/);
    assert.match(fcBlock, /color:\s*HighlightText/);
  });

  it('fixes forced-colors filter chips, legend dots, and Kokoro progress bar in style.css and popup.css', () => {
    const styleFc = styleCss.slice(styleCss.indexOf('@media (forced-colors: active)'));
    assert.match(styleFc, /\.filter-row \.choice\.active/);
    assert.match(styleFc, /\.filter-row \.choice\.active \.muted/);
    assert.match(styleFc, /\.legend-dot\.seg-review/);
    assert.match(styleFc, /\.settings-neural-progress-bar/);
    assert.match(styleFc, /\.settings-neural-progress-fill/);

    const popupFc = popupCss.slice(popupCss.indexOf('@media (forced-colors: active)'));
    assert.match(popupFc, /\.chips \.choice\.active/);
    assert.match(popupFc, /\.chips \.choice\.active \.choice-code/);
    assert.match(popupFc, /\.chips \.choice\.active \.choice-name/);
    assert.match(popupFc, /color:\s*HighlightText/);
  });

  it('removes low-contrast opacity dimming and overflow clipping from style.css', () => {
    assert.doesNotMatch(styleCss, /\.shortcuts-grid\.is-muted\s+\.shortcuts-table\s*\{\s*opacity:/);
    assert.match(styleCss, /\.shortcuts-grid\.is-muted\s+\.shortcuts-table\s+tr\.is-single-key\s+\.kbd\s*\{[^}]*border-style:\s*dashed/);

    const gradesBlock = styleCss.match(/\.grades\s*\{[^}]*\}/);
    assert.ok(gradesBlock);
    assert.doesNotMatch(gradesBlock[0], /overflow:\s*hidden/);
    assert.match(styleCss, /\.grades button:focus-visible\s*\{\s*position:\s*relative;\s*z-index:\s*1;\s*\}/);

    const playerInnerBlock = styleCss.match(/\.read-player-inner\s*\{[^}]*\}/);
    assert.ok(playerInnerBlock);
    assert.match(playerInnerBlock[0], /padding:\s*4px;/);
  });
});

import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { openShortcutsModal } from '../../packages/ui/static/js/modals/shortcuts-modal.js';
import { prefs } from '../../packages/ui/static/js/lib/state.js';
import { createPopupController } from '../../packages/extension/popup.js';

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
  const optionsHtml = fs.readFileSync(path.join(ROOT, 'packages/extension/options.html'), 'utf8');

  it('keeps components.css and vendor/components.css byte-identical with forced-colors chip descendants and focus outlines', () => {
    assert.equal(componentsCss, vendorComponentsCss);
    const fcBlock = componentsCss.slice(componentsCss.indexOf('@media (forced-colors: active)'));
    assert.match(fcBlock, /\.chips \.choice\.active/);
    assert.match(fcBlock, /\.choice\.active \*/);
    assert.match(fcBlock, /\.choice\.active \.choice-code/);
    assert.match(fcBlock, /\.choice\.active \.choice-name/);
    assert.match(fcBlock, /\.choice\.active \.muted/);
    assert.match(fcBlock, /color:\s*HighlightText/);
    assert.match(fcBlock, /\.choice\.active:focus-visible[\s\S]*?\.chips \.choice\.active:focus-visible[\s\S]*?\.btn\.primary:not\(:disabled\):not\(\[aria-disabled="true"\]\):focus-visible\s*\{[^}]*outline-color:\s*Highlight/);
    assert.match(fcBlock, /\.btn:disabled,[\s\S]*?\.btn\.primary\[aria-disabled="true"\]\s*\{[^}]*color:\s*GrayText;[^}]*border-color:\s*GrayText;[^}]*opacity:\s*1;/);
  });

  it('fixes forced-colors filter chips, reader aids, palette active states, focus outlines, legend dots, and Kokoro progress bar across stylesheets', () => {
    const styleFc = styleCss.slice(styleCss.indexOf('@media (forced-colors: active)'));
    assert.match(styleFc, /\.filter-row \.choice\.active/);
    assert.match(styleFc, /\.reader-aid-toggle\.active/);
    assert.match(styleFc, /\.palette-item\.is-active/);
    assert.match(styleFc, /\.filter-row \.choice\.active \.muted/);
    assert.match(styleFc, /\.palette-item\.is-active \*/);
    assert.match(styleFc, /\.theme-switch button\.active:focus-visible[\s\S]*?\.reader-aid-toggle\.active:focus-visible[\s\S]*?outline-color:\s*Highlight/);
    assert.match(styleFc, /\.palette-item\.is-active:focus-visible\s*\{[^}]*outline-color:\s*HighlightText/);
    assert.match(styleFc, /\.legend-dot\.seg-review/);
    assert.match(styleFc, /\.settings-neural-progress-bar/);
    assert.match(styleFc, /\.settings-neural-progress-fill/);

    const popupFc = popupCss.slice(popupCss.indexOf('@media (forced-colors: active)'));
    assert.match(popupFc, /\.chips \.choice\.active/);
    assert.match(popupFc, /\.chips \.choice\.active:focus-visible[\s\S]*?\.btn\.primary:not\(:disabled\):not\(\[aria-disabled="true"\]\):focus-visible\s*\{[^}]*outline-color:\s*Highlight/);
    assert.match(popupFc, /\.pair-row select:disabled,[\s\S]*?\.pair-swap-btn\[aria-disabled="true"\]\s*\{[^}]*color:\s*GrayText;[^}]*border-color:\s*GrayText;[^}]*opacity:\s*1;/);
    assert.match(popupFc, /\.chips \.choice\.active \.choice-code/);
    assert.match(popupFc, /\.chips \.choice\.active \.choice-name/);
    assert.match(popupFc, /color:\s*HighlightText/);

    const optionsFc = optionsHtml.slice(optionsHtml.indexOf('@media (forced-colors: active)'));
    assert.doesNotMatch(optionsFc, /\.btn\.primary/);
    assert.match(styleFc, /\.sent\.speaking\s*\{[^}]*outline:\s*2px solid Highlight/);
    assert.match(styleFc, /\.sent\.speaking\.speaking-paused\s*\{[^}]*outline:\s*2px dashed Highlight/);
    assert.match(styleFc, /\.sent\.speaking \.speaking-run\s*\{[^}]*text-decoration:/);
    assert.match(styleFc, /\.sent\.speaking \.speaking-word\s*\{[^}]*background:\s*Highlight;[^}]*color:\s*HighlightText/);
    assert.match(styleFc, /\.stack\s*\{[^}]*border:\s*1px solid ButtonBorder/);
    assert.match(styleFc, /\.stack span\s*\{[^}]*background:\s*Highlight !important/);
    assert.match(styleFc, /\.legend \.swatch\s*\{[^}]*background:\s*Highlight !important;[^}]*border:\s*1px solid CanvasText/);
  });

  it('enforces 24x24px minimum target size on .btn-link while preserving min-height and start alignment', () => {
    const btnLinkBlock = styleCss.match(/\.btn-link\s*\{[^}]*\}/);
    assert.ok(btnLinkBlock, 'expected .btn-link rule in style.css');
    assert.match(btnLinkBlock[0], /min-width:\s*24px/);
    assert.match(btnLinkBlock[0], /min-height:\s*28px/);
    assert.match(btnLinkBlock[0], /text-align:\s*start/);
  });

  it('preserves popup.css sticky fallbacks and adds .head.is-wrapped unsticking rules', () => {
    assert.match(popupCss, /scroll-padding-top:\s*60px/);
    assert.match(popupCss, /@media \(max-height:\s*500px\)/);
    assert.match(popupCss, /\.head\.is-wrapped\s*\{[^}]*position:\s*static/);
    assert.match(popupCss, /html\.head-is-wrapped,\s*body\.head-is-wrapped\s*\{[^}]*scroll-padding-top:\s*12px/);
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

  it('preserves pair switcher focus outlines on hover and adds forced-colors disabled and busy focus styles', () => {
    const pairSelectHover = styleCss.match(/\.pair-select:hover\s*\{[^}]*\}/);
    assert.ok(pairSelectHover, 'expected .pair-select:hover rule in style.css');
    assert.doesNotMatch(pairSelectHover[0], /outline:\s*none/);

    const pairSwapHover = styleCss.match(/\.pair-swap:hover[^{]*\{[^}]*\}/);
    assert.ok(pairSwapHover, 'expected .pair-swap:hover rule in style.css');
    assert.doesNotMatch(pairSwapHover[0], /outline:\s*none/);

    const styleFc = styleCss.slice(styleCss.indexOf('@media (forced-colors: active)'));
    assert.match(
      styleFc,
      /\.pair-select:disabled,\s*\.pair-select\[aria-disabled="true"\],\s*\.pair-swap:disabled,\s*\.pair-swap\[aria-disabled="true"\]\s*\{[^}]*background:\s*Canvas;[^}]*color:\s*GrayText;[^}]*border-color:\s*GrayText;[^}]*opacity:\s*1;[^}]*forced-color-adjust:\s*none;/,
    );
    assert.match(
      styleFc,
      /\.pair-select\[aria-disabled="true"\]:focus-visible,\s*\.pair-swap\[aria-disabled="true"\]:focus-visible\s*\{[^}]*outline-color:\s*Highlight;/,
    );
  });
});

describe('Wave 23C: popup sticky header ResizeObserver zoom unsticking', () => {
  it('syncs scroll-padding-top to header height + 8px and unsticks .head when height exceeds 72px', () => {
    let headHeight = 52;
    const headEl = makeStubElement('head', {
      getBoundingClientRect: () => ({ height: headHeight }),
    });
    const docEl = {
      classList: createClassList(),
      style: {},
    };
    const bodyEl = {
      classList: createClassList(),
      style: {},
    };
    const doc = {
      documentElement: docEl,
      body: bodyEl,
      querySelector(sel) {
        if (sel === '.head') return headEl;
        return null;
      },
      querySelectorAll() { return []; },
    };

    let resizeCb = null;
    let observedTarget = null;
    let disconnected = false;
    class MockResizeObserver {
      constructor(cb) {
        resizeCb = cb;
      }
      observe(target) {
        observedTarget = target;
      }
      disconnect() {
        disconnected = true;
      }
    }

    const winListeners = new Map();
    const win = {
      ResizeObserver: MockResizeObserver,
      matchMedia: () => ({ matches: false }),
      addEventListener(type, fn) {
        if (!winListeners.has(type)) winListeners.set(type, []);
        winListeners.get(type).push(fn);
      },
    };

    const chromeApi = {
      runtime: { sendMessage: async () => ({}), openOptionsPage: async () => {} },
      storage: { local: { get: async () => ({}), set: async () => {} } },
    };

    const controller = createPopupController({ doc, win, chromeApi });
    controller.bind();

    assert.equal(observedTarget, headEl);
    assert.equal(headEl.classList.contains('is-wrapped'), false);
    assert.equal(docEl.classList.contains('head-is-wrapped'), false);
    assert.equal(docEl.style.scrollPaddingTop, '60px');
    assert.equal(bodyEl.style.scrollPaddingTop, '60px');

    resizeCb([{ borderBoxSize: [{ blockSize: 64 }] }]);
    assert.equal(headEl.classList.contains('is-wrapped'), false);
    assert.equal(docEl.style.scrollPaddingTop, '72px');
    assert.equal(bodyEl.style.scrollPaddingTop, '72px');

    resizeCb([{ borderBoxSize: [{ blockSize: 88 }] }]);
    assert.equal(headEl.classList.contains('is-wrapped'), true);
    assert.equal(docEl.classList.contains('head-is-wrapped'), true);
    assert.equal(bodyEl.classList.contains('head-is-wrapped'), true);
    assert.equal(docEl.style.scrollPaddingTop, '12px');
    assert.equal(bodyEl.style.scrollPaddingTop, '12px');

    resizeCb([{ contentRect: { height: 50 } }]);
    assert.equal(headEl.classList.contains('is-wrapped'), false);
    assert.equal(docEl.classList.contains('head-is-wrapped'), false);
    assert.equal(docEl.style.scrollPaddingTop, '58px');
    assert.equal(bodyEl.style.scrollPaddingTop, '58px');

    for (const fn of winListeners.get('unload') || []) fn();
    assert.equal(disconnected, true);
  });
});

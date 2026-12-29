import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const importLocal = (rel) => import(pathToFileURL(path.join(ROOT, rel)).href);

function makeElement(tagName, { id = '', attrs = {}, parent = null } = {}) {
  const attrMap = new Map(Object.entries(attrs));
  const listeners = new Map();
  const classes = new Set();
  const el = {
    tagName: tagName.toUpperCase(),
    id,
    hidden: false,
    disabled: false,
    open: false,
    textContent: '',
    innerHTML: '',
    dataset: {},
    parentElement: parent,
    children: [],
    isConnected: true,
    classList: {
      add: (...names) => names.forEach((n) => classes.add(n)),
      remove: (...names) => names.forEach((n) => classes.delete(n)),
      toggle: (n, force) => {
        const next = force === undefined ? !classes.has(n) : Boolean(force);
        if (next) classes.add(n); else classes.delete(n);
        return next;
      },
      contains: (n) => classes.has(n),
    },
    getAttribute: (name) => (attrMap.has(name) ? attrMap.get(name) : null),
    setAttribute: (name, value) => { attrMap.set(name, String(value)); },
    removeAttribute: (name) => { attrMap.delete(name); },
    hasAttribute: (name) => attrMap.has(name),
    addEventListener: (type, fn) => {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener: (type, fn) => {
      listeners.get(type)?.delete(fn);
    },
    dispatchEvent: (event) => {
      event.target = event.target || el;
      event.preventDefault = event.preventDefault || (() => { event.defaultPrevented = true; });
      event.stopPropagation = event.stopPropagation || (() => { event.stopped = true; });
      for (const fn of [...(listeners.get(event.type) || [])]) fn(event);
    },
    focus: () => {
      if (globalThis.document) globalThis.document.activeElement = el;
    },
    closest: (selector) => {
      let cur = el;
      while (cur) {
        if (selector === 'details' && cur.tagName === 'DETAILS') return cur;
        if (selector === 'summary' && cur.tagName === 'SUMMARY') return cur;
        if (selector === '[hidden]' && cur.hidden) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    contains: (node) => {
      let cur = node;
      while (cur) {
        if (cur === el) return true;
        cur = cur.parentElement;
      }
      return false;
    },
    querySelector: (selector) => {
      if (selector === ':scope > summary') {
        return el.children.find((child) => child.tagName === 'SUMMARY') || null;
      }
      return null;
    },
    getClientRects: () => [{ width: 10, height: 10 }],
    offsetParent: {},
  };
  if (parent) parent.children.push(el);
  return el;
}

test('focus.js getFocusable handles <summary>, closed <details>, and hasOpenOverlay', async () => {
  const detailsClosed = makeElement('details');
  detailsClosed.open = false;
  const firstSummary = makeElement('summary', { parent: detailsClosed });
  const secondSummary = makeElement('summary', { parent: detailsClosed });
  const hiddenBtn = makeElement('button', { parent: detailsClosed });

  const detailsOpen = makeElement('details');
  detailsOpen.open = true;
  const openSummary = makeElement('summary', { parent: detailsOpen });
  const openBtn = makeElement('button', { parent: detailsOpen });

  const root = {
    querySelectorAll: () => [firstSummary, secondSummary, hiddenBtn, openSummary, openBtn],
  };

  const modal = makeElement('div', { id: 'modal' });
  const palette = makeElement('div', { id: 'palette' });
  const popover = makeElement('div', { id: 'popover' });
  const activity = makeElement('div', { id: 'activity' });
  const voicesPopover = makeElement('div', { id: 'player-voices-popover' });
  const readPlayer = makeElement('div', { id: 'read-player' });
  [modal, palette, popover, activity, voicesPopover, readPlayer].forEach((el) => { el.hidden = true; });

  const bySelector = {
    '#modal': modal,
    '#palette': palette,
    '#popover': popover,
    '#activity': activity,
    '#player-voices-popover': voicesPopover,
    '#read-player': readPlayer,
  };

  globalThis.window = {
    getComputedStyle: () => ({ display: 'block', visibility: 'visible' }),
  };
  globalThis.document = {
    activeElement: null,
    querySelector: (sel) => bySelector[sel] || null,
  };

  const { OVERLAY_SELECTORS, getFocusable, hasOpenOverlay, bindOverlayFocus } = await importLocal('packages/ui/static/js/lib/focus.js');

  assert.ok(OVERLAY_SELECTORS.includes('#player-voices-popover'));

  const focusable = getFocusable(root);
  assert.deepEqual(focusable, [firstSummary, openSummary, openBtn]);

  assert.equal(hasOpenOverlay(), false);
  activity.hidden = false;
  assert.equal(hasOpenOverlay(), true);
  activity.hidden = true;
  popover.hidden = false;
  assert.equal(hasOpenOverlay(), true);
  popover.hidden = true;
  voicesPopover.hidden = false;
  assert.equal(hasOpenOverlay(), true);
  voicesPopover.hidden = true;
  assert.equal(hasOpenOverlay(), false);

  // bindOverlayFocus traps Tab inside an open overlay.
  const overlay = makeElement('div', { id: 'test-overlay' });
  const btnA = makeElement('button', { id: 'btn-a', parent: overlay });
  const btnB = makeElement('button', { id: 'btn-b', parent: overlay });
  overlay.querySelectorAll = () => [btnA, btnB];
  overlay.hidden = false;

  const cleanup = bindOverlayFocus(overlay);
  btnB.focus();
  const tabEvent = { type: 'keydown', key: 'Tab', shiftKey: false };
  overlay.dispatchEvent(tabEvent);
  assert.equal(tabEvent.defaultPrevented, true);
  assert.equal(globalThis.document.activeElement, btnA);

  const shiftTabEvent = { type: 'keydown', key: 'Tab', shiftKey: true };
  overlay.dispatchEvent(shiftTabEvent);
  assert.equal(shiftTabEvent.defaultPrevented, true);
  assert.equal(globalThis.document.activeElement, btnB);
  cleanup();
});

test('dom.js bindConfirmAction is timeout-free and setFieldError guards aria-invalid', async () => {
  const srLive = makeElement('div', { id: 'sr-live' });
  const errorEl = makeElement('div', { id: 'field-err' });
  errorEl.hidden = true;
  const inputEl = makeElement('input', { id: 'field-input' });
  const dropzoneEl = makeElement('div', { id: 'field-dropzone', attrs: { role: 'button' } });

  const docListeners = new Map();
  globalThis.document = {
    activeElement: null,
    querySelector: (sel) => (sel === '#sr-live' ? srLive : null),
    addEventListener: (type, fn) => {
      if (!docListeners.has(type)) docListeners.set(type, new Set());
      docListeners.get(type).add(fn);
    },
    removeEventListener: (type, fn) => {
      docListeners.get(type)?.delete(fn);
    },
    dispatchEvent: (event) => {
      event.preventDefault = event.preventDefault || (() => { event.defaultPrevented = true; });
      event.stopPropagation = event.stopPropagation || (() => { event.stopped = true; });
      for (const fn of [...(docListeners.get(event.type) || [])]) fn(event);
    },
  };

  const { bindConfirmAction } = await importLocal('packages/ui/static/js/lib/confirm-action.js');
  const { setFieldError } = await importLocal('packages/ui/static/js/lib/dom.js');

  // setFieldError sets aria-invalid on native inputs, not role="button" divs.
  setFieldError(inputEl, errorEl, 'Bad input');
  assert.equal(inputEl.getAttribute('aria-invalid'), 'true');
  assert.equal(errorEl.hidden, false);

  setFieldError(dropzoneEl, errorEl, 'Drop error');
  assert.equal(dropzoneEl.getAttribute('aria-invalid'), null);
  assert.equal(errorEl.hidden, false);

  // bindConfirmAction arms on click 1, disarms on Escape/outside click, confirms on click 2.
  const btn = makeElement('button', { id: 'confirm-btn' });
  btn.textContent = 'Remove';
  let confirmed = 0;
  const handle = bindConfirmAction(btn, {
    confirmText: 'Remove it?',
    announceMessage: 'Press again to confirm.',
    onConfirm: () => { confirmed += 1; },
  });

  btn.dispatchEvent({ type: 'click' });
  assert.equal(btn.dataset.armed, '1');
  assert.equal(btn.textContent, 'Remove it?');
  assert.equal(btn.classList.contains('danger'), true);
  assert.equal(confirmed, 0);

  // Escape disarms without confirming.
  globalThis.document.dispatchEvent({ type: 'keydown', key: 'Escape' });
  assert.equal(btn.dataset.armed, '0');
  assert.equal(btn.textContent, 'Remove');
  assert.equal(btn.classList.contains('danger'), false);

  // Arm again, then outside click disarms.
  btn.dispatchEvent({ type: 'click' });
  assert.equal(btn.dataset.armed, '1');
  globalThis.document.dispatchEvent({ type: 'click', target: inputEl });
  assert.equal(btn.dataset.armed, '0');

  // Arm again, then click 2 confirms.
  btn.dispatchEvent({ type: 'click' });
  btn.dispatchEvent({ type: 'click' });
  assert.equal(confirmed, 1);
  handle.destroy();
});

test('language.js targetTextAttrs, baseTextAttrs, and setTargetLang handle RTL and LTR pairs', async () => {
  const {
    baseTextAttrs,
    dictionaryForm,
    setLanguagePair,
    setTargetLang,
    targetTextAttrs,
  } = await importLocal('packages/ui/static/js/lib/language.js');

  setLanguagePair({
    id: 'en-ar',
    base: { code: 'en', name: 'English', direction: 'ltr' },
    target: { code: 'ar', name: 'Arabic', direction: 'rtl' },
  });

  assert.equal(targetTextAttrs(), 'lang="ar" dir="rtl"');
  assert.equal(baseTextAttrs(), 'lang="en" dir="ltr"');

  const node = makeElement('span');
  setTargetLang(node);
  assert.equal(node.getAttribute('lang'), 'ar');
  assert.equal(node.getAttribute('dir'), 'rtl');

  const form = dictionaryForm({ term: 'يكتب', lemma: 'كتب', pos: 'verb' });
  assert.equal(form, '<div class="form-of">infinitive <b lang="ar" dir="rtl">كتب</b></div>');
});

test('glossary-cache.js ensureGlossary fetches global and article glossaries concurrently', async () => {
  const started = [];
  const resolvers = new Map();

  globalThis.fetch = (url) => {
    started.push(url);
    return new Promise((resolve) => {
      resolvers.set(url, () => resolve({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ entries: {} }),
      }));
    });
  };

  const { ensureGlossary, invalidateGlossary } = await importLocal('packages/ui/static/js/lib/glossary-cache.js');
  invalidateGlossary();

  const p = ensureGlossary('parallel-slug');
  // Both fetches should have started before either resolves.
  assert.deepEqual([...started].sort(), ['/api/glossary', '/api/glossary/article/parallel-slug']);
  resolvers.get('/api/glossary')();
  resolvers.get('/api/glossary/article/parallel-slug')();
  await p;
});

test('CSS forced-colors and sepia --good contrast rules are present', () => {
  const tokensCss = fs.readFileSync(path.join(ROOT, 'packages/ui/static/tokens.css'), 'utf8');
  const componentsCss = fs.readFileSync(path.join(ROOT, 'packages/ui/static/components.css'), 'utf8');
  const styleCss = fs.readFileSync(path.join(ROOT, 'packages/ui/static/style.css'), 'utf8');
  const popupCss = fs.readFileSync(path.join(ROOT, 'packages/extension/popup.css'), 'utf8');

  const sepiaBlock = tokensCss.match(/:root\[data-theme="sepia"\]\s*\{[\s\S]*?\}/);
  assert.ok(sepiaBlock, 'sepia theme block must exist');
  assert.match(sepiaBlock[0], /--good:\s*oklch\(42% 0\.09 155\);/);

  assert.match(componentsCss, /@media \(forced-colors: active\)/);
  assert.match(styleCss, /@media \(forced-colors: active\)/);
  assert.match(popupCss, /@media \(forced-colors: active\)/);

  // The four focus-visible selectors must use transparent outlines instead of outline: none.
  for (const sel of [
    '.pair-select:focus-visible',
    '.pair-swap:focus-visible',
    '.shelf .card .card-open:focus-visible',
    '.palette-item:focus-visible',
  ]) {
    const idx = styleCss.indexOf(sel);
    assert.ok(idx >= 0, `selector ${sel} must exist in style.css`);
    const snippet = styleCss.slice(idx, styleCss.indexOf('}', idx) + 1);
    assert.doesNotMatch(snippet, /outline:\s*none/, `${sel} must not use outline: none`);
    assert.match(snippet, /outline:\s*2px solid transparent/, `${sel} must use transparent outline`);
  }
});

test('Static HTML and view templates meet Wave 12D ARIA contracts', () => {
  const indexHtml = fs.readFileSync(path.join(ROOT, 'packages/ui/static/index.html'), 'utf8');
  const cardsTemplatesJs = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/views/cards/templates.js'), 'utf8');
  const studyTabsJs = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/views/study-tabs.js'), 'utf8');
  const importModalJs = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/modals/import-modal.js'), 'utf8');
  const importPreflightJs = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/modals/import-preflight.js'), 'utf8');

  assert.match(indexHtml, /id="btn-activity"[^>]*aria-expanded="false"[^>]*aria-controls="activity"/);
  assert.match(cardsTemplatesJs, /<nav class="deck-pagination"/);
  assert.doesNotMatch(studyTabsJs, /id="card-face"[^>]*targetDirAttr/);
  assert.match(studyTabsJs, /id="card-answer"[^>]*tabindex="-1"/);
  assert.doesNotMatch(importModalJs, /id="import-link-preflight"[^>]*role="status"/);
  assert.doesNotMatch(importModalJs, /id="import-paste-preflight"[^>]*role="status"/);
  assert.match(importModalJs, /id="import-file-status"[^>]*role="status"[^>]*aria-live="polite"[^>]*aria-atomic="true"/);
  assert.match(importModalJs, /id="import-chapter-preview"[^>]*role="status"[^>]*aria-live="polite"[^>]*aria-atomic="true"/);
  assert.doesNotMatch(importPreflightJs, /role="status"|role="alert"/);
});

test('library.js worth-save invalidates cache without breaking in-view filter, sort, or search', async () => {
  const readerBar = makeElement('div', { id: 'reader-bar' });
  const view = makeElement('main', { id: 'view' });
  const srLive = makeElement('div', { id: 'sr-live' });
  const duePill = makeElement('span', { id: 'due-pill' });

  let filterBtns = [];
  let worthBtns = [];
  let shelvesEl = null;
  let searchEl = null;
  let sortEl = null;
  let matchEl = null;
  let featureWrapEl = null;
  let worthWrapEl = null;

  Object.defineProperty(view, 'innerHTML', {
    get() { return this._html || ''; },
    set(html) {
      this._html = String(html);
      filterBtns = [];
      worthBtns = [];
      shelvesEl = null;
      searchEl = null;
      sortEl = null;
      matchEl = null;
      featureWrapEl = null;
      worthWrapEl = null;

      if (this._html.includes('id="library-shelves"')) {
        shelvesEl = makeElement('div', { id: 'library-shelves', parent: view });
        shelvesEl.querySelector = () => null;
        shelvesEl.querySelectorAll = () => [];
      }
      if (this._html.includes('id="library-search"')) {
        searchEl = makeElement('input', { id: 'library-search', parent: view });
        searchEl.value = '';
      }
      if (this._html.includes('id="library-sort"')) {
        sortEl = makeElement('select', { id: 'library-sort', parent: view });
        sortEl.value = 'recommended';
      }
      if (this._html.includes('id="library-match"')) {
        matchEl = makeElement('span', { id: 'library-match', parent: view });
      }
      if (this._html.includes('id="library-feature-wrap"')) {
        featureWrapEl = makeElement('div', { id: 'library-feature-wrap', parent: view });
      }
      if (this._html.includes('id="library-worth-wrap"')) {
        worthWrapEl = makeElement('div', { id: 'library-worth-wrap', parent: view });
      }
      for (const m of this._html.matchAll(/data-filter="([^"]+)"/g)) {
        const btn = makeElement('button', { parent: view });
        btn.dataset.filter = m[1];
        filterBtns.push(btn);
      }
      for (const m of this._html.matchAll(/data-worth="([^"]+)"[^>]*data-gloss="([^"]*)"[^>]*data-term="([^"]+)"/g)) {
        const btn = makeElement('button', { parent: view });
        btn.dataset.worth = m[1];
        btn.dataset.gloss = m[2];
        btn.dataset.term = m[3];
        btn.dataset.context = '';
        btn.dataset.slug = 'alpha-story';
        worthBtns.push(btn);
      }
    },
  });

  view.querySelector = (sel) => {
    if (sel === '#library-shelves') return shelvesEl;
    if (sel === '#library-search') return searchEl;
    if (sel === '#library-sort') return sortEl;
    if (sel === '#library-match') return matchEl;
    if (sel === '#library-feature-wrap') return featureWrapEl;
    if (sel === '#library-worth-wrap') return worthWrapEl;
    return null;
  };
  view.querySelectorAll = (sel) => {
    if (sel === '[data-filter]') return filterBtns;
    if (sel === '[data-worth]') return worthBtns;
    return [];
  };

  const byId = new Map([
    ['reader-bar', readerBar],
    ['view', view],
    ['sr-live', srLive],
    ['due-pill', duePill],
  ]);

  const storage = new Map();
  globalThis.localStorage = {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => { storage.set(k, String(v)); },
  };
  globalThis.location = { hash: '#/library' };
  globalThis.window = {
    localStorage: globalThis.localStorage,
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => {},
  };
  globalThis.CustomEvent = class CustomEvent {
    constructor(type, init = {}) { this.type = type; this.detail = init.detail; }
  };
  const bodyChildren = [];
  globalThis.document = {
    title: '',
    activeElement: null,
    documentElement: { lang: 'en', dataset: {}, style: { setProperty: () => {} } },
    body: {
      classList: { remove: () => {}, toggle: () => {} },
      appendChild: (child) => {
        bodyChildren.push(child);
        if (child.id) byId.set(child.id, child);
        return child;
      },
    },
    createElement: (tag) => {
      const n = makeElement(tag);
      n.remove = () => {};
      return n;
    },
    getElementById: (id) => byId.get(id) || null,
    querySelector: (sel) => (sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null),
    querySelectorAll: () => [],
    addEventListener: () => {},
    removeEventListener: () => {},
  };

  const libraryPayload = {
    words: 5,
    articles: [
      {
        slug: 'alpha-story',
        title: 'Alpha Story',
        shelf: 'Starter',
        stats: { words: 200, target_ratio: 0.1 },
        progress: { position: 0, completed: false },
      },
      {
        slug: 'beta-essay',
        title: 'Beta Essay',
        shelf: 'Starter',
        stats: { words: 120, target_ratio: 0.2 },
        progress: { position: 0.5, completed: false },
      },
    ],
    worth_saving: [
      { lemma: 'hablar', term: 'hablar', gloss: 'to speak', times: 3, article_slug: 'alpha-story', context: '' },
    ],
  };

  const fetchCalls = [];
  globalThis.fetch = async (url, opts = {}) => {
    const method = (opts.method || 'GET').toUpperCase();
    fetchCalls.push(`${method} ${url}`);
    if (url === '/api/library') {
      return { ok: true, status: 200, text: async () => JSON.stringify(libraryPayload) };
    }
    if (url === '/api/word/save' && method === 'POST') {
      return { ok: true, status: 200, text: async () => JSON.stringify({ total: 6 }) };
    }
    if (url === '/api/status') {
      return { ok: true, status: 200, text: async () => JSON.stringify({ due: 1 }) };
    }
    throw new Error(`Unexpected fetch: ${method} ${url}`);
  };

  const { SEARCH_DEBOUNCE_MS, invalidateLibraryCache, viewLibrary } = await importLocal('packages/ui/static/js/views/library.js');
  invalidateLibraryCache();

  await viewLibrary();
  assert.equal(worthBtns.length, 1);

  // Save a worth-saving word; this invalidates the module cache while the view stays mounted.
  worthBtns[0].dispatchEvent({ type: 'click' });
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.ok(fetchCalls.includes('POST /api/word/save'));
  assert.equal(worthBtns[0].disabled, false);
  assert.equal(worthBtns[0].getAttribute('aria-disabled'), 'true');

  // 1. Clicking a shelf filter chip still renders matching lessons.
  const readingBtn = filterBtns.find((b) => b.dataset.filter === 'reading');
  readingBtn.dispatchEvent({ type: 'click' });
  assert.match(shelvesEl.innerHTML, /data-slug="beta-essay"/);
  assert.doesNotMatch(shelvesEl.innerHTML, /data-slug="alpha-story"/);
  assert.equal(matchEl.textContent, '1 of 2 lesson');

  // 2. Switching back to All and searching in #library-search coalesces rapid keystrokes and skips unchanged shelf rebuilds.
  const allBtn = filterBtns.find((b) => b.dataset.filter === 'all');
  allBtn.dispatchEvent({ type: 'click' });
  let shelfWrites = 0;
  let shelfHtmlBacking = shelvesEl.innerHTML;
  Object.defineProperty(shelvesEl, 'innerHTML', {
    configurable: true,
    get() { return shelfHtmlBacking; },
    set(val) {
      shelfWrites += 1;
      shelfHtmlBacking = val;
    },
  });
  searchEl.value = 'A';
  searchEl.dispatchEvent({ type: 'input' });
  searchEl.value = 'Al';
  searchEl.dispatchEvent({ type: 'input' });
  searchEl.value = 'Alpha';
  searchEl.dispatchEvent({ type: 'input' });
  assert.equal(shelfWrites, 0, 'rapid keystrokes must be debounced before rebuilding #library-shelves');
  await new Promise((resolve) => setTimeout(resolve, SEARCH_DEBOUNCE_MS + 30));
  assert.equal(shelfWrites, 1, 'debounced search must rebuild #library-shelves once');
  assert.match(shelvesEl.innerHTML, /data-slug="alpha-story"/);
  assert.doesNotMatch(shelvesEl.innerHTML, /data-slug="beta-essay"/);
  assert.equal(matchEl.textContent, '1 of 2 lesson');

  // Typing a more specific query that matches the exact same slug skips #library-shelves innerHTML rebuild.
  searchEl.value = 'Alpha S';
  searchEl.dispatchEvent({ type: 'input' });
  await new Promise((resolve) => setTimeout(resolve, SEARCH_DEBOUNCE_MS + 30));
  assert.equal(shelfWrites, 1, 'unchanged matched slugs must skip #library-shelves rebuild');

  // 3. Clearing search and changing #library-sort still renders sorted lessons.
  searchEl.value = '';
  searchEl.dispatchEvent({ type: 'input' });
  sortEl.value = 'shortest';
  sortEl.dispatchEvent({ type: 'change' });
  assert.ok(shelvesEl.innerHTML.indexOf('data-slug="beta-essay"') < shelvesEl.innerHTML.indexOf('data-slug="alpha-story"'));

  // 4. Re-entering viewLibrary() fetches fresh data because the cache was invalidated.
  const libraryGetsBefore = fetchCalls.filter((c) => c === 'GET /api/library').length;
  await viewLibrary();
  const libraryGetsAfter = fetchCalls.filter((c) => c === 'GET /api/library').length;
  assert.equal(libraryGetsAfter, libraryGetsBefore + 1);
});

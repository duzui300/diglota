import assert from 'node:assert/strict';
import { afterEach, beforeEach, describe, it } from 'node:test';

import {
  cacheLocalEntry,
  ensureGlossary,
  invalidateDeckGlossary,
  invalidateGlossary,
  localEntry,
  localIpa,
} from '../../packages/ui/static/js/lib/glossary-cache.js';
import { emitVocabChanged, emitWordSaved } from '../../packages/ui/static/js/lib/events.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language-state.js';
import { registerRouteCleanup, runRouteCleanups } from '../../packages/ui/static/js/lib/state.js';
import { stopPolling } from '../../packages/ui/static/js/components/jobs.js';
import { syncReaderCrossPairBadge } from '../../packages/ui/static/js/views/reader.js';
import { quickSaveWordAction } from '../../packages/ui/static/js/views/reader/vocab-actions.js';

const EN_PROFILE = { code: 'en', name: 'English', script: 'latin', direction: 'ltr', word_spaced: true, stopwords: [] };
const ES_PROFILE = { code: 'es', name: 'Spanish', script: 'latin', direction: 'ltr', word_spaced: true, stopwords: [] };
const FR_PROFILE = { code: 'fr', name: 'French', script: 'latin', direction: 'ltr', word_spaced: true, stopwords: [] };
const JA_PROFILE = { code: 'ja', name: 'Japanese', script: 'kana', direction: 'ltr', word_spaced: false, stopwords: [] };

const EN_ES = { id: 'en-es', base: EN_PROFILE, target: ES_PROFILE };
const EN_FR = { id: 'en-fr', base: EN_PROFILE, target: FR_PROFILE };
const EN_JA = { id: 'en-ja', base: EN_PROFILE, target: JA_PROFILE };

const ALL_PAIRS = [EN_ES, EN_FR, EN_JA];
const ALL_PROFILES = [EN_PROFILE, ES_PROFILE, FR_PROFILE, JA_PROFILE];

function jsonResponse(payload, status = 200) {
  const raw = JSON.stringify(payload);
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => 'application/json' },
    text: async () => raw,
    json: async () => payload,
  };
}

function makeNode(tag = 'div', attrs = {}) {
  const listeners = new Map();
  const classes = new Set((attrs.className || '').split(/\s+/).filter(Boolean));
  const attrMap = new Map();
  const dataset = {};
  let innerHtml = '';
  let text = attrs.textContent || '';

  const node = {
    tagName: tag.toUpperCase(),
    id: attrs.id || '',
    hidden: Boolean(attrs.hidden),
    disabled: false,
    value: attrs.value || '',
    title: '',
    style: { setProperty() {}, removeProperty() {} },
    dataset,
    children: [],
    parentNode: null,
    isConnected: true,
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) { classes.delete(c); return false; }
          classes.add(c);
          return true;
        }
        if (force) classes.add(c);
        else classes.delete(c);
        return Boolean(force);
      },
      contains: (c) => classes.has(c),
    },
    get className() {
      return [...classes].join(' ');
    },
    set className(val) {
      classes.clear();
      String(val || '').split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    get innerHTML() {
      return innerHtml;
    },
    set innerHTML(val) {
      innerHtml = String(val || '');
    },
    get textContent() {
      return text;
    },
    set textContent(val) {
      text = String(val ?? '');
    },
    get firstChild() {
      return this.children[0] || null;
    },
    setAttribute(name, val) {
      attrMap.set(name, String(val));
      if (name === 'id') this.id = String(val);
      if (name === 'title') this.title = String(val);
      if (name.startsWith('data-')) {
        const key = name.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        dataset[key] = String(val);
      }
    },
    getAttribute(name) {
      return attrMap.has(name) ? attrMap.get(name) : null;
    },
    hasAttribute(name) {
      return attrMap.has(name);
    },
    removeAttribute(name) {
      attrMap.delete(name);
    },
    appendChild(child) {
      if (child.parentNode) child.parentNode.removeChild(child);
      child.parentNode = this;
      this.children.push(child);
      return child;
    },
    append(...children) {
      for (const child of children) {
        if (child && typeof child === 'object') this.appendChild(child);
      }
    },
    prepend(child) {
      if (child.parentNode) child.parentNode.removeChild(child);
      child.parentNode = this;
      this.children.unshift(child);
      return child;
    },
    insertBefore(child, ref) {
      if (child.parentNode) child.parentNode.removeChild(child);
      child.parentNode = this;
      const idx = ref ? this.children.indexOf(ref) : -1;
      if (idx === -1) this.children.push(child);
      else this.children.splice(idx, 0, child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      child.parentNode = null;
      return child;
    },
    remove() {
      if (this.parentNode) this.parentNode.removeChild(this);
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type);
      if (list) listeners.set(type, list.filter((f) => f !== fn));
    },
    dispatchEvent(evt) {
      const list = listeners.get(evt?.type) || [];
      for (const fn of [...list]) fn(evt);
      return true;
    },
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    },
    querySelectorAll(sel) {
      const results = [];
      const visit = (el) => {
        for (const child of el.children) {
          if (matchesSelector(child, sel)) results.push(child);
          visit(child);
        }
      };
      visit(this);
      return results;
    },
    closest() { return null; },
    contains(target) {
      if (target === this) return true;
      return this.children.some((c) => c.contains(target));
    },
    focus() { this.focused = true; },
    getBoundingClientRect() { return { top: 0, left: 0, width: 100, height: 40, bottom: 40, right: 100 }; },
  };
  return node;
}

function matchesSelector(el, sel) {
  if (!el || !sel) return false;
  if (sel === '.article-head .source') return el.classList.contains('source');
  if (sel === '.chip.accent[data-reader-pair]') {
    return el.classList.contains('chip') && el.classList.contains('accent') && Boolean(el.dataset.readerPair || el.getAttribute('data-reader-pair'));
  }
  if (sel === '[data-reader-pair]') {
    return Boolean(el.dataset.readerPair || el.getAttribute('data-reader-pair'));
  }
  if (sel.startsWith('#')) return el.id === sel.slice(1);
  if (sel.startsWith('.')) return el.classList.contains(sel.slice(1));
  return el.tagName.toLowerCase() === sel.toLowerCase();
}

function createMainHarness({ hash = '#/library', fetchImpl }) {
  const bySelector = new Map();
  const ids = [
    '#view', '#reader-bar', '#read-player', '#reader-aids', '#reader-back',
    '#btn-read-aloud', '#font-up', '#font-down', '#btn-import', '#btn-settings',
    '#pair-base', '#pair-target', '#pair-swap', '#modal', '#popover',
    '#selection-bar', '#activity', '#palette', '#due-pill', '#btn-done',
    '#btn-share', '#prose', '#btn-mode-fade', '#btn-mode-target', '#live-polite',
    '#live-assertive', '#toasts', '#progress-bar', '#toc', '#reader-progress',
  ];
  for (const sel of ids) {
    bySelector.set(sel, makeNode('div', { id: sel.slice(1) }));
  }
  bySelector.set('.topbar', makeNode('header', { className: 'topbar' }));

  const view = bySelector.get('#view');
  const articleHead = makeNode('div', { className: 'article-head' });
  const sourceEl = makeNode('div', { className: 'source' });
  articleHead.appendChild(sourceEl);
  const proseEl = bySelector.get('#prose');
  const h1El = makeNode('h1');

  const origViewInnerHtml = Object.getOwnPropertyDescriptor(view, 'innerHTML');
  Object.defineProperty(view, 'innerHTML', {
    get() {
      return origViewInnerHtml.get.call(this);
    },
    set(val) {
      origViewInnerHtml.set.call(this, val);
      // Mirror cross-pair badge into sourceEl DOM subtree when reader renders header HTML
      sourceEl.children.length = 0;
      const badgeMatch = String(val).match(/<span class="chip accent" data-reader-pair="([^"]+)" title="([^"]*)">([^<]*)<\/span>/);
      if (badgeMatch) {
        const badge = makeNode('span', { className: 'chip accent', textContent: badgeMatch[3] });
        badge.setAttribute('data-reader-pair', badgeMatch[1]);
        badge.setAttribute('title', badgeMatch[2]);
        sourceEl.appendChild(badge);
      }
      const titleMatch = String(val).match(/<h1[^>]*>([^<]*)<\/h1>/);
      if (titleMatch) h1El.textContent = titleMatch[1];
    },
  });

  view.querySelector = (sel) => {
    if (sel === 'h1') return h1El;
    if (sel === '.article-head .source') return sourceEl;
    if (sel === '#prose') return proseEl;
    return sourceEl.querySelector(sel);
  };
  view.querySelectorAll = () => [];

  const body = makeNode('body');
  const docListeners = new Map();
  const doc = {
    title: '',
    activeElement: null,
    body,
    documentElement: { lang: 'en', dataset: {}, style: { setProperty() {} } },
    querySelector(sel) {
      if (sel === '.article-head .source') return sourceEl;
      return bySelector.get(sel) || null;
    },
    querySelectorAll() { return []; },
    getElementById(id) { return bySelector.get(`#${id}`) || null; },
    createElement(tag) { return makeNode(tag); },
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, []);
      docListeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = docListeners.get(type);
      if (list) docListeners.set(type, list.filter((f) => f !== fn));
    },
  };

  const winListeners = new Map();
  const win = {
    scrollToCalls: 0,
    scrollTo() { this.scrollToCalls += 1; },
    getSelection() { return { toString: () => '' }; },
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, []);
      winListeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = winListeners.get(type);
      if (list) winListeners.set(type, list.filter((f) => f !== fn));
    },
    dispatchEvent(evt) {
      const list = winListeners.get(evt?.type) || [];
      for (const fn of [...list]) fn(evt);
      return true;
    },
  };

  const prev = {
    document: globalThis.document,
    window: globalThis.window,
    location: globalThis.location,
    fetch: globalThis.fetch,
    setInterval: globalThis.setInterval,
    EventSource: globalThis.EventSource,
    CustomEvent: globalThis.CustomEvent,
    ResizeObserver: globalThis.ResizeObserver,
    timeoutOverride: globalThis.__DIGLOTA_STATUS_TIMEOUT_MS__,
  };

  globalThis.document = doc;
  globalThis.window = win;
  globalThis.location = { hash };
  globalThis.setInterval = () => 1;
  globalThis.ResizeObserver = undefined;
  globalThis.CustomEvent = class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.detail = init.detail;
    }
  };
  globalThis.EventSource = class {
    addEventListener() {}
    close() {}
  };
  globalThis.fetch = fetchImpl;

  return {
    doc,
    win,
    view,
    sourceEl,
    bySelector,
    cleanup() {
      stopPolling();
      runRouteCleanups();
      if (prev.document === undefined) delete globalThis.document;
      else globalThis.document = prev.document;
      if (prev.window === undefined) delete globalThis.window;
      else globalThis.window = prev.window;
      if (prev.location === undefined) delete globalThis.location;
      else globalThis.location = prev.location;
      if (prev.fetch === undefined) delete globalThis.fetch;
      else globalThis.fetch = prev.fetch;
      if (prev.setInterval === undefined) delete globalThis.setInterval;
      else globalThis.setInterval = prev.setInterval;
      if (prev.EventSource === undefined) delete globalThis.EventSource;
      else globalThis.EventSource = prev.EventSource;
      if (prev.CustomEvent === undefined) delete globalThis.CustomEvent;
      else globalThis.CustomEvent = prev.CustomEvent;
      if (prev.ResizeObserver === undefined) delete globalThis.ResizeObserver;
      else globalThis.ResizeObserver = prev.ResizeObserver;
      if (prev.timeoutOverride === undefined) delete globalThis.__DIGLOTA_STATUS_TIMEOUT_MS__;
      else globalThis.__DIGLOTA_STATUS_TIMEOUT_MS__ = prev.timeoutOverride;
    },
  };
}

function makeSampleArticle(slug, pairId, title) {
  return {
    slug,
    title,
    language_pair: pairId,
    stats: { words: 120, target_ratio: 0.5 },
    progress: { position: 0 },
    known: [],
    known_stages: {},
    blocks: [],
    focus_words: [],
  };
}

describe('Wave 50B Part 1: Cold-load Reader mount gate and in-place cross-pair badge sync', () => {
  beforeEach(() => {
    hydrateLanguage({ active: 'en-es', pairs: ALL_PAIRS, profiles: ALL_PROFILES });
    invalidateGlossary();
  });

  afterEach(() => {
    hydrateLanguage({ active: 'en-es', pairs: ALL_PAIRS, profiles: ALL_PROFILES });
    invalidateGlossary();
  });

  it('cold-loads #/read/<slug> on a non-default pair once with zero false cross-pair badge', async () => {
    let articleFetches = 0;
    const harness = createMainHarness({
      hash: '#/read/ja-story',
      fetchImpl: async (url) => {
        const s = String(url);
        if (s === '/api/status') {
          return jsonResponse({
            due_today: 0,
            active: 'en-ja',
            pairs: ALL_PAIRS,
            profiles: ALL_PROFILES,
            llm: { ready: false },
            tts: { provider: 'browser', ready: true, voices: {} },
          });
        }
        if (s === '/api/article/ja-story') {
          articleFetches += 1;
          return jsonResponse(makeSampleArticle('ja-story', 'en-ja', 'Tokyo Walk'));
        }
        if (s.startsWith('/api/glossary')) return jsonResponse({ entries: {} });
        return jsonResponse({});
      },
    });

    try {
      await import(`../../packages/ui/static/js/main.js?wave50b-ja=${Date.now()}`);
      await new Promise((r) => setTimeout(r, 40));

      assert.equal(articleFetches, 1, 'Reader should mount and fetch /api/article/ja-story exactly once');
      assert.equal(harness.sourceEl.querySelector('[data-reader-pair]'), null, 'matching pair must not flash cross-pair badge');
      assert.equal(harness.view.innerHTML.includes('data-reader-pair'), false);
    } finally {
      harness.cleanup();
    }
  });

  it('cold-loads cross-pair #/read/<slug> once with accurate cross-pair badge on initial paint', async () => {
    let articleFetches = 0;
    const harness = createMainHarness({
      hash: '#/read/fr-story',
      fetchImpl: async (url) => {
        const s = String(url);
        if (s === '/api/status') {
          return jsonResponse({
            due_today: 0,
            active: 'en-ja',
            pairs: ALL_PAIRS,
            profiles: ALL_PROFILES,
            llm: { ready: false },
            tts: { provider: 'browser', ready: true, voices: {} },
          });
        }
        if (s === '/api/article/fr-story') {
          articleFetches += 1;
          return jsonResponse(makeSampleArticle('fr-story', 'en-fr', 'Paris Walk'));
        }
        if (s.startsWith('/api/glossary')) return jsonResponse({ entries: {} });
        return jsonResponse({});
      },
    });

    try {
      await import(`../../packages/ui/static/js/main.js?wave50b-cross=${Date.now()}`);
      await new Promise((r) => setTimeout(r, 40));

      assert.equal(articleFetches, 1, 'Cross-pair Reader should fetch /api/article/fr-story once');
      const badge = harness.sourceEl.querySelector('.chip.accent[data-reader-pair]');
      assert.ok(badge, 'Cross-pair badge should render on initial paint');
      assert.equal(badge.getAttribute('data-reader-pair'), 'en-fr');
      assert.match(badge.title, /English → Japanese|Japanese/);
    } finally {
      harness.cleanup();
    }
  });

  it('cold-loads #/library on a non-default pair with a single view mount', async () => {
    let articlesFetches = 0;
    const harness = createMainHarness({
      hash: '#/library',
      fetchImpl: async (url) => {
        const s = String(url);
        if (s === '/api/status') {
          return jsonResponse({
            due_today: 0,
            active: 'en-ja',
            pairs: ALL_PAIRS,
            profiles: ALL_PROFILES,
            llm: { ready: false },
            tts: { provider: 'browser', ready: true, voices: {} },
          });
        }
        if (s === '/api/library') {
          articlesFetches += 1;
          return jsonResponse({ articles: [] });
        }
        return jsonResponse({});
      },
    });

    try {
      await import(`../../packages/ui/static/js/main.js?wave50b-lib=${Date.now()}`);
      await new Promise((r) => setTimeout(r, 40));

      assert.equal(articlesFetches, 1, '#/library should mount once after status hydration');
    } finally {
      harness.cleanup();
    }
  });

  it('still renders initial route when /api/status fails', async () => {
    let articleFetches = 0;
    const harness = createMainHarness({
      hash: '#/read/es-story',
      fetchImpl: async (url) => {
        const s = String(url);
        if (s === '/api/status') {
          return jsonResponse({ detail: 'offline' }, 503);
        }
        if (s === '/api/article/es-story') {
          articleFetches += 1;
          return jsonResponse(makeSampleArticle('es-story', 'en-es', 'Madrid Walk'));
        }
        if (s.startsWith('/api/glossary')) return jsonResponse({ entries: {} });
        return jsonResponse({});
      },
    });

    try {
      await import(`../../packages/ui/static/js/main.js?wave50b-fail=${Date.now()}`);
      await new Promise((r) => setTimeout(r, 40));

      assert.equal(articleFetches, 1, 'Reader should still mount when /api/status fails');
    } finally {
      harness.cleanup();
    }
  });

  it('reconciles Reader cross-pair badge in place after delayed status hydration without remounting or running route cleanups', async () => {
    let articleFetches = 0;
    let resolveStatus;
    const statusDeferred = new Promise((resolve) => { resolveStatus = resolve; });

    const harness = createMainHarness({
      hash: '#/read/ja-delayed',
      fetchImpl: async (url) => {
        const s = String(url);
        if (s === '/api/status') {
          return statusDeferred;
        }
        if (s === '/api/article/ja-delayed') {
          articleFetches += 1;
          return jsonResponse(makeSampleArticle('ja-delayed', 'en-ja', 'Kyoto Delayed'));
        }
        if (s.startsWith('/api/glossary')) return jsonResponse({ entries: {} });
        return jsonResponse({});
      },
    });
    globalThis.__DIGLOTA_STATUS_TIMEOUT_MS__ = 15;

    try {
      await import(`../../packages/ui/static/js/main.js?wave50b-delayed=${Date.now()}`);
      await new Promise((r) => setTimeout(r, 50));

      assert.equal(articleFetches, 1, 'Fallback timeout should mount Reader once while status is pending');
      assert.ok(harness.sourceEl.querySelector('[data-reader-pair]'), 'Initial timeout render shows temporary cross-pair badge against default en-es');

      let cleanupRan = false;
      registerRouteCleanup(() => { cleanupRan = true; });
      const scrollsBefore = harness.win.scrollToCalls;

      resolveStatus(jsonResponse({
        due_today: 0,
        active: 'en-ja',
        pairs: ALL_PAIRS,
        profiles: ALL_PROFILES,
        llm: { ready: false },
        tts: { provider: 'browser', ready: true, voices: {} },
      }));
      await new Promise((r) => setTimeout(r, 40));

      assert.equal(articleFetches, 1, 'Delayed status hydration must NOT refetch /api/article/<slug>');
      assert.equal(cleanupRan, false, 'Delayed status hydration must NOT run route cleanups on Reader');
      assert.equal(harness.win.scrollToCalls, scrollsBefore, 'Delayed status hydration must NOT reset window scroll');
      assert.equal(harness.sourceEl.querySelector('[data-reader-pair]'), null, 'False cross-pair badge should be removed in place');

      // Direct unit verification of syncReaderCrossPairBadge adding & updating badge in place
      assert.equal(syncReaderCrossPairBadge(EN_FR), true);
      const added = harness.sourceEl.querySelector('.chip.accent[data-reader-pair]');
      assert.ok(added, 'syncReaderCrossPairBadge should insert badge when global pair differs');
      assert.equal(added.getAttribute('data-reader-pair'), 'en-ja');
      assert.match(added.title, /French/);

      assert.equal(syncReaderCrossPairBadge(EN_ES), true);
      const updated = harness.sourceEl.querySelector('.chip.accent[data-reader-pair]');
      assert.equal(updated, added, 'syncReaderCrossPairBadge should update existing badge node in place');
      assert.match(updated.title, /Spanish/);

      assert.equal(syncReaderCrossPairBadge(EN_JA), true);
      assert.equal(harness.sourceEl.querySelector('[data-reader-pair]'), null, 'syncReaderCrossPairBadge should remove badge when pairs match');
    } finally {
      harness.cleanup();
    }
  });

  it('refreshes non-reader route when delayed status hydration resolves with a different pair', async () => {
    let articlesFetches = 0;
    let resolveStatus;
    const statusDeferred = new Promise((resolve) => { resolveStatus = resolve; });

    const harness = createMainHarness({
      hash: '#/library',
      fetchImpl: async (url) => {
        const s = String(url);
        if (s === '/api/status') return statusDeferred;
        if (s === '/api/library') {
          articlesFetches += 1;
          return jsonResponse({ articles: [] });
        }
        return jsonResponse({});
      },
    });
    globalThis.__DIGLOTA_STATUS_TIMEOUT_MS__ = 15;

    try {
      await import(`../../packages/ui/static/js/main.js?wave50b-lib-delayed=${Date.now()}`);
      await new Promise((r) => setTimeout(r, 50));
      assert.equal(articlesFetches, 1, 'Fallback timeout renders #/library once');

      resolveStatus(jsonResponse({
        due_today: 0,
        active: 'en-ja',
        pairs: ALL_PAIRS,
        profiles: ALL_PROFILES,
        llm: { ready: false },
        tts: { provider: 'browser', ready: true, voices: {} },
      }));
      await new Promise((r) => setTimeout(r, 50));
      assert.equal(articlesFetches, 2, 'Delayed pair change on non-reader route should invalidate cache and refresh');
    } finally {
      harness.cleanup();
    }
  });
});

describe('Wave 50B Part 2: Split deck/article glossary cache invalidation and in-place Reader saves', () => {
  const origFetch = globalThis.fetch;

  beforeEach(() => {
    hydrateLanguage({ active: 'en-es', pairs: ALL_PAIRS, profiles: ALL_PROFILES });
    invalidateGlossary();
  });

  afterEach(() => {
    invalidateGlossary();
    if (origFetch === undefined) delete globalThis.fetch;
    else globalThis.fetch = origFetch;
  });

  it('invalidates only deck glossary on invalidateDeckGlossary / scope: deck while preserving article caches', async () => {
    let deckFetches = 0;
    let articleFetches = 0;
    globalThis.fetch = async (url) => {
      const s = String(url);
      if (s === '/api/glossary') {
        deckFetches += 1;
        return jsonResponse({
          entries: {
            'w:libro': [{ term: 'libro', gloss: deckFetches === 1 ? 'book (old)' : 'book (edited)', source: 'your deck' }],
          },
        });
      }
      if (s === '/api/glossary/article/es-story') {
        articleFetches += 1;
        return jsonResponse({
          entries: {
            'w:ventana': [{ term: 'ventana', gloss: 'window', source: 'lexicon' }],
          },
          base_entries: {
            'w:window': [{ term: 'window', gloss: 'ventana', source: 'lexicon' }],
          },
          ipa: {
            'w:ventana': '/benˈtana/',
          },
        });
      }
      return jsonResponse({});
    };

    await ensureGlossary('es-story');
    assert.equal(deckFetches, 1);
    assert.equal(articleFetches, 1);
    assert.equal(localEntry('libro', 'es-story')?.gloss, 'book (old)');
    assert.equal(localEntry('ventana', 'es-story')?.gloss, 'window');
    assert.equal(localEntry('window', 'es-story', { role: 'base' })?.gloss, 'ventana');
    assert.equal(localIpa('ventana', 'es-story'), '/benˈtana/');

    // Deck-only invalidation clears deck glossary but keeps article lexicon, base lexicon, and IPA
    invalidateDeckGlossary();
    assert.equal(localEntry('libro', 'es-story'), null);
    assert.equal(localEntry('ventana', 'es-story')?.gloss, 'window');
    assert.equal(localEntry('window', 'es-story', { role: 'base' })?.gloss, 'ventana');
    assert.equal(localIpa('ventana', 'es-story'), '/benˈtana/');

    // Re-ensuring refetches only /api/glossary, NOT /api/glossary/article/es-story
    await ensureGlossary('es-story');
    assert.equal(deckFetches, 2);
    assert.equal(articleFetches, 1);
    assert.equal(localEntry('libro', 'es-story')?.gloss, 'book (edited)');

    // scope: 'deck' behaves identically to invalidateDeckGlossary
    invalidateGlossary({ scope: 'deck' });
    assert.equal(localEntry('libro', 'es-story'), null);
    assert.equal(localEntry('ventana', 'es-story')?.gloss, 'window');
    assert.equal(localIpa('ventana', 'es-story'), '/benˈtana/');

    // Full invalidation clears both deck and article caches
    invalidateGlossary();
    assert.equal(localEntry('ventana', 'es-story'), null);
    assert.equal(localEntry('window', 'es-story', { role: 'base' }), null);
    assert.equal(localIpa('ventana', 'es-story'), '');
  });

  it('prevents stale in-flight /api/glossary response from repopulating cache after invalidateDeckGlossary', async () => {
    let resolveStaleDeck;
    globalThis.fetch = (url) => {
      if (String(url) === '/api/glossary') {
        return new Promise((resolve) => { resolveStaleDeck = resolve; });
      }
      return Promise.resolve(jsonResponse({ entries: {} }));
    };

    const inflight = ensureGlossary();
    invalidateDeckGlossary();
    resolveStaleDeck(jsonResponse({
      entries: { 'w:stale': [{ term: 'stale', gloss: 'old value' }] },
    }));
    await inflight;

    assert.equal(localEntry('stale', null), null, 'Stale in-flight deck glossary must not repopulate after invalidation');
  });

  it('preserves deck & article caches on Reader saves (including Shift+Click quick-save) and scopes Cards/Stats/unknown events in main.js', async () => {
    let lookupCalls = 0;
    let saveCalls = 0;
    const harness = createMainHarness({
      hash: '#/library',
      fetchImpl: async (url) => {
        const s = String(url);
        if (s === '/api/status') {
          return jsonResponse({
            due_today: 0,
            active: 'en-es',
            pairs: ALL_PAIRS,
            profiles: ALL_PROFILES,
            llm: { ready: false },
            tts: { provider: 'browser', ready: true, voices: {} },
          });
        }
        if (s === '/api/library') return jsonResponse({ articles: [] });
        if (s === '/api/glossary') {
          return jsonResponse({
            entries: {
              'w:casa': [{ term: 'casa', gloss: 'house', source: 'your deck' }],
            },
          });
        }
        if (s === '/api/glossary/article/es-story') {
          return jsonResponse({
            entries: {
              'w:gato': [{ term: 'gato', lemma: 'gato', gloss: 'cat', ipa: '/ˈɡato/', source: 'lexicon' }],
              'w:perro': [{ term: 'perro', lemma: 'perro', gloss: 'dog', ipa: '/ˈpero/', source: 'lexicon' }],
            },
            base_entries: {
              'w:cat': [{ term: 'cat', gloss: 'gato', source: 'lexicon' }],
            },
            ipa: {
              'w:gato': '/ˈɡato/',
              'w:perro': '/ˈpero/',
            },
          });
        }
        if (s === '/api/word/save') {
          saveCalls += 1;
          return jsonResponse({ ok: true, total: saveCalls });
        }
        if (s === '/api/word/lookup') {
          lookupCalls += 1;
          return jsonResponse({ term: 'fallback', gloss: 'fallback' });
        }
        return jsonResponse({});
      },
    });

    try {
      await import(`../../packages/ui/static/js/main.js?wave50b-cache=${Date.now()}`);
      await new Promise((r) => setTimeout(r, 30));

      await ensureGlossary('es-story');
      assert.equal(localEntry('casa', 'es-story')?.gloss, 'house');
      assert.equal(localEntry('gato', 'es-story')?.gloss, 'cat');
      assert.equal(localEntry('perro', 'es-story')?.gloss, 'dog');
      assert.equal(localIpa('perro', 'es-story'), '/ˈpero/');

      // 1. Shift+Click quick-save of two consecutive words: cache stays intact and zero /api/word/lookup calls happen
      const word1 = { dataset: { word: 'gato' } };
      const word2 = { dataset: { word: 'perro' } };
      const readerStateStub = {
        article: { slug: 'es-story' },
        pair: EN_ES,
        saved: new Set(),
        knownStages: { lemmas: new Map(), stems: new Map() },
      };

      await quickSaveWordAction(word1, 'es-story', {
        state: readerStateStub,
        getSentenceContext: () => ({ text: 'El gato duerme.', runs: [] }),
      });
      assert.equal(lookupCalls, 0, 'First quick-save should use cached article entry without /api/word/lookup');
      assert.equal(localEntry('casa', 'es-story')?.gloss, 'house', 'Deck glossary remains populated after quick-save');
      assert.equal(localEntry('perro', 'es-story')?.gloss, 'dog', 'Article lexicon remains populated after quick-save');
      assert.equal(localIpa('perro', 'es-story'), '/ˈpero/', 'Article IPA map remains populated after quick-save');

      await quickSaveWordAction(word2, 'es-story', {
        state: readerStateStub,
        getSentenceContext: () => ({ text: 'El perro corre.', runs: [] }),
      });
      assert.equal(lookupCalls, 0, 'Second quick-save must reuse cached local entry without /api/word/lookup');

      // 2. Focus rail save with source: 'reader' preserves both deck and article caches
      cacheLocalEntry('sol', { term: 'sol', gloss: 'sun', source: 'your deck' }, 'es-story', { pair: EN_ES });
      emitWordSaved({ term: 'sol', lemma: 'sol', word: 'sol', gloss: 'sun', stage: 'new', source: 'reader' });
      assert.equal(localEntry('casa', 'es-story')?.gloss, 'house');
      assert.equal(localEntry('perro', 'es-story')?.gloss, 'dog');
      assert.equal(localIpa('perro', 'es-story'), '/ˈpero/');

      // 3. Cards edit triggers deck-only invalidation (clears deck glossary, keeps article lexicon & IPA)
      emitVocabChanged({ action: 'edit', scope: 'deck', wordId: 1 });
      assert.equal(localEntry('casa', 'es-story'), null, 'Cards edit should clear deck glossary');
      assert.equal(localEntry('perro', 'es-story')?.gloss, 'dog', 'Cards edit must preserve article lexicon');
      assert.equal(localEntry('cat', 'es-story', { role: 'base' })?.gloss, 'gato', 'Cards edit must preserve base lexicon');
      assert.equal(localIpa('perro', 'es-story'), '/ˈpero/', 'Cards edit must preserve IPA map');

      // Reload deck glossary, then test Cards delete -> deck-only invalidation
      await ensureGlossary('es-story');
      assert.equal(localEntry('casa', 'es-story')?.gloss, 'house');
      emitVocabChanged({ action: 'delete', scope: 'deck', wordId: 1, term: 'casa' });
      assert.equal(localEntry('casa', 'es-story'), null, 'Cards delete should clear deck glossary');
      assert.equal(localEntry('perro', 'es-story')?.gloss, 'dog', 'Cards delete must preserve article lexicon');
      assert.equal(localIpa('perro', 'es-story'), '/ˈpero/', 'Cards delete must preserve IPA map');

      // Reload deck glossary, then test Stats save (outside Reader) -> incremental deck update
      await ensureGlossary('es-story');
      assert.equal(localEntry('casa', 'es-story')?.gloss, 'house');
      emitWordSaved({ term: 'luna', lemma: 'luna', word: 'luna', gloss: 'moon', stage: 'new', source: 'stats' });
      assert.equal(localEntry('casa', 'es-story')?.gloss, 'house', 'Stats save should preserve existing deck glossary');
      assert.equal(localEntry('luna', 'es-story')?.gloss, 'moon', 'Stats save should incrementally add saved word to deck glossary');
      assert.equal(localEntry('perro', 'es-story')?.gloss, 'dog', 'Stats save must preserve article lexicon');
      assert.equal(localIpa('perro', 'es-story'), '/ˈpero/', 'Stats save must preserve IPA map');

      // Empty save payload without term/word/lemma falls back to deck-only invalidation
      emitWordSaved({ source: 'stats' });
      assert.equal(localEntry('casa', 'es-story'), null, 'Empty save payload should fall back to deck invalidation');
      assert.equal(localEntry('perro', 'es-story')?.gloss, 'dog', 'Fallback deck invalidation must preserve article lexicon');

      // Generic VOCAB_CHANGED without recognized action -> full invalidation
      emitVocabChanged({});
      assert.equal(localEntry('perro', 'es-story'), null, 'Unknown VOCAB_CHANGED should clear article lexicon');
      assert.equal(localIpa('perro', 'es-story'), '', 'Unknown VOCAB_CHANGED should clear IPA map');
    } finally {
      harness.cleanup();
    }
  });
});

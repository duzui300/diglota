import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { stopPolling } from '../../packages/ui/static/js/components/jobs.js';

function jsonResponse(payload) {
  const body = JSON.stringify(payload);
  return {
    ok: true,
    status: 200,
    headers: { get: () => 'application/json' },
    text: async () => body,
    json: async () => payload,
  };
}

function makeEl(id = '', opts = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set();
  const styleProps = new Map();
  const el = {
    id,
    tagName: (opts.tagName || 'DIV').toUpperCase(),
    hidden: Boolean(opts.hidden),
    disabled: false,
    innerHTML: '',
    textContent: opts.textContent || '',
    value: opts.value || '',
    dataset: { ...(opts.dataset || {}) },
    children: [],
    style: {
      setProperty(k, v) { styleProps.set(k, v); },
      getPropertyValue(k) { return styleProps.get(k) || ''; },
    },
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => (
        force === undefined
          ? (classes.has(c) ? classes.delete(c) : classes.add(c))
          : (force ? classes.add(c) : classes.delete(c))
      ),
      contains: (c) => classes.has(c),
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const arr = listeners.get(type);
      if (!arr) return;
      const idx = arr.indexOf(fn);
      if (idx >= 0) arr.splice(idx, 1);
    },
    async dispatch(type, ev = {}) {
      const arr = [...(listeners.get(type) || [])];
      for (const fn of arr) {
        await fn({
          target: this,
          currentTarget: this,
          preventDefault() {},
          stopPropagation() {},
          ...ev,
        });
      }
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    focus() { this._focused = true; },
    contains(node) { return node === this || this.children.includes(node); },
    closest() { return null; },
    querySelector(sel) {
      if (sel === 'h1' && this._h1) return this._h1;
      return null;
    },
    querySelectorAll() { return []; },
    appendChild(child) { this.children.push(child); return child; },
    remove() {},
    getBoundingClientRect() { return { top: 0, left: 0, right: 800, bottom: 48, width: 800, height: 48 }; },
  };
  return el;
}

describe('main.js route handling, title/focus sync, error fallback, and keyboard shortcuts', () => {
  it('routes across library, review, cards, stats, read, and error fallback paths cleanly', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;
    const prevSetInterval = globalThis.setInterval;
    const prevClearInterval = globalThis.clearInterval;
    const prevEventSource = globalThis.EventSource;
    const prevResizeObserver = globalThis.ResizeObserver;
    const prevNavigator = globalThis.navigator;
    const prevLocalStorage = globalThis.localStorage;
    const prevTimeout = globalThis.__DIGLOTA_STATUS_TIMEOUT_MS__;

    const storageMap = new Map();
    globalThis.localStorage = {
      getItem: (k) => (storageMap.has(k) ? storageMap.get(k) : null),
      setItem: (k, v) => storageMap.set(k, String(v)),
      removeItem: (k) => storageMap.delete(k),
    };
    globalThis.__DIGLOTA_STATUS_TIMEOUT_MS__ = 5;
    globalThis.setInterval = () => 1;
    globalThis.clearInterval = () => {};

    const createdSources = [];
    globalThis.EventSource = class {
      constructor(url) {
        this.url = url;
        this.readyState = 1;
        createdSources.push(this);
      }
      addEventListener() {}
      close() { this.closed = true; }
    };

    let resizeCb = null;
    const observedEls = [];
    globalThis.ResizeObserver = class {
      constructor(cb) { resizeCb = cb; }
      observe(el) { observedEls.push(el); }
      disconnect() {}
    };

    const view = makeEl('view');
    const h1 = makeEl('h1', { tagName: 'H1', textContent: 'My Article' });
    view._h1 = h1;
    const topbar = makeEl('topbar');
    const readerBar = makeEl('reader-bar');
    const readPlayer = makeEl('read-player');
    const skipLink = makeEl('skip', { tagName: 'A' });
    const modal = makeEl('modal', { hidden: true });
    const popover = makeEl('popover', { hidden: true });
    const selectionBar = makeEl('selection-bar', { hidden: true });
    const activity = makeEl('activity', { hidden: true });
    const voicesPopover = makeEl('player-voices-popover', { hidden: true });
    const readerAids = makeEl('reader-aids');
    const fontUp = makeEl('font-up');
    const fontDown = makeEl('font-down');
    const btnImport = makeEl('btn-import');
    const btnSettings = makeEl('btn-settings');
    const readerBack = makeEl('reader-back');
    const btnReadAloud = makeEl('btn-read-aloud');
    const pairBase = makeEl('pair-base', { tagName: 'SELECT', value: 'en' });
    const pairTarget = makeEl('pair-target', { tagName: 'SELECT', value: 'es' });
    const pairSwap = makeEl('pair-swap');
    const duePill = makeEl('due-pill');
    const toastEl = makeEl('toast');
    const srLive = makeEl('sr-live');
    const readingModeBtn = makeEl('rm-both', { dataset: { readingMode: 'both' } });
    const glossModeBtn = makeEl('gm-inline', { dataset: { glossMode: 'inline' } });
    const themeBtn = makeEl('theme-dark', { dataset: { themeSet: 'dark' } });

    const bySelector = new Map([
      ['#view', view],
      ['.topbar', topbar],
      ['#reader-bar', readerBar],
      ['#read-player', readPlayer],
      ['a.skip', skipLink],
      ['#modal', modal],
      ['#popover', popover],
      ['#selection-bar', selectionBar],
      ['#activity', activity],
      ['#player-voices-popover', voicesPopover],
      ['#reader-aids', readerAids],
      ['#font-up', fontUp],
      ['#font-down', fontDown],
      ['#btn-import', btnImport],
      ['#btn-settings', btnSettings],
      ['#reader-back', readerBack],
      ['#btn-read-aloud', btnReadAloud],
      ['#pair-base', pairBase],
      ['#pair-target', pairTarget],
      ['#pair-swap', pairSwap],
      ['#due-pill', duePill],
      ['#toast', toastEl],
      ['#live-polite', srLive],
      ['#live-assertive', makeEl('live-assertive')],
      ['#cards-sort', makeEl('cards-sort', { tagName: 'SELECT', value: 'recent' })],
      ['#cards-search', makeEl('cards-search', { tagName: 'INPUT' })],
      ['#cards-list', makeEl('cards-list')],
      ['#cards-summary', makeEl('cards-summary')],
      ['#cards-pager', makeEl('cards-pager')],
      ['#cards-count', makeEl('cards-count')],
      ['#cards-export', makeEl('cards-export')],
      ['#cards-stage-filters', makeEl('cards-stage-filters')],
      ['#btn-reset', makeEl('btn-reset')],
    ]);

    const docListeners = new Map();
    const winListeners = new Map();
    const body = makeEl('body');
    const docEl = makeEl('html');

    globalThis.document = {
      title: '',
      activeElement: null,
      body,
      documentElement: docEl,
      querySelector: (sel) => bySelector.get(sel) || null,
      querySelectorAll: (sel) => {
        if (sel === '#seg-reading-mode [data-reading-mode]') return [readingModeBtn];
        if (sel === '#seg-gloss-mode [data-gloss-mode]') return [glossModeBtn];
        if (sel === '.theme-switch button') return [themeBtn];
        return [];
      },
      getElementById: (id) => bySelector.get(`#${id}`) || null,
      createElement: (tag) => makeEl(tag),
      addEventListener(ev, fn) {
        if (!docListeners.has(ev)) docListeners.set(ev, []);
        docListeners.get(ev).push(fn);
      },
      removeEventListener() {},
      dispatchEvent() { return true; },
    };

    const loc = { hash: '#/library', origin: 'http://127.0.0.1:8787', pathname: '/' };
    globalThis.location = loc;
    const beaconCalls = [];
    Object.defineProperty(globalThis, 'navigator', {
      configurable: true,
      value: {
        sendBeacon(url, blob) {
          beaconCalls.push({ url, blob });
          return true;
        },
      },
    });
    globalThis.window = {
      location: loc,
      scrollTo() {},
      getComputedStyle: (el) => ({ position: el === topbar ? 'sticky' : 'static' }),
      addEventListener(ev, fn) {
        if (!winListeners.has(ev)) winListeners.set(ev, []);
        winListeners.get(ev).push(fn);
      },
      removeEventListener() {},
      dispatchEvent(ev) {
        for (const fn of (winListeners.get(ev.type) || [])) fn(ev);
        return true;
      },
      speechSynthesis: { getVoices: () => [], cancel() {}, speak() {} },
    };

    const emitWin = async (ev, payload = {}) => {
      for (const fn of (winListeners.get(ev) || [])) await fn(payload);
    };
    const emitDoc = async (ev, payload = {}) => {
      for (const fn of (docListeners.get(ev) || [])) await fn(payload);
    };

    let failNextRoute = false;
    let abortNextRoute = false;
    globalThis.fetch = async (url) => {
      const s = String(url);
      if (abortNextRoute && s.includes('/api/stats')) {
        abortNextRoute = false;
        const err = new Error('Aborted');
        err.name = 'AbortError';
        throw err;
      }
      if (failNextRoute && s.includes('/api/stats')) {
        failNextRoute = false;
        throw new Error('Stats backend offline');
      }
      if (s.includes('/api/status')) {
        return jsonResponse({
          active_pair: 'en-es',
          due_count: 2,
          llm: { ready: true },
          tts: { provider: 'openai', ready: true },
          language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
        });
      }
      if (s.includes('/api/tts/voices')) {
        return jsonResponse({ provider: 'openai', ready: true, voices: [] });
      }
      if (s.includes('/api/library')) {
        return jsonResponse({ articles: [], pairs: [] });
      }
      if (s.includes('/api/review')) {
        return jsonResponse({ cards: [], due: 0 });
      }
      if (s.includes('/api/vocab')) {
        return jsonResponse({ items: [], total: 0 });
      }
      if (s.includes('/api/stats')) {
        return jsonResponse({
          articles_total: 0,
          stages: { new: 0, learning: 0, young: 0, mature: 0 },
          activity_30d: [],
          articles: [],
          frequent_lookups: [],
        });
      }
      return jsonResponse({ ok: true });
    };

    const waitFor = async (predicate, label) => {
      for (let i = 0; i < 40; i += 1) {
        if (predicate()) return;
        await new Promise((r) => setTimeout(r, 5));
      }
      throw new Error(`Timed out waiting for: ${label} (title=${document.title}, html=${view.innerHTML.slice(0, 160)})`);
    };

    try {
      await import('../../packages/ui/static/js/main.js');
      await waitFor(() => document.title === 'Library — Diglota', 'initial library route');
      assert.equal(h1.getAttribute('tabindex'), '-1');
      assert.equal(h1._focused, true);

      // ResizeObserver callback + skip link
      if (resizeCb && observedEls.length) {
        resizeCb([{ target: topbar }]);
      }
      await skipLink.dispatch('click');
      assert.equal(view._focused, true);

      // Route to review, cards, stats
      loc.hash = '#/review';
      await emitWin('hashchange');
      await waitFor(() => document.title === 'Review — Diglota', 'review route');

      loc.hash = '#/cards';
      await emitWin('hashchange');
      await waitFor(() => document.title === 'Saved words — Diglota', 'cards route');

      loc.hash = '#/stats';
      await emitWin('hashchange');
      await waitFor(() => document.title === 'Progress — Diglota', 'stats route');

      // Route AbortError is ignored without rendering error panel
      abortNextRoute = true;
      await emitWin('hashchange');
      await new Promise((r) => setTimeout(r, 15));
      assert.equal(document.title, 'Progress — Diglota');

      // Route failure renders error fallback panel and sets Error title
      failNextRoute = true;
      await emitWin('hashchange');
      await waitFor(() => document.title === 'Error — Diglota', 'error fallback route');
      assert.ok(view.innerHTML.includes('Something went wrong'));
      assert.ok(view.innerHTML.includes('Stats backend offline'));

      // #view hashchange is ignored
      loc.hash = '#view';
      await emitWin('hashchange');
      assert.equal(document.title, 'Error — Diglota');

      // Keyboard shortcuts: Ctrl+K, Escape stack, ?
      await emitDoc('keydown', { ctrlKey: true, key: 'k', target: body, preventDefault() {} });
      await emitDoc('keydown', { key: 'Escape', target: body, preventDefault() {} });
      voicesPopover.hidden = false;
      await emitDoc('keydown', { key: 'Escape', target: body, preventDefault() {} });
      assert.equal(voicesPopover.hidden, true);

      // Reading mode, gloss mode, font size, theme buttons
      await readingModeBtn.dispatch('click');
      await glossModeBtn.dispatch('click');
      await fontUp.dispatch('click');
      await fontDown.dispatch('click');
      await themeBtn.dispatch('click');

      // Custom events: vocab changed + beforeunload on read route
      loc.hash = '#/read/demo-article';
      await emitWin('beforeunload');
      await emitWin('diglota:vocab-changed', { detail: { action: 'save', source: 'stats' } });
      await emitWin('diglota:vocab-changed', { detail: { action: 'delete' } });
      await emitWin('diglota:vocab-changed', { detail: { action: 'reset' } });
    } finally {
      stopPolling();
      for (const src of createdSources) src.close();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
      globalThis.setInterval = prevSetInterval;
      globalThis.clearInterval = prevClearInterval;
      globalThis.EventSource = prevEventSource;
      globalThis.ResizeObserver = prevResizeObserver;
      Object.defineProperty(globalThis, 'navigator', { configurable: true, value: prevNavigator });
      globalThis.localStorage = prevLocalStorage;
      if (prevTimeout === undefined) delete globalThis.__DIGLOTA_STATUS_TIMEOUT_MS__;
      else globalThis.__DIGLOTA_STATUS_TIMEOUT_MS__ = prevTimeout;
    }
  });
});

import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const { runRouteCleanups } = await importLocal('packages/ui/static/js/lib/state.js');
const {
  closePopover,
  consumeDismissedPopoverAnchor,
  initPopoverListeners,
  showLookupPanel,
} = await importLocal('packages/ui/static/js/components/lookup-popover.js');
const {
  captureSelectionSentence,
  streamSelectionExplain,
} = await importLocal('packages/ui/static/js/components/selection-bar.js');
const { viewReader } = await importLocal('packages/ui/static/js/views/reader.js');
const { viewReview } = await importLocal('packages/ui/static/js/views/review.js');

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add: (...cls) => cls.forEach((c) => set.add(c)),
    remove: (...cls) => cls.forEach((c) => set.delete(c)),
    toggle: (c, force) => {
      const next = force === undefined ? !set.has(c) : Boolean(force);
      if (next) set.add(c);
      else set.delete(c);
      return next;
    },
    contains: (c) => set.has(c),
  };
}

function makeStubEl(id = '') {
  const attrs = new Map();
  const listeners = new Map();
  return {
    id,
    hidden: false,
    disabled: false,
    className: '',
    innerHTML: '',
    textContent: '',
    style: {},
    dataset: {},
    classList: makeClassList(),
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => attrs.get(k) ?? null,
    removeAttribute: (k) => attrs.delete(k),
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
    dispatch(type, event) {
      for (const fn of [...(listeners.get(type) || [])]) fn(event);
    },
    querySelector: () => null,
    querySelectorAll: () => [],
    getBoundingClientRect: () => ({ left: 10, top: 10, right: 50, bottom: 30, width: 40, height: 20 }),
    focus: () => {},
    contains: (node) => node === this,
  };
}

describe('Wave 12B: route lifecycle guards, popover anchor toggle, and selection sentence context', () => {
  it('aborts in-flight viewReader fetch on route cleanup and suppresses stale DOM writes and listeners', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const viewEl = makeStubEl('view');
    const readerBar = makeStubEl('reader-bar');
    readerBar.hidden = true;
    const docListeners = new Map();
    const winListeners = new Map();

    globalThis.document = {
      body: { classList: makeClassList(), appendChild: () => {} },
      getElementById: () => null,
      createElement: () => makeStubEl(),
      querySelector: (sel) => ({ '#view': viewEl, '#reader-bar': readerBar }[sel] || null),
      querySelectorAll: () => [],
      addEventListener(type, fn) {
        if (!docListeners.has(type)) docListeners.set(type, new Set());
        docListeners.get(type).add(fn);
      },
      removeEventListener(type, fn) { docListeners.get(type)?.delete(fn); },
    };
    globalThis.window = {
      innerWidth: 1200,
      innerHeight: 800,
      scrollX: 0,
      scrollY: 0,
      addEventListener(type, fn) {
        if (!winListeners.has(type)) winListeners.set(type, new Set());
        winListeners.get(type).add(fn);
      },
      removeEventListener(type, fn) { winListeners.get(type)?.delete(fn); },
    };

    let capturedSignal = null;
    let resolveFetch;
    globalThis.fetch = (_url, opts = {}) => {
      capturedSignal = opts.signal;
      return new Promise((resolve) => { resolveFetch = resolve; });
    };

    try {
      const pending = viewReader('slow-article');
      assert.ok(capturedSignal, 'viewReader should pass an AbortSignal to fetch');
      assert.equal(capturedSignal.aborted, false);

      // Navigate away before fetch resolves
      runRouteCleanups();
      assert.equal(capturedSignal.aborted, true, 'Route cleanup must abort in-flight article fetch');

      // Simulate another view writing to #view
      viewEl.innerHTML = '<div id="library-view">Library</div>';

      // Stale response resolves after navigation
      resolveFetch({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          slug: 'slow-article',
          title: 'Stale Title',
          blocks: [],
          stats: { words: 10 },
        }),
      });
      await pending;

      assert.equal(viewEl.innerHTML, '<div id="library-view">Library</div>', 'Stale response must not overwrite #view');
      assert.equal(readerBar.hidden, true, 'Stale response must not unhide #reader-bar');
      assert.equal(docListeners.get('keydown')?.size || 0, 0, 'Stale response must not attach keydown listener');
      assert.equal(winListeners.get('scroll')?.size || 0, 0, 'Stale response must not attach scroll listener');
    } finally {
      runRouteCleanups();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });

  it('aborts in-flight viewReview fetch on route cleanup and suppresses stale DOM writes and listeners', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const viewEl = makeStubEl('view');
    const readerBar = makeStubEl('reader-bar');
    readerBar.hidden = true;
    const docListeners = new Map();

    globalThis.document = {
      body: { classList: makeClassList(), appendChild: () => {} },
      getElementById: () => null,
      createElement: () => makeStubEl(),
      querySelector: (sel) => ({ '#view': viewEl, '#reader-bar': readerBar }[sel] || null),
      querySelectorAll: () => [],
      addEventListener(type, fn) {
        if (!docListeners.has(type)) docListeners.set(type, new Set());
        docListeners.get(type).add(fn);
      },
      removeEventListener(type, fn) { docListeners.get(type)?.delete(fn); },
    };
    globalThis.window = { innerWidth: 1200, innerHeight: 800, scrollX: 0, scrollY: 0 };

    let capturedSignal = null;
    let resolveFetch;
    globalThis.fetch = (_url, opts = {}) => {
      capturedSignal = opts.signal;
      return new Promise((resolve) => { resolveFetch = resolve; });
    };

    try {
      const pending = viewReview();
      assert.ok(capturedSignal, 'viewReview should pass an AbortSignal to fetch');
      assert.equal(capturedSignal.aborted, false);

      runRouteCleanups();
      assert.equal(capturedSignal.aborted, true, 'Route cleanup must abort in-flight review fetch');

      viewEl.innerHTML = '<div id="other-view">Other</div>';
      resolveFetch({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          cards: [{ id: 1, term: 'casa', gloss: 'house' }],
          due: 1,
          new_ready: 0,
        }),
      });
      await pending;

      assert.equal(viewEl.innerHTML, '<div id="other-view">Other</div>', 'Stale review response must not overwrite #view');
      assert.equal(docListeners.get('keydown')?.size || 0, 0, 'Stale review response must not attach keydown listener');
    } finally {
      runRouteCleanups();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });

  it('tracks active popover anchor dismissal on mousedown so re-clicking same word closes without reopening', () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;

    const pop = makeStubEl('popover');
    pop.hidden = true;
    const popTerm = makeStubEl('pop-term');
    const popSub = makeStubEl('pop-sub');
    const popBody = makeStubEl('pop-body');
    const popActions = makeStubEl('pop-actions');
    const popClose = makeStubEl('pop-close');
    const mousedownHandlers = [];

    globalThis.document = {
      body: { classList: makeClassList(), appendChild: () => {} },
      activeElement: null,
      getElementById: () => null,
      createElement: () => makeStubEl(),
      querySelector: (sel) => ({
        '#popover': pop,
        '#pop-term': popTerm,
        '#pop-sub': popSub,
        '#pop-body': popBody,
        '#pop-actions': popActions,
        '#pop-close': popClose,
      }[sel] || null),
      querySelectorAll: () => [],
      addEventListener(type, fn) {
        if (type === 'mousedown') mousedownHandlers.push(fn);
      },
      removeEventListener: () => {},
    };
    globalThis.window = {
      innerWidth: 1200,
      innerHeight: 800,
      scrollX: 0,
      scrollY: 0,
      addEventListener: () => {},
    };

    try {
      initPopoverListeners();
      const wordA = makeStubEl('word-a');
      wordA.closest = (sel) => (sel === '.w' ? wordA : null);
      const wordB = makeStubEl('word-b');
      wordB.closest = (sel) => (sel === '.w' ? wordB : null);

      showLookupPanel('casa', wordA, '');
      assert.equal(pop.hidden, false);

      // Mousedown on same active anchor wordA closes popover and marks wordA as dismissed
      for (const fn of mousedownHandlers) fn({ target: wordA });
      assert.equal(pop.hidden, true);
      assert.equal(consumeDismissedPopoverAnchor(wordA), true, 'First click after mousedown on active anchor should be consumed');
      assert.equal(consumeDismissedPopoverAnchor(wordA), false, 'Dismissed anchor flag should be consumed only once');

      // Reopen on wordA, then mousedown on wordB: wordB is NOT dismissed so it can open immediately
      showLookupPanel('casa', wordA, '');
      for (const fn of mousedownHandlers) fn({ target: wordB });
      assert.equal(pop.hidden, true);
      assert.equal(consumeDismissedPopoverAnchor(wordB), false, 'Clicking a different word should not be suppressed');
    } finally {
      closePopover({ restore: false });
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });

  it('captures enclosing .sent plain text and posts it as sentence to /api/explain/stream', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const sentNode = {
      textContent: '▸ La casa (the house) es grande.',
      cloneNode() {
        return {
          textContent: 'La casa es grande.',
          querySelectorAll: () => [],
        };
      },
    };
    const wordSpan = {
      nodeType: 1,
      closest: (sel) => (sel === '.sent' ? sentNode : null),
    };
    const textNode = { nodeType: 3, parentElement: wordSpan };
    const fakeSelection = {
      rangeCount: 1,
      getRangeAt: () => ({ commonAncestorContainer: textNode }),
      anchorNode: textNode,
    };

    assert.equal(captureSelectionSentence(fakeSelection), 'La casa es grande.');
    assert.equal(captureSelectionSentence({ rangeCount: 0, anchorNode: { nodeType: 1, closest: () => null } }), '');

    const pop = makeStubEl('popover');
    const popTerm = makeStubEl('pop-term');
    const popSub = makeStubEl('pop-sub');
    const popBody = makeStubEl('pop-body');
    const popActions = makeStubEl('pop-actions');

    globalThis.document = {
      body: { classList: makeClassList(), appendChild: () => {} },
      activeElement: null,
      getElementById: () => null,
      createElement: () => makeStubEl(),
      querySelector: (sel) => ({
        '#popover': pop,
        '#pop-term': popTerm,
        '#pop-sub': popSub,
        '#pop-body': popBody,
        '#pop-actions': popActions,
      }[sel] || null),
      querySelectorAll: () => [],
    };
    globalThis.window = { innerWidth: 1200, innerHeight: 800, scrollX: 0, scrollY: 0 };

    let postedBody = null;
    globalThis.fetch = async (_url, opts = {}) => {
      postedBody = JSON.parse(opts.body);
      return {
        ok: true,
        status: 200,
        headers: { get: () => 'application/json' },
        json: async () => ({ explanation: 'Explanation text' }),
      };
    };

    try {
      await streamSelectionExplain('casa', wordSpan, { sentence: 'La casa es grande.', slug: 'es-1' });
      assert.deepEqual(postedBody, {
        text: 'casa',
        sentence: 'La casa es grande.',
        question: null,
        slug: 'es-1',
      });

      // Fallback to text when sentence is omitted
      await streamSelectionExplain('casa', wordSpan, { slug: 'es-1' });
      assert.equal(postedBody.sentence, 'casa');
    } finally {
      closePopover({ restore: false });
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });
});

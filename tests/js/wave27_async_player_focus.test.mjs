import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  syncPlayerUi,
  wirePlayerControls,
} from '../../packages/ui/static/js/components/read-player.js';
import {
  reader as speechReader,
  stopReading,
  toggleReading,
} from '../../packages/ui/static/js/lib/speech.js';
import {
  gradeCard,
  revealCard,
  undoLastReview,
  viewReview,
} from '../../packages/ui/static/js/views/review.js';
import { viewLibrary } from '../../packages/ui/static/js/views/library.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

function makeNode(tag, { id = '', text = '', dataset = {}, parent = null } = {}) {
  const attrs = new Map();
  const listeners = new Map();
  const classes = new Set();
  const children = [];
  const node = {
    tagName: tag.toUpperCase(),
    nodeType: 1,
    id,
    disabled: false,
    hidden: false,
    isConnected: true,
    value: '',
    textContent: text,
    innerHTML: text,
    className: '',
    dataset: { ...dataset },
    parentElement: parent,
    children,
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (force) classes.add(c);
        else classes.delete(c);
      },
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      if (!listeners.has(type)) return;
      listeners.set(type, listeners.get(type).filter((f) => f !== fn));
    },
    dispatchEvent(ev) {
      for (const fn of [...(listeners.get(ev.type) || [])]) fn(ev);
    },
    click(ev = {}) {
      for (const fn of [...(listeners.get('click') || [])]) {
        fn({ stopPropagation() {}, preventDefault() {}, target: node, ...ev });
      }
    },
    contains(other) {
      if (other === node) return true;
      return children.some((child) => child.contains(other));
    },
    closest() { return null; },
    focus() {
      if (globalThis.document) globalThis.document.activeElement = node;
    },
    blur() {
      if (globalThis.document && globalThis.document.activeElement === node) {
        globalThis.document.activeElement = globalThis.document.body || null;
      }
    },
    getBoundingClientRect: () => ({ height: 40, width: 120, top: 0, bottom: 40 }),
    appendChild() {},
    remove() {},
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  if (parent && Array.isArray(parent.children)) {
    parent.children.push(node);
  }
  return node;
}

describe('Wave 27: read-player focus restoration and loading aria-busy', () => {
  it('restores focus to #btn-read-aloud on stop or loading cancel from inside #read-player, and does not steal external focus', () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;

    const headerBtn = makeNode('button', { id: 'btn-read-aloud', text: 'Read aloud' });
    const outsideEl = makeNode('button', { id: 'outside-word', text: 'hola' });
    const bar = makeNode('div', { id: 'read-player' });
    const prevBtn = makeNode('button', { id: 'player-prev', parent: bar });
    const toggleBtn = makeNode('button', { id: 'player-toggle', text: 'Play', parent: bar });
    const nextBtn = makeNode('button', { id: 'player-next', parent: bar });
    const stopBtn = makeNode('button', { id: 'player-stop', text: 'Close', parent: bar });
    const rateBtn = makeNode('button', { id: 'player-rate', text: '1.0×', parent: bar });
    const posEl = makeNode('span', { id: 'player-pos', parent: bar });
    const liveEl = makeNode('div', { id: 'live-polite' });
    const view = makeNode('main', { id: 'view' });
    const body = makeNode('body');

    const map = {
      '#btn-read-aloud': headerBtn,
      '#read-player': bar,
      '#player-prev': prevBtn,
      '#player-toggle': toggleBtn,
      '#player-next': nextBtn,
      '#player-stop': stopBtn,
      '#player-rate': rateBtn,
      '#player-pos': posEl,
      '#live-polite': liveEl,
      '#view': view,
    };

    globalThis.document = {
      activeElement: null,
      body,
      querySelector: (sel) => map[sel] || null,
      querySelectorAll: () => [],
      getElementById: (id) => map[`#${id}`] || null,
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = { innerWidth: 1024, addEventListener() {}, removeEventListener() {} };

    const saved = {
      state: speechReader.state,
      index: speechReader.index,
      total: speechReader.total,
    };
    try {
      wirePlayerControls();

      // 1. Loading state exposes aria-busy="true" on #btn-read-aloud and #player-toggle
      speechReader.state = 'loading';
      speechReader.index = 0;
      speechReader.total = 3;
      syncPlayerUi();
      assert.equal(bar.hidden, false);
      assert.equal(headerBtn.getAttribute('aria-busy'), 'true');
      assert.equal(toggleBtn.getAttribute('aria-busy'), 'true');

      // 2. Canceling loading via focused #player-toggle hides bar, clears aria-busy, and focuses #btn-read-aloud
      toggleBtn.focus();
      toggleReading();
      assert.equal(bar.hidden, true);
      assert.equal(headerBtn.getAttribute('aria-busy'), null);
      assert.equal(toggleBtn.getAttribute('aria-busy'), null);
      assert.equal(globalThis.document.activeElement, headerBtn);

      // 3. Stopping playback from focused #player-stop restores focus to #btn-read-aloud
      speechReader.state = 'playing';
      syncPlayerUi();
      assert.equal(bar.hidden, false);
      stopBtn.focus();
      stopReading();
      assert.equal(bar.hidden, true);
      assert.equal(globalThis.document.activeElement, headerBtn);

      // 4. Natural stop while focus is outside #read-player does NOT steal focus
      speechReader.state = 'playing';
      syncPlayerUi();
      outsideEl.focus();
      stopReading({ announceStatus: false });
      assert.equal(bar.hidden, true);
      assert.equal(globalThis.document.activeElement, outsideEl);
    } finally {
      speechReader.state = saved.state;
      speechReader.index = saved.index;
      speechReader.total = saved.total;
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });
});

describe('Wave 27: review.js focus-preserving grade and undo actions', () => {
  it('uses aria-disabled and aria-busy on #card-grades buttons and #review-undo, blocks duplicate clicks, and retains focus on error', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const view = makeNode('main', { id: 'view' });
    const readerBar = makeNode('div', { id: 'reader-bar' });
    const stage = makeNode('div', { id: 'review-stage' });
    const undoBtn = makeNode('button', { id: 'review-undo', text: 'Undo' });
    const autoAudio = makeNode('input', { id: 'review-auto-audio' });
    const cardHear = makeNode('button', { id: 'card-hear' });
    const cardFace = makeNode('div', { id: 'card-face' });
    const cardAnswer = makeNode('div', { id: 'card-answer' });
    const cardGrades = makeNode('div', { id: 'card-grades' });
    const toastHost = makeNode('div', { id: 'toasts' });
    toastHost.append = () => {};
    const liveEl = makeNode('div', { id: 'live-polite' });
    const body = makeNode('body');

    const gradeBtns = ['again', 'hard', 'good', 'easy'].map((rating) =>
      makeNode('button', { id: `grade-${rating}`, text: rating, dataset: { rating } }));

    const map = {
      '#view': view,
      '#reader-bar': readerBar,
      '#review-stage': stage,
      '#review-undo': undoBtn,
      '#review-auto-audio': autoAudio,
      '#card-hear': cardHear,
      '#card-face': cardFace,
      '#card-answer': cardAnswer,
      '#card-grades': cardGrades,
      '#toasts': toastHost,
      '#live-polite': liveEl,
    };

    globalThis.document = {
      activeElement: null,
      body,
      querySelector: (sel) => map[sel] || null,
      querySelectorAll: (sel) => (sel === '#card-grades button' ? gradeBtns : []),
      getElementById: (id) => map[`#${id}`] || null,
      createElement: (tag) => makeNode(tag),
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = { addEventListener() {}, removeEventListener() {}, dispatchEvent() {} };

    let gradeCalls = 0;
    let rejectGrade;
    let undoCalls = 0;
    let rejectUndo;
    globalThis.fetch = (url) => {
      const s = String(url);
      if (s.includes('/api/review/undo')) {
        undoCalls += 1;
        return new Promise((_, reject) => { rejectUndo = reject; });
      }
      if (s.includes('/api/review/card-1')) {
        gradeCalls += 1;
        if (gradeCalls === 1) {
          return new Promise((_, reject) => { rejectGrade = reject; });
        }
        return Promise.resolve({
          ok: true,
          status: 200,
          text: async () => JSON.stringify({ review_id: 99, card: { card_id: 'card-1' } }),
        });
      }
      if (s.includes('/api/review')) {
        return Promise.resolve({
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            due: 2,
            new_ready: 0,
            total_words: 2,
            cards: [
              { card_id: 'card-1', term: 'hola', gloss: 'hello' },
              { card_id: 'card-2', term: 'adiós', gloss: 'bye' },
            ],
          }),
        });
      }
      return Promise.resolve({ ok: true, status: 200, text: async () => '{}' });
    };

    try {
      await viewReview();
      revealCard();

      const goodBtn = gradeBtns[2];
      goodBtn.focus();
      const pendingGrade = gradeCard('good');

      assert.equal(goodBtn.disabled, false);
      assert.equal(goodBtn.getAttribute('aria-disabled'), 'true');
      assert.equal(goodBtn.getAttribute('aria-busy'), 'true');
      assert.equal(globalThis.document.activeElement, goodBtn);

      // Duplicate click while submitting is ignored
      goodBtn.click();
      assert.equal(gradeCalls, 1);

      rejectGrade(new Error('Review save failed'));
      await pendingGrade;

      assert.equal(goodBtn.disabled, false);
      assert.equal(goodBtn.getAttribute('aria-disabled'), null);
      assert.equal(goodBtn.getAttribute('aria-busy'), null);
      assert.equal(globalThis.document.activeElement, goodBtn);

      // Succeed on retry so #review-undo becomes available
      await gradeCard('good');
      assert.equal(undoBtn.hidden, false);

      // Trigger undo error and verify aria-disabled/aria-busy and focus retention
      undoBtn.focus();
      const pendingUndo = undoLastReview();
      assert.equal(undoBtn.disabled, false);
      assert.equal(undoBtn.getAttribute('aria-disabled'), 'true');
      assert.equal(undoBtn.getAttribute('aria-busy'), 'true');
      assert.equal(globalThis.document.activeElement, undoBtn);

      undoBtn.click();
      assert.equal(undoCalls, 1);

      rejectUndo(new Error('Undo failed'));
      await pendingUndo;
      assert.equal(undoBtn.disabled, false);
      assert.equal(undoBtn.getAttribute('aria-disabled'), null);
      assert.equal(undoBtn.getAttribute('aria-busy'), null);
      assert.equal(globalThis.document.activeElement, undoBtn);
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });
});

describe('Wave 27: library.js starter pair switch uses runFocusPreservingAction', () => {
  it('keeps focus on [data-switch-starter-pair] during switch and on error while blocking duplicates', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;
    const prevLoc = globalThis.location;

    const view = makeNode('main', { id: 'view' });
    const readerBar = makeNode('div', { id: 'reader-bar' });
    const starterBtn = makeNode('button', {
      id: 'starter-switch',
      text: 'Switch to English → Spanish',
      dataset: { switchStarterPair: 'en-es' },
    });
    const toastHost = makeNode('div', { id: 'toasts' });
    toastHost.append = () => {};
    const liveEl = makeNode('div', { id: 'live-polite' });
    const body = makeNode('body');

    view.querySelectorAll = (sel) => (sel === '[data-switch-starter-pair]' ? [starterBtn] : []);

    const map = {
      '#view': view,
      '#reader-bar': readerBar,
      '#toasts': toastHost,
      '#live-polite': liveEl,
    };

    globalThis.document = {
      activeElement: null,
      body,
      querySelector: (sel) => map[sel] || null,
      querySelectorAll: () => [],
      getElementById: (id) => map[`#${id}`] || null,
      createElement: (tag) => makeNode(tag),
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = { addEventListener() {}, removeEventListener() {}, dispatchEvent() {} };
    globalThis.location = { hash: '#/library' };

    let switchCalls = 0;
    let rejectSwitch;
    globalThis.fetch = (url) => {
      const s = String(url);
      if (s.includes('/api/settings')) {
        switchCalls += 1;
        return new Promise((_, reject) => { rejectSwitch = reject; });
      }
      if (s.includes('/api/library')) {
        return Promise.resolve({
          ok: true,
          status: 200,
          text: async () => JSON.stringify({ articles: [], words: 0 }),
        });
      }
      return Promise.resolve({ ok: true, status: 200, text: async () => '{}' });
    };

    try {
      await viewLibrary();
      starterBtn.focus();
      starterBtn.click();

      assert.equal(starterBtn.disabled, false);
      assert.equal(starterBtn.getAttribute('aria-disabled'), 'true');
      assert.equal(starterBtn.getAttribute('aria-busy'), 'true');
      assert.equal(globalThis.document.activeElement, starterBtn);

      // Duplicate click while in flight must be ignored
      starterBtn.click();
      assert.equal(switchCalls, 1);

      rejectSwitch(new Error('Pair switch failed'));
      await new Promise((r) => setTimeout(r, 15));

      assert.equal(starterBtn.disabled, false);
      assert.equal(starterBtn.getAttribute('aria-disabled'), null);
      assert.equal(starterBtn.getAttribute('aria-busy'), null);
      assert.equal(globalThis.document.activeElement, starterBtn);
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
      globalThis.location = prevLoc;
    }
  });
});

describe('Wave 27: main.js pair switch controls use aria-disabled and revert unauthorized select changes', () => {
  it('preserves focus on #pair-base/#pair-target/#pair-swap, blocks duplicate swaps, and reverts selects while busy', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;
    const prevSetInterval = globalThis.setInterval;
    const prevEventSource = globalThis.EventSource;
    const prevResizeObserver = globalThis.ResizeObserver;

    const pairBase = makeNode('select', { id: 'pair-base', dataset: { current: 'en' } });
    pairBase.value = 'en';
    const pairTarget = makeNode('select', { id: 'pair-target', dataset: { current: 'es' } });
    pairTarget.value = 'es';
    const pairSwap = makeNode('button', { id: 'pair-swap', text: '⇄' });
    const toastHost = makeNode('div', { id: 'toasts' });
    toastHost.append = () => {};
    const liveEl = makeNode('div', { id: 'live-polite' });
    const view = makeNode('main', { id: 'view' });
    const body = makeNode('body');

    const bySelector = {
      '#view': view,
      '#pair-base': pairBase,
      '#pair-target': pairTarget,
      '#pair-swap': pairSwap,
      '#toasts': toastHost,
      '#live-polite': liveEl,
      '#modal': Object.assign(makeNode('div', { id: 'modal' }), { hidden: true }),
      '#palette': Object.assign(makeNode('div', { id: 'palette' }), { hidden: true }),
      '#popover': Object.assign(makeNode('div', { id: 'popover' }), { hidden: true }),
      '#selection-bar': Object.assign(makeNode('div', { id: 'selection-bar' }), { hidden: true }),
      '#activity': Object.assign(makeNode('div', { id: 'activity' }), { hidden: true }),
      '#read-player': Object.assign(makeNode('div', { id: 'read-player' }), { hidden: true }),
      '#font-up': makeNode('button', { id: 'font-up' }),
      '#font-down': makeNode('button', { id: 'font-down' }),
      '#btn-import': makeNode('button', { id: 'btn-import' }),
      '#btn-settings': makeNode('button', { id: 'btn-settings' }),
      '#reader-back': makeNode('button', { id: 'reader-back' }),
      '#btn-read-aloud': makeNode('button', { id: 'btn-read-aloud' }),
      '#due-pill': makeNode('span', { id: 'due-pill' }),
      '#reader-bar': makeNode('div', { id: 'reader-bar' }),
      '#reader-aids': makeNode('div', { id: 'reader-aids' }),
      '.topbar': makeNode('header'),
    };

    globalThis.document = {
      title: '',
      activeElement: null,
      body,
      documentElement: { lang: 'en', dataset: {}, style: { setProperty: () => {} } },
      querySelector: (sel) => bySelector[sel] || null,
      querySelectorAll: () => [],
      getElementById: (id) => bySelector[`#${id}`] || null,
      createElement: (tag) => makeNode(tag),
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = {
      scrollTo: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => true,
    };
    globalThis.location = { hash: '#/library' };
    globalThis.setInterval = () => 1;
    globalThis.ResizeObserver = undefined;
    globalThis.EventSource = class {
      addEventListener() {}
      close() {}
    };

    let langCalls = 0;
    let rejectLang;
    globalThis.fetch = (url) => {
      const s = String(url);
      if (s.includes('/api/settings')) {
        langCalls += 1;
        return new Promise((_, reject) => { rejectLang = reject; });
      }
      return Promise.resolve({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ due_today: 0, articles: [] }),
      });
    };

    const { stopPolling } = await import('../../packages/ui/static/js/components/jobs.js');
    try {
      await import(`../../packages/ui/static/js/main.js?wave27=${Date.now()}`);
      await new Promise((r) => setTimeout(r, 20));

      // Trigger pair swap via focused #pair-swap
      pairSwap.focus();
      pairSwap.click();

      for (const ctrl of [pairBase, pairTarget, pairSwap]) {
        assert.equal(ctrl.disabled, false);
        assert.equal(ctrl.getAttribute('aria-disabled'), 'true');
        assert.equal(ctrl.getAttribute('aria-busy'), 'true');
      }
      assert.equal(globalThis.document.activeElement, pairSwap);

      // Duplicate swap click is ignored
      pairSwap.click();
      assert.equal(langCalls, 1);

      // Unauthorized select changes while in flight are reverted without starting another request
      pairBase.value = 'fr';
      pairBase.dispatchEvent({ type: 'change', target: pairBase });
      assert.equal(pairBase.value, 'en');
      assert.equal(langCalls, 1);

      pairTarget.value = 'de';
      pairTarget.dispatchEvent({ type: 'change', target: pairTarget });
      assert.equal(pairTarget.value, 'es');
      assert.equal(langCalls, 1);

      // Error clears aria-disabled/aria-busy while keeping focus on #pair-swap
      rejectLang(new Error('Switch failed'));
      await new Promise((r) => setTimeout(r, 15));

      for (const ctrl of [pairBase, pairTarget, pairSwap]) {
        assert.equal(ctrl.disabled, false);
        assert.equal(ctrl.getAttribute('aria-disabled'), null);
        assert.equal(ctrl.getAttribute('aria-busy'), null);
      }
      assert.equal(globalThis.document.activeElement, pairSwap);
    } finally {
      stopPolling();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
      globalThis.setInterval = prevSetInterval;
      globalThis.EventSource = prevEventSource;
      globalThis.ResizeObserver = prevResizeObserver;
    }
  });
});

describe('Wave 27: style.css aria-disabled styling coverage', () => {
  it('styles [aria-disabled="true"] alongside :disabled on .grades button and .pair-select/.pair-swap', () => {
    const css = fs.readFileSync(path.join(ROOT, 'packages/ui/static/style.css'), 'utf8');
    assert.match(css, /\.grades button:disabled,\s*\.grades button\[aria-disabled="true"\]/);
    assert.match(css, /\.grades button:hover:not\(:disabled\):not\(\[aria-disabled="true"\]\)/);
    assert.match(css, /\.pair-select\[aria-disabled="true"\]/);
    assert.match(css, /\.pair-swap\[aria-disabled="true"\]/);
  });
});

import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  isAriaDisabled,
  runFocusPreservingAction,
  setAriaDisabled,
} from '../../packages/ui/static/js/lib/busy-action.js';
import {
  captureFocusedJobControl,
  reconcileJobCards,
} from '../../packages/ui/static/js/lib/job-list-reconciler.js';
import {
  syncPlayerUi,
  wirePlayerControls,
} from '../../packages/ui/static/js/components/read-player.js';
import { reader as speechReader } from '../../packages/ui/static/js/lib/speech.js';
import { createPopupController } from '../../packages/extension/popup.js';

function makeMockButton(id = 'btn', text = 'Action') {
  const attrs = new Map();
  const listeners = new Map();
  const classes = new Set();
  const btn = {
    id,
    disabled: false,
    hidden: false,
    textContent: text,
    innerHTML: text,
    dataset: {},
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
    click(ev = {}) {
      for (const fn of listeners.get('click') || []) fn(ev);
    },
    focus() {
      btn._focused = true;
    },
    _focused: false,
    _attrs: attrs,
  };
  return btn;
}

describe('Wave 24A Part 1: Focus-preserving busy-action helper', () => {
  it('sets aria-disabled and aria-busy without setting native disabled, blocks re-entry, and recovers on error', async () => {
    const btn = makeMockButton('save-btn', 'Save');
    let calls = 0;
    let release;
    const gate = new Promise((resolve) => { release = resolve; });

    const first = runFocusPreservingAction(btn, async () => {
      calls += 1;
      await gate;
    });

    assert.equal(btn.disabled, false, 'Must not set native .disabled so keyboard focus is preserved');
    assert.equal(isAriaDisabled(btn), true);
    assert.equal(btn.getAttribute('aria-disabled'), 'true');
    assert.equal(btn.getAttribute('aria-busy'), 'true');

    // Concurrent re-entry must be ignored while busy
    const second = await runFocusPreservingAction(btn, async () => {
      calls += 1;
    });
    assert.equal(second, undefined);
    assert.equal(calls, 1);

    release();
    await first;
    assert.equal(isAriaDisabled(btn), false);
    assert.equal(btn.getAttribute('aria-disabled'), null);
    assert.equal(btn.getAttribute('aria-busy'), null);

    // Error path clears aria-disabled and aria-busy and rethrows
    await assert.rejects(
      () => runFocusPreservingAction(btn, async () => { throw new Error('network down'); }),
      /network down/,
    );
    assert.equal(isAriaDisabled(btn), false);
    assert.equal(btn.getAttribute('aria-busy'), null);
  });

  it('supports keepDisabled for terminal states while clearing aria-busy', async () => {
    const btn = makeMockButton('done-btn', 'Mark finished');
    await runFocusPreservingAction(btn, async () => {
      btn.textContent = 'Finished';
    }, { keepDisabled: true });

    assert.equal(btn.disabled, false);
    assert.equal(btn.getAttribute('aria-disabled'), 'true');
    assert.equal(btn.getAttribute('aria-busy'), null);
    assert.equal(isAriaDisabled(btn), true);

    setAriaDisabled(btn, false, { busy: false });
    assert.equal(isAriaDisabled(btn), false);
  });
});

describe('Wave 24A Part 1: Pre-captured focusInfo in reconcileJobCards', () => {
  it('restores focus to remaining job action when pre-captured focusInfo is passed after card removal', () => {
    const prevDoc = globalThis.document;
    let activeEl = null;
    const makeAction = (datasetKey, id, ownerCard) => {
      const attrs = new Map();
      const el = {
        disabled: false,
        hidden: false,
        dataset: { [datasetKey]: id },
        getAttribute: (k) => attrs.get(k) ?? null,
        setAttribute: (k, v) => attrs.set(k, String(v)),
        removeAttribute: (k) => attrs.delete(k),
        closest: (sel) => (sel === '[data-job-id]' ? ownerCard : null),
        focus() { activeEl = el; },
      };
      return el;
    };

    const makeCard = (jobId, datasetKey, actionSelector) => {
      const card = {
        dataset: { jobId },
        _action: null,
        contains: (n) => n === card || n === card._action,
        querySelector: (sel) => {
          if (sel.includes(actionSelector) || sel.includes('data-job-')) return card._action;
          return null;
        },
        remove() {
          const idx = container.children.indexOf(card);
          if (idx >= 0) container.children.splice(idx, 1);
        },
      };
      card._action = makeAction(datasetKey, jobId, card);
      return card;
    };

    const card1 = makeCard('job-1', 'jobCancel', 'data-job-cancel');
    const card2 = makeCard('job-2', 'jobDismiss', 'data-job-dismiss');
    const container = {
      children: [card1, card2],
      contains: (n) => container.children.some((c) => c.contains(n)),
      querySelectorAll: (sel) => (sel === '[data-job-id]' ? [...container.children] : []),
      querySelector: (sel) => {
        if (sel.includes('job-2')) return card2._action;
        if (sel.includes('job-1')) return card1._action;
        return null;
      },
      insertBefore(node, ref) {
        const idx = ref ? container.children.indexOf(ref) : -1;
        if (idx >= 0) container.children.splice(idx, 0, node);
        else container.children.push(node);
      },
      appendChild(node) { container.children.push(node); },
    };

    globalThis.document = {
      get activeElement() { return activeEl; },
      createElement: () => ({
        _html: '',
        set innerHTML(v) { this._html = v; },
        get firstElementChild() {
          return this._html.includes('job-2') ? card2 : card1;
        },
      }),
    };

    try {
      // Focus is on job-1's cancel button before cancellation
      card1._action.focus();
      const preCaptured = captureFocusedJobControl(container);
      assert.equal(preCaptured?.jobId, 'job-1');
      assert.equal(preCaptured?.selector, '[data-job-cancel]');

      // Simulate focus lost to body before reconcile runs
      activeEl = null;

      reconcileJobCards(container, [{ id: 'job-2', html: '<div data-job-id="job-2"></div>' }], {
        focusInfo: preCaptured,
      });

      assert.equal(activeEl, card2._action, 'Focus must move to remaining job card action using pre-captured focusInfo');
    } finally {
      globalThis.document = prevDoc;
    }
  });
});

describe('Wave 24A Part 1: read-player aria-disabled during loading', () => {
  it('uses aria-disabled and aria-busy on #player-prev/#player-next while loading and guards clicks', () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevBtn = makeMockButton('player-prev', 'Previous');
    const nextBtn = makeMockButton('player-next', 'Next');
    const toggleBtn = makeMockButton('player-toggle', 'Play');
    const stopBtn = makeMockButton('player-stop', 'Close');
    const rateBtn = makeMockButton('player-rate', '1.0×');
    const posEl = { textContent: '' };
    const playerEl = { hidden: true };

    const map = {
      '#read-player': playerEl,
      '#player-prev': prevBtn,
      '#player-next': nextBtn,
      '#player-toggle': toggleBtn,
      '#player-stop': stopBtn,
      '#player-rate': rateBtn,
      '#player-pos': posEl,
    };
    globalThis.document = {
      body: { classList: { toggle() {}, contains: () => false, add() {}, remove() {} } },
      querySelector: (sel) => map[sel] || null,
      querySelectorAll: () => [],
      getElementById: () => null,
    };
    globalThis.window = { innerWidth: 1024, addEventListener() {}, removeEventListener() {} };

    const savedState = {
      state: speechReader.state,
      index: speechReader.index,
      total: speechReader.total,
    };
    try {
      wirePlayerControls();
      speechReader.state = 'loading';
      speechReader.index = 2;
      speechReader.total = 5;
      syncPlayerUi();

      assert.equal(prevBtn.disabled, false);
      assert.equal(nextBtn.disabled, false);
      assert.equal(prevBtn.getAttribute('aria-disabled'), 'true');
      assert.equal(prevBtn.getAttribute('aria-busy'), 'true');
      assert.equal(nextBtn.getAttribute('aria-disabled'), 'true');
      assert.equal(nextBtn.getAttribute('aria-busy'), 'true');

      // Once loading finishes, prev/next are re-enabled
      speechReader.state = 'playing';
      syncPlayerUi();
      assert.equal(prevBtn.getAttribute('aria-disabled'), null);
      assert.equal(prevBtn.getAttribute('aria-busy'), null);
      assert.equal(nextBtn.getAttribute('aria-disabled'), null);
      assert.equal(nextBtn.getAttribute('aria-busy'), null);
    } finally {
      speechReader.state = savedState.state;
      speechReader.index = savedState.index;
      speechReader.total = savedState.total;
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });
});

describe('Wave 24A Part 1: cards.js pagination focus restoration', () => {
  it('restores focus to #cards-next, #cards-prev, or #cards-search after pagination replaces #cards-list', async () => {
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;
    const prevWin = globalThis.window;

    let activeEl = null;
    const makeDomNode = (id = '') => {
      const attrs = new Map();
      const listeners = new Map();
      const node = {
        id,
        disabled: false,
        hidden: false,
        value: '',
        textContent: '',
        innerHTML: '',
        className: '',
        dataset: {},
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        setAttribute(k, v) { attrs.set(k, String(v)); },
        getAttribute(k) { return attrs.get(k) ?? null; },
        removeAttribute(k) { attrs.delete(k); },
        addEventListener(t, fn) {
          if (!listeners.has(t)) listeners.set(t, []);
          listeners.get(t).push(fn);
        },
        click() { for (const fn of listeners.get('click') || []) fn(); },
        focus() { activeEl = node; },
      };
      return node;
    };

    const view = makeDomNode('view');
    const readerBar = makeDomNode('reader-bar');
    const cardsSearch = makeDomNode('cards-search');
    const cardsStages = makeDomNode('cards-stages');
    const cardsSummary = makeDomNode('cards-summary');
    const cardsList = makeDomNode('cards-list');
    let currentPrev = null;
    let currentNext = null;

    Object.defineProperty(cardsList, 'innerHTML', {
      get() { return this._html || ''; },
      set(val) {
        this._html = String(val || '');
        currentPrev = this._html.includes('id="cards-prev"') ? makeDomNode('cards-prev') : null;
        if (currentPrev) currentPrev.disabled = /id="cards-prev"[^>]*disabled/.test(this._html);
        currentNext = this._html.includes('id="cards-next"') ? makeDomNode('cards-next') : null;
        if (currentNext) currentNext.disabled = /id="cards-next"[^>]*disabled/.test(this._html);
      },
    });
    cardsList.querySelector = (sel) => {
      if (sel === '#cards-prev') return currentPrev;
      if (sel === '#cards-next') return currentNext;
      return null;
    };
    cardsList.querySelectorAll = () => [];
    cardsStages.querySelectorAll = () => [];

    const staticMap = {
      '#view': view,
      '#reader-bar': readerBar,
      '#cards-search': cardsSearch,
      '#cards-stages': cardsStages,
      '#cards-summary': cardsSummary,
      '#cards-list': cardsList,
      '#cards-sort': makeDomNode('cards-sort'),
      '#live-polite': makeDomNode('live-polite'),
      '#live-assertive': makeDomNode('live-assertive'),
    };

    globalThis.document = {
      get activeElement() { return activeEl; },
      body: { appendChild() {}, classList: { add() {}, remove() {}, toggle() {}, contains: () => false } },
      getElementById: (id) => staticMap[`#${id}`] || null,
      querySelector: (sel) => {
        if (sel === '#cards-prev') return currentPrev;
        if (sel === '#cards-next') return currentNext;
        return staticMap[sel] || null;
      },
      querySelectorAll: () => [],
      createElement: () => makeDomNode(),
    };
    globalThis.window = { addEventListener() {}, removeEventListener() {}, dispatchEvent() {} };

    let pageNum = 0;
    globalThis.fetch = async (url) => {
      if (String(url).includes('/api/words')) {
        pageNum += 1;
        // Page 1: offset 0, matched 101 (next enabled, prev disabled)
        // Page 2: offset 100, 1 word, matched 101 (next disabled, prev enabled)
        const offset = pageNum === 1 ? 0 : 100;
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            words: [{ id: pageNum, term: `word-${pageNum}`, gloss: 'g', stage: 'new', reps: 0 }],
            stages: { new: 101, learning: 0, young: 0, mature: 0 },
            total: 101,
            matched: 101,
            limit: 100,
            offset,
          }),
        };
      }
      return { ok: true, status: 200, text: async () => '{}' };
    };

    try {
      const { viewCards } = await import('../../packages/ui/static/js/views/cards.js');
      await viewCards();
      assert.ok(currentNext && !currentNext.disabled, 'Page 1 Next button should be enabled');

      // Focus Next and click to advance to last page (where Next becomes disabled, Prev enabled)
      currentNext.focus();
      currentNext.click();
      await new Promise((r) => setTimeout(r, 15));

      assert.equal(activeEl, currentPrev, 'When #cards-next becomes disabled on last page, focus must fall back to #cards-prev');
    } finally {
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
      globalThis.window = prevWin;
    }
  });
});

describe('Wave 24A Part 1: extension popup #btn-submit error focus retention', () => {
  it('uses aria-disabled during submit and keeps focus on #btn-submit when submit fails', async () => {
    let activeEl = null;
    const makeEl = (id) => {
      const attrs = new Map();
      const listeners = new Map();
      const el = {
        id,
        disabled: false,
        hidden: false,
        value: '',
        textContent: 'Weave in Diglota',
        innerHTML: '',
        className: '',
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        setAttribute(k, v) { attrs.set(k, String(v)); },
        getAttribute(k) { return attrs.get(k) ?? null; },
        removeAttribute(k) { attrs.delete(k); },
        addEventListener(t, fn) {
          if (!listeners.has(t)) listeners.set(t, []);
          listeners.get(t).push(fn);
        },
        focus() { activeEl = el; },
        closest: () => null,
      };
      return el;
    };

    const submitBtn = makeEl('btn-submit');
    const submitErr = makeEl('submit-error');
    submitErr.hidden = true;
    const clipTitle = makeEl('clip-title');
    clipTitle.value = 'Demo';
    const clipText = makeEl('clip-text');
    clipText.value = 'Some article text to weave.';

    const els = {
      '#btn-submit': submitBtn,
      '#submit-error': submitErr,
      '#clip-title': clipTitle,
      '#clip-text': clipText,
    };

    const doc = {
      get activeElement() { return activeEl; },
      querySelector: (sel) => els[sel] || null,
      querySelectorAll: () => [],
      getElementById: (id) => els[`#${id}`] || null,
    };

    let sawAriaDisabledDuringFlight = false;
    const ctrl = createPopupController({
      doc,
      win: { matchMedia: () => ({ matches: false }) },
      chromeApi: {
        runtime: { sendMessage: async () => ({}) },
        storage: { local: { get: async () => ({}), set: async () => {} } },
      },
      submitImportAndTrackImpl: async () => {
        sawAriaDisabledDuringFlight = !submitBtn.disabled
          && submitBtn.getAttribute('aria-disabled') === 'true'
          && submitBtn.getAttribute('aria-busy') === 'true';
        throw new Error('Server temporarily unavailable');
      },
    });

    ctrl.state.api = async () => ({});
    ctrl.state.baseUrl = 'http://127.0.0.1:8787';
    ctrl.state.status = { weave_ready: true, mode: 'web' };
    ctrl.state.mode = 'edit';

    submitBtn.focus();
    assert.equal(doc.activeElement, submitBtn);

    await ctrl.handleSubmit();

    assert.equal(sawAriaDisabledDuringFlight, true, '#btn-submit must use aria-disabled + aria-busy while submitting');
    assert.equal(submitBtn.disabled, false);
    assert.equal(submitBtn.getAttribute('aria-disabled'), null);
    assert.equal(submitBtn.getAttribute('aria-busy'), null);
    assert.equal(submitErr.hidden, false);
    assert.equal(doc.activeElement, submitBtn, 'Focus must remain on #btn-submit after submit error');
  });
});

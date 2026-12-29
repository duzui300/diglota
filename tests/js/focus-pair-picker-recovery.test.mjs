import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import { openImport } from '../../packages/ui/static/js/modals/import-modal.js';
import { buildCardStageHtml } from '../../packages/ui/static/js/views/study-tabs.js';
import { createPopupJobsController } from '../../packages/extension/lib/popup-jobs.js';
import { createPopupPairController } from '../../packages/extension/lib/popup-pair.js';
import { createPopupCaptureController } from '../../packages/extension/lib/popup-capture.js';
import { createPopupStore, POPUP_EVENTS } from '../../packages/extension/lib/popup-store.js';
import { isFocusLost, isFocusWithin } from '../../packages/extension/lib/contracts.js';

function makeEl(tag = 'div', opts = {}) {
  const attrs = new Map(Object.entries(opts.attrs || {}));
  const listeners = new Map();
  const classes = new Set();
  const el = {
    tagName: tag.toUpperCase(),
    id: opts.id || '',
    value: opts.value ?? '',
    hidden: Boolean(opts.hidden),
    disabled: Boolean(opts.disabled),
    textContent: opts.textContent || '',
    _innerHTML: '',
    dataset: { ...(opts.dataset || {}) },
    children: [],
    parentNode: null,
    style: {},
    focusedCount: 0,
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
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    async trigger(type, ev = {}) {
      for (const fn of listeners.get(type) || []) await fn({ target: el, preventDefault() {}, ...ev });
    },
    focus() {
      el.focusedCount += 1;
      if (opts.doc) opts.doc.activeElement = el;
      else if (typeof globalThis.document === 'object' && globalThis.document) globalThis.document.activeElement = el;
    },
    contains(node) {
      if (node === el) return true;
      return el.children.some((child) => child === node || child.contains?.(node));
    },
    closest(sel) {
      let cur = el;
      while (cur) {
        if (sel === '[hidden]' && cur.hidden) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    appendChild(child) {
      child.parentNode = el;
      el.children.push(child);
      return child;
    },
    replaceChildren(...next) {
      el.children = [];
      next.forEach((c) => el.appendChild(c));
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    get innerHTML() { return el._innerHTML; },
    set innerHTML(val) { el._innerHTML = String(val); },
  };
  return el;
}

describe('Async focus preservation & Import Modal dual pair picker', () => {
  it('renders dual Base/Target + Swap picker in Import Modal, uses aria-disabled without double focus jumps, and auto-swaps', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const profiles = [
      { code: 'en', name: 'English' },
      { code: 'es', name: 'Spanish' },
      { code: 'fr', name: 'French' },
      { code: 'ja', name: 'Japanese' },
    ];
    const pairs = [];
    for (const base of profiles) {
      for (const target of profiles) {
        if (base.code !== target.code) pairs.push({ id: `${base.code}-${target.code}`, base, target });
      }
    }
    hydrateLanguage({ active: 'en-es', pairs, profiles });

    const wayLink = makeEl('button', { dataset: { way: 'link' } });
    const wayFile = makeEl('button', { dataset: { way: 'file' } });
    const wayPaste = makeEl('button', { dataset: { way: 'paste' } });
    const pairBase = makeEl('select', { id: 'import-pair-base', value: 'en', dataset: { current: 'en' } });
    const pairTarget = makeEl('select', { id: 'import-pair-target', value: 'es', dataset: { current: 'es' } });
    const pairSwap = makeEl('button', { id: 'import-pair-swap' });
    const urlInput = makeEl('input', { id: 'import-url', value: '' });
    const formHost = makeEl('div', { id: 'import-form' });

    const nodes = {
      '#modal': makeEl('div', { id: 'modal' }),
      '#modal-title': makeEl('h2', { id: 'modal-title' }),
      '#modal-body': makeEl('div', { id: 'modal-body' }),
      '#modal-close': makeEl('button', { id: 'modal-close' }),
      '#import-form': formHost,
      '#import-pair-base': pairBase,
      '#import-pair-target': pairTarget,
      '#import-pair-swap': pairSwap,
      '#import-controls-host': makeEl('div', { id: 'import-controls-host' }),
      '#import-link-fields': makeEl('div', { id: 'import-link-fields' }),
      '#import-file-fields': makeEl('div', { id: 'import-file-fields', hidden: true }),
      '#import-paste-fields': makeEl('div', { id: 'import-paste-fields', hidden: true }),
      '#import-source-field': makeEl('div', { id: 'import-source-field', hidden: true }),
      '#import-lede': makeEl('p', { id: 'import-lede' }),
      '#import-title-note': makeEl('span', { id: 'import-title-note' }),
      '#import-url': urlInput,
      '#import-url-error': makeEl('p', { id: 'import-url-error', hidden: true }),
      '#import-link-preflight': makeEl('div', { id: 'import-link-preflight' }),
      '#import-preview-btn': makeEl('button', { id: 'import-preview-btn' }),
      '#import-paste-preflight': makeEl('div', { id: 'import-paste-preflight' }),
      '#import-paste-preview-btn': makeEl('button', { id: 'import-paste-preview-btn' }),
      '#import-file-error': makeEl('p', { id: 'import-file-error', hidden: true }),
      '#import-text': makeEl('textarea', { id: 'import-text' }),
      '#import-text-error': makeEl('p', { id: 'import-text-error', hidden: true }),
      '#import-title': makeEl('input', { id: 'import-title' }),
      '#import-title-error': makeEl('p', { id: 'import-title-error', hidden: true }),
      '#import-source-url': makeEl('input', { id: 'import-source-url' }),
      '#import-source-url-error': makeEl('p', { id: 'import-source-url-error', hidden: true }),
      '#import-go': makeEl('button', { id: 'import-go' }),
      '#import-job': makeEl('div', { id: 'import-job' }),
      '#live-polite': makeEl('div', { id: 'live-polite' }),
    };

    const doc = {
      activeElement: null,
      body: { ...makeEl('body'), children: [nodes['#modal']] },
      querySelector: (sel) => nodes[sel] || null,
      querySelectorAll: (sel) => (sel === '[data-way]' ? [wayLink, wayFile, wayPaste] : []),
      getElementById: (id) => nodes[`#${id}`] || null,
      createElement: (tag) => makeEl(tag),
    };

    const jsonResp = (obj) => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify(obj),
      json: async () => obj,
    });

    let releaseSwitch = null;
    const postedPairs = [];
    globalThis.document = doc;
    globalThis.window = new EventTarget();
    globalThis.fetch = async (url, opts = {}) => {
      if (url === '/api/import/options') {
        return jsonResp({ default_level: 'auto', levels: [{ code: 'auto', name: 'Auto', grammar: '', suggested_ratio: 0.38 }], amounts: [], weaves: [] });
      }
      if (url === '/api/settings' && opts.method === 'POST') {
        const body = JSON.parse(opts.body);
        postedPairs.push(body.active_pair);
        if (releaseSwitch === 'HOLD') {
          await new Promise((resolve) => { releaseSwitch = resolve; });
        }
        return jsonResp({ active_pair: body.active_pair });
      }
      return jsonResp({ active: postedPairs.at(-1) || 'en-es', pairs, profiles });
    };

    try {
      await openImport('', '', { mode: 'link' });
      assert.match(formHost.innerHTML, /id="import-pair-base"/);
      assert.match(formHost.innerHTML, /id="import-pair-swap"/);
      assert.match(formHost.innerHTML, /id="import-pair-target"/);
      assert.doesNotMatch(formHost.innerHTML, /id="import-pair-select"/);

      const initialUrlFocusCount = urlInput.focusedCount;

      // Focus target select, switch to Japanese while holding request
      pairTarget.focus();
      releaseSwitch = 'HOLD';
      pairTarget.value = 'ja';
      const switchPromise = pairTarget.trigger('change');
      await Promise.resolve();

      assert.equal(pairTarget.disabled, false, 'must not use native disabled');
      assert.equal(pairTarget.getAttribute('aria-disabled'), 'true');
      assert.equal(pairTarget.getAttribute('aria-busy'), 'true');
      assert.equal(pairBase.getAttribute('aria-disabled'), 'true');
      assert.equal(pairSwap.getAttribute('aria-disabled'), 'true');
      assert.equal(doc.activeElement, pairTarget);

      // Unauthorized select change while busy must revert to in-flight value
      pairTarget.value = 'fr';
      await pairTarget.trigger('change');
      assert.equal(pairTarget.value, 'ja');

      releaseSwitch();
      await switchPromise;
      await new Promise((r) => setTimeout(r, 15));

      assert.deepEqual(postedPairs, ['en-ja']);
      assert.equal(pairTarget.getAttribute('aria-disabled'), null);
      assert.equal(pairTarget.getAttribute('aria-busy'), null);
      assert.equal(doc.activeElement, pairTarget, 'focus must stay on active pair control');
      assert.equal(urlInput.focusedCount, initialUrlFocusCount, 'pair switch must not jump focus to #import-url');

      // Selecting base === target auto-swaps target to previous base (ja-en)
      pairBase.value = 'ja';
      await pairBase.trigger('change');
      await new Promise((r) => setTimeout(r, 15));
      assert.equal(postedPairs.at(-1), 'ja-en');
      assert.equal(pairBase.value, 'ja');
      assert.equal(pairTarget.value, 'en');
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });

  it('defers extension mismatch focus restoration until showCaptureReady or showCaptureError settles', async () => {
    const doc = { activeElement: null, body: makeEl('body') };
    const ready = makeEl('div', { id: 'capture-ready', doc });
    const loading = makeEl('div', { id: 'capture-loading', hidden: true, doc });
    const errorBox = makeEl('div', { id: 'capture-error', hidden: true, doc });
    const errorText = makeEl('p', { id: 'capture-error-text', doc });
    const clipTitle = makeEl('input', { id: 'clip-title', doc });
    const switchEditBtn = makeEl('button', { id: 'btn-switch-edit', doc });
    const mismatchBox = makeEl('div', { id: 'clip-lang-mismatch', doc });
    const mismatchBtn = makeEl('button', { dataset: { switchPair: 'fr-es' }, doc });
    mismatchBox.appendChild(mismatchBtn);
    ready.appendChild(clipTitle);
    ready.appendChild(mismatchBox);
    errorBox.appendChild(switchEditBtn);

    const baseSelect = makeEl('select', { id: 'clip-pair-base', value: 'en', dataset: { current: 'en' }, doc });
    const targetSelect = makeEl('select', { id: 'clip-pair-target', value: 'es', dataset: { current: 'es' }, doc });
    const swapBtn = makeEl('button', { id: 'clip-pair-swap', doc });
    const pairRow = makeEl('div', { id: 'clip-pair-row', doc });
    const modeChips = makeEl('div', { id: 'mode-chips', doc });

    const byId = new Map([
      ['#capture-ready', ready],
      ['#capture-loading', loading],
      ['#capture-error', errorBox],
      ['#capture-error-text', errorText],
      ['#clip-title', clipTitle],
      ['#btn-switch-edit', switchEditBtn],
      ['#clip-lang-mismatch', mismatchBox],
      ['#clip-pair-base', baseSelect],
      ['#clip-pair-target', targetSelect],
      ['#clip-pair-swap', swapBtn],
      ['#clip-pair-row', pairRow],
      ['#mode-chips', modeChips],
    ]);
    doc.querySelector = (sel) => byId.get(sel) || null;
    doc.querySelectorAll = () => [];

    const store = createPopupStore();
    let failInspect = false;
    store.setConnection({
      baseUrl: 'http://127.0.0.1:8787',
      status: {
        active_pair: 'en-es',
        language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
        profiles: [{ code: 'en', name: 'English' }, { code: 'es', name: 'Spanish' }, { code: 'fr', name: 'French' }],
        weave_ready: true,
      },
      api: async (endpoint) => {
        if (endpoint === '/api/import/pair') {
          return {
            active_pair: 'fr-es',
            language: { base: { code: 'fr', name: 'French' }, target: { code: 'es', name: 'Spanish' } },
            options: { default_level: 'B1', levels: [{ code: 'B1', name: 'B1', suggested_ratio: 0.35 }], amounts: [], weaves: [] },
          };
        }
        if (endpoint === '/api/import/inspect') {
          if (failInspect) throw new Error('inspect failed');
          return { ok: true, title: 'Histoire', words: 200, paragraphs: 2, lang: 'fr', excerpt: 'Bonjour', plain_text: 'Bonjour', warnings: [] };
        }
        return {};
      },
    });
    store.setMode('page');
    store.setCapture({ ok: true, url: 'https://example.fr', title: 'Histoire', html: '<p>Bonjour</p>', fullCaptured: true });

    const moveFocusIfLost = (_source, fallbacks) => {
      for (const fn of fallbacks) {
        const el = typeof fn === 'function' ? fn() : fn;
        if (el && !el.hidden && !el.closest?.('[hidden]') && typeof el.focus === 'function') {
          el.focus();
          return true;
        }
      }
      return false;
    };

    const captureCtrl = createPopupCaptureController({ store, doc, chromeApi: {}, moveFocusIfLost });
    const pairCtrl = createPopupPairController({ store, doc, moveFocusIfLost });
    store.on(POPUP_EVENTS.INSPECT_NEEDED, (opts) => captureCtrl.inspectCurrentMode(opts));

    // Focus mismatch button inside #clip-lang-mismatch, trigger switch -> inspect succeeds -> lands on #clip-title
    mismatchBtn.focus();
    await pairCtrl.handlePairChange('fr-es', { source: 'mismatch' });
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(ready.hidden, false);
    assert.equal(doc.activeElement, clipTitle, 'focus should land on #clip-title after inspect settles');

    // Now test error settlement -> lands on #btn-switch-edit
    failInspect = true;
    mismatchBtn.focus();
    await pairCtrl.handlePairChange('fr-es', { source: 'mismatch' });
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(errorBox.hidden, false);
    assert.equal(doc.activeElement, switchEditBtn, 'focus should land on #btn-switch-edit when inspect fails');
  });

  it('moves focus to #btn-retry when dismissing the last cached job while offline in popup-jobs.js', () => {
    const doc = { activeElement: null, body: makeEl('body') };
    const captureSection = makeEl('section', { id: 'capture-section', hidden: true, doc });
    const weaveSection = makeEl('section', { id: 'weave-section', hidden: true, doc });
    const btnSubmit = makeEl('button', { id: 'btn-submit', doc });
    const clipTitle = makeEl('input', { id: 'clip-title', doc });
    weaveSection.appendChild(btnSubmit);
    captureSection.appendChild(clipTitle);

    const offlinePanel = makeEl('section', { id: 'offline-panel', hidden: false, doc });
    const btnRetry = makeEl('button', { id: 'btn-retry', doc });
    const btnOfflineOpts = makeEl('button', { id: 'btn-offline-options', doc });
    const btnOptions = makeEl('button', { id: 'btn-options', doc });
    offlinePanel.appendChild(btnRetry);
    offlinePanel.appendChild(btnOfflineOpts);

    const jobsSection = makeEl('section', { id: 'jobs-section', hidden: false, doc });
    const jobsList = makeEl('div', { id: 'jobs-list', doc });
    const dismissBtn = makeEl('button', { doc });
    jobsList.appendChild(dismissBtn);
    jobsSection.appendChild(jobsList);

    const byId = new Map([
      ['#jobs-section', jobsSection],
      ['#jobs-list', jobsList],
      ['#btn-submit', btnSubmit],
      ['#clip-title', clipTitle],
      ['#btn-retry', btnRetry],
      ['#btn-offline-options', btnOfflineOpts],
      ['#btn-options', btnOptions],
    ]);
    doc.querySelector = (sel) => byId.get(sel) || null;
    doc.querySelectorAll = () => [];

    const moveFocusIfLost = (_source, fallbacks) => {
      for (const fn of fallbacks) {
        const el = typeof fn === 'function' ? fn() : fn;
        if (el && !el.hidden && !el.closest?.('[hidden]') && typeof el.focus === 'function') {
          el.focus();
          return true;
        }
      }
      return false;
    };

    const store = createPopupStore();
    store.setJobs([]);
    dismissBtn.focus();

    const jobsCtrl = createPopupJobsController({
      store,
      doc,
      sendBg: async () => ({ ok: true, jobs: [] }),
      moveFocusIfLost,
    });
    jobsCtrl.renderJobs({ focusInfo: { jobId: 'j1' } });
    assert.equal(doc.activeElement, btnRetry, 'offline job dismiss should move focus to visible #btn-retry');
  });

  it('adds aria-controls="card-aid-hint" to #card-aid-hint-btn in study-tabs.js', () => {
    const html = buildCardStageHtml(
      { term: '食べる', reading: 'たべる', pos: 'verb', gloss: 'to eat' },
      { isProduce: false, blank: null, langLabel: 'Japanese', index: 0, total: 1, reviewAidMode: 'hint' },
    );
    assert.match(html, /id="card-aid-hint-btn"[^>]*aria-expanded="false"[^>]*aria-controls="card-aid-hint"/);
  });

  it('preserves focus on active [data-stage] chip in cards.js after fetchCardsPage resolves', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const viewEl = makeEl('div', { id: 'view' });
    const stagesHost = makeEl('div', { id: 'cards-stages' });
    const listHost = makeEl('div', { id: 'cards-list' });
    const summaryHost = makeEl('div', { id: 'cards-summary' });
    const searchInput = makeEl('input', { id: 'cards-search' });
    const sortSelect = makeEl('select', { id: 'cards-sort', value: 'due' });

    const parseChips = (html) => {
      const chips = [];
      const re = /data-stage="([^"]+)"/g;
      let m;
      while ((m = re.exec(html)) !== null) {
        const chip = makeEl('button', { dataset: { stage: m[1] } });
        chip.parentNode = stagesHost;
        chips.push(chip);
      }
      return chips;
    };

    Object.defineProperty(stagesHost, 'innerHTML', {
      get() { return this._html || ''; },
      set(val) {
        this._html = String(val);
        this.children = parseChips(this._html);
      },
    });
    stagesHost.querySelectorAll = (sel) => (sel === '[data-stage]' ? stagesHost.children : []);
    stagesHost.querySelector = (sel) => {
      if (sel === '[data-stage="all"]') return stagesHost.children.find((c) => c.dataset.stage === 'all') || null;
      if (sel === '[data-stage]') return stagesHost.children[0] || null;
      return null;
    };

    const byId = {
      '#view': viewEl,
      '#reader-bar': makeEl('div', { id: 'reader-bar' }),
      '#cards-stages': stagesHost,
      '#cards-list': listHost,
      '#cards-summary': summaryHost,
      '#cards-search': searchInput,
      '#cards-sort': sortSelect,
    };

    const doc = {
      activeElement: null,
      body: makeEl('body'),
      querySelector: (sel) => byId[sel] || null,
      querySelectorAll: () => [],
      getElementById: (id) => byId[`#${id}`] || null,
      createElement: (tag) => makeEl(tag),
    };

    globalThis.document = doc;
    globalThis.window = new EventTarget();
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify({
        words: [{ id: 1, term: 'hola', gloss: 'hello', stage: 'learning', reps: 1, lapses: 0 }],
        stages: { new: 2, learning: 1, young: 0, mature: 0 },
        total: 3,
        matched: 1,
        limit: 50,
        offset: 0,
      }),
    });

    try {
      const { resetCardsState, viewCards } = await import('../../packages/ui/static/js/views/cards.js');
      resetCardsState();
      await viewCards();
      await new Promise((r) => setTimeout(r, 20));

      const learningChip = stagesHost.children.find((c) => c.dataset.stage === 'learning');
      assert.ok(learningChip, 'expected learning stage chip');
      learningChip.focus();
      assert.equal(doc.activeElement, learningChip);

      await learningChip.trigger('click');
      await new Promise((r) => setTimeout(r, 20));

      const newLearningChip = stagesHost.children.find((c) => c.dataset.stage === 'learning');
      assert.ok(newLearningChip);
      assert.equal(doc.activeElement, newLearningChip, 'focus must stay on matching [data-stage] chip after re-render');
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });

  it('preserves focus during single-card requeue and does not yank focus on async refreshDuePill in review.js', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const view = makeEl('main', { id: 'view' });
    const readerBar = makeEl('div', { id: 'reader-bar' });
    const stage = makeEl('div', { id: 'review-stage' });
    const undoBtn = makeEl('button', { id: 'review-undo' });
    const autoAudio = makeEl('input', { id: 'review-auto-audio' });
    const cardHear = makeEl('button', { id: 'card-hear' });
    const cardFace = makeEl('div', { id: 'card-face' });
    const cardAnswer = makeEl('div', { id: 'card-answer' });
    const cardGrades = makeEl('div', { id: 'card-grades' });
    const gradeAgain = makeEl('button', { id: 'grade-again', dataset: { rating: 'again' } });
    const gradeGood = makeEl('button', { id: 'grade-good', dataset: { rating: 'good' } });
    cardGrades.appendChild(gradeAgain);
    cardGrades.appendChild(gradeGood);
    const reviewContinue = makeEl('button', { id: 'review-continue' });
    const reviewPractice = makeEl('button', { id: 'review-practice-missed' });
    stage.appendChild(reviewContinue);
    stage.appendChild(reviewPractice);
    const outsideNav = makeEl('a', { id: 'nav-library' });
    const livePolite = makeEl('div', { id: 'live-polite' });
    const body = makeEl('body');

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
      '#review-continue': reviewContinue,
      '#review-practice-missed': reviewPractice,
      '#live-polite': livePolite,
    };

    stage.querySelector = (sel) => map[sel] || null;
    stage.querySelectorAll = () => [];
    cardGrades.querySelectorAll = (sel) => (sel === '[data-rating]' ? [gradeAgain, gradeGood] : []);

    const doc = {
      activeElement: body,
      body,
      documentElement: { dataset: {}, lang: 'en' },
      querySelector: (sel) => map[sel] || null,
      querySelectorAll: (sel) => (sel === '[data-rating]' ? [gradeAgain, gradeGood] : []),
      getElementById: (id) => map[`#${id}`] || null,
      createElement: (tag) => makeEl(tag),
    };

    let releaseStatus = null;
    globalThis.document = doc;
    globalThis.window = { innerWidth: 1024, addEventListener() {}, removeEventListener() {} };
    globalThis.fetch = async (url, opts = {}) => {
      const jsonResp = (obj) => ({
        ok: true,
        status: 200,
        headers: { get: () => 'application/json' },
        text: async () => JSON.stringify(obj),
      });
      if (String(url) === '/api/review') {
        return jsonResp({
          cards: [{
            card_id: 42,
            term: 'gato',
            gloss: 'cat',
            pos: 'noun',
            mode: 'recognise',
            preview: { again: '1m', hard: '6m', good: '10m', easy: '4d' },
          }],
        });
      }
      if (String(url).includes('/api/review/42') && opts.method === 'POST') {
        const parsed = JSON.parse(opts.body);
        return jsonResp({ ok: true, rating: parsed.rating, requeue: parsed.rating === 'again' });
      }
      if (String(url).includes('/api/status')) {
        if (releaseStatus === 'HOLD') {
          await new Promise((resolve) => { releaseStatus = resolve; });
        }
        return jsonResp({ due: 3, new_ready: 0 });
      }
      return jsonResp({});
    };

    try {
      const { gradeCard, revealCard, viewReview } = await import('../../packages/ui/static/js/views/review.js');
      await viewReview();
      revealCard();

      // 1. Single-card requeue: focus on gradeAgain moves to #card-grades (tabindex="-1") instead of document.body
      gradeAgain.focus();
      assert.equal(doc.activeElement, gradeAgain);
      await gradeCard('again');
      assert.equal(cardGrades.getAttribute('tabindex'), '-1');
      assert.equal(doc.activeElement, cardGrades, 'focus must remain on #card-grades during 750ms requeue pause');

      // Wait for requeue timer to finish and re-render the card
      await new Promise((r) => setTimeout(r, 800));
      revealCard();

      // 2. Finishing session renders summary; async refreshDuePill must NOT yank focus from outsideNav back to #review-continue
      releaseStatus = 'HOLD';
      const prevContinueFocus = reviewContinue.focusedCount;
      await gradeCard('good');
      outsideNav.focus();
      assert.equal(doc.activeElement, outsideNav);
      const continueAfterInitial = reviewContinue.focusedCount;

      releaseStatus();
      await new Promise((r) => setTimeout(r, 20));
      assert.equal(doc.activeElement, outsideNav, 'async refreshDuePill must not steal focus back to #review-continue');
      assert.equal(reviewContinue.focusedCount, continueAfterInitial);
      assert.ok(continueAfterInitial >= prevContinueFocus);
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });

  it('evaluates isFocusLost accurately and preserves tab-away focus during Clipper pair switches', async () => {
    const body = makeEl('body');
    const html = makeEl('html');
    const doc = { activeElement: null, body, documentElement: html };
    assert.equal(isFocusLost(doc), true, 'null activeElement is lost');
    doc.activeElement = body;
    assert.equal(isFocusLost(doc), true, 'document.body is lost');
    doc.activeElement = html;
    assert.equal(isFocusLost(doc), true, 'documentElement is lost');

    const detached = makeEl('button', { doc });
    detached.isConnected = false;
    doc.activeElement = detached;
    assert.equal(isFocusLost(doc), true, 'disconnected node is lost');

    const hiddenParent = makeEl('div', { hidden: true, doc });
    const hiddenChild = makeEl('button', { doc });
    hiddenParent.appendChild(hiddenChild);
    doc.activeElement = hiddenChild;
    assert.equal(isFocusLost(doc), true, 'node inside hidden ancestor is lost');

    const clipTitle = makeEl('input', { id: 'clip-title', doc });
    const baseSelect = makeEl('select', { id: 'clip-pair-base', value: 'en', dataset: { current: 'en' }, doc });
    const targetSelect = makeEl('select', { id: 'clip-pair-target', value: 'es', dataset: { current: 'es' }, doc });
    const swapBtn = makeEl('button', { id: 'clip-pair-swap', doc });
    const pairRow = makeEl('div', { id: 'clip-pair-row', doc });
    const mismatchBox = makeEl('div', { id: 'clip-lang-mismatch', doc });
    const submitError = makeEl('p', { id: 'submit-error', hidden: true, doc });
    const otherControl = makeEl('button', { id: 'btn-options', doc });
    doc.activeElement = otherControl;
    assert.equal(isFocusLost(doc), false, 'visible connected control is not lost');

    const byId = new Map([
      ['#clip-title', clipTitle],
      ['#clip-pair-base', baseSelect],
      ['#clip-pair-target', targetSelect],
      ['#clip-pair-swap', swapBtn],
      ['#clip-pair-row', pairRow],
      ['#clip-lang-mismatch', mismatchBox],
      ['#submit-error', submitError],
      ['#btn-options', otherControl],
    ]);
    doc.querySelector = (sel) => byId.get(sel) || null;
    doc.querySelectorAll = () => [];

    let releasePair = null;
    let shouldFail = false;
    const store = createPopupStore();
    store.setConnection({
      baseUrl: 'http://127.0.0.1:8787',
      status: {
        active_pair: 'en-es',
        language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
        profiles: [{ code: 'en', name: 'English' }, { code: 'es', name: 'Spanish' }, { code: 'fr', name: 'French' }],
        weave_ready: true,
      },
      api: async (endpoint) => {
        if (endpoint === '/api/import/pair') {
          if (releasePair === 'HOLD') {
            await new Promise((resolve) => { releasePair = resolve; });
          }
          if (shouldFail) throw new Error('pair switch failed');
          return {
            active_pair: 'en-fr',
            language: { base: { code: 'en', name: 'English' }, target: { code: 'fr', name: 'French' } },
            options: { default_level: 'B1', levels: [{ code: 'B1', name: 'B1', suggested_ratio: 0.35 }], amounts: [], weaves: [] },
          };
        }
        return {};
      },
    });
    store.setMode('edit');

    const moveFocusIfLost = (sourceEl, fallbacks) => {
      if (!isFocusWithin(doc, sourceEl) && !isFocusLost(doc)) return false;
      for (const fn of fallbacks) {
        const el = typeof fn === 'function' ? fn() : fn;
        if (el && !el.hidden && !el.disabled && el.isConnected !== false && !el.closest?.('[hidden]') && typeof el.focus === 'function') {
          el.focus();
          return true;
        }
      }
      return false;
    };

    const pairCtrl = createPopupPairController({ store, doc, moveFocusIfLost });

    // 1. User triggers pair switch from targetSelect, then tabs to otherControl while in flight -> focus stays on otherControl
    targetSelect.focus();
    releasePair = 'HOLD';
    const switchPromise = pairCtrl.handlePairChange('en-fr', { source: 'target' });
    await Promise.resolve();
    otherControl.focus();
    releasePair();
    await switchPromise;
    assert.equal(doc.activeElement, otherControl, 'tab-away focus must be preserved when pair switch succeeds');

    // 2. Same on pair switch error -> focus stays on otherControl
    shouldFail = true;
    targetSelect.focus();
    releasePair = 'HOLD';
    const failPromise = pairCtrl.handlePairChange('en-es', { source: 'target' });
    await Promise.resolve();
    otherControl.focus();
    releasePair();
    await failPromise;
    assert.equal(doc.activeElement, otherControl, 'tab-away focus must be preserved when pair switch fails');

    // 3. Mismatch switch in edit mode: staying on mismatch button moves focus to #clip-title when mismatch box hides
    shouldFail = false;
    const mismatchBtn = makeEl('button', { dataset: { switchPair: 'en-fr' }, doc });
    mismatchBox.appendChild(mismatchBtn);
    mismatchBox.hidden = false;
    mismatchBtn.focus();
    await pairCtrl.handlePairChange('en-fr', { source: 'mismatch' });
    assert.equal(mismatchBox.hidden, true);
    assert.equal(doc.activeElement, clipTitle, 'staying on hidden mismatch button should recover focus to #clip-title');
  });
});

import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  applyCurrentSection,
  computeScrollPosition,
  createScrollController,
  findCurrentSectionIndex,
  invalidateSectionOffsets,
  markCurrentSection,
  refreshSectionOffsets,
  restoreScroll,
  wireToc,
} from '../../packages/ui/static/js/views/reader/scroll-toc.js';
import {
  createFileImportController,
  doOfflineDiglotImport,
} from '../../packages/ui/static/js/modals/import-file.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';

function makeEl(id, extra = {}) {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    id,
    hidden: false,
    disabled: false,
    value: '',
    textContent: '',
    innerHTML: '',
    dataset: {},
    style: {},
    children: [],
    focused: false,
    scrolled: false,
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle(c, force) {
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
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    clearListeners() { listeners.clear(); },
    dispatch(type, event = {}) {
      const fns = listeners.get(type) || [];
      for (const fn of fns) fn(event);
    },
    focus() { this.focused = true; },
    scrollIntoView() { this.scrolled = true; },
    appendChild(child) { this.children.push(child); return child; },
    append(...items) { this.children.push(...items); },
    remove() {},
    contains(other) { return other === this || this.children.includes(other); },
    closest() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    ...extra,
  };
}

describe('scroll-toc.js interactive TOC and scroll controller flows', () => {
  it('wires TOC links, updates active section on scroll/resize, restores scroll, and throttles autosave', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevRaf = globalThis.requestAnimationFrame;
    const prevCancelRaf = globalThis.cancelAnimationFrame;
    const prevResizeObserver = globalThis.ResizeObserver;

    const link0 = makeEl('toc-0', { dataset: { goto: '0' } });
    const link1 = makeEl('toc-1', { dataset: { goto: '1' } });
    let sec0Top = 100;
    let sec1Top = 500;
    const sec0 = makeEl('sec-0', {
      isConnected: true,
      getBoundingClientRect: () => ({ top: sec0Top }),
      focus(opts) {
        if (opts && opts.preventScroll) throw new Error('preventScroll unsupported');
        this.focused = true;
      },
    });
    const sec1 = makeEl('sec-1', {
      isConnected: true,
      getBoundingClientRect: () => ({ top: sec1Top }),
    });
    const prose = makeEl('prose', {
      offsetHeight: 2000,
      offsetTop: 100,
      getBoundingClientRect: () => ({ top: -400 }),
    });
    const progressFill = makeEl('reader-progress-fill');
    const progressBar = makeEl('reader-progress');
    const toastHost = makeEl('toast-host');

    const winListeners = new Map();
    const scrollCalls = [];
    let resizeObserved = false;
    let resizeDisconnected = false;

    globalThis.ResizeObserver = class {
      constructor(cb) { this.cb = cb; }
      observe() { resizeObserved = true; }
      disconnect() { resizeDisconnected = true; }
    };
    globalThis.window = {
      scrollY: 0,
      innerHeight: 800,
      matchMedia: () => ({ matches: false }),
      scrollTo: (opts) => scrollCalls.push(opts),
      addEventListener(type, fn) {
        if (!winListeners.has(type)) winListeners.set(type, []);
        winListeners.get(type).push(fn);
      },
      removeEventListener(type, fn) {
        const list = winListeners.get(type);
        if (list) winListeners.set(type, list.filter((f) => f !== fn));
      },
    };
    globalThis.document = {
      querySelector(sel) {
        if (sel === '#prose') return prose;
        if (sel === '#reader-progress-fill') return progressFill;
        if (sel === '.reader-progress') return progressBar;
        if (sel === '#toast-host') return toastHost;
        return null;
      },
      querySelectorAll(sel) {
        if (sel === '#toc .toc-link') return [link0, link1];
        return [];
      },
      getElementById(id) {
        if (id === 'sec-0') return sec0;
        if (id === 'sec-1') return sec1;
        return null;
      },
      createElement: (tag) => makeEl(tag),
    };

    const rafQueue = [];
    let nextRafId = 1;
    const cancelledRafs = [];
    globalThis.requestAnimationFrame = (cb) => {
      const id = nextRafId++;
      rafQueue.push({ id, cb });
      return id;
    };
    globalThis.cancelAnimationFrame = (id) => cancelledRafs.push(id);

    try {
      const readerState = {
        startedAt: Date.now() - 10_000,
        scrollRestored: false,
      };
      const article = {
        blocks: [
          { kind: 'h', level: 2, spans: [{ text: 'Intro' }] },
          { kind: 'h', level: 2, spans: [{ text: 'Body' }] },
        ],
      };

      wireToc(article, readerState);
      assert.equal(resizeObserved, true);
      assert.equal(link0.classList.contains('current'), true);
      assert.equal(link0.getAttribute('aria-current'), 'location');

      // Click TOC link 0 triggers focus fallback & scrollIntoView
      link0.dispatch('click', { preventDefault() {} });
      assert.equal(sec0.scrolled, true);
      assert.equal(sec0.focused, true);
      assert.equal(sec0.getAttribute('tabindex'), '-1');

      // Scroll past section 1 and verify active section updates
      globalThis.window.scrollY = 450;
      markCurrentSection(readerState);
      assert.equal(link1.classList.contains('current'), true);
      assert.equal(link0.classList.contains('current'), false);

      // Resize invalidates section offsets; disconnected node gets Infinity
      sec1.isConnected = false;
      for (const fn of winListeners.get('resize') || []) fn();
      assert.equal(readerState.sectionsDirty, true);
      refreshSectionOffsets(readerState, 0);
      assert.equal(readerState.sectionEntries[1].top, Infinity);

      // findCurrentSectionIndex & applyCurrentSection no-op when unchanged
      assert.equal(findCurrentSectionIndex(readerState.sectionEntries, 150), 0);
      applyCurrentSection(readerState, 0);
      invalidateSectionOffsets(readerState);

      // computeScrollPosition on short prose (scrollableSpan <= 0) and null prose
      assert.ok(computeScrollPosition({ rect: { top: 0 }, height: 200, viewportHeight: 800 }) >= 0);
      assert.equal(computeScrollPosition({ rect: { top: 0 }, height: 0, viewportHeight: 800 }), 0);

      // restoreScroll < 0.02 sets scrollRestored synchronously; >= 0.08 scrolls via rAF
      restoreScroll(readerState, 0.01);
      assert.equal(readerState.scrollRestored, true);
      restoreScroll(readerState, 0.5);
      while (rafQueue.length) rafQueue.shift().cb();
      assert.equal(scrollCalls.length, 1);
      assert.equal(readerState.lastPosition, 0.45);

      // createScrollController with rAF, cancelScrollFrame, autosave, and setTimeout fallback
      const autoSaved = [];
      const ctrl = createScrollController({
        getReaderState: () => readerState,
        slug: 'demo-slug',
        onAutoSave: (slug, flag) => autoSaved.push({ slug, flag }),
      });
      ctrl.onScroll();
      ctrl.onScroll(); // coalesced while rAF pending
      assert.equal(rafQueue.length, 1);
      ctrl.cancelScrollFrame();
      assert.equal(cancelledRafs.length, 1);

      ctrl.onScroll();
      while (rafQueue.length) rafQueue.shift().cb();
      assert.equal(autoSaved.length, 1);
      assert.equal(autoSaved[0].slug, 'demo-slug');

      // setTimeout fallback when requestAnimationFrame is unavailable
      globalThis.requestAnimationFrame = undefined;
      ctrl.onScroll();
      ctrl.cancelScrollFrame();

      ctrl.cleanupToc();
      assert.equal(resizeDisconnected, true);
      assert.equal(readerState.tocCleanup, null);
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.requestAnimationFrame = prevRaf;
      globalThis.cancelAnimationFrame = prevCancelRaf;
      globalThis.ResizeObserver = prevResizeObserver;
    }
  });
});

describe('import-file.js drag/drop, multi-chapter, error, and diglot offline import flows', () => {
  it('handles drag/drop, keyboard dropzone activation, multi-chapter selection, aborting stale reads, and offline diglot import', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;

    const dropzone = makeEl('import-dropzone');
    let fileInputClicked = 0;
    const fileInput = makeEl('import-file-input', {
      files: [],
      click() { fileInputClicked += 1; },
    });
    const fileStatus = makeEl('import-file-status');
    const chapterField = makeEl('import-chapter-field', { hidden: true });
    const chapterSelect = makeEl('import-chapter');
    const chapterPreview = makeEl('import-chapter-preview', { hidden: true });
    const diglotCallout = makeEl('import-diglot-callout', { hidden: true });
    const form = makeEl('import-form');
    const titleInput = makeEl('import-title');
    const fileError = makeEl('import-file-error', { hidden: true });
    const modal = makeEl('modal', { hidden: false });
    const toastHost = makeEl('toast-host');
    const srLive = makeEl('sr-live');

    const switchBtn = makeEl('import-diglot-switch', { textContent: 'Import & switch' });
    const directBtn = makeEl('import-diglot-direct', { textContent: 'Import only' });
    const dupLink = makeEl('dup-link');
    diglotCallout.querySelector = (sel) => {
      if (sel === '#import-diglot-switch') return switchBtn;
      if (sel === '#import-diglot-direct') return directBtn;
      if (sel === '.panel.duplicate a') return dupLink;
      return null;
    };

    const byId = new Map([
      ['#import-dropzone', dropzone],
      ['#import-file-input', fileInput],
      ['#import-file-status', fileStatus],
      ['#import-chapter-field', chapterField],
      ['#import-chapter', chapterSelect],
      ['#import-chapter-preview', chapterPreview],
      ['#import-diglot-callout', diglotCallout],
      ['#import-form', form],
      ['#import-title', titleInput],
      ['#import-file-error', fileError],
      ['#modal', modal],
      ['#toast-host', toastHost],
      ['#sr-live', srLive],
    ]);

    globalThis.document = {
      activeElement: null,
      body: makeEl('body'),
      documentElement: { dataset: {} },
      querySelector: (sel) => byId.get(sel) || null,
      querySelectorAll: () => [],
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: (tag) => makeEl(tag),
    };
    globalThis.window = {
      dispatchEvent() {},
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.location = { hash: '#/library' };

    let extractMode = 'multi';
    let shareImportFail = false;
    const jsonResp = (obj, status = 200) => ({
      ok: status >= 200 && status < 300,
      status,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify(obj),
      json: async () => obj,
    });
    globalThis.fetch = async (url) => {
      if (String(url) === '/api/import/extract') {
        if (extractMode === 'error') {
          return jsonResp({ detail: 'Unsupported archive' }, 400);
        }
        return jsonResp({
          title: 'Book Title',
          kind: 'md',
          is_diglot: true,
          chapters: [
            { title: 'Short Ch 1', words: 40, text: 'diglot/1 short chapter text' },
            { title: 'Full Ch 2', words: 320, text: 'Long enough chapter prose '.repeat(50), preview: 'Long enough...' },
          ],
        });
      }
      if (String(url) === '/api/transfer/inspect') {
        return jsonResp({
          ok: true,
          language_pair: 'en-ja',
          intact: false,
          duplicate: { slug: 'existing', title: 'Existing Book' },
        });
      }
      if (String(url) === '/api/share/import') {
        if (shareImportFail) {
          return jsonResp({ detail: 'Import failed' }, 500);
        }
        return jsonResp({ title: 'Imported Book', slug: 'imported-book' });
      }
      return jsonResp({ active: 'en-ja' });
    };

    try {
      hydrateLanguage({
        active: 'en-es',
        pairs: [
          { id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
          { id: 'en-ja', base: { code: 'en', name: 'English' }, target: { code: 'ja', name: 'Japanese' } },
        ],
      });

      const modes = [];
      let resets = 0;
      const ctrl = createFileImportController({
        applyImportMode: (m) => modes.push(m),
        resetSubmitButton: () => { resets += 1; },
        findPairById: (id) => (id === 'en-ja'
          ? { id: 'en-ja', base: { code: 'en', name: 'English' }, target: { code: 'ja', name: 'Japanese' } }
          : null),
      });

      // Keyboard Enter/Space on dropzone triggers fileInput.click()
      dropzone.dispatch('keydown', { key: 'Enter', preventDefault() {} });
      dropzone.dispatch('keydown', { key: ' ', preventDefault() {} });
      assert.equal(fileInputClicked, 2);

      // Dragover, dragleave, and drop
      dropzone.dispatch('dragover', { preventDefault() {} });
      assert.equal(dropzone.classList.contains('is-dragover'), true);
      dropzone.dispatch('dragleave', { relatedTarget: null });
      assert.equal(dropzone.classList.contains('is-dragover'), false);

      const mockFile = {
        name: 'lesson.md',
        arrayBuffer: async () => new TextEncoder().encode('diglot/1 sample').buffer,
      };
      dropzone.dispatch('drop', {
        preventDefault() {},
        stopPropagation() {},
        dataTransfer: { files: [mockFile] },
      });
      await new Promise((r) => setTimeout(r, 25));

      assert.equal(modes.at(-1), 'file');
      assert.equal(chapterField.hidden, false);
      assert.equal(ctrl.isChapterTooShort(), true);
      assert.equal(diglotCallout.hidden, false);
      assert.match(chapterSelect.innerHTML, /too short/);

      // Switch chapter to chapter 1 (valid length)
      chapterSelect.value = '1';
      chapterSelect.dispatch('change');
      assert.equal(ctrl.isChapterTooShort(), false);
      assert.match(titleInput.value, /Full Ch 2/);
      assert.ok(resets >= 2);

      // refreshPairState repaints callout silently
      ctrl.refreshPairState();

      // Test offline diglot import error then success with pair switch
      shareImportFail = true;
      await doOfflineDiglotImport(switchBtn, 'diglot/1 sample', { switchPair: true, lessonPairId: 'en-ja' });
      assert.equal(switchBtn.disabled, false);

      shareImportFail = false;
      await doOfflineDiglotImport(switchBtn, 'diglot/1 sample', { switchPair: true, lessonPairId: 'en-ja' });
      assert.equal(globalThis.location.hash, '#/read/imported-book');

      // Test extraction error path
      extractMode = 'error';
      fileInput.files = [mockFile];
      fileInput.dispatch('change');
      await new Promise((r) => setTimeout(r, 25));
      assert.match(fileStatus.innerHTML, /Unsupported archive/);
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
    }
  });
});

describe('views/cards.js interactive edit, delete, filter, and pagination flows', () => {
  it('handles search, stage filter, pagination, inline edit (cancel & save), and delete flows', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;
    const prevCss = globalThis.CSS;
    const prevFormData = globalThis.FormData;

    const { viewCards } = await import('../../packages/ui/static/js/views/cards.js');
    const { runRouteCleanups } = await import('../../packages/ui/static/js/lib/state.js');

    const view = makeEl('view');
    const cardsList = makeEl('cards-list');
    const cardsStages = makeEl('cards-stages');
    const cardsSummary = makeEl('cards-summary');
    const cardsSearch = makeEl('cards-search');
    const cardsSort = makeEl('cards-sort');
    const savedBadge = makeEl('sub-tab-saved-count');
    const toastHost = makeEl('toast-host');
    const srLive = makeEl('sr-live');
    const stageBtnLearning = makeEl('stage-learning', { dataset: { stage: 'learning' } });
    const stageBtnAll = makeEl('stage-all', { dataset: { stage: 'all' } });
    const editBtn = makeEl('edit-btn-1', { dataset: { editCard: '1' } });
    const dropBtn = makeEl('drop-btn-1', { dataset: { dropCard: '1' }, textContent: 'Remove' });
    const editSaveBtn = makeEl('edit-save-1');
    const editCancelBtn = makeEl('edit-cancel-1');
    const editForm = makeEl('edit-form-1', { dataset: { editForm: '1' } });
    editForm.querySelector = (sel) => {
      if (sel === '[data-edit-save]') return editSaveBtn;
      if (sel === '[data-edit-cancel]') return editCancelBtn;
      return null;
    };
    const nextBtn = makeEl('cards-next', { disabled: false });
    const prevBtn = makeEl('cards-prev', { disabled: false });
    const hearBtn = makeEl('hear-1', { dataset: { hear: 'ventana' } });

    const byId = new Map([
      ['#view', view],
      ['#reader-bar', makeEl('reader-bar')],
      ['#reader-controls', makeEl('reader-controls')],
      ['#cards-sort', cardsSort],
      ['#cards-stages', cardsStages],
      ['#cards-list', cardsList],
      ['#cards-summary', cardsSummary],
      ['#cards-search', cardsSearch],
      ['#sub-tab-saved-count', savedBadge],
      ['#toast-host', toastHost],
      ['#sr-live', srLive],
      ['#cards-next', nextBtn],
      ['#cards-prev', prevBtn],
    ]);

    view.querySelector = (sel) => byId.get(sel) || null;
    view.querySelectorAll = (sel) => {
      if (sel === '[data-stage]') return [stageBtnAll, stageBtnLearning];
      return [];
    };
    cardsStages.querySelectorAll = (sel) => {
      if (sel === '[data-stage]') return [stageBtnAll, stageBtnLearning];
      return [];
    };
    const resetCardsListChildren = () => {
      for (const el of [editBtn, dropBtn, editForm, editSaveBtn, editCancelBtn, nextBtn, prevBtn, hearBtn]) {
        el.clearListeners();
      }
    };
    Object.defineProperty(cardsList, 'innerHTML', {
      get() { return this._html || ''; },
      set(v) { this._html = String(v); resetCardsListChildren(); },
    });
    cardsList.querySelector = (sel) => {
      if (sel === '#cards-next') return nextBtn;
      if (sel === '#cards-prev') return prevBtn;
      if (sel.startsWith('[data-edit-card=')) return editBtn;
      if (sel.startsWith('#edit-gloss-')) return makeEl('edit-gloss-1');
      return null;
    };
    cardsList.querySelectorAll = (sel) => {
      if (sel === '[data-edit-card]') return [editBtn];
      if (sel === '[data-edit-form]') return [editForm];
      if (sel === '[data-drop-card]') return [dropBtn];
      if (sel === '[data-hear]') return [hearBtn];
      return [];
    };

    globalThis.CSS = { escape: (s) => String(s) };
    globalThis.FormData = class {
      get(k) {
        const vals = { gloss: 'window (edited)', pos: 'noun', context: 'la ventana', note: 'note' };
        return vals[k] || '';
      }
      has(k) { return k === 'ipa'; }
    };
    globalThis.document = {
      activeElement: null,
      body: makeEl('body'),
      documentElement: { dataset: {} },
      querySelector: (sel) => byId.get(sel) || null,
      querySelectorAll: (sel) => (sel === '[data-stage]' ? [stageBtnAll, stageBtnLearning] : []),
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: (tag) => makeEl(tag),
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = {
      dispatchEvent() {},
      addEventListener() {},
      removeEventListener() {},
      matchMedia: () => ({ matches: false }),
    };
    globalThis.location = { hash: '#/cards' };

    const apiCalls = [];
    let returnEmpty = false;
    const jsonResp = (obj, status = 200) => ({
      ok: status >= 200 && status < 300,
      status,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify(obj),
    });
    globalThis.fetch = async (url, opts) => {
      apiCalls.push({ url: String(url), method: opts?.method || 'GET' });
      if (String(url).startsWith('/api/words')) {
        if (returnEmpty) {
          return jsonResp({ words: [], total: 0, matched: 0, limit: 100, offset: 0, stages: {} });
        }
        return jsonResp({
          words: [{ id: 1, term: 'ventana', gloss: 'window', stage: 'learning', pos: 'noun', context: 'La ventana.' }],
          total: 150,
          matched: 150,
          limit: 100,
          offset: 0,
          stages: { learning: 150 },
        });
      }
      if (String(url) === '/api/word/1' && opts?.method === 'PATCH') {
        return jsonResp({ word: { id: 1, term: 'ventana', gloss: 'window (edited)', stage: 'learning' } });
      }
      if (String(url) === '/api/word/1' && opts?.method === 'DELETE') {
        return jsonResp({ ok: true });
      }
      return jsonResp({ due: 0, new_ready: 0, words: 1 });
    };

    try {
      hydrateLanguage({
        active: 'en-es',
        pairs: [{ id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } }],
      });

      await viewCards('');
      assert.match(cardsList.innerHTML, /ventana/);
      assert.match(cardsSummary.innerHTML, /150/);

      // Edit button -> Escape cancel -> re-open -> submit PATCH
      editBtn.dispatch('click');
      editForm.dispatch('keydown', { key: 'Escape', preventDefault() {}, stopPropagation() {} });
      editBtn.dispatch('click');
      await editForm.dispatch('submit', { preventDefault() {} });
      await new Promise((r) => setTimeout(r, 15));
      assert.ok(apiCalls.some((c) => c.url === '/api/word/1' && c.method === 'PATCH'));

      // Confirm-action delete: first click arms, second click deletes
      dropBtn.dispatch('click');
      dropBtn.dispatch('click');
      await new Promise((r) => setTimeout(r, 15));
      assert.ok(apiCalls.some((c) => c.url === '/api/word/1' && c.method === 'DELETE'));

      // Sort change + Stage filter & empty state message
      cardsSort.value = 'term';
      cardsSort.dispatch('change', { target: cardsSort });
      await new Promise((r) => setTimeout(r, 15));
      returnEmpty = true;
      stageBtnLearning.dispatch('click');
      await new Promise((r) => setTimeout(r, 15));
      assert.match(cardsList.innerHTML, /No saved words in this stage/);

      runRouteCleanups();
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
      globalThis.CSS = prevCss;
      globalThis.FormData = prevFormData;
    }
  });
});

describe('views/review.js interactive produce, hint, diacritic, and summary flows', () => {
  it('runs produce mode diacritics, tutor cloze upgrade, reveal, rating, and summary practice-missed', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;

    const { viewReview } = await import('../../packages/ui/static/js/views/review.js');
    const { runRouteCleanups } = await import('../../packages/ui/static/js/lib/state.js');

    const view = makeEl('view');
    const stage = makeEl('review-stage');
    const undoBtn = makeEl('review-undo');
    const autoAudio = makeEl('review-auto-audio', { checked: false });
    const modeRecognize = makeEl('mode-rec', { dataset: { mode: 'recognize' } });
    const modeProduce = makeEl('mode-prod', { dataset: { mode: 'produce' } });
    const cardHear = makeEl('card-hear');
    const contextHear = makeEl('card-context-hear');
    const hintBtn = makeEl('card-aid-hint-btn');
    const hintBox = makeEl('card-aid-hint', { hidden: true });
    const revealBtn = makeEl('review-reveal');
    const cardFace = makeEl('card-face');
    const clozeInput = makeEl('cloze-answer', {
      value: '',
      selectionStart: 0,
      selectionEnd: 0,
      blur() {},
      setSelectionRange(s, e) { this.selectionStart = s; this.selectionEnd = e; },
    });
    const clozeCheck = makeEl('cloze-check');
    const producePrompt = makeEl('produce-prompt');
    const diacriticBtn = makeEl('diac-1', { dataset: { char: 'á' } });
    const rateAgain = makeEl('rate-1', { dataset: { rating: '1' } });
    const rateGood = makeEl('rate-3', { dataset: { rating: '3' } });
    const practiceMissed = makeEl('review-practice-missed');
    const continueBtn = makeEl('review-continue');
    const toastHost = makeEl('toast-host');
    const srLive = makeEl('sr-live');

    const cardGrades = makeEl('card-grades');
    cardGrades.querySelectorAll = (sel) => (sel === '[data-rating]' ? [rateAgain, rateGood] : []);
    const byId = new Map([
      ['#view', view],
      ['#reader-bar', makeEl('reader-bar')],
      ['#reader-controls', makeEl('reader-controls')],
      ['#review-stage', stage],
      ['#card-answer', makeEl('card-answer')],
      ['#card-grades', cardGrades],
      ['#review-undo', undoBtn],
      ['#review-auto-audio', autoAudio],
      ['#card-hear', cardHear],
      ['#card-context-hear', contextHear],
      ['#card-aid-hint-btn', hintBtn],
      ['#card-aid-hint', hintBox],
      ['#review-reveal', revealBtn],
      ['#card-face', cardFace],
      ['#cloze-answer', clozeInput],
      ['#cloze-check', clozeCheck],
      ['#produce-prompt', producePrompt],
      ['#review-practice-missed', practiceMissed],
      ['#review-continue', continueBtn],
      ['#toast-host', toastHost],
      ['#sr-live', srLive],
    ]);

    view.querySelector = (sel) => byId.get(sel) || null;
    view.querySelectorAll = (sel) => {
      if (sel === '[data-mode]') return [modeRecognize, modeProduce];
      if (sel === '[data-aid-mode]') return [];
      return [];
    };
    const resetStageChildren = () => {
      for (const el of [cardHear, contextHear, hintBtn, revealBtn, cardFace, clozeInput, clozeCheck, diacriticBtn, rateAgain, rateGood, practiceMissed, continueBtn]) {
        el.clearListeners();
      }
    };
    Object.defineProperty(stage, 'innerHTML', {
      get() { return this._html || ''; },
      set(v) { this._html = String(v); resetStageChildren(); },
    });
    stage.querySelector = (sel) => byId.get(sel) || null;
    stage.querySelectorAll = (sel) => {
      if (sel === '.diacritic-btn') return [diacriticBtn];
      if (sel === '[data-rating]') return [rateAgain, rateGood];
      if (sel === '[data-hear]') return [cardHear];
      return [];
    };

    globalThis.document = {
      activeElement: null,
      body: makeEl('body'),
      documentElement: { dataset: {} },
      querySelector: (sel) => byId.get(sel) || null,
      querySelectorAll: (sel) => {
        if (sel === '#card-grades button' || sel === '[data-rating]') return [rateAgain, rateGood];
        if (sel === '.diacritic-btn') return [diacriticBtn];
        if (sel === '[data-mode]') return [modeRecognize, modeProduce];
        return [];
      },
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: (tag) => makeEl(tag),
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = {
      dispatchEvent() {},
      addEventListener() {},
      removeEventListener() {},
      matchMedia: () => ({ matches: false }),
    };
    globalThis.location = { hash: '#/review' };

    const apiCalls = [];
    const jsonResp = (obj, status = 200) => ({
      ok: status >= 200 && status < 300,
      status,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify(obj),
    });
    globalThis.fetch = async (url, opts) => {
      apiCalls.push({ url: String(url), method: opts?.method || 'GET' });
      if (String(url) === '/api/review' || String(url).startsWith('/api/review/queue')) {
        return jsonResp({
          cards: [
            {
              id: 10,
              card_id: 10,
              term: 'árbol',
              gloss: 'tree',
              context: 'Un roble viejo crece aquí.',
              stage: 'learning',
              previews: { 1: '1m', 2: '10m', 3: '1d', 4: '4d' },
            },
          ],
          counts: { due: 1, new_ready: 0, total: 1 },
          status: { due: 1, new_ready: 0, llm: { ready: true } },
        });
      }
      if (String(url) === '/api/review/cloze') {
        return jsonResp({ sentence: 'Un _____ viejo crece aquí.', surface: 'roble', cached: false });
      }
      if (String(url) === '/api/review/10') {
        return jsonResp({ ok: true, review_id: 99, state: { due: 0, new_ready: 0 } });
      }
      if (String(url) === '/api/review/undo') {
        return jsonResp({ ok: true, state: { due: 1, new_ready: 0 } });
      }
      return jsonResp({ due: 0, new_ready: 0 });
    };

    try {
      hydrateLanguage({
        active: 'en-es',
        pairs: [{ id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } }],
      });

      await viewReview();
      // Toggle hint and auto-audio
      hintBtn.dispatch('click', { stopPropagation() {} });
      assert.equal(hintBox.hidden, false);
      autoAudio.checked = true;
      autoAudio.dispatch('change', { target: autoAudio });

      // Switch to produce mode -> triggers tutor cloze upgrade and keeps context audio hidden pre-reveal
      contextHear.hidden = true;
      modeProduce.dispatch('click');
      await new Promise((r) => setTimeout(r, 20));
      assert.ok(apiCalls.some((c) => c.url === '/api/review/cloze'));
      assert.match(stage.innerHTML, /id="card-context-hear"[^>]*hidden/);
      assert.equal(contextHear.hidden, true);

      // Insert diacritic at cursor, then submit inflected tutor surface form with Enter
      diacriticBtn.dispatch('click', { shiftKey: false });
      assert.equal(clozeInput.value, 'á');
      clozeInput.value = 'roble';
      clozeInput.dispatch('keydown', { key: 'Enter', preventDefault() {}, stopPropagation() {} });
      assert.match(byId.get('#card-answer').innerHTML, /Exact match/);
      assert.match(producePrompt.innerHTML, /Un <span class="blank is-filled">roble<\/span> viejo crece aquí\./);
      assert.equal(contextHear.hidden, false);

      // Rate Good -> transitions to summary screen
      await rateGood.dispatch('click');
      await new Promise((r) => setTimeout(r, 25));
      assert.ok(apiCalls.some((c) => c.url === '/api/review/10'));
      assert.match(stage.innerHTML, /Session complete|reviewed/i);

      // Undo last review -> restores card
      await undoBtn.dispatch('click');
      await new Promise((r) => setTimeout(r, 20));
      assert.ok(apiCalls.some((c) => c.url === '/api/review/undo'));

      runRouteCleanups();
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
    }
  });
});

describe('views/reader.js prose interactions and rail actions', () => {
  it('handles adaptive gloss peek, ruby peek, touch peek dismissal, shift quick-save, rail save, and mark-done', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;
    const prevRaf = globalThis.requestAnimationFrame;

    const { viewReader } = await import('../../packages/ui/static/js/views/reader.js');
    const { runRouteCleanups } = await import('../../packages/ui/static/js/lib/state.js');

    const body = makeEl('body');
    body.classList.add('gloss-adaptive', 'aid-furigana-adaptive');

    const view = makeEl('view');
    const prose = makeEl('prose', {
      offsetHeight: 1200,
      offsetTop: 0,
      getBoundingClientRect: () => ({ top: 0 }),
    });
    const btnDone = makeEl('btn-done');
    const railSaveBtn = makeEl('rail-save', {
      dataset: { saveTerm: 'ventana', saveGloss: 'window' },
      textContent: '+',
    });
    const toastHost = makeEl('toast-host');
    const srLive = makeEl('sr-live');

    const byId = new Map([
      ['#view', view],
      ['#reader-controls', makeEl('reader-controls')],
      ['#reader-progress-fill', makeEl('reader-progress-fill')],
      ['.reader-progress', makeEl('reader-progress')],
      ['#prose', prose],
      ['#btn-done', btnDone],
      ['#toast-host', toastHost],
      ['#sr-live', srLive],
    ]);

    view.querySelector = (sel) => byId.get(sel) || null;
    view.querySelectorAll = (sel) => {
      if (sel === '[data-look]') return [];
      return [];
    };

    const origQuerySelector = (sel) => {
      if (byId.has(sel)) return byId.get(sel);
      if (sel.startsWith('#') || sel.startsWith('.')) {
        const auto = makeEl(sel.slice(1));
        byId.set(sel, auto);
        return auto;
      }
      return null;
    };

    globalThis.requestAnimationFrame = (cb) => { cb(); return 1; };
    globalThis.document = {
      activeElement: null,
      body,
      documentElement: { dataset: {}, style: { setProperty() {} } },
      querySelector: origQuerySelector,
      querySelectorAll: (sel) => {
        if (sel === '.rail [data-save-term]') return [railSaveBtn];
        return [];
      },
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: (tag) => makeEl(tag),
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = {
      scrollY: 0,
      innerHeight: 800,
      getSelection: () => ({ toString: () => '' }),
      scrollTo() {},
      dispatchEvent() {},
      addEventListener() {},
      removeEventListener() {},
      matchMedia: () => ({ matches: false }),
    };
    globalThis.location = { hash: '#/read/demo-article' };

    const apiCalls = [];
    const jsonResp = (obj, status = 200) => ({
      ok: status >= 200 && status < 300,
      status,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify(obj),
    });
    globalThis.fetch = async (url, opts) => {
      apiCalls.push({ url: String(url), method: opts?.method || 'GET' });
      if (String(url) === '/api/article/demo-article') {
        return jsonResp({
          slug: 'demo-article',
          title: 'Demo Article',
          author: 'Author',
          level: 'B1',
          language_pair: 'en-es',
          stats: { words: 200, target_ratio: 0.3 },
          blocks: [{ kind: 'p', spans: [{ text: 'Hola mundo.', es: true }] }],
          focus_vocab: [{ es: 'ventana', en: 'window' }],
          progress: { position: 0 },
        });
      }
      if (String(url) === '/api/words/summary') {
        return jsonResp({ words: [] });
      }
      if (String(url) === '/api/word/save') {
        return jsonResp({ total: 1 });
      }
      return jsonResp({ ok: true, due: 0, new_ready: 0 });
    };

    try {
      hydrateLanguage({
        active: 'en-es',
        pairs: [{ id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } }],
      });

      await viewReader('demo-article');
      await new Promise((r) => setTimeout(r, 20));
      body.classList.add('gloss-adaptive', 'aid-furigana-adaptive');

      // Adaptive gloss click & keydown toggle aid-peek / gloss-peek
      const glossEl = makeEl('gloss-1');
      glossEl.classList.add('gloss', 'gloss-known');
      glossEl.setAttribute('aria-expanded', 'false');
      glossEl.closest = (sel) => (sel === '.gloss.gloss-known' ? glossEl : null);
      prose.dispatch('click', { target: glossEl, preventDefault() {} });
      assert.equal(glossEl.classList.contains('gloss-peek'), true);
      assert.equal(glossEl.getAttribute('aria-expanded'), 'true');
      prose.dispatch('keydown', { key: 'Enter', target: glossEl, preventDefault() {} });
      assert.equal(glossEl.classList.contains('gloss-peek'), false);

      // Adaptive base ruby click & keydown toggle
      const rubyEl = makeEl('ruby-1', { dataset: { aidKind: 'furigana' } });
      rubyEl.closest = (sel) => (sel === '.en ruby' ? rubyEl : null);
      prose.dispatch('click', { target: rubyEl, preventDefault() {} });
      assert.equal(rubyEl.classList.contains('aid-peek'), true);
      prose.dispatch('keydown', { key: ' ', target: rubyEl, preventDefault() {} });
      assert.equal(rubyEl.classList.contains('aid-peek'), false);

      // Touch tap on mature word with hidden adaptive ruby peeks instead of opening lookup
      const matureWord = makeEl('word-mature', { dataset: { word: '東京' } });
      matureWord.classList.add('w', 'stage-mature');
      matureWord.querySelector = (sel) => (sel === 'ruby' ? rubyEl : null);
      matureWord.closest = (sel) => (sel === '.w' ? matureWord : null);
      prose.querySelectorAll = (sel) => (sel === '.aid-peek, .gloss-peek' ? [glossEl] : []);
      prose.dispatch('touchstart');
      prose.dispatch('click', { target: matureWord, preventDefault() {} });
      assert.equal(matureWord.classList.contains('aid-peek'), true);

      // Rail save button & btn-done click
      railSaveBtn.dispatch('click', { stopPropagation() {} });
      btnDone.dispatch('click');
      await new Promise((r) => setTimeout(r, 40));
      assert.ok(apiCalls.some((c) => c.url === '/api/word/save' && c.method === 'POST'));
      assert.ok(apiCalls.some((c) => c.url === '/api/article/demo-article/progress' && c.method === 'POST'));

      runRouteCleanups();
      await new Promise((r) => setTimeout(r, 20));
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
      globalThis.requestAnimationFrame = prevRaf;
    }
  });
});

describe('lib/speech.js canonical presenter and init wiring', () => {
  it('formats speed aria label, re-exports canonical toggle labels, and wires presenter, voiceschanged, and unload', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;

    const {
      PLAYER_TOGGLE_ARIA_LABELS,
      formatPlaybackSpeedAriaLabel,
      initSpeech,
    } = await import('../../packages/ui/static/js/lib/speech.js');

    assert.equal(formatPlaybackSpeedAriaLabel('1.25x'), 'Playback speed 1.25x');
    assert.equal(PLAYER_TOGGLE_ARIA_LABELS.cancelLoading, 'Cancel loading read aloud');

    const sent1 = makeEl('sent1');
    sent1.scrollIntoView = () => { sent1._scrolled = true; };
    const winEvents = new Map();
    const synthEvents = new Map();

    globalThis.document = {
      querySelectorAll: (sel) => (sel === '#prose .sent' ? [sent1] : []),
    };
    globalThis.window = {
      speechSynthesis: {
        getVoices: () => [],
        addEventListener: (ev, fn) => synthEvents.set(ev, fn),
      },
      addEventListener: (ev, fn) => winEvents.set(ev, fn),
    };

    try {
      initSpeech();
      assert.equal(typeof synthEvents.get('voiceschanged'), 'function');
      assert.equal(typeof winEvents.get('beforeunload'), 'function');
      assert.equal(typeof winEvents.get('pagehide'), 'function');
      synthEvents.get('voiceschanged')();
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });
});

describe('views/library/focus.js and views/library/actions.js', () => {
  it('captures and restores library focus across search, card controls, filters, worth buttons, and empty states', async () => {
    const prevDoc = globalThis.document;
    const {
      captureLibraryFocus,
      findCardBySlug,
      focusEmptyHeadingOrView,
      restoreLibraryFocus,
    } = await import('../../packages/ui/static/js/views/library/focus.js');

    const view = makeEl('view');
    const search = makeEl('library-search');
    search.selectionStart = 2;
    search.selectionEnd = 5;
    search.setSelectionRange = (s, e) => { search._range = [s, e]; };

    const cardA = makeEl('card-a', { dataset: { slug: 'slug-a' } });
    const openA = makeEl('open-a');
    openA.classList.add('card-open');
    const removeA = makeEl('remove-a');
    removeA.setAttribute('data-remove-lesson', 'slug-a');
    openA.closest = (sel) => (sel === '.card[data-slug]' ? cardA : null);
    removeA.closest = (sel) => (sel === '.card[data-slug]' ? cardA : null);
    cardA.querySelector = (sel) => {
      if (sel === '.card-open') return openA;
      if (sel === '[data-remove-lesson]') return removeA;
      return null;
    };

    const filterBtn = makeEl('filter-btn', { dataset: { filter: 'recent' } });
    const worthBtn = makeEl('worth-btn', { dataset: { worth: 'casa' } });
    const emptyH2 = makeEl('empty-h2');

    const contained = new Set([search, cardA, openA, removeA, filterBtn, worthBtn, emptyH2]);
    view.contains = (el) => contained.has(el);
    view.querySelector = (sel) => {
      if (sel === '#library-search') return search;
      if (sel === '.empty h1, .empty h2') return emptyH2;
      return null;
    };
    view.querySelectorAll = (sel) => {
      if (sel === '.card[data-slug]') return [cardA];
      if (sel === '[data-filter]') return [filterBtn];
      if (sel === '[data-worth]') return [worthBtn];
      return [];
    };

    globalThis.document = {
      activeElement: search,
      getElementById: (id) => (id === 'library-search' ? search : null),
    };

    try {
      assert.equal(findCardBySlug(view, 'slug-a'), cardA);
      assert.equal(findCardBySlug(view, 'missing'), null);

      const savedSearch = captureLibraryFocus(view);
      assert.equal(savedSearch.id, 'library-search');
      assert.equal(savedSearch.selectionStart, 2);
      restoreLibraryFocus(view, savedSearch, null);
      assert.deepEqual(search._range, [2, 5]);

      globalThis.document.activeElement = openA;
      const savedCardOpen = captureLibraryFocus(view);
      assert.equal(savedCardOpen.cardSlug, 'slug-a');
      assert.equal(savedCardOpen.cardControl, '.card-open');
      restoreLibraryFocus(view, savedCardOpen, null);

      globalThis.document.activeElement = removeA;
      const savedCardRemove = captureLibraryFocus(view);
      assert.equal(savedCardRemove.cardControl, '[data-remove-lesson]');
      restoreLibraryFocus(view, savedCardRemove, null);

      globalThis.document.activeElement = filterBtn;
      const savedFilter = captureLibraryFocus(view);
      assert.equal(savedFilter.filterKey, 'recent');
      restoreLibraryFocus(view, savedFilter, null);

      globalThis.document.activeElement = worthBtn;
      const savedWorth = captureLibraryFocus(view);
      assert.equal(savedWorth.worthLemma, 'casa');
      restoreLibraryFocus(view, savedWorth, null);

      // focusTarget with matching slug, then missing slug fallback to search, then empty heading
      restoreLibraryFocus(view, null, { slugs: ['slug-a'] });
      restoreLibraryFocus(view, null, { slugs: ['missing'] });
      focusEmptyHeadingOrView(view);
      assert.equal(emptyH2.getAttribute('tabindex'), '-1');

      // Fallback when neither search nor empty heading exists
      view.querySelector = () => null;
      restoreLibraryFocus(view, { id: 'gone' }, null);
      focusEmptyHeadingOrView(view);
    } finally {
      globalThis.document = prevDoc;
    }
  });

  it('wires onboarding dismiss, remove-lesson confirm/error, worth-saving success/error, and dismiss fallback', async () => {
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;
    const prevWin = globalThis.window;

    const {
      focusDismissFallback,
      wireOnboardingButtons,
      wireRemoveLesson,
      wireWorthSavingButtons,
    } = await import('../../packages/ui/static/js/views/library/actions.js');

    const view = makeEl('view');
    const strip = makeEl('onboarding-strip');
    const dismissBtn = makeEl('onboarding-dismiss');
    const removeBtn = makeEl('remove-btn', { dataset: { removeLesson: 'lesson-1' } });
    removeBtn.setAttribute('aria-label', 'Remove lesson');
    const worthBtn = makeEl('worth-btn', {
      dataset: { worth: 'gato', term: 'gato', gloss: 'cat', slug: 'lesson-1', context: 'El gato.' },
    });
    const card1 = makeEl('card-1', { dataset: { slug: 'lesson-1' } });
    const card2 = makeEl('card-2', { dataset: { slug: 'lesson-2' } });
    const fallbackTarget = makeEl('fallback-target');
    const toastHost = makeEl('toast-host');
    const srLive = makeEl('sr-live');

    view.querySelector = (sel) => {
      if (sel === '#onboarding-dismiss') return dismissBtn;
      if (sel === '#onboarding-strip') return strip;
      if (sel === '#fallback-target') return fallbackTarget;
      return null;
    };
    view.querySelectorAll = (sel) => {
      if (sel === '[data-remove-lesson]') return [removeBtn];
      if (sel === '.card[data-slug]') return [card1, card2];
      if (sel === '[data-worth]') return [worthBtn];
      return [];
    };

    globalThis.document = {
      activeElement: null,
      body: makeEl('body'),
      querySelector: (sel) => (sel === '#toast-host' ? toastHost : sel === '#sr-live' ? srLive : null),
      getElementById: (id) => (id === 'sr-live' ? srLive : null),
      createElement: (tag) => makeEl(tag),
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = {
      dispatchEvent() {},
    };

    let failNext = false;
    globalThis.fetch = async (url) => {
      if (failNext) {
        failNext = false;
        return {
          ok: false,
          status: 500,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({ detail: 'Server error' }),
        };
      }
      if (String(url).includes('/api/article/')) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({ words_kept: 4 }),
        };
      }
      return {
        ok: true,
        status: 200,
        headers: { get: () => 'application/json' },
        text: async () => JSON.stringify({ total: 12, due: 1, new_ready: 0 }),
      };
    };

    try {
      let dismissed = false;
      wireOnboardingButtons(view, { onDismissFocus: () => { dismissed = true; } });
      dismissBtn.dispatch('click');
      assert.equal(dismissed, true);

      const cleanups = [];
      let deletedSlugs = null;
      wireRemoveLesson(view, view, {
        onDeleted: async (slugs) => { deletedSlugs = slugs; },
        registerCleanup: (fn) => cleanups.push(fn),
      });
      // First click arms confirm, second click confirms delete
      await removeBtn.dispatch('click', { stopPropagation() {} });
      await removeBtn.dispatch('click', { stopPropagation() {} });
      await new Promise((r) => setTimeout(r, 15));
      assert.deepEqual(deletedSlugs, ['lesson-2']);

      // Error path on delete
      failNext = true;
      await removeBtn.dispatch('click', { stopPropagation() {} });
      await removeBtn.dispatch('click', { stopPropagation() {} });
      await new Promise((r) => setTimeout(r, 15));
      cleanups.forEach((fn) => fn());

      // Worth saving success and error
      let savedCount = 0;
      wireWorthSavingButtons(view, { onSaved: () => { savedCount += 1; } });
      await worthBtn.dispatch('click', { stopPropagation() {} });
      await new Promise((r) => setTimeout(r, 15));
      assert.equal(savedCount, 1);

      failNext = true;
      await worthBtn.dispatch('click', { stopPropagation() {} });
      await new Promise((r) => setTimeout(r, 15));

      focusDismissFallback(view, '#fallback-target');
      assert.equal(fallbackTarget.getAttribute('tabindex'), '-1');
    } finally {
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
      globalThis.window = prevWin;
    }
  });
});

describe('lib/job-store.js EventSource stream, snapshot fallback, and settlement notifications', () => {
  it('handles EventSource snapshot, job updates, malformed JSON, error disconnect fallback, and loadJobs', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;
    const prevES = globalThis.EventSource;

    const {
      applyJobUpdate,
      connectJobStream,
      getJobStreamDegradedMessage,
      jobState,
      loadJobs,
      onJobUpdate,
      registerJobUiHooks,
      stopPolling,
    } = await import('../../packages/ui/static/js/lib/job-store.js');

    const toastHost = makeEl('toast-host');
    const srLive = makeEl('sr-live');
    globalThis.document = {
      body: makeEl('body'),
      querySelector: (sel) => (sel === '#toast-host' ? toastHost : sel === '#sr-live' ? srLive : null),
      getElementById: (id) => (id === 'sr-live' ? srLive : null),
      createElement: (tag) => makeEl(tag),
    };

    const instances = [];
    class FakeEventSource {
      constructor(url) {
        this.url = url;
        this.closed = false;
        instances.push(this);
      }
      close() { this.closed = true; }
    }
    globalThis.EventSource = FakeEventSource;
    globalThis.window = { EventSource: FakeEventSource };

    let failFetch = false;
    globalThis.fetch = async () => {
      if (failFetch) throw new Error('offline');
      return {
        ok: true,
        status: 200,
        headers: { get: () => 'application/json' },
        text: async () => JSON.stringify({
          jobs: [{ id: 'j-load', status: 'done', kind: 'import', title: 'Loaded' }],
        }),
      };
    };

    const hookCalls = { renderActivity: 0, refreshJobPill: 0, degraded: 0 };
    registerJobUiHooks({
      renderActivity: () => { hookCalls.renderActivity += 1; },
      renderJobDetail: () => {},
      renderAllJobDetails: () => {},
      refreshJobPill: () => { hookCalls.refreshJobPill += 1; },
      syncDegradedBanner: () => { hookCalls.degraded += 1; },
    });

    const unsubThrow = onJobUpdate(() => { throw new Error('listener boom'); });

    try {
      await loadJobs();
      assert.ok(hookCalls.renderActivity >= 1);

      failFetch = true;
      await loadJobs();
      assert.match(getJobStreamDegradedMessage(), /Could not load/);
      failFetch = false;

      connectJobStream({ snapshotTimeoutMs: 5000 });
      assert.equal(instances.length, 1);
      const es = instances[0];

      // Malformed JSON ignored safely
      es.onmessage({ data: '{bad-json' });

      // Snapshot clears degraded banner
      es.onmessage({
        data: JSON.stringify({
          type: 'snapshot',
          jobs: [{ id: 'j-snap', status: 'running', kind: 'import', title: 'Snap Job' }],
        }),
      });
      assert.equal(getJobStreamDegradedMessage(), '');

      // Job update transitioning to done triggers settlement + catches throwing listener
      es.onmessage({
        data: JSON.stringify({
          type: 'job',
          job: { id: 'j-snap', status: 'done', kind: 'import', title: 'Snap Job' },
        }),
      });

      // Brand-new active job announces weaving started
      applyJobUpdate({ id: 'j-new', status: 'running', kind: 'import', title: 'New Story' });

      // Stale queued update must not regress a running job
      applyJobUpdate({ id: 'j-new', status: 'queued', kind: 'import', title: 'New Story' });
      assert.equal(jobState.get('j-new')?.status, 'running');

      // Stale running update must not regress an already-settled job (e.g. fast SSE failure beating GET /api/jobs/:id)
      applyJobUpdate({ id: 'j-snap', status: 'running', kind: 'import', title: 'Snap Job' });
      assert.equal(jobState.get('j-snap')?.status, 'done');

      // Stream error closes EventSource and sets degraded state
      es.onerror(new Error('stream dropped'));
      assert.equal(es.closed, true);
      assert.match(getJobStreamDegradedMessage(), /disconnected/i);

      stopPolling();
    } finally {
      unsubThrow();
      stopPolling();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
      if (prevES === undefined) delete globalThis.EventSource;
      else globalThis.EventSource = prevES;
    }
  });

  it('prunes removed jobs, handles live deleted events, and runs settlement hooks on SSE reconnect snapshots without cold-load duplicate toasts', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;
    const prevES = globalThis.EventSource;

    const {
      connectJobStream,
      jobState,
      loadJobs,
      notifiedJobs,
      onJobUpdate,
      reconcileJobSnapshot,
      registerJobUiHooks,
      stopPolling,
    } = await import('../../packages/ui/static/js/lib/job-store.js');
    const {
      cacheLocalEntry,
      localEntry,
    } = await import('../../packages/ui/static/js/lib/glossary-cache.js');

    const toastHost = makeEl('toasts');
    toastHost.append = (...nodes) => { toastHost.children.push(...nodes); };
    const srLive = makeEl('sr-live');
    globalThis.document = {
      body: makeEl('body'),
      querySelector: (sel) => (sel === '#toasts' ? toastHost : sel === '#sr-live' ? srLive : null),
      getElementById: (id) => (id === 'sr-live' ? srLive : null),
      createElement: (tag) => makeEl(tag),
    };

    const instances = [];
    class FakeEventSource {
      constructor(url) {
        this.url = url;
        this.closed = false;
        instances.push(this);
      }
      close() { this.closed = true; }
    }
    globalThis.EventSource = FakeEventSource;
    globalThis.window = { EventSource: FakeEventSource };

    let pollJobsResponse = [];
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify({ jobs: pollJobsResponse }),
    });

    const hookCalls = { renderActivity: 0, refreshJobPill: 0, renderAllJobDetails: 0 };
    registerJobUiHooks({
      renderActivity: () => { hookCalls.renderActivity += 1; },
      renderJobDetail: () => {},
      renderAllJobDetails: () => { hookCalls.renderAllJobDetails += 1; },
      refreshJobPill: () => { hookCalls.refreshJobPill += 1; },
      syncDegradedBanner: () => {},
    });

    const listenerEvents = [];
    const unsub = onJobUpdate((job, meta) => {
      listenerEvents.push({ id: job.id, status: job.status, justSettled: meta.justSettled });
    });

    try {
      jobState.clear();
      notifiedJobs.clear();
      toastHost.children.length = 0;

      // 1. Cold page load with an already-settled job must NOT fire a settlement toast or listener
      pollJobsResponse = [
        { id: 'j-old', status: 'done', kind: 'import', title: 'Old Lesson', result: { words: 200, target_ratio: 0.25 } },
        { id: 'j-active', status: 'running', kind: 'import', title: 'Live Lesson' },
      ];
      await loadJobs();
      assert.equal(jobState.size, 2);
      assert.equal(notifiedJobs.has('j-old'), true);
      assert.equal(toastHost.children.length, 0, 'cold load must not toast already-settled jobs');
      assert.equal(listenerEvents.length, 0);

      // Seed glossary cache so we can verify invalidation on reconnect settlement
      cacheLocalEntry('hola', { gloss: 'hello' }, 'demo-lesson');
      assert.ok(localEntry('hola', 'demo-lesson'));

      // 2. SSE reconnect snapshot: j-old is absent (pruned), j-active is now done (settled!)
      connectJobStream({ snapshotTimeoutMs: 5000 });
      const es = instances[0];
      const detailsBefore = hookCalls.renderAllJobDetails;
      es.onmessage({
        data: JSON.stringify({
          type: 'snapshot',
          jobs: [
            { id: 'j-active', status: 'done', kind: 'import', title: 'Live Lesson', result: { words: 350, target_ratio: 0.3 } },
          ],
        }),
      });

      assert.equal(jobState.has('j-old'), false, 'absent job must be pruned by snapshot');
      assert.equal(notifiedJobs.has('j-old'), false);
      assert.equal(jobState.get('j-active')?.status, 'done');
      assert.equal(hookCalls.renderAllJobDetails, detailsBefore + 1);
      assert.equal(localEntry('hola', 'demo-lesson'), null, 'completed import on reconnect must invalidate glossary cache');
      assert.equal(toastHost.children.length, 1, 'reconnect settlement must toast once');
      assert.deepEqual(listenerEvents, [{ id: 'j-active', status: 'done', justSettled: true }]);

      // 3. Stale snapshot claiming j-active is still running must NOT regress settled state or re-toast
      reconcileJobSnapshot([{ id: 'j-active', status: 'running', kind: 'import', title: 'Live Lesson' }]);
      assert.equal(jobState.get('j-active')?.status, 'done');
      assert.equal(toastHost.children.length, 1);

      // 4. Live SSE deleted event removes j-active and refreshes activity, pill, and open detail hosts
      const activityBefore = hookCalls.renderActivity;
      const pillBefore = hookCalls.refreshJobPill;
      const detailsBeforeDelete = hookCalls.renderAllJobDetails;
      es.onmessage({
        data: JSON.stringify({ type: 'deleted', job_ids: ['j-active'] }),
      });
      assert.equal(jobState.has('j-active'), false);
      assert.equal(notifiedJobs.has('j-active'), false);
      assert.equal(hookCalls.renderActivity, activityBefore + 1);
      assert.equal(hookCalls.refreshJobPill, pillBefore + 1);
      assert.equal(hookCalls.renderAllJobDetails, detailsBeforeDelete + 1);
    } finally {
      unsub();
      stopPolling();
      jobState.clear();
      notifiedJobs.clear();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
      if (prevES === undefined) delete globalThis.EventSource;
      else globalThis.EventSource = prevES;
    }
  });
});

describe('modals/share-modal.js downloadShare and openSharedLesson interactive flows', () => {
  it('handles downloadShare (UTF-8 disposition, error, network throw) and openSharedLesson inspect/accept/error', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;
    const prevFR = globalThis.FileReader;
    const prevCreateObj = URL.createObjectURL;
    const prevRevokeObj = URL.revokeObjectURL;

    const { downloadShare, openSharedLesson } = await import('../../packages/ui/static/js/modals/share-modal.js');

    const modalOverlay = makeEl('modal');
    const modalTitle = makeEl('modal-title');
    const modalBody = makeEl('modal-body');
    const shareFile = makeEl('share-file');
    const sharePaste = makeEl('share-paste');
    const sharePasteErr = makeEl('share-paste-error');
    const shareLook = makeEl('share-look');
    const shareReport = makeEl('share-report');
    const shareAccept = makeEl('share-accept');
    const shareAcceptSwitch = makeEl('share-accept-switch');
    const toastHost = makeEl('toast-host');
    const srLive = makeEl('sr-live');
    const body = makeEl('body');

    const byId = new Map([
      ['#modal', modalOverlay],
      ['#modal-title', modalTitle],
      ['#modal-body', modalBody],
      ['#share-file', shareFile],
      ['#share-paste', sharePaste],
      ['#share-paste-error', sharePasteErr],
      ['#share-look', shareLook],
      ['#share-report', shareReport],
      ['#share-accept', shareAccept],
      ['#share-accept-switch', shareAcceptSwitch],
      ['#toast-host', toastHost],
      ['#sr-live', srLive],
    ]);

    const createdLinks = [];
    globalThis.document = {
      activeElement: null,
      body,
      querySelector: (sel) => byId.get(sel) || null,
      querySelectorAll: () => [],
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: (tag) => {
        const el = makeEl(tag);
        el.click = () => { el._clicked = true; };
        if (tag === 'a') createdLinks.push(el);
        return el;
      },
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = {
      dispatchEvent() {},
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.FileReader = class {
      readAsText(file) {
        if (file?.fail) {
          this.onerror?.();
        } else {
          this.result = '# Shared Lesson\nHola';
          this.onload?.();
        }
      }
    };
    URL.createObjectURL = () => 'blob:mock-share';
    URL.revokeObjectURL = () => {};

    let mode = 'ok';
    globalThis.fetch = async (url) => {
      if (String(url).includes('/api/transfer/export/')) {
        if (mode === 'throw') throw new Error('network down');
        if (mode === 'err') {
          return {
            ok: false,
            status: 404,
            statusText: 'Not Found',
            json: async () => ({ detail: 'Lesson missing' }),
          };
        }
        return {
          ok: true,
          status: 200,
          headers: { get: () => "attachment; filename*=UTF-8''mi%20leccion.md" },
          blob: async () => ({ size: 12 }),
        };
      }
      if (String(url) === '/api/transfer/inspect') {
        if (mode === 'inspect-err') {
          return {
            ok: false,
            status: 400,
            headers: { get: () => 'application/json' },
            text: async () => JSON.stringify({ detail: 'Invalid markdown format' }),
          };
        }
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({
            ok: true,
            title: 'Shared Story',
            language_pair: 'en-es',
            intact: true,
            stats: { words: 120, paragraphs: 3, target_ratio: 0.45 },
            share: { creator: 'Alice', created: '2026-01-01', origin: 'Diglota' },
          }),
        };
      }
      if (String(url) === '/api/transfer/import') {
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({ slug: 'shared-story', title: 'Shared Story' }),
        };
      }
      return {
        ok: true,
        status: 200,
        headers: { get: () => 'application/json' },
        text: async () => JSON.stringify({ ok: true }),
      };
    };

    try {
      // downloadShare success with RFC 5987 filename*
      assert.equal(await downloadShare('demo'), true);
      assert.equal(createdLinks[0].download, 'mi leccion.md');
      assert.equal(createdLinks[0]._clicked, true);

      // downloadShare HTTP error and network throw
      mode = 'err';
      assert.equal(await downloadShare('demo'), false);
      mode = 'throw';
      assert.equal(await downloadShare('demo'), false);

      // openSharedLesson -> empty validation error
      mode = 'ok';
      openSharedLesson();
      await shareLook.dispatch('click');
      assert.equal(sharePasteErr.hidden, false);

      // FileReader error and success
      shareFile.dispatch('change', { target: { files: [{ fail: true }] } });
      shareFile.dispatch('change', { target: { files: [{ name: 'lesson.md' }] } });
      assert.match(sharePaste.value, /Shared Lesson/);

      // Inspect error path
      mode = 'inspect-err';
      shareLook.dispatch('click');
      await new Promise((r) => setTimeout(r, 15));
      assert.match(shareReport.innerHTML, /Not a ready-made lesson/);

      // Inspect success + accept
      mode = 'ok';
      shareLook.dispatch('click');
      await new Promise((r) => setTimeout(r, 15));
      assert.match(shareReport.innerHTML, /Shared Story/);
      shareAccept.dispatch('click');
      await new Promise((r) => setTimeout(r, 15));
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
      if (prevFR === undefined) delete globalThis.FileReader;
      else globalThis.FileReader = prevFR;
      URL.createObjectURL = prevCreateObj;
      URL.revokeObjectURL = prevRevokeObj;
    }
  });
});

describe('modals/import-preflight.js renderPreflightResult and renderPreflightError flows', () => {
  it('renders preflight mismatch/duplicate actions, clears on null, and wires switch-to-paste on link error', async () => {
    const prevDoc = globalThis.document;
    const {
      renderPreflightError,
      renderPreflightResult,
    } = await import('../../packages/ui/static/js/modals/import-preflight.js');
    const { hydrateLanguage } = await import('../../packages/ui/static/js/lib/language.js');

    hydrateLanguage({
      active: 'en-es',
      pairs: [
        { id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
        { id: 'fr-es', base: { code: 'fr', name: 'French' }, target: { code: 'es', name: 'Spanish' } },
      ],
    });

    const linkHost = makeEl('import-link-preflight');
    const switchBtn = makeEl('switch-btn', { dataset: { preflightSwitchPair: 'fr-es' } });
    const dupLink = makeEl('dup-link');
    const pasteBtn = makeEl('import-preflight-paste');
    const srcInput = makeEl('import-source-url');
    const textInput = makeEl('import-text');
    const srLive = makeEl('sr-live');

    linkHost.querySelector = (sel) => {
      if (sel === '[data-preflight-switch-pair]') return switchBtn;
      if (sel === '[data-import-open-duplicate]') return dupLink;
      if (sel === '#import-preflight-paste') return pasteBtn;
      return null;
    };

    const byId = new Map([
      ['#import-link-preflight', linkHost],
      ['#import-source-url', srcInput],
      ['#import-text', textInput],
      ['#sr-live', srLive],
    ]);

    globalThis.document = {
      body: makeEl('body'),
      querySelector: (sel) => byId.get(sel) || null,
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: (tag) => makeEl(tag),
    };

    try {
      renderPreflightResult('link', null);
      assert.equal(linkHost.innerHTML, '');

      const switchedPairs = [];
      renderPreflightResult('link', {
        title: 'French Article',
        words: 300,
        paragraphs: 4,
        lang: 'fr',
        excerpt: 'Bonjour tout le monde',
        warnings: ['Paywall trimmed'],
        duplicate: { slug: 'old-slug', title: 'Old Copy' },
      }, {
        onSwitchPair: (pairId) => switchedPairs.push(pairId),
      });
      assert.match(linkHost.innerHTML, /French Article/);
      assert.match(linkHost.innerHTML, /Already in your library/);
      switchBtn.dispatch('click');
      assert.deepEqual(switchedPairs, ['fr-es']);
      dupLink.dispatch('click');

      let appliedMode = '';
      let resetCalled = false;
      renderPreflightError('link', new Error('Blocked by paywall'), 'https://example.com/a', {
        applyImportMode: (m) => { appliedMode = m; },
        resetSubmitButton: () => { resetCalled = true; },
      });
      assert.match(linkHost.innerHTML, /Blocked by paywall/);
      pasteBtn.dispatch('click');
      assert.equal(appliedMode, 'paste');
      assert.equal(srcInput.value, 'https://example.com/a');
      assert.equal(resetCalled, true);
    } finally {
      globalThis.document = prevDoc;
    }
  });
});

describe('lib/language-stemmer.js multilingual stemming rules', () => {
  it('covers proclitics, pre_suffixes, irregulars, Hangul, Kana, single-char suffixes, and post replacements', async () => {
    const { stemWord } = await import('../../packages/ui/static/js/lib/language-stemmer.js');

    const latinPair = {
      id: 'en-fr',
      base: { code: 'en', name: 'English', script: 'latin' },
      target: {
        code: 'fr',
        name: 'French',
        script: 'latin',
        stem_rules: {
          strip_proclitics: ["l'", "d'"],
          pre_suffixes: ['ment'],
          pre_suffix_min_len: 7,
          irregulars: { suis: 'etre' },
          suffixes: ['ions'],
          single_char_suffixes: ['s'],
          min_single_char_stem: 3,
          post_suffix_replacements: [['qu', 'c']],
          min_stem: 2,
          min_word_for_suffix: 5,
        },
      },
    };
    assert.equal(stemWord("l'suis", latinPair), 'etre');
    assert.equal(stemWord('rapidement', latinPair), 'rapide');
    assert.equal(stemWord('chats', latinPair), 'chat');
    assert.equal(stemWord('attaquions', latinPair), 'attac');

    const koPair = {
      id: 'en-ko',
      base: { code: 'en', name: 'English', script: 'latin' },
      target: {
        code: 'ko',
        name: 'Korean',
        script: 'hangul',
        stem_rules: {
          verb_endings: ['셨어요', '어요'],
          dictionary_ending: '다',
          compound_particles: ['에서'],
          contracted_endings: { '셨어요': '시' },
          single_char_suffixes: ['은'],
        },
      },
    };
    assert.equal(stemWord('가셨어요', koPair), '가시');
    assert.equal(stemWord('먹어요', koPair), '먹');
    assert.equal(stemWord('먹다', koPair), '먹');
    assert.equal(stemWord('학교에서', koPair), '학교');
    assert.equal(stemWord('사람은', koPair), '사람');

    const jaPair = {
      id: 'en-ja',
      base: { code: 'en', name: 'English', script: 'latin' },
      target: {
        code: 'ja',
        name: 'Japanese',
        script: 'kana',
        stem_rules: {
          suffixes: ['ました'],
        },
      },
    };
    assert.equal(stemWord('食べました', jaPair), '食べ');
  });

  it('rejects null, boolean, empty-string, and NaN numeric rule values and falls back to defaults', async () => {
    const { stemWord } = await import('../../packages/ui/static/js/lib/language-stemmer.js');

    for (const badValue of [null, false, true, '', Number.NaN, Number.POSITIVE_INFINITY]) {
      const latinPair = {
        id: 'en-xx',
        base: { code: 'en', name: 'English', script: 'latin' },
        target: {
          code: 'xx',
          name: 'Synthetic',
          script: 'latin',
          min_stem_length: 3,
          stem_rules: {
            strip_proclitics: ['al'],
            min_proclitic_stem: badValue,
            pre_suffixes: ['ment'],
            pre_suffix_min_len: badValue,
            suffixes: ['ed'],
            single_char_suffixes: ['s'],
            min_single_char_stem: badValue,
            min_stem: badValue,
            min_word_len_for_suffix: badValue,
            max_len: badValue,
          },
        },
      };
      assert.equal(stemWord('abcdefgh', latinPair), 'abcdef');
      assert.equal(stemWord('bed', latinPair), 'bed');
      assert.equal(stemWord('s', latinPair), 's');
      assert.equal(stemWord('ament', latinPair), 'ament');
      assert.equal(stemWord('alba', latinPair), 'alba');

      const koPair = {
        id: 'en-ko',
        base: { code: 'en', name: 'English', script: 'latin' },
        target: {
          code: 'ko',
          name: 'Korean',
          script: 'hangul',
          stem_rules: {
            compound_particles: ['에서'],
            min_compound_particle_stem: badValue,
          },
        },
      };
      assert.equal(stemWord('집에서', koPair), '집에서');
      assert.equal(stemWord('학교에서', koPair), '학교');
    }
  });

  it('stems Japanese godan and ichidan conjugations and invalidates cached kana sets on rule mutation', async () => {
    const { stemWord } = await import('../../packages/ui/static/js/lib/language-stemmer.js');

    const rules = {
      suffixes: ['ませんでした', 'ます', 'ない', 'れる', 'たい', 'た', 'る', 'く', 'む'],
      godan_i_row: 'いきぎしちりびみに',
      godan_a_row: 'わかがさたらばまな',
      godan_i_suffixes: ['ます'],
      godan_a_suffixes: ['ない', 'れる'],
      godan_a_required_suffixes: ['れる'],
    };
    const jaPair = {
      id: 'en-ja',
      base: { code: 'en', name: 'English', script: 'latin' },
      target: {
        code: 'ja',
        name: 'Japanese',
        script: 'kana',
        stem_rules: rules,
      },
    };

    // Godan conjugations
    assert.equal(stemWord('書く', jaPair), '書');
    assert.equal(stemWord('書きます', jaPair), '書');
    assert.equal(stemWord('書かない', jaPair), '書');
    assert.equal(stemWord('書かれる', jaPair), '書');
    assert.equal(stemWord('読みます', jaPair), '読');
    assert.equal(stemWord('読まない', jaPair), '読');

    // Ichidan conjugations
    assert.equal(stemWord('食べる', jaPair), '食べ');
    assert.equal(stemWord('食べます', jaPair), '食べ');
    assert.equal(stemWord('食べない', jaPair), '食べ');
    assert.equal(stemWord('食べた', jaPair), '食べ');
    assert.equal(stemWord('食べませんでした', jaPair), '食べ');
    assert.equal(stemWord('食べれる', jaPair), '食べれ');

    // In-place mutation of cached suffix arrays must not return stale results
    assert.equal(stemWord('書きたい', jaPair), '書き');
    rules.godan_i_suffixes.push('たい');
    assert.equal(stemWord('書きたい', jaPair), '書');
    rules.godan_i_suffixes[1] = 'そう';
    assert.equal(stemWord('書きたい', jaPair), '書き');
    rules.godan_a_required_suffixes = [];
    assert.equal(stemWord('食べれる', jaPair), '食べ');
  });

  it('covers language-tokenize.js selectionTarget and study-text.js blankOut across script pairs, accents, stopwords, and CJK/Hangul', async () => {
    const { selectionTarget, tokenizeWords } = await import('../../packages/ui/static/js/lib/language-tokenize.js');
    const { blankOut } = await import('../../packages/ui/static/js/lib/study-text.js');
    const { hydrateLanguage } = await import('../../packages/ui/static/js/lib/language.js');

    const enJa = {
      id: 'en-ja',
      base: { code: 'en', name: 'English', script: 'latin' },
      target: { code: 'ja', name: 'Japanese', script: 'kana' },
    };
    const zhJa = {
      id: 'zh-ja',
      base: { code: 'zh', name: 'Chinese', script: 'cjk' },
      target: { code: 'ja', name: 'Japanese', script: 'kana' },
    };
    const enEs = {
      id: 'en-es',
      base: { code: 'en', name: 'English', script: 'latin', accent_chars: '', stopwords: ['the'] },
      target: { code: 'es', name: 'Spanish', script: 'latin', accent_chars: 'ñá', stopwords: ['para', 'pero'] },
    };

    assert.equal(selectionTarget('こんにちは', enJa), 'English');
    assert.equal(selectionTarget('hello world', enJa), 'Japanese');
    assert.equal(selectionTarget('hello こんにちは世界', enJa), 'English');
    assert.equal(selectionTarget('12345', enJa), 'Japanese');
    assert.equal(selectionTarget('ひらがな', zhJa), 'Chinese');
    assert.equal(selectionTarget('中文汉字', zhJa), 'Japanese');
    assert.equal(selectionTarget('mañana', enEs), 'English');
    assert.equal(selectionTarget('para todos', enEs), 'English');
    assert.equal(selectionTarget('plain text', enEs), 'Spanish');

    hydrateLanguage({ active: 'en-es', pairs: [enEs, enJa] });
    assert.deepEqual(tokenizeWords('hello, world!', 'base'), ['hello', 'world']);
    assert.deepEqual(blankOut('El libro rojo es grande.', 'libros grandes'), {
      sentence: 'El _____.',
      kind: 'phrase',
      surface: 'libro rojo es grande',
    });
    assert.deepEqual(blankOut('Ella hablaba rápido.', 'hablar'), {
      sentence: 'Ella _____ rápido.',
      kind: 'word',
      surface: 'hablaba',
    });
    assert.deepEqual(blankOut('El Café está listo.', 'café'), {
      sentence: 'El _____ está listo.',
      kind: 'word',
      surface: 'Café',
    });
    assert.deepEqual(blankOut('私は毎日学校へ行きます。', '学校'), {
      sentence: '私は毎日_____へ行きます。',
      kind: 'word',
      surface: '学校',
    });
    assert.deepEqual(blankOut('私は毎日学校へ行きます。', '毎日 駅'), {
      sentence: '私は_____学校へ行きます。',
      kind: 'word',
      surface: '毎日',
    });
    assert.deepEqual(blankOut('私は毎日学校へ行きます。', '毎日 学校'), {
      sentence: '私は_____へ行きます。',
      kind: 'phrase',
      surface: '毎日学校',
    });
    assert.equal(blankOut('私は毎日学校へ行きます。', '存在しない語'), null);
  });
});

describe('IME composition guard across review, cards, library, and main.js', () => {
  function makeInteractiveDoc(byId, extra = {}) {
    const docListeners = new Map();
    return {
      activeElement: null,
      body: makeEl('body'),
      documentElement: { dataset: {}, lang: 'en', style: { setProperty() {} } },
      title: '',
      querySelector: (sel) => byId.get(sel) || null,
      querySelectorAll: () => [],
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: (tag) => makeEl(tag),
      addEventListener(type, fn) {
        if (!docListeners.has(type)) docListeners.set(type, []);
        docListeners.get(type).push(fn);
      },
      removeEventListener(type, fn) {
        const list = docListeners.get(type);
        if (list) docListeners.set(type, list.filter((f) => f !== fn));
      },
      dispatch(type, event = {}) {
        for (const fn of docListeners.get(type) || []) fn(event);
      },
      ...extra,
    };
  }

  it('guards #cloze-answer Enter during IME composition and Safari post-compositionend in review.js', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;
    const prevNow = Date.now;

    const { viewReview } = await import('../../packages/ui/static/js/views/review.js');
    const { initImeTracking } = await import('../../packages/ui/static/js/lib/dom.js');
    const { runRouteCleanups } = await import('../../packages/ui/static/js/lib/state.js');

    const view = makeEl('view');
    const stage = makeEl('review-stage');
    const cardAnswer = makeEl('card-answer');
    const cardGrades = makeEl('card-grades');
    const modeRecognize = makeEl('mode-rec', { dataset: { mode: 'recognize' } });
    const modeProduce = makeEl('mode-prod', { dataset: { mode: 'produce' } });
    const clozeInput = makeEl('cloze-answer', {
      value: '',
      selectionStart: 0,
      selectionEnd: 0,
      blur() {},
      setSelectionRange(s, e) { this.selectionStart = s; this.selectionEnd = e; },
    });
    const clozeCheck = makeEl('cloze-check');
    const producePrompt = makeEl('produce-prompt');
    const cardHear = makeEl('card-hear');
    const byId = new Map([
      ['#view', view],
      ['#reader-bar', makeEl('reader-bar')],
      ['#reader-controls', makeEl('reader-controls')],
      ['#review-stage', stage],
      ['#card-answer', cardAnswer],
      ['#card-grades', cardGrades],
      ['#review-undo', makeEl('review-undo')],
      ['#review-auto-audio', makeEl('review-auto-audio', { checked: false })],
      ['#card-hear', cardHear],
      ['#review-reveal', makeEl('review-reveal')],
      ['#card-face', makeEl('card-face')],
      ['#cloze-answer', clozeInput],
      ['#cloze-check', clozeCheck],
      ['#produce-prompt', producePrompt],
      ['#toast-host', makeEl('toast-host')],
      ['#sr-live', makeEl('sr-live')],
    ]);

    view.querySelector = (sel) => byId.get(sel) || null;
    view.querySelectorAll = (sel) => (sel === '[data-mode]' ? [modeRecognize, modeProduce] : []);
    Object.defineProperty(stage, 'innerHTML', {
      get() { return this._html || ''; },
      set(v) {
        this._html = String(v);
        clozeInput.clearListeners();
        clozeCheck.clearListeners();
        cardHear.clearListeners();
      },
    });
    stage.querySelector = (sel) => byId.get(sel) || null;
    stage.querySelectorAll = () => [];

    const doc = makeInteractiveDoc(byId, {
      querySelectorAll: (sel) => (sel === '[data-mode]' ? [modeRecognize, modeProduce] : []),
    });
    globalThis.document = doc;
    globalThis.window = {
      dispatchEvent() {},
      addEventListener() {},
      removeEventListener() {},
      matchMedia: () => ({ matches: false }),
    };
    globalThis.location = { hash: '#/review' };
    globalThis.fetch = async (url) => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify(
        String(url).startsWith('/api/review')
          ? {
            cards: [{ id: 20, card_id: 20, term: '学校', gloss: 'school', context: '学校へ行く。', stage: 'learning', previews: { 1: '1m', 3: '1d' } }],
            counts: { due: 1, new_ready: 0, total: 1 },
            status: { due: 1, new_ready: 0, llm: { ready: false } },
          }
          : { due: 1, new_ready: 0 },
      ),
    });

    let fakeNow = 5000;
    Date.now = () => fakeNow;

    try {
      initImeTracking(doc);
      hydrateLanguage({
        active: 'en-ja',
        pairs: [{ id: 'en-ja', base: { code: 'en', name: 'English', script: 'latin' }, target: { code: 'ja', name: 'Japanese', script: 'kana' } }],
      });

      await viewReview();
      modeProduce.dispatch('click');
      clozeInput.value = '学校';

      let prevented = false;
      let stopped = false;
      const mkEnter = (extra = {}) => ({
        key: 'Enter',
        preventDefault() { prevented = true; },
        stopPropagation() { stopped = true; },
        ...extra,
      });

      // Standard isComposing, legacy keyCode 229, active compositionstart, and Safari post-compositionend Enter
      clozeInput.dispatch('keydown', mkEnter({ isComposing: true }));
      clozeInput.dispatch('keydown', mkEnter({ keyCode: 229 }));
      doc.dispatch('compositionstart');
      clozeInput.dispatch('keydown', mkEnter());
      doc.dispatch('compositionend');
      fakeNow += 12;
      clozeInput.dispatch('keydown', mkEnter({ isComposing: false, keyCode: 13 }));

      assert.equal(prevented, false);
      assert.equal(stopped, false);
      assert.equal(cardAnswer.innerHTML, '');

      // Normal second Enter submits and grades the completed answer
      clozeInput.dispatch('keydown', mkEnter({ isComposing: false, keyCode: 13 }));
      assert.equal(prevented, true);
      assert.equal(stopped, true);
      assert.match(cardAnswer.innerHTML, /Exact match/);

      runRouteCleanups();
    } finally {
      Date.now = prevNow;
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
    }
  });

  it('guards [data-edit-form] Escape during IME composition in cards.js', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;
    const prevCss = globalThis.CSS;

    const { viewCards } = await import('../../packages/ui/static/js/views/cards.js');
    const { initImeTracking } = await import('../../packages/ui/static/js/lib/dom.js');
    const { runRouteCleanups } = await import('../../packages/ui/static/js/lib/state.js');

    const view = makeEl('view');
    const cardsList = makeEl('cards-list');
    const editBtn = makeEl('edit-1', { dataset: { editCard: '1' } });
    const editForm = makeEl('edit-form-1', { dataset: { editForm: '1' } });
    const editCancel = makeEl('edit-cancel-1');
    const editGloss = makeEl('edit-gloss-1');
    Object.defineProperty(cardsList, 'innerHTML', {
      get() { return this._html || ''; },
      set(v) {
        this._html = String(v);
        editBtn.clearListeners();
        editForm.clearListeners();
        editCancel.clearListeners();
      },
    });
    editForm.querySelector = (sel) => (sel === '[data-edit-cancel]' ? editCancel : null);
    cardsList.querySelectorAll = (sel) => {
      if (sel === '[data-edit-card]') return [editBtn];
      if (sel === '[data-edit-form]') return [editForm];
      return [];
    };
    cardsList.querySelector = (sel) => {
      if (sel === '#edit-gloss-1') return editGloss;
      if (sel === '[data-edit-card="1"]') return editBtn;
      return null;
    };

    const byId = new Map([
      ['#view', view],
      ['#reader-bar', makeEl('reader-bar')],
      ['#reader-controls', makeEl('reader-controls')],
      ['#cards-list', cardsList],
      ['#cards-summary', makeEl('cards-summary')],
      ['#cards-search', makeEl('cards-search')],
      ['#cards-sort', makeEl('cards-sort')],
      ['#cards-pagination', makeEl('cards-pagination')],
      ['#toast-host', makeEl('toast-host')],
      ['#sr-live', makeEl('sr-live')],
    ]);
    view.querySelector = (sel) => byId.get(sel) || null;
    view.querySelectorAll = () => [];

    const doc = makeInteractiveDoc(byId);
    globalThis.document = doc;
    globalThis.CSS = { escape: (s) => String(s) };
    globalThis.window = {
      dispatchEvent() {},
      addEventListener() {},
      removeEventListener() {},
      matchMedia: () => ({ matches: false }),
    };
    globalThis.location = { hash: '#/cards' };
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify({
        words: [{ id: 1, term: '学校', gloss: 'school', stage: 'learning', pos: 'noun', context: '' }],
        total: 1,
        matched: 1,
        limit: 100,
        offset: 0,
        stages: { learning: 1 },
      }),
    });

    try {
      initImeTracking(doc);
      hydrateLanguage({
        active: 'en-ja',
        pairs: [{ id: 'en-ja', base: { code: 'en', name: 'English' }, target: { code: 'ja', name: 'Japanese' } }],
      });

      await viewCards('');
      editBtn.dispatch('click');
      assert.match(cardsList.innerHTML, /data-edit-form="1"/);

      let prevented = false;
      let stopped = false;
      const mkEsc = (extra = {}) => ({
        key: 'Escape',
        preventDefault() { prevented = true; },
        stopPropagation() { stopped = true; },
        ...extra,
      });

      editForm.dispatch('keydown', mkEsc({ isComposing: true }));
      editForm.dispatch('keydown', mkEsc({ keyCode: 229 }));
      doc.dispatch('compositionstart');
      editForm.dispatch('keydown', mkEsc());
      assert.equal(prevented, false);
      assert.equal(stopped, false);
      assert.match(cardsList.innerHTML, /data-edit-form="1"/);

      doc.dispatch('compositionend');
      editForm.dispatch('keydown', mkEsc({ isComposing: false }));
      assert.equal(prevented, true);
      assert.equal(stopped, true);
      assert.doesNotMatch(cardsList.innerHTML, /data-edit-form="1"/);

      runRouteCleanups();
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
      globalThis.CSS = prevCss;
    }
  });

  it('guards #library-search Escape during IME composition in library.js', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;

    const { viewLibrary } = await import('../../packages/ui/static/js/views/library.js');
    const { initImeTracking } = await import('../../packages/ui/static/js/lib/dom.js');
    const { runRouteCleanups } = await import('../../packages/ui/static/js/lib/state.js');

    const view = makeEl('view');
    const search = makeEl('library-search', { value: '' });
    const searchClear = makeEl('library-search-clear', { hidden: true });
    const shelves = makeEl('library-shelves');
    const featureWrap = makeEl('library-feature-wrap');
    const matchCount = makeEl('library-match-count');
    const sortEl = makeEl('library-sort', { value: 'difficulty' });

    const byId = new Map([
      ['#view', view],
      ['#reader-bar', makeEl('reader-bar')],
      ['#reader-controls', makeEl('reader-controls')],
      ['#library-search', search],
      ['#library-search-clear', searchClear],
      ['#library-shelves', shelves],
      ['#library-feature-wrap', featureWrap],
      ['#library-match-count', matchCount],
      ['#library-sort', sortEl],
      ['#toast-host', makeEl('toast-host')],
      ['#sr-live', makeEl('sr-live')],
    ]);
    view.querySelector = (sel) => byId.get(sel) || null;
    view.querySelectorAll = () => [];

    const doc = makeInteractiveDoc(byId);
    globalThis.document = doc;
    globalThis.window = {
      dispatchEvent() {},
      addEventListener() {},
      removeEventListener() {},
      matchMedia: () => ({ matches: false }),
    };
    globalThis.location = { hash: '#/library' };
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify({
        articles: [{ slug: 'lesson-1', title: '東京の朝', level: 'A2', stats: { words: 120, target_ratio: 0.3 } }],
        words: 5,
        worth_saving: [],
      }),
    });

    try {
      initImeTracking(doc);
      hydrateLanguage({
        active: 'en-ja',
        pairs: [{ id: 'en-ja', base: { code: 'en', name: 'English' }, target: { code: 'ja', name: 'Japanese' } }],
      });

      await viewLibrary({ force: true });
      search.value = '東京';
      search.dispatch('input');

      let stopped = false;
      const mkEsc = (extra = {}) => ({
        key: 'Escape',
        stopPropagation() { stopped = true; },
        ...extra,
      });

      search.dispatch('keydown', mkEsc({ isComposing: true }));
      search.dispatch('keydown', mkEsc({ keyCode: 229 }));
      doc.dispatch('compositionstart');
      search.dispatch('keydown', mkEsc());
      assert.equal(stopped, false);
      assert.equal(search.value, '東京');

      doc.dispatch('compositionend');
      search.dispatch('keydown', mkEsc({ isComposing: false }));
      assert.equal(stopped, true);
      assert.equal(search.value, '');

      runRouteCleanups();
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
    }
  });

  it('guards main.js global Escape handler during IME composition without closing open modal', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;
    const prevSetInterval = globalThis.setInterval;
    const prevEventSource = globalThis.EventSource;

    const { stopPolling } = await import('../../packages/ui/static/js/lib/job-store.js');
    const { initImeTracking } = await import('../../packages/ui/static/js/lib/dom.js');

    const modal = makeEl('modal', { hidden: false });
    const popover = makeEl('popover', { hidden: true });
    const selectionBar = makeEl('selection-bar', { hidden: true });
    const activity = makeEl('activity', { hidden: true });
    const voicesPopover = makeEl('player-voices-popover', { hidden: true });
    const byId = new Map([
      ['#view', makeEl('view')],
      ['#modal', modal],
      ['#popover', popover],
      ['#selection-bar', selectionBar],
      ['#activity', activity],
      ['#player-voices-popover', voicesPopover],
      ['#toast-host', makeEl('toast-host')],
      ['#sr-live', makeEl('sr-live')],
      ['#reader-bar', makeEl('reader-bar', { getBoundingClientRect: () => ({ height: 48 }) })],
      ['#reader-controls', makeEl('reader-controls')],
    ]);

    const doc = makeInteractiveDoc(byId, {
      querySelector(sel) {
        if (byId.has(sel)) return byId.get(sel);
        if (sel.startsWith('#') || sel.startsWith('.')) {
          const el = makeEl(sel.slice(1), { getBoundingClientRect: () => ({ height: 48 }) });
          byId.set(sel, el);
          return el;
        }
        return null;
      },
    });
    globalThis.document = doc;
    globalThis.window = {
      scrollTo() {},
      addEventListener() {},
      removeEventListener() {},
      dispatchEvent() { return true; },
      matchMedia: () => ({ matches: false }),
    };
    globalThis.location = { hash: '#/stats' };
    globalThis.setInterval = () => 1;
    globalThis.EventSource = class {
      addEventListener() {}
      close() {}
    };
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify({
        due_today: 0,
        articles: [],
        stages: { new: 0, learning: 0, young: 0, mature: 0 },
        activity_30d: [],
        frequent_lookups: [],
        language: { active: 'en-es', pairs: [{ id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } }] },
        llm: { ready: false },
        tts: { provider: 'browser', ready: true, voices: {} },
      }),
    });

    try {
      initImeTracking(doc);
      await import(`../../packages/ui/static/js/main.js?ime=${Date.now()}`);
      modal.hidden = false;

      const inputTarget = { tagName: 'INPUT' };
      doc.dispatch('keydown', { key: 'Escape', target: inputTarget, isComposing: true });
      doc.dispatch('keydown', { key: 'Escape', target: inputTarget, keyCode: 229 });
      doc.dispatch('compositionstart');
      doc.dispatch('keydown', { key: 'Escape', target: inputTarget });
      assert.equal(modal.hidden, false);

      doc.dispatch('compositionend');
      doc.dispatch('keydown', { key: 'Escape', target: inputTarget, isComposing: false });
      assert.equal(modal.hidden, true);
    } finally {
      stopPolling();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
      globalThis.setInterval = prevSetInterval;
      globalThis.EventSource = prevEventSource;
    }
  });
});




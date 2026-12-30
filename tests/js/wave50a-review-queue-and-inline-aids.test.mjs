import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import { renderInlineAidHtml } from '../../packages/ui/static/js/lib/inline-aid.js';
import {
  dictionaryForm,
  getLanguagePair,
  highlightIn,
  setLanguagePair,
} from '../../packages/ui/static/js/lib/language.js';
import { mdBlock, mdInline } from '../../packages/ui/static/js/lib/markdown.js';
import { lookupWord, paintEntry } from '../../packages/ui/static/js/components/lookup-popover.js';
import { cardRowHtml } from '../../packages/ui/static/js/views/cards/templates.js';
import { renderRail, renderToc } from '../../packages/ui/static/js/views/reader/prose-renderer.js';
import {
  buildCardStageHtml,
  renderClozeSentenceHtml,
  reviewSummaryHtml,
} from '../../packages/ui/static/js/views/study-tabs.js';
import {
  applyGradeTransition,
  buildSummaryMetrics,
  createPracticeMissedSession,
} from '../../packages/ui/static/js/views/review/session-state.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

const EN_RU = {
  id: 'en-ru',
  base: { code: 'en', name: 'English', dir: 'ltr', bcp47: 'en-US' },
  target: {
    code: 'ru',
    name: 'Russian',
    dir: 'ltr',
    bcp47: 'ru-RU',
    reading_aids: [
      {
        id: 'stress',
        kind: 'inline',
        label: 'Stress marks',
        strip_pattern: '\\u0301',
        default_mode: 'all',
      },
    ],
  },
  reading_aids: [
    {
      id: 'stress',
      kind: 'inline',
      role: 'target',
      lang: 'ru',
      label: 'Stress marks',
      strip_pattern: '\\u0301',
      default_mode: 'all',
    },
  ],
};

const EN_AR = {
  id: 'en-ar',
  base: { code: 'en', name: 'English', dir: 'ltr', bcp47: 'en-US' },
  target: {
    code: 'ar',
    name: 'Arabic',
    dir: 'rtl',
    bcp47: 'ar-SA',
    reading_aids: [
      {
        id: 'tashkeel',
        kind: 'inline',
        label: 'Tashkeel',
        strip_pattern: '[\\u064B-\\u065F\\u0670]',
        default_mode: 'all',
      },
    ],
  },
  reading_aids: [
    {
      id: 'tashkeel',
      kind: 'inline',
      role: 'target',
      lang: 'ar',
      label: 'Tashkeel',
      strip_pattern: '[\\u064B-\\u065F\\u0670]',
      default_mode: 'all',
    },
  ],
};

const ORIGINAL_PAIR = getLanguagePair();

afterEach(() => {
  setLanguagePair(ORIGINAL_PAIR);
});

function makeEl(id = '', extra = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set();
  const el = {
    id,
    tagName: 'DIV',
    innerHTML: '',
    textContent: '',
    hidden: false,
    disabled: false,
    value: '',
    checked: false,
    className: '',
    dataset: { ...(extra.dataset || {}) },
    style: {},
    focused: false,
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (force) {
          classes.add(c);
        } else {
          classes.delete(c);
        }
      },
      contains: (c) => classes.has(c),
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      if (!listeners.has(type)) return;
      listeners.set(type, listeners.get(type).filter((f) => f !== fn));
    },
    clearListeners() {
      listeners.clear();
    },
    dispatch(type, event = {}) {
      const ev = {
        target: el,
        preventDefault() {},
        stopPropagation() {},
        ...event,
      };
      for (const fn of (listeners.get(type) || [])) fn(ev);
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    focus() {
      this.focused = true;
      if (globalThis.document) globalThis.document.activeElement = this;
    },
    blur() {
      this.focused = false;
    },
    closest() { return null; },
    contains(other) { return other === el; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    getBoundingClientRect: () => ({ left: 10, top: 10, right: 90, bottom: 30, width: 80, height: 20 }),
    remove() { this.removed = true; },
    ...extra,
  };
  return el;
}

async function waitFor(predicate, maxTicks = 50) {
  for (let i = 0; i < maxTicks; i += 1) {
    if (predicate()) return;
    await new Promise((resolve) => setImmediate(resolve));
  }
  assert.ok(predicate(), 'Timed out waiting for expected state');
}

describe('Wave 50A Part 1: Live due-queue continuation on practice summaries', () => {
  it('computes remaining due count from status in buildSummaryMetrics and renders #review-continue on practice summaries', () => {
    const practice = createPracticeMissedSession([{ card_id: 1, term: 'кни́га', gloss: 'book' }], { startedAt: 1000 });
    applyGradeTransition(practice, 'good');

    const withDue = buildSummaryMetrics(practice, { now: 3000, status: { due: 4, new_ready: 3 } });
    assert.equal(withDue.practice, true);
    assert.equal(withDue.remaining, 7);

    const htmlWithDue = reviewSummaryHtml({
      reviewed: withDue.reviewed,
      accuracy: withDue.accuracy,
      elapsed: '2s',
      missed: [],
      practice: true,
      remaining: withDue.remaining,
    });
    assert.match(htmlWithDue, /Practice complete/);
    assert.match(htmlWithDue, /Practice drill only — your spaced repetition schedule was not changed\./);
    assert.match(htmlWithDue, /id="review-continue"[^>]*>Review more \(7 remaining\)</);
    assert.match(htmlWithDue, /class="btn ghost" href="#\/library"/);

    const withoutDue = buildSummaryMetrics(practice, { now: 3000, status: { due: 0, new_ready: 0 } });
    assert.equal(withoutDue.remaining, 0);
    const htmlZero = reviewSummaryHtml({
      reviewed: withoutDue.reviewed,
      accuracy: withoutDue.accuracy,
      elapsed: '2s',
      missed: [],
      practice: true,
      remaining: 0,
    });
    assert.doesNotMatch(htmlZero, /id="review-continue"/);
    assert.match(htmlZero, /class="btn primary" href="#\/library"/);
  });

  it('refreshes live due counts on practice summary without stealing external focus and restarts scheduled review on continue', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const { viewReview } = await import('../../packages/ui/static/js/views/review.js');
    const { refreshDuePill, runRouteCleanups } = await import('../../packages/ui/static/js/lib/state.js');

    const view = makeEl('view');
    const stage = makeEl('review-stage');
    const navOutside = makeEl('nav-library');
    const undoBtn = makeEl('review-undo');
    const autoAudio = makeEl('review-auto-audio');
    const cardHear = makeEl('card-hear');
    const revealBtn = makeEl('review-reveal');
    const cardFace = makeEl('card-face');
    const cardAnswer = makeEl('card-answer');
    const cardGrades = makeEl('card-grades');
    const rateAgain = makeEl('rate-again', { dataset: { rating: 'again' } });
    const rateGood = makeEl('rate-good', { dataset: { rating: 'good' } });
    const practiceMissed = makeEl('review-practice-missed');
    const continueBtn = makeEl('review-continue');
    const dueBadge = makeEl('due-pill');

    const byId = new Map([
      ['#view', view],
      ['#reader-bar', makeEl('reader-bar')],
      ['#review-stage', stage],
      ['#review-undo', undoBtn],
      ['#review-auto-audio', autoAudio],
      ['#review-practice-badge', makeEl('review-practice-badge')],
      ['#review-count', makeEl('review-count')],
      ['#card-hear', cardHear],
      ['#review-reveal', revealBtn],
      ['#card-face', cardFace],
      ['#card-answer', cardAnswer],
      ['#card-grades', cardGrades],
      ['#review-practice-missed', practiceMissed],
      ['#review-continue', continueBtn],
      ['#due-pill', dueBadge],
      ['#live-polite', makeEl('live-polite')],
      ['#live-assertive', makeEl('live-assertive')],
      ['#toast-host', makeEl('toast-host')],
    ]);

    const resetStageListeners = () => {
      for (const el of [cardHear, revealBtn, cardFace, rateAgain, rateGood, practiceMissed, continueBtn]) {
        el.clearListeners();
      }
    };
    Object.defineProperty(stage, 'innerHTML', {
      get() { return this._html || ''; },
      set(v) { this._html = String(v); resetStageListeners(); },
    });
    stage.querySelector = (sel) => {
      if (sel === '#review-continue' && !stage.innerHTML.includes('id="review-continue"')) return null;
      if (sel === '#review-practice-missed' && !stage.innerHTML.includes('id="review-practice-missed"')) return null;
      return byId.get(sel) || null;
    };
    stage.querySelectorAll = (sel) => {
      if (sel === '[data-hear]') return [];
      return [];
    };
    stage.contains = (el) => el === stage || el === continueBtn || el === practiceMissed;

    view.querySelector = (sel) => byId.get(sel) || null;
    view.querySelectorAll = () => [];

    globalThis.document = {
      body: { classList: makeEl().classList, appendChild() {} },
      activeElement: null,
      querySelector: (sel) => {
        if (sel === '#review-continue' && !stage.innerHTML.includes('id="review-continue"')) return null;
        return byId.get(sel) || null;
      },
      querySelectorAll: (sel) => {
        if (sel === '#card-grades button') return [rateAgain, rateGood];
        return [];
      },
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: () => makeEl(),
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = {
      scrollX: 0,
      scrollY: 0,
      innerWidth: 1280,
      innerHeight: 800,
      dispatchEvent() {},
      speechSynthesis: { cancel() {} },
    };

    const requests = [];
    const statusQueue = [
      { due: 1, new_ready: 0, words: 10 }, // initial refreshDuePill
      { due: 2, new_ready: 0 }, // after scheduled grade 1
      { due: 1, new_ready: 0 }, // after scheduled grade 2
      { due: 1, new_ready: 0 }, // after scheduled grade 3
      { due: 1, new_ready: 0 }, // scheduled summary refresh
      { due: 4, new_ready: 2 }, // practice summary refresh (newly due cards!)
    ];
    let reviewLoads = 0;

    globalThis.fetch = async (url, opts = {}) => {
      const pathStr = String(url);
      requests.push({ path: pathStr, method: opts.method || 'GET' });
      if (pathStr.endsWith('/api/review')) {
        reviewLoads += 1;
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            cards: [
              { card_id: 101, term: 'кни́га', gloss: 'book', stage: 'learning' },
              { card_id: 102, term: 'до́м', gloss: 'house', stage: 'young' },
            ],
            due: 2,
            new_ready: 0,
            total_words: 10,
          }),
        };
      }
      if (pathStr.includes('/api/review/101') || pathStr.includes('/api/review/102')) {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({ review_id: 500 + requests.length, stage: 'learning', lapses: 1 }),
        };
      }
      if (pathStr.endsWith('/api/status')) {
        const next = statusQueue.length > 1 ? statusQueue.shift() : statusQueue[0];
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify(next),
        };
      }
      return { ok: true, status: 200, text: async () => '{}' };
    };

    try {
      await refreshDuePill();
      await viewReview();
      assert.equal(reviewLoads, 1);

      // Card 101: miss ("again") -> requeued at end
      revealBtn.dispatch('click');
      rateAgain.dispatch('click');
      await waitFor(() => stage.innerHTML.includes('до́м'));

      // Card 102: good
      revealBtn.dispatch('click');
      rateGood.dispatch('click');
      await waitFor(() => stage.innerHTML.includes('Relearning'));

      // Requeued Card 101: good -> scheduled summary
      revealBtn.dispatch('click');
      rateGood.dispatch('click');
      await waitFor(() => stage.innerHTML.includes('Session complete'));

      // Enter practice missed mode
      const reviewPostCountBeforePractice = requests.filter((r) => r.method === 'POST').length;
      practiceMissed.dispatch('click');

      // Complete practice drill -> initial practice summary renders synchronously, then
      // learner focuses navigation outside the summary stage before async refreshDuePill resolves.
      revealBtn.dispatch('click');
      rateGood.dispatch('click');
      navOutside.focus();

      // Practice rating must NOT POST to /api/review/:id
      const reviewPostCountAfterPractice = requests.filter((r) => r.method === 'POST').length;
      assert.equal(reviewPostCountAfterPractice, reviewPostCountBeforePractice);

      // Wait for async refreshDuePill() on practice summary to repaint with 6 remaining
      await waitFor(() => stage.innerHTML.includes('Review more (6 remaining)'));

      assert.match(stage.innerHTML, /Practice complete/);
      assert.match(stage.innerHTML, /Review more \(6 remaining\)/);
      // Focus outside stage must NOT be stolen by background repaint
      assert.equal(globalThis.document.activeElement, navOutside);

      // Clicking #review-continue loads a fresh scheduled review session
      continueBtn.dispatch('click');
      await waitFor(() => reviewLoads === 2);
      assert.equal(reviewLoads, 2);
    } finally {
      runRouteCleanups();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });
});

describe('Wave 50A Part 2: Unified inline reading-aid rendering across templates and Review toggles', () => {
  it('wraps Russian stress and Arabic tashkeel in mdInline/mdBlock while preserving escaping, markdown, and ruby', () => {
    const ruMd = mdInline('Use **кни́га** (*кни́ги*) and `чита́ть` <script>x</script> & "ok"', EN_RU);
    assert.match(ruMd, /<strong><span class="aid-inline aid-stress"[^>]*data-stripped="книга"[^>]*><span class="aid-inline-full">кни́га<\/span><span class="aid-inline-bare">книга<\/span><\/span><\/strong>/);
    assert.match(ruMd, /<em><span class="aid-inline aid-stress"[^>]*data-stripped="книги"/);
    assert.match(ruMd, /<code><span class="aid-inline aid-stress"[^>]*data-stripped="читать"/);
    assert.ok(ruMd.includes('&lt;script&gt;x&lt;/script&gt;'));
    assert.ok(!ruMd.includes('<script>'));
    assert.ok(!ruMd.includes('&amp;lt;'));
    assert.ok(!ruMd.includes('aria-hidden="true"'));

    const arMd = mdBlock('- **كِتَابٌ**: قَرَأَ الطَّالِبُ', EN_AR);
    assert.match(arMd, /<div class="li"><strong><span class="aid-inline aid-tashkeel"[^>]*data-stripped="كتاب"/);
    assert.match(arMd, /data-stripped=": قرأ الطالب"/);

    // Ruby markup is never double-wrapped even when an inline-aid pair is active
    const rubyOut = mdInline('{кни́га|kniga} и кни́га', EN_RU);
    assert.match(rubyOut, /<ruby class="aid-[^"]+">кни́га<rp>\(<\/rp><rt class="reading-aid">kniga<\/rt><rp>\)<\/rp><\/ruby>/);
    assert.equal((rubyOut.match(/class="aid-inline /g) || []).length, 1);
  });

  it('wraps Russian stress and Arabic tashkeel in dictionaryForm and highlightIn', () => {
    setLanguagePair(EN_RU);
    const ruForm = dictionaryForm({ term: 'чита́ю', lemma: 'чита́ть', pos: 'verb' });
    assert.match(ruForm, /infinitive <b[^>]*><span class="aid-inline aid-stress"[^>]*data-stripped="читать"/);

    const ruHi = highlightIn('Она́ чита́ет кни́гу.', 'кни́гу');
    assert.match(ruHi, /data-stripped="Она читает "/);
    assert.match(ruHi, /<b><span class="aid-inline aid-stress"[^>]*data-stripped="книгу"/);

    const ruUnmatched = highlightIn('Она́ чита́ет.', 'до́м');
    assert.match(ruUnmatched, /class="aid-inline aid-stress"[^>]*data-stripped="Она читает\."/);

    setLanguagePair(EN_AR);
    const arForm = dictionaryForm({ term: 'يَكْتُبُ', lemma: 'كَتَبَ', pos: 'verb' });
    assert.match(arForm, /<span class="aid-inline aid-tashkeel"[^>]*data-stripped="كتب"/);

    const arHi = highlightIn('قَرَأَ الطَّالِبُ كِتَابًا.', 'كِتَابًا');
    assert.match(arHi, /<bdi><b><span class="aid-inline aid-tashkeel"[^>]*data-stripped="كتابا"/);
    assert.match(arHi, /data-stripped="قرأ الطالب "/);
  });

  it('wraps #pop-term and displayed surface in #pop-sub through renderInlineAidHtml in lookup-popover.js', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const pop = makeEl('popover');
    const popTerm = makeEl('pop-term');
    const popSub = makeEl('pop-sub');
    const popBody = makeEl('pop-body');
    const popActions = makeEl('pop-actions');
    const byId = new Map([
      ['#popover', pop],
      ['#pop-term', popTerm],
      ['#pop-sub', popSub],
      ['#pop-body', popBody],
      ['#pop-actions', popActions],
      ['#pop-save', makeEl('pop-save')],
      ['#pop-say', makeEl('pop-say')],
      ['#pop-deep', makeEl('pop-deep')],
      ['#pop-explain', makeEl('pop-explain')],
      ['#live-polite', makeEl('live-polite')],
      ['#live-assertive', makeEl('live-assertive')],
      ['.topbar', makeEl('topbar', { getBoundingClientRect: () => ({ height: 60 }) })],
    ]);

    globalThis.document = {
      body: { classList: makeEl().classList, appendChild() {} },
      activeElement: null,
      querySelector: (sel) => byId.get(sel) || null,
      querySelectorAll: () => [],
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: () => makeEl(),
    };
    globalThis.window = { scrollX: 0, scrollY: 0, innerWidth: 1200, innerHeight: 800, dispatchEvent() {} };
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({
        lemma: 'кни́га',
        display: 'кни́гу',
        pos: 'noun',
        gloss: 'book',
        source: 'lexicon',
      }),
    });

    try {
      const anchor = makeEl('w1');
      const pending = lookupWord('кни́гу', 'Она́ чита́ет кни́гу.', 'ru-1', anchor, null, { pair: EN_RU });
      // Loading state immediately wraps #pop-term
      assert.match(popTerm.innerHTML, /class="aid-inline aid-stress"[^>]*data-stripped="книгу"/);
      await pending;

      // Painted Russian entry wraps both #pop-term (lemma) and #pop-sub (display)
      assert.match(popTerm.innerHTML, /class="aid-inline aid-stress"[^>]*data-stripped="книга"/);
      assert.match(popSub.innerHTML, /noun, as “<span[^>]*><span class="aid-inline aid-stress"[^>]*data-stripped="книгу"/);

      // Arabic entry wraps tashkeel in #pop-term and #pop-sub
      paintEntry(
        { lemma: 'كَتَبَ', display: 'يَكْتُبُ', pos: 'verb', gloss: 'write', source: 'lexicon' },
        { word: 'يَكْتُبُ', sentence: '', slug: 'ar-1', anchor, savedTerm: null, provisional: false, pair: EN_AR },
      );
      assert.match(popTerm.innerHTML, /class="aid-inline aid-tashkeel"[^>]*data-stripped="كتب"/);
      assert.match(popSub.innerHTML, /class="aid-inline aid-tashkeel"[^>]*data-stripped="يكتب"/);
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });

  it('wraps TOC links, recycled vocabulary examples, grammar notes, and deck context rows with inline aids', () => {
    const ruArticle = {
      slug: 'ru-lesson',
      blocks: [
        { kind: 'h', level: 2, spans: [{ text: 'Пе́рвая глава́' }] },
        { kind: 'h', level: 2, spans: [{ text: 'Втора́я глава́' }] },
      ],
      vocab: [{ term: 'кни́га', gloss: 'book', examples: ['Она́ чита́ет **кни́гу**.'] }],
      grammar: [{ title: 'Ударе́ние', example: 'Э́то кни́га.', explanation: 'Stress falls on **кни́га**.' }],
    };

    const tocHtml = renderToc(ruArticle, EN_RU);
    assert.match(tocHtml, /class="aid-inline aid-stress"[^>]*data-stripped="Первая глава"/);
    assert.match(tocHtml, /class="aid-inline aid-stress"[^>]*data-stripped="Вторая глава"/);

    const railHtml = renderRail(ruArticle, EN_RU);
    assert.match(railHtml, /data-stripped="Первая глава"/);
    assert.match(railHtml, /class="g vocab-example"[^>]*><span class="aid-inline aid-stress"[^>]*data-stripped="Она читает "/);
    assert.match(railHtml, /class="grammar-note"><strong[^>]*><span class="aid-inline aid-stress"[^>]*data-stripped="Ударение"/);

    setLanguagePair(EN_RU);
    const ruDeckRow = cardRowHtml({
      id: 1,
      term: 'кни́га',
      lemma: 'кни́га',
      gloss: 'book',
      context: 'Она́ чита́ет кни́гу.',
      stage: 'learning',
    });
    assert.match(ruDeckRow, /class="deck-context"[^>]*><span class="aid-inline aid-stress"[^>]*data-stripped="Она читает книгу\."/);

    setLanguagePair(EN_AR);
    const arDeckRow = cardRowHtml({
      id: 2,
      term: 'كِتَابٌ',
      lemma: 'كِتَابٌ',
      gloss: 'book',
      context: 'قَرَأَ الطَّالِبُ كِتَابًا.',
      stage: 'learning',
    });
    assert.match(arDeckRow, /class="deck-context"[^>]*><span class="aid-inline aid-tashkeel"[^>]*data-stripped="قرأ الطالب كتابا\."/);
  });

  it('wraps Review card fronts, cloze blanks, missed summaries, and binds reviewAidMode attributes + CSS rules', () => {
    setLanguagePair(EN_RU);
    const ruCard = {
      card_id: 11,
      term: 'кни́га',
      lemma: 'кни́га',
      gloss: 'book',
      context: 'Она́ чита́ет кни́гу.',
      stage: 'learning',
    };

    // Recognise in off mode
    const offHtml = buildCardStageHtml(ruCard, {
      isProduce: false, blank: null, langLabel: 'Russian', index: 0, total: 1, reviewAidMode: 'off',
    });
    assert.match(offHtml, /id="card-face"[^>]*data-review-aid-mode="off"[^>]*data-review-aid-hint="closed"[^>]*data-review-revealed="false"/);
    assert.match(offHtml, /<div class="prompt"[^>]*><span class="aid-inline aid-stress"[^>]*data-stripped="книга"/);
    assert.doesNotMatch(offHtml, /id="card-aid-hint-btn"/);

    // Recognise in hint mode shows hint button even with no reading/hanja/IPA chips
    const hintHtml = buildCardStageHtml(ruCard, {
      isProduce: false, blank: null, langLabel: 'Russian', index: 0, total: 1, reviewAidMode: 'hint',
    });
    assert.match(hintHtml, /data-review-aid-mode="hint"[^>]*data-review-aid-hint="closed"/);
    assert.match(hintHtml, /id="card-aid-hint-btn"[^>]*aria-expanded="false">Show reading hint</);
    assert.doesNotMatch(hintHtml, /id="card-aid-hint"/);

    // Recognise in show mode
    const showHtml = buildCardStageHtml(ruCard, {
      isProduce: false, blank: null, langLabel: 'Russian', index: 0, total: 1, reviewAidMode: 'show',
    });
    assert.match(showHtml, /data-review-aid-mode="show"/);
    assert.doesNotMatch(showHtml, /id="card-aid-hint-btn"/);

    // Produce cloze wraps around _____ and shows hint button in hint mode
    const produceHtml = buildCardStageHtml(ruCard, {
      isProduce: true,
      blank: { sentence: 'Она́ чита́ет _____.', kind: 'word', surface: 'кни́гу' },
      langLabel: 'Russian',
      index: 0,
      total: 1,
      reviewAidMode: 'hint',
    });
    assert.match(produceHtml, /data-review-aid-mode="hint"[^>]*data-review-aid-hint="closed"[^>]*data-review-revealed="false"/);
    assert.match(produceHtml, /data-stripped="Она читает ".*<span class="blank">_____<\/span>/);
    assert.match(produceHtml, /id="card-aid-hint-btn"/);

    // Filled cloze helper wraps both surrounding text and filled answer
    const filledHtml = renderClozeSentenceHtml('Она́ чита́ет _____.', 'кни́гу');
    assert.match(filledHtml, /data-stripped="Она читает "/);
    assert.match(filledHtml, /<span class="blank is-filled"><span class="aid-inline aid-stress"[^>]*data-stripped="книгу"/);

    // Missed words in reviewSummaryHtml wrap visible term while keeping full data-hear
    const summaryHtml = reviewSummaryHtml({
      reviewed: 1, accuracy: 0, elapsed: '5s', missed: [ruCard], practice: false, remaining: 0,
    });
    assert.match(summaryHtml, /data-hear="кни́га"><span class="aid-inline aid-stress"[^>]*data-stripped="книга"/);

    // Lemma fallback in highlightCardContext still works when context has inline marks
    const inflectedCard = {
      card_id: 12,
      term: 'кни́га',
      lemma: 'кни́га',
      context: 'Она́ чита́ет кни́гу.',
      stage: 'new',
    };
    const inflectedHtml = buildCardStageHtml(inflectedCard, {
      isProduce: false, blank: null, langLabel: 'Russian', index: 0, total: 1, reviewAidMode: 'show',
    });
    assert.match(inflectedHtml, /<b><span class="aid-inline aid-stress"[^>]*data-stripped="книгу"/);

    // Verify CSS rules exist in style.css
    const css = fs.readFileSync(path.join(ROOT, 'packages/ui/static/style.css'), 'utf8');
    assert.match(css, /\.card-face\[data-review-revealed="false"\]\[data-review-aid-mode="off"\] \.aid-inline \.aid-inline-full/);
    assert.match(css, /\.card-face\[data-review-revealed="false"\]\[data-review-aid-mode="hint"\]\[data-review-aid-hint="closed"\] \.aid-inline \.aid-inline-full/);
    assert.match(css, /\.card-face\[data-review-aid-mode="show"\] \.aid-inline \.aid-inline-full/);
    assert.match(css, /\.card-face\[data-review-aid-mode="hint"\]\[data-review-aid-hint="open"\] \.aid-inline \.aid-inline-full/);
    assert.match(css, /\.card-face\[data-review-revealed="true"\] \.aid-inline \.aid-inline-full/);
    assert.match(css, /\.card-face \.answer \.aid-inline \.aid-inline-full/);
  });

  it('toggles inline-only hint button and switches reviewAidMode on Produce cards without losing typed input', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const { viewReview } = await import('../../packages/ui/static/js/views/review.js');
    const { runRouteCleanups } = await import('../../packages/ui/static/js/lib/state.js');

    setLanguagePair(EN_RU);

    const view = makeEl('view');
    const stage = makeEl('review-stage');
    const modeRec = makeEl('mode-rec', { dataset: { mode: 'recognise' } });
    const modeProd = makeEl('mode-prod', { dataset: { mode: 'produce' } });
    const aidOff = makeEl('aid-off', { dataset: { aidMode: 'off' } });
    const aidHint = makeEl('aid-hint', { dataset: { aidMode: 'hint' } });
    const aidShow = makeEl('aid-show', { dataset: { aidMode: 'show' } });
    const cardFace = makeEl('card-face', { dataset: { reviewAidMode: 'hint', reviewAidHint: 'closed', reviewRevealed: 'false' } });
    const hintBtn = makeEl('card-aid-hint-btn');
    const revealBtn = makeEl('review-reveal');
    const clozeInput = makeEl('cloze-answer', {
      value: '',
      selectionStart: 0,
      selectionEnd: 0,
      setSelectionRange(s, e) { this.selectionStart = s; this.selectionEnd = e; },
    });
    const clozeCheck = makeEl('cloze-check');
    const producePrompt = makeEl('produce-prompt');
    const cardAnswer = makeEl('card-answer');
    const cardGrades = makeEl('card-grades');

    const byId = new Map([
      ['#view', view],
      ['#reader-bar', makeEl('reader-bar')],
      ['#review-stage', stage],
      ['#review-undo', makeEl('review-undo')],
      ['#review-auto-audio', makeEl('review-auto-audio')],
      ['#review-practice-badge', makeEl('review-practice-badge')],
      ['#review-count', makeEl('review-count')],
      ['#card-hear', makeEl('card-hear')],
      ['#card-context-hear', makeEl('card-context-hear')],
      ['#card-aid-hint-btn', hintBtn],
      ['#card-face', cardFace],
      ['#review-reveal', revealBtn],
      ['#cloze-answer', clozeInput],
      ['#cloze-check', clozeCheck],
      ['#produce-prompt', producePrompt],
      ['#card-answer', cardAnswer],
      ['#card-grades', cardGrades],
      ['#live-polite', makeEl('live-polite')],
      ['#live-assertive', makeEl('live-assertive')],
      ['#toast-host', makeEl('toast-host')],
    ]);

    Object.defineProperty(stage, 'innerHTML', {
      get() { return this._html || ''; },
      set(v) {
        this._html = String(v);
        const modeMatch = this._html.match(/data-review-aid-mode="([^"]+)"/);
        if (modeMatch) cardFace.dataset.reviewAidMode = modeMatch[1];
        cardFace.dataset.reviewAidHint = 'closed';
        cardFace.dataset.reviewRevealed = 'false';
        hintBtn.clearListeners();
        revealBtn.clearListeners();
        cardFace.clearListeners();
        clozeInput.clearListeners();
        clozeCheck.clearListeners();
      },
    });
    stage.querySelector = (sel) => byId.get(sel) || null;
    stage.querySelectorAll = () => [];
    view.querySelector = (sel) => byId.get(sel) || null;
    view.querySelectorAll = (sel) => {
      if (sel === '[data-mode]') return [modeRec, modeProd];
      if (sel === '[data-aid-mode]') return [aidOff, aidHint, aidShow];
      return [];
    };

    globalThis.document = {
      body: { classList: makeEl().classList, appendChild() {} },
      activeElement: null,
      querySelector: (sel) => {
        if (sel === '#card-aid-hint') return null; // inline-only card has no chips box
        return byId.get(sel) || null;
      },
      querySelectorAll: () => [],
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: () => makeEl(),
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = { scrollX: 0, scrollY: 0, innerWidth: 1200, innerHeight: 800, dispatchEvent() {} };
    globalThis.fetch = async (url) => {
      if (String(url).endsWith('/api/review')) {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            cards: [{ card_id: 201, term: 'кни́га', lemma: 'кни́га', gloss: 'book', context: 'Она́ чита́ет кни́гу.', stage: 'new' }],
            due: 1,
            new_ready: 0,
            total_words: 1,
          }),
        };
      }
      return { ok: true, status: 200, text: async () => '{}' };
    };

    try {
      await viewReview();

      // Switch to Hint mode in Recognise and click inline-only hint button
      aidHint.dispatch('click');
      assert.equal(cardFace.dataset.reviewAidMode, 'hint');
      assert.equal(cardFace.dataset.reviewAidHint, 'closed');

      hintBtn.dispatch('click');
      assert.equal(cardFace.dataset.reviewAidHint, 'open');
      assert.equal(hintBtn.getAttribute('aria-expanded'), 'true');
      assert.equal(hintBtn.textContent, 'Hide reading hint');

      hintBtn.dispatch('click');
      assert.equal(cardFace.dataset.reviewAidHint, 'closed');
      assert.equal(hintBtn.getAttribute('aria-expanded'), 'false');

      // Switch to Produce mode, type partial answer, then switch reviewAidMode -> input preserved!
      modeProd.dispatch('click');
      clozeInput.value = 'книг';
      clozeInput.dataset.userTyped = '1';

      aidOff.dispatch('click');
      assert.equal(cardFace.dataset.reviewAidMode, 'off');
      assert.equal(clozeInput.value, 'книг');

      aidShow.dispatch('click');
      assert.equal(cardFace.dataset.reviewAidMode, 'show');
      assert.equal(clozeInput.value, 'книг');

      // Revealing Produce card marks cardFace revealed and wraps filled cloze
      revealBtn.dispatch('click');
      assert.equal(cardFace.dataset.reviewRevealed, 'true');
      assert.match(producePrompt.innerHTML, /<span class="blank is-filled"><span class="aid-inline aid-stress"[^>]*data-stripped="книгу"/);
    } finally {
      runRouteCleanups();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });
});

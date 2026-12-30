import { describe, it, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import { renderJobCardHtml } from '../../packages/ui/static/js/lib/job-card.js';
import { subTabsHtml, reviewSummaryHtml } from '../../packages/ui/static/js/views/study-tabs.js';
import {
  normalizeProduceAnswer,
  evaluateProduceAnswer,
} from '../../packages/ui/static/js/views/review.js';
import { createPreflightRunner } from '../../packages/ui/static/js/modals/import-preflight.js';
import { resetCardsState } from '../../packages/ui/static/js/views/cards.js';
import { cancelSpeech } from '../../packages/ui/static/js/lib/speech.js';
import { paintEntry } from '../../packages/ui/static/js/components/lookup-popover.js';

describe('Wave 12C pure helpers and UX contracts', () => {
  beforeEach(() => {
    hydrateLanguage({
      active: 'en-es',
      pairs: [
        {
          id: 'en-es',
          base: { code: 'en', name: 'English' },
          target: { code: 'es', name: 'Spanish' },
        },
        {
          id: 'en-ja',
          base: { code: 'en', name: 'English' },
          target: { code: 'ja', name: 'Japanese' },
        },
      ],
    });
  });

  it('Spec 1: resetCardsState is exported and callable without throwing', () => {
    assert.equal(typeof resetCardsState, 'function');
    assert.doesNotThrow(() => resetCardsState());
  });

  it('Spec 3: cancelSpeech is exported from speech.js', () => {
    assert.equal(typeof cancelSpeech, 'function');
  });

  it('Spec 3: lookup popover preserves context_runs across provisional, standard, and Full entry save paths', async () => {
    const origFetch = globalThis.fetch;
    const origDocument = globalThis.document;
    const origWindow = globalThis.window;

    const makeEl = (extra = {}) => {
      const listeners = {};
      return {
        textContent: '',
        innerHTML: '',
        hidden: false,
        disabled: false,
        offsetWidth: 320,
        offsetHeight: 200,
        style: {},
        attrs: {},
        classList: { contains: () => false, add() {}, remove() {}, toggle() {} },
        setAttribute(k, v) { this.attrs[k] = String(v); },
        removeAttribute(k) { delete this.attrs[k]; },
        getBoundingClientRect() { return { left: 20, top: 80, bottom: 100, height: 20 }; },
        focus() {},
        contains() { return false; },
        addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
        click() { for (const fn of listeners.click || []) fn(); },
        ...extra,
      };
    };

    const dynamicButtons = {};
    const actionsEl = makeEl();
    Object.defineProperty(actionsEl, 'innerHTML', {
      get() { return this._html || ''; },
      set(html) {
        this._html = String(html || '');
        for (const key of Object.keys(dynamicButtons)) delete dynamicButtons[key];
        for (const id of ['pop-save', 'pop-say', 'pop-deep', 'pop-explain']) {
          if (this._html.includes(`id="${id}"`)) {
            dynamicButtons[`#${id}`] = makeEl({ id, disabled: this._html.includes(`id="${id}" disabled`) });
          }
        }
      },
    });

    const staticEls = {
      '#popover': makeEl({ hidden: false }),
      '#pop-term': makeEl(),
      '#pop-sub': makeEl(),
      '#pop-body': makeEl(),
      '#pop-actions': actionsEl,
      '#live-polite': makeEl(),
      '#live-assertive': makeEl(),
      '.topbar': makeEl({ getBoundingClientRect: () => ({ height: 64 }) }),
    };

    const lookupEl = (sel) => dynamicButtons[sel] || staticEls[sel] || null;
    globalThis.document = {
      body: { classList: { contains: () => false } },
      activeElement: null,
      querySelector: lookupEl,
      querySelectorAll: () => [],
      getElementById: (id) => lookupEl(`#${id}`),
      createElement: () => makeEl(),
    };
    globalThis.window = {
      scrollX: 0,
      scrollY: 0,
      innerWidth: 1280,
      innerHeight: 800,
      dispatchEvent() {},
    };

    const jsonRes = (payload) => ({
      ok: true,
      status: 200,
      text: async () => JSON.stringify(payload),
    });

    const savedBodies = [];
    let deepLookupCalls = 0;
    globalThis.fetch = async (url, opts = {}) => {
      const path = String(url);
      if (path.endsWith('/api/word/save')) {
        savedBodies.push(JSON.parse(opts.body));
        return jsonRes({ id: savedBodies.length, total: savedBodies.length });
      }
      if (path.endsWith('/api/word/lookup')) {
        const req = JSON.parse(opts.body);
        if (req.deep) deepLookupCalls += 1;
        return jsonRes({ term: 'casa', lemma: 'casa', gloss: 'house', model: 'mock-tutor' });
      }
      return jsonRes({ due: 1, new_ready: 0 });
    };

    const runs = [
      { role: 'base', text: 'The old ' },
      { role: 'target', text: 'casa' },
      { role: 'base', text: ' stood nearby.' },
    ];
    const anchor = makeEl();
    const baseCtx = {
      word: 'casa',
      sentence: 'The old casa stood nearby.',
      slug: 'sample-article',
      anchor,
      savedTerm: new Set(),
      contextRuns: runs,
    };

    try {
      // 1. Provisional local entry save
      paintEntry({ term: 'casa', lemma: 'casa', gloss: 'house' }, { ...baseCtx, savedTerm: new Set(), provisional: true });
      dynamicButtons['#pop-save'].click();
      await new Promise((r) => setTimeout(r, 0));

      // 2. Non-provisional corpus entry save
      paintEntry({ term: 'casa', lemma: 'casa', gloss: 'house' }, { ...baseCtx, savedTerm: new Set(), provisional: false });
      dynamicButtons['#pop-save'].click();
      await new Promise((r) => setTimeout(r, 0));

      // 3. Full entry (#pop-deep) -> deep lookupWord -> save
      paintEntry({ term: 'casa', lemma: 'casa', gloss: 'house' }, { ...baseCtx, savedTerm: new Set(), provisional: false });
      assert.ok(dynamicButtons['#pop-deep'], 'corpus entry renders #pop-deep button');
      dynamicButtons['#pop-deep'].click();
      await new Promise((r) => setTimeout(r, 20));
      assert.equal(deepLookupCalls, 1, '#pop-deep triggers deep /api/word/lookup');
      dynamicButtons['#pop-save'].click();
      await new Promise((r) => setTimeout(r, 0));

      assert.equal(savedBodies.length, 3, 'all three save paths should post /api/word/save');
      for (const [idx, body] of savedBodies.entries()) {
        assert.deepEqual(body.context_runs, runs, `save path #${idx + 1} must include context_runs`);
      }
    } finally {
      globalThis.fetch = origFetch;
      globalThis.document = origDocument;
      globalThis.window = origWindow;
    }
  });

  it('Spec 4: normalizeProduceAnswer strips outer punctuation and collapses spaces', () => {
    assert.equal(normalizeProduceAnswer('  ¡Buenos   días!  '), 'buenos días');
    assert.equal(normalizeProduceAnswer('...?!'), '');
    assert.equal(normalizeProduceAnswer('  café,  '), 'café');
  });

  it('Spec 4: evaluateProduceAnswer handles exact, reading, close, diff, and punctuation-only', () => {
    const card = { term: 'Buenos días', reading: 'buenos dias' };
    assert.equal(evaluateProduceAnswer('¡buenos   días!', card).kind, 'exact');
    assert.equal(evaluateProduceAnswer('buenos dias', card).kind, 'reading');
    assert.equal(evaluateProduceAnswer('...', card).kind, 'empty');
    assert.equal(evaluateProduceAnswer('buenos día', card).kind, 'diff');
    assert.equal(evaluateProduceAnswer('completely different', card).kind, 'diff');

    const accentCard = { term: 'café' };
    assert.equal(evaluateProduceAnswer('cafe', accentCard).kind, 'close');

    const jaCard = { term: '食べる', reading: 'たべる' };
    assert.equal(evaluateProduceAnswer('たべる。', jaCard).kind, 'reading');
  });

  it('Spec 4: subTabsHtml always renders #sub-tab-due-count and hides it at zero', () => {
    const htmlZero = subTabsHtml('review', { dueCount: 0 });
    assert.match(htmlZero, /id="sub-tab-due-count"[^>]*hidden/);

    const htmlDue = subTabsHtml('review', { dueCount: 7 });
    assert.match(htmlDue, /id="sub-tab-due-count"/);
    assert.doesNotMatch(htmlDue, /id="sub-tab-due-count"[^>]*hidden/);
    assert.match(htmlDue, />7</);
  });

  it('Spec 4: reviewSummaryHtml renders continuation CTA only when due cards remain', () => {
    const htmlMore = reviewSummaryHtml({
      reviewed: 20,
      accuracy: 85,
      elapsed: '1m 20s',
      missed: [],
      practice: false,
      remaining: 14,
    });
    assert.match(htmlMore, /id="review-continue"/);
    assert.match(htmlMore, /Review more \(14 remaining\)/);

    const htmlZero = reviewSummaryHtml({
      reviewed: 5,
      accuracy: 100,
      elapsed: '22s',
      missed: [],
      practice: false,
      remaining: 0,
    });
    assert.doesNotMatch(htmlZero, /id="review-continue"/);

    const htmlPractice = reviewSummaryHtml({
      reviewed: 5,
      accuracy: 100,
      elapsed: '22s',
      missed: [],
      practice: true,
      remaining: 10,
    });
    assert.match(htmlPractice, /id="review-continue"/);
    assert.match(htmlPractice, /Review more \(10 remaining\)/);
    assert.match(htmlPractice, /Practice drill only/);

    const htmlPracticeZero = reviewSummaryHtml({
      reviewed: 5,
      accuracy: 100,
      elapsed: '22s',
      missed: [],
      practice: true,
      remaining: 0,
    });
    assert.doesNotMatch(htmlPracticeZero, /id="review-continue"/);
    assert.match(htmlPracticeZero, /class="btn primary" href="#\/library"/);
  });

  it('Spec 5: renderJobCardHtml enables Retry when retry_params has html', () => {
    const html = renderJobCardHtml({
      id: 'job-html-1',
      title: 'Captured page',
      status: 'failed',
      error: 'Temporary rate limit',
      retryable: true,
      retry_params: { html: '<article><p>Hello</p></article>', language_pair: 'en-es' },
    });
    assert.match(html, /data-job-retry="job-html-1"/);
  });

  it('Spec 5: createPreflightRunner cancels in-flight requests and ignores stale results', async () => {
    const aborts = [];
    const origFetch = globalThis.fetch;
    const origDocument = globalThis.document;

    const makeEl = (extra = {}) => ({
      value: '',
      textContent: '',
      innerHTML: '',
      hidden: false,
      disabled: false,
      attrs: {},
      setAttribute(k, v) { this.attrs[k] = String(v); },
      removeAttribute(k) { delete this.attrs[k]; },
      classList: { toggle() {}, add() {}, remove() {} },
      ...extra,
    });
    const els = {
      '#import-text': makeEl({ value: 'A sample pasted article text.' }),
      '#import-url': makeEl({ value: '' }),
      '#import-url-error': makeEl(),
      '#import-text-error': makeEl(),
      '#import-paste-preview-btn': makeEl({ textContent: 'Preview' }),
      '#import-go': makeEl(),
      '#import-paste-preflight': makeEl(),
      '#import-source-url': makeEl(),
      '#import-title': makeEl(),
    };
    globalThis.document = {
      querySelector: (sel) => els[sel] || null,
      getElementById: (id) => els[`#${id}`] || null,
    };
    globalThis.fetch = (_url, opts = {}) => new Promise((_resolve, reject) => {
      if (opts.signal) {
        opts.signal.addEventListener('abort', () => {
          aborts.push(true);
          const err = new Error('Aborted');
          err.name = 'AbortError';
          reject(err);
        });
      }
    });

    try {
      const preflightState = { inFlight: false, key: '', data: null };
      const run = createPreflightRunner({
        preflightState,
        applyImportMode: () => {},
        resetSubmitButton: () => {},
        isFileBlocked: () => false,
      });

      const p1 = run('paste');
      const p2 = run('paste');
      assert.equal(aborts.length, 1, 'second run aborts first request');

      run.cancel();
      assert.equal(aborts.length, 2, 'cancel aborts active request');
      assert.equal(preflightState.inFlight, false);

      await Promise.allSettled([p1, p2]);
    } finally {
      globalThis.fetch = origFetch;
      globalThis.document = origDocument;
    }
  });
});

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
    assert.doesNotMatch(htmlPractice, /id="review-continue"/);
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

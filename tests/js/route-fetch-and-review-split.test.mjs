import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

import { createRouteFetchGuard, isAbortError } from '../../packages/ui/static/js/lib/route-fetch.js';
import { runRouteCleanups } from '../../packages/ui/static/js/lib/state.js';
import {
  evaluateProduceAnswer,
  foldLatinProduceReading,
  foldProduceForCompare,
  katakanaToHiragana,
  normalizeProduceAnswer,
} from '../../packages/ui/static/js/views/review/produce-grading.js';
import {
  applyGradeTransition,
  applyUndoTransition,
  buildSummaryMetrics,
  createPracticeMissedSession,
  createSession,
  finalizePendingRequeue,
  getCurrentCard,
  getRemainingCount,
  isSessionComplete,
  remainingDueCount,
} from '../../packages/ui/static/js/views/review/session-state.js';
import { viewStats } from '../../packages/ui/static/js/views/stats.js';
import { invalidateLibraryCache, viewLibrary } from '../../packages/ui/static/js/views/library.js';
import { defaultFocusItemHtml, isAdaptiveRubyActive } from '../../packages/ui/static/js/views/reader/prose-renderer.js';

function makeStubEl(id = '') {
  const attrs = new Map();
  return {
    id,
    hidden: false,
    className: '',
    innerHTML: '',
    textContent: '',
    dataset: {},
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => attrs.get(k) ?? null,
    removeAttribute: (k) => attrs.delete(k),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: () => {},
    removeEventListener: () => {},
  };
}

describe('lib/route-fetch.js', () => {
  it('detects AbortError cleanly', () => {
    const abortErr = new Error('Aborted');
    abortErr.name = 'AbortError';
    assert.equal(isAbortError(abortErr), true);
    assert.equal(isAbortError(new Error('Network error')), false);
    assert.equal(isAbortError(null), false);
  });

  it('aborts prior request on re-entry, suppresses AbortError, and protects aria-busy on stale completion', async () => {
    const guard = createRouteFetchGuard();
    const busyEl = makeStubEl('view');
    const signals = [];
    const resolvers = [];

    const first = guard.run(
      ({ signal }) => new Promise((resolve) => {
        signals.push(signal);
        resolvers.push(resolve);
      }),
      { busyEl, registerCleanup: true },
    );
    assert.equal(busyEl.getAttribute('aria-busy'), 'true');
    assert.equal(signals[0].aborted, false);

    // Second request supersedes the first
    const second = guard.run(
      ({ signal }) => new Promise((resolve) => {
        signals.push(signal);
        resolvers.push(resolve);
      }),
      { busyEl, registerCleanup: true },
    );
    assert.equal(signals[0].aborted, true);
    assert.equal(signals[1].aborted, false);
    assert.equal(busyEl.getAttribute('aria-busy'), 'true');

    // Stale first request resolves late — must not clear aria-busy
    resolvers[0]({ stale: true });
    const firstResult = await first;
    assert.equal(firstResult.aborted, true);
    assert.equal(firstResult.stale, true);
    assert.equal(busyEl.getAttribute('aria-busy'), 'true');

    // Current second request resolves — clears aria-busy
    resolvers[1]({ ok: true });
    const secondResult = await second;
    assert.equal(secondResult.aborted, false);
    assert.deepEqual(secondResult.value, { ok: true });
    assert.equal(busyEl.getAttribute('aria-busy'), 'false');

    runRouteCleanups();
  });

  it('runs onCleanup once on route exit, routes errors to onError, and rethrows when onError is absent', async () => {
    const guard = createRouteFetchGuard();
    const busyEl = makeStubEl('view');
    let cleanups = 0;

    const pending = guard.run(
      ({ signal }) => new Promise((_resolve, reject) => {
        signal.addEventListener('abort', () => {
          const err = new Error('Aborted');
          err.name = 'AbortError';
          reject(err);
        });
      }),
      { busyEl, registerCleanup: true, onCleanup: () => { cleanups += 1; } },
    );

    // Simulate new route taking over aria-busy="true" right as cleanup runs
    runRouteCleanups();
    busyEl.setAttribute('aria-busy', 'true');
    const abortedRes = await pending;
    assert.equal(abortedRes.aborted, true);
    assert.equal(cleanups, 1);
    assert.equal(busyEl.getAttribute('aria-busy'), 'true');

    // Non-abort error with onError callback
    let capturedErr = null;
    const handled = await guard.run(
      async () => { throw new Error('boom'); },
      { busyEl, onError: (err) => { capturedErr = err; } },
    );
    assert.equal(handled.aborted, false);
    assert.equal(capturedErr?.message, 'boom');
    assert.equal(busyEl.getAttribute('aria-busy'), 'false');

    // Non-abort error without onError rethrows and clears aria-busy
    await assert.rejects(
      () => guard.run(async () => { throw new Error('fatal'); }, { busyEl }),
      /fatal/,
    );
    assert.equal(busyEl.getAttribute('aria-busy'), 'false');
  });
});

describe('viewStats and initial viewLibrary route-fetch abort guards', () => {
  it('aborts in-flight viewStats fetch on route cleanup and preserves #view and aria-busy when stale response resolves', async () => {
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;

    const viewEl = makeStubEl('view');
    const readerBar = makeStubEl('reader-bar');
    const livePolite = makeStubEl('live-polite');

    globalThis.document = {
      body: { classList: { contains: () => false, remove: () => {}, add: () => {} }, appendChild: () => {} },
      createElement: () => makeStubEl(),
      querySelector: (sel) => ({
        '#view': viewEl,
        '#reader-bar': readerBar,
        '#live-polite': livePolite,
      }[sel] || null),
      querySelectorAll: () => [],
      getElementById: () => null,
    };

    let capturedSignal = null;
    let resolveFetch;
    globalThis.fetch = (_url, opts = {}) => {
      capturedSignal = opts.signal;
      return new Promise((resolve) => { resolveFetch = resolve; });
    };

    try {
      const pending = viewStats();
      assert.ok(capturedSignal, 'viewStats must pass an AbortSignal to fetch');
      assert.equal(capturedSignal.aborted, false);
      assert.equal(viewEl.getAttribute('aria-busy'), 'true');

      // Navigate away to another route that is still loading
      runRouteCleanups();
      assert.equal(capturedSignal.aborted, true, 'runRouteCleanups() must abort /api/stats fetch');

      viewEl.innerHTML = '<div id="new-route">Reader Loading…</div>';
      viewEl.setAttribute('aria-busy', 'true');

      // Late stale response resolves despite abort
      resolveFetch({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          articles_finished: 3,
          articles_total: 10,
          words_saved: 42,
          stages: { new: 10, learning: 10, young: 10, mature: 12 },
        }),
      });
      await pending;

      assert.equal(viewEl.innerHTML, '<div id="new-route">Reader Loading…</div>');
      assert.equal(viewEl.getAttribute('aria-busy'), 'true');
    } finally {
      runRouteCleanups();
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
    }
  });

  it('aborts initial viewLibrary fetch on route cleanup and preserves #view and aria-busy when stale response resolves', async () => {
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;
    const prevLoc = globalThis.location;

    const viewEl = makeStubEl('view');
    const readerBar = makeStubEl('reader-bar');
    const livePolite = makeStubEl('live-polite');

    globalThis.document = {
      body: { classList: { contains: () => false, remove: () => {}, add: () => {} }, appendChild: () => {} },
      createElement: () => makeStubEl(),
      querySelector: (sel) => ({
        '#view': viewEl,
        '#reader-bar': readerBar,
        '#live-polite': livePolite,
      }[sel] || null),
      querySelectorAll: () => [],
      getElementById: () => null,
    };
    globalThis.location = { hash: '#/library' };

    let capturedSignal = null;
    let resolveFetch;
    globalThis.fetch = (_url, opts = {}) => {
      capturedSignal = opts.signal;
      return new Promise((resolve) => { resolveFetch = resolve; });
    };

    try {
      invalidateLibraryCache();
      const pending = viewLibrary();
      assert.ok(capturedSignal, 'initial viewLibrary must pass an AbortSignal to fetch');
      assert.equal(capturedSignal.aborted, false);
      assert.equal(viewEl.getAttribute('aria-busy'), 'true');

      // Navigate away before /api/library resolves
      globalThis.location.hash = '#/review';
      runRouteCleanups();
      assert.equal(capturedSignal.aborted, true, 'runRouteCleanups() must abort initial /api/library fetch');

      viewEl.innerHTML = '<div id="review-loading">Review Loading…</div>';
      viewEl.setAttribute('aria-busy', 'true');

      // Stale response resolves after route exit
      resolveFetch({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          articles: [{ slug: 'late-article', title: 'Late Article', stats: {} }],
          words: 5,
        }),
      });
      await pending;

      assert.equal(viewEl.innerHTML, '<div id="review-loading">Review Loading…</div>');
      assert.equal(viewEl.getAttribute('aria-busy'), 'true');
    } finally {
      invalidateLibraryCache();
      runRouteCleanups();
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
      globalThis.location = prevLoc;
    }
  });
});

describe('views/review/produce-grading.js (pure, zero DOM stubs)', () => {
  const ES_PAIR = { target: { code: 'es', script: 'latin' } };
  const JA_PAIR = { target: { code: 'ja', script: 'kana' } };
  const ZH_PAIR = { target: { code: 'zh', script: 'cjk' } };

  it('runs without document or window globals', () => {
    assert.equal(typeof globalThis.document, 'undefined');
    assert.equal(typeof globalThis.window, 'undefined');
  });

  it('normalizes produce answers across Unicode, apostrophes, punctuation, and whitespace', () => {
    assert.equal(normalizeProduceAnswer('  ¡L’eau!  '), "l'eau");
    assert.equal(normalizeProduceAnswer('  Ｆｏｏ   Ｂａｒ. '), 'foo bar');
    assert.equal(normalizeProduceAnswer('   ...   '), '');
    assert.equal(normalizeProduceAnswer(null), '');
  });

  it('converts katakana to hiragana while preserving dakuten and non-kana text', () => {
    assert.equal(katakanaToHiragana('イチバ'), 'いちば');
    assert.equal(katakanaToHiragana('ガッコウ'), 'がっこう');
    assert.equal(katakanaToHiragana('市場abc'), '市場abc');
  });

  it('folds Latin produce readings with optional tone-digit and space stripping', () => {
    assert.equal(foldLatinProduceReading('shì chǎng', { stripSpaces: true }), 'shichang');
    assert.equal(foldLatinProduceReading('shi4 chang3', { stripSpaces: true, stripToneDigits: true }), 'shichang');
    assert.equal(foldLatinProduceReading('café'), 'cafe');
  });

  it('evaluates empty, exact, reading, close, and diff answers across scripts', () => {
    const esCard = { term: 'café', lemma: 'cafés', reading: '' };
    assert.deepEqual(evaluateProduceAnswer('   ', esCard, ES_PAIR), { kind: 'empty' });
    assert.deepEqual(evaluateProduceAnswer('CAFÉ!', esCard, ES_PAIR), { kind: 'exact' });
    assert.deepEqual(evaluateProduceAnswer('cafés', esCard, ES_PAIR), { kind: 'exact' });
    assert.deepEqual(evaluateProduceAnswer('cafe', esCard, ES_PAIR), { kind: 'close' });
    assert.deepEqual(evaluateProduceAnswer('agua', esCard, ES_PAIR), { kind: 'diff' });

    const jaCard = { term: '市場', reading: 'いちば' };
    assert.deepEqual(evaluateProduceAnswer('市場', jaCard, JA_PAIR), { kind: 'exact' });
    assert.deepEqual(evaluateProduceAnswer('いちば', jaCard, JA_PAIR), { kind: 'reading' });
    assert.deepEqual(evaluateProduceAnswer('イチバ', jaCard, JA_PAIR), { kind: 'reading' });
    assert.deepEqual(evaluateProduceAnswer('いち ば', jaCard, JA_PAIR), { kind: 'reading' });

    const zhCard = { term: '市场', reading: 'shì chǎng' };
    assert.deepEqual(evaluateProduceAnswer('shichang', zhCard, ZH_PAIR), { kind: 'reading' });
    assert.deepEqual(evaluateProduceAnswer('shi4chang3', zhCard, ZH_PAIR), { kind: 'reading' });
    assert.equal(foldProduceForCompare('市 场', ZH_PAIR), '市场');
  });

  it('accepts exact and accent-folded matches against expectedSurface while keeping term, lemma, and reading valid', () => {
    const verbCard = { term: 'hablar', lemma: 'hablar', reading: '' };
    assert.deepEqual(
      evaluateProduceAnswer('habló', verbCard, ES_PAIR, { expectedSurface: 'habló' }),
      { kind: 'exact' },
    );
    assert.deepEqual(
      evaluateProduceAnswer('hablo', verbCard, ES_PAIR, { expectedSurface: 'habló' }),
      { kind: 'close' },
    );
    assert.deepEqual(
      evaluateProduceAnswer('hablar', verbCard, ES_PAIR, { expectedSurface: 'habló' }),
      { kind: 'exact' },
    );
    assert.deepEqual(
      evaluateProduceAnswer('comió', verbCard, ES_PAIR, { expectedSurface: 'habló' }),
      { kind: 'diff' },
    );

    const irregCard = { term: 'volver', lemma: 'volver', reading: '' };
    assert.deepEqual(
      evaluateProduceAnswer('vuelve', irregCard, ES_PAIR, { expectedSurface: 'vuelve' }),
      { kind: 'exact' },
    );
    assert.deepEqual(
      evaluateProduceAnswer('vuelve', irregCard, ES_PAIR, 'vuelve'),
      { kind: 'exact' },
    );
  });
});

describe('views/review/session-state.js (pure, zero DOM stubs)', () => {
  it('runs without document or window globals', () => {
    assert.equal(typeof globalThis.document, 'undefined');
    assert.equal(typeof globalThis.window, 'undefined');
  });

  it('tracks queue advancement, missed requeue offsets, and summary metrics', () => {
    const cards = [
      { card_id: 1, term: 'uno', lapses: 0 },
      { card_id: 2, term: 'dos', lapses: 0 },
      { card_id: 3, term: 'tres', lapses: 0 },
      { card_id: 4, term: 'cuatro', lapses: 0 },
      { card_id: 5, term: 'cinco', lapses: 0 },
    ];
    const s = createSession(cards, { startedAt: 1000 });
    assert.equal(getCurrentCard(s).card_id, 1);
    assert.equal(getRemainingCount(s), 5);
    assert.equal(isSessionComplete(s), false);

    // Grade card 1 as 'again' with 4 remaining -> requeued at index 0 + 1 + 4 = 5
    const t1 = applyGradeTransition(s, 'again', { review_id: 101, stage: 'learning', lapses: 1, leech: false });
    assert.equal(t1.applied, true);
    assert.equal(t1.needsRequeuePause, false);
    assert.equal(t1.requeuedAt, 5);
    assert.equal(s.index, 1);
    assert.equal(s.reviewedCount, 1);
    assert.equal(s.againCount, 1);
    assert.equal(s.missedMap.has(1), true);
    assert.equal(s.queue[5].card_id, 1);
    assert.equal(s.queue[5]._relearning, true);
    assert.equal(s.lastAction.reviewId, 101);

    // Grade card 2 as 'good'
    const t2 = applyGradeTransition(s, 'good', { review_id: 102 });
    assert.equal(t2.wasRequeued, false);
    assert.equal(s.index, 2);
    assert.equal(s.reviewedCount, 2);
    assert.equal(s.againCount, 1);

    const summary = buildSummaryMetrics(s, { now: 6000, status: { due: 3, new_ready: 2 } });
    assert.equal(summary.reviewed, 2);
    assert.equal(summary.accuracy, 50);
    assert.equal(summary.elapsedMs, 5000);
    assert.equal(summary.missed.length, 1);
    assert.equal(summary.missed[0].card_id, 1);
    assert.equal(summary.remaining, 5);
    assert.equal(remainingDueCount({ due: -2, new_ready: 0 }), 0);
  });

  it('handles single-card requeue pause, finalizePendingRequeue, and undo restoration', () => {
    const s = createSession([{ card_id: 9, term: 'nueve', stage: 'young', lapses: 2 }], { startedAt: 2000 });

    // Miss the only card -> requeue_pause
    const t = applyGradeTransition(s, 'again', { review_id: 201, stage: 'learning', lapses: 3 });
    assert.equal(t.needsRequeuePause, true);
    assert.equal(s.phase, 'requeue_pause');
    assert.equal(s.index, 0);
    assert.equal(s.queue.length, 2);

    // Undo restores original card, removes requeued duplicate, clears missedMap
    const undone = applyUndoTransition(s, s.lastAction, { card_id: 9, term: 'nueve', stage: 'young', lapses: 2 });
    assert.equal(undone, true);
    assert.equal(s.phase, 'idle');
    assert.equal(s.index, 0);
    assert.equal(s.queue.length, 1);
    assert.equal(s.reviewedCount, 0);
    assert.equal(s.againCount, 0);
    assert.equal(s.missedMap.size, 0);
    assert.equal(s.lastAction, null);

    // Miss again and finalize pause
    applyGradeTransition(s, 'again', { review_id: 202 });
    assert.equal(finalizePendingRequeue(s), true);
    assert.equal(finalizePendingRequeue(s), false);
    assert.equal(s.phase, 'idle');
    assert.equal(s.index, 1);
    assert.equal(getCurrentCard(s)._relearning, true);
  });

  it('supports practice missed sessions with live remaining count and local undo', () => {
    const practice = createPracticeMissedSession([{ card_id: 7, term: 'siete' }], { startedAt: 500 });
    assert.equal(practice.practice, true);
    assert.equal(practice.queue[0]._relearning, true);

    const t = applyGradeTransition(practice, 'good');
    assert.equal(t.applied, true);
    assert.equal(practice.lastAction.practice, true);
    assert.equal(isSessionComplete(practice), true);

    const metrics = buildSummaryMetrics(practice, { now: 1500, status: { due: 10, new_ready: 5 } });
    assert.equal(metrics.practice, true);
    assert.equal(metrics.remaining, 15);
    assert.equal(metrics.accuracy, 100);

    const emptyMetrics = buildSummaryMetrics(practice, { now: 1500, status: { due: 0, new_ready: 0 } });
    assert.equal(emptyMetrics.practice, true);
    assert.equal(emptyMetrics.remaining, 0);

    applyUndoTransition(practice, practice.lastAction);
    assert.equal(practice.index, 0);
    assert.equal(practice.reviewedCount, 0);
  });

  it('preserves hydrated context and context_runs from action.card when restored omits them on undo', () => {
    const runs = [
      { role: 'base', text: 'We visited' },
      { role: 'target', text: 'el mercado.' },
    ];
    const s = createSession([
      {
        card_id: 42,
        term: 'el mercado',
        context: 'We visited el mercado.',
        context_runs: runs,
      },
    ], { startedAt: 3000 });

    applyGradeTransition(s, 'good', { review_id: 901 });
    assert.equal(s.index, 1);

    // Server returns raw card without context or context_runs -> keep hydrated fields from action.card.
    const undone = applyUndoTransition(s, s.lastAction, {
      card_id: 42,
      term: 'el mercado',
      context: null,
      context_runs: null,
    });
    assert.equal(undone, true);
    assert.equal(s.queue[0].context, 'We visited el mercado.');
    assert.deepEqual(s.queue[0].context_runs, runs);

    // When server returns explicit restored context & runs, prefer server values.
    applyGradeTransition(s, 'good', { review_id: 902 });
    const serverRuns = [{ role: 'target', text: 'El mercado abre pronto.' }];
    applyUndoTransition(s, s.lastAction, {
      card_id: 42,
      term: 'el mercado',
      context: 'El mercado abre pronto.',
      context_runs: serverRuns,
    });
    assert.equal(s.queue[0].context, 'El mercado abre pronto.');
    assert.deepEqual(s.queue[0].context_runs, serverRuns);

    // When server returns a different edited context with null runs, do NOT copy stale action runs.
    applyGradeTransition(s, 'good', { review_id: 903 });
    applyUndoTransition(s, s.lastAction, {
      card_id: 42,
      term: 'el mercado',
      context: 'Mi propia frase editada.',
      context_runs: null,
    });
    assert.equal(s.queue[0].context, 'Mi propia frase editada.');
    assert.equal(s.queue[0].context_runs, null);
  });
});

describe('Static module and helper deduplication contracts', () => {
  it('reuses exported prose-renderer helpers and removes duplicate helpers from views/reader.js', () => {
    const readerSrc = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/views/reader.js'), 'utf8');
    assert.doesNotMatch(readerSrc, /\bfunction\s+renderFocusVocabItem\b/);
    assert.doesNotMatch(readerSrc, /\bfunction\s+isAdaptiveRubyKindActive\b/);
    assert.match(readerSrc, /\bdefaultFocusItemHtml\b/);
    assert.match(readerSrc, /\bisAdaptiveRubyActive\b/);
    assert.equal(typeof defaultFocusItemHtml, 'function');
    assert.equal(typeof isAdaptiveRubyActive, 'function');
  });

  it('uses lib/route-fetch.js across all five top-level views', () => {
    for (const rel of [
      'packages/ui/static/js/views/reader.js',
      'packages/ui/static/js/views/review.js',
      'packages/ui/static/js/views/cards.js',
      'packages/ui/static/js/views/stats.js',
      'packages/ui/static/js/views/library.js',
    ]) {
      const src = fs.readFileSync(path.join(ROOT, rel), 'utf8');
      assert.match(src, /from '\.\.\/lib\/route-fetch\.js'/, `${rel} must import from ../lib/route-fetch.js`);
    }
  });
});

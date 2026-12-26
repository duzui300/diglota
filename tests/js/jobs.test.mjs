import { describe, it, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

import {
  SNAPSHOT_TIMEOUT_MS,
  classifyJobTransition,
  collectFinishedJobIds,
  formatJobSettlementMessage,
  isActiveJobStatus,
  isSettledJobStatus,
  jobState,
  renderActivity,
  renderJobDetail,
  targetLabelForJob,
} from '../../packages/ui/static/js/components/jobs.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import {
  canRetryJob,
  computeJobPercent,
  formatJobStepText,
  patchActiveJobCard,
  renderJobCardHtml,
} from '../../packages/ui/static/js/lib/job-card.js';

describe('jobs.js pure helpers', () => {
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

  it('resolves targetLabelForJob from result.language_pair, job.language_pair, or active target', () => {
    assert.equal(targetLabelForJob({ result: { language_pair: 'en-ja' } }), 'Japanese');
    assert.equal(targetLabelForJob({ language_pair: 'en-ja' }), 'Japanese');
    assert.equal(targetLabelForJob({ language_pair: 'en-es' }), 'Spanish');
    assert.equal(targetLabelForJob({ language_pair: 'unknown-pair' }), 'Spanish');
    assert.equal(targetLabelForJob(null), 'Spanish');
  });

  it('classifies active and settled job statuses accurately', () => {
    assert.equal(isActiveJobStatus('queued'), true);
    assert.equal(isActiveJobStatus('running'), true);
    assert.equal(isActiveJobStatus('done'), false);
    assert.equal(isActiveJobStatus('failed'), false);
    assert.equal(isActiveJobStatus('cancelled'), false);

    assert.equal(isSettledJobStatus('done'), true);
    assert.equal(isSettledJobStatus('failed'), true);
    assert.equal(isSettledJobStatus('cancelled'), true);
    assert.equal(isSettledJobStatus('running'), false);
    assert.equal(isSettledJobStatus('queued'), false);
  });

  it('computes job state transitions without duplicate notifications', () => {
    const started = classifyJobTransition(undefined, { id: 'j1', status: 'queued' });
    assert.deepEqual(started, {
      settled: false,
      justSettled: false,
      justStarted: true,
      notificationKind: 'started',
    });

    const runningAgain = classifyJobTransition(
      { id: 'j1', status: 'queued' },
      { id: 'j1', status: 'running' },
    );
    assert.deepEqual(runningAgain, {
      settled: false,
      justSettled: false,
      justStarted: false,
      notificationKind: null,
    });

    const settledFirst = classifyJobTransition(
      { id: 'j1', status: 'running' },
      { id: 'j1', status: 'done' },
      { alreadyNotified: false },
    );
    assert.deepEqual(settledFirst, {
      settled: true,
      justSettled: true,
      justStarted: false,
      notificationKind: 'done',
    });

    const settledRepeat = classifyJobTransition(
      { id: 'j1', status: 'done' },
      { id: 'j1', status: 'done' },
      { alreadyNotified: true },
    );
    assert.deepEqual(settledRepeat, {
      settled: true,
      justSettled: false,
      justStarted: false,
      notificationKind: null,
    });
  });

  it('formats done, failed, and cancelled settlement messages', () => {
    const doneImport = formatJobSettlementMessage(
      {
        kind: 'import',
        status: 'done',
        title: 'Cafe — Notes · Daily',
        result: { words: 420, target_ratio: 0.35 },
      },
      'Japanese',
    );
    assert.equal(doneImport.kind, 'ok');
    assert.equal(doneImport.message, 'Done. Cafe. Notes, Daily. 420 words, 35% Japanese');

    const doneGeneric = formatJobSettlementMessage({ kind: 'other', status: 'done', title: 'Sync' }, 'Spanish');
    assert.equal(doneGeneric.kind, 'ok');
    assert.equal(doneGeneric.message, 'Done. Sync. ready');

    const failed = formatJobSettlementMessage({ status: 'failed', title: 'Essay', error: 'HTTP 401 unauthorized' });
    assert.equal(failed.kind, 'err');
    assert.match(failed.message, /^Failed\. Essay\. HTTP 401 unauthorized$/);

    const cancelled = formatJobSettlementMessage({ status: 'cancelled', title: 'Essay' });
    assert.equal(cancelled.kind, '');
    assert.equal(cancelled.message, 'Cancelled: Essay');
  });

  it('collects only finished job IDs for clearing', () => {
    const map = new Map([
      ['q1', { id: 'q1', status: 'queued' }],
      ['r1', { id: 'r1', status: 'running' }],
      ['d1', { id: 'd1', status: 'done' }],
      ['f1', { id: 'f1', status: 'failed' }],
      ['c1', { id: 'c1', status: 'cancelled' }],
    ]);
    assert.deepEqual(collectFinishedJobIds(map), ['d1', 'f1', 'c1']);
  });

  it('renders stable data-job-* hooks and patches active job cards in place', () => {
    const html = renderJobCardHtml({
      id: 'run-1',
      status: 'running',
      title: 'Reading Essay',
      step: 'Weaving',
      detail: 'Chunk 1/3',
      fraction: 0.33,
      elapsed: 8,
    });
    assert.match(html, /data-job-step/);
    assert.match(html, /data-job-progress/);
    assert.match(html, /data-job-progress-fill/);
    assert.match(html, /data-job-elapsed/);

    const elapsedEl = { textContent: '8s' };
    const stepEl = { textContent: 'Weaving. Chunk 1/3' };
    let ariaNow = '33';
    const progressEl = { setAttribute: (k, v) => { if (k === 'aria-valuenow') ariaNow = String(v); } };
    const fillEl = { style: { width: '33%' } };
    const card = {
      dataset: { jobStatus: 'running' },
      querySelector(sel) {
        if (sel === '[data-job-elapsed]') return elapsedEl;
        if (sel === '[data-job-step]') return stepEl;
        if (sel === '[data-job-progress]') return progressEl;
        if (sel === '[data-job-progress-fill]') return fillEl;
        return null;
      },
    };

    assert.equal(patchActiveJobCard(card, {
      id: 'run-1',
      status: 'running',
      step: 'Weaving',
      detail: 'Chunk 2/3',
      fraction: 0.67,
      elapsed: 22,
    }), true);
    assert.equal(elapsedEl.textContent, '22s');
    assert.equal(stepEl.textContent, 'Weaving. Chunk 2/3');
    assert.equal(ariaNow, '67');
    assert.equal(fillEl.style.width, '67%');

    // Queued card patches elapsed time in place
    const queuedElapsed = { textContent: '2s' };
    const queuedCard = {
      dataset: { jobStatus: 'queued' },
      querySelector: (sel) => (sel === '[data-job-elapsed]' ? queuedElapsed : null),
    };
    assert.equal(patchActiveJobCard(queuedCard, { id: 'q-1', status: 'queued', elapsed: 15 }), true);
    assert.equal(queuedElapsed.textContent, '15s');

    // Status change returns false
    assert.equal(patchActiveJobCard(queuedCard, { id: 'q-1', status: 'running', elapsed: 16 }), false);
  });

  it('exports canRetryJob, formatJobStepText, computeJobPercent, and SNAPSHOT_TIMEOUT_MS', () => {
    assert.equal(SNAPSHOT_TIMEOUT_MS, 3000);
    assert.equal(canRetryJob({ retryable: true, retry_params: { url: 'https://example.com' } }), true);
    assert.equal(canRetryJob({ retryable: true, retry_params: { text: 'hello' } }), true);
    assert.equal(canRetryJob({ retryable: true, retry_params: { html: '<p>hi</p>' } }), true);
    assert.equal(canRetryJob({ retryable: true, retry_params: {} }), false);
    assert.equal(canRetryJob({ retryable: false, retry_params: { url: 'https://example.com' } }), false);
    assert.equal(canRetryJob(null), false);

    assert.equal(formatJobStepText({ step: 'Weaving', detail: 'Chunk 2/4' }), 'Weaving. Chunk 2/4');
    assert.equal(formatJobStepText({ step: 'Fetching' }), 'Fetching');
    assert.equal(formatJobStepText({}), 'Weaving…');

    assert.equal(computeJobPercent({ fraction: 0.456 }), 46);
    assert.equal(computeJobPercent({}), 0);
  });

  it('patches active job cards in place during renderActivity and renderJobDetail without replacing DOM nodes', () => {
    const prevDoc = globalThis.document;
    try {
      let replaceCount = 0;
      const makeCardNode = (id, status) => {
        const elapsedEl = { textContent: '' };
        const stepEl = { textContent: '' };
        const progressEl = {
          attrs: new Map(),
          setAttribute(k, v) { this.attrs.set(k, String(v)); },
        };
        const fillEl = { style: { width: '0%' } };
        return {
          dataset: { jobId: id, jobStatus: status },
          parentNode: null,
          _elapsedEl: elapsedEl,
          _stepEl: stepEl,
          _progressEl: progressEl,
          _fillEl: fillEl,
          querySelector(sel) {
            if (sel === '[data-job-elapsed]') return elapsedEl;
            if (sel === '[data-job-step]') return stepEl;
            if (sel === '[data-job-progress]') return progressEl;
            if (sel === '[data-job-progress-fill]') return fillEl;
            return null;
          },
          remove() {
            if (this.parentNode) {
              const idx = this.parentNode.children.indexOf(this);
              if (idx >= 0) this.parentNode.children.splice(idx, 1);
              this.parentNode = null;
            }
          },
        };
      };
      const makeContainer = (extra = {}) => ({
        ...extra,
        children: [],
        addEventListener() {},
        contains() { return false; },
        appendChild(node) {
          node.parentNode = this;
          this.children.push(node);
        },
        replaceChild(nextNode, oldNode) {
          replaceCount += 1;
          const idx = this.children.indexOf(oldNode);
          if (idx >= 0) {
            oldNode.parentNode = null;
            nextNode.parentNode = this;
            this.children[idx] = nextNode;
          }
        },
        insertBefore(node, refNode) {
          const idx = this.children.indexOf(node);
          if (idx >= 0) this.children.splice(idx, 1);
          node.parentNode = this;
          if (!refNode) {
            this.children.push(node);
            return;
          }
          const refIdx = this.children.indexOf(refNode);
          if (refIdx >= 0) this.children.splice(refIdx, 0, node);
          else this.children.push(node);
        },
      });

      const panel = { hidden: false };
      const list = makeContainer();
      const detailHost = makeContainer({ dataset: { jobDetail: 'live-1' } });
      globalThis.document = {
        activeElement: null,
        querySelector(sel) {
          if (sel === '#activity') return panel;
          if (sel === '#activity-list') return list;
          return null;
        },
        querySelectorAll(sel) {
          if (sel === '[data-job-detail]') return [detailHost];
          return [];
        },
        createElement() {
          return {
            firstElementChild: null,
            set innerHTML(val) {
              const idMatch = val.match(/data-job-id="([^"]+)"/);
              const statusMatch = val.match(/data-job-status="([^"]+)"/);
              this.firstElementChild = makeCardNode(idMatch?.[1] || 'x', statusMatch?.[1] || 'running');
            },
          };
        },
      };

      jobState.clear();
      jobState.set('live-1', {
        id: 'live-1',
        status: 'running',
        title: 'Live Essay',
        step: 'Weaving',
        detail: 'Chunk 1/3',
        fraction: 0.33,
        elapsed: 5,
        created_at: 100,
      });

      renderActivity();
      renderJobDetail('live-1');
      assert.equal(list.children.length, 1);
      assert.equal(detailHost.children.length, 1);
      const activityCardNode = list.children[0];
      const detailCardNode = detailHost.children[0];

      // Progress tick updates both activity and detail cards in place without replaceChild
      jobState.set('live-1', {
        id: 'live-1',
        status: 'running',
        title: 'Live Essay',
        step: 'Weaving',
        detail: 'Chunk 2/3',
        fraction: 0.67,
        elapsed: 14,
        created_at: 100,
      });
      renderActivity();
      renderJobDetail('live-1');

      assert.equal(replaceCount, 0, 'SSE progress ticks must patch active cards in place without replaceChild');
      assert.equal(list.children[0], activityCardNode);
      assert.equal(detailHost.children[0], detailCardNode);
      assert.equal(activityCardNode._stepEl.textContent, 'Weaving. Chunk 2/3');
      assert.equal(activityCardNode._elapsedEl.textContent, '14s');
      assert.equal(activityCardNode._progressEl.attrs.get('aria-valuenow'), '67');
      assert.equal(activityCardNode._fillEl.style.width, '67%');
      assert.equal(detailCardNode._stepEl.textContent, 'Weaving. Chunk 2/3');
      assert.equal(detailCardNode._elapsedEl.textContent, '14s');
    } finally {
      jobState.clear();
      globalThis.document = prevDoc;
    }
  });
});

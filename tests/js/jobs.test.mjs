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

      // Removing the job from jobState clears the open detail host
      let cleared = false;
      detailHost.replaceChildren = () => {
        cleared = true;
        detailHost.children.length = 0;
      };
      jobState.delete('live-1');
      renderJobDetail('live-1');
      assert.equal(cleared, true);
      assert.equal(detailHost.children.length, 0);
    } finally {
      jobState.clear();
      globalThis.document = prevDoc;
    }
  });

  it('handles activity drawer open/close, degraded banner, pill refresh, delegated job actions, and clear finished', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;

    const {
      clearJobStreamDegraded,
      closeActivity,
      initJobs,
      openActivity,
      refreshJobPill,
      setJobStreamDegraded,
    } = await import('../../packages/ui/static/js/components/jobs.js');

    const listeners = new Map();
    const makeEl = (id, extra = {}) => {
      const elListeners = new Map();
      const attrs = new Map();
      return {
        id,
        hidden: false,
        disabled: false,
        textContent: '',
        innerHTML: '',
        dataset: {},
        children: [],
        style: {},
        focused: false,
        setAttribute(k, v) { attrs.set(k, String(v)); },
        getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
        removeAttribute(k) { attrs.delete(k); },
        addEventListener(type, fn) {
          if (!elListeners.has(type)) elListeners.set(type, []);
          elListeners.get(type).push(fn);
        },
        async dispatch(type, event = {}) {
          const fns = elListeners.get(type) || [];
          for (const fn of fns) await fn(event);
        },
        contains(node) { return node === this || this.children.includes(node); },
        closest(sel) {
          if (sel === `#${this.id}`) return this;
          return null;
        },
        appendChild(ch) { this.children.push(ch); },
        replaceChild() {},
        insertBefore(ch) { this.children.push(ch); },
        querySelector() { return null; },
        querySelectorAll() { return []; },
        remove() {},
        focus() { this.focused = true; },
        ...extra,
      };
    };

    const panel = makeEl('activity', { hidden: true });
    const scrim = makeEl('activity-scrim', { hidden: true });
    const btnActivity = makeEl('btn-activity', { hidden: true });
    const pill = makeEl('job-pill', { hidden: true });
    const statusBanner = makeEl('activity-status', { hidden: true });
    const clearBtn = makeEl('activity-clear');
    const closeBtn = makeEl('activity-close');
    const list = makeEl('activity-list');
    const toastHost = makeEl('toast-host');
    const srLive = makeEl('sr-live');
    const byId = new Map([
      ['#activity', panel],
      ['#activity-layer', panel],
      ['#activity-scrim', scrim],
      ['#btn-activity', btnActivity],
      ['#job-pill', pill],
      ['#activity-status', statusBanner],
      ['#activity-clear', clearBtn],
      ['#activity-close', closeBtn],
      ['#activity-list', list],
      ['#toast-host', toastHost],
      ['#sr-live', srLive],
    ]);

    const doc = {
      activeElement: btnActivity,
      body: makeEl('body'),
      querySelector: (sel) => byId.get(sel) || null,
      querySelectorAll: () => [],
      getElementById: (id) => byId.get(`#${id}`) || null,
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      createElement(tag) {
        const el = makeEl(tag || 'div');
        el.firstElementChild = null;
        Object.defineProperty(el, 'innerHTML', {
          get() { return this._html || ''; },
          set(val) {
            this._html = val;
            const idMatch = String(val).match(/data-job-id="([^"]+)"/);
            const statusMatch = String(val).match(/data-job-status="([^"]+)"/);
            this.firstElementChild = makeEl(`card-${idMatch?.[1] || 'x'}`, {
              dataset: { jobId: idMatch?.[1] || 'x', jobStatus: statusMatch?.[1] || 'done' },
            });
          },
        });
        return el;
      },
    };

    const apiCalls = [];
    const customEvents = [];
    globalThis.document = doc;
    globalThis.window = {
      dispatchEvent(ev) { customEvents.push(ev); },
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.location = { hash: '#/library' };
    const jsonResp = (obj, status = 200) => ({
      ok: status >= 200 && status < 300,
      status,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify(obj),
      json: async () => obj,
    });
    globalThis.fetch = async (url, opts) => {
      apiCalls.push({ url: String(url), method: opts?.method || 'GET' });
      if (String(url) === '/api/import') {
        return jsonResp({ job_id: 'j-retried' });
      }
      if (String(url) === '/api/jobs/j-retried') {
        return jsonResp({ id: 'j-retried', status: 'queued', title: 'Retried Essay' });
      }
      return jsonResp({ ok: true });
    };

    try {
      jobState.clear();
      jobState.set('j-run', { id: 'j-run', status: 'running', title: 'Running', created_at: 20 });
      jobState.set('j-fail', {
        id: 'j-fail',
        status: 'failed',
        title: 'Failed',
        created_at: 10,
        retryable: true,
        retry_params: { url: 'https://example.com/a', title_hint: 'Failed' },
      });
      jobState.set('j-noretry', { id: 'j-noretry', status: 'failed', title: 'No Retry', created_at: 5 });

      refreshJobPill();
      assert.equal(btnActivity.hidden, false);
      assert.equal(pill.hidden, false);
      assert.equal(pill.textContent, 1);

      initJobs();
      setJobStreamDegraded('Live updates paused');
      openActivity();
      assert.equal(panel.hidden, false);
      assert.equal(scrim.hidden, false);
      assert.equal(statusBanner.hidden, false);
      assert.equal(statusBanner.textContent, 'Live updates paused');

      // Delegated clicks: cancel, retry (valid & non-retryable), dismiss, open, paste
      const makeActionTarget = (attrKey, datasetKey, val) => {
        const btn = makeEl(`btn-${datasetKey}`, { dataset: { [datasetKey]: val } });
        btn.closest = (sel) => (sel === `[${attrKey}]` ? btn : null);
        list.children.push(btn);
        return btn;
      };

      const tick = () => new Promise((r) => setTimeout(r, 15));
      const cancelTarget = makeActionTarget('data-job-cancel', 'jobCancel', 'j-run');
      await list.dispatch('click', { target: cancelTarget });
      await tick();
      assert.ok(apiCalls.some((c) => c.url === '/api/jobs/j-run/cancel' && c.method === 'POST'));

      const retryTarget = makeActionTarget('data-job-retry', 'jobRetry', 'j-fail');
      await list.dispatch('click', { target: retryTarget });
      await tick();
      assert.ok(apiCalls.some((c) => c.url === '/api/import' && c.method === 'POST'));
      assert.ok(jobState.has('j-retried'));

      const noRetryTarget = makeActionTarget('data-job-retry', 'jobRetry', 'j-noretry');
      await list.dispatch('click', { target: noRetryTarget });
      await tick();

      const dismissTarget = makeActionTarget('data-job-dismiss', 'jobDismiss', 'j-noretry');
      await list.dispatch('click', { target: dismissTarget });
      await tick();
      assert.equal(jobState.has('j-noretry'), false);

      const pasteTarget = makeActionTarget('data-job-paste', 'jobPaste', 'j-fail');
      await list.dispatch('click', { target: pasteTarget });
      await tick();
      assert.equal(panel.hidden, true);

      openActivity();
      const openTarget = makeActionTarget('data-job-open', 'jobOpen', 'my-lesson');
      await list.dispatch('click', { target: openTarget });
      await tick();
      assert.equal(globalThis.location.hash, '#/read/my-lesson');

      // Clear finished button removes done/failed/cancelled jobs
      openActivity();
      await clearBtn.dispatch('click');
      assert.ok(apiCalls.some((c) => c.url === '/api/jobs' && c.method === 'DELETE'));
      assert.equal(jobState.has('j-fail'), false);

      // Outside mousedown closes activity panel
      for (const fn of listeners.get('mousedown') || []) {
        fn({ target: { closest: () => null } });
      }
      assert.equal(panel.hidden, true);

      clearJobStreamDegraded();
      openActivity();
      assert.equal(statusBanner.hidden, true);
      closeActivity();
    } finally {
      clearJobStreamDegraded();
      jobState.clear();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
    }
  });
});

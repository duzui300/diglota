import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { ACTIONS, STORAGE_KEYS } from '../../packages/extension/lib/contracts.js';
import { createSwJobsManager } from '../../packages/extension/lib/sw-jobs.js';
import { createMessageRouter } from '../../packages/extension/lib/sw-router.js';
import { createPopupJobsController } from '../../packages/extension/lib/popup-jobs.js';

function createInstrumentedChromeApi(initialStorage = {}) {
  const store = { ...initialStorage };
  const calls = {
    storageGet: 0,
    storageSet: 0,
    storageSetKeys: [],
    alarmsCreate: 0,
    alarmsClear: 0,
    badgeText: [],
    badgeColor: [],
    notifications: [],
  };

  const chromeApi = {
    _store: store,
    _calls: calls,
    storage: {
      local: {
        async get(keys) {
          calls.storageGet += 1;
          if (Array.isArray(keys)) {
            const out = {};
            for (const k of keys) {
              if (k in store) out[k] = store[k];
            }
            return out;
          }
          if (typeof keys === 'string') {
            return keys in store ? { [keys]: store[keys] } : {};
          }
          return { ...store };
        },
        async set(values) {
          calls.storageSet += 1;
          calls.storageSetKeys.push(Object.keys(values).sort());
          Object.assign(store, values);
        },
      },
    },
    alarms: {
      async create() { calls.alarmsCreate += 1; },
      async clear() { calls.alarmsClear += 1; },
    },
    action: {
      async setBadgeText({ text }) { calls.badgeText.push(text); },
      async setBadgeBackgroundColor({ color }) { calls.badgeColor.push(color); },
    },
    notifications: {
      async create(id, opts) { calls.notifications.push({ id, ...opts }); },
    },
    runtime: {
      getURL: (p) => `chrome-extension://test-id/${p}`,
    },
    tabs: {
      async create() {},
    },
  };
  return chromeApi;
}

describe('extension active job polling dirty-check, deduplication, and IPC optimization', () => {
  it('performs zero storage writes, alarm syncs, or badge updates on unchanged poll ticks', async () => {
    const chromeApi = createInstrumentedChromeApi();
    let elapsed = 2.0;

    const jobsManager = createSwJobsManager({
      chromeApi,
      createApiClientImpl: () => async () => {
        elapsed += 1.5;
        return {
          id: 'job-active',
          status: 'running',
          title: 'Active Story',
          step: 'weaving',
          done: 2,
          total: 4,
          detail: 'passage 2 of 4',
          fraction: 0.5,
          error: null,
          error_code: null,
          result: null,
          finished_at: null,
          retry_params: null,
          elapsed,
        };
      },
    });

    await jobsManager.trackJob(
      {
        id: 'job-active',
        status: 'running',
        title: 'Active Story',
        step: 'weaving',
        done: 2,
        total: 4,
        detail: 'passage 2 of 4',
        fraction: 0.5,
        error: null,
        error_code: null,
        result: null,
        finished_at: null,
        retry_params: null,
        elapsed: 1.0,
        created_at: 1000,
      },
      { baseUrl: 'http://127.0.0.1:8787' },
    );

    const setsBefore = chromeApi._calls.storageSet;
    const alarmsCreateBefore = chromeApi._calls.alarmsCreate;
    const alarmsClearBefore = chromeApi._calls.alarmsClear;
    const badgeBefore = chromeApi._calls.badgeText.length;

    // 5 consecutive unchanged poll ticks (only elapsed changes)
    for (let i = 0; i < 5; i += 1) {
      const detailed = await jobsManager.pollJobsDetailed();
      assert.equal(detailed.changed, false);
    }

    assert.equal(chromeApi._calls.storageSet, setsBefore, 'unchanged polls must perform zero storage writes');
    assert.equal(chromeApi._calls.alarmsCreate, alarmsCreateBefore, 'unchanged polls must skip syncAlarm');
    assert.equal(chromeApi._calls.alarmsClear, alarmsClearBefore, 'unchanged polls must skip syncAlarm');
    assert.equal(chromeApi._calls.badgeText.length, badgeBefore, 'unchanged polls must skip updateBadge');
  });

  it('coalesces concurrent pollJobsNow calls into one fetch cycle per active job', async () => {
    const chromeApi = createInstrumentedChromeApi();
    let fetchCount = 0;
    let releaseFetch;
    const fetchGate = new Promise((resolve) => {
      releaseFetch = resolve;
    });

    const jobsManager = createSwJobsManager({
      chromeApi,
      createApiClientImpl: () => async (url) => {
        fetchCount += 1;
        await fetchGate;
        return {
          id: url.split('/').pop(),
          status: 'running',
          title: 'Concurrent Story',
          step: 'weaving',
          done: 3,
          total: 4,
          detail: 'passage 3 of 4',
          fraction: 0.75,
          elapsed: 5.0,
        };
      },
    });

    await jobsManager.trackJob(
      { id: 'job-1', status: 'running', title: 'Concurrent Story', step: 'weaving', done: 1, total: 4, fraction: 0.25 },
      { baseUrl: 'http://127.0.0.1:8787' },
    );

    const p1 = jobsManager.pollJobsNow();
    const p2 = jobsManager.pollJobsNow();
    const p3 = jobsManager.pollJobsDetailed();

    // Wait a microtask tick for fetch to start
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(fetchCount, 1, 'concurrent poll calls must issue only one HTTP fetch per active job');

    releaseFetch();
    const [jobs1, jobs2, detailed3] = await Promise.all([p1, p2, p3]);
    assert.equal(fetchCount, 1);
    assert.equal(jobs1[0].done, 3);
    assert.equal(jobs2[0].done, 3);
    assert.equal(detailed3.changed, true);
    assert.equal(detailed3.jobs[0].done, 3);

    // Subsequent poll after completion starts a fresh cycle
    await jobsManager.pollJobsNow();
    assert.equal(fetchCount, 2);
  });

  it('strips retry_params from non-failed jobs in trackJob and saveStoredJobs while preserving failed jobs', async () => {
    const chromeApi = createInstrumentedChromeApi();
    const hugeHtml = '<article>' + 'a'.repeat(100_000) + '</article>';

    const jobsManager = createSwJobsManager({
      chromeApi,
      createApiClientImpl: () => async () => ({
        id: 'job-run',
        status: 'running',
        title: 'Running',
        step: 'weaving',
        done: 1,
        total: 2,
        fraction: 0.5,
        retry_params: { html: hugeHtml },
      }),
    });

    await jobsManager.trackJob(
      {
        id: 'job-run',
        status: 'running',
        title: 'Running',
        retry_params: { html: hugeHtml },
        created_at: 200,
      },
      { baseUrl: 'http://127.0.0.1:8787' },
    );
    await jobsManager.trackJob(
      {
        id: 'job-failed',
        status: 'failed',
        title: 'Failed',
        error: 'HTTP 503',
        retryable: true,
        retry_params: { html: hugeHtml, source_url: 'https://example.com/fail' },
        created_at: 100,
      },
      { baseUrl: 'http://127.0.0.1:8787' },
    );

    const stored = await jobsManager.getStoredJobs();
    const running = stored.find((j) => j.id === 'job-run');
    const failed = stored.find((j) => j.id === 'job-failed');
    assert.equal(running.retry_params, null, 'non-failed tracked job must strip retry_params');
    assert.equal(failed.retry_params.html, hugeHtml, 'failed job must preserve retry_params');

    // Poll against an older server that still sends retry_params on running jobs
    await jobsManager.pollJobsNow();
    const afterPoll = await jobsManager.getStoredJobs();
    assert.equal(afterPoll.find((j) => j.id === 'job-run').retry_params, null);
    assert.equal(afterPoll.find((j) => j.id === 'job-failed').retry_params.html, hugeHtml);
  });

  it('ACTIONS.POLL_NOW omits jobs and failed retry_params blobs on unchanged ticks and sends updates on transition or revision mismatch', async () => {
    const chromeApi = createInstrumentedChromeApi();
    const hugeFailedHtml = '<article>' + 'f'.repeat(200_000) + '</article>';
    let serverJob = {
      id: 'job-active',
      status: 'running',
      title: 'Weave Me',
      step: 'weaving',
      done: 1,
      total: 4,
      detail: 'passage 1 of 4',
      fraction: 0.25,
      error: null,
      error_code: null,
      result: null,
      finished_at: null,
      retry_params: null,
      elapsed: 3.0,
    };

    const jobsManager = createSwJobsManager({
      chromeApi,
      createApiClientImpl: () => async () => ({ ...serverJob, elapsed: serverJob.elapsed + 1.5 }),
    });
    const router = createMessageRouter({ jobsManager });

    await jobsManager.trackJob(
      {
        id: 'job-failed',
        status: 'failed',
        title: 'Old Failed',
        error: 'timeout',
        retryable: true,
        retry_params: { html: hugeFailedHtml, source_url: 'https://example.com/old' },
        created_at: 50,
      },
      { baseUrl: 'http://127.0.0.1:8787' },
    );
    await jobsManager.trackJob(
      { ...serverJob, created_at: 100 },
      { baseUrl: 'http://127.0.0.1:8787' },
    );

    const stateRes = await router.handleAction({ action: ACTIONS.GET_STATE });
    assert.equal(stateRes.ok, true);
    assert.ok(stateRes.revision);

    // 1. Unchanged tick: returns { ok: true, changed: false, revision } with NO jobs array
    const idleRes = await router.handleAction({ action: ACTIONS.POLL_NOW, revision: stateRes.revision });
    assert.equal(idleRes.ok, true);
    assert.equal(idleRes.changed, false);
    assert.equal('jobs' in idleRes, false, 'unchanged POLL_NOW must not serialize jobs array');
    assert.ok(JSON.stringify(idleRes).length < 256, 'unchanged IPC payload must be tiny');

    // 2. Unchanged tick without revision also omits jobs
    const idleNoRev = await router.handleAction({ action: ACTIONS.POLL_NOW });
    assert.equal(idleNoRev.ok, true);
    assert.equal(idleNoRev.changed, false);
    assert.equal('jobs' in idleNoRev, false);

    // 3. Background alarm progresses job -> popup with stale revision gets updated jobs
    serverJob = { ...serverJob, done: 2, detail: 'passage 2 of 4', fraction: 0.5 };
    await jobsManager.pollJobsNow(); // alarm runs first and advances revision
    const resyncRes = await router.handleAction({ action: ACTIONS.POLL_NOW, revision: stateRes.revision });
    assert.equal(resyncRes.ok, true);
    assert.equal(resyncRes.changed, true);
    assert.ok(Array.isArray(resyncRes.jobs));
    assert.equal(resyncRes.jobs.find((j) => j.id === 'job-active').done, 2);

    // 4. Job transitions to failed with retry_params -> returns updated jobs and fires notification + badge
    serverJob = {
      ...serverJob,
      status: 'failed',
      error: 'Model overloaded',
      retryable: true,
      finished_at: 112.0,
      retry_params: { html: '<article>retry me</article>', source_url: 'https://example.com/retry' },
    };
    const failRes = await router.handleAction({ action: ACTIONS.POLL_NOW, revision: resyncRes.revision });
    assert.equal(failRes.ok, true);
    assert.equal(failRes.changed, true);
    assert.ok(Array.isArray(failRes.jobs));
    const failedActive = failRes.jobs.find((j) => j.id === 'job-active');
    assert.equal(failedActive.status, 'failed');
    assert.equal(failedActive.retry_params.html, '<article>retry me</article>');
    assert.equal(chromeApi._calls.notifications.length, 1);
    assert.equal(chromeApi._calls.badgeText.at(-1), '!');
  });

  it('popupPoller updates elapsed locally on unchanged ticks without replacing store jobs and updates when changed', async () => {
    const elapsedEl = { textContent: '1s' };
    const stepEl = { textContent: 'weaving. passage 1 of 4' };
    const progressEl = { setAttribute() {} };
    const fillEl = { style: { width: '25%' } };
    const cardNode = {
      dataset: { jobId: 'j1', jobStatus: 'running' },
      querySelector(sel) {
        if (sel === '[data-job-elapsed]') return elapsedEl;
        if (sel === '[data-job-step]') return stepEl;
        if (sel === '[data-job-progress]') return progressEl;
        if (sel === '[data-job-progress-fill]') return fillEl;
        return null;
      },
      getAttribute(attr) {
        return attr === 'data-job-status' ? 'running' : '';
      },
    };
    const jobsList = {
      children: [cardNode],
      innerHTML: '',
      addEventListener() {},
      contains() { return false; },
      replaceChildren() {},
      querySelectorAll() { return []; },
    };
    const jobsSection = { hidden: false };
    const doc = {
      activeElement: null,
      querySelector(sel) {
        if (sel === '#jobs-list') return jobsList;
        if (sel === '#jobs-section') return jobsSection;
        return null;
      },
      querySelectorAll() { return []; },
    };

    const initialJobs = [{
      id: 'j1',
      status: 'running',
      title: 'Live Story',
      step: 'weaving',
      detail: 'passage 1 of 4',
      fraction: 0.25,
      elapsed: 1,
      created_at: Date.now() / 1000 - 12,
    }];

    let setJobsCalls = 0;
    const mockStore = {
      __isPopupStore: true,
      getJobs: () => initialJobs,
      setJobs(next) {
        setJobsCalls += 1;
        initialJobs.length = 0;
        initialJobs.push(...next);
      },
      findJob: (id) => initialJobs.find((j) => j.id === id) || null,
      getStatus: () => ({ language: { target: { name: 'Spanish' } } }),
      getBaseUrl: () => 'http://127.0.0.1:8787',
      getApi: () => null,
      getLastJobStatuses: () => new Map([['j1', 'running']]),
      isJobStatusesInitialized: () => true,
      setJobStatusTracking() {},
      emit() {},
    };

    let pollerFn = null;
    let pollerActive = false;
    const sentPayloads = [];
    const responses = [
      { ok: true, changed: false, revision: 'epoch:1' },
      {
        ok: true,
        changed: true,
        revision: 'epoch:2',
        jobs: [{
          id: 'j1',
          status: 'done',
          title: 'Live Story',
          elapsed: 14,
          result: { slug: 'live-story', words: 500, target_ratio: 0.3 },
        }],
      },
    ];

    const ctrl = createPopupJobsController({
      store: mockStore,
      feedback: {
        clearJobsError() {},
        showJobsError() {},
        announceNow() {},
      },
      doc,
      sendBg: async (payload) => {
        sentPayloads.push(payload);
        return responses.shift();
      },
      moveFocusIfLost: () => false,
      createPollerImpl: (fn) => {
        pollerFn = fn;
        return {
          start() { pollerActive = true; },
          stop() { pollerActive = false; },
          isActive: () => pollerActive,
        };
      },
    });

    ctrl.startPopupPolling();

    // Tick 1: unchanged -> does NOT call store.setJobs, updates elapsed locally on DOM card
    await pollerFn();
    assert.equal(setJobsCalls, 0, 'unchanged poll must not replace store jobs');
    assert.match(elapsedEl.textContent, /^1[1-4]s$/, 'elapsed display should update locally');
    assert.deepEqual(sentPayloads[0], { action: ACTIONS.POLL_NOW });

    // Tick 2: sends stored revision and replaces jobs when changed=true
    await pollerFn();
    assert.deepEqual(sentPayloads[1], { action: ACTIONS.POLL_NOW, revision: 'epoch:1' });
    assert.equal(setJobsCalls, 1, 'changed poll must update store jobs');
    assert.equal(initialJobs[0].status, 'done');
    assert.equal(pollerActive, false, 'poller stops once no active jobs remain');
  });
});

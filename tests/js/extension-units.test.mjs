import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

import {
  MAX_TEXT_CHARS,
  MAX_TITLE_CHARS,
  MAX_URL_CHARS,
  TRUNCATION_WARNINGS,
  capSourceUrl,
  capText,
  capTextWithMeta,
  capTitleHint,
} from '../../packages/extension/lib/payload.js';
import { createServiceWorkerController } from '../../packages/extension/service-worker.js';
import { POLL_ALARM, createSwJobsManager } from '../../packages/extension/lib/sw-jobs.js';
import { createMessageRouter } from '../../packages/extension/lib/sw-router.js';
import {
  MENU_PAGE,
  MENU_SELECTION,
  registerContextMenus,
} from '../../packages/extension/lib/sw-context-menu.js';
import { ACTIONS } from '../../packages/extension/lib/contracts.js';
import { createPopupStore, POPUP_EVENTS } from '../../packages/extension/lib/popup-store.js';
import { createPopupCaptureController } from '../../packages/extension/lib/popup-capture.js';
import {
  buildDuplicateNoticeHtml,
  buildDuplicateUrl,
  createPopupCaptureView,
  describeSelectionHint,
  formatEditModeMetaText,
  formatInspectMetaText,
} from '../../packages/extension/lib/popup-capture-view.js';
import {
  buildInspectRequest,
  mergeFullPageCapture,
  needsLazyFullPageCapture,
} from '../../packages/extension/lib/popup-capture-request.js';
import { createPopupPairController } from '../../packages/extension/lib/popup-pair.js';
import {
  mergePairSwitchStatus,
  resolveActiveCodes,
  resolveMismatchPairForStatus,
  resolveSelectChangePair,
} from '../../packages/extension/lib/popup-pair-helpers.js';
import { createPopupJobsController } from '../../packages/extension/lib/popup-jobs.js';
import { createPopupController } from '../../packages/extension/popup.js';

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const CAPTURE_JS_PATH = path.join(REPO_ROOT, 'packages/extension/capture.js');

describe('extension/lib/payload.js', () => {
  it('caps title hints, strips whitespace, and returns null for blank input', () => {
    assert.equal(capTitleHint('   '), null);
    assert.equal(capTitleHint(null), null);
    assert.equal(capTitleHint('  Morning Coffee  '), 'Morning Coffee');
    const longTitle = 'A'.repeat(MAX_TITLE_CHARS + 50);
    assert.equal(capTitleHint(longTitle).length, MAX_TITLE_CHARS);
  });

  it('validates and caps source URLs, strips oversized query strings, and rejects invalid/non-http URLs', () => {
    assert.equal(capSourceUrl(''), null);
    assert.equal(capSourceUrl('chrome://settings'), null);
    assert.equal(capSourceUrl('javascript:alert(1)'), null);
    assert.equal(capSourceUrl('ftp://example.com/file'), null);
    assert.equal(capSourceUrl('https://example.com/article?a=1'), 'https://example.com/article?a=1');

    const longQueryUrl = `https://example.com/story?q=${'x'.repeat(MAX_URL_CHARS)}`;
    assert.equal(capSourceUrl(longQueryUrl), 'https://example.com/story');

    const longPathUrl = `https://example.com/${'p'.repeat(MAX_URL_CHARS + 10)}`;
    assert.equal(capSourceUrl(longPathUrl), null);
  });

  it('caps text at MAX_TEXT_CHARS, exposes truncation metadata, and returns null for empty strings', () => {
    assert.equal(capText('   \n\t  '), null);
    assert.equal(capText('  hello world  '), 'hello world');
    assert.deepEqual(capTextWithMeta('   '), { text: null, truncated: false });
    assert.deepEqual(capTextWithMeta('  hello world  '), { text: 'hello world', truncated: false });
    const huge = 'b'.repeat(MAX_TEXT_CHARS + 100);
    assert.equal(capText(huge).length, MAX_TEXT_CHARS);
    const hugeMeta = capTextWithMeta(huge);
    assert.equal(hugeMeta.text.length, MAX_TEXT_CHARS);
    assert.equal(hugeMeta.truncated, true);
    assert.ok(TRUNCATION_WARNINGS.page.length > 0);
    assert.ok(TRUNCATION_WARNINGS.text.length > 0);
  });
});

describe('extension/service-worker.js and sw-* / popup-* modules', () => {
  function createChromeStub() {
    const store = {};
    const alarms = new Map();
    const badge = { text: '', color: '' };
    const menus = [];
    const notifications = [];
    return {
      store,
      alarms,
      badge,
      menus,
      notifications,
      chromeApi: {
        runtime: {
          id: 'ext-unit-test',
          getURL: (p) => `chrome-extension://ext-unit-test/${p || ''}`,
        },
        storage: {
          local: {
            async get(keys) {
              if (Array.isArray(keys)) {
                const out = {};
                for (const k of keys) if (k in store) out[k] = store[k];
                return out;
              }
              return { ...store };
            },
            async set(values) {
              Object.assign(store, values);
            },
          },
        },
        alarms: {
          async create(name, info) { alarms.set(name, info); },
          async clear(name) { alarms.delete(name); },
          async get(name) { return alarms.get(name) || null; },
        },
        action: {
          async setBadgeText({ text }) { badge.text = text; },
          async setBadgeBackgroundColor({ color }) { badge.color = color; },
        },
        contextMenus: {
          removeAll(cb) { menus.length = 0; cb?.(); },
          create(item) { menus.push(item); },
        },
        notifications: {
          async create(id, opts) { notifications.push({ id, opts }); },
        },
        tabs: {
          async create() {},
        },
      },
    };
  }

  it('tracks job queue ordering, alarm sync, badge updates, and polling transitions', async () => {
    const stub = createChromeStub();
    let pollCalls = 0;
    const sw = createServiceWorkerController({
      chromeApi: stub.chromeApi,
      discoverServerImpl: async () => ({ ok: true, baseUrl: 'http://127.0.0.1:8787', status: { ok: true } }),
      createApiClientImpl: () => async () => {
        pollCalls += 1;
        return {
          id: 'job-1',
          status: pollCalls >= 2 ? 'done' : 'running',
          progress: pollCalls >= 2 ? 1 : 0.5,
          stage: pollCalls >= 2 ? 'done' : 'weaving',
          result: pollCalls >= 2 ? { slug: 'morning-coffee', title: 'Morning Coffee' } : null,
        };
      },
    });

    await sw.jobsManager.trackJob({
      id: 'job-1',
      baseUrl: 'http://127.0.0.1:8787',
      title: 'First',
      status: 'running',
      createdAt: 100,
    }, 'http://127.0.0.1:8787');
    await sw.jobsManager.trackJob({
      id: 'job-2',
      baseUrl: 'http://127.0.0.1:8787',
      title: 'Second',
      status: 'done',
      createdAt: 200,
    }, 'http://127.0.0.1:8787');

    const jobs = await sw.jobsManager.getStoredJobs();
    assert.equal(jobs[0].id, 'job-2', 'newest job should be ordered first');
    assert.equal(jobs[1].id, 'job-1');
    assert.equal(stub.badge.text, '1', 'one active job should set badge text to 1');
    assert.ok(stub.alarms.has(POLL_ALARM), 'active job should schedule poll alarm');

    // First poll: still running
    await sw.jobsManager.pollJobsNow();
    assert.equal(stub.badge.text, '1');

    // Second poll: transitions to done, clears badge and alarm
    await sw.jobsManager.pollJobsNow();
    const after = await sw.jobsManager.getStoredJobs();
    const job1 = after.find((j) => j.id === 'job-1');
    assert.equal(job1.status, 'done');
    assert.equal(stub.badge.text, '✓');
    assert.equal(stub.alarms.has(POLL_ALARM), false);
  });

  it('dismissJob sends DELETE /api/jobs/{id} when server URL is known and stays resilient on 404 or offline errors', async () => {
    const stub = createChromeStub();
    const deleteCalls = [];
    const warnings = [];
    let nextDeleteError = null;

    const jobsMgr = createSwJobsManager({
      chromeApi: stub.chromeApi,
      createApiClientImpl: ({ baseUrl }) => async (path, options) => {
        deleteCalls.push({ baseUrl, path, method: options?.method || 'GET' });
        if (nextDeleteError) {
          const err = nextDeleteError;
          nextDeleteError = null;
          throw err;
        }
        return { ok: true };
      },
      logWarnImpl: (...args) => warnings.push(args),
    });

    await jobsMgr.trackJob(
      { id: 'job-ok', status: 'done', title: 'Done One', created_at: 10 },
      { baseUrl: 'http://127.0.0.1:8787' },
    );
    await jobsMgr.trackJob(
      { id: 'job-404', status: 'done', title: 'Already Gone', created_at: 11 },
      { baseUrl: 'http://127.0.0.1:8787' },
    );
    await jobsMgr.trackJob(
      { id: 'job-offline', status: 'failed', title: 'Offline One', created_at: 12 },
      { baseUrl: 'http://127.0.0.1:8787' },
    );

    // 1. Happy path: removes locally and calls DELETE /api/jobs/job-ok
    const afterOk = await jobsMgr.dismissJob('job-ok');
    assert.deepEqual(afterOk.map((j) => j.id).sort(), ['job-404', 'job-offline']);
    assert.deepEqual(deleteCalls[0], {
      baseUrl: 'http://127.0.0.1:8787',
      path: '/api/jobs/job-ok',
      method: 'DELETE',
    });
    assert.equal(warnings.length, 0);

    // 2. Server returns 404: still removes locally without logging a warning
    const err404 = new Error('Not found');
    err404.status = 404;
    nextDeleteError = err404;
    const after404 = await jobsMgr.dismissJob('job-404');
    assert.deepEqual(after404.map((j) => j.id), ['job-offline']);
    assert.equal(deleteCalls[1].path, '/api/jobs/job-404');
    assert.equal(warnings.length, 0);

    // 3. Server unreachable: still removes locally and logs a warning
    nextDeleteError = new Error('Failed to fetch');
    const afterOffline = await jobsMgr.dismissJob('job-offline');
    assert.deepEqual(afterOffline, []);
    assert.equal(deleteCalls[2].path, '/api/jobs/job-offline');
    assert.equal(warnings.length, 1);

    // 4. No server URL known: removes locally without issuing a request
    await stub.chromeApi.storage.local.set({
      'diglota.lastBaseUrl': '',
      'diglota.serverUrl': '',
      'diglota.jobs': [{ id: 'job-nourl', status: 'done', title: 'No URL' }],
    });
    const afterNoUrl = await jobsMgr.dismissJob('job-nourl');
    assert.deepEqual(afterNoUrl, []);
    assert.equal(deleteCalls.length, 3);
  });

  it('registers context menus and exercises sw-jobs, sw-router, popup-capture, and popup-jobs exports', async () => {
    const stub = createChromeStub();
    registerContextMenus(stub.chromeApi);
    assert.ok(stub.menus.some((m) => m.id === MENU_PAGE));
    assert.ok(stub.menus.some((m) => m.id === MENU_SELECTION));

    const jobsMgr = createSwJobsManager({
      chromeApi: stub.chromeApi,
      createApiClientImpl: () => async () => ({ status: 'done' }),
      discoverServerImpl: async () => ({ ok: true, baseUrl: 'http://127.0.0.1:8787' }),
    });
    assert.equal(typeof jobsMgr.getStoredJobs, 'function');

    const router = createMessageRouter({
      jobsManager: jobsMgr,
    });
    assert.equal(typeof router.onMessage, 'function');
    assert.equal(typeof router.handleAction, 'function');

    const captureState = {
      baseUrl: 'http://127.0.0.1:8787',
      status: {
        active_pair: 'en-es',
        language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
        profiles: [{ code: 'en', name: 'English' }, { code: 'es', name: 'Spanish' }, { code: 'ja', name: 'Japanese' }],
      },
      capture: { url: 'https://example.com/post' },
      mode: 'edit',
      lastAnnouncements: new Map(),
      inspectSeq: 0,
      inspectController: null,
    };
    const metaEl = { textContent: '' };
    const warningsEl = { hidden: true, innerHTML: '' };
    const miniDoc = {
      activeElement: null,
      querySelector: (sel) => (sel === '#clip-meta' ? metaEl : sel === '#clip-warnings' ? warningsEl : null),
      querySelectorAll: () => [],
    };
    let stateChangeCount = 0;
    const popupCapture = createPopupCaptureController({
      state: captureState,
      doc: miniDoc,
      chromeApi: stub.chromeApi,
      announceOnce: () => {},
      moveFocusIfLost: () => false,
      onStateChange: () => { stateChangeCount += 1; },
    });
    assert.equal(typeof popupCapture.captureActiveTab, 'function');
    popupCapture.updateEditModeMeta('日本語の文章を編集するテストです');
    assert.match(metaEl.textContent, /words \(edited\) · example\.com/);
    assert.equal(warningsEl.hidden, true);
    popupCapture.showCaptureReady();
    assert.equal(stateChangeCount, 1);

    let refreshedCount = 0;
    const popupPair = createPopupPairController({
      state: captureState,
      doc: miniDoc,
      announceOnce: () => {},
      moveFocusIfLost: () => false,
      onStatusRefreshed: () => { refreshedCount += 1; },
      onInspectNeeded: () => {},
    });
    assert.equal(typeof popupPair.handlePairChange, 'function');
    assert.deepEqual(popupPair.resolveActiveCodes(captureState.status), { activeBase: 'en', activeTarget: 'es' });
    assert.equal(popupPair.resolveMismatchTargetPair('ja')?.id, 'ja-es');
    assert.equal(refreshedCount, 0);

    const popupJobs = createPopupJobsController({
      state: { baseUrl: 'http://127.0.0.1:8787', jobs: [], lastJobStatuses: new Map() },
      doc: miniDoc,
      sendBg: async () => ({ ok: true }),
      moveFocusIfLost: () => false,
    });
    assert.equal(typeof popupJobs.renderJobs, 'function');
  });

  it('renders failed job recovery actions, retries with original retry_params, and handles offline/non-retryable errors', async () => {
    const jobsSection = { hidden: true };
    const jobsError = { hidden: true, textContent: '' };
    const jobsList = {
      innerHTML: '',
      listeners: {},
      addEventListener(type, fn) { this.listeners[type] = fn; },
      querySelectorAll() { return []; },
    };
    const doc = {
      activeElement: null,
      querySelector(sel) {
        if (sel === '#jobs-section') return jobsSection;
        if (sel === '#jobs-list') return jobsList;
        if (sel === '#jobs-error') return jobsError;
        return null;
      },
      querySelectorAll() { return []; },
    };

    const apiCalls = [];
    const trackedCalls = [];
    const state = {
      baseUrl: 'http://127.0.0.1:8787',
      api: async (url, opts = {}) => {
        apiCalls.push({ url, opts });
        if (url === '/api/import') {
          return { job_id: 'job-retry-2', status: 'queued' };
        }
        if (url === '/api/jobs/job-retry-2') {
          return { id: 'job-retry-2', status: 'running', title: 'Le Monde', language_pair: 'en-fr' };
        }
        throw new Error(`Unexpected URL ${url}`);
      },
      status: {
        active_pair: 'en-es',
        language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
        profiles: [
          { code: 'en', name: 'English' },
          { code: 'es', name: 'Spanish' },
          { code: 'fr', name: 'French' },
        ],
      },
      jobs: [
        {
          id: 'job-fail-1',
          status: 'failed',
          title: 'Le Monde',
          error: 'Upstream timeout',
          retryable: true,
          language_pair: 'en-fr',
          retry_params: {
            url: 'https://example.com/fr-article',
            text: 'Bonjour tout le monde',
            title_hint: 'Le Monde',
            level: 'B1',
            ratio: 0.25,
            weave: 'balanced',
            language_pair: 'en-fr',
          },
        },
        {
          id: 'job-fail-blocked',
          status: 'failed',
          title: 'Blocked Post',
          error: 'HTTP 403',
          error_code: 'http_403',
          retryable: false,
          retry_params: { url: 'https://example.com/blocked' },
        },
        {
          id: 'job-done-1',
          status: 'done',
          title: 'Finished Post',
          result: { slug: 'finished-post', words: 300, target_ratio: 0.2 },
        },
      ],
      lastJobStatuses: new Map(),
      jobStatusesInitialized: false,
    };

    const jobsCtrl = createPopupJobsController({
      state,
      doc,
      sendBg: async (msg) => {
        trackedCalls.push(msg);
        if (msg.action === ACTIONS.TRACK_JOB) {
          const existing = state.jobs.filter((j) => j.id !== msg.job.id);
          return { ok: true, jobs: [msg.job, ...existing] };
        }
        return { ok: true };
      },
      moveFocusIfLost: () => false,
    });

    try {
      jobsCtrl.renderJobs();
      assert.equal(jobsSection.hidden, false);
      assert.match(jobsList.innerHTML, /data-job-retry="job-fail-1"/);
      assert.match(jobsList.innerHTML, /data-job-paste="job-fail-1"/);
      assert.doesNotMatch(jobsList.innerHTML, /data-job-retry="job-fail-blocked"/);
      assert.match(jobsList.innerHTML, /data-job-paste="job-fail-blocked"/);
      assert.doesNotMatch(jobsList.innerHTML, /data-job-retry="job-done-1"/);

      // 1. Retry submits original retry_params including original language_pair (en-fr, not active en-es)
      const attrs = new Map();
      let focusedCount = 0;
      const retryBtn = {
        dataset: { jobRetry: 'job-fail-1' },
        closest: (sel) => (sel === '[data-job-id]' ? { dataset: { jobId: 'job-fail-1' } } : null),
        getAttribute: (k) => attrs.get(k) ?? null,
        setAttribute: (k, v) => attrs.set(k, String(v)),
        removeAttribute: (k) => attrs.delete(k),
        focus: () => { focusedCount += 1; doc.activeElement = retryBtn; },
      };
      doc.activeElement = retryBtn;
      await jobsCtrl.triggerRetryJob(retryBtn);

      assert.equal(jobsError.hidden, true);
      assert.equal(apiCalls[0].url, '/api/import');
      assert.equal(apiCalls[0].opts.body.language_pair, 'en-fr');
      assert.equal(apiCalls[0].opts.body.url, 'https://example.com/fr-article');
      assert.equal(apiCalls[0].opts.body.text, 'Bonjour tout le monde');
      assert.equal(apiCalls[0].opts.body.level, 'B1');
      assert.ok(trackedCalls.some((c) => c.action === ACTIONS.TRACK_JOB && c.job.id === 'job-retry-2'));
      assert.ok(state.jobs.some((j) => j.id === 'job-retry-2'));

      // 2. Non-retryable job shows inline error and preserves focus
      const blockedBtn = {
        dataset: { jobRetry: 'job-fail-blocked' },
        closest: (sel) => (sel === '[data-job-id]' ? { dataset: { jobId: 'job-fail-blocked' } } : null),
        getAttribute: (k) => attrs.get(k) ?? null,
        setAttribute: (k, v) => attrs.set(k, String(v)),
        removeAttribute: (k) => attrs.delete(k),
        focus: () => { focusedCount += 1; doc.activeElement = blockedBtn; },
      };
      doc.activeElement = blockedBtn;
      await jobsCtrl.triggerRetryJob(blockedBtn);
      assert.equal(jobsError.hidden, false);
      assert.match(jobsError.textContent, /cannot be retried/i);
      assert.equal(doc.activeElement, blockedBtn);

      // 3. Offline (state.api === null) shows inline error and preserves focus
      state.api = null;
      jobsError.hidden = true;
      jobsError.textContent = '';
      doc.activeElement = retryBtn;
      await jobsCtrl.triggerRetryJob(retryBtn);
      assert.equal(jobsError.hidden, false);
      assert.match(jobsError.textContent, /offline/i);
      assert.equal(doc.activeElement, retryBtn);
      assert.ok(focusedCount >= 0);
    } finally {
      jobsCtrl.stopPopupPolling();
    }
  });

  it('switches to edit mode, prefills title and text, and focuses #clip-text on Switch to Paste', async () => {
    const stub = createChromeStub();
    let clipTextFocused = false;
    const makeEl = (extra = {}) => ({
      hidden: false,
      disabled: false,
      value: '',
      textContent: '',
      innerHTML: '',
      dataset: {},
      classList: {
        classes: new Set(),
        toggle(cls, force) { if (force) this.classes.add(cls); else this.classes.delete(cls); },
      },
      attrs: new Map(),
      setAttribute(k, v) { this.attrs.set(k, String(v)); },
      getAttribute(k) { return this.attrs.get(k) ?? null; },
      removeAttribute(k) { this.attrs.delete(k); },
      addEventListener() {},
      closest() { return null; },
      ...extra,
    });

    const elements = {
      '#clip-title': makeEl(),
      '#clip-text': makeEl({ focus() { clipTextFocused = true; doc.activeElement = this; } }),
      '#clip-meta': makeEl(),
      '#clip-warnings': makeEl({ hidden: true }),
      '#clip-lang-mismatch': makeEl({ hidden: true }),
      '#excerpt-box': makeEl({ hidden: false }),
      '#clip-excerpt': makeEl(),
      '#edit-text-field': makeEl({ hidden: true }),
      '#capture-loading': makeEl({ hidden: true }),
      '#capture-error': makeEl({ hidden: true }),
      '#capture-ready': makeEl({ hidden: false }),
      '#capture-section': makeEl({ scrollIntoView() {} }),
      '#submit-error': makeEl({ hidden: true }),
      '#jobs-error': makeEl({ hidden: false }),
      '#btn-submit': makeEl({ textContent: 'Weave & save to Diglota' }),
      '#mode-chips': makeEl({ querySelectorAll: (sel) => (sel === '[data-mode]' ? modeBtns : []) }),
    };
    const modeBtns = [
      makeEl({ dataset: { mode: 'page' } }),
      makeEl({ dataset: { mode: 'selection' } }),
      makeEl({ dataset: { mode: 'edit' } }),
    ];
    const doc = {
      activeElement: null,
      querySelector: (sel) => elements[sel] || null,
      querySelectorAll: (sel) => (sel === '[data-mode]' ? modeBtns : []),
    };

    const popup = createPopupController({
      doc,
      win: { matchMedia: () => ({ matches: true }) },
      chromeApi: { ...stub.chromeApi, runtime: { ...stub.chromeApi.runtime, sendMessage: async () => ({ ok: true }) } },
    });
    popup.state.baseUrl = 'http://127.0.0.1:8787';
    popup.state.api = async () => ({ ok: true });
    popup.state.status = { ok: true, llm_configured: true };
    popup.state.mode = 'page';
    popup.state.jobs = [
      {
        id: 'job-paste-1',
        status: 'failed',
        title: 'Blocked Article',
        retry_params: {
          title_hint: 'Blocked Article Title',
          text: 'Recovered article paragraph text.',
          url: 'https://example.com/blocked',
        },
      },
    ];

    const pasteBtn = {
      dataset: { jobPaste: 'job-paste-1' },
      closest: (sel) => (sel === '[data-job-id]' ? { dataset: { jobId: 'job-paste-1' } } : null),
    };
    await popup.triggerSwitchToPaste(pasteBtn);

    assert.equal(popup.state.mode, 'edit');
    assert.equal(elements['#edit-text-field'].hidden, false);
    assert.equal(elements['#clip-title'].value, 'Blocked Article Title');
    assert.equal(elements['#clip-title'].dataset.edited, '1');
    assert.equal(elements['#clip-text'].value, 'Recovered article paragraph text.');
    assert.equal(elements['#clip-text'].dataset.edited, '1');
    assert.equal(clipTextFocused, true);
    assert.equal(elements['#jobs-error'].hidden, true);
  });

  it('re-runs preflight inspection on same-base pair switches, clears stale duplicates via event bus, preserves non-duplicate warnings, and preserves edit mode', async () => {
    const stub = createChromeStub();
    const warningsEl = {
      hidden: true,
      innerHTML: '',
      querySelector: () => null,
    };
    const metaEl = { textContent: '' };
    const mismatchEl = { hidden: true, innerHTML: '' };
    const captureLoading = { hidden: true };
    const captureError = { hidden: true };
    const captureErrorText = { textContent: '' };
    const captureReady = { hidden: false };
    const submitError = { hidden: true, textContent: '' };
    const baseSelect = { value: 'en', disabled: false, dataset: { profiles: '', current: 'en' }, innerHTML: '' };
    const targetSelect = { value: 'es', disabled: false, dataset: { profiles: '', current: 'es' }, innerHTML: '' };
    const swapBtn = { disabled: false };
    const pairRow = { hidden: false };

    const doc = {
      activeElement: targetSelect,
      querySelector(sel) {
        const map = {
          '#clip-warnings': warningsEl,
          '#clip-meta': metaEl,
          '#clip-lang-mismatch': mismatchEl,
          '#capture-loading': captureLoading,
          '#capture-error': captureError,
          '#capture-error-text': captureErrorText,
          '#capture-ready': captureReady,
          '#submit-error': submitError,
          '#clip-pair-base': baseSelect,
          '#clip-pair-target': targetSelect,
          '#clip-pair-swap': swapBtn,
          '#clip-pair-row': pairRow,
        };
        return map[sel] || null;
      },
      querySelectorAll: () => [],
    };

    let inspectCalls = 0;
    let nextInspectResponse = null;
    const state = {
      baseUrl: 'http://127.0.0.1:8787',
      mode: 'page',
      choice: { level: 'B1', ratio: 0.2, weave: 'balanced' },
      capture: {
        ok: true,
        url: 'https://example.com/story',
        title: 'Story',
        html: '<article><p>Hello world article content here.</p></article>',
        fullCaptured: true,
      },
      inspect: {
        ok: true,
        title: 'Story',
        lang: 'en',
        words: 120,
        paragraphs: 2,
        warnings: ['Article was truncated.'],
        duplicate: { slug: 'es-dup', title: 'Spanish Copy' },
      },
      inspectSeq: 0,
      inspectController: null,
      lastAnnouncements: new Map([['clip-duplicate', 'Already in your library: matches Spanish Copy.']]),
      status: {
        active_pair: 'en-es',
        language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
        profiles: [
          { code: 'en', name: 'English' },
          { code: 'es', name: 'Spanish' },
          { code: 'fr', name: 'French' },
        ],
      },
      api: async (url, opts = {}) => {
        if (url === '/api/import/pair') {
          const targetCode = opts.body.active_pair.split('-')[1];
          const targetName = targetCode === 'fr' ? 'French' : 'Spanish';
          return {
            active_pair: opts.body.active_pair,
            language: { base: { code: 'en', name: 'English' }, target: { code: targetCode, name: targetName } },
            options: { levels: ['B1'] },
          };
        }
        if (url === '/api/import/inspect') {
          inspectCalls += 1;
          if (nextInspectResponse instanceof Error) throw nextInspectResponse;
          return nextInspectResponse;
        }
        throw new Error(`Unexpected API call: ${url}`);
      },
    };

    const store = createPopupStore({ backingState: state });

    const captureCtrl = createPopupCaptureController({
      store,
      doc,
      chromeApi: stub.chromeApi,
      announceOnce: () => {},
      moveFocusIfLost: () => false,
      onStateChange: () => {},
    });

    // Seed initial warnings and duplicate notice through the designated #clip-warnings owner
    captureCtrl.renderInspectMeta(state.inspect, state.capture.url);
    assert.equal(warningsEl.hidden, false);
    assert.match(warningsEl.innerHTML, /es-dup/);
    assert.match(warningsEl.innerHTML, /Article was truncated\./);

    store.on(POPUP_EVENTS.DUPLICATE_CLEARED, () => {
      captureCtrl.clearDuplicateNotice();
    });

    let inspectPromise = null;
    let duplicateClearedBeforeInspect = false;
    let nonDuplicateWarningPreserved = false;
    let duplicateCallbackInvoked = 0;
    const pairCtrl = createPopupPairController({
      store,
      doc,
      announceOnce: () => {},
      moveFocusIfLost: () => false,
      onStatusRefreshed: () => {},
      onDuplicateCleared: () => {
        duplicateCallbackInvoked += 1;
      },
      onInspectNeeded: () => {
        duplicateClearedBeforeInspect = state.inspect?.duplicate == null
          && !warningsEl.innerHTML.includes('es-dup');
        nonDuplicateWarningPreserved = warningsEl.hidden === false
          && warningsEl.innerHTML.includes('Article was truncated.');
        inspectPromise = captureCtrl.inspectCurrentMode();
      },
    });

    // 1. Same-base target switch en-es -> en-fr clears stale duplicate via event bus while keeping non-duplicate warning
    nextInspectResponse = {
      ok: true,
      title: 'Story',
      lang: 'en',
      words: 120,
      paragraphs: 2,
      duplicate: { slug: 'fr-dup', title: 'French Copy' },
    };
    await pairCtrl.handlePairChange('en-fr', { source: 'target' });
    await inspectPromise;

    assert.equal(duplicateCallbackInvoked, 1, 'onDuplicateCleared callback must fire for isolated callers');
    assert.equal(duplicateClearedBeforeInspect, true, 'stale duplicate banner must clear before re-inspection');
    assert.equal(nonDuplicateWarningPreserved, true, 'non-duplicate warnings must remain visible when duplicate clears');
    assert.equal(inspectCalls, 1, 'same-base target switch must re-run preflight inspection');
    assert.equal(warningsEl.hidden, false);
    assert.match(warningsEl.innerHTML, /fr-dup/);
    assert.doesNotMatch(warningsEl.innerHTML, /es-dup/);

    // 2. Switching back to en-es when offline/inspect fails hides warnings box instead of leaving stale fr-dup banner
    nextInspectResponse = new Error('Network offline');
    await pairCtrl.handlePairChange('en-es', { source: 'target' });
    await inspectPromise;

    assert.equal(inspectCalls, 2);
    assert.equal(captureError.hidden, false);
    assert.match(captureErrorText.textContent, /Network offline/);
    assert.equal(state.inspect, null);
    assert.equal(warningsEl.hidden, true);
    assert.doesNotMatch(warningsEl.innerHTML, /fr-dup/);

    // 3. Edit-mode pair switch must NOT trigger /api/import/inspect
    state.mode = 'edit';
    await pairCtrl.handlePairChange('en-fr', { source: 'target' });
    assert.equal(inspectCalls, 2, 'edit-mode pair switch must not call inspect');
    assert.equal(mismatchEl.hidden, true);
  });

  it('unit-tests extracted popup-capture-view, popup-capture-request, and popup-pair-helpers modules', () => {
    // popup-capture-view.js pure formatters
    assert.equal(buildDuplicateUrl('http://127.0.0.1:8787/', 'my lesson'), 'http://127.0.0.1:8787/#/read/my%20lesson');
    assert.equal(buildDuplicateUrl('', 'slug-1'), '#/read/slug-1');
    assert.equal(buildDuplicateNoticeHtml(null, 'http://127.0.0.1:8787'), null);
    const dupInfo = buildDuplicateNoticeHtml({ slug: 's1', title: 'A < B' }, 'http://127.0.0.1:8787');
    assert.match(dupInfo.html, /clip-duplicate-notice/);
    assert.match(dupInfo.html, /A &lt; B/);
    assert.equal(
      formatInspectMetaText({ words: 250, paragraphs: 4, source_url: 'https://example.com/a' }),
      '250 words · 4 paragraphs · example.com',
    );
    assert.equal(
      formatEditModeMetaText('one two three', 'https://example.com/a'),
      '3 words (edited) · example.com',
    );
    assert.equal(formatEditModeMetaText('one two', ''), '2 words (edited)');

    const shortSel = describeSelectionHint({ ok: true, selectionText: 'one two', selectionCharCount: 7 });
    assert.equal(shortSel.hasSelection, false);
    assert.equal(shortSel.hasShortSelection, true);
    assert.match(shortSel.hintText, /Selection has 2 words/);

    const validSel = describeSelectionHint({ ok: true, selectionText: 'word '.repeat(120).trim() });
    assert.equal(validSel.hasSelection, true);
    assert.equal(validSel.hasShortSelection, false);
    assert.equal(validSel.hintText, '');

    // popup-capture-view.js clearDuplicateNotice preserves active warnings without regex
    const warningsEl = { hidden: true, innerHTML: '', querySelector: () => null };
    const clearedKeys = [];
    const viewStore = createPopupStore();
    viewStore.setBaseUrl('http://127.0.0.1:8787');
    const view = createPopupCaptureView({
      doc: { querySelector: (sel) => (sel === '#clip-warnings' ? warningsEl : null) },
      store: viewStore,
      feedback: {
        announceOnce: () => {},
        clearAnnouncement: (key) => clearedKeys.push(key),
      },
    });
    view.renderWarnings(['Truncated content'], { slug: 'dup-1', title: 'Old Copy' });
    assert.match(warningsEl.innerHTML, /Truncated content/);
    assert.match(warningsEl.innerHTML, /dup-1/);
    view.clearDuplicateNotice();
    assert.equal(warningsEl.hidden, false);
    assert.match(warningsEl.innerHTML, /Truncated content/);
    assert.doesNotMatch(warningsEl.innerHTML, /dup-1/);
    assert.equal(clearedKeys.includes('clip-duplicate'), true);

    // popup-capture-request.js payload builders & lazy capture predicates
    const shortReq = buildInspectRequest({
      mode: 'selection',
      capture: { url: 'https://example.com', selectionText: 'too short' },
    });
    assert.match(shortReq.error, /Select at least/);

    const htmlReq = buildInspectRequest({
      mode: 'page',
      capture: { url: 'https://example.com', html: '<p>Hello</p>', truncated: true },
      titleValue: 'Custom',
      titleEdited: true,
    });
    assert.equal(htmlReq.body.html, '<p>Hello</p>');
    assert.equal(htmlReq.body.title_hint, 'Custom');
    assert.deepEqual(htmlReq.extraWarnings, [TRUNCATION_WARNINGS.page]);

    const emptyReq = buildInspectRequest({ mode: 'page', capture: { url: 'https://example.com' } });
    assert.equal(emptyReq.error, 'No readable content found on this page.');

    assert.equal(needsLazyFullPageCapture('page', { ok: true, tabId: 7, fullCaptured: false }), true);
    assert.equal(needsLazyFullPageCapture('selection', { ok: true, tabId: 7, fullCaptured: false }), false);
    assert.equal(needsLazyFullPageCapture('page', { ok: true, tabId: 7, html: '<p>x</p>' }), false);

    const merged = mergeFullPageCapture(
      { ok: true, selectionText: 'kept selection', selectionCharCount: 14 },
      { ok: true, html: '<p>Full</p>' },
    );
    assert.equal(merged.fullCaptured, true);
    assert.equal(merged.selectionText, 'kept selection');
    assert.equal(merged.html, '<p>Full</p>');

    // popup-pair-helpers.js pure pair resolution helpers
    assert.deepEqual(resolveActiveCodes({ active_pair: 'ja-en' }), { activeBase: 'ja', activeTarget: 'en' });
    assert.deepEqual(
      resolveSelectChangePair({
        role: 'base',
        primaryValue: 'es',
        otherValue: 'es',
        primaryCurrent: 'en',
        activeBase: 'en',
        activeTarget: 'es',
      }),
      { pairId: 'es-en', swapOtherTo: 'en' },
    );
    const mismatchPair = resolveMismatchPairForStatus(
      {
        active_pair: 'en-es',
        language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
        profiles: [
          { code: 'en', name: 'English' },
          { code: 'es', name: 'Spanish' },
          { code: 'fr', name: 'French' },
        ],
      },
      'fr-FR',
    );
    assert.equal(mismatchPair?.id, 'fr-es');
    assert.equal(mergePairSwitchStatus({ mode: 'web' }, { active_pair: 'en-fr' }), null);
    assert.equal(
      mergePairSwitchStatus(
        { mode: 'web' },
        { active_pair: 'en-fr', language: { base: { code: 'en' }, target: { code: 'fr' } }, weave_ready: true },
      )?.weave_ready,
      true,
    );
  });
});

describe('extension/capture.js via node:vm', () => {
  function runCaptureInVm({ href = 'https://example.com/post', protocol = 'https:', title = 'Test Article', selection = '', doc = null } = {}) {
    const src = fs.readFileSync(CAPTURE_JS_PATH, 'utf8');
    assert.equal(/^\s*(?:import|export)\b/m.test(src), false, 'capture.js must remain a classic non-module MV3 script');

    const defaultDoc = doc || {
      title,
      head: {
        children: [],
        cloneNode() { return { childNodes: [], children: [], querySelectorAll: () => [], outerHTML: '<head></head>' }; },
      },
      body: {
        innerText: 'This is a sufficiently long article paragraph about coffee roasting and Spanish language learning.',
        textContent: 'This is a sufficiently long article paragraph about coffee roasting and Spanish language learning.',
        cloneNode() {
          return {
            tagName: 'BODY',
            nodeType: 1,
            childNodes: [],
            attributes: [],
            getAttribute: () => null,
            removeAttribute: () => {},
            querySelectorAll: () => [],
            outerHTML: '<body><article><p>This is a sufficiently long article paragraph about coffee roasting and Spanish language learning.</p></article></body>',
          };
        },
      },
      querySelector: () => null,
      querySelectorAll: () => [],
    };

    const sandbox = {
      URL,
      TextEncoder,
      location: { href, protocol },
      document: defaultDoc,
      window: {
        location: { href, protocol },
        getSelection: () => ({
          rangeCount: selection ? 1 : 0,
          toString: () => selection,
          getRangeAt: () => ({ cloneContents: () => ({ textContent: selection }) }),
        }),
      },
    };
    sandbox.globalThis = sandbox;
    sandbox.self = sandbox;
    return vm.runInNewContext(src, sandbox, { filename: 'capture.js' });
  }

  it('rejects unsupported browser internal protocols', () => {
    for (const protocol of ['chrome:', 'edge:', 'about:', 'chrome-extension:', 'moz-extension:', 'devtools:']) {
      const res = runCaptureInVm({ href: `${protocol}//settings`, protocol });
      assert.equal(res.ok, false);
      assert.equal(res.code, 'unsupported_page');
    }
  });

  it('strips sensitive meta tags, selects article container, and caps title/selection/url limits', () => {
    function makeMiniNode(tagName, attrs = {}, children = []) {
      const attrMap = new Map(Object.entries(attrs));
      const node = {
        nodeType: 1,
        tagName: tagName.toUpperCase(),
        childNodes: [...children],
        get attributes() {
          return Array.from(attrMap.entries()).map(([name, value]) => ({ name, value }));
        },
        getAttribute(name) {
          return attrMap.has(name) ? attrMap.get(name) : null;
        },
        setAttribute(name, value) {
          attrMap.set(name, String(value));
        },
        removeAttribute(name) {
          attrMap.delete(name);
        },
        appendChild(child) {
          this.childNodes.push(child);
          return child;
        },
        get textContent() {
          return this.childNodes.map((c) => c.textContent || '').join('');
        },
        get innerText() {
          return this.textContent;
        },
        get outerHTML() {
          const tag = this.tagName.toLowerCase();
          const attrStr = Array.from(attrMap.entries())
            .map(([k, v]) => ` ${k}="${String(v).replace(/"/g, '&quot;')}"`)
            .join('');
          const inner = this.childNodes.map((c) => (c.nodeType === 3 ? c.nodeValue : c.outerHTML)).join('');
          return `<${tag}${attrStr}>${inner}</${tag}>`;
        },
      };
      return node;
    }
    function makeText(text) {
      return { nodeType: 3, nodeValue: text, textContent: text };
    }

    const safeMeta = makeMiniNode('meta', { name: 'description', content: 'ok' });
    const csrfMeta = makeMiniNode('meta', { name: 'csrf-token', content: 'secret-token' });
    const head = makeMiniNode('head', {}, [safeMeta, csrfMeta]);
    const article = makeMiniNode('article', {}, [
      makeMiniNode('p', {}, [makeText('Main article text '.repeat(40))]),
    ]);
    const body = makeMiniNode('body', {}, [article]);
    const htmlEl = makeMiniNode('html', {}, [head, body]);

    const doc = {
      title: 'T'.repeat(500),
      documentElement: htmlEl,
      head,
      body,
      createElement(tag) { return makeMiniNode(tag); },
      createTextNode(text) { return makeText(text); },
      querySelector(sel) { return sel === 'article' ? article : null; },
      querySelectorAll(sel) { return sel === 'article' ? [article] : []; },
    };

    const res = runCaptureInVm({
      href: `https://example.com/news?q=${'z'.repeat(2500)}`,
      protocol: 'https:',
      selection: 'Selected passage '.repeat(4),
      doc,
    });

    assert.equal(res.ok, true);
    assert.equal(res.url, 'https://example.com/news', 'oversized query URL should strip query string');
    assert.equal(res.title.length, 400, 'title should be capped at 400 chars');
    assert.ok(res.selectionText.startsWith('Selected passage'));
    assert.ok(res.html.includes('<article>'));
    assert.equal(res.html.includes('csrf-token'), false, 'sensitive csrf meta tag must be stripped');
    assert.ok(res.html.includes('description'), 'safe description meta tag should remain');
  });
});

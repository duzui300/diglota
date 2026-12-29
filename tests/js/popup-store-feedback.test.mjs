import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { ACTIONS, DEFAULT_CHOICE, DEFAULT_SUBMIT_LABEL, STORAGE_KEYS } from '../../packages/extension/lib/contracts.js';
import { createPopupStore, POPUP_EVENTS } from '../../packages/extension/lib/popup-store.js';
import { createPopupFeedback } from '../../packages/extension/lib/popup-feedback.js';
import { createPopupController } from '../../packages/extension/popup.js';
import { STORAGE_SERVER_KEY } from '../../packages/extension/options.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '../..');

function createMockElement(id = '', extra = {}) {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const el = {
    id,
    hidden: false,
    disabled: false,
    value: '',
    textContent: '',
    innerHTML: '',
    title: '',
    dataset: {},
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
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
    setAttribute(k, v) {
      attrs.set(k, String(v));
    },
    getAttribute(k) {
      return attrs.has(k) ? attrs.get(k) : null;
    },
    removeAttribute(k) {
      attrs.delete(k);
    },
    hasAttribute(k) {
      return attrs.has(k);
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    async trigger(type, event = {}) {
      for (const fn of [...(listeners.get(type) || [])]) {
        await fn({ target: el, ...event });
      }
    },
    querySelector: () => null,
    querySelectorAll: () => [],
    contains: (other) => other === el,
    closest: () => null,
    scrollIntoView() {},
    focus() {},
    ...extra,
  };
  return el;
}

function createPopupDomHarness() {
  const byId = new Map();
  let activeElement = null;

  const register = (id, extra = {}) => {
    const el = createMockElement(id, {
      focus() {
        activeElement = el;
      },
      ...extra,
    });
    if (id) byId.set(id, el);
    return el;
  };

  for (const id of [
    'btn-theme', 'status-pill', 'status-text', 'status-sr', 'llm-warning',
    'btn-submit', 'submit-error', 'offline-panel', 'offline-title', 'offline-desc',
    'capture-section', 'weave-section', 'weave-controls-host', 'jobs-section',
    'jobs-list', 'jobs-error', 'btn-open-library', 'capture-loading',
    'capture-error', 'capture-error-text', 'capture-ready', 'clip-title',
    'clip-meta', 'clip-warnings', 'clip-lang-mismatch', 'excerpt-box',
    'clip-excerpt', 'edit-text-field', 'clip-text', 'mode-chips',
    'selection-hint', 'clip-pair-row', 'clip-pair-base', 'clip-pair-target',
    'clip-pair-swap',
  ]) {
    register(id);
  }

  byId.get('submit-error').hidden = true;
  byId.get('jobs-error').hidden = true;
  byId.get('llm-warning').hidden = true;
  byId.get('offline-panel').hidden = true;
  byId.get('capture-error').hidden = true;

  const modePage = createMockElement('', { dataset: { mode: 'page' } });
  const modeSel = createMockElement('', { dataset: { mode: 'selection' } });
  const modeEdit = createMockElement('', { dataset: { mode: 'edit' } });
  byId.get('mode-chips').querySelector = (s) => (s === '[data-mode="selection"]' ? modeSel : null);
  byId.get('mode-chips').querySelectorAll = (s) => (s === '[data-mode]' ? [modePage, modeSel, modeEdit] : []);

  const doc = {
    get activeElement() {
      return activeElement;
    },
    set activeElement(el) {
      activeElement = el;
    },
    documentElement: { dataset: {} },
    getElementById: (id) => byId.get(id) || null,
    querySelector: (sel) => (sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null),
    querySelectorAll: () => [],
  };

  return { doc, byId, modePage, modeSel, modeEdit };
}

describe('packages/extension/lib/popup-store.js', () => {
  it('encapsulates popup state transitions behind explicit accessors, mutators, facade, and event channel', () => {
    const store = createPopupStore();
    assert.equal(store.getBaseUrl(), null);
    assert.equal(store.getMode(), 'page');
    assert.deepEqual(store.getChoice(), { ...DEFAULT_CHOICE });
    assert.equal(store.isSubmitting(), false);

    // Connection lifecycle
    const apiFn = async () => ({});
    store.setConnection({ baseUrl: 'http://127.0.0.1:8787', status: { weave_ready: true }, api: apiFn });
    assert.equal(store.getBaseUrl(), 'http://127.0.0.1:8787');
    assert.equal(store.getApi(), apiFn);
    assert.equal(store.getStatus().weave_ready, true);

    store.clearConnection();
    assert.equal(store.getBaseUrl(), null);
    assert.equal(store.getStatus(), null);
    assert.equal(store.getApi(), null);

    // Choice copy isolation & mergeChoice
    store.mergeChoice({ level: 'B2' });
    const choiceCopy = store.getChoice();
    choiceCopy.level = 'MUTATED';
    assert.equal(store.getChoice().level, 'B2', 'mutating getChoice() return value must not mutate store');

    // Inspect duplicate clearing & sequence counters
    store.setInspect({ ok: true, title: 'Article', duplicate: { slug: 'dup-1', title: 'Dup' } });
    store.clearInspectDuplicate();
    assert.equal(store.getInspect().duplicate, null);
    assert.equal(store.nextInspectSeq(), 1);
    assert.equal(store.nextInspectSeq(), 2);
    assert.equal(store.nextBootSeq(), 1);

    // Jobs & status tracking
    store.setJobs([{ id: 'j1', status: 'running' }, { id: 'j2', status: 'done' }]);
    assert.equal(store.findJob('j2')?.status, 'done');
    assert.equal(store.findJob('missing'), null);
    store.setJobStatusTracking(new Map([['j1', 'running']]), true);
    assert.equal(store.isJobStatusesInitialized(), true);
    assert.equal(store.getLastJobStatuses().get('j1'), 'running');

    // Unidirectional event channel & unsubscribe
    const received = [];
    const unsubscribe = store.on(POPUP_EVENTS.INSPECT_NEEDED, (payload) => received.push(payload));
    store.emit(POPUP_EVENTS.INSPECT_NEEDED, { reason: 'pair-change' });
    assert.deepEqual(received, [{ reason: 'pair-change' }]);
    unsubscribe();
    store.emit(POPUP_EVENTS.INSPECT_NEEDED, { reason: 'after-unsub' });
    assert.equal(received.length, 1);

    // DUPLICATE_CLEARED event channel
    assert.equal(POPUP_EVENTS.DUPLICATE_CLEARED, 'duplicateCleared');
    let dupClearedCount = 0;
    const unsubDup = store.on(POPUP_EVENTS.DUPLICATE_CLEARED, () => { dupClearedCount += 1; });
    store.emit(POPUP_EVENTS.DUPLICATE_CLEARED);
    assert.equal(dupClearedCount, 1);
    unsubDup();

    // Compatible state facade delegates reads and writes
    const facade = store.createStateFacade();
    facade.mode = 'edit';
    facade.theme = 'night';
    facade.submitting = true;
    assert.equal(store.getMode(), 'edit');
    assert.equal(store.getTheme(), 'night');
    assert.equal(store.isSubmitting(), true);
  });
});

describe('packages/extension/lib/popup-feedback.js', () => {
  it('owns #submit-error, #jobs-error, #status-pill, #llm-warning, #btn-submit busy state, and deduplicated announcements', () => {
    const { doc, byId } = createPopupDomHarness();
    const store = createPopupStore();
    const announcements = [];
    const feedback = createPopupFeedback({
      doc,
      store,
      announceImpl: (text, opts) => announcements.push({ text, politeness: opts?.politeness || 'polite' }),
    });

    // Status pill
    feedback.setStatusPill({ online: true, text: 'EN → ES · web', title: 'Connected to http://127.0.0.1:8787' });
    assert.equal(byId.get('status-pill').classList.contains('is-online'), true);
    assert.equal(byId.get('status-pill').classList.contains('is-offline'), false);
    assert.equal(byId.get('status-text').textContent, 'EN → ES · web');
    assert.match(byId.get('status-sr').textContent, /Connected to http:\/\/127\.0\.0\.1:8787/);

    feedback.setStatusPill({ online: false, text: 'Offline', title: 'Not running' });
    assert.equal(byId.get('status-pill').classList.contains('is-offline'), true);
    assert.match(byId.get('status-sr').textContent, /Disconnected\. Not running/);

    // LLM warning & deduplicated announcement
    feedback.setLlmWarningVisible(true);
    feedback.setLlmWarningVisible(true);
    assert.equal(byId.get('llm-warning').hidden, false);
    assert.equal(announcements.length, 1, 'duplicate llm-warning announcement must be deduplicated');
    assert.equal(announcements[0].politeness, 'assertive');

    feedback.setLlmWarningVisible(false);
    assert.equal(byId.get('llm-warning').hidden, true);
    feedback.setLlmWarningVisible(true);
    assert.equal(announcements.length, 2, 're-showing llm-warning after hiding must announce again');

    // Submit error & field error binding
    const clipText = byId.get('clip-text');
    feedback.showSubmitFieldError(clipText, 'Enter or paste article text before weaving.');
    assert.equal(byId.get('submit-error').hidden, false);
    assert.equal(clipText.getAttribute('aria-invalid'), 'true');
    feedback.clearSubmitError({ fieldEl: clipText });
    assert.equal(byId.get('submit-error').hidden, true);
    assert.equal(clipText.getAttribute('aria-invalid'), null);

    // Jobs error isolated from submit error
    feedback.showJobsError('Could not cancel job.');
    assert.equal(byId.get('jobs-error').hidden, false);
    assert.equal(byId.get('jobs-error').textContent, 'Could not cancel job.');
    assert.equal(byId.get('submit-error').hidden, true);
    feedback.clearJobsError();
    assert.equal(byId.get('jobs-error').hidden, true);

    // Submit button busy / queued / reset states
    const btn = byId.get('btn-submit');
    feedback.setSubmitBusy();
    assert.equal(feedback.isSubmitBusy(), true);
    assert.equal(btn.getAttribute('aria-disabled'), 'true');
    assert.equal(btn.getAttribute('aria-busy'), 'true');

    feedback.setSubmitQueued();
    assert.equal(btn.textContent, 'Queued in Diglota');
    assert.equal(btn.getAttribute('aria-disabled'), 'true');
    assert.equal(btn.getAttribute('aria-busy'), null);

    feedback.resetSubmitAfterError({ label: DEFAULT_SUBMIT_LABEL });
    assert.equal(btn.textContent, DEFAULT_SUBMIT_LABEL);
    assert.equal(btn.getAttribute('aria-disabled'), null);
  });
});

describe('Popup error clearing & focus preservation across mode switches, pair switches, submit, and cancel', () => {
  it('clears #submit-error across mode switches and pair switches, and preserves focus on submit, pair switch, and cancel', async () => {
    const { doc, byId } = createPopupDomHarness();
    let failPairSwitch = true;
    let cancelShouldFail = true;

    const chromeApi = {
      storage: { local: { get: async () => ({}), set: async () => {} } },
      runtime: {
        sendMessage: async (msg) => {
          if (msg.action === ACTIONS.CANCEL_JOB) {
            if (cancelShouldFail) return { ok: false, error: 'Cancel rejected' };
            return { ok: true, jobs: [] };
          }
          return { ok: true, jobs: [] };
        },
      },
    };

    const apiClient = async (endpoint, init = {}) => {
      if (endpoint === '/api/import/pair') {
        if (failPairSwitch) throw new Error('Pair switch failed');
        const [b, t] = init.body.active_pair.split('-');
        const names = { en: 'English', es: 'Spanish', fr: 'French' };
        return {
          ok: true,
          active_pair: init.body.active_pair,
          language: { base: { code: b, name: names[b] }, target: { code: t, name: names[t] } },
          weave_ready: true,
          options: { levels: [], amounts: [], weaves: [] },
        };
      }
      if (endpoint === '/api/import/inspect') {
        return { ok: true, title: 'Demo', words: 140, paragraphs: 2, lang: 'en', plain_text: 'Body', excerpt: 'Body' };
      }
      return {};
    };

    const ctrl = createPopupController({
      doc,
      win: { matchMedia: () => ({ matches: true }), addEventListener() {} },
      chromeApi,
      submitImportAndTrackImpl: async ({ onJobsUpdate }) => {
        onJobsUpdate?.([{ id: 'j-focus', status: 'queued', title: 'Demo' }]);
        return { queued: { job_id: 'j-focus' }, job: { id: 'j-focus', status: 'queued' }, jobs: [] };
      },
    });

    ctrl.store.setConnection({
      baseUrl: 'http://127.0.0.1:8787',
      api: apiClient,
      status: {
        weave_ready: true,
        mode: 'web',
        active_pair: 'en-es',
        language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
        profiles: [
          { code: 'en', name: 'English' },
          { code: 'es', name: 'Spanish' },
          { code: 'fr', name: 'French' },
        ],
      },
    });
    ctrl.store.setCapture({
      ok: true,
      url: 'https://example.com/demo',
      title: 'Demo',
      html: '<article><p>Demo prose</p></article>',
      fullCaptured: true,
    });

    // 1. Pair switch error sets #submit-error and restores focus to #clip-pair-target
    const targetSelect = byId.get('clip-pair-target');
    targetSelect.focus();
    await ctrl.handlePairChange('en-fr', { source: 'target' });
    assert.equal(byId.get('submit-error').hidden, false);
    assert.match(byId.get('submit-error').textContent, /Pair switch failed/);
    assert.equal(doc.activeElement, targetSelect, 'focus must be restored to #clip-pair-target after pair error');

    // 2. Subsequent successful pair switch clears #submit-error and restores focus
    failPairSwitch = false;
    targetSelect.focus();
    await ctrl.handlePairChange('en-fr', { source: 'target' });
    assert.equal(byId.get('submit-error').hidden, true, 'successful pair switch must clear stale #submit-error');
    assert.equal(doc.activeElement, targetSelect, 'focus must be restored to #clip-pair-target after pair switch');

    // 3. Empty edit-mode submit sets field error on #clip-text; mode switch clears it
    byId.get('clip-text').value = 'Initial text';
    ctrl.setMode('edit');
    byId.get('clip-text').value = '   ';
    await ctrl.handleSubmit();
    assert.equal(byId.get('submit-error').hidden, false);
    assert.equal(byId.get('clip-text').getAttribute('aria-invalid'), 'true');

    ctrl.setMode('page');
    assert.equal(byId.get('submit-error').hidden, true, 'mode switch must clear #submit-error');
    assert.equal(byId.get('clip-text').getAttribute('aria-invalid'), null);

    // 4. Successful submit moves focus from #btn-submit to cancel button / fallback
    const cancelBtn = createMockElement('cancel-btn', {
      dataset: { jobCancel: 'j-focus' },
      closest: (sel) => (sel === '[data-job-id]' ? { dataset: { jobId: 'j-focus' } } : null),
      focus() { doc.activeElement = cancelBtn; },
    });
    byId.get('jobs-list').querySelectorAll = (sel) => (sel === '[data-job-cancel]' ? [cancelBtn] : []);

    byId.get('clip-text').value = 'Ready to weave article text.';
    ctrl.setMode('edit');
    const submitBtn = byId.get('btn-submit');
    submitBtn.focus();
    await ctrl.handleSubmit();
    assert.equal(submitBtn.textContent, 'Queued in Diglota');
    assert.equal(doc.activeElement, byId.get('btn-open-library'), 'focus must move to fallback control after queued submit');

    // 5. Cancel job failure writes to #jobs-error (not #submit-error) and preserves focus on cancel button
    cancelBtn.focus();
    await cancelBtn.trigger('click');
    assert.equal(byId.get('jobs-error').hidden, false);
    assert.equal(byId.get('jobs-error').textContent, 'Cancel rejected');
    assert.equal(byId.get('submit-error').hidden, true);
    assert.equal(doc.activeElement, cancelBtn, 'focus must stay on cancel button after cancel failure');
    ctrl.stopPopupPolling();
  });
});

describe('Extension popup modularization invariants', () => {
  it('enforces single feedback owner, acyclic controller init, shared server key, and capture bridge usage', () => {
    const extRoot = path.join(REPO_ROOT, 'packages/extension');

    // 1. Only lib/popup-feedback.js queries or mutates #submit-error and #jobs-error
    const popupControllers = [
      'popup.js',
      'lib/popup-capture.js',
      'lib/popup-capture-view.js',
      'lib/popup-capture-request.js',
      'lib/popup-pair.js',
      'lib/popup-pair-helpers.js',
      'lib/popup-jobs.js',
      'lib/popup-submit.js',
    ];
    for (const rel of popupControllers) {
      const src = fs.readFileSync(path.join(extRoot, rel), 'utf8');
      assert.equal(src.includes('#submit-error'), false, `${rel} must not reference #submit-error directly`);
      assert.equal(src.includes('#jobs-error'), false, `${rel} must not reference #jobs-error directly`);
    }
    const feedbackSrc = fs.readFileSync(path.join(extRoot, 'lib/popup-feedback.js'), 'utf8');
    assert.equal(feedbackSrc.includes('#submit-error'), true);
    assert.equal(feedbackSrc.includes('#jobs-error'), true);

    // 1b. Only lib/popup-capture-view.js queries or mutates #clip-warnings and .clip-duplicate-notice
    const nonWarningOwners = [
      'popup.js',
      'lib/popup-capture.js',
      'lib/popup-capture-request.js',
      'lib/popup-pair.js',
      'lib/popup-pair-helpers.js',
      'lib/popup-jobs.js',
      'lib/popup-submit.js',
      'lib/popup-feedback.js',
      'lib/popup-store.js',
    ];
    for (const rel of nonWarningOwners) {
      const src = fs.readFileSync(path.join(extRoot, rel), 'utf8');
      assert.equal(src.includes('#clip-warnings'), false, `${rel} must not reference #clip-warnings directly`);
      assert.equal(src.includes('.clip-duplicate-notice'), false, `${rel} must not reference .clip-duplicate-notice directly`);
      assert.equal(src.includes('clip-duplicate-notice'), false, `${rel} must not reference clip-duplicate-notice directly`);
    }
    const captureViewSrc = fs.readFileSync(path.join(extRoot, 'lib/popup-capture-view.js'), 'utf8');
    assert.equal(captureViewSrc.includes('#clip-warnings'), true);
    assert.equal(captureViewSrc.includes('clip-duplicate-notice'), true);

    // 2. popup.js declares pairCtrl and captureCtrl with no forward reference to captureCtrl
    const popupSrc = fs.readFileSync(path.join(extRoot, 'popup.js'), 'utf8');
    const captureDeclIdx = popupSrc.indexOf('const captureCtrl = createPopupCaptureController');
    assert.ok(captureDeclIdx > 0, 'popup.js must declare captureCtrl');
    const beforeCaptureDecl = popupSrc.slice(0, captureDeclIdx);
    assert.equal(beforeCaptureDecl.includes('captureCtrl.'), false, 'popup.js must not reference captureCtrl before declaration');
    assert.match(popupSrc, /POPUP_EVENTS\.DUPLICATE_CLEARED/);

    // 3. No popup sub-controller mutates raw state.* fields
    for (const rel of [
      'lib/popup-capture.js',
      'lib/popup-capture-view.js',
      'lib/popup-capture-request.js',
      'lib/popup-pair.js',
      'lib/popup-pair-helpers.js',
      'lib/popup-jobs.js',
      'lib/popup-submit.js',
    ]) {
      const src = fs.readFileSync(path.join(extRoot, rel), 'utf8');
      assert.equal(/\bstate\.\w+/.test(src), false, `${rel} must use store methods instead of raw state.* access`);
    }

    // 4. options.js derives STORAGE_SERVER_KEY from STORAGE_KEYS.serverUrl
    assert.equal(STORAGE_SERVER_KEY, STORAGE_KEYS.serverUrl);
    const optionsSrc = fs.readFileSync(path.join(extRoot, 'options.js'), 'utf8');
    assert.equal(optionsSrc.includes("'diglota.serverUrl'"), false, 'options.js must not duplicate diglota.serverUrl literal');
    assert.match(optionsSrc, /STORAGE_KEYS\.serverUrl/);

    // 5. sw-context-menu.js uses runCaptureBridge instead of calling executeScript directly
    const swCtxSrc = fs.readFileSync(path.join(extRoot, 'lib/sw-context-menu.js'), 'utf8');
    assert.equal(swCtxSrc.includes('executeScript'), false, 'sw-context-menu.js must use runCaptureBridge instead of executeScript');
    assert.match(swCtxSrc, /runCaptureBridge\(chromeApi,\s*\{\s*tabId:\s*tab\.id\s*\},\s*CAPTURE_MODES\.CAPTURE\)/);
  });
});

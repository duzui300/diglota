import { $, $$, announce, clearFieldError, setFieldError } from './vendor/dom.js';
import { isAriaDisabled, runFocusPreservingAction, setAriaDisabled } from './vendor/busy-action.js';
import { installGlobalErrorHandlers, logError, logWarn } from './vendor/diag.js';
import { createApiClient } from './vendor/api.js';
import { bindWeaveControls, renderWeaveControlsHtml } from './vendor/weave-controls.js';
import {
  THEME_LABELS,
  THEME_STORAGE_KEY,
  applyThemeToDocument,
  nextTheme,
  resolveTheme,
} from './vendor/theme.js';
import { capSourceUrl, capText, capTitleHint } from './lib/payload.js';
import {
  ACTIONS,
  DEFAULT_CHOICE,
  DEFAULT_SUBMIT_LABEL,
  isFocusWithin,
  isWeaveReady,
  pairCodeFromStatus,
  targetLabelFromStatus,
} from './lib/contracts.js';
import { submitImportAndTrack } from './lib/import-pipeline.js';
import { createPopupJobsController } from './lib/popup-jobs.js';
import { createPopupCaptureController } from './lib/popup-capture.js';
import { createPopupPairController } from './lib/popup-pair.js';

export function createPopupController({
  doc = typeof document !== 'undefined' ? document : null,
  win = typeof window !== 'undefined' ? window : null,
  chromeApi = typeof chrome !== 'undefined' ? chrome : null,
  createApiClientImpl = createApiClient,
  submitImportAndTrackImpl = submitImportAndTrack,
} = {}) {
  const query = (sel, root = doc) => (root ? $(sel, root) : null);
  const queryAll = (sel, root = doc) => (root ? $$(sel, root) : []);

  const state = {
    baseUrl: null,
    status: null,
    api: null,
    options: null,
    choice: { ...DEFAULT_CHOICE },
    capture: null,
    inspect: null,
    inspectSeq: 0,
    inspectController: null,
    bootSeq: 0,
    submitting: false,
    mode: 'page',
    jobs: [],
    lastJobStatuses: new Map(),
    jobStatusesInitialized: false,
    lastAnnouncements: new Map(),
    theme: 'paper',
  };

  function announceOnce(key, message, { politeness = 'polite' } = {}) {
    const text = String(message ?? '').trim();
    if (!text) {
      state.lastAnnouncements.delete(key);
      return;
    }
    if (state.lastAnnouncements.get(key) === text) return;
    state.lastAnnouncements.set(key, text);
    announce(text, { politeness });
  }

  function isFocusableTarget(el) {
    if (!el || typeof el.focus !== 'function' || el.disabled || el.hidden) return false;
    if (typeof el.closest === 'function' && el.closest('[hidden]')) return false;
    return true;
  }

  function moveFocusIfLost(sourceEl, fallbackTargets = [], { force = false } = {}) {
    if (!doc) return false;
    if (!force && !isFocusWithin(doc, sourceEl)) return false;
    for (const candidate of fallbackTargets) {
      const target = typeof candidate === 'function' ? candidate() : candidate;
      if (isFocusableTarget(target)) {
        target.focus();
        return true;
      }
    }
    return false;
  }

  function sendBg(payload) {
    return chromeApi.runtime.sendMessage(payload);
  }

  function applyTheme(theme) {
    state.theme = applyThemeToDocument(theme, doc);
    const btn = query('#btn-theme');
    const label = THEME_LABELS[state.theme] || 'Paper';
    if (btn) {
      btn.textContent = label;
      if (typeof btn.setAttribute === 'function') {
        btn.setAttribute('aria-label', `${label}, cycle theme`);
      }
    }
  }

  async function initTheme() {
    const stored = await chromeApi.storage.local.get([THEME_STORAGE_KEY]);
    applyTheme(resolveTheme(stored[THEME_STORAGE_KEY], win));
  }

  async function cycleTheme() {
    const next = nextTheme(state.theme);
    applyTheme(next);
    await chromeApi.storage.local.set({ [THEME_STORAGE_KEY]: next });
  }

  function setStatusPill({ online, text, title }) {
    const pill = query('#status-pill');
    const label = query('#status-text');
    const sr = query('#status-sr');
    if (pill) {
      pill.classList.toggle('is-online', Boolean(online));
      pill.classList.toggle('is-offline', online === false);
      if (title) pill.title = title;
    }
    if (label) label.textContent = text;
    if (sr) {
      if (online === true) sr.textContent = title ? `${title}. ` : 'Connected. ';
      else if (online === false) sr.textContent = title ? `Disconnected. ${title}. ` : 'Disconnected. ';
      else sr.textContent = '';
    }
  }

  function setLlmWarningVisible(visible) {
    const warning = query('#llm-warning');
    if (!warning) return;
    warning.hidden = !visible;
    if (visible) {
      announceOnce(
        'llm-warning',
        'Connect an AI model to weave pages. Diglota is connected, but no weaving model is configured yet.',
        { politeness: 'assertive' },
      );
    } else {
      state.lastAnnouncements.delete('llm-warning');
    }
  }

  function updateSubmitEnabled() {
    const btn = query('#btn-submit');
    if (!btn) return;
    if (state.submitting) {
      setAriaDisabled(btn, true, { busy: true });
      return;
    }
    setAriaDisabled(btn, false, { busy: false });
    const ready = Boolean(state.baseUrl && isWeaveReady(state.status));
    let hasContent = false;
    if (state.mode === 'page') {
      hasContent = Boolean(state.inspect?.ok && (state.capture?.html || state.capture?.fallbackText));
    } else if (state.mode === 'selection') {
      hasContent = Boolean(state.inspect?.ok && state.capture?.selectionText);
    } else {
      hasContent = Boolean((query('#clip-text')?.value || '').trim().length > 0);
    }
    btn.disabled = !(ready && hasContent);
    if (!btn.disabled) btn.textContent = DEFAULT_SUBMIT_LABEL;
  }

  function renderWeaveSection({ initialPreview = null } = {}) {
    const host = query('#weave-controls-host');
    if (!host || !state.options) return;
    const targetLabel = targetLabelFromStatus(state.status);
    const targetLang = state.status?.language?.target?.code || '';
    host.innerHTML = renderWeaveControlsHtml(state.options, state.choice, { targetLabel, targetLang });
    bindWeaveControls(host, state.options, state.choice, {
      targetLang,
      initialPreview,
      fetchPreview: (body) => state.api('/api/import/preview', { method: 'POST', body }),
      onChange: (choice) => {
        updateSubmitEnabled();
        sendBg({ action: ACTIONS.SAVE_CHOICE, choice: { ...choice } }).catch((err) => {
          logWarn('popup', 'Failed to persist weave choice', err);
        });
      },
    });
  }

  function renderWeaveOptionsError(seq) {
    const host = query('#weave-controls-host');
    if (!host) return;
    host.innerHTML = `<div class="error-box">
      <p role="alert">Could not load weave options from Diglota.</p>
      <div class="row" style="margin-top:8px">
        <button type="button" class="btn sm" id="btn-retry-options">Retry</button>
      </div>
    </div>`;
    const retryBtn = query('#btn-retry-options', host);
    if (!retryBtn) return;
    retryBtn.addEventListener('click', () => {
      if (!state.api) return;
      const retryHadFocus = Boolean(doc && doc.activeElement === retryBtn);
      runFocusPreservingAction(retryBtn, async () => {
        try {
          const options = await state.api('/api/import/options');
          if (seq !== state.bootSeq) return;
          state.options = options;
          if (options) {
            renderWeaveSection();
            if (retryHadFocus) {
              const firstInteractive = query(
                'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
                host,
              );
              firstInteractive?.focus?.();
            }
          } else {
            renderWeaveOptionsError(seq);
            if (retryHadFocus) query('#btn-retry-options', host)?.focus?.();
          }
        } catch (err) {
          logWarn('popup', 'Retry loading import options failed', err);
          if (seq !== state.bootSeq) return;
          renderWeaveOptionsError(seq);
          if (retryHadFocus) query('#btn-retry-options', host)?.focus?.();
        }
      });
    });
  }

  function handleSwitchToPaste({ title = '', text = '' } = {}) {
    const titleInput = query('#clip-title');
    if (titleInput && title) {
      titleInput.value = title;
      if (titleInput.dataset) titleInput.dataset.edited = '1';
    }
    const clipText = query('#clip-text');
    if (clipText && text) {
      clipText.value = text;
      if (clipText.dataset) clipText.dataset.edited = '1';
    }
    captureCtrl.setMode('edit');
    updateSubmitEnabled();
    if (clipText && typeof clipText.focus === 'function') {
      clipText.focus();
    }
    const reduced = Boolean(win?.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
    query('#capture-section')?.scrollIntoView?.({ behavior: reduced ? 'auto' : 'smooth', block: 'nearest' });
  }

  const jobsCtrl = createPopupJobsController({
    state,
    doc,
    sendBg,
    moveFocusIfLost,
    onSwitchToPaste: handleSwitchToPaste,
    submitImportAndTrackImpl,
  });

  function onStatusRefreshed({ initialPreview = null } = {}) {
    const modeTag = state.status?.mode || 'web';
    setStatusPill({
      online: true,
      text: `${pairCodeFromStatus(state.status)} · ${modeTag}`,
      title: `Connected to ${state.baseUrl}`,
    });
    setLlmWarningVisible(!isWeaveReady(state.status));
    if (state.options) renderWeaveSection({ initialPreview });
    jobsCtrl.renderJobs();
    updateSubmitEnabled();
  }

  const pairCtrl = createPopupPairController({
    state,
    doc,
    announceOnce,
    moveFocusIfLost,
    onStatusRefreshed,
    onInspectNeeded: () => captureCtrl.inspectCurrentMode(),
  });

  const captureCtrl = createPopupCaptureController({
    state,
    doc,
    chromeApi,
    announceOnce,
    moveFocusIfLost,
    onStateChange: ({ inspect, updateMismatch = false } = {}) => {
      if (updateMismatch) pairCtrl.renderLangMismatch(inspect);
      updateSubmitEnabled();
    },
  });

  function buildSubmitBody(errEl) {
    const baseFields = {
      source_url: capSourceUrl(state.capture?.url),
      title_hint: capTitleHint(query('#clip-title')?.value),
      level: state.choice.level,
      ratio: state.choice.ratio,
      weave: state.choice.weave,
    };
    if (state.mode === 'page' && state.capture?.html) return { html: state.capture.html, ...baseFields };
    if (state.mode === 'page' && state.capture?.fallbackText) {
      return { text: capText(state.capture.fallbackText), ...baseFields };
    }
    if (state.mode === 'selection') return { text: capText(state.capture?.selectionText) || '', ...baseFields };
    const clipText = query('#clip-text');
    const edited = capText(clipText?.value);
    if (!edited) {
      setFieldError(clipText, errEl, 'Enter or paste article text before weaving.');
      return null;
    }
    clearFieldError(clipText, errEl);
    return { text: edited, ...baseFields };
  }

  async function handleSubmit() {
    if (!state.api) return;
    const btn = query('#btn-submit');
    if (state.submitting || isAriaDisabled(btn)) return;
    const errEl = query('#submit-error');
    errEl.hidden = true;
    const body = buildSubmitBody(errEl);
    if (!body) return;

    const submitHadFocus = Boolean(doc && doc.activeElement === btn);
    state.submitting = true;
    setAriaDisabled(btn, true, { busy: true });
    btn.innerHTML = '<span class="spinner" aria-hidden="true"></span> Starting weave…';

    let result;
    try {
      result = await submitImportAndTrackImpl({
        apiClient: state.api,
        body,
        titleFallback: state.inspect?.title || 'Current page',
        activePair: state.status?.active_pair || state.status?.language_pair || null,
        baseUrl: state.baseUrl,
        targetLabel: targetLabelFromStatus(state.status),
        logScope: 'popup',
        trackJob: async (job, opts) => {
          const trackRes = await sendBg({
            action: ACTIONS.TRACK_JOB,
            job,
            baseUrl: opts.baseUrl,
            targetLabel: opts.targetLabel,
          });
          return trackRes && Array.isArray(trackRes.jobs) ? trackRes.jobs : null;
        },
        onJobsUpdate: (jobs) => {
          state.jobs = jobs;
          jobsCtrl.renderJobs();
        },
      });
    } catch (err) {
      state.submitting = false;
      setAriaDisabled(btn, false, { busy: false });
      errEl.textContent = err?.message || 'Failed to start weave.';
      errEl.hidden = false;
      btn.textContent = DEFAULT_SUBMIT_LABEL;
      updateSubmitEnabled();
      if (submitHadFocus && !btn.disabled && typeof btn.focus === 'function') {
        btn.focus();
      }
      return;
    }

    state.submitting = false;
    btn.textContent = 'Queued in Diglota';
    setAriaDisabled(btn, true, { busy: false });
    moveFocusIfLost(
      btn,
      [
        () => query(`[data-job-id="${result.queued.job_id}"] [data-job-cancel]`),
        () => query('[data-job-cancel]'),
        () => query('#btn-open-library'),
      ],
      { force: submitHadFocus },
    );
    const reduced = Boolean(win?.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
    query('#jobs-section')?.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'nearest' });
  }

  function hydrateBackgroundState(seq, isPolled) {
    return sendBg({ action: ACTIONS.GET_STATE })
      .catch((err) => {
        logWarn('popup', 'Failed to read background extension state', err);
        return null;
      })
      .then((bgState) => {
        if (seq !== state.bootSeq || !bgState?.ok) return;
        state.choice = { ...state.choice, ...(bgState.choice || {}) };
        if (!isPolled()) {
          state.jobs = Array.isArray(bgState.jobs) ? bgState.jobs : [];
          jobsCtrl.renderJobs();
        }
      });
  }

  function renderOfflineState(discovered) {
    state.baseUrl = null;
    state.status = null;
    state.api = null;
    const isRefused = discovered?.code === 'origin_refused';
    setStatusPill({
      online: false,
      text: isRefused ? 'Origin refused' : 'Offline',
      title: discovered?.error || 'Diglota server not found',
    });
    const titleText = isRefused ? 'Extension origin refused' : 'Diglota is not running';
    const descText = isRefused
      ? 'Diglota rejected requests from this extension. Open Server settings to copy your extension ID and add it to DIGLOT_ALLOWED_EXTENSION_IDS.'
      : 'Start the Diglota web server or Windows desktop app on this machine, then retry.';
    const offlineTitle = query('#offline-title');
    const offlineDesc = query('#offline-desc');
    if (offlineTitle) offlineTitle.textContent = titleText;
    if (offlineDesc) offlineDesc.textContent = descText;
    query('#offline-panel').hidden = false;
    setLlmWarningVisible(false);
    query('#capture-section').hidden = true;
    query('#weave-section').hidden = true;
    announceOnce('offline-panel', `${titleText}. ${descText}`, { politeness: 'assertive' });
  }

  function activateOnlineState(discovered) {
    state.baseUrl = discovered.baseUrl;
    state.status = discovered.status;
    state.api = createApiClientImpl({ baseUrl: state.baseUrl });
    setStatusPill({
      online: true,
      text: `${pairCodeFromStatus(state.status)} · ${state.status?.mode || 'web'}`,
      title: `Connected to ${state.baseUrl}`,
    });
    const offlinePanel = query('#offline-panel');
    const offlineHadFocus = Boolean(offlinePanel && !offlinePanel.hidden && isFocusWithin(doc, offlinePanel));
    offlinePanel.hidden = true;
    state.lastAnnouncements.delete('offline-panel');
    setLlmWarningVisible(!isWeaveReady(state.status));
    query('#capture-section').hidden = false;
    query('#weave-section').hidden = false;
    if (offlineHadFocus) {
      moveFocusIfLost(
        offlinePanel,
        [
          () => query('#clip-title'),
          () => query('[data-mode].active', query('#mode-chips')),
          () => query('[data-mode]', query('#mode-chips')),
        ],
        { force: true },
      );
    }
    pairCtrl.renderPairSelector();
  }

  function loadInitialOptions(seq, bgStateReady) {
    const optionsPromise = state.api('/api/import/options').catch((err) => {
      logWarn('popup', 'Failed to load import options', err);
      return null;
    });
    return Promise.all([optionsPromise, bgStateReady]).then(([options]) => {
      if (seq !== state.bootSeq) return;
      state.options = options;
      if (options) renderWeaveSection();
      else renderWeaveOptionsError(seq);
    });
  }

  function runInitialCapture(seq, capturePromise) {
    return capturePromise.then((captured) => {
      if (seq !== state.bootSeq) return;
      state.capture = captured;
      if (captureCtrl.updateSelectionHint(captured)) captureCtrl.setMode('selection');
      else if (captured?.ok) captureCtrl.setMode('page');
      else captureCtrl.showCaptureError(captured?.reason || 'Cannot capture this page.');
    });
  }

  function runInitialJobPoll(seq, markPolled) {
    return sendBg({ action: ACTIONS.POLL_NOW })
      .catch((err) => {
        logWarn('popup', 'Initial background job poll failed', err);
        return null;
      })
      .then((polled) => {
        if (seq !== state.bootSeq || !Array.isArray(polled?.jobs)) return;
        markPolled();
        state.jobs = polled.jobs;
        jobsCtrl.renderJobs();
      });
  }

  async function boot() {
    const seq = ++state.bootSeq;
    const themePromise = initTheme().catch((err) => logWarn('popup', 'Failed to initialize theme', err));
    sendBg({ action: ACTIONS.CLEAR_BADGE }).catch((err) => logWarn('popup', 'Failed to clear extension badge', err));
    setStatusPill({ online: null, text: 'Connecting…' });

    let jobsPolled = false;
    const bgStateReady = hydrateBackgroundState(seq, () => jobsPolled);
    const discoverPromise = sendBg({ action: ACTIONS.DISCOVER }).catch((err) => {
      logWarn('popup', 'Failed to discover Diglota server', err);
      return null;
    });
    const capturePromise = captureCtrl.captureActiveTab().catch((err) => ({
      ok: false,
      code: 'capture_error',
      reason: String(err?.message || 'Cannot capture this page.'),
    }));

    const discovered = await discoverPromise;
    if (seq !== state.bootSeq) return;
    if (!discovered?.ok) {
      renderOfflineState(discovered);
      await Promise.all([themePromise, bgStateReady]);
      return;
    }

    activateOnlineState(discovered);
    const optionsReady = loadInitialOptions(seq, bgStateReady);
    const captureReady = runInitialCapture(seq, capturePromise);
    const pollReady = runInitialJobPoll(seq, () => { jobsPolled = true; });
    await Promise.all([themePromise, bgStateReady, optionsReady, captureReady, pollReady]);
  }

  function runAsync(action, fn) {
    return (event) => Promise.resolve()
      .then(() => fn(event))
      .catch((err) => {
        logError('extension-popup', `${action} failed`, err);
      });
  }

  function bind() {
    query('#btn-theme')?.addEventListener('click', runAsync('Cycle theme', () => cycleTheme()));
    query('#btn-options')?.addEventListener('click', runAsync('Open options', () => chromeApi.runtime.openOptionsPage()));
    query('#btn-offline-options')?.addEventListener('click', runAsync('Open options', () => chromeApi.runtime.openOptionsPage()));
    query('#btn-retry')?.addEventListener('click', runAsync('Retry connection', () => boot()));
    query('#btn-open-app-settings')?.addEventListener('click', runAsync('Open app settings', () => (
      sendBg({ action: ACTIONS.OPEN_APP, baseUrl: state.baseUrl, hash: '#/library' })
    )));
    query('#btn-open-library')?.addEventListener('click', runAsync('Open library', () => (
      sendBg({ action: ACTIONS.OPEN_APP, baseUrl: state.baseUrl, hash: '#/library' })
    )));
    query('#btn-switch-edit')?.addEventListener('click', runAsync('Switch edit mode', () => captureCtrl.setMode('edit')));
    query('#btn-submit')?.addEventListener('click', runAsync('Submit import', () => handleSubmit()));
    query('#clip-pair-base')?.addEventListener('change', runAsync('Change base language', () => pairCtrl.handleBaseChange()));
    query('#clip-pair-target')?.addEventListener('change', runAsync('Change target language', () => pairCtrl.handleTargetChange()));
    query('#clip-pair-swap')?.addEventListener('click', runAsync('Swap language pair', () => pairCtrl.handleSwapPair()));

    queryAll('[data-mode]', query('#mode-chips')).forEach((btn) => {
      btn.addEventListener('click', runAsync('Switch capture mode', () => {
        if (!btn.disabled) return captureCtrl.setMode(btn.dataset.mode);
        return undefined;
      }));
    });

    query('#clip-title')?.addEventListener('input', (event) => {
      event.target.dataset.edited = '1';
      updateSubmitEnabled();
    });

    query('#clip-text')?.addEventListener('input', (event) => {
      event.target.dataset.edited = '1';
      if (state.mode === 'edit') {
        captureCtrl.updateEditModeMeta(query('#clip-text')?.value || '');
        updateSubmitEnabled();
      }
    });

    win?.addEventListener?.('unload', () => jobsCtrl.stopPopupPolling());
  }

  return {
    state,
    boot,
    bind,
    handleSubmit,
    cycleTheme,
    setMode: captureCtrl.setMode,
    renderPairSelector: pairCtrl.renderPairSelector,
    handleBaseChange: pairCtrl.handleBaseChange,
    handleTargetChange: pairCtrl.handleTargetChange,
    handleSwapPair: pairCtrl.handleSwapPair,
    handlePairChange: pairCtrl.handlePairChange,
    renderJobs: jobsCtrl.renderJobs,
    triggerRetryJob: jobsCtrl.triggerRetryJob,
    triggerSwitchToPaste: jobsCtrl.triggerSwitchToPaste,
    stopPopupPolling: jobsCtrl.stopPopupPolling,
  };
}

if (typeof document !== 'undefined' && typeof chrome !== 'undefined' && chrome?.runtime?.sendMessage) {
  installGlobalErrorHandlers('extension-popup');
  const controller = createPopupController();
  controller.bind();
  controller.boot().catch((err) => {
    logError('extension-popup', 'Popup initialization failed', err);
  });
}

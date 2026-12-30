import { $, $$ } from './vendor/dom.js';
import { isAriaDisabled } from './vendor/busy-action.js';
import { setLangAttr } from './vendor/text-utils.js';
import { installGlobalErrorHandlers, logError, logWarn } from './vendor/diag.js';
import { createApiClient } from './vendor/api.js';
import { normalizePasteRecoveryContext } from './vendor/job-card.js';
import {
  THEME_LABELS,
  THEME_STORAGE_KEY,
  applyThemeToDocument,
  nextTheme,
  resolveTheme,
} from './vendor/theme.js';
import {
  ACTIONS,
  installExtensionDiagnosticsSink,
  isFocusLost,
  isFocusWithin,
  isWeaveReady,
  pairCodeFromStatus,
} from './lib/contracts.js';
import { submitImportAndTrack } from './lib/import-pipeline.js';
import { createPopupStore, POPUP_EVENTS } from './lib/popup-store.js';
import { createPopupFeedback } from './lib/popup-feedback.js';
import { createPopupSubmitController } from './lib/popup-submit.js';
import { createPopupJobsController } from './lib/popup-jobs.js';
import { createPopupCaptureController } from './lib/popup-capture.js';
import { createPopupPairController } from './lib/popup-pair.js';
import { isSupportedPairForStatus, resolveActiveCodes } from './lib/popup-pair-helpers.js';

export const EDIT_META_DEBOUNCE_MS = 180;

export function createPopupController({
  doc = typeof document !== 'undefined' ? document : null,
  win = typeof window !== 'undefined' ? window : null,
  chromeApi = typeof chrome !== 'undefined' ? chrome : null,
  createApiClientImpl = createApiClient,
  submitImportAndTrackImpl = submitImportAndTrack,
  editMetaDebounceMs = EDIT_META_DEBOUNCE_MS,
  setTimeoutImpl = null,
  clearTimeoutImpl = null,
} = {}) {
  const query = (sel, root = doc) => (root ? $(sel, root) : null);
  const queryAll = (sel, root = doc) => (root ? $$(sel, root) : []);
  const scheduleTimeout = typeof setTimeoutImpl === 'function'
    ? setTimeoutImpl
    : (typeof win?.setTimeout === 'function' ? win.setTimeout.bind(win) : setTimeout);
  const cancelTimeout = typeof clearTimeoutImpl === 'function'
    ? clearTimeoutImpl
    : (typeof win?.clearTimeout === 'function' ? win.clearTimeout.bind(win) : clearTimeout);

  const store = createPopupStore();
  const feedback = createPopupFeedback({ doc, store });
  let isOffline = false;

  function isFocusableTarget(el) {
    if (!el || typeof el.focus !== 'function' || isAriaDisabled(el) || el.hidden) return false;
    if (el.isConnected === false) return false;
    if (typeof el.closest === 'function' && el.closest('[hidden]')) return false;
    return true;
  }

  function moveFocusIfLost(sourceEl, fallbackTargets = []) {
    if (!doc) return false;
    if (!isFocusWithin(doc, sourceEl) && !isFocusLost(doc)) return false;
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
    const resolved = applyThemeToDocument(theme, doc);
    store.setTheme(resolved);
    const btn = query('#btn-theme');
    const label = THEME_LABELS[resolved] || 'Paper';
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
    const next = nextTheme(store.getTheme());
    applyTheme(next);
    const label = THEME_LABELS[next] || 'Paper';
    feedback.announceNow(`Theme changed to ${label}`, { politeness: 'polite' });
    await chromeApi.storage.local.set({ [THEME_STORAGE_KEY]: next });
  }

  const jobsCtrl = createPopupJobsController({
    store,
    feedback,
    doc,
    sendBg,
    moveFocusIfLost,
    submitImportAndTrackImpl,
  });

  const submitCtrl = createPopupSubmitController({
    store,
    feedback,
    doc,
    win,
    sendBg,
    moveFocusIfLost,
    submitImportAndTrackImpl,
    onJobsUpdated: () => jobsCtrl.renderJobs(),
  });

  const pairCtrl = createPopupPairController({
    store,
    feedback,
    doc,
    sendBg,
    moveFocusIfLost,
  });

  const captureCtrl = createPopupCaptureController({
    store,
    feedback,
    doc,
    chromeApi,
    moveFocusIfLost,
  });

  let editMetaTimer = null;

  function cancelEditModeMetaUpdate() {
    if (editMetaTimer !== null) {
      cancelTimeout(editMetaTimer);
      editMetaTimer = null;
    }
  }

  function flushEditModeMetaUpdate() {
    if (editMetaTimer === null) return;
    cancelEditModeMetaUpdate();
    if (store.getMode() === 'edit') {
      captureCtrl.updateEditModeMeta(query('#clip-text')?.value || '');
    }
  }

  function scheduleEditModeMetaUpdate() {
    cancelEditModeMetaUpdate();
    if (!(editMetaDebounceMs > 0)) {
      if (store.getMode() === 'edit') {
        captureCtrl.updateEditModeMeta(query('#clip-text')?.value || '');
      }
      return;
    }
    editMetaTimer = scheduleTimeout(() => {
      editMetaTimer = null;
      if (store.getMode() === 'edit') {
        captureCtrl.updateEditModeMeta(query('#clip-text')?.value || '');
      }
    }, editMetaDebounceMs);
  }

  function setMode(mode) {
    cancelEditModeMetaUpdate();
    return captureCtrl.setMode(mode);
  }

  function handleSubmit() {
    flushEditModeMetaUpdate();
    return submitCtrl.handleSubmit();
  }

  function resolveRecoveryTargetPairId(languagePair) {
    const clean = String(languagePair || '').trim().toLowerCase();
    if (!clean) return '';
    const status = store.getStatus();
    const { activeBase, activeTarget } = resolveActiveCodes(status);
    const activePairId = activeBase && activeTarget ? `${activeBase}-${activeTarget}` : '';
    if (activePairId && clean === activePairId) return '';
    return isSupportedPairForStatus(status, clean) ? clean : '';
  }

  function applyRecoveryChoice(recovery) {
    if (!recovery.level && recovery.ratio === null && !recovery.weave) return;
    submitCtrl.applyChoicePatch({
      level: recovery.level,
      ratio: recovery.ratio,
      weave: recovery.weave,
    });
  }

  function handleSwitchToPaste(payload = {}) {
    const recovery = normalizePasteRecoveryContext(payload);
    store.setRecoveryContext(recovery);

    const titleInput = query('#clip-title');
    if (titleInput) {
      titleInput.value = recovery.title;
      if (titleInput.dataset) titleInput.dataset.edited = '1';
      setLangAttr(titleInput, '');
    }
    const clipText = query('#clip-text');
    if (clipText) {
      clipText.value = recovery.text;
      if (clipText.dataset) clipText.dataset.edited = '1';
      setLangAttr(clipText, '');
    }
    setMode('edit');
    submitCtrl.updateSubmitEnabled();
    if (clipText && typeof clipText.focus === 'function') {
      clipText.focus();
    }
    const reduced = Boolean(win?.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
    query('#capture-section')?.scrollIntoView?.({ behavior: reduced ? 'auto' : 'smooth', block: 'nearest' });

    const targetPairId = resolveRecoveryTargetPairId(recovery.languagePair);
    if (targetPairId) {
      Promise.resolve(pairCtrl.handlePairChange(targetPairId, { source: 'recovery' }))
        .then(() => {
          if (store.getRecoveryContext()?.jobId === recovery.jobId) {
            applyRecoveryChoice(recovery);
          }
        })
        .catch((err) => {
          logWarn('popup', 'Failed to restore language pair during paste recovery', err);
        });
    } else {
      applyRecoveryChoice(recovery);
    }
  }

  function onStatusRefreshed({ initialPreview = null } = {}) {
    const status = store.getStatus();
    const modeTag = status?.mode || 'web';
    feedback.setStatusPill({
      online: true,
      text: `${pairCodeFromStatus(status)} · ${modeTag}`,
      title: `Connected to ${store.getBaseUrl()}`,
    });
    feedback.setLlmWarningVisible(!isWeaveReady(status));
    if (store.getOptions()) submitCtrl.renderWeaveSection({ initialPreview });
    jobsCtrl.renderJobs();
    submitCtrl.updateSubmitEnabled();
  }

  store.on(POPUP_EVENTS.SWITCH_TO_PASTE, handleSwitchToPaste);
  store.on(POPUP_EVENTS.STATUS_REFRESHED, onStatusRefreshed);
  store.on(POPUP_EVENTS.DUPLICATE_CLEARED, () => {
    captureCtrl.clearDuplicateNotice();
  });
  store.on(POPUP_EVENTS.INSPECT_NEEDED, (opts) => {
    captureCtrl.inspectCurrentMode(opts);
  });
  store.on(POPUP_EVENTS.CAPTURE_STATE_CHANGED, ({ inspect, updateMismatch = false } = {}) => {
    if (updateMismatch) pairCtrl.renderLangMismatch(inspect);
    submitCtrl.updateSubmitEnabled();
  });

  function hydrateBackgroundState(seq, isPolled) {
    return sendBg({ action: ACTIONS.GET_STATE })
      .catch((err) => {
        logWarn('popup', 'Failed to read background extension state', err);
        return null;
      })
      .then((bgState) => {
        if (seq !== store.getBootSeq() || !bgState?.ok) return;
        store.mergeChoice(bgState.choice || {});
        if (!isPolled()) {
          store.setJobs(Array.isArray(bgState.jobs) ? bgState.jobs : []);
          jobsCtrl.renderJobs();
        }
      });
  }

  function renderOfflineState(discovered) {
    isOffline = true;
    store.clearConnection();
    const isRefused = discovered?.code === 'origin_refused';
    feedback.setStatusPill({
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
    feedback.setLlmWarningVisible(false);
    query('#capture-section').hidden = true;
    query('#weave-section').hidden = true;
    feedback.announceOnce('offline-panel', `${titleText}. ${descText}`, { politeness: 'assertive' });
  }

  function activateOnlineState(discovered) {
    store.setConnection({
      baseUrl: discovered.baseUrl,
      status: discovered.status,
      api: createApiClientImpl({ baseUrl: discovered.baseUrl }),
    });
    const status = store.getStatus();
    const offlinePanel = query('#offline-panel');
    const wasOffline = isOffline;
    isOffline = false;
    feedback.setStatusPill({
      online: true,
      text: `${pairCodeFromStatus(status)} · ${status?.mode || 'web'}`,
      title: `Connected to ${store.getBaseUrl()}`,
      announcement: wasOffline ? `Connected to Diglota (${pairCodeFromStatus(status)}).` : '',
      politeness: 'polite',
    });
    const offlineHadFocus = Boolean(offlinePanel && !offlinePanel.hidden && isFocusWithin(doc, offlinePanel));
    if (offlinePanel) offlinePanel.hidden = true;
    feedback.clearAnnouncement('offline-panel');
    feedback.setLlmWarningVisible(!isWeaveReady(status));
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
      );
    }
    pairCtrl.renderPairSelector();
  }

  function loadInitialOptions(seq, bgStateReady) {
    const optionsPromise = store.getApi()('/api/import/options').catch((err) => {
      logWarn('popup', 'Failed to load import options', err);
      return null;
    });
    return Promise.all([optionsPromise, bgStateReady]).then(([options]) => {
      if (seq !== store.getBootSeq()) return;
      store.setOptions(options);
      if (options) submitCtrl.renderWeaveSection();
      else submitCtrl.renderWeaveOptionsError(seq);
    });
  }

  function runInitialCapture(seq, capturePromise) {
    return capturePromise.then((captured) => {
      if (seq !== store.getBootSeq()) return;
      store.setCapture(captured);
      if (captureCtrl.updateSelectionHint(captured)) setMode('selection');
      else if (captured?.ok) setMode('page');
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
        if (seq !== store.getBootSeq() || !Array.isArray(polled?.jobs)) return;
        markPolled();
        store.setJobs(polled.jobs);
        jobsCtrl.renderJobs();
      });
  }

  async function boot() {
    const seq = store.nextBootSeq();
    const themePromise = initTheme().catch((err) => logWarn('popup', 'Failed to initialize theme', err));
    sendBg({ action: ACTIONS.CLEAR_BADGE }).catch((err) => logWarn('popup', 'Failed to clear extension badge', err));
    feedback.setStatusPill({ online: null, text: 'Connecting…' });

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
    if (seq !== store.getBootSeq()) return;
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

  const WRAPPED_HEAD_MAX_PX = 72;
  const STICKY_SCROLL_PAD_GAP_PX = 8;
  let headObserver = null;

  function measureHeaderHeight(head, entry = null) {
    if (entry) {
      const borderBox = Array.isArray(entry.borderBoxSize) ? entry.borderBoxSize[0] : entry.borderBoxSize;
      if (borderBox && Number.isFinite(borderBox.blockSize) && borderBox.blockSize > 0) {
        return borderBox.blockSize;
      }
      if (entry.contentRect && Number.isFinite(entry.contentRect.height) && entry.contentRect.height > 0) {
        return entry.contentRect.height;
      }
    }
    if (typeof head.getBoundingClientRect === 'function') {
      const rect = head.getBoundingClientRect();
      if (rect && Number.isFinite(rect.height) && rect.height > 0) return rect.height;
    }
    if (Number.isFinite(head.offsetHeight) && head.offsetHeight > 0) return head.offsetHeight;
    return 0;
  }

  function syncHeaderLayout(entry = null) {
    const head = query('.head');
    if (!head) return;
    const height = Math.ceil(measureHeaderHeight(head, entry));
    if (!height) return;
    const wrapped = height > WRAPPED_HEAD_MAX_PX;
    head.classList?.toggle?.('is-wrapped', wrapped);
    doc?.documentElement?.classList?.toggle?.('head-is-wrapped', wrapped);
    doc?.body?.classList?.toggle?.('head-is-wrapped', wrapped);
    const shortViewport = Boolean(win?.matchMedia?.('(max-height: 500px)')?.matches);
    const scrollPad = wrapped || shortViewport ? '12px' : `${height + STICKY_SCROLL_PAD_GAP_PX}px`;
    if (doc?.documentElement?.style) doc.documentElement.style.scrollPaddingTop = scrollPad;
    if (doc?.body?.style) doc.body.style.scrollPaddingTop = scrollPad;
  }

  function observeHeaderLayout() {
    const head = query('.head');
    if (!head) return;
    syncHeaderLayout();
    if (headObserver) {
      headObserver.disconnect?.();
      headObserver = null;
    }
    const ResizeObserverCtor = win?.ResizeObserver || (typeof ResizeObserver !== 'undefined' ? ResizeObserver : null);
    if (typeof ResizeObserverCtor !== 'function') return;
    headObserver = new ResizeObserverCtor((entries) => {
      const entry = Array.isArray(entries) && entries.length ? entries[0] : null;
      syncHeaderLayout(entry);
    });
    headObserver.observe(head);
  }

  function runAsync(action, fn) {
    return (event) => Promise.resolve()
      .then(() => fn(event))
      .catch((err) => {
        logError('extension-popup', `${action} failed`, err);
        const detail = String(err?.message || '').trim();
        const message = detail ? `${action} failed: ${detail}` : `${action} failed.`;
        feedback.showActionError(message);
      });
  }

  function bind() {
    query('#btn-theme')?.addEventListener('click', runAsync('Cycle theme', () => cycleTheme()));
    query('#btn-options')?.addEventListener('click', runAsync('Open options', () => chromeApi.runtime.openOptionsPage()));
    query('#btn-offline-options')?.addEventListener('click', runAsync('Open options', () => chromeApi.runtime.openOptionsPage()));
    query('#btn-retry')?.addEventListener('click', runAsync('Retry connection', () => boot()));
    query('#btn-open-app-settings')?.addEventListener('click', runAsync('Open app settings', () => (
      sendBg({ action: ACTIONS.OPEN_APP, baseUrl: store.getBaseUrl(), hash: '#/library' })
    )));
    query('#btn-open-library')?.addEventListener('click', runAsync('Open library', () => (
      sendBg({ action: ACTIONS.OPEN_APP, baseUrl: store.getBaseUrl(), hash: '#/library' })
    )));
    query('#btn-switch-edit')?.addEventListener('click', runAsync('Switch edit mode', () => setMode('edit')));
    query('#btn-submit')?.addEventListener('click', runAsync('Submit import', () => handleSubmit()));
    query('#clip-pair-base')?.addEventListener('change', runAsync('Change base language', () => pairCtrl.handleBaseChange()));
    query('#clip-pair-target')?.addEventListener('change', runAsync('Change target language', () => pairCtrl.handleTargetChange()));
    query('#clip-pair-swap')?.addEventListener('click', runAsync('Swap language pair', () => pairCtrl.handleSwapPair()));

    queryAll('[data-mode]', query('#mode-chips')).forEach((btn) => {
      btn.addEventListener('click', runAsync('Switch capture mode', () => {
        if (!isAriaDisabled(btn)) return setMode(btn.dataset.mode);
        return undefined;
      }));
    });

    query('#clip-title')?.addEventListener('input', (event) => {
      event.target.dataset.edited = '1';
      setLangAttr(event.target, '');
      submitCtrl.updateSubmitEnabled();
    });

    query('#clip-text')?.addEventListener('input', (event) => {
      event.target.dataset.edited = '1';
      if (store.getMode() === 'edit') {
        setLangAttr(event.target, '');
        scheduleEditModeMetaUpdate();
        submitCtrl.updateSubmitEnabled();
      }
    });

    observeHeaderLayout();
    win?.addEventListener?.('unload', () => {
      cancelEditModeMetaUpdate();
      jobsCtrl.stopPopupPolling();
      headObserver?.disconnect?.();
      headObserver = null;
    });
  }

  return {
    state: store.createStateFacade(),
    store,
    feedback,
    boot,
    bind,
    syncHeaderLayout,
    handleSubmit,
    cycleTheme,
    setMode,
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
  installExtensionDiagnosticsSink(chrome);
  installGlobalErrorHandlers('extension-popup');
  const controller = createPopupController();
  controller.bind();
  controller.boot().catch((err) => {
    logError('extension-popup', 'Popup initialization failed', err);
  });
}

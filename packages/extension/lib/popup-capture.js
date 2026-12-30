/**
 * Popup capture lifecycle, mode transitions, focus restoration,
 * and abort-sequenced preflight inspection.
 */

import { $, $$, syncToggleGroup } from '../vendor/dom.js';
import { logWarn } from '../vendor/diag.js';
import { setLangAttr } from '../vendor/text-utils.js';
import { TRUNCATION_WARNINGS, capTextWithMeta } from './payload.js';
import { DEFAULT_SUBMIT_LABEL, isFocusLost, isFocusWithin } from './contracts.js';
import { ensurePopupStore, POPUP_EVENTS } from './popup-store.js';
import { ensurePopupFeedback } from './popup-feedback.js';
import {
  createPopupCaptureView,
  formatEditModeMetaText,
  formatInspectMetaText,
} from './popup-capture-view.js';
import {
  buildInspectRequest,
  captureActiveTabTwoPhase,
  captureFullPage,
  mergeFullPageCapture,
  needsLazyFullPageCapture,
} from './popup-capture-request.js';

export function createPopupCaptureController({
  store: rawStore = null,
  feedback: rawFeedback = null,
  state = null,
  doc,
  chromeApi,
  announceOnce = null,
  moveFocusIfLost = () => false,
  onStateChange = null,
} = {}) {
  const store = ensurePopupStore(rawStore, state);
  const feedback = ensurePopupFeedback(rawFeedback, { doc, store, announceOnce });
  const view = createPopupCaptureView({ doc, store, feedback, chromeApi });
  const query = (sel, root = doc) => (root ? $(sel, root) : null);
  const queryAll = (sel, root = doc) => (root ? $$(sel, root) : []);
  let pendingFocusRestore = false;

  function notifyCaptureStateChange(payload) {
    store.emit(POPUP_EVENTS.CAPTURE_STATE_CHANGED, payload);
    if (typeof onStateChange === 'function') {
      onStateChange(payload);
    }
  }

  function rememberReadyFocus(ready) {
    if (ready && !ready.hidden && isFocusWithin(doc, ready)) {
      pendingFocusRestore = true;
    }
  }

  function consumeFocusRestoreFlag() {
    const shouldRestore = pendingFocusRestore && isFocusLost(doc);
    pendingFocusRestore = false;
    return shouldRestore;
  }

  function setCapturePanels({ loadingHidden, readyHidden, errorHidden }) {
    const loading = query('#capture-loading');
    const ready = query('#capture-ready');
    const errorBox = query('#capture-error');
    if (loading) loading.hidden = loadingHidden;
    if (ready) ready.hidden = readyHidden;
    if (errorBox) errorBox.hidden = errorHidden;
    return { loading, ready, errorBox };
  }

  function modeChipFallbacks() {
    return [
      () => query('[data-mode].active', query('#mode-chips')),
      () => query('[data-mode]', query('#mode-chips')),
    ];
  }

  function showCaptureError(message) {
    rememberReadyFocus(query('#capture-ready'));
    const shouldRestore = consumeFocusRestoreFlag();
    const { errorBox } = setCapturePanels({ loadingHidden: true, readyHidden: true, errorHidden: false });
    const errorText = query('#capture-error-text');
    if (errorText) errorText.textContent = message;
    feedback.clearAnnouncement('capture-loading');
    feedback.announceOnce('capture-error', message, { politeness: 'assertive' });
    if (shouldRestore) {
      moveFocusIfLost(errorBox, [() => query('#btn-switch-edit'), ...modeChipFallbacks()]);
    }
    notifyCaptureStateChange({ updateMismatch: false });
  }

  function showCaptureReady() {
    const shouldRestore = consumeFocusRestoreFlag();
    const { ready } = setCapturePanels({ loadingHidden: true, readyHidden: false, errorHidden: true });
    feedback.clearAnnouncement('capture-loading');
    feedback.clearAnnouncement('capture-error');
    if (shouldRestore) {
      moveFocusIfLost(ready, [() => query('#clip-title'), ...modeChipFallbacks()]);
    }
    notifyCaptureStateChange({ updateMismatch: false });
  }

  function updateEditModeMeta(rawText) {
    const recovery = store.getRecoveryContext();
    const capture = store.getCapture();
    const metaUrl = recovery ? (recovery.sourceUrl || '') : (capture?.url || '');
    view.renderMetaText(formatEditModeMetaText(rawText, metaUrl));
    const { truncated } = capTextWithMeta(rawText);
    view.renderWarnings(truncated ? [TRUNCATION_WARNINGS.text] : []);
  }

  function renderInspectMeta(inspect, fallbackUrl = '', extraWarnings = []) {
    view.renderMetaText(formatInspectMetaText(inspect, fallbackUrl));
    const inspectWarnings = Array.isArray(inspect?.warnings) ? inspect.warnings : [];
    view.renderWarnings([...inspectWarnings, ...extraWarnings], inspect?.duplicate || null);
    view.renderExcerpt(inspect, store.getMode());
    notifyCaptureStateChange({ inspect, updateMismatch: true });
  }

  function clearDuplicateNotice() {
    view.clearDuplicateNotice();
  }

  function abortPendingInspect() {
    const pendingController = store.getInspectController();
    if (!pendingController) return;
    try {
      pendingController.abort();
    } catch (err) {
      logWarn('popup', 'Failed to abort previous inspect request', err);
    }
    store.setInspectController(null);
  }

  function seedEditTextarea(textarea) {
    if (!textarea || textarea.value.trim()) return;
    if (store.getRecoveryContext()) return;
    const inspect = store.getInspect();
    const capture = store.getCapture();
    textarea.value = inspect?.plain_text || capture?.selectionText || capture?.fallbackText || '';
  }

  function renderEditMode() {
    const editField = query('#edit-text-field');
    if (editField) editField.hidden = false;
    view.clearExcerpt();
    const textarea = query('#clip-text');
    seedEditTextarea(textarea);
    const detectedLang = !textarea?.dataset?.edited ? store.getInspect()?.lang : '';
    setLangAttr(textarea, detectedLang);
    showCaptureReady();
    updateEditModeMeta(textarea?.value || '');
    notifyCaptureStateChange({ inspect: null, updateMismatch: true });
  }

  function applyInspectSuccess(inspected, extraWarnings) {
    store.setInspect(inspected);
    const capture = store.getCapture();
    const titleInput = query('#clip-title');
    if (titleInput && !titleInput.dataset?.edited) {
      titleInput.value = inspected.title || capture.title || '';
      setLangAttr(titleInput, inspected.lang);
    }
    const textarea = query('#clip-text');
    if (textarea && inspected.plain_text && !textarea.dataset?.edited) {
      textarea.value = inspected.plain_text;
      setLangAttr(textarea, inspected.lang);
    }
    renderInspectMeta(inspected, capture.url, extraWarnings);
    showCaptureReady();
  }

  function setCaptureLoading() {
    rememberReadyFocus(query('#capture-ready'));
    setCapturePanels({ loadingHidden: false, readyHidden: true, errorHidden: true });
    feedback.announceOnce('capture-loading', 'Reading current page…', { politeness: 'polite' });
  }

  async function runLazyPageCapture(seq, cap) {
    setCaptureLoading();
    const full = await captureFullPage(chromeApi, cap.tabId);
    if (seq !== store.getInspectSeq()) return false;
    if (!full.ok) {
      store.setInspect(null);
      showCaptureError(full.reason || 'Cannot capture this page.');
      return false;
    }
    store.setCapture(mergeFullPageCapture(cap, full));
    return true;
  }

  async function runInspectRequest(seq, req) {
    setCaptureLoading();
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    store.setInspectController(controller);
    try {
      const inspected = await store.getApi()('/api/import/inspect', {
        method: 'POST',
        body: req.body,
        signal: controller ? controller.signal : undefined,
      });
      if (seq !== store.getInspectSeq()) return;
      applyInspectSuccess(inspected, req.extraWarnings);
    } catch (err) {
      if (seq !== store.getInspectSeq()) return;
      store.setInspect(null);
      showCaptureError(err?.message || 'Could not extract readable text from this page.');
    } finally {
      if (store.getInspectController() === controller) {
        store.setInspectController(null);
      }
    }
  }

  function buildCurrentInspectRequest() {
    const titleInput = query('#clip-title');
    return buildInspectRequest({
      mode: store.getMode(),
      capture: store.getCapture(),
      titleValue: titleInput?.value || '',
      titleEdited: Boolean(titleInput?.dataset?.edited),
    });
  }

  async function inspectCurrentMode({ restoreFocus = false } = {}) {
    if (!store.getApi()) return;
    if (restoreFocus) pendingFocusRestore = true;
    const seq = store.nextInspectSeq();
    abortPendingInspect();
    feedback.clearSubmitError();

    if (store.getMode() === 'edit') {
      renderEditMode();
      return;
    }

    const editField = query('#edit-text-field');
    if (editField) editField.hidden = true;
    const capture = store.getCapture();
    if (!capture?.ok) {
      showCaptureError(capture?.reason || 'Cannot capture this page.');
      return;
    }

    if (needsLazyFullPageCapture(store.getMode(), capture)) {
      const lazyOk = await runLazyPageCapture(seq, capture);
      if (!lazyOk) return;
    }

    const req = buildCurrentInspectRequest();
    if (req.error) {
      showCaptureError(req.error);
      return;
    }
    await runInspectRequest(seq, req);
  }

  function setMode(mode) {
    const captureError = query('#capture-error');
    const captureErrorHadFocus = Boolean(captureError && !captureError.hidden && isFocusWithin(doc, captureError));
    if ((mode === 'page' || mode === 'selection') && store.getRecoveryContext()) {
      store.clearRecoveryContext();
      const titleInput = query('#clip-title');
      if (titleInput) {
        titleInput.value = '';
        if (titleInput.dataset) delete titleInput.dataset.edited;
      }
      const clipText = query('#clip-text');
      if (clipText) {
        clipText.value = '';
        if (clipText.dataset) delete clipText.dataset.edited;
      }
    }
    store.setMode(mode);
    syncToggleGroup(queryAll('[data-mode]', query('#mode-chips')), (btn) => btn.dataset.mode === mode);
    feedback.clearSubmitError({ fieldEl: query('#clip-text') });
    feedback.resetSubmitLabelIfIdle(store.isSubmitting(), DEFAULT_SUBMIT_LABEL);
    inspectCurrentMode();
    if (mode === 'edit' && captureErrorHadFocus) {
      moveFocusIfLost(captureError, [() => query('#clip-text'), () => query('#clip-title')]);
    }
  }

  function captureActiveTab() {
    return captureActiveTabTwoPhase(chromeApi);
  }

  function updateSelectionHint(captured) {
    return view.renderSelectionHint(captured);
  }

  return {
    showCaptureError,
    showCaptureReady,
    updateEditModeMeta,
    renderInspectMeta,
    clearDuplicateNotice,
    inspectCurrentMode,
    setMode,
    captureActiveTab,
    updateSelectionHint,
  };
}

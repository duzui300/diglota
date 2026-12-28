/**
 * Popup page/selection capture (two-phase lazy capture), preflight inspection,
 * edit-mode metadata formatting, truncation warnings, and mode management.
 */

import { $, $$, escapeHtml, hostOf, syncToggleGroup } from '../vendor/dom.js';
import { logWarn } from '../vendor/diag.js';
import { countSelectionWords, primaryLangSubtag } from '../vendor/text-utils.js';
import {
  TRUNCATION_WARNINGS,
  capSourceUrl,
  capTextWithMeta,
  capTitleHint,
} from './payload.js';
import {
  DEFAULT_SUBMIT_LABEL,
  isFocusWithin,
  isUnsupportedUrl,
  MIN_SELECTION_WORDS,
} from './contracts.js';
import { CAPTURE_MODES, runCaptureBridge } from './capture-bridge.js';
import { ensurePopupStore, POPUP_EVENTS } from './popup-store.js';
import { ensurePopupFeedback } from './popup-feedback.js';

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
  const query = (sel, root = doc) => (root ? $(sel, root) : null);
  const queryAll = (sel, root = doc) => (root ? $$(sel, root) : []);
  let pendingFocusRestore = false;

  function isFocusDropped() {
    if (!doc) return false;
    const active = doc.activeElement;
    if (!active || active === doc.body) return true;
    if (active.hidden) return true;
    if (typeof active.closest === 'function' && active.closest('[hidden]')) return true;
    return false;
  }

  function notifyCaptureStateChange(payload) {
    store.emit(POPUP_EVENTS.CAPTURE_STATE_CHANGED, payload);
    if (typeof onStateChange === 'function') {
      onStateChange(payload);
    }
  }

  function renderWarnings(warnings = [], duplicate = null) {
    const warningsEl = query('#clip-warnings');
    if (!warningsEl) return;
    const list = warnings.filter(Boolean);
    const hasDuplicate = Boolean(duplicate && duplicate.slug);
    let duplicateHtml = '';
    let duplicateUrl = '';
    if (hasDuplicate) {
      const base = String(store.getBaseUrl() || '').replace(/\/+$/, '');
      duplicateUrl = base
        ? `${base}/#/read/${encodeURIComponent(duplicate.slug)}`
        : `#/read/${encodeURIComponent(duplicate.slug)}`;
      const dupTitle = duplicate.title || duplicate.slug;
      duplicateHtml = `<div class="clip-duplicate-notice">Already in your library: <a href="${escapeHtml(duplicateUrl)}" target="_blank" rel="noopener" dir="auto" data-open-duplicate-lesson="${escapeHtml(duplicate.slug)}"><bdi>${escapeHtml(dupTitle)}</bdi></a>. You can still weave a new copy.</div>`;
      feedback.announceOnce(
        'clip-duplicate',
        `Already in your library: matches ${dupTitle}. You can still weave a new copy.`,
        { politeness: 'polite' },
      );
    } else {
      feedback.clearAnnouncement('clip-duplicate');
    }
    if (list.length) {
      feedback.announceOnce('clip-warnings', list.join(' '), { politeness: 'assertive' });
    } else {
      feedback.clearAnnouncement('clip-warnings');
    }
    if (list.length || hasDuplicate) {
      warningsEl.hidden = false;
      warningsEl.innerHTML = [
        ...list.map((item) => `<div>${escapeHtml(item)}</div>`),
        ...(duplicateHtml ? [duplicateHtml] : []),
      ].join('');
      if (hasDuplicate) {
        const dupLink = query('[data-open-duplicate-lesson]', warningsEl);
        if (dupLink && typeof chromeApi?.tabs?.create === 'function' && /^https?:\/\//i.test(duplicateUrl)) {
          dupLink.addEventListener('click', (event) => {
            event.preventDefault();
            chromeApi.tabs.create({ url: duplicateUrl });
          });
        }
      }
    } else {
      warningsEl.hidden = true;
      warningsEl.innerHTML = '';
    }
  }

  function showCaptureError(message) {
    const loading = query('#capture-loading');
    const ready = query('#capture-ready');
    const errorBox = query('#capture-error');
    const errorText = query('#capture-error-text');
    if (ready && !ready.hidden && isFocusWithin(doc, ready)) {
      pendingFocusRestore = true;
    }
    const shouldRestore = pendingFocusRestore && isFocusDropped();
    pendingFocusRestore = false;
    if (loading) loading.hidden = true;
    if (ready) ready.hidden = true;
    if (errorBox) errorBox.hidden = false;
    if (errorText) errorText.textContent = message;
    feedback.announceOnce('capture-error', message, { politeness: 'assertive' });
    if (shouldRestore) {
      moveFocusIfLost(
        errorBox,
        [
          () => query('#btn-switch-edit'),
          () => query('[data-mode].active', query('#mode-chips')),
          () => query('[data-mode]', query('#mode-chips')),
        ],
        { force: true },
      );
    }
    notifyCaptureStateChange({ updateMismatch: false });
  }

  function showCaptureReady() {
    const loading = query('#capture-loading');
    const errorBox = query('#capture-error');
    const ready = query('#capture-ready');
    const shouldRestore = pendingFocusRestore && isFocusDropped();
    pendingFocusRestore = false;
    if (loading) loading.hidden = true;
    if (errorBox) errorBox.hidden = true;
    if (ready) ready.hidden = false;
    feedback.clearAnnouncement('capture-error');
    if (shouldRestore) {
      moveFocusIfLost(
        ready,
        [
          () => query('#clip-title'),
          () => query('[data-mode].active', query('#mode-chips')),
          () => query('[data-mode]', query('#mode-chips')),
        ],
        { force: true },
      );
    }
    notifyCaptureStateChange({ updateMismatch: false });
  }

  function updateEditModeMeta(rawText) {
    const words = countSelectionWords(rawText);
    const capture = store.getCapture();
    const host = capture?.url ? ` · ${hostOf(capture.url)}` : '';
    const metaEl = query('#clip-meta');
    if (metaEl) {
      metaEl.textContent = `${words.toLocaleString()} words (edited)${host}`;
    }
    const { truncated } = capTextWithMeta(rawText);
    renderWarnings(truncated ? [TRUNCATION_WARNINGS.text] : []);
  }

  function renderInspectMeta(inspect, fallbackUrl = '', extraWarnings = []) {
    const parts = [];
    if (typeof inspect?.words === 'number') parts.push(`${inspect.words.toLocaleString()} words`);
    if (typeof inspect?.paragraphs === 'number') parts.push(`${inspect.paragraphs} paragraphs`);
    const sourceUrl = inspect?.source_url || inspect?.canonical_url || fallbackUrl;
    if (sourceUrl) parts.push(hostOf(sourceUrl));
    const metaEl = query('#clip-meta');
    if (metaEl) metaEl.textContent = parts.join(' · ');

    const inspectWarnings = Array.isArray(inspect?.warnings) ? inspect.warnings : [];
    renderWarnings([...inspectWarnings, ...extraWarnings], inspect?.duplicate || null);

    const excerptBox = query('#excerpt-box');
    const excerptText = query('#clip-excerpt');
    if (excerptBox && excerptText) {
      if (inspect?.excerpt && store.getMode() !== 'edit') {
        excerptBox.hidden = false;
        excerptText.textContent = inspect.excerpt;
        const langSubtag = primaryLangSubtag(inspect?.lang);
        if (langSubtag) {
          excerptText.setAttribute?.('lang', langSubtag);
        } else {
          excerptText.removeAttribute?.('lang');
        }
        excerptText.setAttribute?.('dir', 'auto');
      } else {
        excerptBox.hidden = true;
        excerptText.textContent = '';
        excerptText.removeAttribute?.('lang');
        excerptText.removeAttribute?.('dir');
      }
    }

    notifyCaptureStateChange({ inspect, updateMismatch: true });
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

  function renderEditMode() {
    const editField = query('#edit-text-field');
    const excerptBox = query('#excerpt-box');
    const excerptText = query('#clip-excerpt');
    if (editField) editField.hidden = false;
    if (excerptBox) excerptBox.hidden = true;
    if (excerptText) {
      excerptText.textContent = '';
      excerptText.removeAttribute?.('lang');
      excerptText.removeAttribute?.('dir');
    }
    const textarea = query('#clip-text');
    const inspect = store.getInspect();
    const capture = store.getCapture();
    if (textarea && !textarea.value.trim()) {
      textarea.value = inspect?.plain_text || capture?.selectionText || capture?.fallbackText || '';
    }
    showCaptureReady();
    updateEditModeMeta(textarea?.value || '');
    notifyCaptureStateChange({ inspect: null, updateMismatch: true });
  }

  function buildInspectRequest() {
    const capture = store.getCapture();
    const titleInput = query('#clip-title');
    const titleEdited = Boolean(titleInput?.dataset?.edited);
    const sourceUrl = capSourceUrl(capture.url);
    const extraWarnings = [];

    if (store.getMode() === 'selection') {
      const selectionWords = countSelectionWords(capture.selectionText);
      if (!capture.selectionText || selectionWords < MIN_SELECTION_WORDS) {
        return { error: `Select at least ${MIN_SELECTION_WORDS} words on the page to weave a selection.` };
      }
      const capped = capTextWithMeta(capture.selectionText);
      if (capped.truncated) extraWarnings.push(TRUNCATION_WARNINGS.text);
      return {
        body: {
          text: capped.text,
          source_url: sourceUrl,
          title_hint: capTitleHint(titleInput?.value || capture.title),
        },
        extraWarnings,
      };
    }

    if (capture.truncated) {
      extraWarnings.push(TRUNCATION_WARNINGS.page);
    }
    if (capture.html) {
      return {
        body: {
          html: capture.html,
          source_url: sourceUrl,
          title_hint: titleEdited ? capTitleHint(titleInput?.value) : null,
        },
        extraWarnings,
      };
    }
    if (capture.fallbackText) {
      const capped = capTextWithMeta(capture.fallbackText);
      if (capped.truncated) extraWarnings.push(TRUNCATION_WARNINGS.text);
      return {
        body: {
          text: capped.text,
          source_url: sourceUrl,
          title_hint: titleEdited ? capTitleHint(titleInput?.value) : null,
        },
        extraWarnings,
      };
    }
    return { error: 'No readable content found on this page.' };
  }

  function applyInspectSuccess(inspected, extraWarnings) {
    store.setInspect(inspected);
    const capture = store.getCapture();
    const titleInput = query('#clip-title');
    if (titleInput && !titleInput.dataset?.edited) {
      titleInput.value = inspected.title || capture.title || '';
    }
    const textarea = query('#clip-text');
    if (textarea && inspected.plain_text && !textarea.dataset?.edited) {
      textarea.value = inspected.plain_text;
    }
    renderInspectMeta(inspected, capture.url, extraWarnings);
    showCaptureReady();
  }

  function setCaptureLoading() {
    const loading = query('#capture-loading');
    const errorBox = query('#capture-error');
    const ready = query('#capture-ready');
    if (ready && !ready.hidden && isFocusWithin(doc, ready)) {
      pendingFocusRestore = true;
    }
    if (loading) loading.hidden = false;
    if (errorBox) errorBox.hidden = true;
    if (ready) ready.hidden = true;
  }

  async function captureFullPage(tabId) {
    try {
      const result = await runCaptureBridge(chromeApi, { tabId }, CAPTURE_MODES.CAPTURE);
      if (!result) {
        return { ok: false, code: 'empty_capture', reason: 'Page capture returned no result.' };
      }
      return { ...result, tabId, fullCaptured: true };
    } catch (err) {
      return {
        ok: false,
        code: 'script_blocked',
        reason: String(err?.message || 'This page restricts extension capture. Switch to Edit text to paste manually.'),
      };
    }
  }

  async function ensureLazyPageCapture() {
    const cap = store.getCapture();
    const needsFullCapture = Boolean(
      store.getMode() === 'page'
      && cap?.ok
      && !cap.html
      && !cap.fallbackText
      && !cap.fullCaptured
      && typeof cap.tabId === 'number',
    );
    if (!needsFullCapture) return { ok: true };

    setCaptureLoading();
    const full = await captureFullPage(cap.tabId);
    if (!full.ok) {
      return { ok: false, reason: full.reason };
    }
    store.setCapture({
      ...cap,
      ...full,
      selectionText: full.selectionText || cap.selectionText || '',
      selectionCharCount: full.selectionCharCount || cap.selectionCharCount || 0,
      fullCaptured: true,
    });
    return { ok: true };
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

    const lazyResult = await ensureLazyPageCapture();
    if (seq !== store.getInspectSeq()) return;
    if (!lazyResult.ok) {
      store.setInspect(null);
      showCaptureError(lazyResult.reason || 'Cannot capture this page.');
      return;
    }

    const req = buildInspectRequest();
    if (req.error) {
      showCaptureError(req.error);
      return;
    }
    await runInspectRequest(seq, req);
  }

  function setMode(mode) {
    const captureError = query('#capture-error');
    const captureErrorHadFocus = Boolean(captureError && !captureError.hidden && isFocusWithin(doc, captureError));
    store.setMode(mode);
    syncToggleGroup(queryAll('[data-mode]', query('#mode-chips')), (btn) => btn.dataset.mode === mode);
    feedback.clearSubmitError({ fieldEl: query('#clip-text') });
    feedback.resetSubmitLabelIfIdle(store.isSubmitting(), DEFAULT_SUBMIT_LABEL);
    inspectCurrentMode();
    if (mode === 'edit' && captureErrorHadFocus) {
      moveFocusIfLost(captureError, [() => query('#clip-text'), () => query('#clip-title')], { force: true });
    }
  }

  async function captureActiveTab() {
    const [tab] = await chromeApi.tabs.query({ active: true, currentWindow: true });
    if (!tab || typeof tab.id !== 'number') {
      return { ok: false, code: 'no_tab', reason: 'No active browser tab found.' };
    }
    const url = String(tab.url || '');
    if (isUnsupportedUrl(url)) {
      return {
        ok: false,
        code: 'unsupported_page',
        reason: 'Browser internal pages cannot be captured. Open a regular webpage or switch to Edit text.',
      };
    }

    let probe;
    try {
      probe = await runCaptureBridge(chromeApi, { tabId: tab.id }, CAPTURE_MODES.PROBE);
    } catch (err) {
      return {
        ok: false,
        code: 'script_blocked',
        reason: String(err?.message || 'This page restricts extension capture. Switch to Edit text to paste manually.'),
      };
    }

    if (!probe) {
      return { ok: false, code: 'empty_capture', reason: 'Page capture returned no result.' };
    }
    if (!probe.ok) {
      return probe;
    }

    if (countSelectionWords(probe.selectionText) >= MIN_SELECTION_WORDS) {
      return {
        ...probe,
        tabId: tab.id,
        html: '',
        fallbackText: '',
        truncated: false,
        fullCaptured: false,
      };
    }

    return captureFullPage(tab.id);
  }

  function updateSelectionHint(captured) {
    const selBtn = query('[data-mode="selection"]', query('#mode-chips'));
    const hint = query('#selection-hint');
    const selectionWords = countSelectionWords(captured?.selectionText);
    const hasSelection = Boolean(captured && captured.ok && captured.selectionText && selectionWords >= MIN_SELECTION_WORDS);
    if (selBtn) {
      selBtn.disabled = !hasSelection;
    }
    const hasShortSelection = Boolean(
      captured
      && captured.ok
      && !hasSelection
      && (selectionWords > 0 || (captured.selectionCharCount || 0) > 0),
    );
    if (hint) {
      if (hasShortSelection) {
        hint.textContent = selectionWords > 0
          ? `Selection has ${selectionWords} ${selectionWords === 1 ? 'word' : 'words'} — select at least ${MIN_SELECTION_WORDS} words to weave a selection.`
          : `Selection is too short — select at least ${MIN_SELECTION_WORDS} words to weave a selection.`;
        hint.hidden = false;
        if (selBtn && typeof selBtn.setAttribute === 'function') {
          selBtn.setAttribute('aria-describedby', 'selection-hint');
        }
      } else {
        hint.textContent = '';
        hint.hidden = true;
        if (selBtn && typeof selBtn.removeAttribute === 'function') {
          selBtn.removeAttribute('aria-describedby');
        }
      }
    }
    return hasSelection;
  }

  return {
    showCaptureError,
    showCaptureReady,
    updateEditModeMeta,
    renderInspectMeta,
    inspectCurrentMode,
    setMode,
    captureActiveTab,
    updateSelectionHint,
  };
}

/**
 * Popup page/selection capture (two-phase lazy capture), preflight inspection,
 * edit-mode metadata formatting, truncation warnings, and mode management.
 */

import { $, $$, clearFieldError, escapeHtml, hostOf, syncToggleGroup } from '../vendor/dom.js';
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

/**
 * Self-contained Phase 1 probe injected via chrome.scripting.executeScript.
 * Must NOT reference outer imports or closures.
 */
export function probePageInTab() {
  const MAX_TITLE_CHARS = 400;
  const MAX_URL_CHARS = 2048;
  const MAX_SELECTION_CHARS = 480000;
  const MIN_SELECTION_CHARS = 25;
  const UNSUPPORTED = new Set([
    'chrome:',
    'edge:',
    'about:',
    'chrome-extension:',
    'moz-extension:',
    'devtools:',
    'view-source:',
    'chrome-search:',
    'brave:',
    'opera:',
    'vivaldi:',
  ]);

  const win = typeof window !== 'undefined' ? window : null;
  const doc = typeof document !== 'undefined' ? document : null;
  if (!doc || !win) {
    return { ok: false, code: 'no_document', reason: 'No active document available to capture.' };
  }

  const href = String((win.location && win.location.href) || '');
  const protocol = String((win.location && win.location.protocol) || '').toLowerCase();
  if (UNSUPPORTED.has(protocol)) {
    return {
      ok: false,
      code: 'unsupported_page',
      reason: 'Browser internal pages cannot be captured. Open a regular webpage first.',
    };
  }

  const contentType = String(doc.contentType || '').toLowerCase();
  if (contentType === 'application/pdf') {
    return {
      ok: false,
      code: 'unsupported_pdf',
      reason: 'PDF viewer tabs cannot be clipped directly. Download the text or paste it in Diglota.',
    };
  }

  let normalizedUrl = href.trim();
  if (normalizedUrl.length > MAX_URL_CHARS) {
    try {
      const parsed = new URL(normalizedUrl);
      if (!parsed.origin || parsed.origin === 'null') {
        normalizedUrl = '';
      } else {
        const stripped = `${parsed.origin}${parsed.pathname}`;
        normalizedUrl = stripped.length <= MAX_URL_CHARS ? stripped : '';
      }
    } catch {
      normalizedUrl = '';
    }
  }

  let selectionText = '';
  let selectionCharCount = 0;
  try {
    const sel = typeof win.getSelection === 'function' ? win.getSelection() : null;
    let rawSelection = '';
    if (
      sel
      && typeof sel.rangeCount === 'number'
      && sel.rangeCount > 0
      && typeof sel.getRangeAt === 'function'
      && typeof doc.createElement === 'function'
    ) {
      try {
        const container = doc.createElement('div');
        for (let i = 0; i < sel.rangeCount; i += 1) {
          const range = sel.getRangeAt(i);
          if (range && typeof range.cloneContents === 'function') {
            container.appendChild(range.cloneContents());
          }
        }
        if (typeof container.querySelectorAll === 'function') {
          const rubyNodes = container.querySelectorAll('rt, rp');
          for (let i = 0; i < rubyNodes.length; i += 1) {
            const el = rubyNodes[i];
            if (el && typeof el.remove === 'function') el.remove();
            else if (el && el.parentNode && typeof el.parentNode.removeChild === 'function') {
              el.parentNode.removeChild(el);
            }
          }
        }
        rawSelection = String(container.innerText || container.textContent || '').trim();
      } catch {
        rawSelection = String(sel.toString ? sel.toString() : '').trim();
      }
    } else if (sel) {
      rawSelection = String(sel.toString ? sel.toString() : sel).trim();
    }
    selectionCharCount = rawSelection.length;
    if (rawSelection.length >= MIN_SELECTION_CHARS) {
      selectionText = rawSelection.slice(0, MAX_SELECTION_CHARS);
    }
  } catch {
    selectionText = '';
    selectionCharCount = 0;
  }

  return {
    ok: true,
    url: normalizedUrl,
    title: String(doc.title || '').trim().slice(0, MAX_TITLE_CHARS),
    html: '',
    selectionText,
    selectionCharCount,
    fallbackText: '',
    truncated: false,
    fullCaptured: false,
  };
}

export function createPopupCaptureController({
  state,
  doc,
  chromeApi,
  announceOnce = () => {},
  moveFocusIfLost = () => false,
  onStateChange = () => {},
} = {}) {
  const query = (sel, root = doc) => (root ? $(sel, root) : null);
  const queryAll = (sel, root = doc) => (root ? $$(sel, root) : []);

  function renderWarnings(warnings = [], duplicate = null) {
    const warningsEl = query('#clip-warnings');
    if (!warningsEl) return;
    const list = warnings.filter(Boolean);
    const hasDuplicate = Boolean(duplicate && duplicate.slug);
    let duplicateHtml = '';
    let duplicateUrl = '';
    if (hasDuplicate) {
      const base = String(state.baseUrl || '').replace(/\/+$/, '');
      duplicateUrl = base
        ? `${base}/#/read/${encodeURIComponent(duplicate.slug)}`
        : `#/read/${encodeURIComponent(duplicate.slug)}`;
      const dupTitle = duplicate.title || duplicate.slug;
      duplicateHtml = `<div class="clip-duplicate-notice">Already in your library: <a href="${escapeHtml(duplicateUrl)}" target="_blank" rel="noopener" data-open-duplicate-lesson="${escapeHtml(duplicate.slug)}">${escapeHtml(dupTitle)}</a>. You can still weave a new copy.</div>`;
      announceOnce(
        'clip-duplicate',
        `Already in your library: matches ${dupTitle}. You can still weave a new copy.`,
        { politeness: 'polite' },
      );
    } else {
      state.lastAnnouncements?.delete('clip-duplicate');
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
    if (loading) loading.hidden = true;
    if (ready) ready.hidden = true;
    if (errorBox) errorBox.hidden = false;
    if (errorText) errorText.textContent = message;
    announceOnce('capture-error', message, { politeness: 'assertive' });
    onStateChange({ updateMismatch: false });
  }

  function showCaptureReady() {
    const loading = query('#capture-loading');
    const errorBox = query('#capture-error');
    const ready = query('#capture-ready');
    if (loading) loading.hidden = true;
    if (errorBox) errorBox.hidden = true;
    if (ready) ready.hidden = false;
    state.lastAnnouncements?.delete('capture-error');
    onStateChange({ updateMismatch: false });
  }

  function updateEditModeMeta(rawText) {
    const words = countSelectionWords(rawText);
    const host = state.capture?.url ? ` · ${hostOf(state.capture.url)}` : '';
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
      if (inspect?.excerpt && state.mode !== 'edit') {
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

    onStateChange({ inspect, updateMismatch: true });
  }

  function abortPendingInspect() {
    if (!state.inspectController) return;
    try {
      state.inspectController.abort();
    } catch (err) {
      logWarn('popup', 'Failed to abort previous inspect request', err);
    }
    state.inspectController = null;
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
    if (textarea && !textarea.value.trim()) {
      textarea.value = state.inspect?.plain_text || state.capture?.selectionText || state.capture?.fallbackText || '';
    }
    showCaptureReady();
    updateEditModeMeta(textarea?.value || '');
    onStateChange({ inspect: null, updateMismatch: true });
  }

  function buildInspectRequest() {
    const titleInput = query('#clip-title');
    const titleEdited = Boolean(titleInput?.dataset?.edited);
    const sourceUrl = capSourceUrl(state.capture.url);
    const extraWarnings = [];

    if (state.mode === 'selection') {
      const selectionWords = countSelectionWords(state.capture.selectionText);
      if (!state.capture.selectionText || selectionWords < MIN_SELECTION_WORDS) {
        return { error: `Select at least ${MIN_SELECTION_WORDS} words on the page to weave a selection.` };
      }
      const capped = capTextWithMeta(state.capture.selectionText);
      if (capped.truncated) extraWarnings.push(TRUNCATION_WARNINGS.text);
      return {
        body: {
          text: capped.text,
          source_url: sourceUrl,
          title_hint: capTitleHint(titleInput?.value || state.capture.title),
        },
        extraWarnings,
      };
    }

    if (state.capture.truncated) {
      extraWarnings.push(TRUNCATION_WARNINGS.page);
    }
    if (state.capture.html) {
      return {
        body: {
          html: state.capture.html,
          source_url: sourceUrl,
          title_hint: titleEdited ? capTitleHint(titleInput?.value) : null,
        },
        extraWarnings,
      };
    }
    if (state.capture.fallbackText) {
      const capped = capTextWithMeta(state.capture.fallbackText);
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
    state.inspect = inspected;
    const titleInput = query('#clip-title');
    if (titleInput && !titleInput.dataset?.edited) {
      titleInput.value = inspected.title || state.capture.title || '';
    }
    const textarea = query('#clip-text');
    if (textarea && inspected.plain_text && !textarea.dataset?.edited) {
      textarea.value = inspected.plain_text;
    }
    renderInspectMeta(inspected, state.capture.url, extraWarnings);
    showCaptureReady();
  }

  function setCaptureLoading() {
    const loading = query('#capture-loading');
    const errorBox = query('#capture-error');
    const ready = query('#capture-ready');
    if (loading) loading.hidden = false;
    if (errorBox) errorBox.hidden = true;
    if (ready) ready.hidden = true;
  }

  async function captureFullPage(tabId) {
    try {
      const injected = await chromeApi.scripting.executeScript({
        target: { tabId },
        files: ['capture.js'],
      });
      const result = injected && injected[0] ? injected[0].result : null;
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
    const cap = state.capture;
    const needsFullCapture = Boolean(
      state.mode === 'page'
      && cap?.ok
      && !cap.html
      && !cap.fallbackText
      && !cap.fullCaptured
      && typeof cap.tabId === 'number',
    );
    if (!needsFullCapture) return true;

    setCaptureLoading();
    const full = await captureFullPage(cap.tabId);
    if (!full.ok) {
      state.capture = full;
      return false;
    }
    state.capture = {
      ...cap,
      ...full,
      selectionText: full.selectionText || cap.selectionText || '',
      selectionCharCount: full.selectionCharCount || cap.selectionCharCount || 0,
      fullCaptured: true,
    };
    return true;
  }

  async function runInspectRequest(seq, req) {
    setCaptureLoading();
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    state.inspectController = controller;
    try {
      const inspected = await state.api('/api/import/inspect', {
        method: 'POST',
        body: req.body,
        signal: controller ? controller.signal : undefined,
      });
      if (seq !== state.inspectSeq) return;
      applyInspectSuccess(inspected, req.extraWarnings);
    } catch (err) {
      if (seq !== state.inspectSeq) return;
      state.inspect = null;
      showCaptureError(err?.message || 'Could not extract readable text from this page.');
    } finally {
      if (state.inspectController === controller) {
        state.inspectController = null;
      }
    }
  }

  async function inspectCurrentMode() {
    if (!state.api) return;
    const seq = ++state.inspectSeq;
    abortPendingInspect();
    const submitErr = query('#submit-error');
    if (submitErr) submitErr.hidden = true;

    if (state.mode === 'edit') {
      renderEditMode();
      return;
    }

    const editField = query('#edit-text-field');
    if (editField) editField.hidden = true;
    if (!state.capture?.ok) {
      showCaptureError(state.capture?.reason || 'Cannot capture this page.');
      return;
    }

    const capturedOk = await ensureLazyPageCapture();
    if (seq !== state.inspectSeq) return;
    if (!capturedOk) {
      showCaptureError(state.capture?.reason || 'Cannot capture this page.');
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
    state.mode = mode;
    syncToggleGroup(queryAll('[data-mode]', query('#mode-chips')), (btn) => btn.dataset.mode === mode);
    clearFieldError(query('#clip-text'), query('#submit-error'));
    const submitBtn = query('#btn-submit');
    if (submitBtn && !state.submitting) {
      submitBtn.textContent = DEFAULT_SUBMIT_LABEL;
    }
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
      const injected = await chromeApi.scripting.executeScript({
        target: { tabId: tab.id },
        func: probePageInTab,
      });
      probe = injected && injected[0] ? injected[0].result : null;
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

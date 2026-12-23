/**
 * Popup page/selection capture, preflight inspection, language-pair switching,
 * and mode management.
 */

import { $, $$, clearFieldError, escapeHtml, hostOf, syncToggleGroup } from '../vendor/dom.js';
import { logWarn } from '../vendor/diag.js';
import { countSelectionWords, findMatchingLanguagePair, primaryLangSubtag } from '../vendor/text-utils.js';
import { capSourceUrl, capText, capTitleHint } from './payload.js';
import {
  isUnsupportedUrl,
  isWeaveReady,
  MIN_SELECTION_WORDS,
  pairCodeFromStatus,
} from './contracts.js';

export function createPopupCaptureController({
  state,
  doc,
  chromeApi,
  defaultSubmitLabel,
  announceOnce,
  moveFocusIfLost,
  setStatusPill,
  setLlmWarningVisible,
  updateSubmitEnabled,
  renderWeaveSection,
  renderJobs,
}) {
  const query = (sel, root = doc) => (root ? $(sel, root) : null);
  const queryAll = (sel, root = doc) => (root ? $$(sel, root) : []);

  function showCaptureError(message) {
    query('#capture-loading').hidden = true;
    query('#capture-ready').hidden = true;
    query('#capture-error').hidden = false;
    query('#capture-error-text').textContent = message;
    announceOnce('capture-error', message, { politeness: 'assertive' });
    updateSubmitEnabled();
  }

  function showCaptureReady() {
    query('#capture-loading').hidden = true;
    query('#capture-error').hidden = true;
    query('#capture-ready').hidden = false;
    state.lastAnnouncements.delete('capture-error');
    updateSubmitEnabled();
  }

  function renderLangMismatch(inspect) {
    const box = query('#clip-lang-mismatch');
    if (!box) return;
    const detected = primaryLangSubtag(inspect?.lang);
    const baseCode = primaryLangSubtag(state.status?.language?.base?.code);
    if (!detected || !baseCode || detected === baseCode || state.mode === 'edit') {
      box.hidden = true;
      box.innerHTML = '';
      state.lastAnnouncements.delete('lang-mismatch');
      return;
    }
    const baseName = state.status?.language?.base?.name || baseCode.toUpperCase();
    const pairs = Array.isArray(state.status?.languages) ? state.status.languages : [];
    const matchingPair = findMatchingLanguagePair(
      inspect?.lang,
      state.status?.language?.base?.code,
      state.status?.language?.target?.code,
      pairs,
    );
    const switchBtn = matchingPair
      ? `<div class="lang-mismatch-actions"><button type="button" class="btn sm" data-switch-pair="${escapeHtml(matchingPair.id)}">Switch to ${escapeHtml(matchingPair.label || matchingPair.id)}</button></div>`
      : '';
    box.innerHTML = `<div>Detected source language <strong>${escapeHtml(inspect.lang)}</strong>, but active pair expects <strong>${escapeHtml(baseName)}</strong>. You can still weave as-is.</div>${switchBtn}`;
    box.hidden = false;
    announceOnce(
      'lang-mismatch',
      `Detected source language ${inspect.lang}, but active pair expects ${baseName}. You can still weave as-is.`,
      { politeness: 'polite' },
    );
    const btn = query('[data-switch-pair]', box);
    if (btn) {
      btn.addEventListener('click', () => handlePairChange(btn.dataset.switchPair, { source: 'mismatch' }));
    }
  }

  function renderInspectMeta(inspect, fallbackUrl = '') {
    const parts = [];
    if (typeof inspect?.words === 'number') parts.push(`${inspect.words.toLocaleString()} words`);
    if (typeof inspect?.paragraphs === 'number') parts.push(`${inspect.paragraphs} paragraphs`);
    const sourceUrl = inspect?.source_url || inspect?.canonical_url || fallbackUrl;
    if (sourceUrl) parts.push(hostOf(sourceUrl));
    query('#clip-meta').textContent = parts.join(' · ');

    const warningsEl = query('#clip-warnings');
    const warnings = Array.isArray(inspect?.warnings) ? inspect.warnings.filter(Boolean) : [];
    if (warnings.length) {
      warningsEl.hidden = false;
      warningsEl.innerHTML = warnings.map((item) => `<div>${escapeHtml(item)}</div>`).join('');
    } else {
      warningsEl.hidden = true;
      warningsEl.innerHTML = '';
    }

    const excerptBox = query('#excerpt-box');
    const excerptText = query('#clip-excerpt');
    if (inspect?.excerpt && state.mode !== 'edit') {
      excerptBox.hidden = false;
      excerptText.textContent = inspect.excerpt;
    } else {
      excerptBox.hidden = true;
    }

    renderLangMismatch(inspect);
  }

  function renderPairSelector() {
    const row = query('#clip-pair-row');
    const select = query('#clip-pair-select');
    if (!row || !select) return;
    const pairs = Array.isArray(state.status?.languages) ? state.status.languages : [];
    if (pairs.length <= 1) {
      row.hidden = true;
      return;
    }
    const activeId = state.status?.active_pair || state.status?.language_pair || '';
    select.innerHTML = pairs.map((p) => {
      const label = p.label || p.id;
      const selected = p.id === activeId ? ' selected' : '';
      return `<option value="${escapeHtml(p.id)}"${selected}>${escapeHtml(label)}</option>`;
    }).join('');
    select.value = activeId;
    row.hidden = false;
  }

  async function inspectCurrentMode() {
    if (!state.api) return;
    const seq = ++state.inspectSeq;
    if (state.inspectController) {
      try { state.inspectController.abort(); } catch (err) {
        logWarn('popup', 'Failed to abort previous inspect request', err);
      }
      state.inspectController = null;
    }
    query('#submit-error').hidden = true;

    if (state.mode === 'edit') {
      query('#edit-text-field').hidden = false;
      query('#excerpt-box').hidden = true;
      const textarea = query('#clip-text');
      if (textarea && !textarea.value.trim()) {
        textarea.value = state.inspect?.plain_text || state.capture?.selectionText || state.capture?.fallbackText || '';
      }
      showCaptureReady();
      const words = (textarea?.value || '').trim().split(/\s+/).filter(Boolean).length;
      const host = state.capture?.url ? ` · ${hostOf(state.capture.url)}` : '';
      query('#clip-meta').textContent = `${words.toLocaleString()} words (edited)${host}`;
      query('#clip-warnings').hidden = true;
      renderLangMismatch(null);
      return;
    }

    query('#edit-text-field').hidden = true;
    if (!state.capture || !state.capture.ok) {
      showCaptureError(state.capture?.reason || 'Cannot capture this page.');
      return;
    }

    query('#capture-loading').hidden = false;
    query('#capture-error').hidden = true;
    query('#capture-ready').hidden = true;

    const titleInput = query('#clip-title');
    const titleEdited = Boolean(titleInput?.dataset.edited);
    const sourceUrl = capSourceUrl(state.capture.url);

    let body;
    if (state.mode === 'selection') {
      const selectionWords = countSelectionWords(state.capture.selectionText);
      if (!state.capture.selectionText || selectionWords < MIN_SELECTION_WORDS) {
        showCaptureError(`Select at least ${MIN_SELECTION_WORDS} words on the page to weave a selection.`);
        return;
      }
      body = {
        text: capText(state.capture.selectionText),
        source_url: sourceUrl,
        title_hint: capTitleHint(titleInput?.value || state.capture.title),
      };
    } else if (state.capture.html) {
      body = {
        html: state.capture.html,
        source_url: sourceUrl,
        title_hint: titleEdited ? capTitleHint(titleInput?.value) : null,
      };
    } else if (state.capture.fallbackText) {
      body = {
        text: capText(state.capture.fallbackText),
        source_url: sourceUrl,
        title_hint: titleEdited ? capTitleHint(titleInput?.value) : null,
      };
    } else {
      showCaptureError('No readable content found on this page.');
      return;
    }

    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    state.inspectController = controller;

    try {
      const inspected = await state.api('/api/import/inspect', {
        method: 'POST',
        body,
        signal: controller ? controller.signal : undefined,
      });
      if (seq !== state.inspectSeq) return;
      state.inspect = inspected;
      if (titleInput && !titleInput.dataset.edited) {
        titleInput.value = inspected.title || state.capture.title || '';
      }
      const textarea = query('#clip-text');
      if (textarea && inspected.plain_text && !textarea.dataset.edited) {
        textarea.value = inspected.plain_text;
      }
      renderInspectMeta(inspected, state.capture.url);
      showCaptureReady();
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

  async function handlePairChange(pairId, { source = 'select' } = {}) {
    if (!state.api || !pairId) return;
    const select = query('#clip-pair-select');
    const mismatchBox = query('#clip-lang-mismatch');
    const activeEl = doc ? doc.activeElement : null;
    const shouldRestoreSelect = Boolean(source === 'select' && select && activeEl === select);
    const shouldRestoreMismatch = Boolean(
      source === 'mismatch'
      && mismatchBox
      && activeEl
      && (activeEl === mismatchBox || (typeof mismatchBox.contains === 'function' && mismatchBox.contains(activeEl))),
    );
    if (select) select.disabled = true;
    try {
      await state.api('/api/import/pair', {
        method: 'POST',
        body: { active_pair: pairId },
      });
      const [freshStatus, freshOptions] = await Promise.all([
        state.api('/api/status'),
        state.api('/api/import/options').catch((err) => {
          logWarn('popup', 'Failed to refresh import options after pair switch', err);
          return null;
        }),
      ]);
      state.status = freshStatus;
      if (freshOptions) state.options = freshOptions;
      const modeTag = state.status?.mode || 'web';
      setStatusPill({
        online: true,
        text: `${pairCodeFromStatus(state.status)} · ${modeTag}`,
        title: `Connected to ${state.baseUrl}`,
      });
      setLlmWarningVisible(!isWeaveReady(state.status));
      renderPairSelector();
      if (state.options) renderWeaveSection();
      renderJobs();
      updateSubmitEnabled();
      if (state.mode !== 'edit') {
        await inspectCurrentMode();
      } else {
        renderLangMismatch(null);
      }
    } catch (err) {
      const errEl = query('#submit-error');
      if (errEl) {
        errEl.textContent = err?.message || 'Could not switch language pair.';
        errEl.hidden = false;
      }
      renderPairSelector();
    } finally {
      if (select) select.disabled = false;
      if (shouldRestoreSelect) {
        moveFocusIfLost(
          select,
          [() => query('#clip-pair-select'), () => query('#clip-title')],
          { force: true },
        );
      } else if (shouldRestoreMismatch) {
        moveFocusIfLost(
          mismatchBox,
          [
            () => query('#clip-title'),
            () => query('[data-mode].active', query('#mode-chips')),
            () => query('[data-mode]', query('#mode-chips')),
          ],
          { force: true },
        );
      }
    }
  }

  function setMode(mode) {
    const captureError = query('#capture-error');
    const activeEl = doc ? doc.activeElement : null;
    const captureErrorHadFocus = Boolean(
      captureError
      && !captureError.hidden
      && activeEl
      && (activeEl === captureError || (typeof captureError.contains === 'function' && captureError.contains(activeEl))),
    );
    state.mode = mode;
    syncToggleGroup(queryAll('[data-mode]', query('#mode-chips')), (btn) => btn.dataset.mode === mode);
    clearFieldError(query('#clip-text'), query('#submit-error'));
    const submitBtn = query('#btn-submit');
    if (submitBtn && !state.submitting) {
      submitBtn.textContent = defaultSubmitLabel;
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
    try {
      const injected = await chromeApi.scripting.executeScript({
        target: { tabId: tab.id },
        files: ['capture.js'],
      });
      const result = injected && injected[0] ? injected[0].result : null;
      if (!result) {
        return { ok: false, code: 'empty_capture', reason: 'Page capture returned no result.' };
      }
      return result;
    } catch (err) {
      return {
        ok: false,
        code: 'script_blocked',
        reason: String(err?.message || 'This page restricts extension capture. Switch to Edit text to paste manually.'),
      };
    }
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
    renderInspectMeta,
    renderLangMismatch,
    renderPairSelector,
    handlePairChange,
    inspectCurrentMode,
    setMode,
    captureActiveTab,
    updateSelectionHint,
  };
}

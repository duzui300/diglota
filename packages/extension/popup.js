import { $, $$, announce, clearFieldError, escapeHtml, hostOf, setFieldError, syncToggleGroup } from './vendor/dom.js';
import { installGlobalErrorHandlers, logError, logWarn } from './vendor/diag.js';
import { createApiClient } from './vendor/api.js';
import { bindWeaveControls, renderWeaveControlsHtml } from './vendor/weave-controls.js';
import { patchActiveJobCard, renderJobCardHtml } from './vendor/job-card.js';
import {
  isActiveJobStatus,
  targetLabelForJob as resolveTargetLabelForJob,
} from './vendor/job-status.js';
import { createPoller } from './vendor/poller.js';
import { countSelectionWords, primaryLangSubtag } from './vendor/text-utils.js';
import {
  THEME_LABELS,
  THEME_STORAGE_KEY,
  applyThemeToDocument,
  nextTheme,
  resolveTheme,
} from './vendor/theme.js';
import { capSourceUrl, capText, capTitleHint } from './lib/payload.js';

const DEFAULT_SUBMIT_LABEL = 'Weave & save to Diglota';
const MIN_SELECTION_WORDS = 120;

const state = {
  baseUrl: null,
  status: null,
  api: null,
  options: null,
  choice: { level: 'auto', ratio: null, weave: 'chunk' },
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
  jobCardHtmlCache: new Map(),
  jobsListBound: false,
  lastJobsListHtml: '',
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
  if (typeof document === 'undefined') return false;
  const active = document.activeElement;
  const activeInSource = Boolean(
    sourceEl
    && active
    && (active === sourceEl || (typeof sourceEl.contains === 'function' && sourceEl.contains(active))),
  );
  if (!force && !activeInSource) return false;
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
  return chrome.runtime.sendMessage(payload);
}

function targetLabelFromStatus(status) {
  return status?.language?.target?.name || 'target language';
}

function targetLabelForJob(job) {
  return resolveTargetLabelForJob(job, {
    pairs: state.status?.languages,
    fallback: targetLabelFromStatus(state.status),
  });
}

function pairCodeFromStatus(status) {
  const base = status?.language?.base?.code;
  const target = status?.language?.target?.code;
  if (base && target) return `${base.toUpperCase()} → ${target.toUpperCase()}`;
  return (status?.active_pair || status?.language_pair || 'Diglota').toUpperCase();
}

function isWeaveReady(status) {
  return Boolean(status?.weave_ready ?? status?.llm?.weave?.ready ?? status?.llm?.ready);
}

async function initTheme() {
  const stored = await chrome.storage.local.get([THEME_STORAGE_KEY]);
  applyTheme(resolveTheme(stored[THEME_STORAGE_KEY]));
}

function applyTheme(theme) {
  state.theme = applyThemeToDocument(theme);
  const btn = $('#btn-theme');
  const label = THEME_LABELS[state.theme] || 'Paper';
  if (btn) {
    btn.textContent = label;
    if (typeof btn.setAttribute === 'function') {
      btn.setAttribute('aria-label', `${label}, cycle theme`);
    }
  }
}

async function cycleTheme() {
  const next = nextTheme(state.theme);
  applyTheme(next);
  await chrome.storage.local.set({ [THEME_STORAGE_KEY]: next });
}

function setStatusPill({ online, text, title }) {
  const pill = $('#status-pill');
  const label = $('#status-text');
  const sr = $('#status-sr');
  if (pill) {
    pill.classList.toggle('is-online', Boolean(online));
    pill.classList.toggle('is-offline', online === false);
    if (title) pill.title = title;
  }
  if (label) label.textContent = text;
  if (sr) {
    if (online === true) {
      sr.textContent = title ? `${title}. ` : 'Connected. ';
    } else if (online === false) {
      sr.textContent = title ? `Disconnected. ${title}. ` : 'Disconnected. ';
    } else {
      sr.textContent = '';
    }
  }
}

function setLlmWarningVisible(visible) {
  const warning = $('#llm-warning');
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

function showCaptureError(message) {
  $('#capture-loading').hidden = true;
  $('#capture-ready').hidden = true;
  $('#capture-error').hidden = false;
  $('#capture-error-text').textContent = message;
  announceOnce('capture-error', message, { politeness: 'assertive' });
  updateSubmitEnabled();
}

function showCaptureReady() {
  $('#capture-loading').hidden = true;
  $('#capture-error').hidden = true;
  $('#capture-ready').hidden = false;
  state.lastAnnouncements.delete('capture-error');
  updateSubmitEnabled();
}

function updateSubmitEnabled() {
  const btn = $('#btn-submit');
  if (!btn) return;
  if (state.submitting) {
    btn.disabled = true;
    return;
  }
  const ready = Boolean(state.baseUrl && isWeaveReady(state.status));
  let hasContent = false;
  if (state.mode === 'page') {
    hasContent = Boolean(state.inspect && state.inspect.ok && (state.capture?.html || state.capture?.fallbackText));
  } else if (state.mode === 'selection') {
    hasContent = Boolean(state.inspect && state.inspect.ok && state.capture?.selectionText);
  } else {
    hasContent = Boolean(($('#clip-text')?.value || '').trim().length > 0);
  }
  btn.disabled = !(ready && hasContent);
  if (!btn.disabled) {
    btn.textContent = DEFAULT_SUBMIT_LABEL;
  }
}

function renderInspectMeta(inspect, fallbackUrl = '') {
  const parts = [];
  if (typeof inspect?.words === 'number') parts.push(`${inspect.words.toLocaleString()} words`);
  if (typeof inspect?.paragraphs === 'number') parts.push(`${inspect.paragraphs} paragraphs`);
  const sourceUrl = inspect?.source_url || inspect?.canonical_url || fallbackUrl;
  if (sourceUrl) parts.push(hostOf(sourceUrl));
  $('#clip-meta').textContent = parts.join(' · ');

  const warningsEl = $('#clip-warnings');
  const warnings = Array.isArray(inspect?.warnings) ? inspect.warnings.filter(Boolean) : [];
  if (warnings.length) {
    warningsEl.hidden = false;
    warningsEl.innerHTML = warnings.map((item) => `<div>${escapeHtml(item)}</div>`).join('');
  } else {
    warningsEl.hidden = true;
    warningsEl.innerHTML = '';
  }

  const excerptBox = $('#excerpt-box');
  const excerptText = $('#clip-excerpt');
  if (inspect?.excerpt && state.mode !== 'edit') {
    excerptBox.hidden = false;
    excerptText.textContent = inspect.excerpt;
  } else {
    excerptBox.hidden = true;
  }

  renderLangMismatch(inspect);
}

function renderLangMismatch(inspect) {
  const box = $('#clip-lang-mismatch');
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
  const activeTarget = primaryLangSubtag(state.status?.language?.target?.code);
  const matchingPair = pairs.find(
    (p) => primaryLangSubtag(p.base?.code || p.base_code) === detected
      && primaryLangSubtag(p.target?.code || p.target_code) === activeTarget,
  ) || pairs.find(
    (p) => primaryLangSubtag(p.base?.code || p.base_code) === detected,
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
  const btn = $('[data-switch-pair]', box);
  if (btn) {
    btn.addEventListener('click', () => handlePairChange(btn.dataset.switchPair, { source: 'mismatch' }));
  }
}

function renderPairSelector() {
  const row = $('#clip-pair-row');
  const select = $('#clip-pair-select');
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

async function handlePairChange(pairId, { source = 'select' } = {}) {
  if (!state.api || !pairId) return;
  const select = $('#clip-pair-select');
  const mismatchBox = $('#clip-lang-mismatch');
  const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
  const shouldRestoreSelect = Boolean(
    source === 'select' && select && activeEl === select,
  );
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
    const errEl = $('#submit-error');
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
        [() => $('#clip-pair-select'), () => $('#clip-title')],
        { force: true },
      );
    } else if (shouldRestoreMismatch) {
      moveFocusIfLost(
        mismatchBox,
        [() => $('#clip-title'), () => $('[data-mode].active', $('#mode-chips')), () => $('[data-mode]', $('#mode-chips'))],
        { force: true },
      );
    }
  }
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
  $('#submit-error').hidden = true;

  if (state.mode === 'edit') {
    $('#edit-text-field').hidden = false;
    $('#excerpt-box').hidden = true;
    const textarea = $('#clip-text');
    if (textarea && !textarea.value.trim()) {
      textarea.value = state.inspect?.plain_text || state.capture?.selectionText || state.capture?.fallbackText || '';
    }
    showCaptureReady();
    const words = (textarea?.value || '').trim().split(/\s+/).filter(Boolean).length;
    const host = state.capture?.url ? ` · ${hostOf(state.capture.url)}` : '';
    $('#clip-meta').textContent = `${words.toLocaleString()} words (edited)${host}`;
    $('#clip-warnings').hidden = true;
    renderLangMismatch(null);
    return;
  }

  $('#edit-text-field').hidden = true;
  if (!state.capture || !state.capture.ok) {
    showCaptureError(state.capture?.reason || 'Cannot capture this page.');
    return;
  }

  $('#capture-loading').hidden = false;
  $('#capture-error').hidden = true;
  $('#capture-ready').hidden = true;

  const titleInput = $('#clip-title');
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
    const textarea = $('#clip-text');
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

function setMode(mode) {
  const captureError = $('#capture-error');
  const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
  const captureErrorHadFocus = Boolean(
    captureError
    && !captureError.hidden
    && activeEl
    && (activeEl === captureError || (typeof captureError.contains === 'function' && captureError.contains(activeEl))),
  );
  state.mode = mode;
  syncToggleGroup($$('[data-mode]', $('#mode-chips')), (btn) => btn.dataset.mode === mode);
  clearFieldError($('#clip-text'), $('#submit-error'));
  const submitBtn = $('#btn-submit');
  if (submitBtn && !state.submitting) {
    submitBtn.textContent = DEFAULT_SUBMIT_LABEL;
  }
  inspectCurrentMode();
  if (mode === 'edit' && captureErrorHadFocus) {
    moveFocusIfLost(captureError, [() => $('#clip-text'), () => $('#clip-title')], { force: true });
  }
}

async function captureActiveTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || typeof tab.id !== 'number') {
    return { ok: false, code: 'no_tab', reason: 'No active browser tab found.' };
  }
  const url = String(tab.url || '');
  if (/^(chrome|edge|about|chrome-extension|moz-extension|devtools|view-source):/i.test(url)) {
    return {
      ok: false,
      code: 'unsupported_page',
      reason: 'Browser internal pages cannot be captured. Open a regular webpage or switch to Edit text.',
    };
  }
  try {
    const injected = await chrome.scripting.executeScript({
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

function renderWeaveSection() {
  const host = $('#weave-controls-host');
  if (!host || !state.options) return;
  const targetLabel = targetLabelFromStatus(state.status);
  const targetLang = state.status?.language?.target?.code || '';
  host.innerHTML = renderWeaveControlsHtml(state.options, state.choice, { targetLabel, targetLang });
  bindWeaveControls(host, state.options, state.choice, {
    targetLang,
    fetchPreview: (body) => state.api('/api/import/preview', { method: 'POST', body }),
    onChange: (choice) => {
      updateSubmitEnabled();
      sendBg({ action: 'saveChoice', choice: { ...choice } }).catch((err) => {
        logWarn('popup', 'Failed to persist weave choice', err);
      });
    },
  });
}

function renderWeaveOptionsError(seq) {
  const host = $('#weave-controls-host');
  if (!host) return;
  host.innerHTML = `<div class="error-box">
    <p role="alert">Could not load weave options from Diglota.</p>
    <div class="row" style="margin-top:8px">
      <button type="button" class="btn sm" id="btn-retry-options">Retry</button>
    </div>
  </div>`;
  const retryBtn = $('#btn-retry-options', host);
  if (retryBtn) {
    retryBtn.addEventListener('click', async () => {
      if (!state.api) return;
      retryBtn.disabled = true;
      try {
        const options = await state.api('/api/import/options');
        if (seq !== state.bootSeq) return;
        state.options = options;
        if (options) {
          renderWeaveSection();
        } else {
          renderWeaveOptionsError(seq);
        }
      } catch (err) {
        logWarn('popup', 'Retry loading import options failed', err);
        if (seq !== state.bootSeq) return;
        renderWeaveOptionsError(seq);
      }
    });
  }
}

function updateSelectionHint(captured) {
  const selBtn = $('[data-mode="selection"]', $('#mode-chips'));
  const hint = $('#selection-hint');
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

async function handleJobsListClick(event) {
  const target = event?.target;
  if (!target || typeof target.closest !== 'function') return;

  const openBtn = target.closest('[data-job-open]');
  if (openBtn) {
    const card = openBtn.closest('[data-job-id]');
    const job = state.jobs.find((item) => item.id === card?.dataset.jobId);
    sendBg({
      action: 'openLesson',
      slug: openBtn.dataset.jobOpen,
      baseUrl: job?.baseUrl || state.baseUrl,
    });
    return;
  }

  const cancelBtn = target.closest('[data-job-cancel]');
  if (cancelBtn) {
    await triggerCancelJob(cancelBtn);
    return;
  }

  const dismissBtn = target.closest('[data-job-dismiss]');
  if (dismissBtn) {
    await triggerDismissJob(dismissBtn);
  }
}

async function triggerCancelJob(btn) {
  const card = typeof btn.closest === 'function' ? btn.closest('[data-job-id]') : null;
  const jobId = btn.dataset.jobCancel;
  const job = state.jobs.find((item) => item.id === (card?.dataset.jobId || jobId));
  const errEl = $('#jobs-error') || $('#submit-error');
  if (errEl) errEl.hidden = true;
  btn.disabled = true;
  try {
    const res = await sendBg({
      action: 'cancelJob',
      jobId,
      baseUrl: job?.baseUrl || state.baseUrl,
    });
    if (!res || !res.ok) {
      throw new Error(res?.error || 'Could not cancel job.');
    }
    if (Array.isArray(res.jobs)) {
      state.jobs = res.jobs;
      renderJobs();
    }
  } catch (err) {
    btn.disabled = false;
    if (errEl) {
      errEl.textContent = err?.message || 'Could not cancel job.';
      errEl.hidden = false;
    }
  }
}

async function triggerDismissJob(btn) {
  const res = await sendBg({ action: 'dismissJob', jobId: btn.dataset.jobDismiss });
  if (res && Array.isArray(res.jobs)) {
    state.jobs = res.jobs;
    renderJobs();
  }
}

function captureFocusedJobControl(list) {
  const active = typeof document !== 'undefined' ? document.activeElement : null;
  if (!active || typeof list.contains !== 'function' || !list.contains(active)) return null;
  const card = typeof active.closest === 'function' ? active.closest('[data-job-id]') : null;
  if (!card) return null;
  const jobId = card.dataset?.jobId || '';
  if (!jobId) return null;
  if (active.dataset?.jobOpen) return { jobId, selector: '[data-job-open]' };
  if (active.dataset?.jobCancel) return { jobId, selector: '[data-job-cancel]' };
  if (active.dataset?.jobDismiss) return { jobId, selector: '[data-job-dismiss]' };
  if (String(active.tagName || '').toLowerCase() === 'summary') return { jobId, selector: '.job-details summary' };
  return { jobId, selector: null };
}

function restoreFocusedJobControl(list, focusInfo) {
  if (!focusInfo) return;
  const cards = Array.from(list.children || []);
  const targetCard = cards.find((el) => el.dataset?.jobId === focusInfo.jobId);
  if (targetCard) {
    const exact = focusInfo.selector && typeof targetCard.querySelector === 'function'
      ? targetCard.querySelector(focusInfo.selector)
      : null;
    if (exact && typeof exact.focus === 'function') {
      exact.focus();
      return;
    }
    const fallbackInCard = typeof targetCard.querySelector === 'function'
      ? targetCard.querySelector('[data-job-open], [data-job-cancel], [data-job-dismiss], .job-details summary')
      : null;
    if (fallbackInCard && typeof fallbackInCard.focus === 'function') {
      fallbackInCard.focus();
      return;
    }
  }
  const adjacent = typeof list.querySelector === 'function'
    ? list.querySelector('[data-job-open], [data-job-cancel], [data-job-dismiss], .job-details summary')
    : null;
  if (adjacent && typeof adjacent.focus === 'function') {
    adjacent.focus();
  }
}

function reconcileJobsList(list, renderedEntries) {
  if (!state.jobsListBound) {
    list.addEventListener('click', (event) => {
      handleJobsListClick(event).catch((err) => {
        logError('popup', 'Job card action failed', err);
      });
    });
    state.jobsListBound = true;
  }

  const focusInfo = captureFocusedJobControl(list);
  const existingById = new Map();
  for (const child of Array.from(list.children || [])) {
    const id = child.dataset?.jobId;
    if (id) existingById.set(id, child);
  }

  const nextIds = new Set(renderedEntries.map((entry) => entry.id));
  for (const [id, node] of existingById.entries()) {
    if (!nextIds.has(id)) {
      node.remove();
      state.jobCardHtmlCache.delete(id);
    }
  }

  renderedEntries.forEach((entry, index) => {
    const { id, html, job } = entry;
    let cardNode = existingById.get(id);
    const cachedHtml = state.jobCardHtmlCache.get(id);

    if (cardNode && job && isActiveJobStatus(job.status) && patchActiveJobCard(cardNode, job)) {
      state.jobCardHtmlCache.set(id, html);
    } else if (!cardNode || cachedHtml !== html) {
      const wasDetailsOpen = Boolean(
        cardNode
        && typeof cardNode.querySelector === 'function'
        && cardNode.querySelector('.job-details')?.open,
      );
      const wrapper = document.createElement('div');
      wrapper.innerHTML = html;
      const nextNode = wrapper.firstElementChild;
      if (nextNode) {
        if (wasDetailsOpen && typeof nextNode.querySelector === 'function') {
          const nextDetails = nextNode.querySelector('.job-details');
          if (nextDetails) nextDetails.open = true;
        }
        if (cardNode && cardNode.parentNode === list) {
          list.replaceChild(nextNode, cardNode);
        } else {
          list.appendChild(nextNode);
        }
        cardNode = nextNode;
        state.jobCardHtmlCache.set(id, html);
      }
    }

    if (cardNode) {
      const currentAtIndex = list.children[index];
      if (currentAtIndex !== cardNode) {
        list.insertBefore(cardNode, currentAtIndex || null);
      }
    }
  });

  if (focusInfo && (typeof document === 'undefined' || !list.contains(document.activeElement))) {
    restoreFocusedJobControl(list, focusInfo);
  }
}

function announceJobStatusTransitions(jobs) {
  const list = Array.isArray(jobs) ? jobs : [];
  if (!state.jobStatusesInitialized) {
    state.lastJobStatuses.clear();
    for (const job of list) {
      if (job && job.id) state.lastJobStatuses.set(String(job.id), String(job.status || ''));
    }
    state.jobStatusesInitialized = true;
    return;
  }

  const nextIds = new Set();
  for (const job of list) {
    if (!job || !job.id) continue;
    const id = String(job.id);
    const status = String(job.status || '');
    nextIds.add(id);
    const prevStatus = state.lastJobStatuses.get(id);
    if (prevStatus === status) continue;

    const title = String(job.title || '').trim() || 'Diglota lesson';
    if (status === 'done') {
      announce(`Weaving complete: ${title}`, { politeness: 'polite' });
    } else if (status === 'failed') {
      const detail = String(job.error || '').trim();
      announce(
        detail ? `Weaving failed: ${title} — ${detail}` : `Weaving failed: ${title}`,
        { politeness: 'assertive' },
      );
    } else if (status === 'cancelled') {
      announce(`Weaving cancelled: ${title}`, { politeness: 'polite' });
    } else if (prevStatus === undefined && isActiveJobStatus(status)) {
      announce(`Weaving started: ${title}`, { politeness: 'polite' });
    }
    state.lastJobStatuses.set(id, status);
  }

  for (const id of Array.from(state.lastJobStatuses.keys())) {
    if (!nextIds.has(id)) {
      state.lastJobStatuses.delete(id);
    }
  }
}

function renderJobs() {
  announceJobStatusTransitions(state.jobs);
  const section = $('#jobs-section');
  const list = $('#jobs-list');
  if (!section || !list) return;
  if (!state.jobs.length) {
    moveFocusIfLost(section, [
      () => $('#btn-submit'),
      () => $('#clip-title'),
      () => $('[data-mode].active', $('#mode-chips')),
      () => $('[data-mode]', $('#mode-chips')),
    ]);
    section.hidden = true;
    state.jobCardHtmlCache.clear();
    state.lastJobsListHtml = '';
    if (typeof document.createElement === 'function' && typeof list.replaceChildren === 'function') {
      list.replaceChildren();
    } else {
      list.innerHTML = '';
    }
    stopPopupPolling();
    return;
  }
  section.hidden = false;

  const renderedEntries = state.jobs.map((job) => ({
    id: String(job.id || ''),
    job,
    html: renderJobCardHtml(job, {
      targetLabel: targetLabelForJob(job),
      openLabel: 'Read it',
      showDismiss: true,
      showRecovery: false,
    }),
  }));

  if (typeof document.createElement === 'function') {
    reconcileJobsList(list, renderedEntries);
  } else {
    const joined = renderedEntries.map((entry) => entry.html).join('');
    if (joined !== state.lastJobsListHtml) {
      state.lastJobsListHtml = joined;
      list.innerHTML = joined;
      $$('[data-job-open]', list).forEach((btn) => btn.addEventListener('click', () => {
        const card = typeof btn.closest === 'function' ? btn.closest('[data-job-id]') : null;
        const job = state.jobs.find((item) => item.id === card?.dataset.jobId);
        sendBg({
          action: 'openLesson',
          slug: btn.dataset.jobOpen,
          baseUrl: job?.baseUrl || state.baseUrl,
        });
      }));
      $$('[data-job-cancel]', list).forEach((btn) => btn.addEventListener('click', () => triggerCancelJob(btn)));
      $$('[data-job-dismiss]', list).forEach((btn) => btn.addEventListener('click', () => triggerDismissJob(btn)));
    }
  }

  const hasActive = state.jobs.some((job) => isActiveJobStatus(job.status));
  if (hasActive) {
    startPopupPolling();
  } else {
    stopPopupPolling();
  }
}

const popupPoller = createPoller(
  async () => {
    const res = await sendBg({ action: 'pollNow' });
    if (popupPoller.isActive() && res && Array.isArray(res.jobs)) {
      state.jobs = res.jobs;
      renderJobs();
    }
  },
  {
    intervalMs: 1500,
    immediate: false,
    onError: (err) => {
      logWarn('popup', 'Popup job poll failed', err);
    },
  },
);

function startPopupPolling() {
  popupPoller.start();
}

function stopPopupPolling() {
  popupPoller.stop();
}

async function handleSubmit() {
  if (!state.api) return;
  const btn = $('#btn-submit');
  const errEl = $('#submit-error');
  errEl.hidden = true;

  const sourceUrl = capSourceUrl(state.capture?.url);
  const titleHint = capTitleHint($('#clip-title')?.value);

  let body;
  if (state.mode === 'page' && state.capture?.html) {
    body = {
      html: state.capture.html,
      source_url: sourceUrl,
      title_hint: titleHint,
      level: state.choice.level,
      ratio: state.choice.ratio,
      weave: state.choice.weave,
    };
  } else if (state.mode === 'page' && state.capture?.fallbackText) {
    body = {
      text: capText(state.capture.fallbackText),
      source_url: sourceUrl,
      title_hint: titleHint,
      level: state.choice.level,
      ratio: state.choice.ratio,
      weave: state.choice.weave,
    };
  } else if (state.mode === 'selection') {
    body = {
      text: capText(state.capture?.selectionText) || '',
      source_url: sourceUrl,
      title_hint: titleHint,
      level: state.choice.level,
      ratio: state.choice.ratio,
      weave: state.choice.weave,
    };
  } else {
    const clipText = $('#clip-text');
    const edited = capText(clipText?.value);
    if (!edited) {
      setFieldError(clipText, errEl, 'Enter or paste article text before weaving.');
      return;
    }
    clearFieldError(clipText, errEl);
    body = {
      text: edited,
      source_url: sourceUrl,
      title_hint: titleHint,
      level: state.choice.level,
      ratio: state.choice.ratio,
      weave: state.choice.weave,
    };
  }

  const submitHadFocus = typeof document !== 'undefined' && document.activeElement === btn;
  state.submitting = true;
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner" aria-hidden="true"></span> Starting weave…';

  let queued;
  try {
    queued = await state.api('/api/import', { method: 'POST', body });
  } catch (err) {
    state.submitting = false;
    errEl.textContent = err?.message || 'Failed to start weave.';
    errEl.hidden = false;
    btn.textContent = DEFAULT_SUBMIT_LABEL;
    updateSubmitEnabled();
    return;
  }

  const stubJob = {
    id: queued.job_id,
    status: queued.status || 'queued',
    title: body.title_hint || state.inspect?.title || 'Current page',
    language_pair: state.status?.active_pair || state.status?.language_pair || null,
    created_at: Date.now() / 1000,
  };
  const targetLabel = targetLabelFromStatus(state.status);

  try {
    const trackRes = await sendBg({
      action: 'trackJob',
      job: stubJob,
      baseUrl: state.baseUrl,
      targetLabel,
    });
    if (trackRes && Array.isArray(trackRes.jobs)) {
      state.jobs = trackRes.jobs;
      renderJobs();
    }
  } catch (err) {
    logWarn('popup', 'Failed to track queued job stub', err, { jobId: queued.job_id });
  }

  try {
    const freshJob = await state.api(`/api/jobs/${encodeURIComponent(queued.job_id)}`);
    if (freshJob && freshJob.id) {
      const enrichRes = await sendBg({
        action: 'trackJob',
        job: freshJob,
        baseUrl: state.baseUrl,
        targetLabel,
      });
      if (enrichRes && Array.isArray(enrichRes.jobs)) {
        state.jobs = enrichRes.jobs;
        renderJobs();
      }
    }
  } catch (err) {
    logWarn('popup', 'Failed to enrich queued job', err, { jobId: queued.job_id });
  }

  state.submitting = false;
  btn.textContent = 'Queued in Diglota';
  btn.disabled = true;
  moveFocusIfLost(
    btn,
    [
      () => $(`[data-job-id="${queued.job_id}"] [data-job-cancel]`),
      () => $('[data-job-cancel]'),
      () => $('#btn-open-library'),
    ],
    { force: submitHadFocus },
  );
  const prefersReducedMotion = Boolean(
    typeof window !== 'undefined'
    && typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches,
  );
  $('#jobs-section')?.scrollIntoView({
    behavior: prefersReducedMotion ? 'auto' : 'smooth',
    block: 'nearest',
  });
}

async function boot() {
  const seq = ++state.bootSeq;
  const themePromise = initTheme().catch((err) => {
    logWarn('popup', 'Failed to initialize theme', err);
  });
  sendBg({ action: 'clearBadge' }).catch((err) => {
    logWarn('popup', 'Failed to clear extension badge', err);
  });

  setStatusPill({ online: null, text: 'Connecting…' });

  let jobsPolled = false;
  const bgStatePromise = sendBg({ action: 'getState' }).catch((err) => {
    logWarn('popup', 'Failed to read background extension state', err);
    return null;
  });
  const bgStateReady = bgStatePromise.then((bgState) => {
    if (seq !== state.bootSeq) return;
    if (bgState && bgState.ok) {
      state.choice = { ...state.choice, ...(bgState.choice || {}) };
      if (!jobsPolled) {
        state.jobs = Array.isArray(bgState.jobs) ? bgState.jobs : [];
        renderJobs();
      }
    }
  });

  const discoverPromise = sendBg({ action: 'discover' }).catch((err) => {
    logWarn('popup', 'Failed to discover Diglota server', err);
    return null;
  });
  const capturePromise = captureActiveTab().catch((err) => ({
    ok: false,
    code: 'capture_error',
    reason: String(err?.message || 'Cannot capture this page.'),
  }));

  const discovered = await discoverPromise;
  if (seq !== state.bootSeq) return;

  if (!discovered || !discovered.ok) {
    state.baseUrl = null;
    state.status = null;
    state.api = null;
    const isRefused = discovered?.code === 'origin_refused';
    setStatusPill({
      online: false,
      text: isRefused ? 'Origin refused' : 'Offline',
      title: discovered?.error || 'Diglota server not found',
    });
    const offlineTitleText = isRefused ? 'Extension origin refused' : 'Diglota is not running';
    const offlineDescText = isRefused
      ? 'Diglota rejected requests from this extension. Open Server settings to copy your extension ID and add it to DIGLOT_ALLOWED_EXTENSION_IDS.'
      : 'Start the Diglota web server or Windows desktop app on this machine, then retry.';
    const offlineTitle = $('#offline-title');
    const offlineDesc = $('#offline-desc');
    if (offlineTitle) {
      offlineTitle.textContent = offlineTitleText;
    }
    if (offlineDesc) {
      offlineDesc.textContent = offlineDescText;
    }
    $('#offline-panel').hidden = false;
    setLlmWarningVisible(false);
    $('#capture-section').hidden = true;
    $('#weave-section').hidden = true;
    announceOnce('offline-panel', `${offlineTitleText}. ${offlineDescText}`, { politeness: 'assertive' });
    await Promise.all([themePromise, bgStateReady]);
    return;
  }

  state.baseUrl = discovered.baseUrl;
  state.status = discovered.status;
  state.api = createApiClient({ baseUrl: state.baseUrl });

  const modeTag = state.status?.mode || 'web';
  setStatusPill({
    online: true,
    text: `${pairCodeFromStatus(state.status)} · ${modeTag}`,
    title: `Connected to ${state.baseUrl}`,
  });

  const offlinePanel = $('#offline-panel');
  const activeBeforeBoot = typeof document !== 'undefined' ? document.activeElement : null;
  const offlineHadFocus = Boolean(
    offlinePanel
    && !offlinePanel.hidden
    && activeBeforeBoot
    && (activeBeforeBoot === offlinePanel || (typeof offlinePanel.contains === 'function' && offlinePanel.contains(activeBeforeBoot))),
  );
  offlinePanel.hidden = true;
  state.lastAnnouncements.delete('offline-panel');
  setLlmWarningVisible(!isWeaveReady(state.status));
  $('#capture-section').hidden = false;
  $('#weave-section').hidden = false;
  if (offlineHadFocus) {
    moveFocusIfLost(
      offlinePanel,
      [() => $('#clip-title'), () => $('[data-mode].active', $('#mode-chips')), () => $('[data-mode]', $('#mode-chips'))],
      { force: true },
    );
  }
  renderPairSelector();

  const optionsPromise = state.api('/api/import/options').catch((err) => {
    logWarn('popup', 'Failed to load import options', err);
    return null;
  });
  const optionsReady = Promise.all([optionsPromise, bgStateReady]).then(([options]) => {
    if (seq !== state.bootSeq) return;
    state.options = options;
    if (options) {
      renderWeaveSection();
    } else {
      renderWeaveOptionsError(seq);
    }
  });

  const captureReady = capturePromise.then((captured) => {
    if (seq !== state.bootSeq) return;
    state.capture = captured;
    const hasSelection = updateSelectionHint(captured);

    if (hasSelection) {
      setMode('selection');
    } else if (captured && captured.ok) {
      setMode('page');
    } else {
      showCaptureError(captured?.reason || 'Cannot capture this page.');
    }
  });

  const pollReady = sendBg({ action: 'pollNow' }).catch((err) => {
    logWarn('popup', 'Initial background job poll failed', err);
    return null;
  }).then((polled) => {
    if (seq !== state.bootSeq) return;
    if (polled && Array.isArray(polled.jobs)) {
      jobsPolled = true;
      state.jobs = polled.jobs;
      renderJobs();
    }
  });

  await Promise.all([themePromise, bgStateReady, optionsReady, captureReady, pollReady]);
}

$('#btn-theme')?.addEventListener('click', () => cycleTheme());
$('#btn-options')?.addEventListener('click', () => chrome.runtime.openOptionsPage());
$('#btn-offline-options')?.addEventListener('click', () => chrome.runtime.openOptionsPage());
$('#btn-retry')?.addEventListener('click', () => boot());
$('#btn-open-app-settings')?.addEventListener('click', () => {
  sendBg({ action: 'openApp', baseUrl: state.baseUrl, hash: '#/library' });
});
$('#btn-open-library')?.addEventListener('click', () => {
  sendBg({ action: 'openApp', baseUrl: state.baseUrl, hash: '#/library' });
});
$('#btn-switch-edit')?.addEventListener('click', () => setMode('edit'));
$('#btn-submit')?.addEventListener('click', () => handleSubmit());
$('#clip-pair-select')?.addEventListener('change', (event) => {
  handlePairChange(event.target.value);
});

$$('[data-mode]', $('#mode-chips')).forEach((btn) => {
  btn.addEventListener('click', () => {
    if (!btn.disabled) setMode(btn.dataset.mode);
  });
});

$('#clip-title')?.addEventListener('input', (event) => {
  event.target.dataset.edited = '1';
  updateSubmitEnabled();
});

$('#clip-text')?.addEventListener('input', (event) => {
  event.target.dataset.edited = '1';
  if (state.mode === 'edit') {
    const words = ($('#clip-text').value || '').trim().split(/\s+/).filter(Boolean).length;
    const host = state.capture?.url ? ` · ${hostOf(state.capture.url)}` : '';
    $('#clip-meta').textContent = `${words.toLocaleString()} words (edited)${host}`;
    updateSubmitEnabled();
  }
});

window.addEventListener('unload', () => stopPopupPolling());

installGlobalErrorHandlers('extension-popup');
boot();

import { $, $$, clearFieldError, escapeHtml, hostOf, setFieldError, syncToggleGroup } from './vendor/dom.js';
import { createApiClient } from './vendor/api.js';
import { bindWeaveControls, renderWeaveControlsHtml } from './vendor/weave-controls.js';
import { renderJobCardHtml } from './vendor/job-card.js';
import { capSourceUrl, capText, capTitleHint } from './lib/payload.js';

const THEMES = ['paper', 'sepia', 'night'];
const THEME_LABELS = { paper: 'Paper', sepia: 'Sepia', night: 'Night' };
const THEME_KEY = 'diglota.theme';
const DEFAULT_SUBMIT_LABEL = 'Weave & save to Diglota';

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
  submitting: false,
  mode: 'page',
  jobs: [],
  pollTimer: null,
  theme: 'paper',
};

function sendBg(payload) {
  return chrome.runtime.sendMessage(payload);
}

function targetLabelFromStatus(status) {
  return status?.language?.target?.name || 'target language';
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
  const stored = await chrome.storage.local.get([THEME_KEY]);
  let chosen = stored[THEME_KEY];
  if (!THEMES.includes(chosen)) {
    chosen = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches
      ? 'night'
      : 'paper';
  }
  applyTheme(chosen);
}

function applyTheme(theme) {
  state.theme = THEMES.includes(theme) ? theme : 'paper';
  document.documentElement.dataset.theme = state.theme;
  const btn = $('#btn-theme');
  if (btn) btn.textContent = THEME_LABELS[state.theme] || 'Paper';
}

async function cycleTheme() {
  const next = THEMES[(THEMES.indexOf(state.theme) + 1) % THEMES.length];
  applyTheme(next);
  await chrome.storage.local.set({ [THEME_KEY]: next });
}

function setStatusPill({ online, text, title }) {
  const pill = $('#status-pill');
  const label = $('#status-text');
  if (pill) {
    pill.classList.toggle('is-online', Boolean(online));
    pill.classList.toggle('is-offline', online === false);
    if (title) pill.title = title;
  }
  if (label) label.textContent = text;
}

function showCaptureError(message) {
  $('#capture-loading').hidden = true;
  $('#capture-ready').hidden = true;
  $('#capture-error').hidden = false;
  $('#capture-error-text').textContent = message;
  updateSubmitEnabled();
}

function showCaptureReady() {
  $('#capture-loading').hidden = true;
  $('#capture-error').hidden = true;
  $('#capture-ready').hidden = false;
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
    hasContent = Boolean(state.capture?.selectionText);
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
}

async function inspectCurrentMode() {
  if (!state.api) return;
  const seq = ++state.inspectSeq;
  if (state.inspectController) {
    try { state.inspectController.abort(); } catch {}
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
    if (!state.capture.selectionText) {
      showCaptureError('Select at least a sentence on the page to weave a selection.');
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
  state.mode = mode;
  syncToggleGroup($$('[data-mode]', $('#mode-chips')), (btn) => btn.dataset.mode === mode);
  clearFieldError($('#clip-text'), $('#submit-error'));
  const submitBtn = $('#btn-submit');
  if (submitBtn && !state.submitting) {
    submitBtn.textContent = DEFAULT_SUBMIT_LABEL;
  }
  inspectCurrentMode();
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
  host.innerHTML = renderWeaveControlsHtml(state.options, state.choice, { targetLabel });
  bindWeaveControls(host, state.options, state.choice, {
    fetchPreview: (body) => state.api('/api/import/preview', { method: 'POST', body }),
    onChange: (choice) => {
      sendBg({ action: 'saveChoice', choice: { ...choice } }).catch(() => {});
    },
  });
}

function renderJobs() {
  const section = $('#jobs-section');
  const list = $('#jobs-list');
  if (!section || !list) return;
  if (!state.jobs.length) {
    section.hidden = true;
    stopPopupPolling();
    return;
  }
  section.hidden = false;
  const defaultTarget = targetLabelFromStatus(state.status);
  list.innerHTML = state.jobs.map((job) => renderJobCardHtml(job, {
    targetLabel: job.targetLabel || defaultTarget,
    openLabel: 'Read it',
    showDismiss: true,
  })).join('');

  $$('[data-job-open]', list).forEach((btn) => btn.addEventListener('click', () => {
    const card = btn.closest('[data-job-id]');
    const job = state.jobs.find((item) => item.id === card?.dataset.jobId);
    sendBg({
      action: 'openLesson',
      slug: btn.dataset.jobOpen,
      baseUrl: job?.baseUrl || state.baseUrl,
    });
  }));

  $$('[data-job-cancel]', list).forEach((btn) => btn.addEventListener('click', async () => {
    const card = btn.closest('[data-job-id]');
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
  }));

  $$('[data-job-dismiss]', list).forEach((btn) => btn.addEventListener('click', async () => {
    const res = await sendBg({ action: 'dismissJob', jobId: btn.dataset.jobDismiss });
    if (res && Array.isArray(res.jobs)) {
      state.jobs = res.jobs;
      renderJobs();
    }
  }));

  const hasActive = state.jobs.some((job) => job.status === 'running' || job.status === 'queued');
  if (hasActive) {
    startPopupPolling();
  } else {
    stopPopupPolling();
  }
}

function startPopupPolling() {
  if (state.pollTimer) return;
  state.pollTimer = setInterval(async () => {
    try {
      const res = await sendBg({ action: 'pollNow' });
      if (res && Array.isArray(res.jobs)) {
        state.jobs = res.jobs;
        renderJobs();
      }
    } catch {
      // Stop silently if popup or SW is closing.
    }
  }, 1500);
}

function stopPopupPolling() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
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
  } catch {
    // Best-effort tracking; enrichment or alarm poll will reconcile.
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
  } catch {
    // Transient GET failure must not fail an already-queued weave.
  }

  state.submitting = false;
  btn.textContent = 'Queued in Diglota';
  btn.disabled = true;
  $('#jobs-section')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

async function boot() {
  await initTheme();
  sendBg({ action: 'clearBadge' }).catch(() => {});

  const bgState = await sendBg({ action: 'getState' });
  if (bgState && bgState.ok) {
    state.choice = { ...state.choice, ...(bgState.choice || {}) };
    state.jobs = Array.isArray(bgState.jobs) ? bgState.jobs : [];
    renderJobs();
  }

  setStatusPill({ online: null, text: 'Connecting…' });
  const discovered = await sendBg({ action: 'discover' });

  if (!discovered || !discovered.ok) {
    state.baseUrl = null;
    state.status = null;
    state.api = null;
    setStatusPill({ online: false, text: 'Offline', title: discovered?.error || 'Diglota server not found' });
    $('#offline-panel').hidden = false;
    $('#llm-warning').hidden = true;
    $('#capture-section').hidden = true;
    $('#weave-section').hidden = true;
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

  $('#offline-panel').hidden = true;
  $('#llm-warning').hidden = isWeaveReady(state.status);
  $('#capture-section').hidden = false;
  $('#weave-section').hidden = false;

  const [options, captured, polled] = await Promise.all([
    state.api('/api/import/options').catch(() => null),
    captureActiveTab(),
    sendBg({ action: 'pollNow' }).catch(() => null),
  ]);

  if (polled && Array.isArray(polled.jobs)) {
    state.jobs = polled.jobs;
    renderJobs();
  }

  state.options = options;
  if (options) {
    renderWeaveSection();
  }

  state.capture = captured;
  const selBtn = $('[data-mode="selection"]', $('#mode-chips'));
  if (selBtn) {
    selBtn.disabled = !Boolean(captured && captured.ok && captured.selectionText);
  }

  if (captured && captured.ok && captured.selectionText) {
    setMode('selection');
  } else if (captured && captured.ok) {
    setMode('page');
  } else {
    showCaptureError(captured?.reason || 'Cannot capture this page.');
  }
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

boot();

import { $, $$, toast } from '../lib/dom.js';
import { api, invalidateGlossary } from '../lib/api.js';
import { getAvailablePairs, getLanguagePair, targetName } from '../lib/language.js';
import { cleanJobTitle, renderJobCardHtml } from '../lib/job-card.js';
import { restoreFocus, saveFocus } from '../lib/focus.js';
import { closeModal } from './overlays.js';

export const jobState = new Map();
const notifiedJobs = new Set();
const jobListeners = new Set();
let eventSource = null;
let pollTimer = null;
let pollActive = false;
let pollInFlight = false;
let reconnectTimer = null;
let jobsInitialized = false;
let activityPreviousFocus = null;
let lastActivityHtml = null;

export function onJobUpdate(fn) {
  if (typeof fn !== 'function') return () => {};
  jobListeners.add(fn);
  return () => jobListeners.delete(fn);
}

export function targetLabelForJob(job) {
  const pairId = job?.result?.language_pair || job?.language_pair || '';
  if (pairId) {
    const match = getAvailablePairs().find((p) => p.id === pairId);
    if (match?.target?.name) return match.target.name;
    const active = getLanguagePair();
    if (active?.id === pairId && active?.target?.name) return active.target.name;
  }
  return targetName();
}

function activeJobCount() {
  return [...jobState.values()].filter((j) => j.status === 'running' || j.status === 'queued').length;
}

export function refreshJobPill() {
  const btn = $('#btn-activity');
  const pill = $('#job-pill');
  const active = activeJobCount();
  if (btn) btn.hidden = jobState.size === 0;
  if (pill) {
    pill.hidden = !active;
    pill.textContent = active;
  }
}

function applyJobUpdate(job, { render = true } = {}) {
  jobState.set(job.id, job);
  const settled = job.status === 'done' || job.status === 'failed' || job.status === 'cancelled';
  let justSettled = false;

  if (settled && !notifiedJobs.has(job.id)) {
    notifiedJobs.add(job.id);
    justSettled = true;
    if (job.status === 'done') {
      if (job.kind === 'import') {
        invalidateGlossary();
      }
      const ratio = Math.round((job.result?.target_ratio ?? job.result?.spanish_ratio ?? 0) * 100);
      const detail = job.kind === 'import' && job.result
        ? `${job.result.words} words, ${ratio}% ${targetLabelForJob(job)}`
        : 'ready';
      toast(`Done. ${cleanJobTitle(job.title).slice(0, 60)}. ${detail}`, 'ok');
    } else if (job.status === 'failed') {
      toast(`Failed. ${cleanJobTitle(job.title).slice(0, 50)}. ${(job.error || 'failed').slice(0, 140)}`, 'err');
    } else {
      toast(`Cancelled: ${cleanJobTitle(job.title).slice(0, 50)}`);
    }
  }

  if (render) {
    renderActivity();
    renderJobDetail(job.id);
    refreshJobPill();
  }
  for (const listener of [...jobListeners]) {
    try { listener(job, { justSettled }); } catch {}
  }
}

export function updateJob(job) {
  applyJobUpdate(job, { render: true });
}

export function jobCard(job) {
  return renderJobCardHtml(job, { targetLabel: targetLabelForJob(job), showRecovery: true });
}

async function retryJobById(jobId, host = null) {
  const job = jobState.get(jobId);
  const rp = job && job.retry_params && typeof job.retry_params === 'object' ? job.retry_params : null;
  if (!job?.retryable || !rp || (!rp.url && !rp.text)) {
    toast('This job cannot be retried automatically. Switch to Paste instead.', 'err');
    return;
  }
  const response = await api('/api/import', {
    method: 'POST',
    body: {
      url: rp.url || null,
      text: rp.text || null,
      source_url: rp.source_url || null,
      title_hint: rp.title_hint || null,
      level: rp.level || null,
      ratio: rp.ratio ?? null,
      weave: rp.weave || null,
    },
  });
  const fresh = await api(`/api/jobs/${encodeURIComponent(response.job_id)}`);
  if (host) host.dataset.jobDetail = String(fresh.id);
  updateJob(fresh);
  toast('Retrying weave in background', 'ok');
}

function triggerSwitchToPaste(jobId) {
  const job = jobState.get(jobId);
  closeActivity({ restore: false });
  if (typeof window !== 'undefined' && typeof CustomEvent !== 'undefined') {
    window.dispatchEvent(new CustomEvent('diglota:switch-to-paste', {
      detail: {
        jobId,
        job: job || null,
        url: job?.retry_params?.url || job?.retry_params?.source_url || '',
        title: job?.retry_params?.title_hint || cleanJobTitle(job?.title || ''),
      },
    }));
  }
}

function bindJobActions(container, { isDetailHost = false } = {}) {
  $$('[data-job-cancel]', container).forEach((button) => button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      await api(`/api/jobs/${encodeURIComponent(button.dataset.jobCancel)}/cancel`, { method: 'POST' });
    } catch (err) {
      button.disabled = false;
      toast(err.message, 'err');
    }
  }));
  $$('[data-job-dismiss]', container).forEach((button) => button.addEventListener('click', async () => {
    const id = button.dataset.jobDismiss;
    button.disabled = true;
    try {
      await api(`/api/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' });
      jobState.delete(id);
      if (isDetailHost) {
        container.innerHTML = '';
      }
      renderActivity();
      refreshJobPill();
    } catch (err) {
      button.disabled = false;
      toast(err.message, 'err');
    }
  }));
  $$('[data-job-open]', container).forEach((button) => button.addEventListener('click', () => {
    const slug = button.dataset.jobOpen;
    if (isDetailHost) closeModal();
    else closeActivity({ restore: false });
    location.hash = `#/read/${encodeURIComponent(slug)}`;
  }));
  $$('[data-job-retry]', container).forEach((button) => button.addEventListener('click', async () => {
    const id = button.dataset.jobRetry;
    button.disabled = true;
    try {
      await retryJobById(id, isDetailHost ? container : null);
    } catch (err) {
      button.disabled = false;
      toast(err.message, 'err');
    }
  }));
  $$('[data-job-paste]', container).forEach((button) => button.addEventListener('click', () => {
    triggerSwitchToPaste(button.dataset.jobPaste);
  }));
}

export function renderActivity() {
  const panel = $('#activity');
  if (panel && panel.hidden) return;
  const list = $('#activity-list');
  if (!list) return;
  const jobs = [...jobState.values()].sort((a, b) => (b.created_at || 0) - (a.created_at || 0));

  const nextHtml = !jobs.length
    ? `<p class="muted small" style="padding:20px 4px">
      No active weaves. Lessons you weave in the background will appear here.</p>`
    : jobs.map(jobCard).join('');

  if (nextHtml === lastActivityHtml) return;
  lastActivityHtml = nextHtml;
  list.innerHTML = nextHtml;
  if (jobs.length) {
    bindJobActions(list, { isDetailHost: false });
  }
}

export function renderJobDetail(jobId) {
  const host = $$('[data-job-detail]').find((el) => el.dataset.jobDetail === String(jobId));
  if (!host) return;
  const job = jobState.get(jobId);
  if (!job) return;
  host.innerHTML = jobCard(job);
  bindJobActions(host, { isDetailHost: true });
}

export function openActivity() {
  const panel = $('#activity');
  if (!panel) return;
  if (panel.hidden) {
    activityPreviousFocus = saveFocus();
  }
  panel.hidden = false;
  const scrim = $('#activity-scrim');
  if (scrim) scrim.hidden = false;
  renderActivity();
  if (typeof panel.focus === 'function') {
    try {
      panel.focus({ preventScroll: true });
    } catch {
      panel.focus();
    }
  }
}

export function closeActivity({ restore = true } = {}) {
  const panel = $('#activity');
  const wasOpen = Boolean(panel && !panel.hidden);
  if (panel) panel.hidden = true;
  const scrim = $('#activity-scrim');
  if (scrim) scrim.hidden = true;
  const prev = activityPreviousFocus;
  activityPreviousFocus = null;
  if (wasOpen && restore) {
    const trigger = $('#btn-activity');
    restoreFocus(prev || trigger, trigger && !trigger.hidden ? trigger : null);
  }
}

export function initJobs() {
  if (jobsInitialized || typeof document === 'undefined') return;
  jobsInitialized = true;

  $('#btn-activity')?.addEventListener('click', () => {
    if ($('#activity').hidden) openActivity(); else closeActivity();
  });
  $('#activity-close')?.addEventListener('click', () => closeActivity());
  $('#activity-scrim')?.addEventListener('click', () => closeActivity({ restore: false }));

  // Exclude #btn-activity so clicking the toggle button does not close then immediately reopen.
  document.addEventListener('mousedown', (event) => {
    const panel = $('#activity');
    if (!panel || panel.hidden) return;
    const target = event.target;
    if (target && target.closest && (target.closest('#activity') || target.closest('#btn-activity'))) return;
    closeActivity({ restore: false });
  }, true);
  $('#activity-clear')?.addEventListener('click', async () => {
    try {
      await api('/api/jobs', { method: 'DELETE' });
      for (const [id, job] of jobState) {
        if (job.status !== 'running' && job.status !== 'queued') jobState.delete(id);
      }
      renderActivity();
      refreshJobPill();
    } catch (err) { toast(err.message, 'err'); }
  });
}

export function stopPolling() {
  pollActive = false;
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

export function connectJobStream() {
  stopPolling();
  if (typeof window === 'undefined' || !window.EventSource) {
    pollJobs();
    return;
  }
  eventSource = new EventSource('/api/jobs/stream');
  eventSource.onmessage = (event) => {
    let message;
    try { message = JSON.parse(event.data); } catch { return; }
    if (message.type === 'snapshot') {
      (message.jobs || []).forEach((job) => {
        if (job.status !== 'running' && job.status !== 'queued') notifiedJobs.add(job.id);
        jobState.set(job.id, job);
      });
      renderActivity();
      refreshJobPill();
    } else if (message.type === 'job') {
      updateJob(message.job);
    }
  };
  eventSource.onerror = () => {
    if (eventSource) { eventSource.close(); eventSource = null; }
    pollJobs();
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(() => {
      stopPolling();
      connectJobStream();
    }, 30000);
  };
}

export function pollJobs() {
  if (pollActive) return;
  pollActive = true;
  const tick = async () => {
    if (!pollActive || pollInFlight) return;
    pollInFlight = true;
    try {
      const data = await api('/api/jobs');
      const jobs = data.jobs || [];
      jobs.forEach((job) => {
        const known = jobState.get(job.id);
        if (job.status !== 'running' && job.status !== 'queued' && !known) notifiedJobs.add(job.id);
        applyJobUpdate(job, { render: false });
      });
      renderActivity();
      refreshJobPill();
      $$('[data-job-detail]').forEach((el) => {
        if (el.dataset.jobDetail) renderJobDetail(el.dataset.jobDetail);
      });
    } catch {
      // Ignore transient network errors during fallback polling.
    } finally {
      pollInFlight = false;
      if (pollActive) {
        pollTimer = setTimeout(tick, 4000);
      }
    }
  };
  tick();
}

export async function loadJobs() {
  try {
    const data = await api('/api/jobs');
    (data.jobs || []).forEach((job) => {
      if (job.status !== 'running' && job.status !== 'queued') notifiedJobs.add(job.id);
      jobState.set(job.id, job);
    });
  } catch {}
  renderActivity();
  refreshJobPill();
}

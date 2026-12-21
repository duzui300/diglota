import { $, $$, toast } from '../lib/dom.js';
import { api, invalidateGlossary } from '../lib/api.js';
import { targetName } from '../lib/language.js';
import { cleanJobTitle, renderJobCardHtml } from '../lib/job-card.js';
import { restoreFocus, saveFocus } from '../lib/focus.js';
import { closeModal } from './overlays.js';

export const jobState = new Map();
const notifiedJobs = new Set();
const jobListeners = new Set();
let eventSource = null;
let pollTimer = null;
let reconnectTimer = null;
let jobsInitialized = false;
let activityPreviousFocus = null;

export function onJobUpdate(fn) {
  if (typeof fn !== 'function') return () => {};
  jobListeners.add(fn);
  return () => jobListeners.delete(fn);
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

export function updateJob(job) {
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
        ? `${job.result.words} words, ${ratio}% ${targetName()}`
        : 'ready';
      toast(`Done. ${cleanJobTitle(job.title).slice(0, 60)}. ${detail}`, 'ok');
    } else if (job.status === 'failed') {
      toast(`Failed. ${cleanJobTitle(job.title).slice(0, 50)}. ${(job.error || 'failed').slice(0, 140)}`, 'err');
    } else {
      toast(`Cancelled: ${cleanJobTitle(job.title).slice(0, 50)}`);
    }
  }

  renderActivity();
  renderJobDetail(job.id);
  refreshJobPill();
  for (const listener of [...jobListeners]) {
    try { listener(job, { justSettled }); } catch {}
  }
}

export function jobCard(job) {
  return renderJobCardHtml(job, { targetLabel: targetName() });
}

export function renderActivity() {
  const list = $('#activity-list');
  if (!list) return;
  const jobs = [...jobState.values()].sort((a, b) => (b.created_at || 0) - (a.created_at || 0));

  if (!jobs.length) {
    list.innerHTML = `<p class="muted small" style="padding:20px 4px">
      No active weaves. Lessons you weave in the background will appear here.</p>`;
    return;
  }
  list.innerHTML = jobs.map(jobCard).join('');
  $$('[data-job-cancel]', list).forEach((button) => button.addEventListener('click', async () => {
    button.disabled = true;
    try { await api(`/api/jobs/${encodeURIComponent(button.dataset.jobCancel)}/cancel`, { method: 'POST' }); }
    catch (err) { toast(err.message, 'err'); }
  }));
  $$('[data-job-dismiss]', list).forEach((button) => button.addEventListener('click', async () => {
    const id = button.dataset.jobDismiss;
    try {
      await api(`/api/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' });
      jobState.delete(id);
      renderActivity();
      refreshJobPill();
    } catch (err) { toast(err.message, 'err'); }
  }));
  $$('[data-job-open]', list).forEach((button) => button.addEventListener('click', () => {
    const slug = button.dataset.jobOpen;
    closeActivity({ restore: false });
    location.hash = `#/read/${encodeURIComponent(slug)}`;
  }));
}

export function renderJobDetail(jobId) {
  const host = $$('[data-job-detail]').find((el) => el.dataset.jobDetail === String(jobId));
  if (!host) return;
  const job = jobState.get(jobId);
  if (!job) return;
  host.innerHTML = jobCard(job);
  const open = $('[data-job-open]', host);
  if (open) open.addEventListener('click', () => {
    closeModal();
    location.hash = `#/read/${encodeURIComponent(open.dataset.jobOpen)}`;
  });
  const cancel = $('[data-job-cancel]', host);
  if (cancel) cancel.addEventListener('click', async () => {
    cancel.disabled = true;
    try { await api(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' }); }
    catch {}
  });
}

export function openActivity() {
  const panel = $('#activity');
  if (!panel) return;
  if (panel.hidden) {
    activityPreviousFocus = saveFocus();
  }
  panel.hidden = false;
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

export function connectJobStream() {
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
      if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      connectJobStream();
    }, 30000);
  };
}

export function pollJobs() {
  if (pollTimer) return;
  const tick = async () => {
    try {
      const data = await api('/api/jobs');
      const jobs = data.jobs || [];
      jobs.forEach((job) => {
        const known = jobState.get(job.id);
        if (job.status !== 'running' && job.status !== 'queued' && !known) notifiedJobs.add(job.id);
        updateJob(job);
      });
      if (!jobs.length) {
        renderActivity();
        refreshJobPill();
      }
    } catch {}
  };
  tick();
  pollTimer = setInterval(tick, 4000);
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

/**
 * Web job store, pub/sub notifications, SSE stream transport, and fallback polling.
 *
 * Kept DOM-free so transport and state transitions can be tested independently
 * from the activity drawer controller in components/jobs.js.
 */

import { announce } from './dom.js';
import { toast } from './toast.js';
import { api } from './api.js';
import { invalidateGlossary } from './glossary-cache.js';
import { logError, logWarn } from './diag.js';
import { getAllSupportedPairs, getAvailableProfiles, getLanguagePair, targetName } from './language.js';
import { cleanJobTitle } from './job-card.js';
import {
  classifyJobTransition,
  isActiveJobStatus,
  isSettledJobStatus,
  targetLabelForJob as resolveTargetLabelForJob,
} from './job-status.js';
import { createPoller } from './poller.js';

export const SNAPSHOT_TIMEOUT_MS = 3000;

export const jobState = new Map();
export const notifiedJobs = new Set();
export const jobListeners = new Set();

export { classifyJobTransition, isActiveJobStatus, isSettledJobStatus };

let eventSource = null;
let reconnectTimer = null;
let snapshotTimer = null;
let degradedMessage = '';

const uiHooks = {
  syncDegradedBanner: () => {},
  renderActivity: () => {},
  renderJobDetail: () => {},
  renderAllJobDetails: () => {},
  refreshJobPill: () => {},
};

export function registerJobUiHooks(hooks = {}) {
  if (typeof hooks.syncDegradedBanner === 'function') uiHooks.syncDegradedBanner = hooks.syncDegradedBanner;
  if (typeof hooks.renderActivity === 'function') uiHooks.renderActivity = hooks.renderActivity;
  if (typeof hooks.renderJobDetail === 'function') uiHooks.renderJobDetail = hooks.renderJobDetail;
  if (typeof hooks.renderAllJobDetails === 'function') uiHooks.renderAllJobDetails = hooks.renderAllJobDetails;
  if (typeof hooks.refreshJobPill === 'function') uiHooks.refreshJobPill = hooks.refreshJobPill;
}

export function onJobUpdate(fn) {
  if (typeof fn !== 'function') return () => {};
  jobListeners.add(fn);
  return () => jobListeners.delete(fn);
}

export function targetLabelForJob(job) {
  return resolveTargetLabelForJob(job, {
    pairs: getAllSupportedPairs(),
    activePair: getLanguagePair(),
    profiles: getAvailableProfiles(),
    fallback: targetName(),
  });
}

export function formatJobSettlementMessage(job, targetLabel = targetLabelForJob(job)) {
  const status = job?.status || '';
  if (status === 'done') {
    const ratio = Math.round((job.result?.target_ratio ?? job.result?.spanish_ratio ?? 0) * 100);
    const detail = job.kind === 'import' && job.result
      ? `${job.result.words} words, ${ratio}% ${targetLabel}`
      : 'ready';
    return {
      message: `Done. ${cleanJobTitle(job.title).slice(0, 60)}. ${detail}`,
      kind: 'ok',
    };
  }
  if (status === 'failed') {
    return {
      message: `Failed. ${cleanJobTitle(job.title).slice(0, 50)}. ${(job.error || 'failed').slice(0, 140)}`,
      kind: 'err',
    };
  }
  return {
    message: `Cancelled: ${cleanJobTitle(job.title).slice(0, 50)}`,
    kind: '',
  };
}

export function collectFinishedJobIds(jobsMap) {
  const ids = [];
  for (const [id, job] of jobsMap) {
    if (!isActiveJobStatus(job?.status)) {
      ids.push(id);
    }
  }
  return ids;
}

export function activeJobCount() {
  return [...jobState.values()].filter((j) => isActiveJobStatus(j.status)).length;
}

export function getJobStreamDegradedMessage() {
  return degradedMessage;
}

export function setJobStreamDegraded(message) {
  degradedMessage = String(message || '').trim();
  uiHooks.syncDegradedBanner();
}

export function clearJobStreamDegraded() {
  if (!degradedMessage) return;
  degradedMessage = '';
  uiHooks.syncDegradedBanner();
}

export function applyJobUpdate(job, { render = true } = {}) {
  const prev = jobState.get(job.id);
  const regressed = Boolean(
    prev
    && (
      (isSettledJobStatus(prev.status) && isActiveJobStatus(job?.status))
      || (prev.status === 'running' && job?.status === 'queued')
    )
  );
  if (regressed) {
    if (render) {
      uiHooks.renderActivity();
      uiHooks.renderJobDetail(prev.id);
      uiHooks.refreshJobPill();
    }
    return;
  }
  jobState.set(job.id, job);
  const transition = classifyJobTransition(prev, job, {
    alreadyNotified: notifiedJobs.has(job.id),
  });
  const { justSettled, justStarted } = transition;

  if (justSettled) {
    notifiedJobs.add(job.id);
    if (job.status === 'done' && job.kind === 'import') {
      invalidateGlossary();
    }
    const { message, kind } = formatJobSettlementMessage(job, targetLabelForJob(job));
    if (kind) toast(message, kind);
    else toast(message);
  } else if (justStarted) {
    const title = cleanJobTitle(job.title).slice(0, 60) || 'Diglota lesson';
    announce(`Weaving started: ${title}`, { politeness: 'polite' });
  }

  if (render) {
    uiHooks.renderActivity();
    uiHooks.renderJobDetail(job.id);
    uiHooks.refreshJobPill();
  }
  for (const listener of [...jobListeners]) {
    try {
      listener(job, { justSettled });
    } catch (err) {
      logError('jobs', 'Job update listener threw an error', err, { jobId: job.id });
    }
  }
}

export function updateJob(job) {
  applyJobUpdate(job, { render: true });
}

async function pollJobsTick() {
  const data = await api('/api/jobs');
  clearJobStreamDegraded();
  const jobs = data.jobs || [];
  jobs.forEach((job) => {
    const known = jobState.get(job.id);
    if (!isActiveJobStatus(job.status) && !known) notifiedJobs.add(job.id);
    applyJobUpdate(job, { render: false });
  });
  uiHooks.renderActivity();
  uiHooks.refreshJobPill();
  uiHooks.renderAllJobDetails();
}

const jobsPoller = createPoller(pollJobsTick, {
  intervalMs: 4000,
  immediate: true,
  onError: (err) => {
    logWarn('jobs', 'Fallback job poll failed', err);
    setJobStreamDegraded('Live job updates unavailable — retrying…');
  },
});

function clearSnapshotTimer() {
  if (snapshotTimer !== null) {
    clearTimeout(snapshotTimer);
    snapshotTimer = null;
  }
}

export function stopPolling() {
  jobsPoller.stop();
  clearTimeout(reconnectTimer);
  reconnectTimer = null;
  clearSnapshotTimer();
}

export function pollJobs() {
  jobsPoller.start();
}

export async function loadJobs() {
  try {
    const data = await api('/api/jobs');
    clearJobStreamDegraded();
    (data.jobs || []).forEach((job) => {
      const existing = jobState.get(job.id);
      if (existing && isSettledJobStatus(existing.status) && isActiveJobStatus(job?.status)) return;
      if (!isActiveJobStatus(job.status)) notifiedJobs.add(job.id);
      jobState.set(job.id, job);
    });
  } catch (err) {
    logWarn('jobs', 'Failed to load initial jobs', err);
    setJobStreamDegraded('Could not load background jobs — retrying…');
  }
  uiHooks.renderActivity();
  uiHooks.refreshJobPill();
}

export function connectJobStream({ snapshotTimeoutMs = SNAPSHOT_TIMEOUT_MS } = {}) {
  stopPolling();
  if (eventSource) {
    eventSource.close();
    eventSource = null;
  }
  if (typeof window === 'undefined' || !window.EventSource) {
    pollJobs();
    return;
  }
  const source = new EventSource('/api/jobs/stream');
  eventSource = source;
  if (snapshotTimeoutMs > 0) {
    snapshotTimer = setTimeout(() => {
      snapshotTimer = null;
      if (eventSource === source) {
        loadJobs();
      }
    }, snapshotTimeoutMs);
  }
  source.onmessage = (event) => {
    let message;
    try {
      message = JSON.parse(event.data);
    } catch (err) {
      logWarn('jobs', 'Malformed job stream payload', err);
      return;
    }
    clearSnapshotTimer();
    clearJobStreamDegraded();
    if (message.type === 'snapshot') {
      (message.jobs || []).forEach((job) => {
        const existing = jobState.get(job.id);
        if (existing && isSettledJobStatus(existing.status) && isActiveJobStatus(job?.status)) return;
        if (!isActiveJobStatus(job.status)) notifiedJobs.add(job.id);
        jobState.set(job.id, job);
      });
      uiHooks.renderActivity();
      uiHooks.refreshJobPill();
    } else if (message.type === 'job') {
      updateJob(message.job);
    }
  };
  source.onerror = (err) => {
    clearSnapshotTimer();
    logWarn('jobs', 'Job stream disconnected; falling back to polling', err?.message ? err : null);
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    setJobStreamDegraded('Live job updates disconnected — retrying in the background.');
    pollJobs();
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      connectJobStream();
    }, 30000);
  };
}

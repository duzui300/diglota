import { $, $$, announce, toast } from '../lib/dom.js';
import { api, invalidateGlossary } from '../lib/api.js';
import { logError, logWarn } from '../lib/diag.js';
import { getAvailablePairs, getLanguagePair, targetName } from '../lib/language.js';
import { cleanJobTitle, renderJobCardHtml } from '../lib/job-card.js';
import {
  isActiveJobStatus,
  isSettledJobStatus,
  targetLabelForJob as resolveTargetLabelForJob,
} from '../lib/job-status.js';
import { createPoller } from '../lib/poller.js';
import {
  focusFirst,
  restoreFocus,
  saveFocus,
  setBackgroundInert,
  trapTab,
} from '../lib/focus.js';
import { closeModal } from './overlays.js';

export const jobState = new Map();
const notifiedJobs = new Set();
const jobListeners = new Set();
const boundJobContainers = new WeakSet();
const containerCardHtmlCache = new WeakMap();
const containerIsDetailHost = new WeakMap();

const JOB_CONTROL_SELECTOR = [
  '[data-job-open]',
  '[data-job-retry]',
  '[data-job-paste]',
  '[data-job-cancel]',
  '[data-job-dismiss]',
  '.job-details summary',
].join(', ');

const EMPTY_ACTIVITY_HTML = `<p class="muted small" data-activity-empty="1" style="padding:20px 4px">
      No active weaves. Lessons you weave in the background will appear here.</p>`;

const SNAPSHOT_TIMEOUT_MS = 3000;

let eventSource = null;
let reconnectTimer = null;
let snapshotTimer = null;
let jobsInitialized = false;
let activityPreviousFocus = null;
let degradedMessage = '';

export { isActiveJobStatus, isSettledJobStatus };

export function onJobUpdate(fn) {
  if (typeof fn !== 'function') return () => {};
  jobListeners.add(fn);
  return () => jobListeners.delete(fn);
}

export function targetLabelForJob(job) {
  return resolveTargetLabelForJob(job, {
    pairs: getAvailablePairs(),
    activePair: getLanguagePair(),
    fallback: targetName(),
  });
}

export function classifyJobTransition(prevJob, nextJob, { alreadyNotified = false } = {}) {
  const status = nextJob?.status || '';
  const settled = isSettledJobStatus(status);
  const justSettled = Boolean(settled && !alreadyNotified);
  const justStarted = Boolean(!justSettled && !prevJob && isActiveJobStatus(status));
  const notificationKind = justSettled ? status : (justStarted ? 'started' : null);
  return { settled, justSettled, justStarted, notificationKind };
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

function activeJobCount() {
  return [...jobState.values()].filter((j) => isActiveJobStatus(j.status)).length;
}

function getActivityInertRoot() {
  return $('#activity-layer') || $('#activity');
}

function syncDegradedBanner() {
  const banner = $('#activity-status');
  if (!banner) return;
  if (degradedMessage) {
    banner.textContent = degradedMessage;
    banner.hidden = false;
  } else {
    banner.textContent = '';
    banner.hidden = true;
  }
}

export function setJobStreamDegraded(message) {
  degradedMessage = String(message || '').trim();
  syncDegradedBanner();
}

export function clearJobStreamDegraded() {
  if (!degradedMessage) return;
  degradedMessage = '';
  syncDegradedBanner();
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
  const prev = jobState.get(job.id);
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
    renderActivity();
    renderJobDetail(job.id);
    refreshJobPill();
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

export function jobCard(job) {
  return renderJobCardHtml(job, { targetLabel: targetLabelForJob(job), showRecovery: true });
}

async function retryJobById(jobId, host = null) {
  const job = jobState.get(jobId);
  const rp = job && job.retry_params && typeof job.retry_params === 'object' ? job.retry_params : null;
  if (!job?.retryable || !rp || (!rp.url && !rp.text && !rp.html)) {
    toast('This job cannot be retried automatically. Switch to Paste instead.', 'err');
    return;
  }
  const response = await api('/api/import', {
    method: 'POST',
    body: {
      url: rp.url || null,
      html: rp.html || null,
      text: rp.text || null,
      source_url: rp.source_url || null,
      title_hint: rp.title_hint || null,
      level: rp.level || null,
      ratio: rp.ratio ?? null,
      weave: rp.weave || null,
      language_pair: rp.language_pair || job.language_pair || null,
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

function focusElement(el) {
  if (!el || typeof el.focus !== 'function' || el.disabled || el.hidden) return false;
  try {
    el.focus({ preventScroll: true });
  } catch {
    el.focus();
  }
  return true;
}

function activityFallbackFocus() {
  const clearBtn = $('#activity-clear');
  if (clearBtn && !clearBtn.hidden && !clearBtn.disabled) return clearBtn;
  const closeBtn = $('#activity-close');
  if (closeBtn && !closeBtn.hidden && !closeBtn.disabled) return closeBtn;
  return $('#activity');
}

function detailFallbackFocus() {
  const closeBtn = $('#modal-close');
  if (closeBtn && !closeBtn.hidden && !closeBtn.disabled) return closeBtn;
  return $('.modal-card') || $('#modal');
}

function captureFocusedJobControl(container) {
  if (typeof document === 'undefined' || !container || typeof container.contains !== 'function') return null;
  const active = document.activeElement;
  if (!active || !container.contains(active)) return null;
  const card = typeof active.closest === 'function' ? active.closest('[data-job-id]') : null;
  if (!card) return null;
  const jobId = card.dataset?.jobId || '';
  if (!jobId) return null;
  const cards = Array.from(container.children || []).filter((el) => el.dataset?.jobId);
  const cardIndex = Math.max(0, cards.indexOf(card));
  let selector = null;
  if (active.dataset?.jobCancel) selector = '[data-job-cancel]';
  else if (active.dataset?.jobDismiss) selector = '[data-job-dismiss]';
  else if (active.dataset?.jobOpen) selector = '[data-job-open]';
  else if (active.dataset?.jobRetry) selector = '[data-job-retry]';
  else if (active.dataset?.jobPaste) selector = '[data-job-paste]';
  else if (String(active.tagName || '').toLowerCase() === 'summary') selector = '.job-details summary';
  return { jobId, selector, cardIndex };
}

function restoreFocusedJobControl(container, focusInfo, fallbackFocus) {
  if (!focusInfo) return;
  const cards = Array.from(container.children || []).filter((el) => el.dataset?.jobId);
  const targetCard = cards.find((el) => el.dataset?.jobId === focusInfo.jobId);
  if (targetCard) {
    if (focusInfo.selector && typeof targetCard.querySelector === 'function') {
      const exact = targetCard.querySelector(focusInfo.selector);
      if (focusElement(exact)) return;
    }
    if (typeof targetCard.querySelector === 'function') {
      const replacement = targetCard.querySelector(JOB_CONTROL_SELECTOR);
      if (focusElement(replacement)) return;
    }
  }
  if (cards.length) {
    const idx = Math.min(focusInfo.cardIndex, cards.length - 1);
    const ordered = [cards[idx], ...cards.filter((_, i) => i !== idx)];
    for (const candidateCard of ordered) {
      if (typeof candidateCard?.querySelector === 'function') {
        const control = candidateCard.querySelector(JOB_CONTROL_SELECTOR);
        if (focusElement(control)) return;
      }
    }
  }
  const fallback = typeof fallbackFocus === 'function' ? fallbackFocus() : fallbackFocus;
  focusElement(fallback);
}

async function handleJobContainerClick(container, event) {
  const target = event?.target;
  if (!target || typeof target.closest !== 'function') return;
  const isDetailHost = Boolean(containerIsDetailHost.get(container));

  const cancelBtn = target.closest('[data-job-cancel]');
  if (cancelBtn && container.contains(cancelBtn)) {
    cancelBtn.disabled = true;
    try {
      await api(`/api/jobs/${encodeURIComponent(cancelBtn.dataset.jobCancel)}/cancel`, { method: 'POST' });
    } catch (err) {
      cancelBtn.disabled = false;
      toast(err.message, 'err');
    }
    return;
  }

  const dismissBtn = target.closest('[data-job-dismiss]');
  if (dismissBtn && container.contains(dismissBtn)) {
    const id = dismissBtn.dataset.jobDismiss;
    const job = jobState.get(id);
    const title = cleanJobTitle(job?.title || '').slice(0, 60) || 'job';
    dismissBtn.disabled = true;
    try {
      await api(`/api/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' });
      jobState.delete(id);
      if (isDetailHost) {
        reconcileJobCards(container, [], { isDetailHost: true, fallbackFocus: detailFallbackFocus });
      }
      renderActivity();
      refreshJobPill();
      announce(`Dismissed: ${title}`, { politeness: 'polite' });
    } catch (err) {
      dismissBtn.disabled = false;
      toast(err.message, 'err');
    }
    return;
  }

  const openBtn = target.closest('[data-job-open]');
  if (openBtn && container.contains(openBtn)) {
    const slug = openBtn.dataset.jobOpen;
    if (isDetailHost) closeModal();
    else closeActivity({ restore: false });
    location.hash = `#/read/${encodeURIComponent(slug)}`;
    return;
  }

  const retryBtn = target.closest('[data-job-retry]');
  if (retryBtn && container.contains(retryBtn)) {
    const id = retryBtn.dataset.jobRetry;
    retryBtn.disabled = true;
    try {
      await retryJobById(id, isDetailHost ? container : null);
    } catch (err) {
      retryBtn.disabled = false;
      toast(err.message, 'err');
    }
    return;
  }

  const pasteBtn = target.closest('[data-job-paste]');
  if (pasteBtn && container.contains(pasteBtn)) {
    triggerSwitchToPaste(pasteBtn.dataset.jobPaste);
  }
}

function ensureJobContainerBound(container, isDetailHost) {
  containerIsDetailHost.set(container, Boolean(isDetailHost));
  if (boundJobContainers.has(container)) return;
  boundJobContainers.add(container);
  container.addEventListener('click', (event) => {
    handleJobContainerClick(container, event).catch((err) => {
      logError('jobs', 'Job card action handler failed', err);
    });
  });
}

function getCardHtmlCache(container) {
  let cache = containerCardHtmlCache.get(container);
  if (!cache) {
    cache = new Map();
    containerCardHtmlCache.set(container, cache);
  }
  return cache;
}

function reconcileJobCards(
  container,
  entries,
  { isDetailHost = false, emptyHtml = '', fallbackFocus = null } = {},
) {
  if (!container) return;
  ensureJobContainerBound(container, isDetailHost);

  const cache = getCardHtmlCache(container);
  const focusInfo = captureFocusedJobControl(container);

  if (!entries.length) {
    cache.clear();
    if (emptyHtml) {
      const hasEmpty = Boolean(
        typeof container.querySelector === 'function'
        && container.querySelector('[data-activity-empty="1"]')
        && (container.children || []).length === 1,
      );
      if (!hasEmpty) {
        container.innerHTML = emptyHtml;
      }
    } else if (typeof container.replaceChildren === 'function') {
      container.replaceChildren();
    } else {
      container.innerHTML = '';
    }
    if (focusInfo && (typeof document === 'undefined' || !container.contains(document.activeElement))) {
      restoreFocusedJobControl(container, focusInfo, fallbackFocus);
    }
    return;
  }

  if (typeof document === 'undefined' || typeof document.createElement !== 'function') {
    container.innerHTML = entries.map((entry) => entry.html).join('');
    return;
  }

  const existingById = new Map();
  for (const child of Array.from(container.children || [])) {
    const id = child.dataset?.jobId;
    if (id) {
      existingById.set(id, child);
    } else {
      child.remove();
    }
  }

  const nextIds = new Set(entries.map((entry) => entry.id));
  for (const [id, node] of existingById.entries()) {
    if (!nextIds.has(id)) {
      node.remove();
      cache.delete(id);
    }
  }

  entries.forEach((entry, index) => {
    const { id, html } = entry;
    let cardNode = existingById.get(id);
    const cachedHtml = cache.get(id);

    if (!cardNode || cachedHtml !== html) {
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
        if (cardNode && cardNode.parentNode === container) {
          container.replaceChild(nextNode, cardNode);
        } else {
          container.appendChild(nextNode);
        }
        cardNode = nextNode;
        cache.set(id, html);
      }
    }

    if (cardNode) {
      const currentAtIndex = container.children[index];
      if (currentAtIndex !== cardNode) {
        container.insertBefore(cardNode, currentAtIndex || null);
      }
    }
  });

  if (focusInfo && (typeof document === 'undefined' || !container.contains(document.activeElement))) {
    restoreFocusedJobControl(container, focusInfo, fallbackFocus);
  }
}

export function renderActivity() {
  const panel = $('#activity');
  if (panel && panel.hidden) return;
  const list = $('#activity-list');
  if (!list) return;
  syncDegradedBanner();
  const jobs = [...jobState.values()].sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
  const entries = jobs.map((job) => ({ id: String(job.id), html: jobCard(job) }));
  reconcileJobCards(list, entries, {
    isDetailHost: false,
    emptyHtml: EMPTY_ACTIVITY_HTML,
    fallbackFocus: activityFallbackFocus,
  });
}

export function renderJobDetail(jobId) {
  const host = $$('[data-job-detail]').find((el) => el.dataset.jobDetail === String(jobId));
  if (!host) return;
  const job = jobState.get(jobId);
  if (!job) return;
  reconcileJobCards(host, [{ id: String(job.id), html: jobCard(job) }], {
    isDetailHost: true,
    fallbackFocus: detailFallbackFocus,
  });
}

function trapActivityTab(event) {
  const panel = $('#activity');
  if (!panel || panel.hidden) return;
  trapTab(event, panel);
}

export function openActivity() {
  const panel = $('#activity');
  if (!panel) return;
  if (panel.hidden) {
    activityPreviousFocus = saveFocus();
  }
  panel.hidden = false;
  const trigger = $('#btn-activity');
  if (trigger && typeof trigger.setAttribute === 'function') {
    trigger.setAttribute('aria-expanded', 'true');
  }
  const scrim = $('#activity-scrim');
  if (scrim) scrim.hidden = false;
  setBackgroundInert(getActivityInertRoot(), true);
  renderActivity();
  focusFirst(panel, { preventScroll: true });
}

export function closeActivity({ restore = true } = {}) {
  const panel = $('#activity');
  const wasOpen = Boolean(panel && !panel.hidden);
  if (panel) panel.hidden = true;
  const trigger = $('#btn-activity');
  if (trigger && typeof trigger.setAttribute === 'function') {
    trigger.setAttribute('aria-expanded', 'false');
  }
  const scrim = $('#activity-scrim');
  if (scrim) scrim.hidden = true;
  setBackgroundInert(getActivityInertRoot(), false);
  const prev = activityPreviousFocus;
  activityPreviousFocus = null;
  if (wasOpen && restore) {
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
  $('#activity-scrim')?.addEventListener('click', () => closeActivity());
  $('#activity')?.addEventListener('keydown', trapActivityTab);

  // Exclude #activity, #activity-scrim, and #btn-activity so scrim click restores focus
  // and clicking #btn-activity does not close then immediately reopen.
  document.addEventListener('mousedown', (event) => {
    const panel = $('#activity');
    if (!panel || panel.hidden) return;
    const target = event.target;
    if (
      target
      && target.closest
      && (target.closest('#activity') || target.closest('#activity-scrim') || target.closest('#btn-activity'))
    ) {
      return;
    }
    closeActivity();
  }, true);

  $('#activity-clear')?.addEventListener('click', async () => {
    try {
      await api('/api/jobs', { method: 'DELETE' });
      const finishedIds = collectFinishedJobIds(jobState);
      for (const id of finishedIds) {
        jobState.delete(id);
      }
      const removed = finishedIds.length;
      renderActivity();
      refreshJobPill();
      if (removed > 0) {
        announce(removed === 1 ? 'Cleared 1 finished job.' : `Cleared ${removed} finished jobs.`, { politeness: 'polite' });
      }
    } catch (err) {
      toast(err.message, 'err');
    }
  });

  const list = $('#activity-list');
  if (list) ensureJobContainerBound(list, false);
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
  renderActivity();
  refreshJobPill();
  $$('[data-job-detail]').forEach((el) => {
    if (el.dataset.jobDetail) renderJobDetail(el.dataset.jobDetail);
  });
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
        if (!isActiveJobStatus(job.status)) notifiedJobs.add(job.id);
        jobState.set(job.id, job);
      });
      renderActivity();
      refreshJobPill();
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

export function pollJobs() {
  jobsPoller.start();
}

export async function loadJobs() {
  try {
    const data = await api('/api/jobs');
    clearJobStreamDegraded();
    (data.jobs || []).forEach((job) => {
      if (!isActiveJobStatus(job.status)) notifiedJobs.add(job.id);
      jobState.set(job.id, job);
    });
  } catch (err) {
    logWarn('jobs', 'Failed to load initial jobs', err);
    setJobStreamDegraded('Could not load background jobs — retrying…');
  }
  renderActivity();
  refreshJobPill();
}

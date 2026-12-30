import { $, $$, announce } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { runFocusPreservingAction } from '../lib/busy-action.js';
import { api } from '../lib/api.js';
import { logError } from '../lib/diag.js';
import { emitSwitchToPaste } from '../lib/events.js';
import { canRetryJob, cleanJobTitle, patchActiveJobCard, renderJobCardHtml } from '../lib/job-card.js';
import {
  captureFocusedJobControl,
  reconcileJobCards as reconcileJobCardNodes,
} from '../lib/job-list-reconciler.js';
import {
  SNAPSHOT_TIMEOUT_MS,
  activeJobCount,
  applyJobDeletions,
  classifyJobTransition,
  clearJobStreamDegraded,
  collectFinishedJobIds,
  connectJobStream,
  formatJobSettlementMessage,
  getJobStreamDegradedMessage,
  isActiveJobStatus,
  isSettledJobStatus,
  jobState,
  loadJobs,
  onJobUpdate,
  pollJobs,
  registerJobUiHooks,
  setJobStreamDegraded,
  stopPolling,
  targetLabelForJob,
  updateJob,
} from '../lib/job-store.js';
import {
  focusFirst,
  restoreFocus,
  saveFocus,
  setBackgroundInert,
  trapTab,
} from '../lib/focus.js';
import { closeModal } from './overlays.js';

export {
  SNAPSHOT_TIMEOUT_MS,
  classifyJobTransition,
  clearJobStreamDegraded,
  collectFinishedJobIds,
  connectJobStream,
  formatJobSettlementMessage,
  isActiveJobStatus,
  isSettledJobStatus,
  jobState,
  loadJobs,
  onJobUpdate,
  pollJobs,
  setJobStreamDegraded,
  stopPolling,
  targetLabelForJob,
  updateJob,
};

const boundJobContainers = new WeakSet();
const containerIsDetailHost = new WeakMap();

const EMPTY_ACTIVITY_HTML = `<li data-activity-empty="1"><p class="muted small" style="padding:20px 4px;margin:0">
      No active weaves. Lessons you weave in the background will appear here.</p></li>`;

let jobsInitialized = false;
let activityPreviousFocus = null;

function getActivityInertRoot() {
  return $('#activity-layer') || $('#activity');
}

function syncDegradedBanner() {
  const banner = $('#activity-status');
  if (!banner) return;
  const degradedMessage = getJobStreamDegradedMessage();
  if (degradedMessage) {
    banner.textContent = degradedMessage;
    banner.hidden = false;
  } else {
    banner.textContent = '';
    banner.hidden = true;
  }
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

export function jobCard(job) {
  return renderJobCardHtml(job, { targetLabel: targetLabelForJob(job), showRecovery: true });
}

async function retryJobById(jobId, host = null) {
  const job = jobState.get(jobId);
  if (!canRetryJob(job)) {
    toast('This job cannot be retried automatically. Switch to Paste instead.', 'err');
    return;
  }
  const rp = job.retry_params;
  const response = await api('/api/import', {
    method: 'POST',
    body: {
      url: rp.url || null,
      html: rp.html || null,
      text: rp.text || null,
      source_url: rp.source_url || null,
      title_hint: rp.title_hint || null,
      ...(rp.byline_hint ? { byline_hint: rp.byline_hint } : {}),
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
  emitSwitchToPaste({
    jobId,
    job: job || null,
    url: job?.retry_params?.url || job?.retry_params?.source_url || '',
    title: job?.retry_params?.title_hint || cleanJobTitle(job?.title || ''),
  });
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

async function handleJobContainerClick(container, event) {
  const target = event?.target;
  if (!target || typeof target.closest !== 'function') return;
  const isDetailHost = Boolean(containerIsDetailHost.get(container));

  const cancelBtn = target.closest('[data-job-cancel]');
  if (cancelBtn && container.contains(cancelBtn)) {
    await runFocusPreservingAction(cancelBtn, async () => {
      try {
        await api(`/api/jobs/${encodeURIComponent(cancelBtn.dataset.jobCancel)}/cancel`, { method: 'POST' });
      } catch (err) {
        toast(err.message, 'err');
      }
    });
    return;
  }

  const dismissBtn = target.closest('[data-job-dismiss]');
  if (dismissBtn && container.contains(dismissBtn)) {
    const id = dismissBtn.dataset.jobDismiss;
    const job = jobState.get(id);
    const title = cleanJobTitle(job?.title || '').slice(0, 60) || 'job';
    const focusInfo = captureFocusedJobControl(container);
    await runFocusPreservingAction(dismissBtn, async () => {
      try {
        await api(`/api/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' });
        applyJobDeletions([id], { render: false });
        if (isDetailHost) {
          reconcileJobCards(container, [], { isDetailHost: true, fallbackFocus: detailFallbackFocus, focusInfo });
        }
        renderActivity({ focusInfo: isDetailHost ? null : focusInfo });
        refreshJobPill();
        announce(`Dismissed: ${title}`, { politeness: 'polite' });
      } catch (err) {
        toast(err.message, 'err');
      }
    });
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
    await runFocusPreservingAction(retryBtn, async () => {
      try {
        await retryJobById(id, isDetailHost ? container : null);
      } catch (err) {
        toast(err.message, 'err');
      }
    });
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

function patchActiveWebJobCard(cardNode, job) {
  return Boolean(job && isActiveJobStatus(job.status) && patchActiveJobCard(cardNode, job));
}

function reconcileJobCards(
  container,
  entries,
  { isDetailHost = false, emptyHtml = '', fallbackFocus = null, focusInfo = null } = {},
) {
  if (!container) return;
  ensureJobContainerBound(container, isDetailHost);
  reconcileJobCardNodes(container, entries, {
    emptyHtml,
    emptySelector: '[data-activity-empty="1"]',
    fallbackFocus,
    focusInfo,
    patchActiveCard: patchActiveWebJobCard,
  });
}

export function renderActivity({ focusInfo = null } = {}) {
  const panel = $('#activity');
  if (panel && panel.hidden) return;
  const list = $('#activity-list');
  if (!list) return;
  syncDegradedBanner();
  const jobs = [...jobState.values()].sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
  const entries = jobs.map((job) => ({ id: String(job.id), job, html: jobCard(job) }));
  reconcileJobCards(list, entries, {
    isDetailHost: false,
    emptyHtml: EMPTY_ACTIVITY_HTML,
    fallbackFocus: activityFallbackFocus,
    focusInfo,
  });
}

export function renderJobDetail(jobId) {
  const host = $$('[data-job-detail]').find((el) => el.dataset.jobDetail === String(jobId));
  if (!host) return;
  const job = jobState.get(jobId);
  if (!job) {
    reconcileJobCards(host, [], {
      isDetailHost: true,
      fallbackFocus: detailFallbackFocus,
    });
    return;
  }
  reconcileJobCards(host, [{ id: String(job.id), job, html: jobCard(job) }], {
    isDetailHost: true,
    fallbackFocus: detailFallbackFocus,
  });
}

function renderAllJobDetails() {
  $$('[data-job-detail]').forEach((el) => {
    if (el.dataset.jobDetail) renderJobDetail(el.dataset.jobDetail);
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
      applyJobDeletions(finishedIds, { render: false });
      const removed = finishedIds.length;
      renderActivity();
      refreshJobPill();
      renderAllJobDetails();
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

registerJobUiHooks({
  syncDegradedBanner,
  renderActivity,
  renderJobDetail,
  renderAllJobDetails,
  refreshJobPill,
});

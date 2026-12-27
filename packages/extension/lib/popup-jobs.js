/**
 * Popup jobs list rendering, incremental reconciliation, status-transition
 * announcements, click actions (open/cancel/dismiss), and background poller.
 */

import { $, $$, announce } from '../vendor/dom.js';
import { runFocusPreservingAction } from '../vendor/busy-action.js';
import { logError, logWarn } from '../vendor/diag.js';
import { canRetryJob, cleanJobTitle, patchActiveJobCard, renderJobCardHtml } from '../vendor/job-card.js';
import {
  captureFocusedJobControl,
  clearJobCardCache,
  reconcileJobCards,
} from '../vendor/job-list-reconciler.js';
import {
  collectJobStatusTransitions,
  isActiveJobStatus,
  targetLabelForJob as resolveTargetLabelForJob,
} from '../vendor/job-status.js';
import { createPoller } from '../vendor/poller.js';
import { ACTIONS, targetLabelFromStatus } from './contracts.js';
import { submitImportAndTrack } from './import-pipeline.js';

export function createPopupJobsController({
  state,
  doc,
  sendBg,
  moveFocusIfLost,
  onSwitchToPaste = null,
  submitImportAndTrackImpl = submitImportAndTrack,
  createPollerImpl = createPoller,
}) {
  const query = (sel, root = doc) => (root ? $(sel, root) : null);
  const queryAll = (sel, root = doc) => (root ? $$(sel, root) : []);

  let jobsListBound = false;
  let lastJobsListHtml = '';

  function targetLabelForJob(job) {
    return resolveTargetLabelForJob(job, {
      pairs: state.status?.languages,
      activePair: state.status?.language,
      profiles: state.status?.profiles,
      fallback: targetLabelFromStatus(state.status),
    });
  }

  const popupPoller = createPollerImpl(
    async () => {
      const res = await sendBg({ action: ACTIONS.POLL_NOW });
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

  async function triggerCancelJob(btn) {
    const list = query('#jobs-list');
    const focusInfo = captureFocusedJobControl(list, { doc });
    const card = typeof btn.closest === 'function' ? btn.closest('[data-job-id]') : null;
    const jobId = btn.dataset.jobCancel;
    const job = state.jobs.find((item) => item.id === (card?.dataset.jobId || jobId));
    const errEl = query('#jobs-error') || query('#submit-error');
    await runFocusPreservingAction(btn, async () => {
      if (errEl) errEl.hidden = true;
      try {
        const res = await sendBg({
          action: ACTIONS.CANCEL_JOB,
          jobId,
          baseUrl: job?.baseUrl || state.baseUrl,
        });
        if (!res || !res.ok) {
          throw new Error(res?.error || 'Could not cancel job.');
        }
        if (Array.isArray(res.jobs)) {
          state.jobs = res.jobs;
          renderJobs({ focusInfo });
        }
      } catch (err) {
        if (errEl) {
          errEl.textContent = err?.message || 'Could not cancel job.';
          errEl.hidden = false;
        }
      }
    });
  }

  async function triggerDismissJob(btn) {
    const list = query('#jobs-list');
    const focusInfo = captureFocusedJobControl(list, { doc });
    await runFocusPreservingAction(btn, async () => {
      const res = await sendBg({ action: ACTIONS.DISMISS_JOB, jobId: btn.dataset.jobDismiss });
      if (res && Array.isArray(res.jobs)) {
        state.jobs = res.jobs;
        renderJobs({ focusInfo });
      }
    });
  }

  async function triggerRetryJob(btn) {
    const list = query('#jobs-list');
    const focusInfo = captureFocusedJobControl(list, { doc });
    const card = typeof btn.closest === 'function' ? btn.closest('[data-job-id]') : null;
    const jobId = btn.dataset?.jobRetry || card?.dataset?.jobId;
    const job = state.jobs.find((item) => item.id === (card?.dataset?.jobId || jobId));
    const errEl = query('#jobs-error') || query('#submit-error');
    await runFocusPreservingAction(btn, async () => {
      if (errEl) errEl.hidden = true;
      try {
        if (!state.api) {
          throw new Error('Diglota is offline. Reconnect before retrying.');
        }
        if (!canRetryJob(job)) {
          throw new Error('This job cannot be retried automatically. Switch to Paste instead.');
        }
        const rp = job.retry_params;
        const retryPair = rp.language_pair || job.language_pair || null;
        const body = {
          url: rp.url || null,
          html: rp.html || null,
          text: rp.text || null,
          source_url: rp.source_url || null,
          title_hint: rp.title_hint || null,
          level: rp.level || null,
          ratio: rp.ratio ?? null,
          weave: rp.weave || null,
          language_pair: retryPair,
        };
        await submitImportAndTrackImpl({
          apiClient: state.api,
          body,
          titleFallback: cleanJobTitle(job.title || '') || 'Current page',
          activePair: retryPair || state.status?.active_pair || state.status?.language_pair || null,
          baseUrl: job?.baseUrl || state.baseUrl,
          targetLabel: targetLabelForJob(retryPair ? { ...job, language_pair: retryPair } : job),
          logScope: 'popup',
          trackJob: async (trackedJob, opts) => {
            const trackRes = await sendBg({
              action: ACTIONS.TRACK_JOB,
              job: trackedJob,
              baseUrl: opts.baseUrl,
              targetLabel: opts.targetLabel,
            });
            return trackRes && Array.isArray(trackRes.jobs) ? trackRes.jobs : null;
          },
          onJobsUpdate: (jobs) => {
            state.jobs = jobs;
            renderJobs({ focusInfo });
          },
        });
      } catch (err) {
        if (errEl) {
          errEl.textContent = err?.message || 'Could not retry job.';
          errEl.hidden = false;
        }
      }
    });
  }

  async function triggerSwitchToPaste(btn) {
    const card = typeof btn.closest === 'function' ? btn.closest('[data-job-id]') : null;
    const jobId = btn.dataset?.jobPaste || card?.dataset?.jobId;
    const job = state.jobs.find((item) => item.id === (card?.dataset?.jobId || jobId)) || null;
    const rp = job?.retry_params && typeof job.retry_params === 'object' ? job.retry_params : null;
    const errEl = query('#jobs-error');
    if (errEl) errEl.hidden = true;
    if (typeof onSwitchToPaste === 'function') {
      await onSwitchToPaste({
        jobId,
        job,
        title: rp?.title_hint || cleanJobTitle(job?.title || ''),
        text: rp?.text || '',
        url: rp?.url || rp?.source_url || '',
      });
    }
  }

  async function handleJobsListClick(event) {
    const target = event?.target;
    if (!target || typeof target.closest !== 'function') return;

    const openBtn = target.closest('[data-job-open]');
    if (openBtn) {
      const card = openBtn.closest('[data-job-id]');
      const job = state.jobs.find((item) => item.id === card?.dataset.jobId);
      sendBg({
        action: ACTIONS.OPEN_LESSON,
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
      return;
    }

    const retryBtn = target.closest('[data-job-retry]');
    if (retryBtn) {
      await triggerRetryJob(retryBtn);
      return;
    }

    const pasteBtn = target.closest('[data-job-paste]');
    if (pasteBtn) {
      await triggerSwitchToPaste(pasteBtn);
    }
  }

  function announceJobStatusTransitions(jobs) {
    const { nextStatuses, transitions } = collectJobStatusTransitions(
      state.lastJobStatuses,
      jobs,
      { initialized: state.jobStatusesInitialized },
    );
    state.lastJobStatuses = nextStatuses;
    state.jobStatusesInitialized = true;

    for (const { job, kind } of transitions) {
      const title = String(job.title || '').trim() || 'Diglota lesson';
      if (kind === 'done') {
        announce(`Weaving complete: ${title}`, { politeness: 'polite' });
      } else if (kind === 'failed') {
        const detail = String(job.error || '').trim();
        announce(
          detail ? `Weaving failed: ${title} — ${detail}` : `Weaving failed: ${title}`,
          { politeness: 'assertive' },
        );
      } else if (kind === 'cancelled') {
        announce(`Weaving cancelled: ${title}`, { politeness: 'polite' });
      } else if (kind === 'started') {
        announce(`Weaving started: ${title}`, { politeness: 'polite' });
      }
    }
  }

  function renderJobs({ focusInfo = null } = {}) {
    announceJobStatusTransitions(state.jobs);
    const section = query('#jobs-section');
    const list = query('#jobs-list');
    if (!section || !list) return;

    if (!state.jobs.length) {
      moveFocusIfLost(section, [
        () => query('#btn-submit'),
        () => query('#clip-title'),
        () => query('[data-mode].active', query('#mode-chips')),
        () => query('[data-mode]', query('#mode-chips')),
      ], { force: Boolean(focusInfo) });
      section.hidden = true;
      clearJobCardCache(list);
      lastJobsListHtml = '';
      if (doc && typeof doc.createElement === 'function' && typeof list.replaceChildren === 'function') {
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
        showRecovery: true,
      }),
    }));

    if (doc && typeof doc.createElement === 'function') {
      if (!jobsListBound) {
        list.addEventListener('click', (event) => {
          handleJobsListClick(event).catch((err) => {
            logError('popup', 'Job card action failed', err);
          });
        });
        jobsListBound = true;
      }
      reconcileJobCards(list, renderedEntries, {
        doc,
        focusInfo,
        patchActiveCard: (cardNode, job) => Boolean(
          job && isActiveJobStatus(job.status) && patchActiveJobCard(cardNode, job),
        ),
      });
    } else {
      const joined = renderedEntries.map((entry) => entry.html).join('');
      if (joined !== lastJobsListHtml) {
        lastJobsListHtml = joined;
        list.innerHTML = joined;
        queryAll('[data-job-open]', list).forEach((btn) => btn.addEventListener('click', () => {
          const card = typeof btn.closest === 'function' ? btn.closest('[data-job-id]') : null;
          const job = state.jobs.find((item) => item.id === card?.dataset.jobId);
          sendBg({
            action: ACTIONS.OPEN_LESSON,
            slug: btn.dataset.jobOpen,
            baseUrl: job?.baseUrl || state.baseUrl,
          });
        }));
        queryAll('[data-job-cancel]', list).forEach((btn) => btn.addEventListener('click', () => triggerCancelJob(btn)));
        queryAll('[data-job-dismiss]', list).forEach((btn) => btn.addEventListener('click', () => triggerDismissJob(btn)));
        queryAll('[data-job-retry]', list).forEach((btn) => btn.addEventListener('click', () => triggerRetryJob(btn)));
        queryAll('[data-job-paste]', list).forEach((btn) => btn.addEventListener('click', () => triggerSwitchToPaste(btn)));
      }
    }

    const hasActive = state.jobs.some((job) => isActiveJobStatus(job.status));
    if (hasActive) {
      startPopupPolling();
    } else {
      stopPopupPolling();
    }
  }

  return {
    renderJobs,
    startPopupPolling,
    stopPopupPolling,
    triggerCancelJob,
    triggerDismissJob,
    triggerRetryJob,
    triggerSwitchToPaste,
  };
}

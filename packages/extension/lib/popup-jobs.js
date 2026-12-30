/**
 * Popup jobs list rendering, incremental reconciliation, status-transition
 * announcements, click actions (open/cancel/dismiss), and background poller.
 */

import { $, $$ } from '../vendor/dom.js';
import { runFocusPreservingAction } from '../vendor/busy-action.js';
import { logError, logWarn } from '../vendor/diag.js';
import {
  canRetryJob,
  cleanJobTitle,
  extractPasteRecoveryContext,
  patchActiveJobCard,
  renderJobCardHtml,
} from '../vendor/job-card.js';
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
import { ensurePopupStore, POPUP_EVENTS } from './popup-store.js';
import { ensurePopupFeedback } from './popup-feedback.js';

export function createPopupJobsController({
  store: rawStore = null,
  feedback: rawFeedback = null,
  state = null,
  doc,
  sendBg,
  moveFocusIfLost,
  onSwitchToPaste = null,
  submitImportAndTrackImpl = submitImportAndTrack,
  createPollerImpl = createPoller,
}) {
  const store = ensurePopupStore(rawStore, state);
  const feedback = ensurePopupFeedback(rawFeedback, { doc, store });
  const query = (sel, root = doc) => (root ? $(sel, root) : null);
  const queryAll = (sel, root = doc) => (root ? $$(sel, root) : []);

  let jobsListBound = false;
  let lastJobsListHtml = '';
  let lastJobsRevision = null;

  function recordJobsRevision(res) {
    if (res && (typeof res.revision === 'string' || typeof res.revision === 'number')) {
      lastJobsRevision = res.revision;
    }
  }

  function refreshLocalActiveElapsed() {
    const jobs = store.getJobs();
    if (!jobs.length || !jobs.some((job) => isActiveJobStatus(job.status))) {
      stopPopupPolling();
      return;
    }
    const list = query('#jobs-list');
    const cards = list && list.children ? Array.from(list.children) : [];
    const nowSec = Date.now() / 1000;
    for (const job of jobs) {
      if (!isActiveJobStatus(job.status)) continue;
      job.elapsed = Number.isFinite(job.created_at)
        ? Math.max(0, Math.round((nowSec - job.created_at) * 10) / 10)
        : (Number.isFinite(job.elapsed) ? Math.round((job.elapsed + 1.5) * 10) / 10 : 0);
      const card = cards.find((el) => el?.dataset?.jobId === String(job.id || ''));
      if (card) {
        patchActiveJobCard(card, job);
      }
    }
  }

  function targetLabelForJob(job) {
    const status = store.getStatus();
    return resolveTargetLabelForJob(job, {
      pairs: status?.languages,
      activePair: status?.language,
      profiles: status?.profiles,
      fallback: targetLabelFromStatus(status),
    });
  }

  const popupPoller = createPollerImpl(
    async () => {
      const payload = lastJobsRevision === null
        ? { action: ACTIONS.POLL_NOW }
        : { action: ACTIONS.POLL_NOW, revision: lastJobsRevision };
      const res = await sendBg(payload);
      if (!popupPoller.isActive() || !res) return;
      recordJobsRevision(res);
      if (Array.isArray(res.jobs)) {
        store.setJobs(res.jobs);
        renderJobs();
      } else if (res.ok && res.changed === false) {
        refreshLocalActiveElapsed();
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
    const job = store.findJob(card?.dataset.jobId || jobId);
    await runFocusPreservingAction(btn, async () => {
      feedback.clearJobsError();
      try {
        const res = await sendBg({
          action: ACTIONS.CANCEL_JOB,
          jobId,
          baseUrl: job?.baseUrl || store.getBaseUrl(),
        });
        if (!res || !res.ok) {
          throw new Error(res?.error || 'Could not cancel job.');
        }
        recordJobsRevision(res);
        if (Array.isArray(res.jobs)) {
          store.setJobs(res.jobs);
          renderJobs({ focusInfo });
        }
      } catch (err) {
        feedback.showJobsError(err?.message || 'Could not cancel job.');
      }
    });
  }

  async function triggerDismissJob(btn) {
    const list = query('#jobs-list');
    const focusInfo = captureFocusedJobControl(list, { doc });
    await runFocusPreservingAction(btn, async () => {
      const res = await sendBg({ action: ACTIONS.DISMISS_JOB, jobId: btn.dataset.jobDismiss });
      recordJobsRevision(res);
      if (res && Array.isArray(res.jobs)) {
        store.setJobs(res.jobs);
        renderJobs({ focusInfo });
      }
    });
  }

  async function triggerRetryJob(btn) {
    const list = query('#jobs-list');
    const focusInfo = captureFocusedJobControl(list, { doc });
    const card = typeof btn.closest === 'function' ? btn.closest('[data-job-id]') : null;
    const jobId = btn.dataset?.jobRetry || card?.dataset?.jobId;
    const job = store.findJob(card?.dataset?.jobId || jobId);
    await runFocusPreservingAction(btn, async () => {
      feedback.clearJobsError();
      try {
        const api = store.getApi();
        if (!api) {
          throw new Error('Diglota is offline. Reconnect before retrying.');
        }
        if (!canRetryJob(job)) {
          throw new Error('This job cannot be retried automatically. Switch to Paste instead.');
        }
        const rp = job.retry_params;
        const retryPair = rp.language_pair || job.language_pair || null;
        const status = store.getStatus();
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
          apiClient: api,
          body,
          titleFallback: cleanJobTitle(job.title || '') || 'Current page',
          activePair: retryPair || status?.active_pair || status?.language_pair || null,
          baseUrl: job?.baseUrl || store.getBaseUrl(),
          targetLabel: targetLabelForJob(retryPair ? { ...job, language_pair: retryPair } : job),
          logScope: 'popup',
          trackJob: async (trackedJob, opts) => {
            const trackRes = await sendBg({
              action: ACTIONS.TRACK_JOB,
              job: trackedJob,
              baseUrl: opts.baseUrl,
              targetLabel: opts.targetLabel,
            });
            recordJobsRevision(trackRes);
            return trackRes && Array.isArray(trackRes.jobs) ? trackRes.jobs : null;
          },
          onJobsUpdate: (jobs) => {
            store.setJobs(jobs);
            renderJobs({ focusInfo });
          },
        });
      } catch (err) {
        feedback.showJobsError(err?.message || 'Could not retry job.');
      }
    });
  }

  async function triggerSwitchToPaste(btn) {
    const card = typeof btn.closest === 'function' ? btn.closest('[data-job-id]') : null;
    const jobId = btn.dataset?.jobPaste || card?.dataset?.jobId;
    const job = store.findJob(card?.dataset?.jobId || jobId);
    feedback.clearJobsError({ includeFallback: false });
    const recovery = extractPasteRecoveryContext(job, { jobId });
    const payload = {
      ...recovery,
      job,
      url: recovery.sourceUrl,
    };
    store.emit(POPUP_EVENTS.SWITCH_TO_PASTE, payload);
    if (typeof onSwitchToPaste === 'function') {
      await onSwitchToPaste(payload);
    }
  }

  async function handleJobsListClick(event) {
    const target = event?.target;
    if (!target || typeof target.closest !== 'function') return;

    const openBtn = target.closest('[data-job-open]');
    if (openBtn) {
      const card = openBtn.closest('[data-job-id]');
      const job = store.findJob(card?.dataset.jobId);
      sendBg({
        action: ACTIONS.OPEN_LESSON,
        slug: openBtn.dataset.jobOpen,
        baseUrl: job?.baseUrl || store.getBaseUrl(),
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
      store.getLastJobStatuses(),
      jobs,
      { initialized: store.isJobStatusesInitialized() },
    );
    store.setJobStatusTracking(nextStatuses, true);

    for (const { job, kind } of transitions) {
      const title = String(job.title || '').trim() || 'Diglota lesson';
      if (kind === 'done') {
        feedback.announceNow(`Weaving complete: ${title}`, { politeness: 'polite' });
      } else if (kind === 'failed') {
        const detail = String(job.error || '').trim();
        feedback.announceNow(
          detail ? `Weaving failed: ${title} — ${detail}` : `Weaving failed: ${title}`,
          { politeness: 'assertive' },
        );
      } else if (kind === 'cancelled') {
        feedback.announceNow(`Weaving cancelled: ${title}`, { politeness: 'polite' });
      } else if (kind === 'started') {
        feedback.announceNow(`Weaving started: ${title}`, { politeness: 'polite' });
      }
    }
  }

  function renderJobs({ focusInfo = null } = {}) {
    const jobs = store.getJobs();
    announceJobStatusTransitions(jobs);
    const section = query('#jobs-section');
    const list = query('#jobs-list');
    if (!section || !list) return;

    if (!jobs.length) {
      if (!section.hidden || focusInfo) {
        moveFocusIfLost(section, [
          () => query('#btn-submit'),
          () => query('#clip-title'),
          () => query('[data-mode].active', query('#mode-chips')),
          () => query('[data-mode]', query('#mode-chips')),
          () => query('#btn-retry'),
          () => query('#btn-offline-options'),
          () => query('#btn-options'),
        ]);
      }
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

    const renderedEntries = jobs.map((job) => ({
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
          const job = store.findJob(card?.dataset.jobId);
          sendBg({
            action: ACTIONS.OPEN_LESSON,
            slug: btn.dataset.jobOpen,
            baseUrl: job?.baseUrl || store.getBaseUrl(),
          });
        }));
        queryAll('[data-job-cancel]', list).forEach((btn) => btn.addEventListener('click', () => triggerCancelJob(btn)));
        queryAll('[data-job-dismiss]', list).forEach((btn) => btn.addEventListener('click', () => triggerDismissJob(btn)));
        queryAll('[data-job-retry]', list).forEach((btn) => btn.addEventListener('click', () => triggerRetryJob(btn)));
        queryAll('[data-job-paste]', list).forEach((btn) => btn.addEventListener('click', () => triggerSwitchToPaste(btn)));
      }
    }

    const hasActive = jobs.some((job) => isActiveJobStatus(job.status));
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

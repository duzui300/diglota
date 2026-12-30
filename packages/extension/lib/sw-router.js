/**
 * Runtime message action router for the extension service worker.
 */

import { logError } from '../vendor/diag.js';
import { normalizeServerUrl } from './server.js';
import { ACTIONS, DEFAULT_CHOICE, STORAGE_KEYS } from './contracts.js';

export function createMessageRouter({
  jobsManager,
  normalizeServerUrlImpl = normalizeServerUrl,
  logErrorImpl = logError,
}) {
  async function handleAction(message) {
    const action = message && message.action;
    if (action === ACTIONS.DISCOVER) {
      return jobsManager.discoverCurrentServer();
    }
    if (action === ACTIONS.GET_STATE) {
      const data = await jobsManager.readStorage([
        STORAGE_KEYS.jobs,
        STORAGE_KEYS.choice,
        STORAGE_KEYS.serverUrl,
        STORAGE_KEYS.lastBaseUrl,
      ]);
      const revision = jobsManager.getJobsRevision?.();
      return {
        ok: true,
        jobs: Array.isArray(data[STORAGE_KEYS.jobs]) ? data[STORAGE_KEYS.jobs] : [],
        ...(revision !== undefined ? { revision } : {}),
        choice: {
          ...DEFAULT_CHOICE,
          ...(data[STORAGE_KEYS.choice] || {}),
        },
        savedUrl: data[STORAGE_KEYS.serverUrl] || '',
        lastBaseUrl: data[STORAGE_KEYS.lastBaseUrl] || '',
      };
    }
    if (action === ACTIONS.TRACK_JOB) {
      const jobs = await jobsManager.trackJob(message.job, {
        baseUrl: message.baseUrl,
        targetLabel: message.targetLabel,
      });
      const revision = jobsManager.getJobsRevision?.();
      return { ok: true, jobs, ...(revision !== undefined ? { revision } : {}) };
    }
    if (action === ACTIONS.POLL_NOW) {
      if (typeof jobsManager.pollJobsDetailed === 'function') {
        const { jobs, changed, revision } = await jobsManager.pollJobsDetailed();
        const clientRevision = message?.revision;
        const revisionMismatch = clientRevision !== undefined
          && clientRevision !== null
          && clientRevision !== revision;
        if (!changed && !revisionMismatch) {
          return { ok: true, changed: false, revision };
        }
        return { ok: true, changed: true, revision, jobs };
      }
      const jobs = await jobsManager.pollJobsNow();
      return { ok: true, jobs };
    }
    if (action === ACTIONS.CANCEL_JOB) {
      const refreshed = await jobsManager.cancelJob(message.jobId, message.baseUrl);
      const revision = jobsManager.getJobsRevision?.();
      return { ok: true, jobs: refreshed, ...(revision !== undefined ? { revision } : {}) };
    }
    if (action === ACTIONS.DISMISS_JOB) {
      const saved = await jobsManager.dismissJob(message.jobId);
      const revision = jobsManager.getJobsRevision?.();
      return { ok: true, jobs: saved, ...(revision !== undefined ? { revision } : {}) };
    }
    if (action === ACTIONS.OPEN_LESSON) {
      const data = await jobsManager.readStorage([STORAGE_KEYS.lastBaseUrl]);
      const baseUrl = normalizeServerUrlImpl(message.baseUrl)
        || normalizeServerUrlImpl(data[STORAGE_KEYS.lastBaseUrl]);
      if (!baseUrl) return { ok: false, error: 'No Diglota server URL known.' };
      await jobsManager.openTab(`${baseUrl}/#/read/${encodeURIComponent(message.slug)}`);
      return { ok: true };
    }
    if (action === ACTIONS.OPEN_APP) {
      const data = await jobsManager.readStorage([STORAGE_KEYS.lastBaseUrl]);
      const baseUrl = normalizeServerUrlImpl(message.baseUrl)
        || normalizeServerUrlImpl(data[STORAGE_KEYS.lastBaseUrl]);
      if (!baseUrl) return { ok: false, error: 'No Diglota server URL known.' };
      const hash = message.hash || '#/library';
      await jobsManager.openTab(`${baseUrl}/${hash}`);
      return { ok: true };
    }
    if (action === ACTIONS.CLEAR_BADGE) {
      await jobsManager.clearBadge();
      return { ok: true };
    }
    if (action === ACTIONS.SAVE_CHOICE) {
      await jobsManager.writeStorage({ [STORAGE_KEYS.choice]: message.choice || {} });
      return { ok: true };
    }
    return { ok: false, error: `Unknown action: ${action}` };
  }

  function onMessage(message, _sender, sendResponse) {
    handleAction(message)
      .then((result) => sendResponse(result))
      .catch((err) => {
        logErrorImpl('sw', 'Runtime message handler failed', err, { action: message && message.action });
        sendResponse({ ok: false, error: String(err?.message || err) });
      });
    return true;
  }

  return { handleAction, onMessage };
}

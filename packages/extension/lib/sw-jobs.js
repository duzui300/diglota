/**
 * Service-worker job persistence, alarm scheduling, badge updates, polling,
 * and server discovery manager.
 */

import { createApiClient } from '../vendor/api.js';
import { logWarn } from '../vendor/diag.js';
import { cleanJobTitle } from '../vendor/job-card.js';
import {
  buildSettledJobNotification,
  isActiveJobStatus,
  isSettledJobStatus,
  mergePolledJob,
} from '../vendor/job-status.js';
import { discoverServer, normalizeServerUrl } from './server.js';
import { DEFAULT_CHOICE, STORAGE_KEYS } from './contracts.js';

export const POLL_ALARM = 'diglota-poll-jobs';
const MAX_STORED_JOBS = 12;
const MAX_NOTIFIED_IDS = 60;
const TEAL_BADGE = '#1f4a3e';
const ERROR_BADGE = '#9b3b2e';

function sanitizeStoredJob(job) {
  if (!job || typeof job !== 'object') return job;
  if (job.status !== 'failed' && job.retry_params != null) {
    return { ...job, retry_params: null };
  }
  return job;
}

function resultsEqual(a, b) {
  if (a === b) return true;
  if (!a || !b) return false;
  try {
    return JSON.stringify(a) === JSON.stringify(b);
  } catch {
    return false;
  }
}

function hasMeaningfulJobChange(prev, next) {
  if (!prev || !next) return prev !== next;
  return (
    (prev.status || '') !== (next.status || '')
    || (prev.step || '') !== (next.step || '')
    || (prev.done ?? 0) !== (next.done ?? 0)
    || (prev.total ?? 0) !== (next.total ?? 0)
    || (prev.detail || '') !== (next.detail || '')
    || (prev.fraction ?? 0) !== (next.fraction ?? 0)
    || (prev.error ?? null) !== (next.error ?? null)
    || (prev.error_code ?? null) !== (next.error_code ?? null)
    || (prev.finished_at ?? null) !== (next.finished_at ?? null)
    || (prev.title || '') !== (next.title || '')
    || Boolean(prev.retry_params) !== Boolean(next.retry_params)
    || !resultsEqual(prev.result ?? null, next.result ?? null)
  );
}

export function createSwJobsManager({
  chromeApi,
  createApiClientImpl = createApiClient,
  discoverServerImpl = discoverServer,
  normalizeServerUrlImpl = normalizeServerUrl,
  logWarnImpl = logWarn,
}) {
  let storageQueue = Promise.resolve();
  let inFlightPoll = null;
  let jobsRevision = 0;
  const revisionEpoch = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

  function getJobsRevision() {
    return `${revisionEpoch}:${jobsRevision}`;
  }

  function enqueueStorageOp(fn) {
    const run = storageQueue.then(fn, fn);
    storageQueue = run.catch(() => {});
    return run;
  }

  async function readStorage(keys) {
    return chromeApi.storage.local.get(keys);
  }

  async function writeStorage(values) {
    return chromeApi.storage.local.set(values);
  }

  async function getSavedChoice() {
    const data = await readStorage([STORAGE_KEYS.choice]);
    return {
      ...DEFAULT_CHOICE,
      ...(data[STORAGE_KEYS.choice] || {}),
    };
  }

  async function getStoredJobs() {
    const data = await readStorage([STORAGE_KEYS.jobs]);
    return Array.isArray(data[STORAGE_KEYS.jobs]) ? data[STORAGE_KEYS.jobs] : [];
  }

  async function saveStoredJobs(jobs) {
    const sorted = jobs
      .map(sanitizeStoredJob)
      .sort((a, b) => (b.created_at || 0) - (a.created_at || 0))
      .slice(0, MAX_STORED_JOBS);
    await writeStorage({ [STORAGE_KEYS.jobs]: sorted });
    jobsRevision += 1;
    return sorted;
  }

  async function syncAlarm(jobs) {
    const hasActive = jobs.some((job) => isActiveJobStatus(job.status));
    if (hasActive) {
      await chromeApi.alarms.create(POLL_ALARM, { periodInMinutes: 0.5 });
    } else {
      await chromeApi.alarms.clear(POLL_ALARM);
    }
  }

  async function updateBadge(jobs, badgeFlagOverride) {
    const activeCount = jobs.filter((job) => isActiveJobStatus(job.status)).length;
    if (activeCount > 0) {
      await chromeApi.action.setBadgeBackgroundColor({ color: TEAL_BADGE });
      await chromeApi.action.setBadgeText({ text: String(activeCount) });
      return;
    }
    let flag = badgeFlagOverride;
    if (flag === undefined) {
      const data = await readStorage([STORAGE_KEYS.badgeFlag]);
      flag = data[STORAGE_KEYS.badgeFlag] || '';
    }
    if (flag === 'failed') {
      await chromeApi.action.setBadgeBackgroundColor({ color: ERROR_BADGE });
      await chromeApi.action.setBadgeText({ text: '!' });
    } else if (flag === 'done') {
      await chromeApi.action.setBadgeBackgroundColor({ color: TEAL_BADGE });
      await chromeApi.action.setBadgeText({ text: '✓' });
    } else {
      await chromeApi.action.setBadgeText({ text: '' });
    }
  }

  async function notify(id, title, message) {
    try {
      await chromeApi.notifications.create(id, {
        type: 'basic',
        iconUrl: chromeApi.runtime.getURL('icons/icon-128.png'),
        title,
        message,
      });
    } catch (err) {
      logWarnImpl('sw', 'Notification failed', err);
    }
  }

  function trackJob(job, { baseUrl, targetLabel } = {}) {
    return enqueueStorageOp(async () => {
      const jobs = await getStoredJobs();
      const existing = jobs.find((item) => item.id === job.id);
      const normalizedBase = normalizeServerUrlImpl(baseUrl)
        || normalizeServerUrlImpl(job.baseUrl)
        || normalizeServerUrlImpl(existing?.baseUrl)
        || '';
      const keepExisting = Boolean(
        existing && isSettledJobStatus(existing.status) && isActiveJobStatus(job.status),
      );
      const entry = sanitizeStoredJob(keepExisting
        ? {
            ...job,
            ...existing,
            baseUrl: normalizedBase,
            targetLabel: targetLabel || existing.targetLabel || job.targetLabel || '',
            created_at: existing.created_at || job.created_at || Date.now() / 1000,
          }
        : {
            ...(existing || {}),
            ...job,
            baseUrl: normalizedBase,
            targetLabel: targetLabel || job.targetLabel || existing?.targetLabel || '',
            created_at: job.created_at || existing?.created_at || Date.now() / 1000,
          });
      const next = [entry, ...jobs.filter((item) => item.id !== entry.id)];
      const saved = await saveStoredJobs(next);
      if (normalizedBase) {
        await writeStorage({ [STORAGE_KEYS.lastBaseUrl]: normalizedBase });
      }
      await syncAlarm(saved);
      await updateBadge(saved);
      return saved;
    });
  }

  async function dismissJob(jobId, messageBaseUrl) {
    const { saved, baseUrl } = await enqueueStorageOp(async () => {
      const data = await readStorage([
        STORAGE_KEYS.jobs,
        STORAGE_KEYS.lastBaseUrl,
        STORAGE_KEYS.serverUrl,
      ]);
      const jobs = Array.isArray(data[STORAGE_KEYS.jobs]) ? data[STORAGE_KEYS.jobs] : [];
      const job = jobs.find((item) => item.id === jobId);
      const resolvedBaseUrl = normalizeServerUrlImpl(job?.baseUrl)
        || normalizeServerUrlImpl(messageBaseUrl)
        || normalizeServerUrlImpl(data[STORAGE_KEYS.lastBaseUrl])
        || normalizeServerUrlImpl(data[STORAGE_KEYS.serverUrl])
        || '';
      const filtered = jobs.filter((item) => item.id !== jobId);
      const nextSaved = await saveStoredJobs(filtered);
      await syncAlarm(nextSaved);
      await updateBadge(nextSaved);
      return { saved: nextSaved, baseUrl: resolvedBaseUrl };
    });

    if (baseUrl && jobId) {
      const client = createApiClientImpl({ baseUrl });
      try {
        await client(`/api/jobs/${encodeURIComponent(jobId)}`, { method: 'DELETE' });
      } catch (err) {
        if (!err || err.status !== 404) {
          logWarnImpl('sw', 'Background job dismiss request failed', err, { jobId });
        }
      }
    }

    return saved;
  }

  function clearBadge() {
    return enqueueStorageOp(async () => {
      const jobs = await getStoredJobs();
      await writeStorage({ [STORAGE_KEYS.badgeFlag]: '' });
      await updateBadge(jobs, '');
      return jobs;
    });
  }

  async function cancelJob(jobId, messageBaseUrl) {
    const baseUrl = await enqueueStorageOp(async () => {
      const data = await readStorage([STORAGE_KEYS.jobs, STORAGE_KEYS.lastBaseUrl]);
      const jobs = Array.isArray(data[STORAGE_KEYS.jobs]) ? data[STORAGE_KEYS.jobs] : [];
      const job = jobs.find((item) => item.id === jobId);
      return normalizeServerUrlImpl(job?.baseUrl)
        || normalizeServerUrlImpl(messageBaseUrl)
        || normalizeServerUrlImpl(data[STORAGE_KEYS.lastBaseUrl]);
    });
    if (!baseUrl) {
      throw new Error('No Diglota server URL known for this job.');
    }
    const client = createApiClientImpl({ baseUrl });
    await client(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' });
    if (inFlightPoll) {
      await inFlightPoll.catch(() => {});
    }
    return pollJobsNow();
  }

  function collectPollTargets() {
    return enqueueStorageOp(async () => {
      const data = await readStorage([
        STORAGE_KEYS.jobs,
        STORAGE_KEYS.lastBaseUrl,
        STORAGE_KEYS.serverUrl,
        STORAGE_KEYS.badgeFlag,
      ]);
      const jobs = Array.isArray(data[STORAGE_KEYS.jobs]) ? data[STORAGE_KEYS.jobs] : [];
      const badgeFlag = data[STORAGE_KEYS.badgeFlag] || '';
      const fallbackBase = normalizeServerUrlImpl(data[STORAGE_KEYS.lastBaseUrl])
        || normalizeServerUrlImpl(data[STORAGE_KEYS.serverUrl])
        || '';
      const activeJobs = jobs.filter((job) => isActiveJobStatus(job.status));
      const targets = activeJobs
        .map((job) => ({
          id: job.id,
          baseUrl: normalizeServerUrlImpl(job.baseUrl) || fallbackBase,
        }))
        .filter((item) => Boolean(item.baseUrl));
      if (!targets.length) {
        await syncAlarm(jobs);
        await updateBadge(jobs, badgeFlag);
        return { earlyJobs: jobs, targets: [] };
      }
      return { earlyJobs: null, targets };
    });
  }

  async function fetchPolledJobs(targets) {
    const fetched = new Map();
    await Promise.all(targets.map(async ({ id, baseUrl }) => {
      const client = createApiClientImpl({ baseUrl });
      try {
        const fresh = await client(`/api/jobs/${encodeURIComponent(id)}`);
        fetched.set(id, { ok: true, fresh, baseUrl });
      } catch (err) {
        if (err && err.status === 404) {
          fetched.set(id, { ok: false, expired: true, baseUrl });
        } else {
          logWarnImpl('sw', 'Background job poll request failed', err, { jobId: id });
        }
      }
    }));
    return fetched;
  }

  function reconcilePolledJobs(fetched) {
    return enqueueStorageOp(async () => {
      const data = await readStorage([
        STORAGE_KEYS.jobs,
        STORAGE_KEYS.notified,
        STORAGE_KEYS.badgeFlag,
      ]);
      const currentJobs = Array.isArray(data[STORAGE_KEYS.jobs]) ? data[STORAGE_KEYS.jobs] : [];
      const notified = new Set(Array.isArray(data[STORAGE_KEYS.notified]) ? data[STORAGE_KEYS.notified] : []);
      const prevNotifiedSize = notified.size;
      const prevBadgeFlag = data[STORAGE_KEYS.badgeFlag] || '';
      let badgeFlag = prevBadgeFlag;
      let newBadgeFlag = null;
      let jobsChanged = false;
      const notifications = [];

      const mergedJobs = currentJobs.map((job) => {
        const outcome = fetched.get(job.id);
        const mergedRaw = mergePolledJob(job, outcome, { normalizeBaseUrl: normalizeServerUrlImpl });
        const merged = sanitizeStoredJob(mergedRaw);
        if (mergedRaw !== job && !outcome?.expired && isSettledJobStatus(merged.status) && !notified.has(merged.id)) {
          notified.add(merged.id);
          const settled = buildSettledJobNotification(merged, { cleanTitle: cleanJobTitle });
          if (settled) {
            if (settled.badgeFlag === 'failed' || newBadgeFlag !== 'failed') {
              newBadgeFlag = settled.badgeFlag;
            }
            notifications.push(settled.notification);
          }
        }
        if (merged !== job && hasMeaningfulJobChange(job, merged)) {
          jobsChanged = true;
          return merged;
        }
        return job;
      });

      if (newBadgeFlag) {
        badgeFlag = newBadgeFlag;
      }

      const notifiedChanged = notified.size !== prevNotifiedSize;
      const badgeFlagChanged = badgeFlag !== prevBadgeFlag;
      if (!jobsChanged && !notifiedChanged && !badgeFlagChanged) {
        return { saved: currentJobs, changed: false, pendingNotifications: [] };
      }

      const nextSaved = jobsChanged ? await saveStoredJobs(mergedJobs) : currentJobs;
      if (notifiedChanged || badgeFlagChanged) {
        await writeStorage({
          [STORAGE_KEYS.notified]: [...notified].slice(-MAX_NOTIFIED_IDS),
          [STORAGE_KEYS.badgeFlag]: badgeFlag,
        });
      }
      if (jobsChanged || badgeFlagChanged) {
        await syncAlarm(nextSaved);
        await updateBadge(nextSaved, badgeFlag);
      }
      return { saved: nextSaved, changed: true, pendingNotifications: notifications };
    });
  }

  async function runPollCycle() {
    const startRevision = jobsRevision;
    const snapshot = await collectPollTargets();
    if (snapshot.earlyJobs !== null) {
      return {
        jobs: snapshot.earlyJobs,
        changed: jobsRevision !== startRevision,
        revision: getJobsRevision(),
      };
    }

    const fetched = await fetchPolledJobs(snapshot.targets);
    const { saved, changed, pendingNotifications } = await reconcilePolledJobs(fetched);

    if (pendingNotifications.length) {
      await Promise.all(
        pendingNotifications.map((item) => notify(item.id, item.title, item.message)),
      );
    }

    return {
      jobs: saved,
      changed: changed || jobsRevision !== startRevision,
      revision: getJobsRevision(),
    };
  }

  function pollJobsDetailed() {
    if (!inFlightPoll) {
      inFlightPoll = runPollCycle().finally(() => {
        inFlightPoll = null;
      });
    }
    return inFlightPoll;
  }

  async function pollJobsNow() {
    const { jobs } = await pollJobsDetailed();
    return jobs;
  }

  async function discoverCurrentServer() {
    const data = await readStorage([STORAGE_KEYS.serverUrl, STORAGE_KEYS.lastBaseUrl]);
    const savedUrl = data[STORAGE_KEYS.serverUrl] || '';
    const lastBaseUrl = data[STORAGE_KEYS.lastBaseUrl] || '';
    const result = await discoverServerImpl({ savedUrl, lastBaseUrl });
    if (result.ok && result.baseUrl) {
      await writeStorage({ [STORAGE_KEYS.lastBaseUrl]: result.baseUrl });
    }
    return { ...result, savedUrl };
  }

  async function openTab(url) {
    if (!url) return;
    await chromeApi.tabs.create({ url });
  }

  async function handleNotificationClick(notificationId) {
    if (!notificationId || !notificationId.startsWith('diglota-job:')) return;
    const jobId = notificationId.slice('diglota-job:'.length);
    const data = await readStorage([STORAGE_KEYS.jobs, STORAGE_KEYS.lastBaseUrl]);
    const jobs = Array.isArray(data[STORAGE_KEYS.jobs]) ? data[STORAGE_KEYS.jobs] : [];
    const job = jobs.find((item) => item.id === jobId);
    const baseUrl = normalizeServerUrlImpl(job?.baseUrl) || normalizeServerUrlImpl(data[STORAGE_KEYS.lastBaseUrl]);
    if (!baseUrl) return;
    const slug = job?.result?.slug;
    const url = slug
      ? `${baseUrl}/#/read/${encodeURIComponent(slug)}`
      : `${baseUrl}/#/library`;
    await openTab(url);
    await clearBadge();
  }

  return {
    readStorage,
    writeStorage,
    getSavedChoice,
    getStoredJobs,
    notify,
    trackJob,
    dismissJob,
    clearBadge,
    cancelJob,
    pollJobsDetailed,
    pollJobsNow,
    getJobsRevision,
    discoverCurrentServer,
    openTab,
    handleNotificationClick,
  };
}

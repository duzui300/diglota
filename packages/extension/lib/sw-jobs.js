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

export function createSwJobsManager({
  chromeApi,
  createApiClientImpl = createApiClient,
  discoverServerImpl = discoverServer,
  normalizeServerUrlImpl = normalizeServerUrl,
  logWarnImpl = logWarn,
}) {
  let storageQueue = Promise.resolve();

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
    const sorted = [...jobs]
      .sort((a, b) => (b.created_at || 0) - (a.created_at || 0))
      .slice(0, MAX_STORED_JOBS);
    await writeStorage({ [STORAGE_KEYS.jobs]: sorted });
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
      const entry = keepExisting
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
          };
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
      let badgeFlag = data[STORAGE_KEYS.badgeFlag] || '';
      let newBadgeFlag = null;
      const notifications = [];

      const mergedJobs = currentJobs.map((job) => {
        const outcome = fetched.get(job.id);
        const merged = mergePolledJob(job, outcome, { normalizeBaseUrl: normalizeServerUrlImpl });
        if (merged !== job && !outcome?.expired && isSettledJobStatus(merged.status) && !notified.has(merged.id)) {
          notified.add(merged.id);
          const settled = buildSettledJobNotification(merged, { cleanTitle: cleanJobTitle });
          if (settled) {
            if (settled.badgeFlag === 'failed' || newBadgeFlag !== 'failed') {
              newBadgeFlag = settled.badgeFlag;
            }
            notifications.push(settled.notification);
          }
        }
        return merged;
      });

      if (newBadgeFlag) {
        badgeFlag = newBadgeFlag;
      }

      const nextSaved = await saveStoredJobs(mergedJobs);
      await writeStorage({
        [STORAGE_KEYS.notified]: [...notified].slice(-MAX_NOTIFIED_IDS),
        [STORAGE_KEYS.badgeFlag]: badgeFlag,
      });
      await syncAlarm(nextSaved);
      await updateBadge(nextSaved, badgeFlag);
      return { saved: nextSaved, pendingNotifications: notifications };
    });
  }

  async function pollJobsNow() {
    const snapshot = await collectPollTargets();
    if (snapshot.earlyJobs !== null) {
      return snapshot.earlyJobs;
    }

    const fetched = await fetchPolledJobs(snapshot.targets);
    const { saved, pendingNotifications } = await reconcilePolledJobs(fetched);

    if (pendingNotifications.length) {
      await Promise.all(
        pendingNotifications.map((item) => notify(item.id, item.title, item.message)),
      );
    }

    return saved;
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
    pollJobsNow,
    discoverCurrentServer,
    openTab,
    handleNotificationClick,
  };
}

import { createApiClient } from './vendor/api.js';
import { installGlobalErrorHandlers, logError, logWarn } from './vendor/diag.js';
import { cleanJobTitle } from './vendor/job-card.js';
import { capSourceUrl, capText, capTitleHint } from './lib/payload.js';
import { discoverServer, normalizeServerUrl } from './lib/server.js';

installGlobalErrorHandlers('extension-sw');

const STORAGE_KEYS = {
  serverUrl: 'diglota.serverUrl',
  lastBaseUrl: 'diglota.lastBaseUrl',
  jobs: 'diglota.jobs',
  choice: 'diglota.choice',
  notified: 'diglota.notifiedIds',
  badgeFlag: 'diglota.badgeFlag',
};

const POLL_ALARM = 'diglota-poll-jobs';
const MAX_STORED_JOBS = 12;
const MAX_NOTIFIED_IDS = 60;
const TEAL_BADGE = '#1f4a3e';
const ERROR_BADGE = '#9b3b2e';

const MENU_PAGE = 'diglota-weave-page';
const MENU_SELECTION = 'diglota-weave-selection';
const MIN_SELECTION_WORDS = 120;

function countSelectionWords(text) {
  const trimmed = String(text || '').trim();
  if (!trimmed) return 0;
  const spaced = trimmed.split(/\s+/).filter(Boolean);
  if (spaced.length === 1 && spaced[0].length >= 1000) {
    return Math.floor(spaced[0].length / 5);
  }
  const cjk = (trimmed.match(/[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]/g) || []).length;
  return Math.max(spaced.length, Math.floor(cjk / 2));
}

let storageQueue = Promise.resolve();

function enqueueStorageOp(fn) {
  const run = storageQueue.then(fn, fn);
  storageQueue = run.catch(() => {});
  return run;
}

function isActiveStatus(status) {
  return status === 'running' || status === 'queued';
}

function isSettledStatus(status) {
  return status === 'done' || status === 'failed' || status === 'cancelled';
}

async function readStorage(keys) {
  return chrome.storage.local.get(keys);
}

async function writeStorage(values) {
  return chrome.storage.local.set(values);
}

async function getSavedChoice() {
  const data = await readStorage([STORAGE_KEYS.choice]);
  return {
    level: 'auto',
    ratio: null,
    weave: 'chunk',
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
  const hasActive = jobs.some((job) => isActiveStatus(job.status));
  if (hasActive) {
    await chrome.alarms.create(POLL_ALARM, { periodInMinutes: 0.5 });
  } else {
    await chrome.alarms.clear(POLL_ALARM);
  }
}

async function updateBadge(jobs, badgeFlagOverride) {
  const activeCount = jobs.filter((job) => isActiveStatus(job.status)).length;
  if (activeCount > 0) {
    await chrome.action.setBadgeBackgroundColor({ color: TEAL_BADGE });
    await chrome.action.setBadgeText({ text: String(activeCount) });
    return;
  }
  let flag = badgeFlagOverride;
  if (flag === undefined) {
    const data = await readStorage([STORAGE_KEYS.badgeFlag]);
    flag = data[STORAGE_KEYS.badgeFlag] || '';
  }
  if (flag === 'failed') {
    await chrome.action.setBadgeBackgroundColor({ color: ERROR_BADGE });
    await chrome.action.setBadgeText({ text: '!' });
  } else if (flag === 'done') {
    await chrome.action.setBadgeBackgroundColor({ color: TEAL_BADGE });
    await chrome.action.setBadgeText({ text: '✓' });
  } else {
    await chrome.action.setBadgeText({ text: '' });
  }
}

async function notify(id, title, message) {
  try {
    await chrome.notifications.create(id, {
      type: 'basic',
      iconUrl: chrome.runtime.getURL('icons/icon-128.png'),
      title,
      message,
    });
  } catch (err) {
    logWarn('sw', 'Notification failed', err);
  }
}

function trackJob(job, { baseUrl, targetLabel } = {}) {
  return enqueueStorageOp(async () => {
    const jobs = await getStoredJobs();
    const existing = jobs.find((item) => item.id === job.id);
    const normalizedBase = normalizeServerUrl(baseUrl)
      || normalizeServerUrl(job.baseUrl)
      || normalizeServerUrl(existing?.baseUrl)
      || '';
    const keepExisting = Boolean(
      existing && isSettledStatus(existing.status) && isActiveStatus(job.status),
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

function dismissJob(jobId) {
  return enqueueStorageOp(async () => {
    const jobs = await getStoredJobs();
    const filtered = jobs.filter((item) => item.id !== jobId);
    const saved = await saveStoredJobs(filtered);
    await syncAlarm(saved);
    await updateBadge(saved);
    return saved;
  });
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
    return normalizeServerUrl(job?.baseUrl)
      || normalizeServerUrl(messageBaseUrl)
      || normalizeServerUrl(data[STORAGE_KEYS.lastBaseUrl]);
  });
  if (!baseUrl) {
    throw new Error('No Diglota server URL known for this job.');
  }
  const client = createApiClient({ baseUrl });
  await client(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' });
  return pollJobsNow();
}

async function pollJobsNow() {
  const snapshot = await enqueueStorageOp(async () => {
    const data = await readStorage([
      STORAGE_KEYS.jobs,
      STORAGE_KEYS.lastBaseUrl,
      STORAGE_KEYS.serverUrl,
      STORAGE_KEYS.badgeFlag,
    ]);
    const jobs = Array.isArray(data[STORAGE_KEYS.jobs]) ? data[STORAGE_KEYS.jobs] : [];
    const badgeFlag = data[STORAGE_KEYS.badgeFlag] || '';
    const fallbackBase = normalizeServerUrl(data[STORAGE_KEYS.lastBaseUrl])
      || normalizeServerUrl(data[STORAGE_KEYS.serverUrl])
      || '';
    const activeJobs = jobs.filter((job) => isActiveStatus(job.status));
    if (!activeJobs.length) {
      await syncAlarm(jobs);
      await updateBadge(jobs, badgeFlag);
      return { earlyJobs: jobs, targets: [] };
    }
    const targets = activeJobs
      .map((job) => ({
        id: job.id,
        baseUrl: normalizeServerUrl(job.baseUrl) || fallbackBase,
      }))
      .filter((item) => Boolean(item.baseUrl));
    if (!targets.length) {
      await syncAlarm(jobs);
      await updateBadge(jobs, badgeFlag);
      return { earlyJobs: jobs, targets: [] };
    }
    return { earlyJobs: null, targets };
  });

  if (snapshot.earlyJobs !== null) {
    return snapshot.earlyJobs;
  }

  const fetched = new Map();
  await Promise.all(snapshot.targets.map(async ({ id, baseUrl }) => {
    const client = createApiClient({ baseUrl });
    try {
      const fresh = await client(`/api/jobs/${encodeURIComponent(id)}`);
      fetched.set(id, { ok: true, fresh, baseUrl });
    } catch (err) {
      if (err && err.status === 404) {
        fetched.set(id, { ok: false, expired: true, baseUrl });
      } else {
        logWarn('sw', 'Background job poll request failed', err, { jobId: id });
      }
    }
  }));

  const { saved, pendingNotifications } = await enqueueStorageOp(async () => {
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
      if (!outcome || !isActiveStatus(job.status)) {
        return job;
      }
      if (outcome.expired) {
        return { ...job, status: 'cancelled', error: 'Job expired on server.' };
      }
      const merged = {
        ...job,
        ...outcome.fresh,
        baseUrl: normalizeServerUrl(job.baseUrl) || outcome.baseUrl,
        targetLabel: job.targetLabel || '',
      };
      if (isSettledStatus(merged.status) && !notified.has(merged.id)) {
        notified.add(merged.id);
        const title = cleanJobTitle(merged.title).slice(0, 80) || 'Diglota lesson';
        if (merged.status === 'done') {
          if (newBadgeFlag !== 'failed') newBadgeFlag = 'done';
          const words = merged.result?.words ? `${merged.result.words} words ready to read.` : 'Lesson ready to read.';
          notifications.push({
            id: `diglota-job:${merged.id}`,
            title: `Ready: ${title}`,
            message: words,
          });
        } else if (merged.status === 'failed') {
          newBadgeFlag = 'failed';
          notifications.push({
            id: `diglota-job:${merged.id}`,
            title: `Weave failed: ${title}`,
            message: String(merged.error || 'Could not weave this page.').slice(0, 160),
          });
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
  const result = await discoverServer({ savedUrl, lastBaseUrl });
  if (result.ok && result.baseUrl) {
    await writeStorage({ [STORAGE_KEYS.lastBaseUrl]: result.baseUrl });
  }
  return { ...result, savedUrl };
}

async function openTab(url) {
  if (!url) return;
  await chrome.tabs.create({ url });
}

async function handleContextMenuWeave(info, tab) {
  if (!tab || typeof tab.id !== 'number') return;

  const found = await discoverCurrentServer();
  if (!found.ok || !found.baseUrl) {
    if (found.code === 'origin_refused') {
      await notify(
        `diglota-origin-refused:${Date.now()}`,
        'Diglota refused this extension',
        'Add your extension ID to DIGLOT_ALLOWED_EXTENSION_IDS in Diglota.',
      );
      return;
    }
    await notify(
      `diglota-offline:${Date.now()}`,
      'Diglota is not running',
      'Start Diglota on this computer, then try weaving this page again.',
    );
    return;
  }

  const weaveReady = Boolean(found.status?.weave_ready ?? found.status?.llm?.weave?.ready ?? found.status?.llm?.ready);
  if (!weaveReady) {
    await notify(
      `diglota-nollm:${Date.now()}`,
      'Connect an AI model in Diglota',
      'Open Diglota Settings and configure a model before weaving pages.',
    );
    return;
  }

  const choice = await getSavedChoice();
  const targetLabel = found.status?.language?.target?.name || 'target language';
  const activePair = found.status?.active_pair || found.status?.language_pair || null;
  const client = createApiClient({ baseUrl: found.baseUrl });

  let body;
  if (info.menuItemId === MENU_SELECTION) {
    let selectionText = '';
    try {
      const target = { tabId: tab.id };
      if (typeof info.frameId === 'number') {
        target.frameIds = [info.frameId];
      }
      const injected = await chrome.scripting.executeScript({
        target,
        func: () => (window.getSelection ? String(window.getSelection().toString() || '') : ''),
      });
      const liveText = injected && injected[0] && typeof injected[0].result === 'string'
        ? injected[0].result
        : '';
      if (liveText.trim()) {
        selectionText = liveText;
      }
    } catch (err) {
      logWarn('sw', 'Selection script injection failed; falling back to context menu text', err);
    }
    if (!selectionText.trim() && info.selectionText) {
      selectionText = String(info.selectionText);
    }
    const wordCount = countSelectionWords(selectionText);
    if (wordCount < MIN_SELECTION_WORDS) {
      await notify(
        `diglota-short-selection:${Date.now()}`,
        'Selection too short to weave',
        `Select at least ${MIN_SELECTION_WORDS} words (currently ${wordCount}), or weave the whole page.`,
      );
      return;
    }
    body = {
      text: capText(selectionText),
      source_url: capSourceUrl(tab.url),
      title_hint: capTitleHint(tab.title),
      level: choice.level,
      ratio: choice.ratio,
      weave: choice.weave,
    };
  } else {
    let captured;
    try {
      const injected = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        files: ['capture.js'],
      });
      captured = injected && injected[0] ? injected[0].result : null;
    } catch (err) {
      await notify(
        `diglota-capture-err:${Date.now()}`,
        'Cannot capture this page',
        String(err?.message || 'Browser blocked script injection on this tab.'),
      );
      return;
    }

    if (!captured || !captured.ok) {
      await notify(
        `diglota-capture-fail:${Date.now()}`,
        'Cannot capture this page',
        captured?.reason || 'No readable content found.',
      );
      return;
    }

    const useHtml = Boolean(captured.html);
    body = {
      html: useHtml ? captured.html : null,
      text: useHtml ? null : capText(captured.fallbackText),
      source_url: capSourceUrl(captured.url),
      title_hint: capTitleHint(captured.title || tab.title),
      level: choice.level,
      ratio: choice.ratio,
      weave: choice.weave,
    };
  }

  let queued;
  try {
    queued = await client('/api/import', { method: 'POST', body });
  } catch (err) {
    await notify(
      `diglota-submit-err:${Date.now()}`,
      'Could not start weave',
      String(err?.message || err).slice(0, 160),
    );
    return;
  }

  let job = {
    id: queued.job_id,
    status: queued.status || 'queued',
    title: body.title_hint || 'Current page',
    language_pair: activePair,
    created_at: Date.now() / 1000,
  };
  await trackJob(job, { baseUrl: found.baseUrl, targetLabel });

  try {
    const fresh = await client(`/api/jobs/${encodeURIComponent(queued.job_id)}`);
    if (fresh && fresh.id) {
      job = { ...job, ...fresh };
      await trackJob(job, { baseUrl: found.baseUrl, targetLabel });
    }
  } catch (err) {
    logWarn('sw', 'Failed to enrich queued job', err, { jobId: queued.job_id });
  }

  if (isActiveStatus(job.status)) {
    await notify(
      `diglota-started:${job.id}`,
      'Weaving in Diglota',
      cleanJobTitle(job.title || body.title_hint || 'Current page').slice(0, 120),
    );
  }
}

function registerContextMenus() {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: MENU_PAGE,
      title: 'Weave this page in Diglota',
      contexts: ['page'],
    });
    chrome.contextMenus.create({
      id: MENU_SELECTION,
      title: 'Weave selection in Diglota',
      contexts: ['selection'],
    });
  });
}

chrome.runtime.onInstalled.addListener(() => {
  registerContextMenus();
});

chrome.runtime.onStartup.addListener(() => {
  pollJobsNow().catch((err) => {
    logWarn('sw', 'Startup job poll failed', err);
  });
});

chrome.contextMenus.onClicked.addListener((info, tab) => {
  handleContextMenuWeave(info, tab).catch((err) => {
    logError('sw', 'Context menu weave failed', err);
  });
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === POLL_ALARM) {
    pollJobsNow().catch((err) => {
      logWarn('sw', 'Alarm job poll failed', err);
    });
  }
});

chrome.notifications.onClicked.addListener(async (notificationId) => {
  if (!notificationId.startsWith('diglota-job:')) return;
  const jobId = notificationId.slice('diglota-job:'.length);
  const data = await readStorage([STORAGE_KEYS.jobs, STORAGE_KEYS.lastBaseUrl]);
  const jobs = Array.isArray(data[STORAGE_KEYS.jobs]) ? data[STORAGE_KEYS.jobs] : [];
  const job = jobs.find((item) => item.id === jobId);
  const baseUrl = normalizeServerUrl(job?.baseUrl) || normalizeServerUrl(data[STORAGE_KEYS.lastBaseUrl]);
  if (!baseUrl) return;
  const slug = job?.result?.slug;
  const url = slug
    ? `${baseUrl}/#/read/${encodeURIComponent(slug)}`
    : `${baseUrl}/#/library`;
  await openTab(url);
  await clearBadge();
});

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  const handle = async () => {
    const action = message && message.action;
    if (action === 'discover') {
      return discoverCurrentServer();
    }
    if (action === 'getState') {
      const data = await readStorage([
        STORAGE_KEYS.jobs,
        STORAGE_KEYS.choice,
        STORAGE_KEYS.serverUrl,
        STORAGE_KEYS.lastBaseUrl,
      ]);
      return {
        ok: true,
        jobs: Array.isArray(data[STORAGE_KEYS.jobs]) ? data[STORAGE_KEYS.jobs] : [],
        choice: {
          level: 'auto',
          ratio: null,
          weave: 'chunk',
          ...(data[STORAGE_KEYS.choice] || {}),
        },
        savedUrl: data[STORAGE_KEYS.serverUrl] || '',
        lastBaseUrl: data[STORAGE_KEYS.lastBaseUrl] || '',
      };
    }
    if (action === 'trackJob') {
      const jobs = await trackJob(message.job, {
        baseUrl: message.baseUrl,
        targetLabel: message.targetLabel,
      });
      return { ok: true, jobs };
    }
    if (action === 'pollNow') {
      const jobs = await pollJobsNow();
      return { ok: true, jobs };
    }
    if (action === 'cancelJob') {
      const refreshed = await cancelJob(message.jobId, message.baseUrl);
      return { ok: true, jobs: refreshed };
    }
    if (action === 'dismissJob') {
      const saved = await dismissJob(message.jobId);
      return { ok: true, jobs: saved };
    }
    if (action === 'openLesson') {
      const data = await readStorage([STORAGE_KEYS.lastBaseUrl]);
      const baseUrl = normalizeServerUrl(message.baseUrl) || normalizeServerUrl(data[STORAGE_KEYS.lastBaseUrl]);
      if (!baseUrl) return { ok: false, error: 'No Diglota server URL known.' };
      await openTab(`${baseUrl}/#/read/${encodeURIComponent(message.slug)}`);
      return { ok: true };
    }
    if (action === 'openApp') {
      const data = await readStorage([STORAGE_KEYS.lastBaseUrl]);
      const baseUrl = normalizeServerUrl(message.baseUrl) || normalizeServerUrl(data[STORAGE_KEYS.lastBaseUrl]);
      if (!baseUrl) return { ok: false, error: 'No Diglota server URL known.' };
      const hash = message.hash || '#/library';
      await openTab(`${baseUrl}/${hash}`);
      return { ok: true };
    }
    if (action === 'clearBadge') {
      await clearBadge();
      return { ok: true };
    }
    if (action === 'saveChoice') {
      await writeStorage({ [STORAGE_KEYS.choice]: message.choice || {} });
      return { ok: true };
    }
    if (action === 'saveServerUrl') {
      const raw = String(message.serverUrl || '').trim();
      if (raw && !normalizeServerUrl(raw)) {
        return { ok: false, error: 'Server URL must be http://127.0.0.1 or http://localhost.' };
      }
      await writeStorage({ [STORAGE_KEYS.serverUrl]: raw ? normalizeServerUrl(raw) : '' });
      return { ok: true };
    }
    return { ok: false, error: `Unknown action: ${action}` };
  };

  handle()
    .then((result) => sendResponse(result))
    .catch((err) => {
      logError('sw', 'Runtime message handler failed', err, { action: message && message.action });
      sendResponse({ ok: false, error: String(err?.message || err) });
    });
  return true;
});

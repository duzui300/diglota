/**
 * Canonical job status predicates, target-language label resolution,
 * and polled-job merge helpers shared by the web UI and browser extension.
 */

export const ACTIVE_JOB_STATUSES = new Set(['running', 'queued']);
export const SETTLED_JOB_STATUSES = new Set(['done', 'failed', 'cancelled']);

export function isActiveJobStatus(status) {
  return ACTIVE_JOB_STATUSES.has(status);
}

export function isSettledJobStatus(status) {
  return SETTLED_JOB_STATUSES.has(status);
}

/**
 * Classify a single job state transition for UI toast/announcement handling.
 */
export function classifyJobTransition(prevJob, nextJob, { alreadyNotified = false } = {}) {
  const status = nextJob?.status || '';
  const settled = isSettledJobStatus(status);
  const justSettled = Boolean(settled && !alreadyNotified);
  const justStarted = Boolean(!justSettled && !prevJob && isActiveJobStatus(status));
  const notificationKind = justSettled ? status : (justStarted ? 'started' : null);
  return { settled, justSettled, justStarted, notificationKind };
}

/**
 * Pure batch job-status transition detector for polled job lists (e.g. popup).
 * Returns `{ nextStatuses, transitions }` where each transition carries
 * `{ job, kind, prevStatus, nextStatus }`.
 */
export function collectJobStatusTransitions(prevStatuses, jobs, { initialized = true } = {}) {
  const list = Array.isArray(jobs) ? jobs : [];
  const nextStatuses = new Map();
  const transitions = [];

  for (const job of list) {
    if (!job || !job.id) continue;
    const id = String(job.id);
    const status = String(job.status || '');
    nextStatuses.set(id, status);
    if (!initialized) continue;

    const prevStatus = prevStatuses?.get(id);
    if (prevStatus === status) continue;

    const prevJob = prevStatus === undefined ? null : { id, status: prevStatus };
    const { notificationKind } = classifyJobTransition(prevJob, job, { alreadyNotified: false });
    if (notificationKind) {
      transitions.push({ job, kind: notificationKind, prevStatus, nextStatus: status });
    }
  }

  return { nextStatuses, transitions };
}

/**
 * Resolve the display label for a job's target language from available pairs,
 * active pair, registered language profiles, job metadata, or a caller-provided fallback.
 */
export function targetLabelForJob(
  job,
  { pairs = [], activePair = null, profiles = [], fallback = 'target language' } = {},
) {
  const pairId = String(job?.result?.language_pair || job?.language_pair || '').trim();
  if (pairId) {
    const lowerPairId = pairId.toLowerCase();
    if (Array.isArray(pairs)) {
      const match = pairs.find((p) => p && String(p.id || '').toLowerCase() === lowerPairId);
      if (match) {
        const label = match.target?.name || match.target_name || match.label;
        if (label) return label;
      }
    }
    if (String(activePair?.id || '').toLowerCase() === lowerPairId && activePair?.target?.name) {
      return activePair.target.name;
    }
    if (Array.isArray(profiles) && profiles.length) {
      const parts = lowerPairId.split('-').filter(Boolean);
      const targetCode = parts.length >= 2 ? parts[parts.length - 1] : '';
      if (targetCode) {
        const profile = profiles.find((p) => p && String(p.code || '').trim().toLowerCase() === targetCode);
        if (profile?.name) return profile.name;
      }
    }
  }
  return job?.targetLabel || fallback;
}

/**
 * Merge a single polled job outcome into the stored job record.
 * Leaves non-active jobs or jobs without a fetched outcome untouched.
 */
export function mergePolledJob(existingJob, outcome, { normalizeBaseUrl = (url) => url || '' } = {}) {
  if (!outcome || !isActiveJobStatus(existingJob?.status)) {
    return existingJob;
  }
  if (outcome.expired) {
    return { ...existingJob, status: 'cancelled', error: 'Job expired on server.' };
  }
  return {
    ...existingJob,
    ...(outcome.fresh || {}),
    baseUrl: normalizeBaseUrl(existingJob.baseUrl) || outcome.baseUrl || '',
    targetLabel: existingJob.targetLabel || '',
  };
}

/**
 * Build a notification descriptor and badge flag update when a job transitions
 * into a settled state ('done' or 'failed'). Returns null if no notification applies.
 */
export function buildSettledJobNotification(job, { cleanTitle = (t) => String(t || '').trim() } = {}) {
  if (!job || !isSettledJobStatus(job.status)) return null;
  const title = cleanTitle(job.title).slice(0, 80) || 'Diglota lesson';
  if (job.status === 'done') {
    const words = job.result?.words ? `${job.result.words} words ready to read.` : 'Lesson ready to read.';
    return {
      badgeFlag: 'done',
      notification: {
        id: `diglota-job:${job.id}`,
        title: `Ready: ${title}`,
        message: words,
      },
    };
  }
  if (job.status === 'failed') {
    return {
      badgeFlag: 'failed',
      notification: {
        id: `diglota-job:${job.id}`,
        title: `Weave failed: ${title}`,
        message: String(job.error || 'Could not weave this page.').slice(0, 160),
      },
    };
  }
  return null;
}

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
 * Resolve the display label for a job's target language from available pairs,
 * active pair, job metadata, or a caller-provided fallback.
 */
export function targetLabelForJob(
  job,
  { pairs = [], activePair = null, fallback = 'target language' } = {},
) {
  const pairId = job?.result?.language_pair || job?.language_pair || '';
  if (pairId) {
    if (Array.isArray(pairs)) {
      const match = pairs.find((p) => p && p.id === pairId);
      if (match) {
        const label = match.target?.name || match.target_name || match.label;
        if (label) return label;
      }
    }
    if (activePair?.id === pairId && activePair?.target?.name) {
      return activePair.target.name;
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

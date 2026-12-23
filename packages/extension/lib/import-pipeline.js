/**
 * Unified import submission + job stub tracking + job enrichment pipeline
 * shared by the extension popup and background context-menu weave flow.
 */

import { logWarn } from '../vendor/diag.js';

/**
 * Submit an import payload to `POST /api/import`, track the initial queued
 * job stub, and enrich it from `GET /api/jobs/:id`.
 */
export async function submitImportAndTrack({
  apiClient,
  body,
  titleFallback = 'Current page',
  activePair = null,
  baseUrl = '',
  targetLabel = '',
  trackJob,
  logScope = 'ext',
  onJobsUpdate = null,
}) {
  const queued = await apiClient('/api/import', { method: 'POST', body });

  let job = {
    id: queued.job_id,
    status: queued.status || 'queued',
    title: body.title_hint || titleFallback || 'Current page',
    language_pair: activePair || null,
    created_at: Date.now() / 1000,
  };
  let jobs = null;

  try {
    const tracked = await trackJob(job, { baseUrl, targetLabel });
    if (Array.isArray(tracked)) {
      jobs = tracked;
      onJobsUpdate?.(jobs);
    }
  } catch (err) {
    logWarn(logScope, 'Failed to track queued job stub', err, { jobId: queued.job_id });
  }

  try {
    const fresh = await apiClient(`/api/jobs/${encodeURIComponent(queued.job_id)}`);
    if (fresh && fresh.id) {
      job = { ...job, ...fresh };
      const enriched = await trackJob(job, { baseUrl, targetLabel });
      if (Array.isArray(enriched)) {
        jobs = enriched;
        onJobsUpdate?.(jobs);
      }
    }
  } catch (err) {
    logWarn(logScope, 'Failed to enrich queued job', err, { jobId: queued.job_id });
  }

  return { queued, job, jobs };
}

import { escapeHtml } from './dom.js';
import { setLangAttr } from './text-utils.js';

export const JOB_STATUS = {
  running: 'Weaving…',
  queued: 'Queued',
  done: 'Ready',
  failed: 'Failed',
  cancelled: 'Cancelled',
};

export function cleanJobTitle(title) {
  return String(title || '').replace(/\s+·\s+/g, ', ').replace(/\s+—\s+/g, '. ');
}

function normalizeRecoveryRatio(value) {
  if (value === null || value === undefined || value === '') return null;
  const num = Number(value);
  return Number.isFinite(num) ? num : null;
}

export function extractPasteRecoveryContext(job, { jobId } = {}) {
  const rp = job && job.retry_params && typeof job.retry_params === 'object' ? job.retry_params : null;
  const resolvedJobId = String(jobId ?? job?.id ?? '').trim();
  const titleHint = typeof rp?.title_hint === 'string' ? rp.title_hint.trim() : '';
  const title = titleHint || cleanJobTitle(job?.title || '').trim();
  const text = typeof rp?.text === 'string' ? rp.text : '';
  const sourceUrl = String(rp?.url || rp?.source_url || '').trim();
  const languagePair = String(rp?.language_pair || job?.language_pair || '').trim();
  const level = typeof rp?.level === 'string' ? rp.level.trim() : '';
  const ratio = normalizeRecoveryRatio(rp?.ratio);
  const weave = typeof rp?.weave === 'string' ? rp.weave.trim() : '';
  return {
    jobId: resolvedJobId,
    title,
    text,
    sourceUrl,
    languagePair,
    level,
    ratio,
    weave,
  };
}

export function normalizePasteRecoveryContext(raw) {
  const src = raw && typeof raw === 'object' ? raw : {};
  const fromJob = src.job ? extractPasteRecoveryContext(src.job, { jobId: src.jobId }) : extractPasteRecoveryContext(null);
  const jobId = String(src.jobId ?? fromJob.jobId ?? '').trim();
  const title = typeof src.title === 'string' ? src.title : fromJob.title;
  const text = typeof src.text === 'string' ? src.text : fromJob.text;
  const sourceUrl = String(src.sourceUrl ?? src.url ?? fromJob.sourceUrl ?? '').trim();
  const languagePair = String(src.languagePair ?? src.language_pair ?? fromJob.languagePair ?? '').trim();
  const level = typeof src.level === 'string' ? src.level.trim() : fromJob.level;
  const ratio = src.ratio !== undefined ? normalizeRecoveryRatio(src.ratio) : fromJob.ratio;
  const weave = typeof src.weave === 'string' ? src.weave.trim() : fromJob.weave;
  return {
    jobId,
    title,
    text,
    sourceUrl,
    languagePair,
    level,
    ratio,
    weave,
  };
}

export function elapsedText(seconds) {
  const total = Math.round(seconds || 0);
  if (total < 60) return `${total}s`;
  const minutes = Math.round(total / 60);
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

export function formatTokens(n) {
  const value = Number(n || 0);
  if (value >= 1000) return `${(value / 1000).toFixed(1)}k`;
  return String(value);
}

const PASTE_RECOVERY_CODES = new Set([
  'blocked_bot',
  'paywall',
  'http_401',
  'http_403',
  'http_429',
  'spa_shell',
  'too_short',
  'empty_body',
  'not_html',
]);

export function canRetryJob(job) {
  const rp = job && job.retry_params && typeof job.retry_params === 'object' ? job.retry_params : null;
  return Boolean(job?.retryable && rp && (rp.url || rp.text || rp.html));
}

export function formatJobStepText(job) {
  return `${job?.step || 'Weaving…'}${job?.detail ? `. ${job.detail}` : ''}`;
}

export function computeJobPercent(job) {
  return Math.round((job?.fraction || 0) * 100);
}

function canPasteRecoverJob(job) {
  const rp = job && job.retry_params && typeof job.retry_params === 'object' ? job.retry_params : null;
  return Boolean(
    job?.suggest_extension
    || (job?.error_code && PASTE_RECOVERY_CODES.has(String(job.error_code)))
    || (rp && (rp.url || rp.source_url)),
  );
}

function renderRunningBody(job, cleanedTitle, pct) {
  const progressLabel = `${cleanedTitle || 'Weaving job'} progress`;
  return `<div class="job-step" data-job-step>${escapeHtml(formatJobStepText(job))}</div>
      <div class="bar thin" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}" aria-label="${escapeHtml(progressLabel)}" data-job-progress><i style="width:${pct}%" aria-hidden="true" data-job-progress-fill></i></div>`;
}

function renderQueuedBody() {
  return '<div class="job-step muted" data-job-step>Waiting to start</div>';
}

function renderDoneDiagnostics(result, targetLabel) {
  const diagItems = [];
  const usage = result.usage || null;
  if (usage && usage.total_tokens > 0) {
    let tok = `${formatTokens(usage.total_tokens)} tokens`;
    if (usage.cached_tokens > 0 && usage.prompt_tokens > 0) {
      tok += ` (${Math.round((usage.cached_tokens / usage.prompt_tokens) * 100)}% cached)`;
    }
    diagItems.push(`<div class="job-diag-line">${escapeHtml(tok)}</div>`);
  }
  if (result.reused > 0) {
    diagItems.push(`<div class="job-diag-line">${escapeHtml(`${result.reused} cached chunks reused`)}</div>`);
  }
  if (result.anchors && !result.anchors.vocab && !result.anchors.grammar) {
    diagItems.push('<div class="job-diag-line is-warn">Post-reading notes could not be generated.</div>');
  }
  if ((result.spread || 0) > 0.45) {
    diagItems.push(`<div class="job-diag-line is-warn">${escapeHtml(targetLabel)} share varies by ${Math.round(result.spread * 100)} points across paragraphs.</div>`);
  }
  if ((result.retained || 1) < 0.9) {
    diagItems.push(`<div class="job-diag-line is-warn">${Math.round((result.retained || 0) * 100)}% of source text retained in weave.</div>`);
  }
  if (!diagItems.length) return '';
  return `<details class="job-details"><summary>Details</summary><div class="job-details-body">${diagItems.join('')}</div></details>`;
}

function renderDoneBody(result, targetLabel) {
  const ratio = Math.round((result.target_ratio ?? result.spanish_ratio ?? 0) * 100);
  const detailsHtml = renderDoneDiagnostics(result, targetLabel);
  return `<div class="job-step job-facts">
      <span>${result.words || 0} words</span>
      <span>${ratio}% ${escapeHtml(targetLabel)}</span>
      ${result.level ? `<span>${escapeHtml(result.level)}</span>` : ''}
      ${(result.focus || []).length ? `<span>${result.focus.length} focus phrases</span>` : ''}
    </div>${detailsHtml}`;
}

function renderFailedRecovery(job, ariaTitle) {
  const btns = [];
  if (canPasteRecoverJob(job)) {
    btns.push(`<button type="button" class="btn sm" data-job-paste="${escapeHtml(job.id)}" aria-label="Switch to Paste: ${escapeHtml(ariaTitle)}">Switch to Paste</button>`);
  }
  if (canRetryJob(job)) {
    btns.push(`<button type="button" class="btn ghost sm" data-job-retry="${escapeHtml(job.id)}" aria-label="Retry: ${escapeHtml(ariaTitle)}">Retry</button>`);
  }
  if (!btns.length) return '';
  return `<div class="row job-recovery-actions" style="margin-top:8px">${btns.join('')}</div>`;
}

function renderFailedBody(job) {
  return `<div class="job-step job-error-detail" style="color:var(--bad)">${escapeHtml(job.error || 'Failed')}</div>`;
}

function renderCancelledBody() {
  return '<div class="job-step muted">Cancelled</div>';
}

function renderJobBodyAndRecovery(job, { cleanedTitle, ariaTitle, pct, targetLabel, showRecovery }) {
  if (job.status === 'running') {
    return { body: renderRunningBody(job, cleanedTitle, pct), recoveryHtml: '' };
  }
  if (job.status === 'queued') {
    return { body: renderQueuedBody(), recoveryHtml: '' };
  }
  if (job.status === 'done' && job.result) {
    return { body: renderDoneBody(job.result, targetLabel), recoveryHtml: '' };
  }
  if (job.status === 'failed') {
    return {
      body: renderFailedBody(job),
      recoveryHtml: showRecovery ? renderFailedRecovery(job, ariaTitle) : '',
    };
  }
  return { body: renderCancelledBody(), recoveryHtml: '' };
}

export function renderJobCardHtml(
  job,
  { targetLabel = 'target language', openLabel = 'Read it', showDismiss = true, showRecovery = true, titleLang = '' } = {},
) {
  const pct = computeJobPercent(job);
  const running = job.status === 'running' || job.status === 'queued';
  const slug = job.result && job.result.slug;
  const cleanedTitle = cleanJobTitle(job.title).trim();
  const ariaTitle = cleanedTitle || 'this job';
  const resolvedLang = setLangAttr(null, titleLang || job?.title_lang || job?.lang || job?.source_lang || '');
  const langAttr = resolvedLang ? ` lang="${escapeHtml(resolvedLang)}"` : '';

  const { body, recoveryHtml } = renderJobBodyAndRecovery(job, {
    cleanedTitle,
    ariaTitle,
    pct,
    targetLabel,
    showRecovery,
  });

  const actionButton = running
    ? `<button type="button" class="icon-btn" data-job-cancel="${escapeHtml(job.id)}" title="Stop ${escapeHtml(ariaTitle)}" aria-label="Stop ${escapeHtml(ariaTitle)}">×</button>`
    : (showDismiss
      ? `<button type="button" class="icon-btn" data-job-dismiss="${escapeHtml(job.id)}" title="Dismiss ${escapeHtml(ariaTitle)}" aria-label="Dismiss ${escapeHtml(ariaTitle)}">×</button>`
      : '');

  return `<li class="job ${escapeHtml(job.status)}" data-job-id="${escapeHtml(job.id)}" data-job-status="${escapeHtml(job.status)}">
    <div class="job-head">
      <h3 class="job-title" dir="auto"${langAttr}><bdi>${escapeHtml(cleanedTitle)}</bdi></h3>
      <span class="spacer"></span>
      <span class="job-kind ${escapeHtml(job.status)}">${escapeHtml(JOB_STATUS[job.status] || job.status)}</span>
      ${actionButton}
    </div>
    ${body}
    ${recoveryHtml}
    ${slug ? `<div class="row" style="margin-top:8px">
      <button type="button" class="btn primary sm" data-job-open="${escapeHtml(slug)}" aria-label="${escapeHtml(openLabel)}: ${escapeHtml(ariaTitle)}">${escapeHtml(openLabel)}</button>
      <span class="small muted" data-job-elapsed>${elapsedText(job.elapsed)}</span></div>`
      : `<div class="small muted" style="margin-top:4px" data-job-elapsed>${elapsedText(job.elapsed)}</div>`}
  </li>`;
}

export function patchActiveJobCard(cardNode, job) {
  if (!cardNode || !job || typeof cardNode.querySelector !== 'function') return false;
  const currentStatus = cardNode.dataset?.jobStatus
    || (typeof cardNode.getAttribute === 'function' ? cardNode.getAttribute('data-job-status') : '');
  const nextStatus = String(job.status || '');
  if (!currentStatus || currentStatus !== nextStatus) return false;
  if (currentStatus !== 'running' && currentStatus !== 'queued') return false;

  const elapsedEl = cardNode.querySelector('[data-job-elapsed]');
  if (!elapsedEl) return false;
  elapsedEl.textContent = elapsedText(job.elapsed);

  if (currentStatus === 'running') {
    const stepEl = cardNode.querySelector('[data-job-step]');
    const progressEl = cardNode.querySelector('[data-job-progress]');
    const fillEl = cardNode.querySelector('[data-job-progress-fill]');
    if (!stepEl || !progressEl || !fillEl) return false;
    stepEl.textContent = formatJobStepText(job);
    const pct = computeJobPercent(job);
    if (typeof progressEl.setAttribute === 'function') {
      progressEl.setAttribute('aria-valuenow', String(pct));
    }
    if (fillEl.style) {
      fillEl.style.width = `${pct}%`;
    }
  }
  return true;
}

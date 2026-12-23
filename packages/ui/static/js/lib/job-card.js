import { escapeHtml } from './dom.js';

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

export function renderJobCardHtml(
  job,
  { targetLabel = 'target language', openLabel = 'Read it', showDismiss = true, showRecovery = true } = {},
) {
  const pct = Math.round((job.fraction || 0) * 100);
  const running = job.status === 'running' || job.status === 'queued';
  const slug = job.result && job.result.slug;
  const cleanedTitle = cleanJobTitle(job.title).trim();
  const ariaTitle = cleanedTitle || 'this job';

  let body = '';
  let recoveryHtml = '';
  if (job.status === 'running') {
    const progressLabel = `${cleanedTitle || 'Weaving job'} progress`;
    body = `<div class="job-step" data-job-step>${escapeHtml(job.step || 'Weaving…')}${job.detail ? `. ${escapeHtml(job.detail)}` : ''}</div>
      <div class="bar thin" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}" aria-label="${escapeHtml(progressLabel)}" data-job-progress><i style="width:${pct}%" aria-hidden="true" data-job-progress-fill></i></div>`;
  } else if (job.status === 'queued') {
    body = '<div class="job-step muted" data-job-step>Waiting to start</div>';
  } else if (job.status === 'done' && job.result) {
    const r = job.result;
    const ratio = Math.round((r.target_ratio ?? r.spanish_ratio ?? 0) * 100);
    const diagItems = [];
    const usage = r.usage || null;
    if (usage && usage.total_tokens > 0) {
      let tok = `${formatTokens(usage.total_tokens)} tokens`;
      if (usage.cached_tokens > 0 && usage.prompt_tokens > 0) {
        tok += ` (${Math.round((usage.cached_tokens / usage.prompt_tokens) * 100)}% cached)`;
      }
      diagItems.push(`<div class="job-diag-line">${escapeHtml(tok)}</div>`);
    }
    if (r.reused > 0) {
      diagItems.push(`<div class="job-diag-line">${escapeHtml(`${r.reused} cached chunks reused`)}</div>`);
    }
    if (r.anchors && !r.anchors.vocab && !r.anchors.grammar) {
      diagItems.push('<div class="job-diag-line is-warn">Post-reading notes could not be generated.</div>');
    }
    if ((r.spread || 0) > 0.45) {
      diagItems.push(`<div class="job-diag-line is-warn">${escapeHtml(targetLabel)} share varies by ${Math.round(r.spread * 100)} points across paragraphs.</div>`);
    }
    if ((r.retained || 1) < 0.9) {
      diagItems.push(`<div class="job-diag-line is-warn">${Math.round((r.retained || 0) * 100)}% of source text retained in weave.</div>`);
    }
    const detailsHtml = diagItems.length
      ? `<details class="job-details"><summary>Details</summary><div class="job-details-body">${diagItems.join('')}</div></details>`
      : '';
    body = `<div class="job-step job-facts">
      <span>${r.words || 0} words</span>
      <span>${ratio}% ${escapeHtml(targetLabel)}</span>
      ${r.level ? `<span>${escapeHtml(r.level)}</span>` : ''}
      ${(r.focus || []).length ? `<span>${r.focus.length} focus phrases</span>` : ''}
    </div>${detailsHtml}`;
  } else if (job.status === 'failed') {
    body = `<div class="job-step job-error-detail" style="color:var(--bad)">${escapeHtml(job.error || 'Failed')}</div>`;
    if (showRecovery) {
      const rp = job.retry_params && typeof job.retry_params === 'object' ? job.retry_params : null;
      const canRetry = Boolean(job.retryable && rp && (rp.url || rp.text || rp.html));
      const canPaste = Boolean(
        job.suggest_extension
        || (job.error_code && PASTE_RECOVERY_CODES.has(String(job.error_code)))
        || (rp && (rp.url || rp.source_url)),
      );
      const btns = [];
      if (canPaste) {
        btns.push(`<button type="button" class="btn sm" data-job-paste="${escapeHtml(job.id)}" aria-label="Switch to Paste: ${escapeHtml(ariaTitle)}">Switch to Paste</button>`);
      }
      if (canRetry) {
        btns.push(`<button type="button" class="btn ghost sm" data-job-retry="${escapeHtml(job.id)}" aria-label="Retry: ${escapeHtml(ariaTitle)}">Retry</button>`);
      }
      if (btns.length) {
        recoveryHtml = `<div class="row job-recovery-actions" style="margin-top:8px">${btns.join('')}</div>`;
      }
    }
  } else {
    body = '<div class="job-step muted">Cancelled</div>';
  }

  const actionButton = running
    ? `<button type="button" class="icon-btn" data-job-cancel="${escapeHtml(job.id)}" title="Stop ${escapeHtml(ariaTitle)}" aria-label="Stop ${escapeHtml(ariaTitle)}">×</button>`
    : (showDismiss
      ? `<button type="button" class="icon-btn" data-job-dismiss="${escapeHtml(job.id)}" title="Dismiss ${escapeHtml(ariaTitle)}" aria-label="Dismiss ${escapeHtml(ariaTitle)}">×</button>`
      : '');

  return `<div class="job ${escapeHtml(job.status)}" data-job-id="${escapeHtml(job.id)}" data-job-status="${escapeHtml(job.status)}">
    <div class="job-head">
      <span class="job-title" title="${escapeHtml(cleanedTitle)}">${escapeHtml(cleanedTitle.slice(0, 90))}</span>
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
  </div>`;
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
    stepEl.textContent = `${job.step || 'Weaving…'}${job.detail ? `. ${job.detail}` : ''}`;
    const pct = Math.round((job.fraction || 0) * 100);
    if (typeof progressEl.setAttribute === 'function') {
      progressEl.setAttribute('aria-valuenow', String(pct));
    }
    if (fillEl.style) {
      fillEl.style.width = `${pct}%`;
    }
  }
  return true;
}

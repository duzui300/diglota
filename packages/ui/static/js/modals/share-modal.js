import { $, announce, clearFieldError, escapeHtml, safeHttpUrl, setFieldError } from '../lib/dom.js';
import { isAriaDisabled, setAriaDisabled } from '../lib/busy-action.js';
import { toast } from '../lib/toast.js';
import { api } from '../lib/api.js';
import { emitLibraryChanged } from '../lib/events.js';
import { switchLanguagePair } from '../lib/state.js';
import {
  getLanguagePair,
  pairLabel,
  resolveLanguagePair,
  targetName,
  targetTextAttrs,
} from '../lib/language.js';
import { closeModal, openModal } from '../components/overlays.js';
import { findPairById } from './import-preflight.js';

function extractDispositionFilename(header, fallback) {
  const raw = String(header || '');
  if (!raw) return fallback;
  const starMatch = raw.match(/filename\*\s*=\s*(?:UTF-8'')?([^;\r\n]+)/i);
  if (starMatch && starMatch[1]) {
    try {
      const decoded = decodeURIComponent(starMatch[1].trim().replace(/^"|"$/g, ''));
      const clean = decoded.replace(/[/\\]/g, '').trim();
      if (clean) return clean;
    } catch { /* fall through */ }
  }
  const plainMatch = raw.match(/filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\r\n]+)/i);
  const candidate = (plainMatch && (plainMatch[1] || plainMatch[2]) || '').trim().replace(/[/\\]/g, '');
  return candidate || fallback;
}

export async function downloadShare(slug) {
  const url = `/api/transfer/export/${encodeURIComponent(slug)}`;
  try {
    const response = await fetch(url, {
      headers: { 'X-Diglota-Request': '1' },
    });
    if (!response.ok) {
      let detail = '';
      try {
        const payload = await response.json();
        detail = payload?.detail || payload?.error || '';
      } catch { /* non-JSON error body */ }
      toast(detail || response.statusText || `Could not export lesson (HTTP ${response.status})`, 'err');
      return false;
    }
    const blob = await response.blob();
    const filename = extractDispositionFilename(
      response.headers?.get?.('content-disposition'),
      `${slug}.md`,
    );
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = objectUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    const revokeTimer = setTimeout(() => {
      try { URL.revokeObjectURL(objectUrl); } catch { /* ignore */ }
    }, 1000);
    if (typeof revokeTimer?.unref === 'function') revokeTimer.unref();
    toast('Exported lesson as .md');
    return true;
  } catch (err) {
    toast(err?.message || 'Could not export lesson', 'err');
    return false;
  }
}

export function openSharedLesson() {
  openModal('Open a shared lesson', `
    <p class="small muted" style="margin-top:0">Open a bilingual lesson file (<code>.md</code>) someone sent you, or paste its text below. You can preview what it teaches before adding it to your library.</p>
    <div class="field">
      <label for="share-file">Choose a lesson file</label>
      <input type="file" id="share-file" accept=".md,.markdown,text/markdown,text/plain">
    </div>
    <div class="field">
      <label for="share-paste">…or paste the lesson text</label>
      <textarea id="share-paste" rows="5" placeholder="Paste the shared lesson Markdown here…"></textarea>
      <p class="field-error" id="share-paste-error" role="alert" hidden></p>
    </div>
    <div class="row"><button type="button" class="btn primary" id="share-look">Preview lesson</button>
      <span class="small muted">Works completely offline.</span></div>
    <div id="share-report"></div>`);

  $('#share-file').addEventListener('change', (event) => {
    const chosen = event.target.files && event.target.files[0];
    if (!chosen) return;
    const reader = new FileReader();
    reader.onload = () => {
      const pasteInput = $('#share-paste');
      if (pasteInput) pasteInput.value = String(reader.result || '');
      clearFieldError(pasteInput, $('#share-paste-error'));
    };
    reader.onerror = () => toast('Could not read that file', 'err');
    reader.readAsText(chosen);
  });
  $('#share-look').addEventListener('click', lookAtShared);
}

async function lookAtShared() {
  const pasteInput = $('#share-paste');
  const text = pasteInput ? pasteInput.value : '';
  const host = $('#share-report');
  if (!text.trim()) {
    setFieldError(pasteInput, $('#share-paste-error'), 'Choose a file or paste a lesson first.');
    return;
  }
  clearFieldError(pasteInput, $('#share-paste-error'));
  host.innerHTML = '<div class="empty"><span class="spinner" aria-hidden="true"></span><span class="sr-only">Inspecting shared lesson…</span></div>';
  announce('Inspecting shared lesson…', { politeness: 'polite' });
  try {
    const report = await api('/api/transfer/inspect', { method: 'POST', body: { text } });
    host.innerHTML = shareReport(report);
    const title = report?.title ? String(report.title).trim() : '';
    announce(title ? `Shared lesson preview ready: ${title}.` : 'Shared lesson preview ready.', { politeness: 'polite' });
    const acceptSwitch = $('#share-accept-switch');
    if (acceptSwitch) {
      acceptSwitch.addEventListener('click', () => {
        if (isAriaDisabled(acceptSwitch)) return;
        acceptShared(text, {
          button: acceptSwitch,
          switchToPair: report.language_pair || null,
        });
      });
    }
    const accept = $('#share-accept');
    if (accept) {
      accept.addEventListener('click', () => {
        if (isAriaDisabled(accept)) return;
        acceptShared(text, { button: accept });
      });
    }
  } catch (err) {
    const message = err.message || 'This file could not be read as a lesson.';
    host.innerHTML = `<div class="panel"><h3>Not a ready-made lesson</h3>
      <p class="panel-sub">${escapeHtml(message)}</p>
      <p class="small muted">Use <strong>+ Weave</strong> to turn a plain article, text file, or EPUB into a new bilingual lesson.</p></div>`;
    announce(`Not a ready-made lesson: ${message}`, { politeness: 'assertive' });
  }
}

function buildShareProvenance(share) {
  const parts = [];
  if (share.creator) parts.push(`shared by <strong>${escapeHtml(share.creator)}</strong>`);
  if (share.created) parts.push(`on ${escapeHtml(share.created)}`);
  if (share.origin) parts.push(escapeHtml(share.origin));
  return parts.length ? `${parts.join(' ')}.` : 'Ready to add to your library.';
}

export function buildShareWarnings(report, { isCrossPair, lessonPairName, activePair }) {
  const warnings = [];
  if (isCrossPair) {
    warnings.push(`<div class="import-lang-mismatch"><span>This lesson is for <strong>${escapeHtml(lessonPairName)}</strong>, while your active pair is <strong>${escapeHtml(pairLabel(activePair))}</strong>. Import &amp; switch so it appears in your library immediately.</span></div>`);
  }
  if (report.intact === false) {
    warnings.push('<div class="share-warning">This lesson was edited after export. You can still read and import it normally.</div>');
  }
  if (report.duplicate) {
    warnings.push(`<div class="panel duplicate">
      <h3>Already in your library</h3>
      <p class="panel-sub">Matches <a href="#/read/${encodeURIComponent(report.duplicate.slug)}">${escapeHtml(report.duplicate.title)}</a>.
      Importing will add a second copy.</p></div>`);
  }
  return warnings.join('');
}

export function buildShareTeachesHtml(teaches, lessonPair = null) {
  if (!teaches.length) return '';
  const pair = lessonPair || getLanguagePair();
  const attrs = targetTextAttrs(pair);
  const chips = teaches.slice(0, 14)
    .map((t) => `<span class="chip"><span ${attrs}>${escapeHtml(t.es)}</span>${t.en ? ` <span class="muted">${escapeHtml(t.en)}</span>` : ''}</span>`)
    .join('');
  return `<div class="share-teaches"><div class="small muted">Focus vocabulary</div><div class="row">${chips}</div></div>`;
}

function buildShareFactsHtml(report, stats, lessonPairName, langLabel) {
  const percent = Math.round((stats.target_ratio ?? stats.spanish_ratio ?? 0) * 100);
  return `<div class="share-facts">
    ${lessonPairName ? `<span>${escapeHtml(lessonPairName)}</span>` : ''}
    <span>${stats.words || 0} words</span>
    <span>${percent}% ${escapeHtml(langLabel)}</span>
    <span>${stats.paragraphs || 0} paragraphs</span>
    ${report.level ? `<span>level ${escapeHtml(report.level)}</span>` : ''}
    ${report.anchor_count ? `<span>${report.anchor_count} vocabulary notes</span>` : ''}
    ${report.grammar_count ? `<span>${report.grammar_count} grammar notes</span>` : ''}
  </div>`;
}

export function shareReport(report) {
  if (!report.ok) {
    return `<div class="panel"><h3>Not a ready-made lesson</h3>
      <p class="panel-sub">${escapeHtml(report.error || 'This file could not be read as a lesson.')}</p>
      <p class="small muted">Use <strong>+ Weave</strong> to turn a plain article, text file, or EPUB into a new bilingual lesson.</p></div>`;
  }

  const stats = report.stats || {};
  const known = report.known || {};
  const lessonPairId = report.language_pair || null;
  const lessonPair = lessonPairId
    ? (findPairById(lessonPairId) || resolveLanguagePair(lessonPairId, { fallback: null }))
    : null;
  const langLabel = lessonPair?.target?.name || targetName();
  const lessonPairName = lessonPair ? pairLabel(lessonPair) : (lessonPairId || '');
  const activePair = getLanguagePair();
  const isCrossPair = Boolean(lessonPairId && lessonPairId !== activePair.id);
  const safeReportUrl = safeHttpUrl(report.url);

  const taught = known.total
    ? `<p class="panel-sub">Of the <strong>${known.total}</strong> focus phrases here,
        <strong>${known.known || 0}</strong> are already in your deck
        (${Math.round((known.ratio || 0) * 100)}%).</p>`
    : '';
  const actionsHtml = isCrossPair
    ? `<button type="button" class="btn primary" id="share-accept-switch">Import &amp; switch to ${escapeHtml(lessonPairName)}</button>
       <button type="button" class="btn" id="share-accept">Add without switching</button>`
    : '<button type="button" class="btn primary" id="share-accept">Add to library</button>';
  const authorHtml = report.author
    ? `<p class="small muted">By ${escapeHtml(report.author)}${safeReportUrl ? `, <a href="${escapeHtml(safeReportUrl)}" target="_blank" rel="noopener">original</a>` : ''}</p>`
    : '';

  return `<div class="panel share-panel">
    <h3>${escapeHtml(report.title || 'Untitled')}</h3>
    <p class="panel-sub">${buildShareProvenance(report.share || {})}</p>
    ${buildShareFactsHtml(report, stats, lessonPairName, langLabel)}
    ${authorHtml}
    ${report.preview ? `<p class="share-preview">${escapeHtml(report.preview)}</p>` : ''}
    ${buildShareTeachesHtml(report.teaches || [], lessonPair)}
    ${taught}
    ${buildShareWarnings(report, { isCrossPair, lessonPairName, activePair })}
    <div class="row share-actions">${actionsHtml}</div>
  </div>`;
}

export async function acceptShared(text, { button = null, switchToPair = null, siblingButtons = null } = {}) {
  const btn = button || $('#share-accept');
  if (isAriaDisabled(btn)) return;
  const containerButtons = btn?.closest?.('.share-actions')?.querySelectorAll?.('button');
  const buttons = Array.from(new Set([
    ...(Array.isArray(siblingButtons) ? siblingButtons : []),
    ...(containerButtons ? Array.from(containerButtons) : []),
    btn,
    $('#share-accept'),
    $('#share-accept-switch'),
  ].filter(Boolean)));
  if (buttons.some((item) => isAriaDisabled(item))) return;
  for (const item of buttons) setAriaDisabled(item, true, { busy: true });
  try {
    const result = await api('/api/transfer/import', { method: 'POST', body: { text } });
    if (switchToPair) await switchLanguagePair(switchToPair);
    closeModal();
    emitLibraryChanged();
    toast(`Added “${result.title}” to your library`, 'ok');
    location.hash = `#/read/${encodeURIComponent(result.slug)}`;
  } catch (err) {
    for (const item of buttons) setAriaDisabled(item, false, { busy: false });
    toast(err.message, 'err');
  }
}

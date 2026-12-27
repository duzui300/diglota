import { escapeHtml } from './dom.js';
import { pairLabel } from './language.js';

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

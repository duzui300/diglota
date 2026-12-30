import { escapeHtml } from '../lib/dom.js';
import { buildInlineAidData, renderInlineAidHtml } from '../lib/inline-aid.js';
import {
  accentChars,
  baseName,
  baseTextAttrs,
  contextTextAttrs,
  highlightIn,
  readingTextAttrs,
  targetName,
  targetTextAttrs,
} from '../lib/language.js';

export function subTabsHtml(active, { dueCount, savedCount } = {}) {
  const dueNum = Number(dueCount || 0);
  const dueBadge = ` <span class="sub-tab-count" id="sub-tab-due-count"${dueNum > 0 ? '' : ' hidden'}>${dueNum}</span>`;
  const savedBadge = savedCount != null
    ? ` <span class="sub-tab-count" id="sub-tab-saved-count">${Number(savedCount)}</span>`
    : '';
  return `<nav class="sub-tabs" aria-label="Study views">
    <a href="#/review"${active === 'review' ? ' aria-current="page"' : ''}
       class="sub-tab ${active === 'review' ? 'active' : ''}">Review${dueBadge}</a>
    <a href="#/cards"${active === 'cards' ? ' aria-current="page"' : ''}
       class="sub-tab ${active === 'cards' ? 'active' : ''}">Saved words${savedBadge}</a>
  </nav>`;
}

export function formatDuration(ms) {
  const totalSec = Math.max(1, Math.round(ms / 1000));
  if (totalSec < 60) return `${totalSec}s`;
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return secs ? `${mins}m ${secs}s` : `${mins}m`;
}

export function daysUntil(iso) {
  if (!iso) return null;
  const due = new Date(iso).getTime();
  if (Number.isNaN(due)) return null;
  return (due - Date.now()) / 86400000;
}

export function dueText(iso, stage) {
  if (stage === 'new') return { text: 'new', late: false };
  const days = daysUntil(iso);
  if (days === null) return { text: 'never reviewed', late: false };
  if (days < 0) return { text: days > -1 ? 'due now' : `${Math.round(-days)} days overdue`, late: true };
  if (days < 1) return { text: 'due today', late: false };
  if (days < 14) return { text: `in ${Math.round(days)} day${Math.round(days) === 1 ? '' : 's'}`, late: false };
  if (days < 60) return { text: `in ${Math.round(days / 7)} weeks`, late: false };
  return { text: `in ${Math.round(days / 30)} months`, late: false };
}

export function leechBadgeHtml(card) {
  return card.leech
    ? `<span class="chip leech" title="Missed ${escapeHtml(card.lapses)} times — re-read it in context">Needs practice</span>`
    : '';
}

export function aidChipsHtml(card, cls = 'card-aid-chip', ipaCls = 'card-aid-ipa') {
  return [
    card.reading ? `<span class="${cls}" ${readingTextAttrs(card.reading)}>${escapeHtml(card.reading)}</span>` : '',
    card.hanja ? `<span class="${cls}" lang="zh-Hant">${escapeHtml(card.hanja)}</span>` : '',
    card.ipa ? `<span class="${cls} ${ipaCls}">${escapeHtml(card.ipa)}</span>` : '',
  ].filter(Boolean).join('');
}

export function reviewEmptyHtml({ dueCount, savedCount, langLabel }) {
  const hasWords = savedCount !== 0 && (savedCount > 0 || dueCount > 0);
  const emptyTitle = hasWords ? 'All caught up' : 'No words saved yet';
  const emptyBody = hasWords
    ? 'Every saved word is scheduled for later. Come back when cards are due, or keep reading to add new ones.'
    : `Click any ${escapeHtml(langLabel)} word while reading to save it for spaced review.`;
  return `${subTabsHtml('review', { dueCount, savedCount })}
    <div class="empty">
      <h1>${emptyTitle}</h1>
      <p>${emptyBody}</p>
      <p style="margin-top:16px">
        <a class="btn primary" href="#/library">Read a lesson</a>
        <a class="btn ghost" href="#/cards">Browse saved words</a>
      </p>
    </div>`;
}

const VALID_REVIEW_AID_MODES = new Set(['off', 'hint', 'show']);

export function normalizeReviewAidMode(value) {
  const mode = String(value || '').trim().toLowerCase();
  return VALID_REVIEW_AID_MODES.has(mode) ? mode : 'hint';
}

export function reviewShellHtml({
  dueCount, savedCount, langLabel, reviewMode, reviewAutoAudio, reviewAidMode = 'hint', queueLength,
}) {
  const aidMode = normalizeReviewAidMode(reviewAidMode);
  return `${subTabsHtml('review', { dueCount, savedCount })}
    <h1 class="sr-only">Review</h1>
    <div class="review-stage">
      <div class="row review-header" style="margin-bottom:14px">
        <div class="segmented" role="group" aria-label="Review mode">
          <button type="button" data-mode="recognise" class="${reviewMode === 'recognise' ? 'active' : ''}"
            aria-pressed="${reviewMode === 'recognise' ? 'true' : 'false'}"
            title="See the ${escapeHtml(langLabel)}, recall the meaning">Recognise</button>
          <button type="button" data-mode="produce" class="${reviewMode === 'produce' ? 'active' : ''}"
            aria-pressed="${reviewMode === 'produce' ? 'true' : 'false'}"
            title="Recall and type the ${escapeHtml(langLabel)} word">Produce</button>
        </div>
        <div class="segmented" role="group" aria-label="Reading aids" id="review-aid-mode">
          <button type="button" data-aid-mode="off" class="${aidMode === 'off' ? 'active' : ''}"
            aria-pressed="${aidMode === 'off' ? 'true' : 'false'}"
            title="Hide reading aids on the card front">Off</button>
          <button type="button" data-aid-mode="hint" class="${aidMode === 'hint' ? 'active' : ''}"
            aria-pressed="${aidMode === 'hint' ? 'true' : 'false'}"
            title="Show reading aids behind a hint button">Hint</button>
          <button type="button" data-aid-mode="show" class="${aidMode === 'show' ? 'active' : ''}"
            aria-pressed="${aidMode === 'show' ? 'true' : 'false'}"
            title="Always show reading aids on the card front">Show</button>
        </div>
        <label class="toggle review-auto-audio" title="Speak each word automatically">
          <input type="checkbox" id="review-auto-audio" ${reviewAutoAudio ? 'checked' : ''}>
          <span>Auto-play</span>
        </label>
        <span class="chip practice-mode" id="review-practice-badge" hidden title="Practice ratings do not affect your spaced repetition schedule">Practice mode</span>
        <span class="spacer"></span>
        <button type="button" class="btn ghost sm" id="review-undo" hidden title="Undo last rating (Z)">
          Undo <kbd class="kbd">Z</kbd>
        </button>
        <span class="small muted" id="review-count">${queueLength} left</span>
      </div>
      <div id="review-stage"></div>
    </div>
    <section class="page-adjunct review-adjunct">
      <div class="adjunct-lead">
        <h2>How spaced review works</h2>
        <p>Spaced review schedules each word right before you would forget it. Recalling a word
        stretches its interval; missing one brings it back in this session.</p>
      </div>
      <div class="stage-ladder">
        <div class="stage-step"><span class="name">New</span><span class="when">not yet reviewed</span></div>
        <div class="stage-step"><span class="name">Learning</span><span class="when">back within a day</span></div>
        <div class="stage-step"><span class="name">Young</span><span class="when">under three weeks</span></div>
        <div class="stage-step"><span class="name">Mature</span><span class="when">three weeks or more</span></div>
      </div>
    </section>`;
}

export function reviewSummaryHtml({ reviewed, accuracy, elapsed, missed, practice, remaining = 0 }) {
  const heading = practice ? 'Practice complete' : 'Session complete';
  const remainingCount = Math.max(0, Number(remaining || 0));
  const continueBtnHtml = remainingCount > 0
    ? `<button type="button" class="btn primary" id="review-continue">Review more (${remainingCount} remaining)</button>`
    : '';
  const libraryBtnClass = remainingCount > 0 ? 'btn ghost' : 'btn primary';
  const missedHtml = missed.length ? `
    <div class="review-missed">
      <div class="review-missed-head">
        <h3>Missed words (${missed.length})</h3>
        <button type="button" class="btn primary sm" id="review-practice-missed">Practice missed words</button>
      </div>
      <ul class="review-missed-list">
        ${missed.map((card) => `<li>
          <button type="button" class="btn-link es" ${targetTextAttrs()} data-hear="${escapeHtml(card.term)}">${renderInlineAidHtml(card.term)}</button>
          <span class="muted" ${baseTextAttrs()}>${escapeHtml(card.gloss || 'no gloss')}</span>
        </li>`).join('')}
      </ul>
    </div>` : '<p class="muted small">Clean sweep — no missed cards this session.</p>';

  return `<div class="review-summary">
    <h2>${heading}</h2>
    ${practice ? '<p class="small muted" style="margin:-10px 0 16px">Practice drill only — your spaced repetition schedule was not changed.</p>' : ''}
    <div class="review-summary-stats">
      <div class="summary-stat"><span class="k">Reviewed</span><span class="v">${reviewed}</span></div>
      <div class="summary-stat"><span class="k">Accuracy</span><span class="v">${accuracy}%</span></div>
      <div class="summary-stat"><span class="k">Time</span><span class="v">${escapeHtml(elapsed)}</span></div>
    </div>
    ${missedHtml}
    <div class="row review-summary-actions">
      ${continueBtnHtml}
      <a class="${libraryBtnClass}" href="#/library">Back to library</a>
      <a class="btn ghost" href="#/cards">Saved words</a>
      <a class="btn ghost" href="#/stats">See progress</a>
    </div>
  </div>`;
}

export function cardsShellHtml({ dueCount, savedCount, query }) {
  return `${subTabsHtml('cards', { dueCount, savedCount })}
    <div class="page-head cards-head">
      <div>
        <h1>Saved words</h1>
        <p class="muted" id="cards-summary" role="status" aria-live="polite"></p>
      </div>
      <div class="row"><a class="btn ghost sm" href="/api/export.csv">Export for Anki</a></div>
    </div>
    <div class="cards-tools">
      <label class="sr-only" for="cards-search">Search saved words</label>
      <input type="search" id="cards-search" dir="auto" placeholder="Search ${escapeHtml(targetName())}, ${escapeHtml(baseName())}, context sentence, or article"
             value="${escapeHtml(query)}">
      <div class="chips" id="cards-stages" role="group" aria-label="Filter by stage"></div>
      <label class="cards-sort">Order
        <select id="cards-sort">
          <option value="recent">recently saved</option>
          <option value="alpha">A–Z</option>
          <option value="due">due first</option>
          <option value="stuck">needs practice</option>
        </select>
      </label>
    </div>
    <div id="cards-list"><div class="empty" role="status"><span class="spinner" aria-hidden="true"></span><span class="sr-only">Loading saved words…</span></div></div>`;
}

function renderDiacriticBar() {
  const chars = accentChars();
  if (!chars.length) return '';
  return `<div class="diacritic-bar" role="group" aria-label="Insert accented character">
    ${chars.map((ch) => `<button type="button" class="diacritic-btn" data-char="${escapeHtml(ch)}"
      title="Insert ${escapeHtml(ch)} (Shift for uppercase)">${escapeHtml(ch)}</button>`).join('')}
  </div>`;
}

export function renderClozeSentenceHtml(sentence, filled = null) {
  const raw = String(sentence ?? '');
  const marker = '_____';
  const idx = raw.indexOf(marker);
  if (idx === -1) return renderInlineAidHtml(raw);
  const before = renderInlineAidHtml(raw.slice(0, idx));
  const after = renderInlineAidHtml(raw.slice(idx + marker.length));
  const blankHtml = filled
    ? `<span class="blank is-filled">${renderInlineAidHtml(filled)}</span>`
    : '<span class="blank">_____</span>';
  return `${before}${blankHtml}${after}`;
}

function buildProducePromptHtml(card, blank, langLabel, reviewAidMode = 'hint') {
  const mode = normalizeReviewAidMode(reviewAidMode);
  const contextHearBtn = card.context
    ? '<button type="button" class="btn ghost xs card-context-hear" id="card-context-hear" hidden title="Hear context sentence">Hear sentence</button>'
    : '';
  if (blank) {
    const wanted = blank.kind === 'phrase' ? 'the whole phrase' : `the missing ${card.pos || 'word'}`;
    const hasInlineMarks = Boolean(blank.sentence && buildInlineAidData(blank.sentence));
    const hintBtnHtml = mode === 'hint' && hasInlineMarks
      ? '<div class="card-aid-hint-wrap"><button type="button" class="btn ghost xs card-aid-hint-btn" id="card-aid-hint-btn" aria-expanded="false">Show reading hint</button></div>'
      : '';
    return `<div class="context-row produce-context-row"><div class="cloze-sentence" id="produce-prompt" ${contextTextAttrs()}>${renderClozeSentenceHtml(blank.sentence)}</div>${contextHearBtn}</div>
      ${hintBtnHtml}
      <div class="small muted" style="margin-top:10px">Type ${escapeHtml(wanted)}</div>`;
  }
  return `<div class="context-row produce-context-row"><div class="produce-prompt" id="produce-prompt">Type the ${escapeHtml(langLabel)} ${escapeHtml(card.pos || 'word')}${card.gloss ? '' : ' for <strong>this card</strong>'}</div>${contextHearBtn}</div>
    ${card.note ? '<div class="small muted" style="margin-top:6px">Hint available after checking</div>' : ''}`;
}

function recogniseHintHtml(card, reviewAidMode = 'hint', { hasInlineMarks = false } = {}) {
  const mode = normalizeReviewAidMode(reviewAidMode);
  if (mode === 'off') return '';
  const hintBits = aidChipsHtml(card);
  if (mode === 'show') {
    return hintBits ? `<div class="card-aids">${hintBits}</div>` : '';
  }
  if (!hintBits && !hasInlineMarks) return '';
  if (!hintBits) {
    return `<div class="card-aid-hint-wrap">
    <button type="button" class="btn ghost xs card-aid-hint-btn" id="card-aid-hint-btn" aria-expanded="false">Show reading hint</button></div>`;
  }
  return `<div class="card-aid-hint-wrap">
    <button type="button" class="btn ghost xs card-aid-hint-btn" id="card-aid-hint-btn" aria-expanded="false" aria-controls="card-aid-hint">Show reading hint</button>
    <div class="card-aid-hint" id="card-aid-hint" hidden>${hintBits}</div></div>`;
}

function highlightCardContext(card) {
  if (!card?.context) return '';
  const unhighlighted = renderInlineAidHtml(card.context);
  const byTerm = highlightIn(card.context, card.term);
  if (byTerm !== unhighlighted) return byTerm;
  if (card.lemma && card.lemma !== card.term) {
    return highlightIn(card.context, card.lemma);
  }
  return byTerm;
}

function buildRecognisePromptHtml(card, reviewAidMode = 'hint') {
  const context = highlightCardContext(card);
  const hasInlineMarks = Boolean(
    buildInlineAidData(card?.term) || (card?.context && buildInlineAidData(card.context)),
  );
  return `<div class="prompt" ${targetTextAttrs()}>${renderInlineAidHtml(card.term)}</div>
    ${recogniseHintHtml(card, reviewAidMode, { hasInlineMarks })}
    ${card.pos ? `<div class="small muted" style="margin-top:6px">${escapeHtml(card.pos)}</div>` : ''}
    ${context ? `<div class="context-row"><div class="context" ${contextTextAttrs()}>${context}</div>
      <button type="button" class="btn ghost xs card-context-hear" id="card-context-hear" aria-label="Hear context sentence" title="Hear context sentence">Hear</button></div>` : ''}`;
}

export function buildCardStageHtml(card, { isProduce, blank, langLabel, index, total, reviewAidMode = 'hint' }) {
  const aidMode = normalizeReviewAidMode(reviewAidMode);
  const promptHtml = isProduce
    ? buildProducePromptHtml(card, blank, langLabel, aidMode)
    : buildRecognisePromptHtml(card, aidMode);
  const relearningBadge = card._relearning
    ? '<span class="chip relearning" title="Missed earlier in this session">Relearning</span>'
    : '';
  const sourceLink = card.article_slug
    ? `<a class="card-source" href="#/read/${encodeURIComponent(card.article_slug)}" title="Re-read in source article">From article ↗</a>`
    : '';
  const meaningHintHtml = isProduce && card.gloss
    ? `<div class="produce-meaning-hint" id="produce-meaning-hint"><span class="produce-meaning-label">Meaning</span><span class="produce-meaning-text" ${baseTextAttrs()}>${escapeHtml(card.gloss)}</span></div>`
    : '';
  const shortcutLineHtml = isProduce
    ? '<span><kbd class="kbd">Enter</kbd> check</span><span><kbd class="kbd">1</kbd>–<kbd class="kbd">4</kbd> rate</span><span><kbd class="kbd">Alt+S</kbd> hear</span><span><kbd class="kbd">Z</kbd> undo</span>'
    : '<span><kbd class="kbd">Space</kbd> reveal</span><span><kbd class="kbd">1</kbd>–<kbd class="kbd">4</kbd> rate</span><span><kbd class="kbd">S</kbd> hear</span><span><kbd class="kbd">Z</kbd> undo</span>';
  const controlsHtml = isProduce
    ? `<div class="cloze-input">
        <label class="sr-only" for="cloze-answer">Type your answer in ${escapeHtml(langLabel)}</label>
        <input type="text" id="cloze-answer" ${targetTextAttrs()} autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Type in ${escapeHtml(langLabel)}">
        <button type="button" class="btn primary sm" id="cloze-check">Check</button>
      </div>
      ${renderDiacriticBar()}
      <div class="card-reveal-wrap"><button type="button" class="btn ghost sm" id="review-reveal">Show answer</button></div>`
    : '<div class="card-reveal-wrap"><button type="button" class="btn primary" id="review-reveal">Show answer <kbd class="kbd">Space</kbd></button></div>';

  return `<div class="row card-meta-row" style="margin-bottom:12px">
      <span class="small muted">${index + 1} of ${total}</span>
      ${sourceLink}<span class="spacer"></span>${relearningBadge}${leechBadgeHtml(card)}
      <span class="chip">${escapeHtml(card.stage)}</span>
    </div>
    <div class="card-face ${isProduce ? '' : 'is-clickable'}" id="card-face" data-review-aid-mode="${aidMode}" data-review-aid-hint="closed" data-review-revealed="false">
      <div class="card-face-tools">
        <button type="button" class="btn ghost sm card-hear" id="card-hear"
                title="${isProduce ? 'Hear pronunciation hint (Alt+S)' : 'Hear pronunciation (S)'}">
          Hear <kbd class="kbd">${isProduce ? 'Alt+S' : 'S'}</kbd>
        </button>
      </div>
      ${promptHtml}${meaningHintHtml}${controlsHtml}
      <div id="card-answer" role="status" aria-live="polite" tabindex="-1"></div>
    </div>
    <div id="card-grades"></div>
    <p class="shortcut-line small muted">${shortcutLineHtml}</p>`;
}

export function cardAidsAnswerHtml(card) {
  const chips = aidChipsHtml(card);
  const row = chips ? `<div class="card-aids">${chips}</div>` : '';
  const pronNote = card.pronunciation_note ? `<div class="card-pron-note">${escapeHtml(card.pronunciation_note)}</div>` : '';
  return `${row}${pronNote}`;
}

export function reviewGradesHtml(card, practice) {
  const order = [['again', 'Again', '1'], ['hard', 'Hard', '2'], ['good', 'Good', '3'], ['easy', 'Easy', '4']];
  const preview = practice ? {} : (card.preview || {});
  return `<div class="grades">${order.map(([key, label, num]) => `
    <button type="button" data-rating="${escapeHtml(key)}">
      <span class="grade-top"><kbd class="kbd">${num}</kbd><span class="label">${escapeHtml(label)}</span></span>
      ${practice ? '' : `<span class="when">${escapeHtml(preview[key] || preview[num] || '')}</span>`}
    </button>`).join('')}</div>`;
}

import { $, $$, announce, escapeHtml, isImeComposing, syncToggleGroup } from '../lib/dom.js';
import { isAriaDisabled, setAriaDisabled } from '../lib/busy-action.js';
import { toast } from '../lib/toast.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { createRouteFetchGuard } from '../lib/route-fetch.js';
import { prefs, refreshDuePill, setActiveTab, statusInfo, store } from '../lib/state.js';
import { cancelSpeech, speak, speakBilingualText } from '../lib/speech.js';
import {
  baseTextAttrs, blankOut, dictionaryForm, setContextTextAttrs, targetName, targetTextAttrs,
} from '../lib/language.js';
import { buildInlineAidData } from '../lib/inline-aid.js';
import { hasOpenOverlay } from '../lib/focus.js';
import {
  buildCardStageHtml, cardAidsAnswerHtml, formatDuration, normalizeReviewAidMode,
  renderClozeSentenceHtml, reviewEmptyHtml, reviewGradesHtml, reviewShellHtml, reviewSummaryHtml,
} from './study-tabs.js';
import { evaluateProduceAnswer, normalizeProduceAnswer } from './review/produce-grading.js';
import {
  applyGradeTransition,
  applyUndoTransition,
  buildSummaryMetrics,
  createPracticeMissedSession,
  createSession,
  finalizePendingRequeue as finalizeSessionRequeue,
  getCurrentCard,
  getRemainingCount,
  isSessionComplete,
  remainingDueCount,
} from './review/session-state.js';

// Saved Words (#/cards) delegated to ./cards.js:
// preserves armed "Confirm remove" feedback, visibleCards() focus recovery,
// and #cards-prev / #cards-search fallback focus targets.
export { openCardsWithQuery, viewCards } from './cards.js';
export { evaluateProduceAnswer, normalizeProduceAnswer };

let reviewMode = store.get('reviewMode', 'recognise');
let reviewAutoAudio = Boolean(store.get('reviewAutoAudio', false));
let reviewAidMode = normalizeReviewAidMode(store.get('reviewAidMode', 'hint'));
let renderGeneration = 0;
const reviewFetch = createRouteFetchGuard();
let session = createSession([]);
let requeueTimer = null;
let activeProduceCloze = null;

function inferBlankSurface(context, blankedSentence) {
  const full = String(context ?? '');
  const blanked = String(blankedSentence ?? '');
  const marker = '_____';
  const idx = blanked.indexOf(marker);
  if (!full || idx === -1) return null;
  const prefix = blanked.slice(0, idx);
  const suffix = blanked.slice(idx + marker.length);
  if (full.startsWith(prefix) && full.endsWith(suffix) && full.length >= prefix.length + suffix.length) {
    const extracted = full.slice(prefix.length, full.length - suffix.length).trim();
    if (extracted) return extracted;
  }
  return null;
}

function clearRequeueTimer() {
  if (requeueTimer !== null) {
    clearTimeout(requeueTimer);
    requeueTimer = null;
  }
}

function finalizePendingRequeue() {
  if (session.phase !== 'requeue_pause') return false;
  clearRequeueTimer();
  return finalizeSessionRequeue(session);
}

export const isReviewRevealed = () => session.revealed;
export const currentReviewCard = () => getCurrentCard(session);
export const currentReviewPhase = () => session.phase;

const INTERACTIVE_SPACE_SELECTOR = [
  'button',
  'a',
  'summary',
  '[role="button"]',
  '[role="tab"]',
  '[role="link"]',
  '[role="menuitem"]',
  '[role="checkbox"]',
  '[role="radio"]',
  '[role="switch"]',
  '[role="option"]',
].join(', ');

function isInteractiveSpaceTarget(target) {
  if (!target || typeof target.closest !== 'function') return false;
  return Boolean(target.closest(INTERACTIVE_SPACE_SELECTOR));
}

function onReviewKeydown(event) {
  if (!prefs.shortcutsEnabled || hasOpenOverlay()) return;

  if (event.altKey && !event.ctrlKey && !event.metaKey
    && (event.key.toLowerCase() === 's' || event.code === 'KeyS')) {
    const card = currentReviewCard();
    if (card) {
      event.preventDefault();
      speak(card.term, 'target');
    }
    return;
  }

  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(event.target?.tagName || '')
    || Boolean(event.target && event.target.isContentEditable);
  if (typing || event.ctrlKey || event.metaKey || event.altKey) return;

  if (event.key === ' ') {
    if (!isInteractiveSpaceTarget(event.target) && !isReviewRevealed() && currentReviewCard()) {
      event.preventDefault();
      revealCard();
    }
    return;
  }
  if (['1', '2', '3', '4'].includes(event.key) && isReviewRevealed()) {
    event.preventDefault();
    gradeCard(['again', 'hard', 'good', 'easy'][+event.key - 1]);
    return;
  }
  if (event.key.toLowerCase() === 's') {
    const card = currentReviewCard();
    if (card) speak(card.term);
    return;
  }
  if (event.key.toLowerCase() === 'z') {
    event.preventDefault();
    undoLastReview();
  }
}

function updateHeaderControls() {
  const submitting = session.phase === 'submitting';
  const undoBtn = $('#review-undo');
  if (undoBtn) {
    undoBtn.hidden = !session.lastAction;
    setAriaDisabled(undoBtn, submitting, { busy: submitting });
  }
  $$('#card-grades button').forEach((btn) => setAriaDisabled(btn, submitting, { busy: submitting }));
  const practiceBadge = $('#review-practice-badge');
  if (practiceBadge) practiceBadge.hidden = !session.practice;
  const countEl = $('#review-count');
  if (countEl) {
    countEl.textContent = `${getRemainingCount(session)} left`;
  }
}

export async function viewReview() {
  setActiveTab('review');
  $('#reader-bar').hidden = true;
  const view = $('#view');
  view.className = 'view';
  view.innerHTML = '<div class="empty" role="status"><span class="spinner" aria-hidden="true"></span><span class="sr-only">Loading review…</span></div>';
  announce('Loading review…');

  const result = await reviewFetch.run(
    ({ signal }) => api('/api/review', signal ? { signal } : {}),
    {
      busyEl: view,
      registerCleanup: true,
      onCleanup: () => {
        document.removeEventListener?.('keydown', onReviewKeydown);
        renderGeneration += 1;
        activeProduceCloze = null;
        clearRequeueTimer();
        cancelSpeech();
      },
    },
  );
  if (result.aborted) return;
  const data = result.value;

  session = createSession(data.cards || []);
  const langLabel = targetName();
  const savedCount = data.total_words ?? statusInfo?.words ?? null;
  const dueCount = Number(data.due || 0) + Number(data.new_ready || 0);

  if (!session.queue.length) {
    view.innerHTML = reviewEmptyHtml({ dueCount, savedCount, langLabel });
    return;
  }

  view.innerHTML = reviewShellHtml({
    dueCount, savedCount, langLabel, reviewMode, reviewAutoAudio, reviewAidMode, queueLength: session.queue.length,
  });

  $$('[data-mode]', view).forEach((button) => button.addEventListener('click', () => {
    if (session.phase === 'submitting') return;
    reviewMode = button.dataset.mode;
    store.set('reviewMode', reviewMode);
    syncToggleGroup($$('[data-mode]', view), (b) => b.dataset.mode === reviewMode);
    finalizePendingRequeue();
    renderCard({ focusPrimary: true });
  }));
  $$('[data-aid-mode]', view).forEach((button) => button.addEventListener('click', () => {
    reviewAidMode = normalizeReviewAidMode(button.dataset.aidMode);
    store.set('reviewAidMode', reviewAidMode);
    syncToggleGroup($$('[data-aid-mode]', view), (b) => b.dataset.aidMode === reviewAidMode);
    if (!session.revealed && session.phase === 'idle') {
      if (reviewMode === 'produce') syncProduceAidMode();
      else renderCard();
    }
  }));
  $('#review-auto-audio').addEventListener('change', (event) => {
    reviewAutoAudio = event.target.checked;
    store.set('reviewAutoAudio', reviewAutoAudio);
  });
  const undoBtn = $('#review-undo');
  undoBtn.addEventListener('click', () => {
    if (isAriaDisabled(undoBtn)) return;
    undoLastReview();
  });

  document.addEventListener?.('keydown', onReviewKeydown);
  renderCard({ passiveAutoAudio: true });
}

function wireSummaryActions(stage, missed) {
  $$('[data-hear]', stage).forEach((btn) => btn.addEventListener('click', () => speak(btn.dataset.hear)));
  $('#review-practice-missed', stage)?.addEventListener('click', () => {
    session = createPracticeMissedSession(missed);
    renderCard({ focusPrimary: true });
  });
  $('#review-continue', stage)?.addEventListener('click', () => {
    viewReview();
  });
}

function renderSummary(stage, { generation = renderGeneration, focusPrimary = false } = {}) {
  const metrics = buildSummaryMetrics(session, { status: statusInfo });
  const elapsed = formatDuration(metrics.elapsedMs);
  const paintSummary = (remaining, { shouldFocus = false } = {}) => {
    stage.innerHTML = reviewSummaryHtml({
      reviewed: metrics.reviewed,
      accuracy: metrics.accuracy,
      elapsed,
      missed: metrics.missed,
      practice: metrics.practice,
      remaining,
    });
    wireSummaryActions(stage, metrics.missed);
    if (shouldFocus) {
      const nextAction = $('#review-continue', stage)
        || $('#review-practice-missed', stage)
        || $('.review-summary a, .review-summary button', stage);
      if (nextAction && typeof nextAction.focus === 'function') nextAction.focus();
    }
  };

  paintSummary(metrics.remaining, { shouldFocus: focusPrimary });
  updateHeaderControls();
  refreshDuePill().then((status) => {
    if (generation !== renderGeneration || !status) return;
    const liveRemaining = remainingDueCount(status);
    if (liveRemaining === metrics.remaining) return;
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    const activeInStage = Boolean(activeEl && typeof stage.contains === 'function' && stage.contains(activeEl));
    const activeId = activeInStage ? (activeEl.id || '') : '';
    const activeHear = activeInStage ? (activeEl.dataset?.hear || '') : '';
    paintSummary(liveRemaining, { shouldFocus: false });
    if (activeInStage) {
      const sameEl = (activeId && $(`#${activeId}`, stage))
        || (activeHear && $$('[data-hear]', stage).find((btn) => btn.dataset?.hear === activeHear))
        || $('#review-continue', stage)
        || $('#review-practice-missed', stage)
        || $('.review-summary a, .review-summary button', stage);
      if (sameEl && typeof sameEl.focus === 'function') sameEl.focus();
    }
  });
}

function insertAtCursor(input, text) {
  if (!input || input.disabled) return;
  const start = input.selectionStart ?? input.value.length;
  const end = input.selectionEnd ?? input.value.length;
  input.value = `${input.value.slice(0, start)}${text}${input.value.slice(end)}`;
  const caret = start + text.length;
  input.focus();
  input.setSelectionRange(caret, caret);
}

function upgradeClozeFromTutor(card, generation) {
  if (!card.context) return;
  if (statusInfo?.llm?.ready === false) return;
  api('/api/review/cloze', {
    method: 'POST',
    body: { word: card.term, sentence: card.context },
  }).then((res) => {
    if (generation !== renderGeneration || session.revealed) return;
    const input = $('#cloze-answer');
    if (input && (input.value.length > 0 || input.dataset.userTyped === '1')) return;
    if (!res?.sentence?.includes('_____')) return;
    const host = $('#produce-prompt');
    if (!host) return;
    const surface = typeof res.surface === 'string' && res.surface.trim()
      ? res.surface.trim()
      : inferBlankSurface(card.context, res.sentence);
    activeProduceCloze = { sentence: res.sentence, surface };
    host.className = 'cloze-sentence';
    setContextTextAttrs(host);
    host.innerHTML = renderClozeSentenceHtml(res.sentence);
    syncProduceAidMode();
  }).catch((err) => {
    logWarn('review', 'Failed to upgrade cloze prompt from tutor', err);
  });
}

function wireProduceInteractions(stage, card, { blank, generation }) {
  const input = $('#cloze-answer');
  input.dataset.userTyped = '0';
  input.focus();
  const submit = () => checkCloze(card);
  $('#cloze-check').addEventListener('click', submit);
  input.addEventListener('input', () => {
    input.dataset.userTyped = '1';
  });
  input.addEventListener('keydown', (event) => {
    if (isImeComposing(event)) return;
    if (event.key === 'Enter') { event.preventDefault(); event.stopPropagation(); submit(); }
  });
  $$('.diacritic-btn', stage).forEach((btn) => {
    btn.addEventListener('mousedown', (event) => event.preventDefault());
    btn.addEventListener('click', (event) => {
      input.dataset.userTyped = '1';
      insertAtCursor(input, event.shiftKey ? btn.dataset.char.toUpperCase() : btn.dataset.char);
    });
  });
  if (!blank && card.context) upgradeClozeFromTutor(card, generation);
}

function wireAidHintButton() {
  const hintBtn = $('#card-aid-hint-btn');
  if (!hintBtn) return;
  const hintBox = $('#card-aid-hint');
  hintBtn.addEventListener('click', (event) => {
    event.stopPropagation();
    const face = $('#card-face');
    const currentlyOpen = hintBox ? !hintBox.hidden : face?.dataset?.reviewAidHint === 'open';
    const showing = !currentlyOpen;
    if (hintBox) hintBox.hidden = !showing;
    if (face?.dataset) face.dataset.reviewAidHint = showing ? 'open' : 'closed';
    hintBtn.setAttribute('aria-expanded', String(showing));
    hintBtn.textContent = showing ? 'Hide reading hint' : 'Show reading hint';
  });
}

function syncProduceAidMode() {
  const face = $('#card-face');
  if (!face || session.revealed) return;
  if (face.dataset) {
    face.dataset.reviewAidMode = reviewAidMode;
    face.dataset.reviewAidHint = 'closed';
  }
  const existingWrap = typeof face.querySelector === 'function' ? $('.card-aid-hint-wrap', face) : null;
  const sentence = activeProduceCloze?.sentence || '';
  const needsHintBtn = reviewAidMode === 'hint' && Boolean(sentence && buildInlineAidData(sentence));
  if (needsHintBtn) {
    if (!existingWrap) {
      const promptRow = typeof face.querySelector === 'function' ? $('.produce-context-row', face) : null;
      if (promptRow && typeof promptRow.insertAdjacentHTML === 'function') {
        promptRow.insertAdjacentHTML(
          'afterend',
          '<div class="card-aid-hint-wrap"><button type="button" class="btn ghost xs card-aid-hint-btn" id="card-aid-hint-btn" aria-expanded="false">Show reading hint</button></div>',
        );
        wireAidHintButton();
      }
    } else {
      const hintBtn = typeof existingWrap.querySelector === 'function' ? $('#card-aid-hint-btn', existingWrap) : null;
      if (hintBtn) {
        hintBtn.setAttribute('aria-expanded', 'false');
        hintBtn.textContent = 'Show reading hint';
      }
    }
  } else if (existingWrap && typeof existingWrap.remove === 'function') {
    existingWrap.remove();
  }
}

function wireCardInteractions(stage, card, { isProduce, blank, generation, focusPrimary, passiveAutoAudio = false }) {
  $('#card-hear').addEventListener('click', (event) => { event.stopPropagation(); speak(card.term, 'target'); });
  if (card.context) {
    $('#card-context-hear')?.addEventListener('click', (event) => {
      event.stopPropagation();
      speakBilingualText(card.context, { runs: card.context_runs, term: card.term, lemma: card.lemma });
    });
  }
  wireAidHintButton();
  const revealBtn = $('#review-reveal');
  revealBtn?.addEventListener('click', (event) => {
    event.stopPropagation();
    if (isProduce) revealProduceDirectly(card);
    else revealCard();
  });
  if (isProduce) {
    wireProduceInteractions(stage, card, { blank, generation });
    return;
  }
  $('#card-face').addEventListener('click', (event) => {
    if (session.revealed || event.target.closest('button, a, input, textarea, select, label')) return;
    revealCard();
  });
  if (focusPrimary && revealBtn && typeof revealBtn.focus === 'function') revealBtn.focus();
  if (reviewAutoAudio) {
    speak(card.term, { role: 'target', silentOnAutoplayBlock: passiveAutoAudio });
  }
}

function renderCard({ focusPrimary = false, passiveAutoAudio = false } = {}) {
  finalizePendingRequeue();
  cancelSpeech();
  const stage = $('#review-stage');
  if (!stage) return;
  renderGeneration += 1;
  const generation = renderGeneration;
  activeProduceCloze = null;

  if (isSessionComplete(session)) {
    session.revealed = false;
    renderSummary(stage, { generation, focusPrimary });
    return;
  }

  const card = getCurrentCard(session);
  session.revealed = false;
  session.shownAt = Date.now();
  updateHeaderControls();

  const isProduce = reviewMode === 'produce';
  const blank = isProduce && card.context
    ? (blankOut(card.context, card.term) || (card.lemma && card.lemma !== card.term ? blankOut(card.context, card.lemma) : null))
    : null;
  if (blank) {
    activeProduceCloze = { sentence: blank.sentence, surface: blank.surface || null };
  }
  stage.innerHTML = buildCardStageHtml(card, {
    isProduce, blank, langLabel: targetName(), index: session.index, total: session.queue.length, reviewAidMode,
  });
  wireCardInteractions(stage, card, { isProduce, blank, generation, focusPrimary, passiveAutoAudio });
}

function lockProduceControls() {
  const input = $('#cloze-answer');
  if (input) { input.blur(); input.disabled = true; }
  const checkBtn = $('#cloze-check');
  if (checkBtn) checkBtn.disabled = true;
  $('.card-reveal-wrap')?.remove();
}

function renderProduceAnswer(card, { matchHtml = '', typedAnswer = '' } = {}) {
  session.revealed = true;
  const face = $('#card-face');
  if (face?.dataset) face.dataset.reviewRevealed = 'true';
  const promptHost = $('#produce-prompt');
  if (promptHost && activeProduceCloze?.sentence?.includes('_____')) {
    const filled = activeProduceCloze.surface
      || inferBlankSurface(card.context, activeProduceCloze.sentence)
      || card.term
      || '';
    if (filled) {
      promptHost.innerHTML = renderClozeSentenceHtml(activeProduceCloze.sentence, filled);
    }
  }
  const contextHearBtn = $('#card-context-hear');
  if (contextHearBtn && card.context) {
    contextHearBtn.hidden = false;
  }
  const typedHtml = typedAnswer
    ? `<div class="review-typed small muted">You typed: <strong ${targetTextAttrs()}>${escapeHtml(typedAnswer)}</strong></div>`
    : '';
  $('#card-answer').innerHTML = `<div class="answer">
    ${matchHtml}
    <div class="gloss" ${targetTextAttrs()}>${escapeHtml(card.term)}</div>
    ${cardAidsAnswerHtml(card)}${dictionaryForm(card)}${typedHtml}
    <div class="note" ${baseTextAttrs()}>${escapeHtml(card.gloss || '')}${card.note ? ` (${escapeHtml(card.note)})` : ''}</div>
  </div>`;
  if (reviewAutoAudio) speak(card.term);
  renderGrades(card);
}

function revealProduceDirectly(card) {
  if (session.revealed) return;
  lockProduceControls();
  renderProduceAnswer(card);
}

function checkCloze(card) {
  const input = $('#cloze-answer');
  if (!input || input.disabled) return;
  const answer = input.value.trim();
  const expectedSurface = activeProduceCloze?.surface
    || (activeProduceCloze?.sentence ? inferBlankSurface(card.context, activeProduceCloze.sentence) : null);
  const verdict = evaluateProduceAnswer(answer, card, null, { expectedSurface });
  if (verdict.kind === 'empty') { toast('Write something first'); return; }
  lockProduceControls();

  const matchHtml = verdict.kind === 'exact'
    ? '<div class="review-match is-exact">Exact match</div>'
    : verdict.kind === 'reading'
      ? '<div class="review-match is-exact">Reading match</div>'
      : verdict.kind === 'close'
        ? '<div class="review-match is-close">Close — check accents or spelling</div>'
        : '<div class="review-match is-diff">Compare your answer below and rate yourself</div>';
  renderProduceAnswer(card, { matchHtml, typedAnswer: answer });
}

function renderGrades(card) {
  $('#card-grades').innerHTML = reviewGradesHtml(card, session.practice);
  $$('#card-grades button').forEach((button) =>
    button.addEventListener('click', () => {
      if (isAriaDisabled(button)) return;
      gradeCard(button.dataset.rating);
    }));
  const answerEl = $('#card-answer');
  if (answerEl && typeof answerEl.focus === 'function') {
    try {
      answerEl.focus({ preventScroll: true });
    } catch {
      answerEl.focus();
    }
  } else {
    $('#card-grades button')?.focus();
  }
}

export function revealCard() {
  if (session.revealed) return;
  const card = session.queue[session.index];
  if (!card) return;
  if (reviewMode === 'produce') {
    const input = $('#cloze-answer');
    if (input && !input.disabled && input.value.trim()) checkCloze(card);
    else revealProduceDirectly(card);
    return;
  }
  session.revealed = true;
  const face = $('#card-face');
  face?.classList.remove('is-clickable');
  if (face?.dataset) face.dataset.reviewRevealed = 'true';
  $('.card-reveal-wrap')?.remove();
  $('#card-answer').innerHTML = `<div class="answer">
    <div class="gloss" ${baseTextAttrs()}>${escapeHtml(card.gloss || 'no gloss')}</div>
    ${cardAidsAnswerHtml(card)}${dictionaryForm(card)}
    ${card.note ? `<div class="note" ${baseTextAttrs()}>${escapeHtml(card.note)}</div>` : ''}
  </div>`;
  renderGrades(card);
}

function scheduleSingleCardRequeue() {
  updateHeaderControls();
  const gradesHost = $('#card-grades');
  if (gradesHost) {
    const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
    const hadFocus = Boolean(
      activeEl && (activeEl === gradesHost || (typeof gradesHost.contains === 'function' && gradesHost.contains(activeEl))),
    );
    gradesHost.innerHTML = '<div class="review-requeue-notice">Missed — bringing this card back in a moment…</div>';
    if (typeof gradesHost.setAttribute === 'function') {
      gradesHost.setAttribute('tabindex', '-1');
    }
    if (hadFocus && typeof gradesHost.focus === 'function') {
      gradesHost.focus();
    }
  }
  announce('Missed — bringing this card back in a moment.');
  const pauseGen = renderGeneration;
  clearRequeueTimer();
  requeueTimer = setTimeout(() => {
    requeueTimer = null;
    if (pauseGen !== renderGeneration || session.phase !== 'requeue_pause') return;
    finalizeSessionRequeue(session);
    renderCard({ focusPrimary: true });
  }, 750);
}

export async function gradeCard(rating) {
  if (session.phase !== 'idle') return;
  if (!session.revealed) { revealCard(); return; }
  const card = getCurrentCard(session);
  if (!card) return;

  session.phase = 'submitting';
  updateHeaderControls();

  let response = null;
  if (!session.practice) {
    try {
      response = await api(`/api/review/${encodeURIComponent(card.card_id)}`, {
        method: 'POST',
        body: { rating, elapsed_ms: Date.now() - session.shownAt },
      });
    } catch (err) {
      session.phase = 'idle';
      updateHeaderControls();
      toast(err.message, 'err');
      return;
    }
    refreshDuePill();
  }

  const transition = applyGradeTransition(session, rating, response);
  if (transition.needsRequeuePause) {
    scheduleSingleCardRequeue();
    return;
  }
  renderCard({ focusPrimary: true });
}

export async function undoLastReview() {
  if (!session.lastAction || session.phase === 'submitting') return;
  const action = session.lastAction;
  const wasRequeuePause = session.phase === 'requeue_pause';
  clearRequeueTimer();
  session.phase = 'submitting';
  updateHeaderControls();

  let restored = null;
  if (!action.practice) {
    try {
      const res = await api('/api/review/undo', { method: 'POST', body: { review_id: action.reviewId } });
      restored = res?.card || null;
    } catch (err) {
      session.phase = 'idle';
      if (wasRequeuePause) {
        session.index += 1;
        renderCard({ focusPrimary: true });
      } else {
        updateHeaderControls();
      }
      toast(err.message, 'err');
      return;
    }
  }

  applyUndoTransition(session, action, restored);
  renderCard({ focusPrimary: true });
  if (!action.practice) refreshDuePill();
  toast(action.practice ? 'Undid last practice rating' : 'Undid last rating');
}

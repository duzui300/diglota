import { $, $$, announce, escapeHtml, syncToggleGroup } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { prefs, refreshDuePill, registerRouteCleanup, setActiveTab, statusInfo, store } from '../lib/state.js';
import { cancelSpeech, speak, speakBilingualText } from '../lib/speech.js';
import {
  blankOut, dictionaryForm, foldForCompare, getLanguagePair, setTargetLang, targetName, targetTextAttrs,
} from '../lib/language.js';
import { hasOpenOverlay } from '../lib/focus.js';
import {
  buildCardStageHtml, cardAidsAnswerHtml, formatDuration, normalizeReviewAidMode,
  reviewEmptyHtml, reviewGradesHtml, reviewShellHtml, reviewSummaryHtml,
} from './study-tabs.js';

// Saved Words (#/cards) delegated to ./cards.js:
// preserves armed "Confirm remove" feedback, visibleCards() focus recovery,
// and #cards-prev / #cards-search fallback focus targets.
export { openCardsWithQuery, viewCards } from './cards.js';

let reviewMode = store.get('reviewMode', 'recognise');
let reviewAutoAudio = Boolean(store.get('reviewAutoAudio', false));
let reviewAidMode = normalizeReviewAidMode(store.get('reviewAidMode', 'hint'));
let renderGeneration = 0;
let reviewAbortController = null;
let reviewFetchGen = 0;
let session = createSession([]);
let requeueTimer = null;

function createSession(cards, { practice = false } = {}) {
  return {
    queue: cards.map((card) => ({ ...card })), index: 0, revealed: false, shownAt: 0,
    startedAt: Date.now(), reviewedCount: 0, againCount: 0, missedMap: new Map(),
    lastAction: null, phase: 'idle', practice: Boolean(practice),
  };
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
  session.phase = 'idle';
  session.index += 1;
  return true;
}

export const isReviewRevealed = () => session.revealed;
export const currentReviewCard = () => session.queue[session.index] || null;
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
  const undoBtn = $('#review-undo');
  if (undoBtn) {
    undoBtn.hidden = !session.lastAction;
    undoBtn.disabled = session.phase === 'submitting';
  }
  const practiceBadge = $('#review-practice-badge');
  if (practiceBadge) practiceBadge.hidden = !session.practice;
  const countEl = $('#review-count');
  if (countEl) {
    countEl.textContent = `${Math.max(0, session.queue.length - session.index)} left`;
  }
}

export async function viewReview() {
  if (reviewAbortController) {
    try { reviewAbortController.abort(); } catch {}
    reviewAbortController = null;
  }
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  reviewAbortController = controller;
  const gen = ++reviewFetchGen;

  registerRouteCleanup(() => {
    if (reviewAbortController === controller) reviewAbortController = null;
    try { controller?.abort(); } catch {}
    reviewFetchGen += 1;
    document.removeEventListener?.('keydown', onReviewKeydown);
    renderGeneration += 1;
    clearRequeueTimer();
    cancelSpeech();
  });

  setActiveTab('review');
  $('#reader-bar').hidden = true;
  const view = $('#view');
  view.className = 'view';
  view.setAttribute('aria-busy', 'true');
  view.innerHTML = '<div class="empty" role="status"><span class="spinner" aria-hidden="true"></span><span class="sr-only">Loading review…</span></div>';
  announce('Loading review…');

  let data;
  try {
    data = await api('/api/review', controller ? { signal: controller.signal } : {});
  } catch (err) {
    if (err?.name === 'AbortError' || gen !== reviewFetchGen) return;
    view.setAttribute('aria-busy', 'false');
    throw err;
  } finally {
    if (reviewAbortController === controller) reviewAbortController = null;
    if (gen === reviewFetchGen) view.setAttribute('aria-busy', 'false');
  }
  if (gen !== reviewFetchGen) return;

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
    if (!session.revealed && reviewMode !== 'produce' && session.phase === 'idle') renderCard();
  }));
  $('#review-auto-audio').addEventListener('change', (event) => {
    reviewAutoAudio = event.target.checked;
    store.set('reviewAutoAudio', reviewAutoAudio);
  });
  $('#review-undo').addEventListener('click', () => undoLastReview());

  document.addEventListener?.('keydown', onReviewKeydown);
  renderCard({ passiveAutoAudio: true });
}

function wireSummaryActions(stage, missed) {
  $$('[data-hear]', stage).forEach((btn) => btn.addEventListener('click', () => speak(btn.dataset.hear)));
  $('#review-practice-missed', stage)?.addEventListener('click', () => {
    session = createSession(missed.map((card) => ({ ...card, _relearning: true })), { practice: true });
    renderCard({ focusPrimary: true });
  });
  $('#review-continue', stage)?.addEventListener('click', () => {
    viewReview();
  });
}

function renderSummary(stage, { generation = renderGeneration, focusPrimary = false } = {}) {
  const reviewed = session.reviewedCount;
  const accuracy = reviewed > 0 ? Math.round(((reviewed - session.againCount) / reviewed) * 100) : 100;
  const elapsed = formatDuration(Date.now() - session.startedAt);
  const missed = [...session.missedMap.values()];
  const initialRemaining = !session.practice
    ? Math.max(0, Number(statusInfo?.due || 0) + Number(statusInfo?.new_ready || 0))
    : 0;

  stage.innerHTML = reviewSummaryHtml({
    reviewed, accuracy, elapsed, missed, practice: session.practice, remaining: initialRemaining,
  });
  wireSummaryActions(stage, missed);
  updateHeaderControls();
  if (focusPrimary) {
    const nextAction = $('#review-continue', stage)
      || $('#review-practice-missed', stage)
      || $('.review-summary a, .review-summary button', stage);
    if (nextAction && typeof nextAction.focus === 'function') nextAction.focus();
  }
  if (!session.practice) {
    refreshDuePill().then((status) => {
      if (generation !== renderGeneration || !status) return;
      const liveRemaining = Math.max(0, Number(status.due || 0) + Number(status.new_ready || 0));
      if (liveRemaining === initialRemaining) return;
      stage.innerHTML = reviewSummaryHtml({
        reviewed, accuracy, elapsed, missed, practice: session.practice, remaining: liveRemaining,
      });
      wireSummaryActions(stage, missed);
      if (focusPrimary) {
        const nextAction = $('#review-continue', stage)
          || $('#review-practice-missed', stage)
          || $('.review-summary a, .review-summary button', stage);
        if (nextAction && typeof nextAction.focus === 'function') nextAction.focus();
      }
    });
  }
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
    host.className = 'cloze-sentence';
    setTargetLang(host);
    host.innerHTML = escapeHtml(res.sentence).replace('_____', '<span class="blank">_____</span>');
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

function wireCardInteractions(stage, card, { isProduce, blank, generation, focusPrimary, passiveAutoAudio = false }) {
  $('#card-hear').addEventListener('click', (event) => { event.stopPropagation(); speak(card.term, 'target'); });
  if (card.context) {
    $('#card-context-hear')?.addEventListener('click', (event) => {
      event.stopPropagation();
      speakBilingualText(card.context, { runs: card.context_runs, term: card.term });
    });
  }
  const hintBtn = $('#card-aid-hint-btn');
  const hintBox = $('#card-aid-hint');
  if (hintBtn && hintBox) {
    hintBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      const showing = hintBox.hidden;
      hintBox.hidden = !showing;
      hintBtn.setAttribute('aria-expanded', String(showing));
      hintBtn.textContent = showing ? 'Hide reading hint' : 'Show reading hint';
    });
  }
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

  if (session.index >= session.queue.length) {
    session.revealed = false;
    renderSummary(stage, { generation, focusPrimary });
    return;
  }

  const card = session.queue[session.index];
  session.revealed = false;
  session.shownAt = Date.now();
  updateHeaderControls();

  const isProduce = reviewMode === 'produce';
  const blank = isProduce && card.context ? blankOut(card.context, card.term) : null;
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
  const typedHtml = typedAnswer
    ? `<div class="review-typed small muted">You typed: <strong ${targetTextAttrs()}>${escapeHtml(typedAnswer)}</strong></div>`
    : '';
  $('#card-answer').innerHTML = `<div class="answer">
    ${matchHtml}
    <div class="gloss" ${targetTextAttrs()}>${escapeHtml(card.term)}</div>
    ${cardAidsAnswerHtml(card)}${dictionaryForm(card)}${typedHtml}
    <div class="note">${escapeHtml(card.gloss || '')}${card.note ? ` (${escapeHtml(card.note)})` : ''}</div>
  </div>`;
  if (reviewAutoAudio) speak(card.term);
  renderGrades(card);
}

function revealProduceDirectly(card) {
  if (session.revealed) return;
  lockProduceControls();
  renderProduceAnswer(card);
}

const EDGE_PUNCT_RE = /^[\p{P}\p{S}\s]+|[\p{P}\p{S}\s]+$/gu;
const APOSTROPHE_RE = /[\u2018\u2019\u02BC]/g;
const LATIN_SCRIPT_RE = /\p{Script=Latin}/u;
const PINYIN_TONE_DIGIT_RE = /(?<=\p{Script=Latin})[1-5](?![0-9])/gu;

export function normalizeProduceAnswer(value) {
  return String(value ?? '')
    .normalize('NFKC')
    .replace(APOSTROPHE_RE, "'")
    .replace(EDGE_PUNCT_RE, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
}

function katakanaToHiragana(text) {
  return String(text ?? '').replace(/[\u30A1-\u30F6]/g, (ch) => String.fromCharCode(ch.charCodeAt(0) - 0x60));
}

function foldLatinProduceReading(text, { stripSpaces = false, stripToneDigits = false } = {}) {
  let out = String(text ?? '')
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .normalize('NFC');
  if (stripToneDigits) {
    out = out.replace(PINYIN_TONE_DIGIT_RE, '');
  }
  if (stripSpaces) {
    out = out.replace(/\s+/g, '');
  }
  return out;
}

function foldProduceForCompare(text, pair, { isReading = false } = {}) {
  const script = pair?.target?.script || 'latin';
  const isNonSpaced = script === 'cjk' || script === 'kana';
  if (isReading && LATIN_SCRIPT_RE.test(text)) {
    return foldLatinProduceReading(text, {
      stripSpaces: isNonSpaced,
      stripToneDigits: script === 'cjk',
    });
  }
  if (script === 'kana') {
    return katakanaToHiragana(text).replace(/\s+/g, '');
  }
  if (script === 'cjk') {
    return String(text ?? '').replace(/\s+/g, '');
  }
  return foldForCompare(text, pair);
}

export function evaluateProduceAnswer(answer, card, pair = null) {
  const activePair = pair || getLanguagePair();
  const normAnswer = normalizeProduceAnswer(answer);
  if (!normAnswer) return { kind: 'empty' };
  const normTerm = normalizeProduceAnswer(card?.term);
  const normLemma = normalizeProduceAnswer(card?.lemma);
  const normReading = normalizeProduceAnswer(card?.reading);

  if (normAnswer === normTerm || (Boolean(normLemma) && normAnswer === normLemma)) {
    return { kind: 'exact' };
  }
  if (Boolean(normReading)) {
    if (normAnswer === normReading) return { kind: 'reading' };
    const foldedReadingAnswer = foldProduceForCompare(normAnswer, activePair, { isReading: true });
    const foldedReadingTarget = foldProduceForCompare(normReading, activePair, { isReading: true });
    if (foldedReadingAnswer && foldedReadingAnswer === foldedReadingTarget) {
      return { kind: 'reading' };
    }
  }
  const foldedAnswer = foldProduceForCompare(normAnswer, activePair);
  const foldedMatch = foldedAnswer === foldProduceForCompare(normTerm, activePair)
    || (Boolean(normLemma) && foldedAnswer === foldProduceForCompare(normLemma, activePair));
  if (foldedMatch) {
    return { kind: 'close' };
  }
  return { kind: 'diff' };
}

function checkCloze(card) {
  const input = $('#cloze-answer');
  if (!input || input.disabled) return;
  const answer = input.value.trim();
  const verdict = evaluateProduceAnswer(answer, card);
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
    button.addEventListener('click', () => gradeCard(button.dataset.rating)));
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
  $('#card-face')?.classList.remove('is-clickable');
  $('.card-reveal-wrap')?.remove();
  $('#card-answer').innerHTML = `<div class="answer">
    <div class="gloss">${escapeHtml(card.gloss || 'no gloss')}</div>
    ${cardAidsAnswerHtml(card)}${dictionaryForm(card)}
    ${card.note ? `<div class="note">${escapeHtml(card.note)}</div>` : ''}
  </div>`;
  renderGrades(card);
}

function requeueMissedCard(card, response, queueIndex, remainingBeforeRequeue, prevMissedHadCard) {
  session.againCount += 1;
  if (!prevMissedHadCard) session.missedMap.set(card.card_id, { ...card });
  const offset = remainingBeforeRequeue < 3 ? remainingBeforeRequeue : Math.min(remainingBeforeRequeue, 4);
  const requeuedAt = queueIndex + 1 + offset;
  const requeuedCard = session.practice
    ? { ...card, _relearning: true }
    : {
      ...card, _relearning: true, stage: response?.stage || 'learning',
      lapses: response?.lapses != null ? response.lapses : ((card.lapses || 0) + 1),
      leech: response?.leech != null ? response.leech : Boolean(card.leech),
      preview: response?.preview || card.preview,
    };
  session.queue.splice(requeuedAt, 0, requeuedCard);
  return requeuedAt;
}

function recordLastAction(card, response, meta) {
  const base = { card: { ...card }, ...meta };
  session.lastAction = session.practice
    ? { practice: true, ...base }
    : (response?.review_id ? { practice: false, reviewId: response.review_id, ...base } : null);
}

function scheduleSingleCardRequeue() {
  session.phase = 'requeue_pause';
  updateHeaderControls();
  const gradesHost = $('#card-grades');
  if (gradesHost) {
    gradesHost.innerHTML = '<div class="review-requeue-notice">Missed — bringing this card back in a moment…</div>';
  }
  announce('Missed — bringing this card back in a moment.');
  const pauseGen = renderGeneration;
  clearRequeueTimer();
  requeueTimer = setTimeout(() => {
    requeueTimer = null;
    if (pauseGen !== renderGeneration || session.phase !== 'requeue_pause') return;
    session.phase = 'idle';
    session.index += 1;
    renderCard({ focusPrimary: true });
  }, 750);
}

export async function gradeCard(rating) {
  if (session.phase !== 'idle') return;
  if (!session.revealed) { revealCard(); return; }
  const card = session.queue[session.index];
  if (!card) return;

  session.phase = 'submitting';
  $$('#card-grades button').forEach((btn) => { btn.disabled = true; });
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
      $$('#card-grades button').forEach((btn) => { btn.disabled = false; });
      updateHeaderControls();
      toast(err.message, 'err');
      return;
    }
    refreshDuePill();
  }

  const queueIndex = session.index;
  const prevMissedHadCard = session.missedMap.has(card.card_id);
  const remainingBeforeRequeue = session.queue.length - (queueIndex + 1);
  let wasRequeued = false;
  let requeuedAt = -1;

  session.reviewedCount += 1;
  if (rating === 'again') {
    requeuedAt = requeueMissedCard(card, response, queueIndex, remainingBeforeRequeue, prevMissedHadCard);
    wasRequeued = true;
  }
  recordLastAction(card, response, { queueIndex, wasRequeued, requeuedAt, rating, prevMissedHadCard });

  if (rating === 'again' && remainingBeforeRequeue === 0) {
    scheduleSingleCardRequeue();
    return;
  }
  session.phase = 'idle';
  session.index += 1;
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

  if (action.wasRequeued && action.requeuedAt >= 0 && action.requeuedAt < session.queue.length) {
    const candidate = session.queue[action.requeuedAt];
    if (candidate?.card_id === action.card.card_id && candidate._relearning) {
      session.queue.splice(action.requeuedAt, 1);
    }
  }
  session.queue[action.queueIndex] = restored
    ? { ...restored, _relearning: Boolean(action.card._relearning) }
    : { ...action.card };
  session.index = action.queueIndex;
  session.reviewedCount = Math.max(0, session.reviewedCount - 1);
  if (action.rating === 'again') {
    session.againCount = Math.max(0, session.againCount - 1);
    if (!action.prevMissedHadCard) session.missedMap.delete(action.card.card_id);
  }
  session.lastAction = null;
  session.phase = 'idle';
  renderCard({ focusPrimary: true });
  if (!action.practice) refreshDuePill();
  toast(action.practice ? 'Undid last practice rating' : 'Undid last rating');
}

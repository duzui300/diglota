import { $, $$, announce, escapeHtml, fold, syncToggleGroup, toast } from '../lib/dom.js';
import { api } from '../lib/api.js';
import {
  STAGE_ORDER,
  refreshDuePill,
  registerRouteCleanup,
  setActiveTab,
  statusInfo,
  store,
} from '../lib/state.js';
import { speak } from '../lib/speech.js';
import {
  accentChars,
  baseName,
  blankOut,
  dictionaryForm,
  foldForCompare,
  highlightIn,
  setTargetLang,
  targetDirAttr,
  targetLangAttr,
  targetName,
} from '../lib/language.js';

let reviewMode = store.get('reviewMode', 'recognise');
let reviewAutoAudio = Boolean(store.get('reviewAutoAudio', false));
let renderGeneration = 0;

let session = createSession([]);

const DECK_PAGE_SIZE = 100;
let cardsState = {
  query: '',
  stage: 'all',
  sort: 'recent',
  rows: [],
  stages: null,
  total: 0,
  matched: 0,
  limit: DECK_PAGE_SIZE,
  offset: 0,
  editingId: null,
};
let cardsFetchGen = 0;
let cardsAbortController = null;
let requeueTimer = null;
const cardArmTimers = new Set();

function createSession(cards, { practice = false } = {}) {
  return {
    queue: cards.map((card) => ({ ...card })),
    index: 0,
    revealed: false,
    shownAt: 0,
    startedAt: Date.now(),
    reviewedCount: 0,
    againCount: 0,
    missedMap: new Map(),
    lastAction: null,
    busy: false,
    practice: Boolean(practice),
  };
}

function clearRequeueTimer() {
  if (requeueTimer !== null) {
    clearTimeout(requeueTimer);
    requeueTimer = null;
  }
}

function clearCardArmTimers() {
  for (const id of cardArmTimers) clearTimeout(id);
  cardArmTimers.clear();
}

export const isReviewRevealed = () => session.revealed;
export const currentReviewCard = () => session.queue[session.index] || null;

function subTabsHtml(active, { dueCount, savedCount } = {}) {
  const dueBadge = Number(dueCount || 0) > 0
    ? ` <span class="sub-tab-count" id="sub-tab-due-count">${Number(dueCount)}</span>`
    : '';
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

function formatDuration(ms) {
  const totalSec = Math.max(1, Math.round(ms / 1000));
  if (totalSec < 60) return `${totalSec}s`;
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return secs ? `${mins}m ${secs}s` : `${mins}m`;
}

function daysUntil(iso) {
  if (!iso) return null;
  const due = new Date(iso).getTime();
  if (Number.isNaN(due)) return null;
  return (due - Date.now()) / 86400000;
}

function dueText(iso, stage) {
  if (stage === 'new') return { text: 'new', late: false };
  const days = daysUntil(iso);
  if (days === null) return { text: 'never reviewed', late: false };
  if (days < 0) return { text: days > -1 ? 'due now' : `${Math.round(-days)} days overdue`, late: true };
  if (days < 1) return { text: 'due today', late: false };
  if (days < 14) return { text: `in ${Math.round(days)} day${Math.round(days) === 1 ? '' : 's'}`, late: false };
  if (days < 60) return { text: `in ${Math.round(days / 7)} weeks`, late: false };
  return { text: `in ${Math.round(days / 30)} months`, late: false };
}

function visibleCards() {
  const rows = cardsState.stage === 'all'
    ? [...cardsState.rows]
    : cardsState.rows.filter((row) => row.stage === cardsState.stage);
  if (cardsState.sort === 'alpha') {
    return rows.sort((a, b) => foldForCompare(a.term).localeCompare(foldForCompare(b.term)));
  }
  if (cardsState.sort === 'due') {
    return rows.sort((a, b) => {
      const aNew = a.stage === 'new' ? 1 : 0;
      const bNew = b.stage === 'new' ? 1 : 0;
      if (aNew !== bNew) return aNew - bNew;
      const da = fold(a.due_at || '9999');
      const db = fold(b.due_at || '9999');
      return da < db ? -1 : da > db ? 1 : 0;
    });
  }
  if (cardsState.sort === 'stuck') {
    return rows.sort((a, b) => (b.lapses || 0) - (a.lapses || 0) || (a.interval_days || 0) - (b.interval_days || 0));
  }
  return rows;
}

function cardEditRowHtml(card) {
  const id = escapeHtml(card.id);
  const reviews = card.reps ? `${card.reps} review${card.reps === 1 ? '' : 's'}` : 'not reviewed';
  const metaParts = [card.pos || '', reviews].filter(Boolean).join(' · ');
  return `<div class="deck-row is-editing" data-word-id="${id}">
    <div class="deck-edit-head">
      <div class="deck-edit-title">
        <span class="es" ${targetLangAttr()}${targetDirAttr()}>${escapeHtml(card.term)}</span>
        <span class="small muted">${escapeHtml(metaParts)}</span>
      </div>
      <span class="deck-edit-badge">Editing</span>
    </div>
    <form class="deck-edit-form" data-edit-form="${id}">
      <div class="deck-edit-grid">
        <div class="deck-edit-field">
          <label for="edit-gloss-${id}">Gloss</label>
          <input type="text" id="edit-gloss-${id}" name="gloss" value="${escapeHtml(card.gloss || '')}" placeholder="Meaning in ${escapeHtml(baseName())}">
        </div>
        <div class="deck-edit-field">
          <label for="edit-pos-${id}">Part of speech</label>
          <input type="text" id="edit-pos-${id}" name="pos" value="${escapeHtml(card.pos || '')}" placeholder="noun, verb, phrase…">
        </div>
      </div>
      <div class="deck-edit-field">
        <label for="edit-context-${id}">Context sentence</label>
        <input type="text" id="edit-context-${id}" name="context" ${targetLangAttr()} value="${escapeHtml(card.context || '')}" placeholder="Example sentence">
      </div>
      <div class="deck-edit-field">
        <label for="edit-note-${id}">Note</label>
        <input type="text" id="edit-note-${id}" name="note" value="${escapeHtml(card.note || '')}" placeholder="Grammar or study note">
      </div>
      <div class="deck-edit-actions">
        <button type="button" class="btn ghost sm" data-edit-cancel="${id}">Cancel</button>
        <button type="submit" class="btn primary sm" data-edit-save="${id}">Save</button>
      </div>
    </form>
  </div>`;
}

function cardRowHtml(card) {
  if (cardsState.editingId !== null && String(cardsState.editingId) === String(card.id)) {
    return cardEditRowHtml(card);
  }
  const due = dueText(card.due_at, card.stage);
  const lemma = String(card.lemma || '').trim();
  const showsForm = lemma && foldForCompare(lemma) !== foldForCompare(card.term);
  const reviews = card.reps ? `${card.reps} review${card.reps === 1 ? '' : 's'}` : 'not reviewed';
  const lapses = card.lapses ? `, ${card.lapses} missed` : '';
  const needsPractice = card.leech
    ? `<span class="chip leech" title="Missed ${escapeHtml(card.lapses)} times — re-read it in context">Needs practice</span>`
    : '';
  const aidTags = [
    card.reading ? `<span class="deck-aid" ${targetLangAttr()}>${escapeHtml(card.reading)}</span>` : '',
    card.hanja ? `<span class="deck-aid" lang="zh-Hant">${escapeHtml(card.hanja)}</span>` : '',
    card.ipa ? `<span class="deck-aid deck-aid-ipa">${escapeHtml(card.ipa)}</span>` : '',
  ].filter(Boolean).join('');
  return `<div class="deck-row" data-word-id="${escapeHtml(card.id)}">
    <div class="deck-word">
      <div class="deck-word-head"${targetDirAttr()}>
        <button type="button" class="btn-link es" ${targetLangAttr()}${targetDirAttr()} data-hear="${escapeHtml(card.term)}"
                title="Hear it">${escapeHtml(card.term)}</button>
        ${aidTags}
        ${needsPractice}
      </div>
      ${showsForm ? `<div class="small muted">${escapeHtml(card.pos === 'verb' ? 'infinitive' : 'dictionary form')}
        <span ${targetLangAttr()}>${escapeHtml(lemma)}</span></div>` : ''}
      ${card.context ? `<div class="deck-context" ${targetLangAttr()}>${escapeHtml(card.context)}</div>` : ''}
      ${card.note ? `<div class="deck-note">Note: ${escapeHtml(card.note)}</div>` : ''}
    </div>
    <div class="deck-gloss">${escapeHtml(card.gloss || 'no gloss')}</div>
    <div class="deck-when" title="${escapeHtml(card.due_at || '')}">
      <span class="${due.late ? 'is-late' : ''}">${escapeHtml(due.text)}</span>
      <div class="small muted">${reviews}${lapses}</div>
    </div>
    <div class="deck-from">${card.article_slug
      ? `<a class="deck-source" href="#/read/${encodeURIComponent(card.article_slug)}"
            title="${escapeHtml(card.article_title || '')}">${escapeHtml(card.article_title || card.article_slug)}</a>`
      : '<span class="muted small">no article</span>'}</div>
    <div class="deck-actions">
      <button type="button" class="icon-btn" data-edit-card="${escapeHtml(card.id)}" title="Edit" aria-label="Edit ${escapeHtml(card.term)}">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M12 20h9"></path>
          <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"></path>
        </svg>
      </button>
      <button type="button" class="icon-btn" data-drop-card="${escapeHtml(card.id)}" title="Remove" aria-label="Remove ${escapeHtml(card.term)} from the deck">✕</button>
    </div>
  </div>`;
}

function renderStageChips() {
  const host = $('#cards-stages');
  if (!host) return;
  const stages = Object.fromEntries(STAGE_ORDER.map(([key]) => [key, 0]));
  if (cardsState.stages) {
    STAGE_ORDER.forEach(([key]) => {
      stages[key] = Number(cardsState.stages[key] || 0);
    });
  } else {
    cardsState.rows.forEach((row) => { if (row.stage in stages) stages[row.stage] += 1; });
  }
  const allCount = cardsState.stages
    ? Object.values(stages).reduce((sum, n) => sum + n, 0)
    : cardsState.rows.length;
  host.innerHTML = `
    <button type="button" class="choice sm ${cardsState.stage === 'all' ? 'active' : ''}" data-stage="all" aria-pressed="${cardsState.stage === 'all' ? 'true' : 'false'}">
      All <span class="muted">${allCount}</span></button>
    ${STAGE_ORDER.filter(([key]) => stages[key] || cardsState.stage === key).map(([key, label]) => {
      const active = cardsState.stage === key;
      return `
      <button type="button" class="choice sm ${active ? 'active' : ''}" data-stage="${escapeHtml(key)}" aria-pressed="${active ? 'true' : 'false'}">
        ${escapeHtml(label)} <span class="muted">${stages[key]}</span></button>`;
    }).join('')}`;
  $$('[data-stage]', host).forEach((button) => button.addEventListener('click', () => {
    const nextStage = button.dataset.stage;
    if (nextStage === cardsState.stage) return;
    cardsState.stage = nextStage;
    cardsState.editingId = null;
    syncToggleGroup($$('[data-stage]', host), button);
    fetchCardsPage({ resetOffset: true });
  }));
}

function wirePagination(host) {
  const prevBtn = $('#cards-prev', host);
  if (prevBtn) {
    prevBtn.addEventListener('click', () => {
      cardsState.offset = Math.max(0, cardsState.offset - cardsState.limit);
      cardsState.editingId = null;
      fetchCardsPage();
    });
  }
  const nextBtn = $('#cards-next', host);
  if (nextBtn) {
    nextBtn.addEventListener('click', () => {
      cardsState.offset = cardsState.offset + cardsState.limit;
      cardsState.editingId = null;
      fetchCardsPage();
    });
  }
}

function renderCardList() {
  const host = $('#cards-list');
  if (!host) return;
  clearCardArmTimers();
  const rows = visibleCards();
  const summary = $('#cards-summary');
  const savedBadge = $('#sub-tab-saved-count');
  if (savedBadge) savedBadge.textContent = String(cardsState.total);

  const langLabel = targetName();
  const shape = [];
  shape.push(`<strong>${cardsState.total}</strong> saved`);
  if (cardsState.query) shape.push(`<strong>${cardsState.matched}</strong> matching “${escapeHtml(cardsState.query)}”`);
  if (cardsState.stage !== 'all') {
    const stageEntry = STAGE_ORDER.find(([key]) => key === cardsState.stage);
    const stageLabel = stageEntry ? stageEntry[1].toLowerCase() : cardsState.stage;
    if (!cardsState.query) shape.push(`<strong>${cardsState.matched}</strong> ${escapeHtml(stageLabel)}`);
  }
  if (cardsState.matched > cardsState.limit || cardsState.offset > 0) {
    const start = cardsState.rows.length ? cardsState.offset + 1 : 0;
    const end = cardsState.offset + cardsState.rows.length;
    shape.push(`showing ${start}–${end} of ${cardsState.matched}`);
  }
  if (summary) summary.innerHTML = shape.join(', ');

  const showPagination = cardsState.matched > cardsState.limit || cardsState.offset > 0;
  const pageStart = cardsState.rows.length ? cardsState.offset + 1 : 0;
  const pageEnd = cardsState.offset + cardsState.rows.length;
  const hasPrev = cardsState.offset > 0;
  const hasNext = pageEnd < cardsState.matched;
  const paginationLabel = cardsState.rows.length
    ? `Showing ${pageStart}–${pageEnd} of ${cardsState.matched} ${cardsState.query ? 'matches' : 'words'}`
    : `${cardsState.matched} ${cardsState.query ? 'matches' : 'words'} total`;
  const paginationHtml = showPagination ? `
    <div class="deck-pagination" aria-label="Saved words pagination">
      <span class="small muted">${paginationLabel}</span>
      <div class="row">
        <button type="button" class="btn ghost sm" id="cards-prev" ${hasPrev ? '' : 'disabled'}>Previous</button>
        <button type="button" class="btn ghost sm" id="cards-next" ${hasNext ? '' : 'disabled'}>Next</button>
      </div>
    </div>` : '';

  if (!rows.length) {
    host.innerHTML = `<div class="empty"><p>${cardsState.query
      ? 'No saved word matches that.'
      : (cardsState.stage !== 'all'
        ? 'No saved words in this stage.'
        : (cardsState.offset > 0
          ? 'No saved words on this page.'
          : `Nothing saved yet. Click any ${escapeHtml(langLabel)} word while reading.`))}</p></div>${paginationHtml}`;
    wirePagination(host);
    return;
  }

  host.innerHTML = `<div class="deck">${rows.map(cardRowHtml).join('')}</div>${paginationHtml}`;

  $$('[data-hear]', host).forEach((button) => button.addEventListener('click',
    () => speak(button.dataset.hear)));

  $$('[data-edit-card]', host).forEach((button) => {
    button.addEventListener('click', () => {
      cardsState.editingId = button.dataset.editCard;
      renderCardList();
      const glossInput = $(`#edit-gloss-${CSS.escape(String(cardsState.editingId))}`, host);
      if (glossInput) glossInput.focus();
    });
  });

  $$('[data-edit-form]', host).forEach((form) => {
    const id = form.dataset.editForm;
    const cancel = () => {
      cardsState.editingId = null;
      renderCardList();
      const editBtn = $(`[data-edit-card="${CSS.escape(String(id))}"]`, host);
      if (editBtn) editBtn.focus();
    };
    const cancelBtn = $('[data-edit-cancel]', form);
    if (cancelBtn) cancelBtn.addEventListener('click', cancel);
    form.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        cancel();
      }
    });
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const saveBtn = $('[data-edit-save]', form);
      if (saveBtn) saveBtn.disabled = true;
      const fd = new FormData(form);
      const payload = {
        gloss: String(fd.get('gloss') || ''),
        pos: String(fd.get('pos') || ''),
        context: String(fd.get('context') || ''),
        note: String(fd.get('note') || ''),
      };
      try {
        const res = await api(`/api/word/${encodeURIComponent(id)}`, {
          method: 'PATCH',
          body: payload,
        });
        const updated = res && res.word ? res.word : null;
        if (updated) {
          cardsState.rows = cardsState.rows.map((row) =>
            String(row.id) === String(id) ? { ...row, ...updated } : row);
        }
        cardsState.editingId = null;
        renderCardList();
        toast('Saved changes');
        const editBtn = $(`[data-edit-card="${CSS.escape(String(id))}"]`, host);
        if (editBtn) editBtn.focus();
      } catch (err) {
        if (saveBtn) saveBtn.disabled = false;
        toast(err.message, 'err');
      }
    });
  });

  $$('[data-drop-card]', host).forEach((button) => {
    let armTimer = null;
    const defaultText = button.textContent || '✕';
    const defaultAriaLabel = button.getAttribute('aria-label') || 'Remove';
    const defaultTitle = button.title || 'Remove';
    const disarm = () => {
      button.dataset.armed = '0';
      button.classList.remove('danger');
      button.textContent = defaultText;
      button.setAttribute('aria-label', defaultAriaLabel);
      button.title = defaultTitle;
    };
    button.addEventListener('click', async () => {
      const id = button.dataset.dropCard;
      const row = cardsState.rows.find((item) => String(item.id) === String(id));
      if (button.dataset.armed !== '1') {
        const term = row && row.term ? String(row.term) : '';
        const confirmLabel = term ? `Confirm remove ${term}` : 'Confirm remove';
        button.dataset.armed = '1';
        button.classList.add('danger');
        button.textContent = 'Confirm remove';
        button.setAttribute('aria-label', confirmLabel);
        button.title = 'Click again to remove this word';
        announce(`${confirmLabel}. Activate again to remove.`);
        armTimer = setTimeout(() => {
          cardArmTimers.delete(armTimer);
          armTimer = null;
          if (button.isConnected && button.dataset.armed === '1') {
            disarm();
          }
        }, 3500);
        cardArmTimers.add(armTimer);
        return;
      }
      if (armTimer !== null) {
        clearTimeout(armTimer);
        cardArmTimers.delete(armTimer);
        armTimer = null;
      }
      const beforeVisible = visibleCards();
      const deletedIndex = beforeVisible.findIndex((item) => String(item.id) === String(id));
      button.disabled = true;
      try {
        await api(`/api/word/${encodeURIComponent(id)}`, { method: 'DELETE' });
        cardsState.rows = cardsState.rows.filter((item) => String(item.id) !== String(id));
        cardsState.total = Math.max(0, cardsState.total - 1);
        cardsState.matched = Math.max(0, cardsState.matched - 1);
        if (row && cardsState.stages && row.stage in cardsState.stages) {
          cardsState.stages[row.stage] = Math.max(0, Number(cardsState.stages[row.stage] || 0) - 1);
        }
        if (String(cardsState.editingId) === String(id)) cardsState.editingId = null;
        toast('Removed from your saved words');
        renderStageChips();
        renderCardList();
        const remainingDropBtns = $$('[data-drop-card]', host);
        let focusTarget = null;
        if (remainingDropBtns.length) {
          const nextIdx = deletedIndex >= 0
            ? Math.min(deletedIndex, remainingDropBtns.length - 1)
            : 0;
          focusTarget = remainingDropBtns[nextIdx];
        } else {
          const prevBtn = $('#cards-prev', host);
          if (prevBtn && !prevBtn.disabled) {
            focusTarget = prevBtn;
          } else {
            focusTarget = $('#cards-search') || $('.empty a, .empty button', host);
          }
        }
        if (focusTarget && typeof focusTarget.focus === 'function') {
          focusTarget.focus();
        }
        refreshDuePill();
      } catch (err) {
        button.disabled = false;
        disarm();
        toast(err.message, 'err');
      }
    });
  });

  wirePagination(host);
}

async function fetchCardsPage({ resetOffset = false } = {}) {
  if (resetOffset) cardsState.offset = 0;
  if (cardsAbortController) {
    cardsAbortController.abort();
  }
  const controller = new AbortController();
  cardsAbortController = controller;
  const gen = ++cardsFetchGen;

  const listHost = $('#cards-list');
  if (listHost) listHost.setAttribute('aria-busy', 'true');

  const params = new URLSearchParams({
    search: cardsState.query,
    limit: String(cardsState.limit || DECK_PAGE_SIZE),
    offset: String(cardsState.offset || 0),
    include_preview: 'false',
  });
  if (cardsState.stage && cardsState.stage !== 'all') {
    params.set('stage', cardsState.stage);
  }
  let data;
  try {
    data = await api(`/api/words?${params.toString()}`, { signal: controller.signal });
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (gen !== cardsFetchGen) return;
    if (listHost) {
      listHost.setAttribute('aria-busy', 'false');
      listHost.innerHTML = `<div class="empty"><p>${escapeHtml(err.message || 'Could not load saved words.')}</p></div>`;
    }
    return;
  }
  if (gen !== cardsFetchGen) return;
  if (cardsAbortController === controller) cardsAbortController = null;
  if (listHost) listHost.setAttribute('aria-busy', 'false');

  cardsState.rows = data.words || [];
  cardsState.stages = data.stages && typeof data.stages === 'object' ? data.stages : null;
  cardsState.total = data.total || 0;
  cardsState.matched = data.matched ?? cardsState.rows.length;
  cardsState.limit = data.limit || DECK_PAGE_SIZE;
  cardsState.offset = data.offset || 0;

  renderStageChips();
  renderCardList();
}

export function openCardsWithQuery(query) {
  cardsState.query = String(query || '').trim();
  cardsState.stage = 'all';
  cardsState.offset = 0;
  cardsState.editingId = null;
  if (location.hash === '#/cards') {
    const box = $('#cards-search');
    if (box) {
      box.value = cardsState.query;
      box.focus();
      fetchCardsPage({ resetOffset: true });
      return;
    }
    viewCards().then(() => {
      const searchBox = $('#cards-search');
      if (searchBox) searchBox.focus();
    });
  } else {
    location.hash = '#/cards';
  }
}

export async function viewCards() {
  setActiveTab('review');
  $('#reader-bar').hidden = true;
  const view = $('#view');
  view.className = 'view';
  cardsState.editingId = null;
  cardsState.limit = DECK_PAGE_SIZE;

  const langLabel = targetName();
  const dueCount = Number(statusInfo?.due || 0) + Number(statusInfo?.new_ready || 0);
  const initialTotal = statusInfo?.words ?? cardsState.total;

  view.innerHTML = `
    ${subTabsHtml('cards', { dueCount, savedCount: initialTotal })}
    <div class="page-head cards-head">
      <div>
        <h1>Saved words</h1>
        <p class="muted" id="cards-summary" role="status" aria-live="polite"></p>
      </div>
      <div class="row">
        <a class="btn ghost sm" href="/api/export.csv">Export for Anki</a>
      </div>
    </div>
    <div class="cards-tools">
      <label class="sr-only" for="cards-search">Search saved words</label>
      <input type="search" id="cards-search" placeholder="Search ${escapeHtml(langLabel)}, ${escapeHtml(baseName())}, context sentence, or article"
             value="${escapeHtml(cardsState.query)}">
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

  $('#cards-sort').value = cardsState.sort;

  let timer = null;
  $('#cards-search').addEventListener('input', (event) => {
    cardsState.query = event.target.value;
    cardsState.editingId = null;
    clearTimeout(timer);
    timer = setTimeout(() => {
      fetchCardsPage({ resetOffset: true });
    }, 240);
  });
  $('#cards-sort').addEventListener('change', (event) => {
    cardsState.sort = event.target.value;
    renderCardList();
  });

  registerRouteCleanup(() => {
    clearTimeout(timer);
    if (cardsAbortController) {
      cardsAbortController.abort();
      cardsAbortController = null;
    }
    cardsFetchGen += 1;
    clearCardArmTimers();
  });

  await fetchCardsPage();
}

function updateHeaderControls() {
  const undoBtn = $('#review-undo');
  if (undoBtn) {
    undoBtn.hidden = !session.lastAction;
    undoBtn.disabled = session.busy;
  }
  const practiceBadge = $('#review-practice-badge');
  if (practiceBadge) {
    practiceBadge.hidden = !session.practice;
  }
  const countEl = $('#review-count');
  if (countEl) {
    const remaining = Math.max(0, session.queue.length - session.index);
    countEl.textContent = `${remaining} left`;
  }
}

export async function viewReview() {
  setActiveTab('review');
  $('#reader-bar').hidden = true;
  const view = $('#view');
  view.className = 'view';
  view.setAttribute('aria-busy', 'true');
  view.innerHTML = '<div class="empty" role="status"><span class="spinner" aria-hidden="true"></span><span class="sr-only">Loading review…</span></div>';
  announce('Loading review…');

  let data;
  try {
    data = await api('/api/review');
  } finally {
    view.setAttribute('aria-busy', 'false');
  }
  session = createSession(data.cards || []);
  const langLabel = targetName();
  const savedCount = data.total_words ?? statusInfo?.words ?? null;
  const dueCount = Number(data.due || 0) + Number(data.new_ready || 0);

  if (!session.queue.length) {
    const hasWords = savedCount !== 0 && (savedCount > 0 || dueCount > 0);
    const emptyTitle = hasWords ? 'All caught up' : 'No words saved yet';
    const emptyBody = hasWords
      ? 'Every saved word is scheduled for later. Come back when cards are due, or keep reading to add new ones.'
      : `Click any ${escapeHtml(langLabel)} word while reading to save it for spaced review.`;
    view.innerHTML = `
      ${subTabsHtml('review', { dueCount, savedCount })}
      <div class="empty">
        <h1>${emptyTitle}</h1>
        <p>${emptyBody}</p>
        <p style="margin-top:16px">
          <a class="btn primary" href="#/library">Read a lesson</a>
          <a class="btn ghost" href="#/cards">Browse saved words</a>
        </p>
      </div>`;
    return;
  }

  view.innerHTML = `
    ${subTabsHtml('review', { dueCount, savedCount })}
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
        <label class="toggle review-auto-audio" title="Speak each word automatically">
          <input type="checkbox" id="review-auto-audio" ${reviewAutoAudio ? 'checked' : ''}>
          <span>Auto-play</span>
        </label>
        <span class="chip practice-mode" id="review-practice-badge" hidden title="Practice ratings do not affect your spaced repetition schedule">Practice mode</span>
        <span class="spacer"></span>
        <button type="button" class="btn ghost sm" id="review-undo" hidden title="Undo last rating (Z)">
          Undo <kbd class="kbd">Z</kbd>
        </button>
        <span class="small muted" id="review-count">${session.queue.length} left</span>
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

  $$('[data-mode]', view).forEach((button) => button.addEventListener('click', () => {
    reviewMode = button.dataset.mode;
    store.set('reviewMode', reviewMode);
    syncToggleGroup($$('[data-mode]', view), (b) => b.dataset.mode === reviewMode);
    renderCard({ focusPrimary: true });
  }));

  $('#review-auto-audio').addEventListener('change', (event) => {
    reviewAutoAudio = event.target.checked;
    store.set('reviewAutoAudio', reviewAutoAudio);
  });

  $('#review-undo').addEventListener('click', () => undoLastReview());

  registerRouteCleanup(() => {
    renderGeneration += 1;
    clearRequeueTimer();
  });

  renderCard();
}

function renderSummary(stage) {
  const reviewed = session.reviewedCount;
  const accuracy = reviewed > 0
    ? Math.round(((reviewed - session.againCount) / reviewed) * 100)
    : 100;
  const elapsed = formatDuration(Date.now() - session.startedAt);
  const missed = [...session.missedMap.values()];
  const heading = session.practice ? 'Practice complete' : 'Session complete';

  stage.innerHTML = `<div class="review-summary">
    <h2>${heading}</h2>
    ${session.practice ? '<p class="small muted" style="margin:-10px 0 16px">Practice drill only — your spaced repetition schedule was not changed.</p>' : ''}
    <div class="review-summary-stats">
      <div class="summary-stat">
        <span class="k">Reviewed</span>
        <span class="v">${reviewed}</span>
      </div>
      <div class="summary-stat">
        <span class="k">Accuracy</span>
        <span class="v">${accuracy}%</span>
      </div>
      <div class="summary-stat">
        <span class="k">Time</span>
        <span class="v">${escapeHtml(elapsed)}</span>
      </div>
    </div>
    ${missed.length ? `
      <div class="review-missed">
        <div class="review-missed-head">
          <h3>Missed words (${missed.length})</h3>
          <button type="button" class="btn primary sm" id="review-practice-missed">Practice missed words</button>
        </div>
        <ul class="review-missed-list">
          ${missed.map((card) => `<li>
            <button type="button" class="btn-link es" ${targetLangAttr()} data-hear="${escapeHtml(card.term)}">${escapeHtml(card.term)}</button>
            <span class="muted">${escapeHtml(card.gloss || 'no gloss')}</span>
          </li>`).join('')}
        </ul>
      </div>` : '<p class="muted small">Clean sweep — no missed cards this session.</p>'}
    <div class="row review-summary-actions">
      <a class="btn primary" href="#/library">Back to library</a>
      <a class="btn ghost" href="#/cards">Saved words</a>
      <a class="btn ghost" href="#/stats">See progress</a>
    </div>
  </div>`;

  $$('[data-hear]', stage).forEach((btn) =>
    btn.addEventListener('click', () => speak(btn.dataset.hear)));

  const practiceBtn = $('#review-practice-missed', stage);
  if (practiceBtn) {
    practiceBtn.addEventListener('click', () => {
      session = createSession(missed.map((card) => ({ ...card, _relearning: true })), { practice: true });
      renderCard({ focusPrimary: true });
    });
  }

  updateHeaderControls();
  if (!session.practice) refreshDuePill();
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

function renderDiacriticBar() {
  const chars = accentChars();
  if (!chars.length) return '';
  return `<div class="diacritic-bar" role="group" aria-label="Insert accented character">
    ${chars.map((ch) => `<button type="button" class="diacritic-btn" data-char="${escapeHtml(ch)}"
      title="Insert ${escapeHtml(ch)} (Shift for uppercase)">${escapeHtml(ch)}</button>`).join('')}
  </div>`;
}

function upgradeClozeFromTutor(card, generation) {
  if (!card.context) return;
  if (statusInfo?.llm?.ready === false) return;
  api('/api/review/cloze', {
    method: 'POST',
    body: { word: card.term, sentence: card.context },
  }).then((res) => {
    if (generation !== renderGeneration || session.revealed) return;
    if (!res || !res.sentence || !res.sentence.includes('_____')) return;
    const host = $('#produce-prompt');
    if (!host) return;
    host.className = 'cloze-sentence';
    setTargetLang(host);
    host.innerHTML = escapeHtml(res.sentence).replace('_____', '<span class="blank">_____</span>');
  }).catch(() => {});
}

function renderCard({ focusPrimary = false } = {}) {
  const stage = $('#review-stage');
  if (!stage) return;
  renderGeneration += 1;
  const generation = renderGeneration;

  if (session.index >= session.queue.length) {
    session.revealed = false;
    renderSummary(stage);
    if (focusPrimary) {
      const nextAction = $('#review-practice-missed', stage) || $('.review-summary a, .review-summary button', stage);
      if (nextAction && typeof nextAction.focus === 'function') nextAction.focus();
    }
    return;
  }

  const card = session.queue[session.index];
  session.revealed = false;
  session.shownAt = Date.now();
  updateHeaderControls();

  const isProduce = reviewMode === 'produce';
  const context = card.context ? highlightIn(card.context, card.term) : '';
  const blank = isProduce && card.context ? blankOut(card.context, card.term) : null;
  const langLabel = targetName();

  let promptHtml = '';
  if (isProduce) {
    if (blank) {
      const wanted = blank.kind === 'phrase' ? 'the whole phrase' : `the missing ${card.pos || 'word'}`;
      promptHtml = `
        <div class="cloze-sentence" id="produce-prompt" ${targetLangAttr()}>${escapeHtml(blank.sentence).replace('_____', '<span class="blank">_____</span>')}</div>
        <div class="small muted" style="margin-top:10px">Type ${escapeHtml(wanted)}</div>`;
    } else {
      promptHtml = `
        <div class="produce-prompt" id="produce-prompt">Type the ${escapeHtml(langLabel)} ${escapeHtml(card.pos || 'word')}${card.gloss ? '' : ' for <strong>this card</strong>'}</div>
        ${card.note ? '<div class="small muted" style="margin-top:6px">Hint available after checking</div>' : ''}`;
    }
  } else {
    const hintBits = [
      card.reading ? `<span class="card-aid-chip" ${targetLangAttr()}>${escapeHtml(card.reading)}</span>` : '',
      card.hanja ? `<span class="card-aid-chip" lang="zh-Hant">${escapeHtml(card.hanja)}</span>` : '',
    ].filter(Boolean).join('');
    promptHtml = `
      <div class="prompt" ${targetLangAttr()}>${escapeHtml(card.term)}</div>
      ${card.ipa ? `<div class="card-ipa">${escapeHtml(card.ipa)}</div>` : ''}
      ${hintBits ? `
        <div class="card-aid-hint-wrap">
          <button type="button" class="btn ghost xs card-aid-hint-btn" id="card-aid-hint-btn" aria-expanded="false">Show reading hint</button>
          <div class="card-aid-hint" id="card-aid-hint" hidden>${hintBits}</div>
        </div>` : ''}
      ${card.pos ? `<div class="small muted" style="margin-top:6px">${escapeHtml(card.pos)}</div>` : ''}
      ${context ? `<div class="context-row">
        <div class="context" ${targetLangAttr()}>${context}</div>
        <button type="button" class="btn ghost xs card-context-hear" id="card-context-hear" aria-label="Hear context sentence" title="Hear context sentence">Hear</button>
      </div>` : ''}`;
  }

  const practiceBadge = card.leech
    ? `<span class="chip leech" title="Missed ${escapeHtml(card.lapses)} times — re-read it in context">Needs practice</span>`
    : '';
  const relearningBadge = card._relearning
    ? '<span class="chip relearning" title="Missed earlier in this session">Relearning</span>'
    : '';
  const sourceLink = card.article_slug
    ? `<a class="card-source" href="#/read/${encodeURIComponent(card.article_slug)}" title="Re-read in source article">From article ↗</a>`
    : '';

  const meaningHintHtml = isProduce && card.gloss
    ? `<div class="produce-meaning-hint" id="produce-meaning-hint">
        <span class="produce-meaning-label">Meaning</span>
        <span class="produce-meaning-text">${escapeHtml(card.gloss)}</span>
      </div>`
    : '';
  const hearShortcut = isProduce ? 'Alt+S' : 'S';
  const shortcutLineHtml = isProduce
    ? `<span><kbd class="kbd">Enter</kbd> check</span>
      <span><kbd class="kbd">1</kbd>–<kbd class="kbd">4</kbd> rate</span>
      <span><kbd class="kbd">Alt+S</kbd> hear</span>
      <span><kbd class="kbd">Z</kbd> undo</span>`
    : `<span><kbd class="kbd">Space</kbd> reveal</span>
      <span><kbd class="kbd">1</kbd>–<kbd class="kbd">4</kbd> rate</span>
      <span><kbd class="kbd">S</kbd> hear</span>
      <span><kbd class="kbd">Z</kbd> undo</span>`;

  stage.innerHTML = `
    <div class="row card-meta-row" style="margin-bottom:12px">
      <span class="small muted">${session.index + 1} of ${session.queue.length}</span>
      ${sourceLink}
      <span class="spacer"></span>
      ${relearningBadge}
      ${practiceBadge}
      <span class="chip">${escapeHtml(card.stage)}</span>
    </div>
    <div class="card-face ${isProduce ? '' : 'is-clickable'}" id="card-face"${targetDirAttr()}>
      <div class="card-face-tools">
        <button type="button" class="btn ghost sm card-hear" id="card-hear"
                title="${isProduce ? 'Hear pronunciation hint (Alt+S)' : 'Hear pronunciation (S)'}">
          Hear <kbd class="kbd">${hearShortcut}</kbd>
        </button>
      </div>
      ${promptHtml}
      ${meaningHintHtml}
      ${isProduce ? `
        <div class="cloze-input">
          <label class="sr-only" for="cloze-answer">Type your answer in ${escapeHtml(langLabel)}</label>
          <input type="text" id="cloze-answer" ${targetLangAttr()} autocomplete="off" autocapitalize="off" spellcheck="false"
                 placeholder="Type in ${escapeHtml(langLabel)}">
          <button type="button" class="btn primary sm" id="cloze-check">Check</button>
        </div>
        ${renderDiacriticBar()}
        <div class="card-reveal-wrap">
          <button type="button" class="btn ghost sm" id="review-reveal">Show answer</button>
        </div>` : `
        <div class="card-reveal-wrap">
          <button type="button" class="btn primary" id="review-reveal">
            Show answer <kbd class="kbd">Space</kbd>
          </button>
        </div>`}
      <div id="card-answer" role="status" aria-live="polite"></div>
    </div>
    <div id="card-grades"></div>
    <p class="shortcut-line small muted">
      ${shortcutLineHtml}
    </p>`;

  $('#card-hear').addEventListener('click', (event) => {
    event.stopPropagation();
    speak(card.term, 'target');
  });

  const contextHearBtn = $('#card-context-hear');
  if (contextHearBtn && card.context) {
    contextHearBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      speak(card.context, 'target');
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
  if (revealBtn) {
    revealBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      if (isProduce) {
        revealProduceDirectly(card);
      } else {
        revealCard();
      }
    });
  }

  if (isProduce) {
    const input = $('#cloze-answer');
    input.focus();
    const submit = () => checkCloze(card);
    $('#cloze-check').addEventListener('click', submit);
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        event.stopPropagation();
        submit();
      }
    });
    $$('.diacritic-btn', stage).forEach((btn) => {
      btn.addEventListener('mousedown', (event) => event.preventDefault());
      btn.addEventListener('click', (event) => {
        const ch = event.shiftKey ? btn.dataset.char.toUpperCase() : btn.dataset.char;
        insertAtCursor(input, ch);
      });
    });
    if (!blank && card.context) {
      upgradeClozeFromTutor(card, generation);
    }
  } else {
    const face = $('#card-face');
    face.addEventListener('click', (event) => {
      if (session.revealed) return;
      if (event.target.closest('button, a, input, textarea, select, label')) return;
      revealCard();
    });
    if (focusPrimary && revealBtn && typeof revealBtn.focus === 'function') {
      revealBtn.focus();
    }
    if (reviewAutoAudio) {
      speak(card.term);
    }
  }
}

function renderCardAidsAnswer(card) {
  const chips = [];
  if (card.reading) {
    chips.push(`<span class="card-aid-chip" ${targetLangAttr()}>${escapeHtml(card.reading)}</span>`);
  }
  if (card.hanja) {
    chips.push(`<span class="card-aid-chip" lang="zh-Hant">${escapeHtml(card.hanja)}</span>`);
  }
  if (card.ipa) {
    chips.push(`<span class="card-aid-chip card-aid-ipa">${escapeHtml(card.ipa)}</span>`);
  }
  const row = chips.length ? `<div class="card-aids">${chips.join('')}</div>` : '';
  const pronNote = card.pronunciation_note
    ? `<div class="card-pron-note">${escapeHtml(card.pronunciation_note)}</div>`
    : '';
  return `${row}${pronNote}`;
}

function revealProduceDirectly(card) {
  if (session.revealed) return;
  const input = $('#cloze-answer');
  const checkBtn = $('#cloze-check');
  const revealWrap = $('.card-reveal-wrap');
  if (input) {
    input.blur();
    input.disabled = true;
  }
  if (checkBtn) checkBtn.disabled = true;
  if (revealWrap) revealWrap.remove();

  session.revealed = true;
  $('#card-answer').innerHTML = `<div class="answer">
    <div class="gloss" ${targetLangAttr()}>${escapeHtml(card.term)}</div>
    ${renderCardAidsAnswer(card)}
    ${dictionaryForm(card)}
    <div class="note">${escapeHtml(card.gloss || '')}${card.note ? ` (${escapeHtml(card.note)})` : ''}</div>
  </div>`;
  if (reviewAutoAudio) speak(card.term);
  renderGrades(card);
}

function checkCloze(card) {
  const input = $('#cloze-answer');
  if (!input || input.disabled) return;
  const answer = input.value.trim();
  if (!answer) { toast('Write something first'); return; }

  input.blur();
  input.disabled = true;
  const checkBtn = $('#cloze-check');
  if (checkBtn) checkBtn.disabled = true;
  const revealWrap = $('.card-reveal-wrap');
  if (revealWrap) revealWrap.remove();

  const normAnswer = answer.trim().toLowerCase().normalize('NFKC');
  const normTerm = String(card.term || '').trim().toLowerCase().normalize('NFKC');
  const normLemma = String(card.lemma || '').trim().toLowerCase().normalize('NFKC');
  const exact = normAnswer === normTerm || (Boolean(normLemma) && normAnswer === normLemma);
  const foldedMatch = !exact && (
    foldForCompare(answer) === foldForCompare(card.term)
    || (Boolean(card.lemma) && foldForCompare(answer) === foldForCompare(card.lemma))
  );

  const matchHtml = exact
    ? '<div class="review-match is-exact">Exact match</div>'
    : foldedMatch
      ? '<div class="review-match is-close">Close — check accents or spelling</div>'
      : '<div class="review-match is-diff">Compare your answer below and rate yourself</div>';

  $('#card-answer').innerHTML = `<div class="answer">
    ${matchHtml}
    <div class="gloss" ${targetLangAttr()}>${escapeHtml(card.term)}</div>
    ${renderCardAidsAnswer(card)}
    ${dictionaryForm(card)}
    <div class="review-typed small muted">You typed: <strong ${targetLangAttr()}>${escapeHtml(answer)}</strong></div>
    <div class="note">${escapeHtml(card.gloss || '')}${card.note ? ` (${escapeHtml(card.note)})` : ''}</div>
  </div>`;
  session.revealed = true;
  if (reviewAutoAudio) speak(card.term);
  renderGrades(card);
}

function renderGrades(card) {
  const order = [
    ['again', 'Again', '1'],
    ['hard', 'Hard', '2'],
    ['good', 'Good', '3'],
    ['easy', 'Easy', '4'],
  ];
  const preview = session.practice ? {} : (card.preview || {});
  $('#card-grades').innerHTML = `<div class="grades">${order.map(([key, label, num]) => `
    <button type="button" data-rating="${escapeHtml(key)}">
      <span class="grade-top"><kbd class="kbd">${num}</kbd><span class="label">${escapeHtml(label)}</span></span>
      ${session.practice ? '' : `<span class="when">${escapeHtml(preview[key] || preview[num] || '')}</span>`}
    </button>`).join('')}</div>`;
  $$('#card-grades button').forEach((button) =>
    button.addEventListener('click', () => gradeCard(button.dataset.rating)));
  const firstGrade = $('#card-grades button');
  if (firstGrade && typeof firstGrade.focus === 'function') {
    firstGrade.focus();
  }
}

export function revealCard() {
  if (session.revealed) return;
  const card = session.queue[session.index];
  if (!card) return;

  if (reviewMode === 'produce') {
    const input = $('#cloze-answer');
    if (input && !input.disabled && input.value.trim()) {
      checkCloze(card);
    } else {
      revealProduceDirectly(card);
    }
    return;
  }

  session.revealed = true;
  const face = $('#card-face');
  if (face) face.classList.remove('is-clickable');
  const revealWrap = $('.card-reveal-wrap');
  if (revealWrap) revealWrap.remove();

  $('#card-answer').innerHTML = `<div class="answer">
    <div class="gloss">${escapeHtml(card.gloss || 'no gloss')}</div>
    ${renderCardAidsAnswer(card)}
    ${dictionaryForm(card)}
    ${card.note ? `<div class="note">${escapeHtml(card.note)}</div>` : ''}
  </div>`;
  renderGrades(card);
}

export async function gradeCard(rating) {
  if (session.busy) return;
  if (!session.revealed) { revealCard(); return; }
  const card = session.queue[session.index];
  if (!card) return;

  session.busy = true;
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
      session.busy = false;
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
    session.againCount += 1;
    if (!prevMissedHadCard) {
      session.missedMap.set(card.card_id, { ...card });
    }
    const offset = remainingBeforeRequeue < 3 ? remainingBeforeRequeue : Math.min(remainingBeforeRequeue, 4);
    requeuedAt = queueIndex + 1 + offset;
    const requeuedCard = session.practice
      ? { ...card, _relearning: true }
      : {
        ...card,
        _relearning: true,
        stage: (response && response.stage) || 'learning',
        lapses: (response && response.lapses != null) ? response.lapses : ((card.lapses || 0) + 1),
        leech: (response && response.leech != null) ? response.leech : Boolean(card.leech),
        preview: (response && response.preview) || card.preview,
      };
    session.queue.splice(requeuedAt, 0, requeuedCard);
    wasRequeued = true;
  }

  if (session.practice) {
    session.lastAction = {
      practice: true,
      card: { ...card },
      queueIndex,
      wasRequeued,
      requeuedAt,
      rating,
      prevMissedHadCard,
    };
  } else {
    session.lastAction = response && response.review_id ? {
      practice: false,
      reviewId: response.review_id,
      card: { ...card },
      queueIndex,
      wasRequeued,
      requeuedAt,
      rating,
      prevMissedHadCard,
    } : null;
  }

  if (rating === 'again' && remainingBeforeRequeue === 0) {
    const gradesHost = $('#card-grades');
    if (gradesHost) {
      gradesHost.innerHTML = '<div class="review-requeue-notice" role="status">Missed — bringing this card back in a moment…</div>';
    }
    announce('Missed — bringing this card back in a moment.');
    const pauseGen = renderGeneration;
    clearRequeueTimer();
    requeueTimer = setTimeout(() => {
      requeueTimer = null;
      if (pauseGen !== renderGeneration) return;
      session.busy = false;
      session.index += 1;
      renderCard({ focusPrimary: true });
    }, 750);
    return;
  }

  session.busy = false;
  session.index += 1;
  renderCard({ focusPrimary: true });
}

export async function undoLastReview() {
  if (!session.lastAction || session.busy) return;
  const action = session.lastAction;
  clearRequeueTimer();
  session.busy = true;
  updateHeaderControls();

  let restored = null;
  if (!action.practice) {
    try {
      const res = await api('/api/review/undo', {
        method: 'POST',
        body: { review_id: action.reviewId },
      });
      restored = res && res.card ? res.card : null;
    } catch (err) {
      session.busy = false;
      updateHeaderControls();
      toast(err.message, 'err');
      return;
    }
  }

  if (action.wasRequeued && action.requeuedAt >= 0 && action.requeuedAt < session.queue.length) {
    const candidate = session.queue[action.requeuedAt];
    if (candidate && candidate.card_id === action.card.card_id && candidate._relearning) {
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
    if (!action.prevMissedHadCard) {
      session.missedMap.delete(action.card.card_id);
    }
  }

  session.lastAction = null;
  session.busy = false;
  renderCard({ focusPrimary: true });
  if (!action.practice) refreshDuePill();
  toast(action.practice ? 'Undid last practice rating' : 'Undid last rating');
}

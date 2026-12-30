import { bindConfirmAction } from '../lib/confirm-action.js';
import { $, $$, escapeHtml, isImeComposing, syncToggleGroup } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { api } from '../lib/api.js';
import { isAriaDisabled, runFocusPreservingAction, setAriaDisabled } from '../lib/busy-action.js';
import { emitVocabChanged } from '../lib/events.js';
import { createRouteFetchGuard } from '../lib/route-fetch.js';
import { refreshDuePill, registerRouteCleanup, setActiveTab, statusInfo } from '../lib/state.js';
import { speak } from '../lib/speech.js';
import { cardsShellHtml } from './study-tabs.js';
import {
  EDITABLE_AID_FIELDS, buildCardsSummaryHtml, buildPaginationHtml,
  cardEditAidFields, cardEditRowHtml, cardRowHtml, deckAidChipsHtml,
  emptyCardsMessage, stageChipsHtml,
} from './cards/templates.js';

export { cardEditAidFields, cardEditRowHtml, cardRowHtml, deckAidChipsHtml };

const DECK_PAGE_SIZE = 100;
const cardsState = {
  query: '', stage: 'all', sort: 'recent', rows: [], stages: null,
  total: 0, matched: 0, limit: DECK_PAGE_SIZE, offset: 0, editingId: null,
};
const cardsFetch = createRouteFetchGuard();
const cardConfirmCleanups = new Set();

function clearCardConfirmCleanups() {
  for (const cleanup of cardConfirmCleanups) cleanup();
  cardConfirmCleanups.clear();
}

function visibleCards() {
  return cardsState.stage === 'all'
    ? [...cardsState.rows]
    : cardsState.rows.filter((row) => row.stage === cardsState.stage);
}

export function resetCardsState() {
  Object.assign(cardsState, { query: '', stage: 'all', offset: 0, editingId: null });
}

function renderStageChips() {
  const host = $('#cards-stages');
  if (!host) return;
  const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
  const focusedStage = activeEl && host.contains?.(activeEl) ? (activeEl.dataset?.stage || null) : null;
  host.innerHTML = stageChipsHtml(cardsState);
  const buttons = $$('[data-stage]', host);
  buttons.forEach((button) => button.addEventListener('click', () => {
    const nextStage = button.dataset.stage;
    if (nextStage === cardsState.stage) return;
    cardsState.stage = nextStage;
    cardsState.editingId = null;
    syncToggleGroup($$('[data-stage]', host), button);
    fetchCardsPage({ resetOffset: true });
  }));
  if (focusedStage) {
    const target = buttons.find((btn) => btn.dataset?.stage === focusedStage)
      || $('[data-stage="all"]', host)
      || $('[data-stage]', host);
    target?.focus?.();
  }
}

function restorePaginationFocus(host, preferredDirection) {
  if (!preferredDirection) return;
  const ids = preferredDirection === 'prev' ? ['#cards-prev', '#cards-next'] : ['#cards-next', '#cards-prev'];
  for (const id of ids) {
    const btn = $(id, host);
    if (btn && !btn.disabled && !isAriaDisabled(btn)) { btn.focus?.(); return; }
  }
  $('#cards-search')?.focus?.();
}

function wirePagination(host) {
  const bindPageBtn = (btn, direction, nextOffset) => {
    btn?.addEventListener('click', () => {
      const restoreFocus = typeof document !== 'undefined' && document.activeElement === btn ? direction : null;
      cardsState.offset = nextOffset();
      cardsState.editingId = null;
      fetchCardsPage({ restoreFocus });
    });
  };
  bindPageBtn($('#cards-prev', host), 'prev', () => Math.max(0, cardsState.offset - cardsState.limit));
  bindPageBtn($('#cards-next', host), 'next', () => cardsState.offset + cardsState.limit);
}

function collectCardEditPayload(form) {
  const fd = new FormData(form);
  const payload = Object.fromEntries(
    ['gloss', 'pos', 'context', 'note'].map((k) => [k, String(fd.get(k) || '')]),
  );
  for (const field of EDITABLE_AID_FIELDS) {
    if (fd.has(field)) payload[field] = String(fd.get(field) || '');
  }
  return payload;
}

async function submitCardEditForm(form, host, id) {
  const saveBtn = $('[data-edit-save]', form);
  if (isAriaDisabled(saveBtn)) return;
  if (saveBtn) setAriaDisabled(saveBtn, true, { busy: true });
  try {
    const res = await api(`/api/word/${encodeURIComponent(id)}`, { method: 'PATCH', body: collectCardEditPayload(form) });
    const updated = res?.word || null;
    if (updated) {
      cardsState.rows = cardsState.rows.map((row) => (String(row.id) === String(id) ? { ...row, ...updated } : row));
    }
    cardsState.editingId = null;
    renderCardList();
    emitVocabChanged({ action: 'edit', scope: 'deck', wordId: id, word: updated });
    toast('Saved changes');
    $(`[data-edit-card="${CSS.escape(String(id))}"]`, host)?.focus();
  } catch (err) {
    if (saveBtn) setAriaDisabled(saveBtn, false, { busy: false });
    toast(err.message, 'err');
  }
}

function bindCardEditForm(form, host) {
  const id = form.dataset.editForm;
  const cancel = () => {
    cardsState.editingId = null;
    renderCardList();
    $(`[data-edit-card="${CSS.escape(String(id))}"]`, host)?.focus();
  };
  $('[data-edit-cancel]', form)?.addEventListener('click', cancel);
  form.addEventListener('keydown', (event) => {
    if (!isImeComposing(event) && event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); cancel(); }
  });
  form.addEventListener('submit', (event) => { event.preventDefault(); return submitCardEditForm(form, host, id); });
}

function wireCardEditForms(host) {
  $$('[data-edit-card]', host).forEach((button) => {
    button.addEventListener('click', () => {
      cardsState.editingId = button.dataset.editCard;
      renderCardList();
      $(`#edit-gloss-${CSS.escape(String(cardsState.editingId))}`, host)?.focus();
    });
  });
  $$('[data-edit-form]', host).forEach((form) => bindCardEditForm(form, host));
}

function focusAfterDelete(host, deletedIndex) {
  const remaining = $$('[data-drop-card]', host);
  const prevBtn = $('#cards-prev', host);
  const target = remaining.length
    ? remaining[deletedIndex >= 0 ? Math.min(deletedIndex, remaining.length - 1) : 0]
    : ((prevBtn && !prevBtn.disabled) ? prevBtn : ($('#cards-search') || $('.empty a, .empty button', host)));
  target?.focus?.();
}

function wireCardDropButtons(host) {
  $$('[data-drop-card]', host).forEach((button) => {
    const id = button.dataset.dropCard;
    const row = cardsState.rows.find((item) => String(item.id) === String(id));
    const confirmLabel = row?.term ? `Confirm remove ${row.term}` : 'Confirm remove';
    const handle = bindConfirmAction(button, {
      confirmText: 'Confirm remove',
      confirmAriaLabel: confirmLabel,
      confirmTitle: 'Click again to remove this word',
      announceMessage: `${confirmLabel}. Activate again to remove.`,
      onConfirm: async (_event, { disarm }) => {
        await runFocusPreservingAction(button, async () => {
          const currentVisible = visibleCards();
          const deletedIndex = currentVisible.findIndex((item) => String(item.id) === String(id));
          const wasLastOnPage = currentVisible.length <= 1 && cardsState.offset > 0;
          try {
            await api(`/api/word/${encodeURIComponent(id)}`, { method: 'DELETE' });
            if (String(cardsState.editingId) === String(id)) cardsState.editingId = null;
            if (wasLastOnPage) {
              cardsState.offset = Math.max(0, cardsState.offset - (cardsState.limit || DECK_PAGE_SIZE));
            }
            emitVocabChanged({ action: 'delete', scope: 'deck', wordId: id, term: row?.term || null });
            toast('Removed from your saved words');
            if (await fetchCardsPage()) focusAfterDelete($('#cards-list') || host, deletedIndex);
            refreshDuePill();
          } catch (err) {
            disarm();
            toast(err.message, 'err');
          }
        });
      },
    });
    cardConfirmCleanups.add(handle.destroy);
  });
}

function renderCardList() {
  const host = $('#cards-list');
  if (!host) return;
  clearCardConfirmCleanups();
  const rows = visibleCards();
  const savedBadge = $('#sub-tab-saved-count');
  if (savedBadge) savedBadge.textContent = String(cardsState.total);
  const summary = $('#cards-summary');
  if (summary) summary.innerHTML = buildCardsSummaryHtml(cardsState);

  const paginationHtml = buildPaginationHtml(cardsState);
  if (!rows.length) {
    host.innerHTML = `<div class="empty"><p>${emptyCardsMessage(cardsState)}</p></div>${paginationHtml}`;
    wirePagination(host);
    return;
  }

  const deckHtml = rows.map((card) => cardRowHtml(card, { editingId: cardsState.editingId })).join('');
  host.innerHTML = `<div class="deck">${deckHtml}</div>${paginationHtml}`;
  $$('[data-hear]', host).forEach((btn) => btn.addEventListener('click', () => speak(btn.dataset.hear)));
  wireCardEditForms(host);
  wireCardDropButtons(host);
  wirePagination(host);
}

function applyFetchedCards(data) {
  Object.assign(cardsState, {
    rows: data.words || [],
    stages: data.stages && typeof data.stages === 'object' ? data.stages : null,
    total: data.total || 0,
    matched: data.matched ?? (data.words || []).length,
    limit: data.limit || DECK_PAGE_SIZE,
    offset: data.offset || 0,
  });
  renderStageChips();
  renderCardList();
}

async function fetchCardsPage({ resetOffset = false, restoreFocus = null } = {}) {
  if (resetOffset) cardsState.offset = 0;
  const listHost = $('#cards-list');
  const params = new URLSearchParams({
    search: cardsState.query,
    sort: cardsState.sort || 'recent',
    limit: String(cardsState.limit || DECK_PAGE_SIZE),
    offset: String(cardsState.offset || 0),
    include_preview: 'false',
  });
  if (cardsState.stage && cardsState.stage !== 'all') params.set('stage', cardsState.stage);

  const result = await cardsFetch.run(
    ({ signal }) => api(`/api/words?${params.toString()}`, signal ? { signal } : {}),
    {
      busyEl: listHost,
      onError: (err) => {
        if (listHost) listHost.innerHTML = `<div class="empty"><p>${escapeHtml(err.message || 'Could not load saved words.')}</p></div>`;
      },
    },
  );
  if (result.aborted || result.error) return false;
  applyFetchedCards(result.value);
  if (restoreFocus) restorePaginationFocus($('#cards-list') || listHost, restoreFocus);
  return true;
}

export function openCardsWithQuery(query) {
  Object.assign(cardsState, { query: String(query || '').trim(), stage: 'all', offset: 0, editingId: null });
  if (location.hash !== '#/cards') { location.hash = '#/cards'; return; }
  const box = $('#cards-search');
  if (box) { box.value = cardsState.query; box.focus(); fetchCardsPage({ resetOffset: true }); return; }
  viewCards().then(() => { $('#cards-search')?.focus(); });
}

export async function viewCards() {
  setActiveTab('review');
  $('#reader-bar').hidden = true;
  const view = $('#view');
  view.className = 'view';
  cardsState.editingId = null;
  cardsState.limit = DECK_PAGE_SIZE;

  const dueCount = Number(statusInfo?.due || 0) + Number(statusInfo?.new_ready || 0);
  const savedCount = statusInfo?.words ?? cardsState.total;
  view.innerHTML = cardsShellHtml({ dueCount, savedCount, query: cardsState.query });
  $('#cards-sort').value = cardsState.sort;

  let timer = null;
  $('#cards-search').addEventListener('input', (event) => {
    cardsState.query = event.target.value;
    cardsState.editingId = null;
    clearTimeout(timer);
    timer = setTimeout(() => fetchCardsPage({ resetOffset: true }), 240);
  });
  $('#cards-sort').addEventListener('change', (event) => {
    cardsState.sort = event.target.value;
    cardsState.editingId = null;
    fetchCardsPage({ resetOffset: true });
  });

  registerRouteCleanup(() => { clearTimeout(timer); cardsFetch.cancel(); clearCardConfirmCleanups(); });
  await fetchCardsPage();
}

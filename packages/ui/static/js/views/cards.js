import { bindConfirmAction } from '../lib/confirm-action.js';
import { $, $$, escapeHtml, isImeComposing, syncToggleGroup } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { api } from '../lib/api.js';
import { isAriaDisabled, runFocusPreservingAction, setAriaDisabled } from '../lib/busy-action.js';
import { emitVocabChanged } from '../lib/events.js';
import { createRouteFetchGuard } from '../lib/route-fetch.js';
import {
  STAGE_ORDER,
  refreshDuePill,
  registerRouteCleanup,
  setActiveTab,
  statusInfo,
} from '../lib/state.js';
import { speak } from '../lib/speech.js';
import {
  activeReadingAids,
  baseName,
  baseTextAttrs,
  contextTextAttrs,
  foldForCompare,
  getLanguagePair,
  readingTextAttrs,
  targetName,
  targetTextAttrs,
} from '../lib/language.js';
import { resolveReadingAidMeta } from '../lib/language-reading-aids.js';
import { renderInlineAidHtml } from '../lib/inline-aid.js';
import { resolveReadingAidKind } from '../lib/markdown.js';
import { cardsShellHtml, dueText, leechBadgeHtml } from './study-tabs.js';

const DECK_PAGE_SIZE = 100;
let cardsState = {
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
  cardsState.query = '';
  cardsState.stage = 'all';
  cardsState.offset = 0;
  cardsState.editingId = null;
}

const EDITABLE_AID_FIELDS = ['reading', 'hanja', 'ipa', 'pronunciation_note'];

const FALLBACK_CARD_FIELDS = [
  { name: 'reading', label: 'Reading', placeholder: 'Reading…', lang: '' },
  { name: 'hanja', label: 'Hanja', placeholder: 'Sino-Korean hanja (e.g. 經濟)', lang: 'zh-Hant' },
  { name: 'ipa', label: 'IPA', placeholder: '/.../', lang: '' },
];

function cardFieldAttrs(fieldName, cardLang, value) {
  if (cardLang) return `lang="${escapeHtml(cardLang)}"`;
  if (fieldName === 'reading') return readingTextAttrs(value || '');
  return '';
}

export function cardEditAidFields(card, aids = activeReadingAids()) {
  const targetAids = (Array.isArray(aids) ? aids : [])
    .filter((aid) => aid && aid.id && aid.role !== 'base')
    .map((aid) => resolveReadingAidMeta(aid, aid.role, aid.lang))
    .filter(Boolean);
  const hasValue = (field) => Boolean(String(card?.[field] || '').trim());

  const fieldsByName = new Map();
  for (const aid of targetAids) {
    const kind = String(aid.kind || '').toLowerCase();
    const fieldName = aid.card_field || (kind === 'phonetic' ? 'ipa' : 'reading');
    if (fieldsByName.has(fieldName)) continue;
    const value = card?.[fieldName] || '';
    const label = aid.card_label || aid.label || (fieldName === 'ipa' ? 'IPA' : 'Reading');
    const placeholder = aid.card_placeholder || (fieldName === 'ipa' ? '/.../' : `${label}…`);
    fieldsByName.set(fieldName, {
      name: fieldName,
      label,
      value,
      placeholder,
      attrs: cardFieldAttrs(fieldName, aid.card_lang, value),
    });
  }

  for (const fallback of FALLBACK_CARD_FIELDS) {
    if (fieldsByName.has(fallback.name) || !hasValue(fallback.name)) continue;
    const value = card?.[fallback.name] || '';
    fieldsByName.set(fallback.name, {
      name: fallback.name,
      label: fallback.label,
      value,
      placeholder: fallback.placeholder,
      attrs: cardFieldAttrs(fallback.name, fallback.lang, value),
    });
  }

  const ordered = [];
  for (const col of ['reading', 'hanja', 'ipa']) {
    if (fieldsByName.has(col)) {
      ordered.push(fieldsByName.get(col));
      fieldsByName.delete(col);
    }
  }
  for (const extra of fieldsByName.values()) ordered.push(extra);

  ordered.push({
    name: 'pronunciation_note',
    label: 'Pronunciation note',
    value: card?.pronunciation_note || '',
    placeholder: 'Stress, silent letters, or pronunciation tip',
    attrs: '',
  });

  return ordered;
}

export function cardEditRowHtml(card, aids = activeReadingAids()) {
  const id = escapeHtml(card.id);
  const reviews = card.reps ? `${card.reps} review${card.reps === 1 ? '' : 's'}` : 'not reviewed';
  const metaParts = [card.pos || '', reviews].filter(Boolean).join(' · ');
  const aidFields = cardEditAidFields(card, aids);
  const aidInputsHtml = aidFields.map((field) => `
        <div class="deck-edit-field"><label for="edit-${field.name}-${id}">${escapeHtml(field.label)}</label>
          <input type="text" id="edit-${field.name}-${id}" name="${field.name}"${field.attrs ? ` ${field.attrs}` : ''} value="${escapeHtml(field.value)}" placeholder="${escapeHtml(field.placeholder)}"></div>`).join('');
  return `<div class="deck-row is-editing" data-word-id="${id}">
    <div class="deck-edit-head">
      <div class="deck-edit-title">
        <span class="es" ${targetTextAttrs()}>${escapeHtml(card.term)}</span>
        <span class="small muted">${escapeHtml(metaParts)}</span>
      </div>
      <span class="deck-edit-badge">Editing</span>
    </div>
    <form class="deck-edit-form" data-edit-form="${id}">
      <div class="deck-edit-grid">
        <div class="deck-edit-field"><label for="edit-gloss-${id}">Gloss</label>
          <input type="text" id="edit-gloss-${id}" name="gloss" ${baseTextAttrs()} value="${escapeHtml(card.gloss || '')}" placeholder="Meaning in ${escapeHtml(baseName())}"></div>
        <div class="deck-edit-field"><label for="edit-pos-${id}">Part of speech</label>
          <input type="text" id="edit-pos-${id}" name="pos" value="${escapeHtml(card.pos || '')}" placeholder="noun, verb, phrase…"></div>
      </div>
      <div class="deck-edit-grid">${aidInputsHtml}
      </div>
      <div class="deck-edit-field"><label for="edit-context-${id}">Context sentence</label>
        <input type="text" id="edit-context-${id}" name="context" ${contextTextAttrs()} value="${escapeHtml(card.context || '')}" placeholder="Example sentence"></div>
      <div class="deck-edit-field"><label for="edit-note-${id}">Note</label>
        <input type="text" id="edit-note-${id}" name="note" ${baseTextAttrs()} value="${escapeHtml(card.note || '')}" placeholder="Grammar or study note"></div>
      <div class="deck-edit-actions">
        <button type="button" class="btn ghost sm" data-edit-cancel="${id}">Cancel</button>
        <button type="submit" class="btn primary sm" data-edit-save="${id}">Save</button>
      </div>
    </form>
  </div>`;
}

export function deckAidChipsHtml(card, pair = null) {
  const p = pair || getLanguagePair();
  const readingKind = card?.reading ? resolveReadingAidKind(card.reading, p) : '';
  return [
    card?.reading ? `<span class="deck-aid aid-${escapeHtml(readingKind)}" ${readingTextAttrs(card.reading, p)}>${escapeHtml(card.reading)}</span>` : '',
    card?.hanja ? `<span class="deck-aid aid-hanja" lang="zh-Hant">${escapeHtml(card.hanja)}</span>` : '',
    card?.ipa ? `<span class="deck-aid deck-aid-ipa aid-ipa">${escapeHtml(card.ipa)}</span>` : '',
  ].filter(Boolean).join('');
}

export function cardRowHtml(card) {
  if (cardsState.editingId !== null && String(cardsState.editingId) === String(card.id)) {
    return cardEditRowHtml(card);
  }
  const due = dueText(card.due_at, card.stage);
  const lemma = String(card.lemma || '').trim();
  const showsForm = lemma && foldForCompare(lemma) !== foldForCompare(card.term);
  const reviews = card.reps ? `${card.reps} review${card.reps === 1 ? '' : 's'}` : 'not reviewed';
  const lapses = card.lapses ? `, ${card.lapses} missed` : '';
  return `<div class="deck-row" data-word-id="${escapeHtml(card.id)}">
    <div class="deck-word">
      <div class="deck-word-head">
        <button type="button" class="btn-link es" ${targetTextAttrs()} data-hear="${escapeHtml(card.term)}"
                title="Hear it">${renderInlineAidHtml(card.term)}</button>
        ${deckAidChipsHtml(card)}
        ${leechBadgeHtml(card)}
      </div>
      ${card.pronunciation_note ? `<div class="card-pron-note">${escapeHtml(card.pronunciation_note)}</div>` : ''}
      ${showsForm ? `<div class="small muted">${escapeHtml(card.pos === 'verb' ? 'infinitive' : 'dictionary form')}
        <span ${targetTextAttrs()}>${renderInlineAidHtml(lemma)}</span></div>` : ''}
      ${card.context ? `<div class="deck-context" ${contextTextAttrs()}>${escapeHtml(card.context)}</div>` : ''}
      ${card.note ? `<div class="deck-note" ${baseTextAttrs()}>Note: ${escapeHtml(card.note)}</div>` : ''}
    </div>
    <div class="deck-gloss" ${baseTextAttrs()}>${escapeHtml(card.gloss || 'no gloss')}</div>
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
          <path d="M12 20h9"></path><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"></path>
        </svg>
      </button>
      <button type="button" class="icon-btn" data-drop-card="${escapeHtml(card.id)}" title="Remove" aria-label="Remove ${escapeHtml(card.term)} from the deck">✕</button>
    </div>
  </div>`;
}

function renderStageChips() {
  const host = $('#cards-stages');
  if (!host) return;
  const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
  const focusedStage = activeEl && typeof host.contains === 'function' && host.contains(activeEl)
    ? (activeEl.dataset?.stage || null)
    : null;
  const stages = Object.fromEntries(STAGE_ORDER.map(([key]) => [key, 0]));
  if (cardsState.stages) {
    STAGE_ORDER.forEach(([key]) => { stages[key] = Number(cardsState.stages[key] || 0); });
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
      return `<button type="button" class="choice sm ${active ? 'active' : ''}" data-stage="${escapeHtml(key)}" aria-pressed="${active ? 'true' : 'false'}">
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
  if (focusedStage) {
    const restoreTarget = $$('[data-stage]', host).find((btn) => btn.dataset?.stage === focusedStage)
      || $('[data-stage="all"]', host)
      || $('[data-stage]', host);
    if (restoreTarget && typeof restoreTarget.focus === 'function') {
      restoreTarget.focus();
    }
  }
}

function restorePaginationFocus(host, preferredDirection) {
  if (!preferredDirection) return;
  const primaryId = preferredDirection === 'prev' ? '#cards-prev' : '#cards-next';
  const fallbackId = preferredDirection === 'prev' ? '#cards-next' : '#cards-prev';
  const primary = $(primaryId, host);
  if (primary && !primary.disabled && !isAriaDisabled(primary)) {
    primary.focus?.();
    return;
  }
  const fallback = $(fallbackId, host);
  if (fallback && !fallback.disabled && !isAriaDisabled(fallback)) {
    fallback.focus?.();
    return;
  }
  $('#cards-search')?.focus?.();
}

function wirePagination(host) {
  const prevBtn = $('#cards-prev', host);
  const nextBtn = $('#cards-next', host);
  prevBtn?.addEventListener('click', () => {
    const restoreFocus = typeof document !== 'undefined' && document.activeElement === prevBtn ? 'prev' : null;
    cardsState.offset = Math.max(0, cardsState.offset - cardsState.limit);
    cardsState.editingId = null;
    fetchCardsPage({ restoreFocus });
  });
  nextBtn?.addEventListener('click', () => {
    const restoreFocus = typeof document !== 'undefined' && document.activeElement === nextBtn ? 'next' : null;
    cardsState.offset += cardsState.limit;
    cardsState.editingId = null;
    fetchCardsPage({ restoreFocus });
  });
}

function buildCardsSummaryHtml() {
  const shape = [`<strong>${cardsState.total}</strong> saved`];
  if (cardsState.query) shape.push(`<strong>${cardsState.matched}</strong> matching “${escapeHtml(cardsState.query)}”`);
  if (cardsState.stage !== 'all' && !cardsState.query) {
    const stageEntry = STAGE_ORDER.find(([key]) => key === cardsState.stage);
    const stageLabel = stageEntry ? stageEntry[1].toLowerCase() : cardsState.stage;
    shape.push(`<strong>${cardsState.matched}</strong> ${escapeHtml(stageLabel)}`);
  }
  if (cardsState.matched > cardsState.limit || cardsState.offset > 0) {
    const start = cardsState.rows.length ? cardsState.offset + 1 : 0;
    const end = cardsState.offset + cardsState.rows.length;
    shape.push(`showing ${start}–${end} of ${cardsState.matched}`);
  }
  return shape.join(', ');
}

function buildPaginationHtml() {
  if (!(cardsState.matched > cardsState.limit || cardsState.offset > 0)) return '';
  const pageStart = cardsState.rows.length ? cardsState.offset + 1 : 0;
  const pageEnd = cardsState.offset + cardsState.rows.length;
  const unit = cardsState.query ? 'matches' : 'words';
  const label = cardsState.rows.length
    ? `Showing ${pageStart}–${pageEnd} of ${cardsState.matched} ${unit}`
    : `${cardsState.matched} ${unit} total`;
  return `<nav class="deck-pagination" aria-label="Saved words pagination">
    <span class="small muted">${label}</span>
    <div class="row">
      <button type="button" class="btn ghost sm" id="cards-prev" ${cardsState.offset > 0 ? '' : 'disabled'}>Previous</button>
      <button type="button" class="btn ghost sm" id="cards-next" ${pageEnd < cardsState.matched ? '' : 'disabled'}>Next</button>
    </div>
  </nav>`;
}

function emptyCardsMessage() {
  if (cardsState.query) return 'No saved word matches that.';
  if (cardsState.stage !== 'all') return 'No saved words in this stage.';
  if (cardsState.offset > 0) return 'No saved words on this page.';
  return `Nothing saved yet. Click any ${escapeHtml(targetName())} word while reading.`;
}

function wireCardEditForms(host) {
  $$('[data-edit-card]', host).forEach((button) => {
    button.addEventListener('click', () => {
      cardsState.editingId = button.dataset.editCard;
      renderCardList();
      $(`#edit-gloss-${CSS.escape(String(cardsState.editingId))}`, host)?.focus();
    });
  });

  $$('[data-edit-form]', host).forEach((form) => {
    const id = form.dataset.editForm;
    const cancel = () => {
      cardsState.editingId = null;
      renderCardList();
      $(`[data-edit-card="${CSS.escape(String(id))}"]`, host)?.focus();
    };
    $('[data-edit-cancel]', form)?.addEventListener('click', cancel);
    form.addEventListener('keydown', (event) => {
      if (isImeComposing(event)) return;
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); cancel(); }
    });
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const saveBtn = $('[data-edit-save]', form);
      if (isAriaDisabled(saveBtn)) return;
      if (saveBtn) setAriaDisabled(saveBtn, true, { busy: true });
      const fd = new FormData(form);
      const payload = {
        gloss: String(fd.get('gloss') || ''),
        pos: String(fd.get('pos') || ''),
        context: String(fd.get('context') || ''),
        note: String(fd.get('note') || ''),
      };
      for (const field of EDITABLE_AID_FIELDS) {
        if (fd.has(field)) payload[field] = String(fd.get(field) || '');
      }
      try {
        const res = await api(`/api/word/${encodeURIComponent(id)}`, { method: 'PATCH', body: payload });
        const updated = res && res.word ? res.word : null;
        if (updated) {
          cardsState.rows = cardsState.rows.map((row) =>
            String(row.id) === String(id) ? { ...row, ...updated } : row);
        }
        cardsState.editingId = null;
        renderCardList();
        emitVocabChanged({ action: 'edit', wordId: id, word: updated });
        toast('Saved changes');
        $(`[data-edit-card="${CSS.escape(String(id))}"]`, host)?.focus();
      } catch (err) {
        if (saveBtn) setAriaDisabled(saveBtn, false, { busy: false });
        toast(err.message, 'err');
      }
    });
  });
}

function focusAfterDelete(host, deletedIndex) {
  const remaining = $$('[data-drop-card]', host);
  let target = null;
  if (remaining.length) {
    target = remaining[deletedIndex >= 0 ? Math.min(deletedIndex, remaining.length - 1) : 0];
  } else {
    const prevBtn = $('#cards-prev', host);
    target = (prevBtn && !prevBtn.disabled) ? prevBtn : ($('#cards-search') || $('.empty a, .empty button', host));
  }
  if (target && typeof target.focus === 'function') target.focus();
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
            emitVocabChanged({ action: 'delete', wordId: id, term: row?.term || null });
            toast('Removed from your saved words');
            const applied = await fetchCardsPage();
            if (applied) {
              focusAfterDelete($('#cards-list') || host, deletedIndex);
            }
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
  const summary = $('#cards-summary');
  const savedBadge = $('#sub-tab-saved-count');
  if (savedBadge) savedBadge.textContent = String(cardsState.total);
  if (summary) summary.innerHTML = buildCardsSummaryHtml();

  const paginationHtml = buildPaginationHtml();
  if (!rows.length) {
    host.innerHTML = `<div class="empty"><p>${emptyCardsMessage()}</p></div>${paginationHtml}`;
    wirePagination(host);
    return;
  }

  host.innerHTML = `<div class="deck">${rows.map(cardRowHtml).join('')}</div>${paginationHtml}`;
  $$('[data-hear]', host).forEach((button) =>
    button.addEventListener('click', () => speak(button.dataset.hear)));
  wireCardEditForms(host);
  wireCardDropButtons(host);
  wirePagination(host);
}

function applyFetchedCards(data) {
  cardsState.rows = data.words || [];
  cardsState.stages = data.stages && typeof data.stages === 'object' ? data.stages : null;
  cardsState.total = data.total || 0;
  cardsState.matched = data.matched ?? cardsState.rows.length;
  cardsState.limit = data.limit || DECK_PAGE_SIZE;
  cardsState.offset = data.offset || 0;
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
        if (listHost) {
          listHost.innerHTML = `<div class="empty"><p>${escapeHtml(err.message || 'Could not load saved words.')}</p></div>`;
        }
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
  if (location.hash === '#/cards') {
    const box = $('#cards-search');
    if (box) {
      box.value = cardsState.query;
      box.focus();
      fetchCardsPage({ resetOffset: true });
      return;
    }
    viewCards().then(() => { $('#cards-search')?.focus(); });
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

  registerRouteCleanup(() => {
    clearTimeout(timer);
    cardsFetch.cancel();
    clearCardConfirmCleanups();
  });

  await fetchCardsPage();
}

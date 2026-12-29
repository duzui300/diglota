import { escapeHtml } from '../../lib/dom.js';
import { STAGE_ORDER } from '../../lib/state.js';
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
} from '../../lib/language.js';
import { resolveReadingAidMeta } from '../../lib/language-reading-aids.js';
import { renderInlineAidHtml } from '../../lib/inline-aid.js';
import { resolveReadingAidKind } from '../../lib/markdown.js';
import { dueText, leechBadgeHtml } from '../study-tabs.js';

export const EDITABLE_AID_FIELDS = ['reading', 'hanja', 'ipa', 'pronunciation_note'];

export const FALLBACK_CARD_FIELDS = [
  { name: 'reading', label: 'Reading', placeholder: 'Reading…', lang: '' },
  { name: 'hanja', label: 'Hanja', placeholder: 'Sino-Korean hanja (e.g. 經濟)', lang: 'zh-Hant' },
  { name: 'ipa', label: 'IPA', placeholder: '/.../', lang: '' },
];

const CARD_AID_COLUMN_ORDER = ['reading', 'hanja', 'ipa'];

export function cardFieldAttrs(fieldName, cardLang, value) {
  if (cardLang) return `lang="${escapeHtml(cardLang)}"`;
  if (fieldName === 'reading') return readingTextAttrs(value || '');
  return '';
}

function resolveTargetAidMeta(aids) {
  return (Array.isArray(aids) ? aids : [])
    .filter((aid) => aid && aid.id && aid.role !== 'base')
    .map((aid) => resolveReadingAidMeta(aid, aid.role, aid.lang))
    .filter(Boolean);
}

function buildTargetAidFieldMap(card, aids) {
  const fieldsByName = new Map();
  for (const aid of resolveTargetAidMeta(aids)) {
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
  return fieldsByName;
}

function mergeFallbackAidFields(fieldsByName, card) {
  for (const fallback of FALLBACK_CARD_FIELDS) {
    const value = card?.[fallback.name] || '';
    if (fieldsByName.has(fallback.name) || !String(value).trim()) continue;
    fieldsByName.set(fallback.name, {
      name: fallback.name,
      label: fallback.label,
      value,
      placeholder: fallback.placeholder,
      attrs: cardFieldAttrs(fallback.name, fallback.lang, value),
    });
  }
  return fieldsByName;
}

function orderAidFields(fieldsByName, card) {
  const ordered = [];
  for (const col of CARD_AID_COLUMN_ORDER) {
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

export function cardEditAidFields(card, aids = activeReadingAids()) {
  const fieldsByName = buildTargetAidFieldMap(card, aids);
  mergeFallbackAidFields(fieldsByName, card);
  return orderAidFields(fieldsByName, card);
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

export function cardRowHtml(card, { editingId = null } = {}) {
  if (editingId !== null && String(editingId) === String(card.id)) {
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

export function aggregateStageCounts({ stages = null, rows = [] } = {}) {
  const counts = Object.fromEntries(STAGE_ORDER.map(([key]) => [key, 0]));
  if (stages) {
    STAGE_ORDER.forEach(([key]) => { counts[key] = Number(stages[key] || 0); });
    const allCount = Object.values(counts).reduce((sum, n) => sum + n, 0);
    return { counts, allCount };
  }
  rows.forEach((row) => { if (row.stage in counts) counts[row.stage] += 1; });
  return { counts, allCount: rows.length };
}

export function stageChipsHtml({ stage = 'all', stages = null, rows = [] } = {}) {
  const { counts, allCount } = aggregateStageCounts({ stages, rows });
  const allActive = stage === 'all';
  const stageButtons = STAGE_ORDER
    .filter(([key]) => counts[key] || stage === key)
    .map(([key, label]) => {
      const active = stage === key;
      return `<button type="button" class="choice sm ${active ? 'active' : ''}" data-stage="${escapeHtml(key)}" aria-pressed="${active ? 'true' : 'false'}">
        ${escapeHtml(label)} <span class="muted">${counts[key]}</span></button>`;
    })
    .join('');
  return `
    <button type="button" class="choice sm ${allActive ? 'active' : ''}" data-stage="all" aria-pressed="${allActive ? 'true' : 'false'}">
      All <span class="muted">${allCount}</span></button>
    ${stageButtons}`;
}

export function buildCardsSummaryHtml({
  total = 0,
  matched = 0,
  query = '',
  stage = 'all',
  limit = 100,
  offset = 0,
  rows = [],
} = {}) {
  const shape = [`<strong>${total}</strong> saved`];
  if (query) shape.push(`<strong>${matched}</strong> matching “${escapeHtml(query)}”`);
  if (stage !== 'all' && !query) {
    const stageEntry = STAGE_ORDER.find(([key]) => key === stage);
    const stageLabel = stageEntry ? stageEntry[1].toLowerCase() : stage;
    shape.push(`<strong>${matched}</strong> ${escapeHtml(stageLabel)}`);
  }
  if (matched > limit || offset > 0) {
    const start = rows.length ? offset + 1 : 0;
    const end = offset + rows.length;
    shape.push(`showing ${start}–${end} of ${matched}`);
  }
  return shape.join(', ');
}

export function buildPaginationHtml({
  matched = 0,
  limit = 100,
  offset = 0,
  query = '',
  rows = [],
} = {}) {
  if (!(matched > limit || offset > 0)) return '';
  const pageStart = rows.length ? offset + 1 : 0;
  const pageEnd = offset + rows.length;
  const unit = query ? 'matches' : 'words';
  const label = rows.length
    ? `Showing ${pageStart}–${pageEnd} of ${matched} ${unit}`
    : `${matched} ${unit} total`;
  return `<nav class="deck-pagination" aria-label="Saved words pagination">
    <span class="small muted">${label}</span>
    <div class="row">
      <button type="button" class="btn ghost sm" id="cards-prev" ${offset > 0 ? '' : 'disabled'}>Previous</button>
      <button type="button" class="btn ghost sm" id="cards-next" ${pageEnd < matched ? '' : 'disabled'}>Next</button>
    </div>
  </nav>`;
}

export function emptyCardsMessage({
  query = '',
  stage = 'all',
  offset = 0,
  targetLanguageName = targetName(),
} = {}) {
  if (query) return 'No saved word matches that.';
  if (stage !== 'all') return 'No saved words in this stage.';
  if (offset > 0) return 'No saved words on this page.';
  return `Nothing saved yet. Click any ${escapeHtml(targetLanguageName)} word while reading.`;
}

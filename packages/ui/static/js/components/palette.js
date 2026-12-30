import { $, $$, announce, escapeHtml, fold, isImeComposing } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import {
  contextTextAttrs,
  getAllSupportedPairs,
  getAvailablePairs,
  getLanguagePair,
  onLanguagePairChange,
  pairLabel,
  targetName,
  targetTextAttrs,
} from '../lib/language.js';
import { store, switchLanguagePair } from '../lib/state.js';
import { restoreFocus, saveFocus, setBackgroundInert, trapTab } from '../lib/focus.js';
import { closePopover } from './overlays.js';
import { cycleReadRate, reader, toggleReadTargetOnly, toggleReading } from '../lib/speech.js';
import {
  buildActionItems,
  mapLessons,
  mapWords,
  prepareSearchItem,
  rankPaletteSections,
  scoreMatch,
} from './palette-data.js';

export { scoreMatch };

const paletteActions = {
  openImport: () => {}, openSettings: () => {}, openCardsWithQuery: () => {}, openShortcuts: () => {},
};

export function registerPaletteActions(actions = {}) {
  for (const key of Object.keys(paletteActions)) {
    if (typeof actions[key] === 'function') paletteActions[key] = actions[key];
  }
}

const cache = { lessons: null, words: null, inflight: { lessons: null, words: null } };
let paletteBound = false;
let previousFocus = null;
let currentItems = [];
let activeIndex = 0;

export function invalidatePaletteCache(scope = 'all') {
  for (const key of ['lessons', 'words']) {
    if (scope === 'all' || scope === key) {
      cache[key] = null;
      cache.inflight[key] = null;
    }
  }
}

function ensurePaletteEl() {
  if (typeof document === 'undefined') return null;
  let el = $('#palette');
  if (el) return el;
  el = Object.assign(document.createElement('div'), { id: 'palette', className: 'palette', hidden: true });
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-modal', 'true');
  el.setAttribute('aria-label', 'Quick switcher');
  el.innerHTML = `
    <div class="palette-card">
      <div class="palette-head">
        <input type="search" id="palette-input" class="palette-input" role="combobox" aria-expanded="false"
               placeholder="Jump to a lesson, word, or action…" aria-label="Jump to a lesson, word, or action"
               aria-autocomplete="list" aria-controls="palette-results" autocomplete="off" spellcheck="false">
        <kbd class="kbd">Esc</kbd>
      </div>
      <div class="palette-results" id="palette-results" role="listbox" aria-label="Quick switcher results"></div>
      <div class="palette-foot">
        <span><kbd class="kbd">↑</kbd> <kbd class="kbd">↓</kbd> move</span>
        <span><kbd class="kbd">Enter</kbd> open</span>
        <span><kbd class="kbd">Esc</kbd> close</span>
      </div>
    </div>`;
  document.body.appendChild(el);
  return el;
}

const MAX_RECENT_PAIRS = 6;
const MAX_PAIR_SWITCH_MATCHES = 4;
const PAIR_INTENT_TOKENS = new Set(['switch', 'pair', 'pairs', 'language', 'languages', 'lang']);

function getRecentPairIds() {
  const saved = store.get('recentPairs', []);
  return Array.isArray(saved) ? saved.filter((id) => typeof id === 'string' && id.trim()) : [];
}

function recordRecentPair(pairId) {
  const id = String(pairId || '').trim().toLowerCase();
  if (!id) return;
  const next = [id, ...getRecentPairIds().filter((existing) => existing.toLowerCase() !== id)].slice(0, MAX_RECENT_PAIRS);
  store.set('recentPairs', next);
}

onLanguagePairChange((pair) => {
  if (pair?.id) recordRecentPair(pair.id);
});

function getCyclePairs() {
  const allSupported = getAllSupportedPairs();
  const byId = new Map(allSupported.map((p) => [String(p.id || '').toLowerCase(), p]));
  const seen = new Set();
  const cycle = [];
  const addPair = (pair) => {
    const id = String(pair?.id || '').toLowerCase();
    if (!id || seen.has(id)) return;
    seen.add(id);
    cycle.push(pair);
  };
  const active = getLanguagePair();
  if (active?.id) addPair(byId.get(String(active.id).toLowerCase()) || active);
  for (const id of getRecentPairIds()) {
    const found = byId.get(id.toLowerCase());
    if (found) addPair(found);
  }
  for (const pair of getAvailablePairs()) {
    addPair(byId.get(String(pair?.id || '').toLowerCase()) || pair);
  }
  if (cycle.length < 2) {
    for (const pair of allSupported) addPair(pair);
  }
  return cycle;
}

async function switchToLanguagePair(pairId) {
  try {
    await switchLanguagePair(pairId);
    recordRecentPair(getLanguagePair()?.id || pairId);
    toast(`Switched to ${pairLabel()}`);
  } catch (err) {
    toast(err.message, 'err');
  }
}

async function cycleLanguagePair() {
  const pairs = getCyclePairs();
  if (pairs.length < 2) { toast(`Only ${pairLabel()} is configured`); return; }
  const currentId = String(getLanguagePair()?.id || '').toLowerCase();
  const currentIdx = pairs.findIndex((p) => String(p.id || '').toLowerCase() === currentId);
  const next = pairs[(currentIdx + 1) % pairs.length];
  await switchToLanguagePair(next.id);
}

function buildPairSwitchItem(pair) {
  const label = pairLabel(pair);
  const baseNative = pair.base?.native_name || '';
  const targetNative = pair.target?.native_name || '';
  return prepareSearchItem({
    id: `act-pair:${pair.id}`,
    category: 'actions',
    title: `Switch to ${label}`,
    sub: `Language pair (${pair.id})`,
    meta: pair.id,
    keywords: `switch language pair ${pair.id} ${pair.base?.code || ''} ${pair.target?.code || ''} ${pair.base?.name || ''} ${pair.target?.name || ''} ${baseNative} ${targetNative}`,
    run: () => switchToLanguagePair(pair.id),
  });
}

function matchPairToken(token, pairMeta) {
  if (!token) return 0;
  if (token === pairMeta.id) return 140;
  if (pairMeta.id.startsWith(token) && token.includes('-')) return 120;
  if (token === pairMeta.targetCode) return 110;
  if (token === pairMeta.baseCode) return 90;
  if (token.length >= 2) {
    if (pairMeta.targetName.startsWith(token) || (pairMeta.targetNative && pairMeta.targetNative.startsWith(token))) {
      return 100;
    }
    if (pairMeta.baseName.startsWith(token) || (pairMeta.baseNative && pairMeta.baseNative.startsWith(token))) {
      return 80;
    }
    if (pairMeta.targetName.includes(token) || (pairMeta.targetNative && pairMeta.targetNative.includes(token))) {
      return 65;
    }
    if (pairMeta.baseName.includes(token) || (pairMeta.baseNative && pairMeta.baseNative.includes(token))) {
      return 55;
    }
  }
  return 0;
}

export function findMatchingPairSwitchItems(
  allPairs,
  currentPair,
  query,
  { limit = MAX_PAIR_SWITCH_MATCHES, preferredIds = [] } = {},
) {
  const foldedQuery = fold(String(query || '').trim());
  if (!foldedQuery) return [];
  const tokens = foldedQuery.split(/\s+/).filter(Boolean);
  if (!tokens.length) return [];

  const activeId = String(currentPair?.id || '').toLowerCase();
  const activeBase = fold(currentPair?.base?.code || '');
  const preferred = new Set(preferredIds.map((id) => String(id || '').toLowerCase()));
  const scored = [];

  for (const pair of allPairs) {
    const id = String(pair?.id || '').toLowerCase();
    if (!id || id === activeId) continue;
    const meta = {
      id,
      baseCode: fold(pair.base?.code || ''),
      targetCode: fold(pair.target?.code || ''),
      baseName: fold(pair.base?.name || ''),
      targetName: fold(pair.target?.name || ''),
      baseNative: fold(pair.base?.native_name || ''),
      targetNative: fold(pair.target?.native_name || ''),
    };

    let totalScore = 0;
    let hasLangMatch = false;
    let allMatched = true;
    for (const token of tokens) {
      const tokenScore = matchPairToken(token, meta);
      if (tokenScore > 0) {
        totalScore += tokenScore;
        hasLangMatch = true;
      } else if (PAIR_INTENT_TOKENS.has(token)) {
        totalScore += 10;
      } else {
        allMatched = false;
        break;
      }
    }
    if (!allMatched || !hasLangMatch) continue;
    if (activeBase && meta.baseCode === activeBase) totalScore += 25;
    if (preferred.has(id)) totalScore += 15;
    scored.push({ pair, score: totalScore });
  }

  if (!scored.length) return [];
  scored.sort((a, b) => b.score - a.score || String(a.pair.id).localeCompare(String(b.pair.id)));
  return scored.slice(0, limit).map((entry) => buildPairSwitchItem(entry.pair));
}

function getPalettePools(query = '') {
  const currentPair = getLanguagePair();
  const cyclePairs = getCyclePairs();
  const actions = buildActionItems({
    routeHash: typeof location !== 'undefined' ? location.hash : '',
    readerState: reader,
    pairs: cyclePairs,
    currentPair,
    formatPairLabel: pairLabel,
    targetLangName: targetName(),
    callbacks: {
      navigate: (hash) => { location.hash = hash; },
      openImport: () => paletteActions.openImport(),
      openSettings: () => paletteActions.openSettings(),
      openShortcuts: () => paletteActions.openShortcuts(),
      toggleReading: () => toggleReading(),
      cycleReadRate: () => { cycleReadRate(); toast(`Speed: ${reader.rate}×`); },
      toggleReadTargetOnly: () => {
        toggleReadTargetOnly();
        toast(reader.targetOnly ? `Read aloud: ${targetName()} only` : 'Read aloud: both languages');
      },
      cycleLanguagePair: () => cycleLanguagePair(),
    },
  });
  if (String(query || '').trim()) {
    const preferredIds = cyclePairs.map((p) => p?.id).filter(Boolean);
    actions.push(...findMatchingPairSwitchItems(getAllSupportedPairs(), currentPair, query, { preferredIds }));
  }
  return { actions, lessons: cache.lessons || [], words: cache.words || [] };
}

function loadCategory(key, url, mapData, warnMsg) {
  if (cache[key] || cache.inflight[key]) return;
  cache.inflight[key] = api(url)
    .then((data) => { cache[key] = mapData(data); })
    .catch((err) => { logWarn('palette', warnMsg, err); cache[key] = []; })
    .finally(() => { cache.inflight[key] = null; if (isPaletteOpen()) renderResults(); });
}

function ensureCategoryData() {
  loadCategory('lessons', '/api/library', (data) => mapLessons(data.articles, {
    targetLangName: targetName(),
    onOpenLesson: (slug) => { location.hash = `#/read/${encodeURIComponent(slug)}`; },
  }), 'Failed to load library for command palette');
  loadCategory('words', '/api/words?limit=500&include_preview=false', (data) => mapWords(data.words, {
    onOpenWord: (term) => paletteActions.openCardsWithQuery(term),
  }), 'Failed to load words for command palette');
}

function renderEmptyResults(host, input, query, paletteOpen) {
  activeIndex = 0;
  const stillLoading = Boolean(cache.inflight.lessons || cache.inflight.words);
  host.innerHTML = stillLoading
    ? '<div class="palette-empty"><span class="spinner"></span> Loading library…</div>'
    : `<div class="palette-empty">Nothing matches “${escapeHtml(query)}”.</div>`;
  if (input) {
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }
  if (paletteOpen) announce(stillLoading ? 'Loading library…' : `No matches for ${query}`);
}

function renderItemHtml(item, idx, isWord, selected) {
  const titleClass = isWord ? ' is-term' : '';
  const langAttrs = isWord ? ` ${targetTextAttrs()}` : ` ${contextTextAttrs()}`;
  return `<button type="button" class="palette-item${selected ? ' is-active' : ''}" id="palette-opt-${idx}" role="option" aria-selected="${selected ? 'true' : 'false'}" tabindex="-1" data-palette-idx="${idx}">
          <span class="palette-item-main">
            <span class="palette-item-title${titleClass}"${langAttrs}>${escapeHtml(item.title)}</span>
            ${item.sub ? `<span class="palette-item-sub" ${contextTextAttrs()}>${escapeHtml(item.sub)}</span>` : ''}
          </span>
          ${item.meta ? `<span class="palette-item-meta">${escapeHtml(item.meta)}</span>` : ''}
        </button>`;
}

function renderSectionHtml(section) {
  const headingId = `palette-group-${escapeHtml(section.key)}`;
  const isWord = section.key === 'words';
  const rows = section.items
    .map((item, offset) => renderItemHtml(item, section.startIdx + offset, isWord, section.startIdx + offset === activeIndex))
    .join('');
  return `<div class="palette-group" role="group" aria-labelledby="${headingId}" data-group="${escapeHtml(section.key)}">
      <div class="palette-group-title" id="${headingId}">${escapeHtml(section.label)}</div>
      ${rows}
    </div>`;
}

function formatResultCount(count) {
  return `${count} ${count === 1 ? 'result' : 'results'}`;
}

function renderResults() {
  const input = $('#palette-input');
  const host = $('#palette-results');
  if (!host) return;
  const rawQuery = input?.value || '';
  const { query, sections, flat } = rankPaletteSections(getPalettePools(rawQuery), rawQuery);
  const paletteOpen = isPaletteOpen();
  currentItems = flat;
  if (!flat.length) {
    renderEmptyResults(host, input, query, paletteOpen);
    return;
  }
  activeIndex = Math.max(0, Math.min(activeIndex, flat.length - 1));
  if (input) input.setAttribute('aria-expanded', 'true');
  host.innerHTML = sections.map(renderSectionHtml).join('');
  syncActiveItem(false);
  if (paletteOpen && query) announce(formatResultCount(flat.length));
}

function syncActiveItem(scrollIntoView = true) {
  const host = $('#palette-results');
  const input = $('#palette-input');
  if (!host) return;
  const rows = $$('.palette-item', host);
  rows.forEach((row, idx) => {
    const active = idx === activeIndex;
    row.classList.toggle('is-active', active);
    row.setAttribute('aria-selected', active ? 'true' : 'false');
    if (active && scrollIntoView && typeof row.scrollIntoView === 'function') row.scrollIntoView({ block: 'nearest' });
  });
  if (input && rows[activeIndex]) input.setAttribute('aria-activedescendant', rows[activeIndex].id);
}

function runIndex(index) {
  const item = currentItems[index];
  if (!item) return;
  closePalette();
  item.run();
}

function setActiveFromRow(target) {
  const row = target?.closest ? target.closest('[data-palette-idx]') : null;
  if (!row) return;
  const idx = Number(row.dataset.paletteIdx);
  if (Number.isInteger(idx) && idx >= 0 && idx < currentItems.length && idx !== activeIndex) {
    activeIndex = idx;
    syncActiveItem(false);
  }
}

function handlePaletteKeydown(event, el) {
  if (isImeComposing(event)) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    closePalette();
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    if (currentItems.length) {
      const delta = event.key === 'ArrowDown' ? 1 : -1;
      activeIndex = (activeIndex + delta + currentItems.length) % currentItems.length;
      syncActiveItem(true);
    }
  } else if ((event.key === 'Home' || event.key === 'End') && currentItems.length) {
    // Prioritize listbox endpoint jumps over text-caret movement while options are shown.
    event.preventDefault();
    activeIndex = event.key === 'Home' ? 0 : currentItems.length - 1;
    syncActiveItem(true);
  } else if (event.key === 'Enter') {
    event.preventDefault();
    const focusedRow = event.target?.closest?.('[data-palette-idx]')
      || (typeof document !== 'undefined' ? document.activeElement?.closest?.('[data-palette-idx]') : null);
    const targetIdx = focusedRow ? Number(focusedRow.dataset.paletteIdx) : activeIndex;
    runIndex(Number.isInteger(targetIdx) ? targetIdx : activeIndex);
  } else if (event.key === 'Tab') {
    trapTab(event, el);
  }
}

function bindPaletteEvents(el) {
  if (paletteBound || !el) return;
  paletteBound = true;
  el.addEventListener('click', (event) => {
    if (event.target === el) { closePalette(); return; }
    const row = event.target.closest('[data-palette-idx]');
    if (row) runIndex(Number(row.dataset.paletteIdx));
  });
  el.addEventListener('mousemove', (event) => setActiveFromRow(event.target));
  el.addEventListener('focusin', (event) => setActiveFromRow(event.target));
  el.addEventListener('keydown', (event) => handlePaletteKeydown(event, el));
  const input = $('#palette-input', el);
  if (input) input.addEventListener('input', () => { activeIndex = 0; renderResults(); });
}

export function isPaletteOpen() {
  if (typeof document === 'undefined') return false;
  const el = $('#palette');
  return Boolean(el && !el.hidden);
}

export function openPalette() {
  const el = ensurePaletteEl();
  if (!el) return;
  bindPaletteEvents(el);
  if (el.hidden) previousFocus = saveFocus();
  closePopover({ restore: false });
  const input = $('#palette-input', el);
  if (input) input.value = '';
  activeIndex = 0;
  el.hidden = false;
  setBackgroundInert(el, true);
  renderResults();
  ensureCategoryData();
  if (input && typeof input.focus === 'function') input.focus();
}

export function closePalette({ restore = true } = {}) {
  if (typeof document === 'undefined') return;
  const el = $('#palette');
  const wasOpen = Boolean(el && !el.hidden);
  if (el) {
    const input = $('#palette-input', el);
    if (input) {
      input.setAttribute('aria-expanded', 'false');
      input.removeAttribute('aria-activedescendant');
    }
    el.hidden = true;
    setBackgroundInert(el, false);
  }
  const prev = previousFocus;
  previousFocus = null;
  if (wasOpen && restore) restoreFocus(prev);
}

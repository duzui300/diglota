/**
 * Quick-switcher command palette (Ctrl/Cmd+K) and keyboard shortcuts help modal (?).
 */

import { $, $$, escapeHtml, fold, shortenText, toast } from '../lib/dom.js';
import { api } from '../lib/api.js';
import { baseName, getAvailablePairs, getLanguagePair, targetName } from '../lib/language.js';
import { REGISTER_LABELS, switchLanguagePair } from '../lib/state.js';
import { openDiscover, openImport, openSettings } from '../modals/modals.js';
import { closePopover, openModal } from './overlays.js';
import { openCardsWithQuery } from '../views/review.js';

const CATEGORY_ORDER = [
  ['actions', 'Actions'],
  ['lessons', 'Lessons'],
  ['words', 'Saved words'],
  ['quotes', 'Quotes'],
];

const EMPTY_LIMITS = { actions: 12, lessons: 6, words: 6, quotes: 4 };
const QUERY_LIMITS = { actions: 8, lessons: 8, words: 10, quotes: 6 };

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(', ');

const cache = {
  lessons: null,
  words: null,
  quotes: null,
  inflight: { lessons: null, words: null, quotes: null },
};

let paletteBound = false;
let previousFocus = null;
let currentItems = [];
let activeIndex = 0;

export function invalidatePaletteCache(scope = 'all') {
  if (scope === 'all' || scope === 'lessons') {
    cache.lessons = null;
    cache.inflight.lessons = null;
  }
  if (scope === 'all' || scope === 'words') {
    cache.words = null;
    cache.inflight.words = null;
  }
  if (scope === 'all' || scope === 'quotes') {
    cache.quotes = null;
    cache.inflight.quotes = null;
  }
}

function isMacPlatform() {
  if (typeof navigator === 'undefined') return false;
  return /(Mac|iPhone|iPad|iPod)/i.test(navigator.platform || navigator.userAgent || '');
}

function ensurePaletteEl() {
  if (typeof document === 'undefined') return null;
  let el = $('#palette');
  if (el) return el;
  el = document.createElement('div');
  el.id = 'palette';
  el.className = 'palette';
  el.hidden = true;
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-modal', 'true');
  el.setAttribute('aria-label', 'Quick switcher');
  el.innerHTML = `
    <div class="palette-card">
      <div class="palette-head">
        <input type="search" id="palette-input" class="palette-input"
               placeholder="Jump to a lesson, word, quote, or action…"
               aria-label="Jump to a lesson, word, quote, or action"
               aria-autocomplete="list" aria-controls="palette-results"
               autocomplete="off" spellcheck="false">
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

function scoreMatch(queryFolded, titleFolded, haystackFolded) {
  if (!queryFolded) return 1;
  const tokens = queryFolded.split(/\s+/).filter(Boolean);
  if (!tokens.length) return 1;

  let score = 0;
  let allSubstring = true;
  for (const token of tokens) {
    const inTitle = titleFolded.indexOf(token);
    if (inTitle === 0) {
      score += 120;
    } else if (inTitle > 0) {
      const boundary = /[\s\-_/–—]/.test(titleFolded[inTitle - 1]);
      score += boundary ? 95 : 70;
    } else {
      const inHay = haystackFolded.indexOf(token);
      if (inHay >= 0) {
        score += 45;
      } else {
        allSubstring = false;
        break;
      }
    }
  }
  if (allSubstring) return score;

  const compact = queryFolded.replace(/\s+/g, '');
  let pos = 0;
  let consecutive = 0;
  let bestRun = 0;
  for (let i = 0; i < titleFolded.length && pos < compact.length; i += 1) {
    if (titleFolded[i] === compact[pos]) {
      pos += 1;
      consecutive += 1;
      if (consecutive > bestRun) bestRun = consecutive;
    } else {
      consecutive = 0;
    }
  }
  if (pos === compact.length) {
    return 15 + bestRun * 4 - Math.min(10, Math.floor((titleFolded.length - compact.length) / 6));
  }
  return 0;
}

async function cycleLanguagePair() {
  const pairs = getAvailablePairs();
  if (pairs.length < 2) {
    toast(`Only ${getLanguagePair().label || targetName()} is configured`);
    return;
  }
  const activeId = getLanguagePair().id;
  const idx = pairs.findIndex((p) => p.id === activeId);
  const next = pairs[(idx + 1) % pairs.length];
  try {
    await switchLanguagePair(next.id);
    toast(`Switched to ${targetName()} in ${baseName()}`);
  } catch (err) {
    toast(err.message, 'err');
  }
}

function buildActions() {
  const pairs = getAvailablePairs();
  const current = getLanguagePair();
  const nextPair = pairs.length > 1
    ? pairs[(pairs.findIndex((p) => p.id === current.id) + 1) % pairs.length]
    : null;
  const pairMeta = nextPair
    ? `${current.target?.name || current.id} → ${nextPair.target?.name || nextPair.id}`
    : (current.label || current.id);

  return [
    {
      id: 'act-library',
      category: 'actions',
      title: 'Go to Library',
      sub: 'Browse all shelves and lessons',
      meta: '',
      keywords: 'home articles reading shelves',
      run: () => { location.hash = '#/library'; },
    },
    {
      id: 'act-review',
      category: 'actions',
      title: 'Start Review',
      sub: 'Review due FSRS cards',
      meta: '',
      keywords: 'flashcards spaced repetition study due',
      run: () => { location.hash = '#/review'; },
    },
    {
      id: 'act-words',
      category: 'actions',
      title: 'Open Saved Words',
      sub: 'Search and manage your deck',
      meta: '',
      keywords: 'cards deck vocabulary dictionary',
      run: () => { location.hash = '#/cards'; },
    },
    {
      id: 'act-quotes',
      category: 'actions',
      title: 'Open Quotes',
      sub: 'Kept sentences and notes',
      meta: '',
      keywords: 'sentences bookmarks highlights',
      run: () => { location.hash = '#/quotes'; },
    },
    {
      id: 'act-write',
      category: 'actions',
      title: 'Open Write',
      sub: 'Draft and check a passage',
      meta: '',
      keywords: 'writing compose essay practice',
      run: () => { location.hash = '#/write'; },
    },
    {
      id: 'act-progress',
      category: 'actions',
      title: 'Open Progress',
      sub: 'Analytics, streak, and passage map',
      meta: '',
      keywords: 'stats analytics chart corpus map',
      run: () => { location.hash = '#/stats'; },
    },
    {
      id: 'act-import',
      category: 'actions',
      title: 'Import file or URL',
      sub: 'Turn an article, EPUB, or pasted text into a lesson',
      meta: '',
      keywords: 'add upload epub url link paste',
      run: () => { openImport(); },
    },
    {
      id: 'act-discover',
      category: 'actions',
      title: 'Discover articles',
      sub: 'Find reading material by topic or vocabulary',
      meta: '',
      keywords: 'search feeds recommend find',
      run: () => { openDiscover(); },
    },
    {
      id: 'act-settings',
      category: 'actions',
      title: 'Open Settings',
      sub: 'API key, model, and reading appearance',
      meta: '',
      keywords: 'preferences config llm provider theme',
      run: () => { openSettings(); },
    },
    {
      id: 'act-pair',
      category: 'actions',
      title: 'Switch language pair',
      sub: nextPair ? `Cycle to ${nextPair.label || nextPair.id}` : 'Cycle available language pairs',
      meta: pairMeta,
      keywords: `language switch pair ${pairs.map((p) => `${p.id} ${p.label || ''} ${p.target?.name || ''}`).join(' ')}`,
      run: () => { cycleLanguagePair(); },
    },
    {
      id: 'act-shortcuts',
      category: 'actions',
      title: 'Keyboard shortcuts',
      sub: 'Global, reader, and review keys',
      meta: '?',
      keywords: 'help keys hotkeys cheatsheet',
      run: () => { openShortcutsModal(); },
    },
  ];
}

function mapLessons(articles) {
  return (articles || []).map((article) => {
    const coverage = article.coverage || {};
    const text = coverage.text || {};
    const known = Math.round((text.token_ratio || 0) * 100);
    const hasKnown = (text.types || 0) > 0 && known > 0;
    const register = article.register && article.register !== 'unspecified'
      ? (REGISTER_LABELS[article.register] || article.register)
      : '';
    const metaParts = [
      article.level || '',
      register,
      hasKnown ? `${known}% known` : `${Math.round(((article.stats || {}).spanish_ratio || 0) * 100)}% ${targetName()}`,
    ].filter(Boolean);
    return {
      id: `lesson:${article.slug}`,
      category: 'lessons',
      title: article.title || article.slug,
      sub: article.author || '',
      meta: metaParts.join(' · '),
      keywords: [article.slug, article.author, article.level, register, article.shelf].filter(Boolean).join(' '),
      run: () => { location.hash = `#/read/${encodeURIComponent(article.slug)}`; },
    };
  });
}

function mapWords(words) {
  return (words || []).map((word) => ({
    id: `word:${word.id ?? word.term}`,
    category: 'words',
    title: word.term || '',
    sub: word.gloss || '',
    meta: word.stage || 'new',
    keywords: [word.lemma, word.gloss, word.pos, word.stage, word.article_title].filter(Boolean).join(' '),
    run: () => { openCardsWithQuery(word.term); },
  }));
}

function mapQuotes(quotes) {
  return (quotes || []).map((quote) => {
    const raw = quote.es || quote.text || '';
    return {
      id: `quote:${quote.id ?? raw.slice(0, 24)}`,
      category: 'quotes',
      title: shortenText(raw, 86),
      sub: quote.en ? shortenText(quote.en, 72) : '',
      meta: quote.source_title ? shortenText(quote.source_title, 28) : '',
      keywords: [raw, quote.en, quote.term, quote.note, quote.source_title].filter(Boolean).join(' '),
      run: () => { location.hash = '#/quotes'; },
    };
  });
}

function ensureCategoryData() {
  if (!cache.lessons && !cache.inflight.lessons) {
    cache.inflight.lessons = api('/api/library')
      .then((data) => {
        cache.lessons = mapLessons(data.articles);
      })
      .catch(() => {
        cache.lessons = [];
      })
      .finally(() => {
        cache.inflight.lessons = null;
        if (isPaletteOpen()) renderResults();
      });
  }
  if (!cache.words && !cache.inflight.words) {
    cache.inflight.words = api('/api/words?limit=500')
      .then((data) => {
        cache.words = mapWords(data.words);
      })
      .catch(() => {
        cache.words = [];
      })
      .finally(() => {
        cache.inflight.words = null;
        if (isPaletteOpen()) renderResults();
      });
  }
  if (!cache.quotes && !cache.inflight.quotes) {
    cache.inflight.quotes = api('/api/quotes')
      .then((data) => {
        cache.quotes = mapQuotes(data.quotes);
      })
      .catch(() => {
        cache.quotes = [];
      })
      .finally(() => {
        cache.inflight.quotes = null;
        if (isPaletteOpen()) renderResults();
      });
  }
}

function renderResults() {
  const input = $('#palette-input');
  const host = $('#palette-results');
  if (!host) return;
  const query = (input ? input.value : '').trim();
  const queryFolded = fold(query);
  const limits = queryFolded ? QUERY_LIMITS : EMPTY_LIMITS;

  const pools = {
    actions: buildActions(),
    lessons: cache.lessons || [],
    words: cache.words || [],
    quotes: cache.quotes || [],
  };

  const sections = [];
  const flat = [];

  for (const [key, label] of CATEGORY_ORDER) {
    const items = pools[key];
    if (!items.length) continue;
    const scored = [];
    for (const item of items) {
      const titleFolded = fold(item.title);
      const haystackFolded = fold(`${item.title} ${item.sub || ''} ${item.meta || ''} ${item.keywords || ''}`);
      const score = scoreMatch(queryFolded, titleFolded, haystackFolded);
      if (score > 0) scored.push({ item, score });
    }
    if (!scored.length) continue;
    if (queryFolded) {
      scored.sort((a, b) => b.score - a.score || a.item.title.localeCompare(b.item.title));
    }
    const chosen = scored.slice(0, limits[key]).map((entry) => entry.item);
    const startIdx = flat.length;
    flat.push(...chosen);
    sections.push({ key, label, items: chosen, startIdx });
  }

  currentItems = flat;
  if (!flat.length) {
    activeIndex = 0;
    const stillLoading = Boolean(cache.inflight.lessons || cache.inflight.words || cache.inflight.quotes);
    host.innerHTML = stillLoading
      ? '<div class="palette-empty"><span class="spinner"></span> Loading library…</div>'
      : `<div class="palette-empty">Nothing matches “${escapeHtml(query)}”.</div>`;
    if (input) input.removeAttribute('aria-activedescendant');
    return;
  }

  activeIndex = Math.max(0, Math.min(activeIndex, flat.length - 1));
  host.innerHTML = sections.map((section) => `
    <div class="palette-group" data-group="${escapeHtml(section.key)}">
      <div class="palette-group-title">${escapeHtml(section.label)}</div>
      ${section.items.map((item, offset) => {
        const idx = section.startIdx + offset;
        const selected = idx === activeIndex;
        return `<button type="button" class="palette-item${selected ? ' is-active' : ''}"
          id="palette-opt-${idx}" role="option" aria-selected="${selected ? 'true' : 'false'}"
          data-palette-idx="${idx}">
          <span class="palette-item-main">
            <span class="palette-item-title${section.key === 'words' ? ' is-term' : ''}">${escapeHtml(item.title)}</span>
            ${item.sub ? `<span class="palette-item-sub">${escapeHtml(item.sub)}</span>` : ''}
          </span>
          ${item.meta ? `<span class="palette-item-meta">${escapeHtml(item.meta)}</span>` : ''}
        </button>`;
      }).join('')}
    </div>`).join('');

  syncActiveItem(false);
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
    if (active && scrollIntoView && typeof row.scrollIntoView === 'function') {
      row.scrollIntoView({ block: 'nearest' });
    }
  });
  if (input && rows[activeIndex]) {
    input.setAttribute('aria-activedescendant', rows[activeIndex].id);
  }
}

function runIndex(index) {
  const item = currentItems[index];
  if (!item) return;
  closePalette();
  item.run();
}

function bindPaletteEvents(el) {
  if (paletteBound || !el) return;
  paletteBound = true;

  el.addEventListener('click', (event) => {
    if (event.target === el) {
      closePalette();
      return;
    }
    const row = event.target.closest('[data-palette-idx]');
    if (row) {
      runIndex(Number(row.dataset.paletteIdx));
    }
  });

  el.addEventListener('mousemove', (event) => {
    const row = event.target.closest('[data-palette-idx]');
    if (!row) return;
    const idx = Number(row.dataset.paletteIdx);
    if (idx !== activeIndex && idx >= 0 && idx < currentItems.length) {
      activeIndex = idx;
      syncActiveItem(false);
    }
  });

  el.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      closePalette();
      return;
    }
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (currentItems.length) {
        activeIndex = (activeIndex + 1) % currentItems.length;
        syncActiveItem(true);
      }
      return;
    }
    if (event.key === 'ArrowUp') {
      event.preventDefault();
      if (currentItems.length) {
        activeIndex = (activeIndex - 1 + currentItems.length) % currentItems.length;
        syncActiveItem(true);
      }
      return;
    }
    if (event.key === 'Enter') {
      event.preventDefault();
      runIndex(activeIndex);
      return;
    }
    if (event.key === 'Tab') {
      const focusables = $$(FOCUSABLE_SELECTOR, el).filter((node) => !node.closest('[hidden]'));
      if (!focusables.length) {
        event.preventDefault();
        return;
      }
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (event.shiftKey && (document.activeElement === first || !el.contains(document.activeElement))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (document.activeElement === last || !el.contains(document.activeElement))) {
        event.preventDefault();
        first.focus();
      }
    }
  });

  const input = $('#palette-input', el);
  if (input) {
    input.addEventListener('input', () => {
      activeIndex = 0;
      renderResults();
    });
  }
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
  if (el.hidden && typeof document !== 'undefined') {
    previousFocus = document.activeElement;
  }
  closePopover();
  const input = $('#palette-input', el);
  if (input) input.value = '';
  activeIndex = 0;
  el.hidden = false;
  renderResults();
  ensureCategoryData();
  if (input && typeof input.focus === 'function') {
    input.focus();
  }
}

export function closePalette() {
  if (typeof document === 'undefined') return;
  const el = $('#palette');
  if (el) el.hidden = true;
  const prev = previousFocus;
  previousFocus = null;
  if (prev && prev.isConnected && typeof prev.focus === 'function') {
    prev.focus();
  }
}

function shortcutRow(keys, desc) {
  return `<tr>
    <td class="shortcuts-keys">${keys}</td>
    <td>${escapeHtml(desc)}</td>
  </tr>`;
}

export function openShortcutsModal() {
  const mod = isMacPlatform() ? '⌘' : 'Ctrl';
  const langLabel = targetName();
  const baseLabel = baseName();

  openModal('Keyboard shortcuts', `
    <div class="shortcuts-grid">
      <section class="shortcuts-group">
        <h3>Global</h3>
        <table class="shortcuts-table">
          <tbody>
            ${shortcutRow(`<kbd class="kbd">${mod}</kbd> + <kbd class="kbd">K</kbd>`, 'Open quick switcher')}
            ${shortcutRow('<kbd class="kbd">?</kbd>', 'Show keyboard shortcuts')}
            ${shortcutRow('<kbd class="kbd">Esc</kbd>', 'Close palette, dialog, popover, or stop reading aloud')}
          </tbody>
        </table>
      </section>
      <section class="shortcuts-group">
        <h3>Reader</h3>
        <table class="shortcuts-table">
          <tbody>
            ${shortcutRow('<kbd class="kbd">G</kbd>', 'Cycle inline glosses (Adaptive / All / Off)')}
            ${shortcutRow('<kbd class="kbd">F</kbd>', `Fade ${baseLabel} text`)}
            ${shortcutRow('<kbd class="kbd">E</kbd>', `Toggle ${langLabel} only`)}
            ${shortcutRow('<kbd class="kbd">R</kbd>', 'Play or pause read aloud')}
            ${shortcutRow('<kbd class="kbd">S</kbd>', 'Speak selected text')}
            ${shortcutRow('<kbd class="kbd">Shift</kbd> + Click', 'Quick-save a word to your deck')}
            ${shortcutRow('<kbd class="kbd">Alt</kbd> + Click', 'Read aloud from that sentence')}
          </tbody>
        </table>
      </section>
      <section class="shortcuts-group">
        <h3>Review</h3>
        <table class="shortcuts-table">
          <tbody>
            ${shortcutRow('<kbd class="kbd">Space</kbd>', 'Reveal answer (or check typed answer)')}
            ${shortcutRow('<kbd class="kbd">1</kbd>–<kbd class="kbd">4</kbd>', 'Rate card: Again, Hard, Good, Easy')}
            ${shortcutRow('<kbd class="kbd">S</kbd>', 'Hear pronunciation')}
            ${shortcutRow('<kbd class="kbd">Z</kbd>', 'Undo last rating')}
          </tbody>
        </table>
      </section>
    </div>`);
}

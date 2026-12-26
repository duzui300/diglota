import { $, $$, announce, escapeHtml, fold } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { baseName, getAvailablePairs, getLanguagePair, pairLabel, targetName, targetTextAttrs } from '../lib/language.js';
import { prefs, savePref, switchLanguagePair } from '../lib/state.js';
import { restoreFocus, saveFocus, setBackgroundInert, trapTab } from '../lib/focus.js';
import { closePopover, openModal } from './overlays.js';
import { cycleReadRate, reader, toggleReadTargetOnly, toggleReading } from '../lib/speech.js';

const paletteActions = {
  openImport: () => {},
  openSettings: () => {},
  openCardsWithQuery: () => {},
};

export function registerPaletteActions(actions = {}) {
  if (typeof actions.openImport === 'function') paletteActions.openImport = actions.openImport;
  if (typeof actions.openSettings === 'function') paletteActions.openSettings = actions.openSettings;
  if (typeof actions.openCardsWithQuery === 'function') paletteActions.openCardsWithQuery = actions.openCardsWithQuery;
}

const CATEGORY_ORDER = [
  ['actions', 'Actions'],
  ['lessons', 'Lessons'],
  ['words', 'Saved words'],
];

const EMPTY_LIMITS = { actions: 10, lessons: 6, words: 6 };
const QUERY_LIMITS = { actions: 8, lessons: 8, words: 10 };

const cache = {
  lessons: null,
  words: null,
  inflight: { lessons: null, words: null },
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
               role="combobox" aria-expanded="false"
               placeholder="Jump to a lesson, word, or action…"
               aria-label="Jump to a lesson, word, or action"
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

export function scoreMatch(queryFolded, titleFolded, haystackFolded) {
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
    toast(`Only ${pairLabel()} is configured`);
    return;
  }
  const activeId = getLanguagePair().id;
  const idx = pairs.findIndex((p) => p.id === activeId);
  const next = pairs[(idx + 1) % pairs.length];
  try {
    await switchLanguagePair(next.id);
    toast(`Switched to ${pairLabel()}`);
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
  const pairMeta = nextPair ? pairLabel(nextPair) : pairLabel(current);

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
      id: 'act-import',
      category: 'actions',
      title: '+ Weave a lesson',
      sub: 'Turn a link, EPUB, or pasted text into a bilingual lesson',
      meta: '',
      keywords: 'weave import add upload epub url link paste',
      run: () => { paletteActions.openImport(); },
    },
    {
      id: 'act-review',
      category: 'actions',
      title: 'Start Review',
      sub: 'Review due spaced-repetition cards',
      meta: '',
      keywords: 'flashcards spaced repetition study due',
      run: () => { location.hash = '#/review'; },
    },
    {
      id: 'act-words',
      category: 'actions',
      title: 'Open Saved Words',
      sub: 'Search and manage your saved vocabulary',
      meta: '',
      keywords: 'cards deck vocabulary dictionary',
      run: () => { location.hash = '#/cards'; },
    },
    {
      id: 'act-progress',
      category: 'actions',
      title: 'Open Progress',
      sub: 'Milestones, 30-day activity, and frequent lookups',
      meta: '',
      keywords: 'stats analytics chart streak history',
      run: () => { location.hash = '#/stats'; },
    },
    {
      id: 'act-settings',
      category: 'actions',
      title: 'Open Settings',
      sub: 'AI models, Voice & Audio (TTS), and shortcuts',
      meta: '',
      keywords: 'preferences config llm provider ollama lmstudio tts voice audio speech kokoro',
      run: () => { paletteActions.openSettings(); },
    },
    ...(location.hash.startsWith('#/read/') ? [
      {
        id: 'act-read-aloud',
        category: 'actions',
        title: reader.loading
          ? 'Cancel loading read aloud'
          : (reader.active ? 'Pause read aloud' : (reader.paused ? 'Resume read aloud' : 'Read article aloud')),
        sub: 'Toggle sentence-by-sentence audio playback',
        meta: 'R',
        keywords: 'audio speech listen tts play pause cancel stop resume read aloud',
        run: () => { toggleReading(); },
      },
      {
        id: 'act-read-rate',
        category: 'actions',
        title: 'Cycle read-aloud speed',
        sub: `Current speed: ${reader.rate}×`,
        meta: '- / +',
        keywords: 'audio speech speed rate tempo slower faster',
        run: () => {
          cycleReadRate();
          toast(`Speed: ${reader.rate}×`);
        },
      },
      {
        id: 'act-read-target-only',
        category: 'actions',
        title: `Read aloud: ${reader.targetOnly ? 'include both languages' : `${targetName()} only`}`,
        sub: 'Switch between bilingual and target-only audio',
        meta: '',
        keywords: 'audio speech target only bilingual',
        run: () => {
          toggleReadTargetOnly();
          toast(reader.targetOnly ? `Read aloud: ${targetName()} only` : 'Read aloud: both languages');
        },
      },
    ] : []),
    {
      id: 'act-pair',
      category: 'actions',
      title: 'Switch language pair',
      sub: nextPair ? `Switch to ${pairLabel(nextPair)}` : 'Switch active language pair',
      meta: pairMeta,
      keywords: `language switch pair ${pairs.map((p) => `${p.id} ${pairLabel(p)}`).join(' ')}`,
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
    const ratio = Math.round(((article.stats?.target_ratio ?? article.stats?.spanish_ratio) || 0) * 100);
    const metaParts = [
      article.level || '',
      hasKnown ? `${known}% known` : `${ratio}% ${targetName()}`,
    ].filter(Boolean);
    return {
      id: `lesson:${article.slug}`,
      category: 'lessons',
      title: article.title || article.slug,
      sub: article.author || '',
      meta: metaParts.join(' · '),
      keywords: [article.slug, article.author, article.level, article.shelf].filter(Boolean).join(' '),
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
    run: () => { paletteActions.openCardsWithQuery(word.term); },
  }));
}

function ensureCategoryData() {
  if (!cache.lessons && !cache.inflight.lessons) {
    cache.inflight.lessons = api('/api/library')
      .then((data) => {
        cache.lessons = mapLessons(data.articles);
      })
      .catch((err) => {
        logWarn('palette', 'Failed to load library for command palette', err);
        cache.lessons = [];
      })
      .finally(() => {
        cache.inflight.lessons = null;
        if (isPaletteOpen()) renderResults();
      });
  }
  if (!cache.words && !cache.inflight.words) {
    cache.inflight.words = api('/api/words?limit=500&include_preview=false')
      .then((data) => {
        cache.words = mapWords(data.words);
      })
      .catch((err) => {
        logWarn('palette', 'Failed to load words for command palette', err);
        cache.words = [];
      })
      .finally(() => {
        cache.inflight.words = null;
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

  const paletteOpen = isPaletteOpen();
  currentItems = flat;
  if (!flat.length) {
    activeIndex = 0;
    const stillLoading = Boolean(cache.inflight.lessons || cache.inflight.words);
    host.innerHTML = stillLoading
      ? '<div class="palette-empty"><span class="spinner"></span> Loading library…</div>'
      : `<div class="palette-empty">Nothing matches “${escapeHtml(query)}”.</div>`;
    if (input) {
      input.setAttribute('aria-expanded', 'false');
      input.removeAttribute('aria-activedescendant');
    }
    if (paletteOpen) {
      announce(stillLoading ? 'Loading library…' : `No matches for ${query}`);
    }
    return;
  }

  activeIndex = Math.max(0, Math.min(activeIndex, flat.length - 1));
  if (input) input.setAttribute('aria-expanded', 'true');
  host.innerHTML = sections.map((section) => {
    const headingId = `palette-group-${escapeHtml(section.key)}`;
    return `
    <div class="palette-group" role="group" aria-labelledby="${headingId}" data-group="${escapeHtml(section.key)}">
      <div class="palette-group-title" id="${headingId}">${escapeHtml(section.label)}</div>
      ${section.items.map((item, offset) => {
        const idx = section.startIdx + offset;
        const selected = idx === activeIndex;
        return `<button type="button" class="palette-item${selected ? ' is-active' : ''}"
          id="palette-opt-${idx}" role="option" aria-selected="${selected ? 'true' : 'false'}"
          data-palette-idx="${idx}">
          <span class="palette-item-main">
            <span class="palette-item-title${section.key === 'words' ? ' is-term' : ''}"${section.key === 'words' ? ` ${targetTextAttrs()}` : ''}>${escapeHtml(item.title)}</span>
            ${item.sub ? `<span class="palette-item-sub">${escapeHtml(item.sub)}</span>` : ''}
          </span>
          ${item.meta ? `<span class="palette-item-meta">${escapeHtml(item.meta)}</span>` : ''}
        </button>`;
      }).join('')}
    </div>`;
  }).join('');

  syncActiveItem(false);
  if (paletteOpen && query) {
    announce(`${flat.length} ${flat.length === 1 ? 'result' : 'results'}`);
  }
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

  el.addEventListener('focusin', (event) => {
    const row = event.target?.closest ? event.target.closest('[data-palette-idx]') : null;
    if (!row) return;
    const idx = Number(row.dataset.paletteIdx);
    if (Number.isInteger(idx) && idx >= 0 && idx < currentItems.length && idx !== activeIndex) {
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
      const focusedRow = event.target?.closest
        ? event.target.closest('[data-palette-idx]')
        : (typeof document !== 'undefined' && document.activeElement?.closest
          ? document.activeElement.closest('[data-palette-idx]')
          : null);
      const targetIdx = focusedRow ? Number(focusedRow.dataset.paletteIdx) : activeIndex;
      runIndex(Number.isInteger(targetIdx) ? targetIdx : activeIndex);
      return;
    }
    if (event.key === 'Tab') {
      trapTab(event, el);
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
  if (el.hidden) {
    previousFocus = saveFocus();
  }
  closePopover({ restore: false });
  const input = $('#palette-input', el);
  if (input) input.value = '';
  activeIndex = 0;
  el.hidden = false;
  setBackgroundInert(el, true);
  renderResults();
  ensureCategoryData();
  if (input && typeof input.focus === 'function') {
    input.focus();
  }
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
  if (wasOpen && restore) {
    restoreFocus(prev);
  }
}

function shortcutRow(keys, desc, { singleKey = false } = {}) {
  const rowClass = singleKey ? ' class="is-single-key"' : '';
  const statusBadge = singleKey ? ' <span class="shortcut-status">Off</span>' : '';
  return `<tr${rowClass}>
    <td class="shortcuts-keys">${keys}</td>
    <td>${escapeHtml(desc)}${statusBadge}</td>
  </tr>`;
}

export function openShortcutsModal() {
  const mod = isMacPlatform() ? '⌘' : 'Ctrl';
  const langLabel = targetName();
  const baseLabel = baseName();
  const enabled = prefs.shortcutsEnabled !== false;

  openModal('Keyboard shortcuts', `
    <div class="shortcuts-toggle-bar">
      <label class="toggle" for="shortcuts-enabled-toggle">
        <input type="checkbox" id="shortcuts-enabled-toggle" ${enabled ? 'checked' : ''}>
        <span>Enable single-key shortcuts (<code>?</code>, reader, and review keys)</span>
      </label>
      <p class="small muted" style="margin:6px 0 0">${mod}+K and Esc always remain active.</p>
    </div>
    <div class="shortcuts-grid${enabled ? '' : ' is-muted'}" id="shortcuts-grid">
      <section class="shortcuts-group">
        <h3>Global</h3>
        <table class="shortcuts-table">
          <tbody>
            ${shortcutRow(`<kbd class="kbd">${mod}</kbd> + <kbd class="kbd">K</kbd>`, 'Open quick switcher')}
            ${shortcutRow('<kbd class="kbd">?</kbd>', 'Show keyboard shortcuts', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">Esc</kbd>', 'Close palette, dialog, popover, or stop reading aloud')}
          </tbody>
        </table>
      </section>
      <section class="shortcuts-group">
        <h3>Reader</h3>
        <table class="shortcuts-table">
          <tbody>
            ${shortcutRow('<kbd class="kbd">G</kbd>', 'Cycle inline glosses (Adaptive / All / Off)', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">F</kbd>', `Fade ${baseLabel} text`, { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">E</kbd>', `Toggle ${langLabel} only`, { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">R</kbd>', 'Play or pause read aloud', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">[</kbd> / <kbd class="kbd">]</kbd>', 'Previous / next sentence while reading aloud', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">-</kbd> / <kbd class="kbd">+</kbd>', 'Slower / faster read-aloud speed', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">S</kbd>', 'Speak selected text', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">Shift</kbd> + Click', 'Quick-save a word to your deck')}
            ${shortcutRow('<kbd class="kbd">Alt</kbd> + Click', 'Read aloud from that sentence')}
          </tbody>
        </table>
      </section>
      <section class="shortcuts-group">
        <h3>Review</h3>
        <table class="shortcuts-table">
          <tbody>
            ${shortcutRow('<kbd class="kbd">Space</kbd>', 'Reveal answer (or check typed answer)', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">1</kbd>–<kbd class="kbd">4</kbd>', 'Rate card: Again, Hard, Good, Easy', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">S</kbd>', 'Hear pronunciation', { singleKey: true })}
            ${shortcutRow('<kbd class="kbd">Z</kbd>', 'Undo last rating', { singleKey: true })}
          </tbody>
        </table>
      </section>
    </div>`);

  const toggle = $('#shortcuts-enabled-toggle');
  const grid = $('#shortcuts-grid');
  if (toggle) {
    toggle.addEventListener('change', () => {
      savePref('shortcutsEnabled', toggle.checked);
      if (grid) grid.classList.toggle('is-muted', !toggle.checked);
      toast(toggle.checked ? 'Single-key shortcuts enabled' : 'Single-key shortcuts disabled');
    });
  }
}

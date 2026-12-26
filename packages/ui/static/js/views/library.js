import { $, $$, announce, escapeHtml, syncToggleGroup } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { onLibraryChanged, onPairChanged, onVocabChanged } from '../lib/events.js';
import { registerRouteCleanup, setActiveTab, store, switchLanguagePair } from '../lib/state.js';
import { clearReadingModeClasses } from '../components/shell.js';
import { baseName, targetName } from '../lib/language.js';
import { restoreFocus } from '../lib/focus.js';
import { openImport, openSettings, openSharedLesson } from '../modals/modals.js';
import {
  SORT_OPTIONS,
  countFilterMatches,
  filterArticles,
  nextLesson,
} from './library/query.js';
import {
  emptyLibraryHtml,
  featuredLessonHtml,
  libraryShelvesHtml,
  libraryToolbarHtml,
  onboardingStripHtml,
  starterPresetsForPair,
  worthSavingPanelHtml,
} from './library/templates.js';
import { captureLibraryFocus, restoreLibraryFocus } from './library/focus.js';
import {
  focusDismissFallback,
  wireOnboardingButtons,
  wireRemoveLesson,
  wireWorthSavingButtons,
} from './library/actions.js';

export const SEARCH_DEBOUNCE_MS = 135;

let libraryFilter = store.get('libraryFilter', 'all');
let librarySort = store.get('librarySort', 'recommended');
let libraryQuery = '';
let cachedData = null;
let revalidationPromise = null;
let libraryFetchGen = 0;
let libraryAbortController = null;
let revalidationGen = 0;
let revalidationAbortController = null;
let libraryConfirmCleanups = [];
let searchTimer = null;

function clearSearchTimer() {
  if (searchTimer !== null) {
    clearTimeout(searchTimer);
    searchTimer = null;
  }
}

function clearLibraryConfirmCleanups() {
  libraryConfirmCleanups.forEach((fn) => fn());
  libraryConfirmCleanups = [];
}

function abortLibraryRequests() {
  libraryFetchGen += 1;
  if (libraryAbortController) {
    try { libraryAbortController.abort(); } catch {}
    libraryAbortController = null;
  }
  revalidationGen += 1;
  if (revalidationAbortController) {
    try { revalidationAbortController.abort(); } catch {}
    revalidationAbortController = null;
  }
  revalidationPromise = null;
}

function cleanupLibraryView() {
  clearSearchTimer();
  clearLibraryConfirmCleanups();
  abortLibraryRequests();
}

function shelfRenderKey(rows, sortKey, filterKey, query) {
  const emptyQuery = rows.length === 0 ? query : '';
  const slugs = rows.map((article) => article.slug).join('\u0001');
  return `${sortKey}\0${filterKey}\0${emptyQuery}\0${slugs}`;
}

export function invalidateLibraryCache() {
  cachedData = null;
  abortLibraryRequests();
}

onLibraryChanged(invalidateLibraryCache);
onPairChanged(invalidateLibraryCache);
onVocabChanged(invalidateLibraryCache);

function isOnLibraryRoute() {
  return typeof location === 'undefined' || !location.hash || location.hash === '#/library';
}

async function launchStarterPreset(preset) {
  await openImport('', preset.title, { mode: 'paste' });
  const textEl = $('#import-text');
  if (textEl && preset.text) {
    textEl.value = preset.text;
  }
}

function renderEmptyLibrary(view, data, { backgroundRefresh, focusTarget, savedFocus }) {
  view.innerHTML = emptyLibraryHtml(data);
  const presets = starterPresetsForPair();
  const presetById = new Map(presets.map((preset) => [preset.id, preset]));

  $('#empty-import', view)?.addEventListener('click', () => openImport());
  $('#empty-share', view)?.addEventListener('click', openSharedLesson);
  $('[data-empty-share-fallback]', view)?.addEventListener('click', openSharedLesson);
  $('#empty-settings', view)?.addEventListener('click', openSettings);
  $('#empty-connect-ai', view)?.addEventListener('click', openSettings);

  $$('[data-starter-preset]', view).forEach((button) => {
    button.addEventListener('click', () => {
      const preset = presetById.get(button.dataset.starterPreset);
      if (preset) {
        launchStarterPreset(preset).catch((err) => {
          logWarn('library', 'Failed to launch starter preset', err);
        });
      }
    });
  });

  $$('[data-switch-starter-pair]', view).forEach((button) => {
    button.addEventListener('click', async () => {
      const pairId = button.dataset.switchStarterPair;
      if (!pairId) return;
      button.disabled = true;
      try {
        await switchLanguagePair(pairId);
        invalidateLibraryCache();
        await viewLibrary();
      } catch (err) {
        button.disabled = false;
        toast(err.message, 'err');
      }
    });
  });

  wireOnboardingButtons(view, {
    onDismissFocus: () => restoreFocus($('#empty-import', view), view),
  });
  if (backgroundRefresh || focusTarget) {
    restoreLibraryFocus(view, savedFocus, focusTarget);
  }
}

function wireLibraryControls(view, data, counts, wireCards, initialShelfKey = '') {
  const search = $('#library-search', view);
  const sortEl = $('#library-sort', view);
  const match = $('#library-match', view);
  const featureWrap = $('#library-feature-wrap', view);
  const worthWrap = $('#library-worth-wrap', view);
  let lastShelfKey = initialShelfKey;

  const paintMatch = (rows) => {
    if (!match) return;
    const total = (data.articles || []).length;
    const active = libraryFilter !== 'all' || Boolean(libraryQuery.trim());
    match.textContent = active
      ? `${rows.length} of ${total} ${rows.length === 1 ? 'lesson' : 'lessons'}`
      : (counts.reading ? `${counts.reading} part-read` : '');
  };

  const refilter = () => {
    const host = $('#library-shelves', view);
    if (!host) return;
    const q = libraryQuery.trim();
    const active = libraryFilter !== 'all' || Boolean(q);
    if (featureWrap) featureWrap.hidden = active;
    if (worthWrap) worthWrap.hidden = libraryFilter !== 'all';
    syncToggleGroup($$('[data-filter]', view), (b) => b.dataset.filter === libraryFilter);
    const rows = filterArticles(data.articles, libraryFilter, q);
    const nextKey = shelfRenderKey(rows, librarySort, libraryFilter, q);
    paintMatch(rows);
    if (nextKey !== lastShelfKey) {
      lastShelfKey = nextKey;
      host.innerHTML = libraryShelvesHtml(rows, q, librarySort, libraryFilter);
      wireCards(host);
      $('#library-search-clear', host)?.addEventListener('click', () => setQuery(''));
    }
  };

  const setQuery = (value) => {
    clearSearchTimer();
    libraryQuery = value;
    if (search) search.value = value;
    refilter();
    search?.focus();
  };

  $('#library-search-clear', view)?.addEventListener('click', () => setQuery(''));

  $$('[data-filter]', view).forEach((button) => button.addEventListener('click', () => {
    clearSearchTimer();
    libraryFilter = button.dataset.filter;
    store.set('libraryFilter', libraryFilter);
    refilter();
  }));
  sortEl?.addEventListener('change', () => {
    clearSearchTimer();
    librarySort = sortEl.value;
    store.set('librarySort', librarySort);
    refilter();
  });
  if (search) {
    search.addEventListener('input', () => {
      libraryQuery = search.value;
      clearSearchTimer();
      searchTimer = setTimeout(() => {
        searchTimer = null;
        refilter();
      }, SEARCH_DEBOUNCE_MS);
    });
    search.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.stopPropagation();
      setQuery('');
    });
  }
  return { paintMatch };
}

function buildLibraryHtml(data, { counts, shown, query, isFiltered, candidate, allRead }) {
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const langLabel = targetName();
  const parts = [];
  if (data.words === 0) {
    const strip = onboardingStripHtml(candidate);
    if (strip) parts.push(strip);
  }
  parts.push(`<div class="page-head">
      <h1>Your library</h1>
      <p class="library-summary">
        <span>${plural(data.articles.length, 'article', 'articles')}</span>
        <span>${counts.finished} finished</span>
        <span>${plural(data.words, 'word', 'words')} saved</span>
      </p>
      <p class="library-note">Shelves run from mostly-${escapeHtml(baseName())} to ${escapeHtml(langLabel)}-dominant, so you can pick the next thing you can comfortably read.</p>
    </div>`);
  parts.push(`<div id="library-feature-wrap" ${isFiltered ? 'hidden' : ''}>${featuredLessonHtml(candidate, allRead)}</div>`);
  parts.push(libraryToolbarHtml({ counts, libraryFilter, librarySort, libraryQuery }));
  parts.push(`<div id="library-shelves">${libraryShelvesHtml(shown, query, librarySort, libraryFilter)}</div>`);
  const worthHtml = worthSavingPanelHtml(data.worth_saving, libraryFilter);
  if (worthHtml) parts.push(worthHtml);
  return parts.join('');
}

function renderLibraryData(view, data, { backgroundRefresh = false, focusTarget = null, savedFocus = null } = {}) {
  clearSearchTimer();
  clearLibraryConfirmCleanups();

  if (!data.articles.length) {
    renderEmptyLibrary(view, data, { backgroundRefresh, focusTarget, savedFocus });
    return;
  }

  const counts = countFilterMatches(data.articles);
  if (!SORT_OPTIONS.some(([k]) => k === librarySort)) librarySort = 'recommended';

  const query = libraryQuery.trim();
  const isFiltered = libraryFilter !== 'all' || Boolean(query);
  const shown = filterArticles(data.articles, libraryFilter, query);
  const initialShelfKey = shelfRenderKey(shown, librarySort, libraryFilter, query);
  const candidate = nextLesson(data.articles);
  const allRead = data.articles.every((article) => (article.progress || {}).completed);

  view.innerHTML = buildLibraryHtml(data, { counts, shown, query, isFiltered, candidate, allRead });

  wireOnboardingButtons(view, {
    onDismissFocus: () => focusDismissFallback(view, '.page-head h1'),
  });
  $('#btn-open-share', view)?.addEventListener('click', openSharedLesson);

  const wireCards = (scope) => {
    clearLibraryConfirmCleanups();
    wireRemoveLesson(scope, view, {
      registerCleanup: (fn) => libraryConfirmCleanups.push(fn),
      onDeleted: async (slugs) => {
        invalidateLibraryCache();
        await viewLibrary({ backgroundRefresh: true, focusTarget: { slugs } });
      },
    });
  };
  wireCards(view);

  const { paintMatch } = wireLibraryControls(view, data, counts, wireCards, initialShelfKey);
  paintMatch(shown);

  wireWorthSavingButtons(view, { onSaved: invalidateLibraryCache });

  if (backgroundRefresh || focusTarget) {
    restoreLibraryFocus(view, savedFocus, focusTarget);
  }
}

function revalidateLibrary(view) {
  if (revalidationPromise) return revalidationPromise;
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  revalidationAbortController = controller;
  const gen = ++revalidationGen;
  const previousSnapshot = cachedData ? JSON.stringify(cachedData) : null;
  revalidationPromise = api('/api/library', controller ? { signal: controller.signal } : {})
    .then((fresh) => {
      if (gen !== revalidationGen || !isOnLibraryRoute()) {
        return null;
      }
      const changed = previousSnapshot === null || JSON.stringify(fresh) !== previousSnapshot;
      cachedData = fresh;
      if (changed) {
        const savedFocus = captureLibraryFocus(view);
        renderLibraryData(view, fresh, { backgroundRefresh: true, savedFocus });
      }
      return fresh;
    })
    .catch((err) => {
      if (err?.name === 'AbortError' || gen !== revalidationGen) return null;
      throw err;
    })
    .finally(() => {
      if (revalidationAbortController === controller) revalidationAbortController = null;
      if (gen === revalidationGen) revalidationPromise = null;
    });
  return revalidationPromise;
}

export async function viewLibrary(options = {}) {
  const backgroundRefresh = Boolean(options && options.backgroundRefresh);
  const focusTarget = options && options.focusTarget ? options.focusTarget : null;
  if (libraryAbortController) {
    try { libraryAbortController.abort(); } catch {}
    libraryAbortController = null;
  }
  const gen = ++libraryFetchGen;

  setActiveTab('library');
  $('#reader-bar').hidden = true;
  clearReadingModeClasses();
  const view = $('#view');
  view.className = 'view';
  registerRouteCleanup(cleanupLibraryView);

  if (!backgroundRefresh && cachedData) {
    view.setAttribute('aria-busy', 'false');
    renderLibraryData(view, cachedData, { backgroundRefresh: false, focusTarget });
    revalidateLibrary(view).catch((err) => {
      logWarn('library', 'Background library refresh failed', err);
    });
    return;
  }

  if (!backgroundRefresh) {
    view.setAttribute('aria-busy', 'true');
    view.innerHTML = '<div class="empty" role="status"><span class="spinner" aria-hidden="true"></span><span class="sr-only">Loading library…</span></div>';
    announce('Loading library…');
  }

  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  libraryAbortController = controller;
  let data;
  try {
    data = await api('/api/library', controller ? { signal: controller.signal } : {});
  } catch (err) {
    if (err?.name === 'AbortError' || gen !== libraryFetchGen) return;
    throw err;
  } finally {
    if (libraryAbortController === controller) libraryAbortController = null;
    if (gen === libraryFetchGen) view.setAttribute('aria-busy', 'false');
  }
  if (gen !== libraryFetchGen || !isOnLibraryRoute()) return;
  cachedData = data;
  const savedFocus = (backgroundRefresh && !focusTarget) ? captureLibraryFocus(view) : null;
  renderLibraryData(view, data, { backgroundRefresh, focusTarget, savedFocus });
}

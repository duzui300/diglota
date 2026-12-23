import { $, $$, announce, bindConfirmAction, escapeHtml, fold, hostOf, shortenText, syncToggleGroup, toast } from '../lib/dom.js';
import { api } from '../lib/api.js';
import { emitLibraryChanged, onLibraryChanged, onPairChanged, onWordSaved } from '../lib/events.js';
import {
  refreshDuePill,
  registerRouteCleanup,
  setActiveTab,
  statusInfo,
  store,
} from '../lib/state.js';
import { clearReadingModeClasses } from '../components/shell.js';
import { baseName, targetName, targetTextAttrs } from '../lib/language.js';
import { restoreFocus } from '../lib/focus.js';
import { openImport, openSettings, openSharedLesson } from '../modals/modals.js';

const SHELF_FILTERS = [
  ['all', 'All'],
  ['unread', 'Unread'],
  ['reading', 'Started'],
  ['finished', 'Finished'],
];

const SORT_OPTIONS = [
  ['recommended', 'Recommended'],
  ['known', '% Known'],
  ['shortest', 'Shortest'],
  ['level', 'Level'],
  ['recent', 'Recent'],
];

const LEVEL_RANK = { A1: 1, A2: 2, B1: 3, B2: 4, C1: 5, C2: 6 };

let libraryFilter = store.get('libraryFilter', 'all');
let librarySort = store.get('librarySort', 'recommended');
let libraryQuery = '';
let cachedData = null;
let revalidationPromise = null;
let libraryConfirmCleanups = [];

function clearLibraryConfirmCleanups() {
  libraryConfirmCleanups.forEach((fn) => fn());
  libraryConfirmCleanups = [];
}

export function invalidateLibraryCache() {
  cachedData = null;
}

onLibraryChanged(invalidateLibraryCache);
onPairChanged(invalidateLibraryCache);
onWordSaved(invalidateLibraryCache);

function targetRatioOf(article) {
  const stats = article.stats || {};
  return Number(stats.target_ratio ?? stats.spanish_ratio ?? 0);
}

function articleMatchesFilter(article, filter) {
  const progress = article.progress || {};
  if (filter === 'unread') return !progress.completed && !(progress.position > 0.02);
  if (filter === 'reading') return !progress.completed && progress.position > 0.02;
  if (filter === 'finished') return !!progress.completed;
  return true;
}

function articleMatchesQuery(article, query) {
  if (!query) return true;
  const haystack = fold([
    article.title,
    article.author,
    article.preview,
    article.level,
    article.shelf,
    article.url ? hostOf(article.url) : '',
  ].filter(Boolean).join(' '));
  return haystack.includes(fold(query));
}

function knownRatioOf(article) {
  return Number((((article.coverage || {}).text || {}).token_ratio) || 0);
}

function levelRankOf(article) {
  const code = String(article.level || '').trim().toUpperCase().slice(0, 2);
  return LEVEL_RANK[code] || 99;
}

function recencyKeyOf(article) {
  const progress = article.progress || {};
  return String(
    progress.last_opened_at
    || progress.last_opened
    || progress.completed_at
    || article.date
    || '',
  );
}

function sortArticles(articles, sortKey) {
  if (sortKey === 'recommended') return articles;
  const copy = [...articles];
  if (sortKey === 'known') {
    copy.sort((a, b) => knownRatioOf(b) - knownRatioOf(a) || ((a.stats?.words || 0) - (b.stats?.words || 0)));
  } else if (sortKey === 'shortest') {
    copy.sort((a, b) => (a.stats?.words || 0) - (b.stats?.words || 0));
  } else if (sortKey === 'level') {
    copy.sort((a, b) => levelRankOf(a) - levelRankOf(b) || (targetRatioOf(a) - targetRatioOf(b)));
  } else if (sortKey === 'recent') {
    copy.sort((a, b) => {
      const ra = recencyKeyOf(a);
      const rb = recencyKeyOf(b);
      if (ra !== rb) return rb.localeCompare(ra);
      return Number(Boolean(b.imported)) - Number(Boolean(a.imported));
    });
  }
  return copy;
}

function sortLabelFor(sortKey) {
  const match = SORT_OPTIONS.find(([key]) => key === sortKey);
  return match ? match[1] : 'Recommended';
}

function libraryShelvesHtml(articles, query, sortKey) {
  if (!articles.length) {
    if (query) {
      return `<div class="empty"><h2>Nothing matches “${escapeHtml(query)}”</h2>
        <p>Searched titles, authors, sources, and levels.</p>
        <p style="margin-top:14px"><button type="button" class="btn ghost sm" id="library-search-clear">
          Clear the search</button></p></div>`;
    }
    return `<div class="empty"><h2>Nothing ${libraryFilter === 'finished' ? 'finished' : 'matches this filter'}</h2>
      <p>${libraryFilter === 'finished'
        ? 'Articles you mark as finished will collect here.'
        : 'Try switching back to All.'}</p></div>`;
  }

  if (sortKey !== 'recommended') {
    const ordered = sortArticles(articles, sortKey);
    return `<section class="shelf shelf-sorted">
      <div class="shelf-head"><h2>Sorted by ${escapeHtml(sortLabelFor(sortKey))}</h2>
        <span class="count">${ordered.length}</span></div>
      <div class="grid">${ordered.map(articleCard).join('')}</div>
    </section>`;
  }

  const shelves = new Map();
  for (const article of articles) {
    if (!shelves.has(article.shelf)) shelves.set(article.shelf, []);
    shelves.get(article.shelf).push(article);
  }
  return [...shelves].map(([shelf, group]) => `<section class="shelf">
      <div class="shelf-head"><h2>${escapeHtml(shelf)}</h2>
        <span class="count">${group.length}</span></div>
      <p class="shelf-desc">${escapeHtml(group[0].shelf_description || '')}</p>
      <div class="grid">${group.map(articleCard).join('')}</div>
    </section>`).join('');
}

function nextLesson(articles) {
  return articles.find((article) => {
    const progress = article.progress || {};
    return progress.position > 0.02 && !progress.completed;
  }) || articles.find((article) => !(article.progress || {}).completed) || articles[0];
}

function onboardingStripHtml(candidate) {
  if (store.get('onboardingDismissed', false)) return '';
  const llmReady = Boolean(statusInfo?.llm?.ready);
  const startHref = candidate ? `#/read/${encodeURIComponent(candidate.slug)}` : '#/library';
  return `<section class="onboarding-strip" id="onboarding-strip" aria-label="Getting started">
    <div class="onboarding-head">
      <span class="onboarding-kicker">Getting started</span>
      <div class="onboarding-actions">
        <button type="button" class="btn primary xs" id="onboarding-weave">+ Weave your own</button>
        ${llmReady ? '' : '<button type="button" class="btn ghost xs" id="onboarding-connect-ai">Connect an AI model</button>'}
        <button type="button" class="btn ghost xs" id="onboarding-dismiss" aria-label="Dismiss getting started guide">Dismiss</button>
      </div>
    </div>
    <ol class="onboarding-steps">
      <li>
        <span class="step-num">1</span>
        <div>
          <a href="${startHref}"><strong>Read a starter lesson</strong></a>
          <span class="small muted">Begin with light ${escapeHtml(targetName())} woven into ${escapeHtml(baseName())}.</span>
        </div>
      </li>
      <li>
        <span class="step-num">2</span>
        <div>
          <strong>Click any word to save</strong>
          <span class="small muted">Instant offline glosses build your personal deck as you read.</span>
        </div>
      </li>
      <li>
        <span class="step-num">3</span>
        <div>
          <a href="#/review"><strong>Spaced review</strong></a>
          <span class="small muted">Short review sessions lock words in for your next article.</span>
        </div>
      </li>
    </ol>
  </section>`;
}

function featuredLessonHtml(article, allRead) {
  const coverage = article.coverage || {};
  const text = coverage.text || {};
  const known = Math.round((text.token_ratio || 0) * 100);
  const ratio = Math.round(targetRatioOf(article) * 100);
  const progress = article.progress || {};
  const band = coverage.band || 'immersion';
  const started = progress.position > 0.02 && !progress.completed;
  const hasDeck = (text.types || 0) > 0 && known > 0;
  const advice = coverage.advice || '';
  const langLabel = targetName();
  const heading = allRead ? 'Everything here is read'
    : started ? 'Pick up where you left off'
    : 'The next lesson';
  const note = allRead
    ? 'Nothing on the shelves is unread. This is a good one to come back to.'
    : started
      ? 'You were partway through this one, and a little further is a fair place to stop.'
      : `The first lesson here you have not opened. Its shelf says how much ${langLabel} it asks of you.`;
  return `<section class="library-feature" aria-labelledby="feature-title">
    <a class="cover" href="#/read/${encodeURIComponent(article.slug)}">
      <div>
        <h2>${escapeHtml(article.title)}</h2>
        ${article.author ? `<div class="byline">${escapeHtml(article.author)}</div>` : ''}
        <div class="cover-meta">
          <span>${ratio}% ${escapeHtml(langLabel)}</span>
          <span>${article.stats.words} words</span>
          ${article.level ? `<span>${escapeHtml(article.level)}</span>` : ''}
        </div>
      </div>
      ${article.preview ? `<p class="cover-quote">“${escapeHtml(shortenText(article.preview, 130))}”</p>` : '<span></span>'}
      <div class="cover-foot">
        ${hasDeck ? `<span class="chip">${known}% of the ${escapeHtml(langLabel)} known</span>` : '<span></span>'}
        ${progress.completed
          ? '<span class="complete-tick">Read</span>'
          : started
            ? `<span class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(progress.position * 100)}" aria-label="Reading progress for ${escapeHtml(article.title)}" title="Where you left off"><i style="width:${Math.round(progress.position * 100)}%" aria-hidden="true"></i></span>`
            : ''}
      </div>
    </a>
    <div class="feature-side">
      <h2 id="feature-title">${heading}</h2>
      <p>${escapeHtml(note)}${advice ? ` ${escapeHtml(advice)}` : ''}</p>
      ${hasDeck ? `<div class="read-line">
        <span class="read-label">${known}% of the ${escapeHtml(langLabel)} known</span>
        <span class="bar band-${escapeHtml(band)}" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.min(known, 100)}" aria-label="${escapeHtml(langLabel)} vocabulary known for ${escapeHtml(article.title)}" title="${escapeHtml(advice)}"><i style="width:${Math.min(known, 100)}%" aria-hidden="true"></i></span>
      </div>` : ''}
      <a class="btn primary" href="#/read/${encodeURIComponent(article.slug)}">${allRead ? 'Read it again' : 'Open the next lesson'}</a>
    </div>
  </section>`;
}

function articleCard(article) {
  const coverage = article.coverage || {};
  const text = coverage.text || {};
  const known = Math.round((text.token_ratio || 0) * 100);
  const ratio = Math.round(targetRatioOf(article) * 100);
  const progress = article.progress || {};
  const band = coverage.band || 'immersion';
  const hasDeck = (text.types || 0) > 0 && known > 0;
  const langLabel = targetName();
  return `<article class="card" data-slug="${escapeHtml(article.slug)}">
    <a class="card-open" href="#/read/${encodeURIComponent(article.slug)}">
      <h3>${escapeHtml(article.title)}</h3>
      ${article.author ? `<div class="byline">${escapeHtml(article.author)}</div>` : ''}
      ${article.preview ? `<p class="preview">${escapeHtml(shortenText(article.preview, 90))}</p>` : ''}
      <div class="meta">
        <span class="chip">${ratio}% ${escapeHtml(langLabel)}</span>
        <span class="chip">${article.stats.words} words</span>
        ${article.level ? `<span class="chip" title="Estimated level of the ${escapeHtml(langLabel)}">${escapeHtml(article.level)}</span>` : ''}
        ${hasDeck ? `<span class="chip accent" title="${escapeHtml(coverage.advice || '')}">
          ${known}% of ${escapeHtml(langLabel)} known</span>` : ''}
        ${article.imported ? '<span class="chip imported">woven</span>' : ''}
        ${progress.completed ? '<span class="complete-tick">Read</span>' : ''}
      </div>
      ${hasDeck ? `<div class="bar thin band-${escapeHtml(band)}"
          role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.min(known, 100)}"
          aria-label="${escapeHtml(langLabel)} vocabulary known for ${escapeHtml(article.title)}"
          title="${known}% of the ${escapeHtml(langLabel)} words in this article are already in your deck">
        <i style="width:${Math.min(known, 100)}%" aria-hidden="true"></i></div>` : ''}
      ${!progress.completed && progress.position > 0.02
        ? `<div class="bar thin" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(progress.position * 100)}" aria-label="Reading progress for ${escapeHtml(article.title)}" title="Where you left off"><i style="width:${Math.round(progress.position * 100)}%" aria-hidden="true"></i></div>` : ''}
    </a>
    ${article.imported ? `<div class="card-foot">
      <button type="button" class="btn ghost xs danger-hover" data-remove-lesson="${escapeHtml(article.slug)}"
              aria-label="Remove ${escapeHtml(article.title)}"
              title="Delete this lesson file and its reading progress. Saved words stay in your deck.">Remove</button>
    </div>` : ''}
  </article>`;
}

function captureLibraryFocus(view) {
  if (typeof document === 'undefined' || !view) return null;
  const active = document.activeElement;
  if (!active || active === view || !view.contains(active)) return null;
  const state = {
    id: active.id || '',
    selectionStart: null,
    selectionEnd: null,
    cardSlug: '',
    cardControl: '',
    filterKey: '',
    worthLemma: '',
  };
  if (active.id === 'library-search' && typeof active.selectionStart === 'number') {
    state.selectionStart = active.selectionStart;
    state.selectionEnd = active.selectionEnd;
  }
  const card = typeof active.closest === 'function' ? active.closest('.card[data-slug]') : null;
  if (card) {
    state.cardSlug = card.dataset.slug || '';
    if (active.classList && active.classList.contains('card-open')) {
      state.cardControl = '.card-open';
    } else if (active.hasAttribute && active.hasAttribute('data-remove-lesson')) {
      state.cardControl = '[data-remove-lesson]';
    }
  }
  if (active.dataset && active.dataset.filter) state.filterKey = active.dataset.filter;
  if (active.dataset && active.dataset.worth) state.worthLemma = active.dataset.worth;
  return state;
}

function findCardBySlug(view, slug) {
  if (!view || !slug) return null;
  return $$('.card[data-slug]', view).find((el) => el.dataset.slug === slug) || null;
}

function focusEmptyHeadingOrView(view) {
  const heading = $('.empty h1, .empty h2', view);
  if (heading) {
    if (!heading.hasAttribute('tabindex')) heading.setAttribute('tabindex', '-1');
    restoreFocus(heading, view);
    return;
  }
  restoreFocus(view, view);
}

function restoreLibraryFocus(view, savedFocus, focusTarget) {
  if (!view) return;
  if (focusTarget) {
    const slugs = Array.isArray(focusTarget.slugs) ? focusTarget.slugs : [];
    for (const slug of slugs) {
      const card = findCardBySlug(view, slug);
      const openLink = card ? $('.card-open', card) : null;
      if (openLink) {
        restoreFocus(openLink, view);
        return;
      }
    }
    const searchEl = $('#library-search', view);
    if (searchEl) {
      restoreFocus(searchEl, view);
      return;
    }
    focusEmptyHeadingOrView(view);
    return;
  }

  if (!savedFocus) return;
  let target = null;
  if (savedFocus.id) {
    const byId = typeof document !== 'undefined' ? document.getElementById(savedFocus.id) : null;
    if (byId && view.contains(byId)) target = byId;
  }
  if (!target && savedFocus.cardSlug) {
    const card = findCardBySlug(view, savedFocus.cardSlug);
    if (card) {
      target = (savedFocus.cardControl ? $(savedFocus.cardControl, card) : null) || $('.card-open', card);
    }
  }
  if (!target && savedFocus.filterKey) {
    target = $$('[data-filter]', view).find((el) => el.dataset.filter === savedFocus.filterKey) || null;
  }
  if (!target && savedFocus.worthLemma) {
    target = $$('[data-worth]', view).find((el) => el.dataset.worth === savedFocus.worthLemma) || null;
  }

  if (target) {
    restoreFocus(target, view);
    if (
      target.id === 'library-search'
      && savedFocus.selectionStart !== null
      && typeof target.setSelectionRange === 'function'
    ) {
      try {
        target.setSelectionRange(savedFocus.selectionStart, savedFocus.selectionEnd);
      } catch {}
    }
    return;
  }
  const fallbackSearch = $('#library-search', view);
  if (fallbackSearch) {
    restoreFocus(fallbackSearch, view);
    return;
  }
  focusEmptyHeadingOrView(view);
}

function isOnLibraryRoute() {
  return typeof location === 'undefined' || !location.hash || location.hash === '#/library';
}

function renderLibraryData(view, data, { backgroundRefresh = false, focusTarget = null, savedFocus = null } = {}) {
  clearLibraryConfirmCleanups();

  if (!data.articles.length) {
    const langLabel = targetName();
    view.innerHTML = `
      ${data.words === 0 ? onboardingStripHtml(null) : ''}
      <div class="empty empty-library">
        <h1>Your ${escapeHtml(langLabel)} shelf is empty</h1>
        <p>Weave any web article, <code>.epub</code> chapter, or pasted text into a bilingual lesson,
        or open a shared lesson file offline.</p>
        <div class="row empty-ctas">
          <button type="button" class="btn primary" id="empty-import">+ Weave a lesson</button>
          <button type="button" class="btn" id="empty-share">Open a shared lesson</button>
          <button type="button" class="btn ghost" id="empty-settings">Settings</button>
        </div>
      </div>`;
    $('#empty-import', view)?.addEventListener('click', () => openImport());
    $('#empty-share', view)?.addEventListener('click', openSharedLesson);
    $('#empty-settings', view)?.addEventListener('click', openSettings);
    $('#onboarding-weave', view)?.addEventListener('click', () => openImport());
    $('#onboarding-connect-ai', view)?.addEventListener('click', openSettings);
    $('#onboarding-dismiss', view)?.addEventListener('click', () => {
      store.set('onboardingDismissed', true);
      $('#onboarding-strip', view)?.remove();
      restoreFocus($('#empty-import', view), view);
    });
    if (backgroundRefresh || focusTarget) {
      restoreLibraryFocus(view, savedFocus, focusTarget);
    }
    return;
  }

  const counts = {};
  for (const [key] of SHELF_FILTERS) {
    counts[key] = data.articles.filter((a) => articleMatchesFilter(a, key)).length;
  }
  if (!SORT_OPTIONS.some(([k]) => k === librarySort)) librarySort = 'recommended';

  const query = libraryQuery.trim();
  const isFiltered = libraryFilter !== 'all' || Boolean(query);
  const shown = data.articles.filter((a) => articleMatchesFilter(a, libraryFilter)
    && articleMatchesQuery(a, query));

  const readCount = counts.finished;
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const candidate = nextLesson(data.articles);
  const allRead = data.articles.every((article) => (article.progress || {}).completed);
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
        <span>${readCount} finished</span>
        <span>${plural(data.words, 'word', 'words')} saved</span>
      </p>
      <p class="library-note">Shelves run from mostly-${escapeHtml(baseName())} to ${escapeHtml(langLabel)}-dominant, so you can pick the next thing you can comfortably read.</p>
    </div>`);

  parts.push(`<div id="library-feature-wrap" ${isFiltered ? 'hidden' : ''}>${featuredLessonHtml(candidate, allRead)}</div>`);

  parts.push(`<div class="library-toolbar">
    <div class="row filter-row" role="group" aria-label="Filter articles">
      ${SHELF_FILTERS.map(([key, label]) => {
        const active = key === libraryFilter;
        return `
        <button type="button" class="choice sm ${active ? 'active' : ''}" data-filter="${escapeHtml(key)}" aria-pressed="${active ? 'true' : 'false'}">
          ${escapeHtml(label)} <span class="muted">${counts[key]}</span>
        </button>`;
      }).join('')}
    </div>
    <div class="library-tools">
      <span class="small muted" id="library-match" aria-live="polite"></span>
      <select id="library-sort" class="library-sort" aria-label="Sort lessons">
        ${SORT_OPTIONS.map(([key, label]) => `<option value="${escapeHtml(key)}" ${key === librarySort ? 'selected' : ''}>${escapeHtml(label)}</option>`).join('')}
      </select>
      <input type="search" id="library-search" class="library-search"
             placeholder="Search titles, authors, sources…" aria-label="Search the library"
             value="${escapeHtml(libraryQuery)}">
      <button type="button" class="btn ghost sm" id="btn-open-share"
              title="Open a shared lesson file (.md)">Open a shared lesson</button>
    </div>
  </div>`);

  parts.push(`<div id="library-shelves">${libraryShelvesHtml(shown, query, librarySort)}</div>`);

  if ((data.worth_saving || []).length) {
    parts.push(`<div id="library-worth-wrap" ${libraryFilter === 'all' ? '' : 'hidden'}><div class="panel worth">
      <h2>Words you keep looking up</h2>
      <p class="panel-sub">You have looked these up more than once and not saved them yet.
        That usually means they have not stuck.</p>
      <div class="row">
        ${data.worth_saving.map((word) => `<button type="button" class="btn sm" data-worth="${escapeHtml(word.lemma)}"
            data-gloss="${escapeHtml(word.gloss || '')}" data-term="${escapeHtml(word.term)}"
            data-context="${escapeHtml(word.context || '')}" data-slug="${escapeHtml(word.article_slug || '')}"
            title="Looked up ${word.times} times">
          <span ${targetTextAttrs()}>${escapeHtml(word.term)}</span> <span class="muted">${word.times}×</span></button>`).join('')}
      </div>
    </div></div>`);
  }

  view.innerHTML = parts.join('');

  $('#onboarding-weave', view)?.addEventListener('click', () => openImport());
  $('#onboarding-connect-ai', view)?.addEventListener('click', openSettings);
  $('#onboarding-dismiss', view)?.addEventListener('click', () => {
    store.set('onboardingDismissed', true);
    $('#onboarding-strip', view)?.remove();
    const heading = $('.page-head h1', view);
    if (heading && !heading.hasAttribute('tabindex')) heading.setAttribute('tabindex', '-1');
    restoreFocus(heading || $('#library-search', view), view);
  });

  const openShare = $('#btn-open-share', view);
  if (openShare) openShare.addEventListener('click', openSharedLesson);

  const wireCards = (scope) => {
    clearLibraryConfirmCleanups();
    $$('[data-remove-lesson]', scope).forEach((button) => {
      const handle = bindConfirmAction(button, {
        confirmText: 'Remove it?',
        confirmAriaLabel: button.getAttribute('aria-label') ? `${button.getAttribute('aria-label')} — press again to confirm` : '',
        announceMessage: 'Press again to remove this lesson, or Escape to cancel.',
        stopPropagation: true,
        onConfirm: async () => {
          button.disabled = true;
          const slug = button.dataset.removeLesson;
          const cards = $$('.card[data-slug]', view);
          const idx = cards.findIndex((card) => card.dataset.slug === slug);
          const nextSlug = idx >= 0 && idx + 1 < cards.length ? cards[idx + 1].dataset.slug : '';
          const prevSlug = idx > 0 ? cards[idx - 1].dataset.slug : '';
          try {
            const result = await api(`/api/article/${encodeURIComponent(slug)}`,
              { method: 'DELETE' });
            invalidateLibraryCache();
            emitLibraryChanged();
            toast(`Removed. Your ${result.words_kept} saved words stay in the deck.`);
            await viewLibrary({
              backgroundRefresh: true,
              focusTarget: { slugs: [nextSlug, prevSlug].filter(Boolean) },
            });
          } catch (err) {
            button.disabled = false;
            handle.disarm();
            toast(err.message, 'err');
          }
        },
      });
      libraryConfirmCleanups.push(handle.destroy);
    });
  };
  wireCards(view);

  const search = $('#library-search', view);
  const sortEl = $('#library-sort', view);
  const match = $('#library-match', view);
  const featureWrap = $('#library-feature-wrap', view);
  const worthWrap = $('#library-worth-wrap', view);

  const filtered = () => {
    const articles = (cachedData && cachedData.articles) || [];
    const q = libraryQuery.trim();
    return articles.filter((a) => articleMatchesFilter(a, libraryFilter) && articleMatchesQuery(a, q));
  };

  const paintMatch = (rows) => {
    if (!match) return;
    const total = ((cachedData && cachedData.articles) || []).length;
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

    const rows = filtered();
    host.innerHTML = libraryShelvesHtml(rows, q, librarySort);
    paintMatch(rows);
    wireCards(host);
    const clear = $('#library-search-clear', host);
    if (clear) clear.addEventListener('click', () => setQuery(''));
  };

  const setQuery = (value) => {
    libraryQuery = value;
    if (search) search.value = value;
    refilter();
    if (search) search.focus();
  };

  $$('[data-filter]', view).forEach((button) => button.addEventListener('click', () => {
    libraryFilter = button.dataset.filter;
    store.set('libraryFilter', libraryFilter);
    refilter();
  }));
  if (sortEl) {
    sortEl.addEventListener('change', () => {
      librarySort = sortEl.value;
      store.set('librarySort', librarySort);
      refilter();
    });
  }

  paintMatch(shown);
  if (search) {
    search.addEventListener('input', () => { libraryQuery = search.value; refilter(); });
    search.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.stopPropagation();
      setQuery('');
    });
  }

  $$('[data-worth]', view).forEach((button) => button.addEventListener('click', async (event) => {
    event.stopPropagation();
    try {
      const result = await api('/api/word/save', {
        method: 'POST',
        body: {
          term: button.dataset.term,
          lemma: button.dataset.worth,
          gloss: button.dataset.gloss || null,
          article_slug: button.dataset.slug || null,
          context: button.dataset.context || null,
        },
      });
      invalidateLibraryCache();
      button.disabled = true;
      button.innerHTML = `${escapeHtml(button.dataset.term)} saved`;
      toast(`Saved. Your deck now holds ${result.total} words.`);
      refreshDuePill();
    } catch (err) { toast(err.message, 'err'); }
  }));

  if (backgroundRefresh || focusTarget) {
    restoreLibraryFocus(view, savedFocus, focusTarget);
  }
}

function revalidateLibrary(view) {
  if (revalidationPromise) return revalidationPromise;
  const previousSnapshot = cachedData ? JSON.stringify(cachedData) : null;
  revalidationPromise = api('/api/library')
    .then((fresh) => {
      if (!isOnLibraryRoute()) {
        cachedData = fresh;
        return fresh;
      }
      const changed = previousSnapshot === null || JSON.stringify(fresh) !== previousSnapshot;
      cachedData = fresh;
      if (changed) {
        const savedFocus = captureLibraryFocus(view);
        renderLibraryData(view, fresh, { backgroundRefresh: true, savedFocus });
      }
      return fresh;
    })
    .finally(() => {
      revalidationPromise = null;
    });
  return revalidationPromise;
}

export async function viewLibrary(options = {}) {
  const backgroundRefresh = Boolean(options && options.backgroundRefresh);
  const focusTarget = options && options.focusTarget ? options.focusTarget : null;
  setActiveTab('library');
  $('#reader-bar').hidden = true;
  clearReadingModeClasses();
  const view = $('#view');
  view.className = 'view';
  registerRouteCleanup(clearLibraryConfirmCleanups);

  if (!backgroundRefresh && cachedData) {
    view.setAttribute('aria-busy', 'false');
    renderLibraryData(view, cachedData, { backgroundRefresh: false, focusTarget });
    revalidateLibrary(view).catch(() => {});
    return;
  }

  if (!backgroundRefresh) {
    view.setAttribute('aria-busy', 'true');
    view.innerHTML = '<div class="empty" role="status"><span class="spinner" aria-hidden="true"></span><span class="sr-only">Loading library…</span></div>';
    announce('Loading library…');
  }

  let data;
  try {
    data = await api('/api/library');
  } finally {
    view.setAttribute('aria-busy', 'false');
  }
  if (backgroundRefresh && !isOnLibraryRoute()) {
    return;
  }
  cachedData = data;
  const savedFocus = (backgroundRefresh && !focusTarget) ? captureLibraryFocus(view) : null;
  renderLibraryData(view, data, { backgroundRefresh, focusTarget, savedFocus });
}

import { escapeHtml, shortenText } from '../../lib/dom.js';
import { baseName, targetName, targetTextAttrs } from '../../lib/language.js';
import { statusInfo, store } from '../../lib/state.js';
import { SHELF_FILTERS, SORT_OPTIONS, sortArticles, sortLabelFor, targetRatioOf } from './query.js';

export function articleCard(article) {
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

export function libraryShelvesHtml(articles, query, sortKey, activeFilter = 'all') {
  if (!articles.length) {
    if (query) {
      return `<div class="empty"><h2>Nothing matches “${escapeHtml(query)}”</h2>
        <p>Searched titles, authors, sources, and levels.</p>
        <p style="margin-top:14px"><button type="button" class="btn ghost sm" id="library-search-clear">
          Clear the search</button></p></div>`;
    }
    return `<div class="empty"><h2>Nothing ${activeFilter === 'finished' ? 'finished' : 'matches this filter'}</h2>
      <p>${activeFilter === 'finished'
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

export function onboardingStripHtml(candidate) {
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

export function featuredLessonHtml(article, allRead) {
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

export function emptyLibraryHtml(data) {
  const langLabel = targetName();
  return `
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
}

export function libraryToolbarHtml({ counts, libraryFilter, librarySort, libraryQuery }) {
  return `<div class="library-toolbar">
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
  </div>`;
}

export function worthSavingPanelHtml(worthSaving, activeFilter) {
  if (!(worthSaving || []).length) return '';
  return `<div id="library-worth-wrap" ${activeFilter === 'all' ? '' : 'hidden'}><div class="panel worth">
      <h2>Words you keep looking up</h2>
      <p class="panel-sub">You have looked these up more than once and not saved them yet.
        That usually means they have not stuck.</p>
      <div class="row">
        ${worthSaving.map((word) => `<button type="button" class="btn sm" data-worth="${escapeHtml(word.lemma)}"
            data-gloss="${escapeHtml(word.gloss || '')}" data-term="${escapeHtml(word.term)}"
            data-context="${escapeHtml(word.context || '')}" data-slug="${escapeHtml(word.article_slug || '')}"
            title="Looked up ${word.times} times">
          <span ${targetTextAttrs()}>${escapeHtml(word.term)}</span> <span class="muted">${word.times}×</span></button>`).join('')}
      </div>
    </div></div>`;
}

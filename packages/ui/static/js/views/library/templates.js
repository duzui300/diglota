import { escapeHtml, shortenText } from '../../lib/dom.js';
import {
  baseName,
  getAllSupportedPairs,
  getLanguagePair,
  pairLabel,
  targetName,
  targetTextAttrs,
} from '../../lib/language.js';
import { statusInfo, store } from '../../lib/state.js';
import { SHELF_FILTERS, SORT_OPTIONS, sortArticles, sortLabelFor, targetRatioOf } from './query.js';
import {
  isZeroStarterPair,
  recommendedStarterPairId,
  starterPresetsForPair,
} from './starter-presets.js';

function articleCardMetrics(article) {
  const coverage = article.coverage || {};
  const text = coverage.text || {};
  const known = Math.round((text.token_ratio || 0) * 100);
  const ratio = Math.round(targetRatioOf(article) * 100);
  const progress = article.progress || {};
  const band = coverage.band || 'immersion';
  const hasDeck = (text.types || 0) > 0 && known > 0;
  const started = !progress.completed && progress.position > 0.02;
  const advice = coverage.advice || '';
  const langLabel = targetName();
  return { coverage, known, ratio, progress, band, hasDeck, started, advice, langLabel };
}

function progressBarHtml({ tag = 'div', className, value, label, title, decorative = false }) {
  if (decorative) {
    const titleAttr = title ? ` title="${escapeHtml(title)}"` : '';
    return `<${tag} class="${className}" aria-hidden="true"${titleAttr}><i style="width:${value}%" aria-hidden="true"></i></${tag}>`;
  }
  return `<${tag} class="${className}" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${value}" aria-label="${escapeHtml(label)}" title="${escapeHtml(title)}"><i style="width:${value}%" aria-hidden="true"></i></${tag}>`;
}

function vocabProgressBarHtml(article, metrics, { tag = 'div', className = 'bar thin', title, decorative = false } = {}) {
  if (!metrics.hasDeck) return '';
  const value = Math.min(metrics.known, 100);
  const barTitle = title !== undefined
    ? title
    : `${metrics.known}% of the ${metrics.langLabel} words in this article are already in your deck`;
  return progressBarHtml({
    tag,
    className: `${className} band-${escapeHtml(metrics.band)}`,
    value,
    label: `${metrics.langLabel} vocabulary known for ${article.title}`,
    title: barTitle,
    decorative,
  });
}

function readingProgressBarHtml(article, metrics, { tag = 'div', className = 'bar thin', decorative = false } = {}) {
  if (!metrics.started) return '';
  const value = Math.round(metrics.progress.position * 100);
  const barHtml = progressBarHtml({
    tag,
    className,
    value,
    label: `Reading progress for ${article.title}`,
    title: 'Where you left off',
    decorative,
  });
  return decorative ? `${barHtml}<span class="sr-only">Reading progress: ${value}%</span>` : barHtml;
}

export function articleCard(article) {
  const metrics = articleCardMetrics(article);
  const { known, ratio, progress, hasDeck, advice, langLabel } = metrics;
  return `<article class="card" data-slug="${escapeHtml(article.slug)}">
    <a class="card-open" href="#/read/${encodeURIComponent(article.slug)}">
      <h3 dir="auto">${escapeHtml(article.title)}</h3>
      ${article.author ? `<div class="byline" dir="auto">${escapeHtml(article.author)}</div>` : ''}
      ${article.preview ? `<p class="preview" dir="auto">${escapeHtml(shortenText(article.preview, 90))}</p>` : ''}
      <div class="meta">
        <span class="chip">${ratio}% ${escapeHtml(langLabel)}</span>
        <span class="chip">${article.stats.words} words</span>
        ${article.level ? `<span class="chip" title="Estimated level of the ${escapeHtml(langLabel)}">${escapeHtml(article.level)}</span>` : ''}
        ${hasDeck ? `<span class="chip accent" title="${escapeHtml(advice)}">
          ${known}% of ${escapeHtml(langLabel)} known</span>` : ''}
        ${article.imported ? '<span class="chip imported">woven</span>' : ''}
        ${progress.completed ? '<span class="complete-tick">Read</span>' : ''}
      </div>
      ${vocabProgressBarHtml(article, metrics, { decorative: true })}
      ${readingProgressBarHtml(article, metrics, { decorative: true })}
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
  const llmReady = Boolean(statusInfo?.llm?.weave?.ready || statusInfo?.llm?.ready);
  const firstStepHtml = candidate
    ? `<a href="#/read/${encodeURIComponent(candidate.slug)}"><strong>Read a starter lesson</strong></a>
          <span class="small muted">Begin with light ${escapeHtml(targetName())} woven into ${escapeHtml(baseName())}.</span>`
    : `<strong>Weave your first ${escapeHtml(targetName())} lesson</strong>
          <span class="small muted">Pick an A1–B1 ${escapeHtml(baseName())} starter preset below or weave any article into ${escapeHtml(targetName())}.</span>`;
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
          ${firstStepHtml}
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
  const metrics = articleCardMetrics(article);
  const { known, ratio, progress, hasDeck, started, advice, langLabel } = metrics;
  const heading = allRead ? 'Everything here is read'
    : started ? 'Pick up where you left off'
    : 'The next lesson';
  const note = allRead
    ? 'Nothing on the shelves is unread. This is a good one to come back to.'
    : started
      ? 'You were partway through this one, and a little further is a fair place to stop.'
      : `The first lesson here you have not opened. Its shelf says how much ${langLabel} it asks of you.`;
  const coverStatus = progress.completed
    ? '<span class="complete-tick">Read</span>'
    : readingProgressBarHtml(article, metrics, { tag: 'span', className: 'bar', decorative: true });
  return `<section class="library-feature" aria-labelledby="feature-title">
    <a class="cover" href="#/read/${encodeURIComponent(article.slug)}">
      <div>
        <h2 dir="auto">${escapeHtml(article.title)}</h2>
        ${article.author ? `<div class="byline" dir="auto">${escapeHtml(article.author)}</div>` : ''}
        <div class="cover-meta">
          <span>${ratio}% ${escapeHtml(langLabel)}</span>
          <span>${article.stats.words} words</span>
          ${article.level ? `<span>${escapeHtml(article.level)}</span>` : ''}
        </div>
      </div>
      ${article.preview ? `<p class="cover-quote" dir="auto">“${escapeHtml(shortenText(article.preview, 130))}”</p>` : '<span></span>'}
      <div class="cover-foot">
        ${hasDeck ? `<span class="chip">${known}% of the ${escapeHtml(langLabel)} known</span>` : '<span></span>'}
        ${coverStatus}
      </div>
    </a>
    <div class="feature-side">
      <h2 id="feature-title">${heading}</h2>
      <p>${escapeHtml(note)}${advice ? ` ${escapeHtml(advice)}` : ''}</p>
      ${hasDeck ? `<div class="read-line">
        <span class="read-label">${known}% of the ${escapeHtml(langLabel)} known</span>
        ${vocabProgressBarHtml(article, metrics, { tag: 'span', className: 'bar', title: advice })}
      </div>` : ''}
      <a class="btn primary" href="#/read/${encodeURIComponent(article.slug)}">${allRead ? 'Read it again' : 'Open the next lesson'}</a>
    </div>
  </section>`;
}

function starterPairDisplayName(pairId) {
  const match = (getAllSupportedPairs() || []).find((p) => String(p?.id || '').toLowerCase() === String(pairId || '').toLowerCase());
  return match ? pairLabel(match) : pairId;
}

export function emptyLibraryHtml(data) {
  const pair = getLanguagePair();
  const langLabel = targetName(pair);
  const bName = baseName(pair);
  const starterOpts = { articles: data?.articles };
  const zeroStarter = isZeroStarterPair(pair, starterOpts);
  const llmReady = Boolean(statusInfo?.llm?.weave?.ready || statusInfo?.llm?.ready);
  const presets = starterPresetsForPair(pair);
  const starterPairId = recommendedStarterPairId(pair, starterOpts);
  const starterPairName = starterPairDisplayName(starterPairId);

  const introText = zeroStarter
    ? `${escapeHtml(pairLabel(pair))} does not include built-in starter lessons yet. Launch a curated ${escapeHtml(bName)} starter below to weave into ${escapeHtml(langLabel)}, or import any article, <code>.epub</code> chapter, or shared lesson file.`
    : `Weave any web article, <code>.epub</code> chapter, or pasted text into a bilingual lesson, or open a shared lesson file offline.`;

  const presetsHtml = `<div class="panel empty-starter-presets" data-zero-starter-presets="${zeroStarter ? '1' : '0'}" style="margin:20px auto 0;max-width:760px;text-align:start">
      <div class="row" style="justify-content:space-between;align-items:baseline;margin-bottom:8px">
        <h2 style="margin:0;font-size:1rem">Starter presets for ${escapeHtml(pairLabel(pair))}</h2>
        <span class="small muted">A1–B1 · prefills the weave form</span>
      </div>
      <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px">
        ${presets.map((preset) => `
          <button type="button" class="card" data-starter-preset="${escapeHtml(preset.id)}" data-starter-level="${escapeHtml(preset.level)}" style="text-align:start;cursor:pointer;padding:12px">
            <span class="meta" style="margin-bottom:6px"><span class="chip">${escapeHtml(preset.level)}</span></span>
            <strong dir="auto" style="display:block;margin-bottom:4px">${escapeHtml(preset.title)}</strong>
            <span class="small muted" dir="auto">${escapeHtml(preset.summary)}</span>
          </button>`).join('')}
      </div>
    </div>`;

  const noAiFallbackHtml = llmReady ? '' : `<div class="panel empty-no-ai-fallback" style="margin:14px auto 0;max-width:760px;text-align:start">
      <p class="small" style="margin:0 0 10px"><strong>No AI model connected yet.</strong> Connect a model to weave ${escapeHtml(pairLabel(pair))} lessons, open a shared <code>.md</code> lesson offline, or switch to a pair with built-in starter lessons.</p>
      <div class="row">
        <button type="button" class="btn primary sm" id="empty-connect-ai">Connect an AI model</button>
        <button type="button" class="btn sm" data-empty-share-fallback="1">Open a shared lesson</button>
        <button type="button" class="btn ghost sm" data-switch-starter-pair="${escapeHtml(starterPairId)}">Try ${escapeHtml(starterPairName)} starters</button>
      </div>
    </div>`;

  return `
      ${data.words === 0 ? onboardingStripHtml(null) : ''}
      <div class="empty empty-library" data-empty-pair="${escapeHtml(pair?.id || '')}" data-zero-starter="${zeroStarter ? '1' : '0'}">
        <h1>Your ${escapeHtml(langLabel)} shelf is empty</h1>
        <p>${introText}</p>
        <div class="row empty-ctas">
          <button type="button" class="btn primary" id="empty-import">+ Weave a lesson</button>
          <button type="button" class="btn" id="empty-share">Open a shared lesson</button>
          <button type="button" class="btn ghost" id="empty-settings">Settings</button>
        </div>
        ${presetsHtml}
        ${noAiFallbackHtml}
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

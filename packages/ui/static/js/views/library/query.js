import { fold, hostOf } from '../../lib/dom.js';

export const SHELF_FILTERS = [
  ['all', 'All'],
  ['unread', 'Unread'],
  ['reading', 'Started'],
  ['finished', 'Finished'],
];

export const SORT_OPTIONS = [
  ['recommended', 'Recommended'],
  ['known', '% Known'],
  ['shortest', 'Shortest'],
  ['level', 'Level'],
  ['recent', 'Recent'],
];

export const LEVEL_RANK = { A1: 1, A2: 2, B1: 3, B2: 4, C1: 5, C2: 6 };

export function targetRatioOf(article) {
  const stats = article.stats || {};
  return Number(stats.target_ratio ?? stats.spanish_ratio ?? 0);
}

export function articleMatchesFilter(article, filter) {
  const progress = article.progress || {};
  if (filter === 'unread') return !progress.completed && !(progress.position > 0.02);
  if (filter === 'reading') return !progress.completed && progress.position > 0.02;
  if (filter === 'finished') return !!progress.completed;
  return true;
}

const articleHaystackCache = new WeakMap();

export function articleSearchHaystack(article) {
  if (!article || typeof article !== 'object') return '';
  const cached = articleHaystackCache.get(article);
  if (cached !== undefined) return cached;
  const haystack = fold([
    article.title,
    article.author,
    article.preview,
    article.level,
    article.shelf,
    article.url ? hostOf(article.url) : '',
  ].filter(Boolean).join(' '));
  articleHaystackCache.set(article, haystack);
  return haystack;
}

export function foldSearchQuery(query) {
  const trimmed = String(query || '').trim();
  return trimmed ? fold(trimmed) : '';
}

export function articleMatchesFoldedQuery(article, foldedQuery) {
  if (!foldedQuery) return true;
  return articleSearchHaystack(article).includes(foldedQuery);
}

export function articleMatchesQuery(article, query) {
  if (!query) return true;
  return articleMatchesFoldedQuery(article, foldSearchQuery(query));
}

export function filterArticles(articles, filter, query) {
  const foldedQuery = foldSearchQuery(query);
  return (articles || []).filter(
    (article) => articleMatchesFilter(article, filter) && articleMatchesFoldedQuery(article, foldedQuery),
  );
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

export function sortArticles(articles, sortKey) {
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

export function sortLabelFor(sortKey) {
  const match = SORT_OPTIONS.find(([key]) => key === sortKey);
  return match ? match[1] : 'Recommended';
}

export function countFilterMatches(articles) {
  const counts = {};
  for (const [key] of SHELF_FILTERS) {
    counts[key] = (articles || []).filter((a) => articleMatchesFilter(a, key)).length;
  }
  return counts;
}

export function nextLesson(articles) {
  return articles.find((article) => {
    const progress = article.progress || {};
    return progress.position > 0.02 && !progress.completed;
  }) || articles.find((article) => !(article.progress || {}).completed) || articles[0];
}

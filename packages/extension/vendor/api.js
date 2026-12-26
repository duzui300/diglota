/**
 * Fetch wrapper and client-side local glossary cache.
 */

import { fold } from './dom.js';
import { logWarn } from './diag.js';

let glossaryIndex = null;
let glossaryLoading = null;
const articleLexiconIndex = new Map();
const articleLexiconLoading = new Map();
const articleIpaIndex = new Map();

function currentReaderSlug() {
  if (typeof location === 'undefined' || !location.hash) return null;
  const match = location.hash.match(/^#\/read\/(.+)$/);
  if (!match) return null;
  try { return decodeURIComponent(match[1]); } catch { return match[1]; }
}

function joinBaseUrl(baseUrl, path) {
  const base = String(baseUrl || '').trim().replace(/\/+$/, '');
  const target = String(path || '');
  if (!base || /^https?:\/\//i.test(target)) return target;
  return target.startsWith('/') ? `${base}${target}` : `${base}/${target}`;
}

function formatValidationItem(item) {
  if (typeof item === 'string') return item.trim();
  if (!item || typeof item !== 'object') return String(item ?? '').trim();
  const rawMsg = typeof item.msg === 'string' ? item.msg.trim() : '';
  const msg = rawMsg.replace(/^Value error,\s*/i, '');
  const loc = Array.isArray(item.loc)
    ? item.loc
        .filter((part, idx) => !(idx === 0 && ['body', 'query', 'path', 'header'].includes(String(part))))
        .map((part) => String(part))
        .filter(Boolean)
    : [];
  const field = loc.join('.');
  if (field && msg) return `${field}: ${msg}`;
  if (msg) return msg;
  if (field) return `${field}: invalid value`;
  return '';
}

export function formatErrorDetail(detail, status) {
  if (typeof detail === 'string') return detail || `HTTP ${status}`;
  if (Array.isArray(detail)) {
    const messages = [];
    for (const item of detail) {
      const formatted = formatValidationItem(item);
      if (formatted && !messages.includes(formatted)) messages.push(formatted);
    }
    return messages.length ? messages.join('; ') : `HTTP ${status}`;
  }
  if (detail && typeof detail === 'object') {
    if (typeof detail.detail === 'string' && detail.detail.trim()) return detail.detail.trim();
    if (typeof detail.message === 'string' && detail.message.trim()) return detail.message.trim();
    return JSON.stringify(detail);
  }
  return detail ? String(detail) : `HTTP ${status}`;
}

export function createApiClient({ baseUrl = '', extraHeaders = {}, fetchImpl } = {}) {
  return async function request(path, options = {}) {
    const fetchFn = fetchImpl || fetch;
    const headers = {
      'Content-Type': 'application/json',
      'X-Diglota-Request': '1',
      ...extraHeaders,
      ...(options.headers || {}),
    };
    const response = await fetchFn(joinBaseUrl(baseUrl, path), {
      ...options,
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
    const text = await response.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
    if (!response.ok) {
      const detail = (data && (data.detail ?? data.error)) || `HTTP ${response.status}`;
      const error = new Error(formatErrorDetail(detail, response.status));
      error.status = response.status;
      error.data = data;
      const bodyRequestId = data && typeof data.request_id === 'string' ? data.request_id.trim() : '';
      const headerRequestId = typeof response.headers?.get === 'function'
        ? String(response.headers.get('X-Request-ID') || '').trim()
        : '';
      const requestId = bodyRequestId || headerRequestId;
      if (requestId) error.requestId = requestId;
      throw error;
    }
    return data;
  };
}

export const api = createApiClient();

export function invalidateGlossary() {
  glossaryIndex = null;
  glossaryLoading = null;
  articleLexiconIndex.clear();
  articleLexiconLoading.clear();
  articleIpaIndex.clear();
}

export async function preloadArticleGlossary(slug) {
  const cleanSlug = String(slug || '').trim();
  if (!cleanSlug) return {};
  if (articleLexiconIndex.has(cleanSlug)) return articleLexiconIndex.get(cleanSlug);
  if (!articleLexiconLoading.has(cleanSlug)) {
    const req = api(`/api/glossary/article/${encodeURIComponent(cleanSlug)}`)
      .then((data) => {
        const entries = (data && data.entries) || {};
        const ipa = (data && data.ipa && typeof data.ipa === 'object') ? data.ipa : {};
        articleLexiconIndex.set(cleanSlug, entries);
        articleIpaIndex.set(cleanSlug, ipa);
        return entries;
      })
      .catch((err) => {
        logWarn('api', 'Failed to preload article glossary', err, { slug: cleanSlug });
        return {};
      })
      .finally(() => {
        if (articleLexiconLoading.get(cleanSlug) === req) {
          articleLexiconLoading.delete(cleanSlug);
        }
      });
    articleLexiconLoading.set(cleanSlug, req);
  }
  return articleLexiconLoading.get(cleanSlug);
}

export async function ensureGlossary(slug = null) {
  const activeSlug = slug || currentReaderSlug();
  const tasks = [];
  if (activeSlug) {
    tasks.push(preloadArticleGlossary(activeSlug));
  }
  if (!glossaryIndex) {
    if (!glossaryLoading) {
      const req = api('/api/glossary')
        .then((data) => {
          glossaryIndex = (data && data.entries) || {};
          return glossaryIndex;
        })
        .catch((err) => {
          logWarn('api', 'Failed to load glossary', err);
          return {};
        })
        .finally(() => {
          if (glossaryLoading === req) {
            glossaryLoading = null;
          }
        });
      glossaryLoading = req;
    }
    tasks.push(glossaryLoading);
  }
  if (tasks.length) await Promise.all(tasks);
  return glossaryIndex || {};
}

function normalizePairId(pair) {
  if (!pair) return '';
  if (typeof pair === 'string') return pair.trim().toLowerCase();
  if (typeof pair === 'object' && pair.id) return String(pair.id).trim().toLowerCase();
  return '';
}

export function cacheLocalEntry(term, entry, slug = null, options = null) {
  if (!term || !entry || typeof entry !== 'object') return;
  const key = `w:${fold(term)}`;
  if (key === 'w:') return;
  const opts = options && typeof options === 'object' ? options : {};
  const requestedPair = normalizePairId(opts.pair);
  const activePair = normalizePairId(opts.activePair);
  const skipGlobalGlossary = Boolean(
    opts.skipGlobalGlossary
    || (requestedPair && activePair && requestedPair !== activePair),
  );
  const entrySurface = entry.display || entry.term || '';
  const sameSurface = !entrySurface || fold(entrySurface) === fold(term);
  const record = {
    term: sameSurface ? (entrySurface || term) : term,
    gloss: entry.gloss || '',
    source: entry.source || 'your deck',
    ...(slug ? { article: slug } : {}),
    ...(entry.lemma ? { lemma: entry.lemma } : {}),
    ...(entry.pos ? { pos: entry.pos } : {}),
    ...(sameSurface && entry.reading ? { reading: entry.reading } : {}),
    ...(sameSurface && entry.hanja ? { hanja: entry.hanja } : {}),
    ...(sameSurface && entry.ipa ? { ipa: entry.ipa } : {}),
    ...(sameSurface && entry.pronunciation_note ? { pronunciation_note: entry.pronunciation_note } : {}),
  };
  const activeSlug = slug || currentReaderSlug();
  if (activeSlug) {
    const existingArticle = articleLexiconIndex.get(activeSlug) || {};
    const prev = Array.isArray(existingArticle[key]) ? existingArticle[key] : [];
    existingArticle[key] = [record, ...prev.filter((item) => item !== record)];
    articleLexiconIndex.set(activeSlug, existingArticle);
  }
  if (!skipGlobalGlossary && glossaryIndex) {
    const prev = Array.isArray(glossaryIndex[key]) ? glossaryIndex[key] : [];
    glossaryIndex[key] = [record, ...prev.filter((item) => item !== record)];
  }
}

export function localEntry(term, slug, options = null) {
  const key = `w:${fold(term)}`;
  const opts = options && typeof options === 'object' ? options : {};
  const requestedPair = normalizePairId(opts.pair);
  const activePair = normalizePairId(opts.activePair);
  const skipGlobalGlossary = Boolean(
    opts.skipGlobalGlossary
    || (requestedPair && activePair && requestedPair !== activePair),
  );
  if (!skipGlobalGlossary) {
    const candidates = glossaryIndex ? glossaryIndex[key] : null;
    if (candidates && candidates.length) {
      // The lesson being read wins, as it does on the server: a form can be glossed
      // differently by two lessons, and answering with the other one's sense is the same
      // failure as answering with the wrong word.
      return candidates.find((entry) => entry.article && entry.article === slug) || candidates[0];
    }
  }
  const activeSlug = slug || currentReaderSlug();
  const articleEntries = activeSlug ? articleLexiconIndex.get(activeSlug) : null;
  const lexCandidates = articleEntries ? articleEntries[key] : null;
  if (lexCandidates && lexCandidates.length) return lexCandidates[0];
  return null;
}

export function localIpa(term, slug = null) {
  const key = `w:${fold(term)}`;
  if (key === 'w:') return '';
  const activeSlug = slug || currentReaderSlug();
  const ipaMap = activeSlug ? articleIpaIndex.get(activeSlug) : null;
  const value = ipaMap ? ipaMap[key] : null;
  return typeof value === 'string' ? value : '';
}

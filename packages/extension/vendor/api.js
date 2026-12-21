/**
 * Fetch wrapper and client-side local glossary cache.
 */

import { fold } from './dom.js';

let glossaryIndex = null;
let glossaryLoading = null;
const articleLexiconIndex = new Map();
const articleLexiconLoading = new Map();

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
      const detail = (data && (data.detail || data.error)) || `HTTP ${response.status}`;
      const error = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
      error.status = response.status;
      error.data = data;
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
}

export async function preloadArticleGlossary(slug) {
  const cleanSlug = String(slug || '').trim();
  if (!cleanSlug) return {};
  if (articleLexiconIndex.has(cleanSlug)) return articleLexiconIndex.get(cleanSlug);
  if (!articleLexiconLoading.has(cleanSlug)) {
    const req = api(`/api/glossary/article/${encodeURIComponent(cleanSlug)}`)
      .then((data) => {
        const entries = (data && data.entries) || {};
        articleLexiconIndex.set(cleanSlug, entries);
        return entries;
      })
      .catch(() => {
        const empty = {};
        articleLexiconIndex.set(cleanSlug, empty);
        return empty;
      })
      .finally(() => {
        articleLexiconLoading.delete(cleanSlug);
      });
    articleLexiconLoading.set(cleanSlug, req);
  }
  return articleLexiconLoading.get(cleanSlug);
}

export async function ensureGlossary(slug = null) {
  const activeSlug = slug || currentReaderSlug();
  if (activeSlug) preloadArticleGlossary(activeSlug);
  if (glossaryIndex) return glossaryIndex;
  if (!glossaryLoading) {
    glossaryLoading = api('/api/glossary')
      .then((data) => { glossaryIndex = data.entries || {}; return glossaryIndex; })
      .catch(() => { glossaryIndex = {}; return glossaryIndex; });
  }
  return glossaryLoading;
}

export function localEntry(term, slug) {
  const key = `w:${fold(term)}`;
  const candidates = glossaryIndex ? glossaryIndex[key] : null;
  if (candidates && candidates.length) {
    // The lesson being read wins, as it does on the server: a form can be glossed
    // differently by two lessons, and answering with the other one's sense is the same
    // failure as answering with the wrong word.
    return candidates.find((entry) => entry.article && entry.article === slug) || candidates[0];
  }
  const activeSlug = slug || currentReaderSlug();
  const articleEntries = activeSlug ? articleLexiconIndex.get(activeSlug) : null;
  const lexCandidates = articleEntries ? articleEntries[key] : null;
  if (lexCandidates && lexCandidates.length) return lexCandidates[0];
  return null;
}

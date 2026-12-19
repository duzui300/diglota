/**
 * Fetch wrapper and client-side local glossary cache.
 */

import { fold } from './dom.js';

let glossaryIndex = null;
let glossaryLoading = null;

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
}

export async function ensureGlossary() {
  if (glossaryIndex) return glossaryIndex;
  if (!glossaryLoading) {
    glossaryLoading = api('/api/glossary')
      .then((data) => { glossaryIndex = data.entries || {}; return glossaryIndex; })
      .catch(() => { glossaryIndex = {}; return glossaryIndex; });
  }
  return glossaryLoading;
}

export function localEntry(term, slug) {
  const candidates = glossaryIndex ? glossaryIndex[`w:${fold(term)}`] : null;
  if (!candidates || !candidates.length) return null;
  // The lesson being read wins, as it does on the server: a form can be glossed
  // differently by two lessons, and answering with the other one's sense is the same
  // failure as answering with the wrong word.
  return candidates.find((entry) => entry.article && entry.article === slug) || candidates[0];
}

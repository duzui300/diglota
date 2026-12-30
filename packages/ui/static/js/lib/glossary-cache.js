/**
 * Web-only client-side glossary, article lexicon, and article IPA cache.
 */

import { api } from './api.js';
import { logWarn } from './diag.js';
import { getLanguagePair, resolveLanguagePair } from './language-state.js';
import { foldForCompare } from './language-tokenize.js';

let glossaryIndex = null;
let glossaryLoading = null;
let glossaryGeneration = 0;
let articleLexiconGeneration = 0;
const articleLexiconIndex = new Map();
const articleBaseLexiconIndex = new Map();
const articleLexiconLoading = new Map();
const articleIpaIndex = new Map();

const SURFACE_META_FIELDS = ['reading', 'hanja', 'ipa', 'pronunciation_note'];

function currentReaderSlug() {
  if (typeof location === 'undefined' || !location.hash) return null;
  const match = location.hash.match(/^#\/read\/(.+)$/);
  if (!match) return null;
  try { return decodeURIComponent(match[1]); } catch { return match[1]; }
}

function normalizeOptions(options) {
  return options && typeof options === 'object' ? options : {};
}

function normalizePairId(pair) {
  if (!pair) return '';
  if (typeof pair === 'string') return pair.trim().toLowerCase();
  if (typeof pair === 'object' && pair.id) return String(pair.id).trim().toLowerCase();
  return '';
}

function resolvePairForCache(pair) {
  if (!pair) return getLanguagePair();
  if (typeof pair === 'object' && pair.target) return pair;
  if (typeof pair === 'object' && pair.id) return resolveLanguagePair(pair.id);
  return resolveLanguagePair(pair);
}

function cacheKeyFor(term, pair) {
  const folded = foldForCompare(term, resolvePairForCache(pair));
  return folded ? `w:${folded}` : '';
}

function isBaseRole(opts) {
  return String(opts.role || '').trim().toLowerCase() === 'base';
}

function shouldSkipGlobalGlossary(opts) {
  if (opts.skipGlobalGlossary || isBaseRole(opts)) return true;
  const requestedPair = normalizePairId(opts.pair);
  if (!requestedPair) return false;
  const activePair = normalizePairId(opts.activePair ?? getLanguagePair());
  return Boolean(activePair && requestedPair !== activePair);
}

function isSameSurface(entry, term, pair) {
  const entrySurface = entry.display || entry.term || '';
  return !entrySurface || foldForCompare(entrySurface, pair) === foldForCompare(term, pair);
}

function pickSurfaceMeta(source) {
  const meta = {};
  if (!source || typeof source !== 'object') return meta;
  for (const field of SURFACE_META_FIELDS) {
    if (source[field]) meta[field] = source[field];
  }
  return meta;
}

function preserveLemmaMetadata(term, slug, opts, pair) {
  const existing = localEntry(term, slug, opts);
  if (!existing) return null;
  const termKey = foldForCompare(term, pair);
  if (existing.term && foldForCompare(existing.term, pair) !== termKey) return null;
  return existing;
}

function buildCacheRecord(term, entry, slug, sameSurface, existing) {
  const entrySurface = entry.display || entry.term || '';
  const surfaceSource = sameSurface ? entry : existing;
  const pos = entry.pos || (existing ? existing.pos : '');
  const gloss = entry.gloss || (existing ? existing.gloss : '') || '';
  return {
    term: sameSurface ? (entrySurface || term) : term,
    gloss,
    source: entry.source || 'your deck',
    ...(slug ? { article: slug } : {}),
    ...(entry.lemma ? { lemma: entry.lemma } : {}),
    ...(pos ? { pos } : {}),
    ...pickSurfaceMeta(surfaceSource),
  };
}

function isEquivalentRecord(existing, incoming) {
  if (existing === incoming) return true;
  if (!existing || !incoming || typeof existing !== 'object' || typeof incoming !== 'object') return false;
  return (existing.article || '') === (incoming.article || '')
    && (existing.source || '') === (incoming.source || '')
    && (existing.term || '') === (incoming.term || '')
    && (existing.lemma || '') === (incoming.lemma || '');
}

function insertBucketRecord(bucket, key, record) {
  const prev = Array.isArray(bucket[key]) ? bucket[key] : [];
  bucket[key] = [record, ...prev.filter((item) => !isEquivalentRecord(item, record))];
}

export function invalidateDeckGlossary() {
  glossaryGeneration += 1;
  glossaryIndex = null;
  glossaryLoading = null;
}

export function invalidateGlossary(options = null) {
  invalidateDeckGlossary();
  if (options && typeof options === 'object' && options.scope === 'deck') {
    return;
  }
  articleLexiconGeneration += 1;
  articleLexiconIndex.clear();
  articleBaseLexiconIndex.clear();
  articleLexiconLoading.clear();
  articleIpaIndex.clear();
}

export async function preloadArticleGlossary(slug) {
  const cleanSlug = String(slug || '').trim();
  if (!cleanSlug) return {};
  if (articleLexiconIndex.has(cleanSlug)) return articleLexiconIndex.get(cleanSlug);
  if (!articleLexiconLoading.has(cleanSlug)) {
    const gen = articleLexiconGeneration;
    const req = api(`/api/glossary/article/${encodeURIComponent(cleanSlug)}`)
      .then((data) => {
        const entries = (data && data.entries) || {};
        const baseEntries = (data && data.base_entries && typeof data.base_entries === 'object') ? data.base_entries : {};
        const ipa = (data && data.ipa && typeof data.ipa === 'object') ? data.ipa : {};
        if (gen === articleLexiconGeneration) {
          articleLexiconIndex.set(cleanSlug, entries);
          articleBaseLexiconIndex.set(cleanSlug, baseEntries);
          articleIpaIndex.set(cleanSlug, ipa);
        }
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
      const gen = glossaryGeneration;
      const req = api('/api/glossary')
        .then((data) => {
          const entries = (data && data.entries) || {};
          if (gen === glossaryGeneration) {
            glossaryIndex = entries;
          }
          return entries;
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

export function cacheLocalEntry(term, entry, slug = null, options = null) {
  if (!term || !entry || typeof entry !== 'object') return;
  const opts = normalizeOptions(options);
  const pair = resolvePairForCache(opts.pair);
  const key = cacheKeyFor(term, pair);
  if (!key) return;
  const skipGlobalGlossary = shouldSkipGlobalGlossary(opts);
  const sameSurface = isSameSurface(entry, term, pair);
  const existing = sameSurface ? null : preserveLemmaMetadata(term, slug, opts, pair);
  const record = buildCacheRecord(term, entry, slug, sameSurface, existing);
  const activeSlug = slug || currentReaderSlug();
  if (isBaseRole(opts)) {
    if (activeSlug) {
      const existingBase = articleBaseLexiconIndex.get(activeSlug) || {};
      insertBucketRecord(existingBase, key, record);
      articleBaseLexiconIndex.set(activeSlug, existingBase);
    }
    return;
  }
  if (activeSlug) {
    const existingArticle = articleLexiconIndex.get(activeSlug) || {};
    insertBucketRecord(existingArticle, key, record);
    articleLexiconIndex.set(activeSlug, existingArticle);
  }
  if (!skipGlobalGlossary && glossaryIndex) {
    insertBucketRecord(glossaryIndex, key, record);
  }
}

function buildSavedEntryMeta(detail) {
  if (detail.entry && typeof detail.entry === 'object') {
    return { ...detail.entry, source: detail.entry.source || 'your deck' };
  }
  const term = detail.term || detail.word || detail.lemma || '';
  if (!term) return null;
  return {
    term,
    lemma: detail.lemma || term,
    ...(detail.gloss ? { gloss: detail.gloss } : {}),
    ...(detail.pos ? { pos: detail.pos } : {}),
    ...(detail.reading ? { reading: detail.reading } : {}),
    ...(detail.hanja ? { hanja: detail.hanja } : {}),
    ...(detail.ipa ? { ipa: detail.ipa } : {}),
    ...(detail.pronunciation_note ? { pronunciation_note: detail.pronunciation_note } : {}),
    source: 'your deck',
  };
}

export function cacheSavedWord(detail) {
  if (!detail || typeof detail !== 'object') return false;
  const entryMeta = buildSavedEntryMeta(detail);
  if (!entryMeta) return false;
  const slug = detail.slug || detail.article_slug || null;
  const pair = detail.pair || null;
  const resolvedPair = resolvePairForCache(pair);
  const cacheOpts = pair ? { pair } : null;
  const term = detail.term || entryMeta.display || entryMeta.term || '';
  const word = detail.word || '';
  const lemma = detail.lemma || entryMeta.lemma || '';
  const surfaceRef = entryMeta.display || entryMeta.term || term || word || lemma;
  const surfaceKey = surfaceRef ? foldForCompare(surfaceRef, resolvedPair) : '';
  const cachedKeys = new Set();

  for (const form of [term, word].filter(Boolean)) {
    const formKey = foldForCompare(form, resolvedPair);
    if (!formKey || cachedKeys.has(formKey)) continue;
    if (!surfaceKey || formKey === surfaceKey) {
      cacheLocalEntry(form, entryMeta, slug, cacheOpts);
      cachedKeys.add(formKey);
    }
  }
  if (lemma) {
    const lemmaKey = foldForCompare(lemma, resolvedPair);
    if (lemmaKey && !cachedKeys.has(lemmaKey)) {
      cacheLocalEntry(lemma, entryMeta, slug, cacheOpts);
      cachedKeys.add(lemmaKey);
    }
  }
  return cachedKeys.size > 0;
}

export function localEntry(term, slug, options = null) {
  const opts = normalizeOptions(options);
  const key = cacheKeyFor(term, opts.pair);
  if (!key) return null;
  const activeSlug = slug || currentReaderSlug();
  if (isBaseRole(opts)) {
    const baseEntries = activeSlug ? articleBaseLexiconIndex.get(activeSlug) : null;
    const baseCandidates = baseEntries ? baseEntries[key] : null;
    if (baseCandidates && baseCandidates.length) return baseCandidates[0];
    return null;
  }
  if (!shouldSkipGlobalGlossary(opts)) {
    const candidates = glossaryIndex ? glossaryIndex[key] : null;
    if (candidates && candidates.length) {
      // The lesson being read wins, as it does on the server: a form can be glossed
      // differently by two lessons, and answering with the other one's sense is the same
      // failure as answering with the wrong word.
      return candidates.find((entry) => entry.article && entry.article === slug) || candidates[0];
    }
  }
  const articleEntries = activeSlug ? articleLexiconIndex.get(activeSlug) : null;
  const lexCandidates = articleEntries ? articleEntries[key] : null;
  if (lexCandidates && lexCandidates.length) return lexCandidates[0];
  return null;
}

export function localIpa(term, slug = null, options = null) {
  const opts = normalizeOptions(options);
  const key = cacheKeyFor(term, opts.pair);
  if (!key) return '';
  const activeSlug = slug || currentReaderSlug();
  const ipaMap = activeSlug ? articleIpaIndex.get(activeSlug) : null;
  const value = ipaMap ? ipaMap[key] : null;
  return typeof value === 'string' ? value : '';
}

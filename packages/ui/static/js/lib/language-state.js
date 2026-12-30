import { DEFAULT_PAIR } from './default-pair.js';
import * as catalog from './language-catalog.js';
import * as aids from './language-reading-aids.js';
import * as bidi from './language-bidi.js';

export { contextTextAttrs, setContextTextAttrs, wrapBdi } from './language-bidi.js';

let activePair = catalog.clonePair(DEFAULT_PAIR);
let availablePairs = [catalog.clonePair(DEFAULT_PAIR)];
let availableProfiles = [catalog.cloneProfile(DEFAULT_PAIR.base), catalog.cloneProfile(DEFAULT_PAIR.target)];
const fullProfilesByCode = new Map();
let fullProfilesLoaded = false;
let fullProfilesPromise = null;
let catalogVersion = 0;
let cachedAidIndex = null;
let cachedAidIndexVersion = -1;
const pairChangeListeners = new Set();

export const getCatalogVersion = () => catalogVersion;

export function onLanguagePairChange(fn) {
  if (typeof fn === 'function') pairChangeListeners.add(fn);
  return () => pairChangeListeners.delete(fn);
}

function notifyPairChange() {
  for (const fn of pairChangeListeners) {
    try { fn(activePair); } catch { /* ignore */ }
  }
}

function recordFullProfile(profile) {
  if (!catalog.isFullProfilePayload(profile)) return;
  const code = catalog.normalizeCode(profile.code);
  if (!code) return;
  fullProfilesByCode.set(code, catalog.cloneProfile(profile));
  catalogVersion += 1;
}

function hydrateProfileEntry(profile) {
  if (!profile || typeof profile !== 'object') return profile;
  const code = catalog.normalizeCode(profile.code);
  if (catalog.isFullProfilePayload(profile)) {
    recordFullProfile(profile);
    return catalog.cloneProfile(profile);
  }
  const cachedFull = code ? fullProfilesByCode.get(code) : null;
  return cachedFull ? catalog.mergeProfile(cachedFull, profile) : catalog.cloneProfile(profile);
}

function enrichProfileFromAvailable(profile) {
  if (!profile || typeof profile !== 'object') return profile;
  if (catalog.isFullProfilePayload(profile)) {
    recordFullProfile(profile);
    return catalog.cloneProfile(profile);
  }
  const match = catalog.findProfileByCode(availableProfiles, profile.code);
  if (match) {
    return catalog.isFullProfilePayload(match)
      ? catalog.mergeProfile(profile, match)
      : catalog.mergeProfile(match, profile);
  }
  const cachedFull = fullProfilesByCode.get(catalog.normalizeCode(profile.code));
  return cachedFull ? catalog.mergeProfile(profile, cachedFull) : catalog.cloneProfile(profile);
}

const hydratePairFromProfiles = (pair) => ({
  ...pair,
  base: enrichProfileFromAvailable(pair.base),
  target: enrichProfileFromAvailable(pair.target),
  reading_aids: Array.isArray(pair.reading_aids) ? catalog.cloneAids(pair.reading_aids) : undefined,
});

function hydrateCatalogPayload(payload) {
  if (!payload || typeof payload !== 'object') return;
  let mutated = false;
  if (Array.isArray(payload.profiles) && payload.profiles.length) {
    const valid = payload.profiles.filter((p) => p && typeof p === 'object' && p.code && p.name);
    if (valid.length) {
      if (valid.some(catalog.isFullProfilePayload)) fullProfilesLoaded = true;
      availableProfiles = valid.map(hydrateProfileEntry);
      mutated = true;
    }
  }
  const list = Array.isArray(payload.pairs) ? payload.pairs : (Array.isArray(payload.languages) ? payload.languages : null);
  if (list && list.length) {
    for (const pair of list) {
      if (pair?.base) recordFullProfile(pair.base);
      if (pair?.target) recordFullProfile(pair.target);
    }
    availablePairs = list.filter((p) => p && typeof p === 'object' && p.id && p.target && p.base).map(hydratePairFromProfiles);
    mutated = true;
  } else if (availablePairs.length) {
    availablePairs = availablePairs.map(hydratePairFromProfiles);
    mutated = true;
  }
  if (mutated) catalogVersion += 1;
}

export const getAvailablePairs = () => availablePairs.map(catalog.clonePair);
export const getAvailableProfiles = () => availableProfiles.map(catalog.cloneProfile);
export const getLanguagePair = () => activePair;
export const getAllSupportedPairs = () => catalog.buildAllSupportedPairs({
  availablePairs, availableProfiles, activePair, enrichProfile: enrichProfileFromAvailable,
});

export function resetFullProfileCache() {
  fullProfilesByCode.clear();
  fullProfilesLoaded = false;
  fullProfilesPromise = null;
  catalogVersion += 1;
}

export function hasFullLanguagePairMetadata(pairOrId) {
  const resolved = resolveLanguagePair(pairOrId, { fallback: null });
  if (!resolved || !resolved.base?.code || !resolved.target?.code) return false;
  return fullProfilesByCode.has(catalog.normalizeCode(resolved.base.code))
    && fullProfilesByCode.has(catalog.normalizeCode(resolved.target.code));
}

export async function ensureLanguagePairDetails(pairOrId, fetcher, { url = '/api/languages' } = {}) {
  if (!pairOrId || typeof pairOrId === 'object') return resolveLanguagePair(pairOrId);
  if (hasFullLanguagePairMetadata(pairOrId) || fullProfilesLoaded || typeof fetcher !== 'function') {
    return resolveLanguagePair(pairOrId);
  }
  if (!fullProfilesPromise) {
    fullProfilesPromise = (async () => { hydrateCatalogPayload(await fetcher(url)); })()
      .catch(() => { /* Non-fatal: fall back to slim profile metadata when /api/languages is unavailable. */ })
      .finally(() => { fullProfilesPromise = null; });
  }
  await fullProfilesPromise;
  return resolveLanguagePair(pairOrId);
}

export const findPairById = (pairId) => catalog.findSupportedPairById(pairId, {
  availablePairs, availableProfiles, activePair, enrichProfile: enrichProfileFromAvailable,
});
export const resolveLanguagePair = (pairOrId, { includeActive = true, fallback = activePair } = {}) => catalog.lookupLanguagePair(pairOrId, {
  activePair, availablePairs, availableProfiles, includeActive, fallback,
});

export function setLanguagePair(pair) {
  if (!pair || typeof pair !== 'object') return activePair;
  recordFullProfile(pair.base);
  recordFullProfile(pair.target);
  const baseDefaults = pair.base?.code && pair.base.code !== DEFAULT_PAIR.base.code
    ? catalog.emptyProfileDefaults({ code: 'en', name: 'English', native_name: 'English', tts_rate: 1.0 })
    : DEFAULT_PAIR.base;
  const targetDefaults = pair.target?.code && pair.target.code !== DEFAULT_PAIR.target.code
    ? catalog.emptyProfileDefaults({ code: 'es', name: 'Spanish', native_name: 'Español', tts_rate: 0.92 })
    : DEFAULT_PAIR.target;

  activePair = {
    ...DEFAULT_PAIR,
    ...pair,
    base: catalog.mergeProfile(baseDefaults, pair.base),
    target: catalog.mergeProfile(targetDefaults, pair.target),
    reading_aids: Array.isArray(pair.reading_aids) ? catalog.cloneAids(pair.reading_aids) : undefined,
  };
  catalogVersion += 1;
  notifyPairChange();
  return activePair;
}

function recordEmbeddedPairProfiles(payload) {
  for (const rawPair of [payload.active, payload.language, payload.pair, payload.language_pair, payload]) {
    if (rawPair && typeof rawPair === 'object' && (rawPair.base || rawPair.target)) {
      recordFullProfile(rawPair.base);
      recordFullProfile(rawPair.target);
    }
  }
}

function resolveHydratedPairCandidate(payload) {
  const isObj = (v) => Boolean(v && typeof v === 'object');
  const lookup = (id) => (typeof id === 'string' ? resolveLanguagePair(id, { includeActive: false, fallback: null }) : null);
  return (
    lookup(payload.active)
    || (isObj(payload.active) ? payload.active : null)
    || (isObj(payload.language) ? payload.language : null)
    || lookup(payload.active_pair)
    || (isObj(payload.pair) ? payload.pair : null)
    || (isObj(payload.language_pair) ? payload.language_pair : null)
    || (payload.base && payload.target ? payload : null)
  );
}

export function hydrateLanguage(payload) {
  if (!payload || typeof payload !== 'object') return activePair;
  recordEmbeddedPairProfiles(payload);
  hydrateCatalogPayload(payload);
  const candidate = resolveHydratedPairCandidate(payload);
  return (candidate && (candidate.base || candidate.target)) ? setLanguagePair(candidate) : activePair;
}

export async function loadLanguagePair(fetcher, url = '/api/languages') {
  if (typeof fetcher !== 'function') return activePair;
  try { return hydrateLanguage(await fetcher(url)); } catch { return activePair; }
}

function getDefaultReadingAidIndex() {
  if (cachedAidIndex && cachedAidIndexVersion === catalogVersion) return cachedAidIndex;
  cachedAidIndex = aids.buildReadingAidIndex({
    pairs: [activePair, ...availablePairs],
    profiles: [...availableProfiles, ...fullProfilesByCode.values()],
  });
  cachedAidIndexVersion = catalogVersion;
  return cachedAidIndex;
}

const readingAidCatalog = (options = {}) => {
  const opts = options || {};
  return (opts.pair !== undefined || opts.pairs !== undefined || opts.profiles !== undefined)
    ? {
        ...opts,
        pairs: opts.pairs ?? [activePair, ...availablePairs],
        profiles: opts.profiles ?? [...availableProfiles, ...fullProfilesByCode.values()],
      }
    : { ...opts, index: getDefaultReadingAidIndex() };
};

export const activeReadingAids = (pair = activePair) => aids.activeReadingAids(pair);
export const resolveReadingAidMeta = (aid, role, langCode, options = {}) => aids.resolveReadingAidMeta(aid, role, langCode, readingAidCatalog(options));
export const registeredReadingAids = (options = {}) => aids.registeredReadingAids(readingAidCatalog(options));
export const registeredReadingAidIds = (options = {}) => aids.registeredReadingAidIds(readingAidCatalog(options));
export const isRegisteredReadingAid = (id, options = {}) => aids.isRegisteredReadingAid(id, readingAidCatalog(options));
export const pairLabel = (pair = activePair) => catalog.pairLabel(pair);

const withPair = (fn) => (pair = activePair) => fn(pair || activePair);
const withArgPair = (fn, defaultArg) => (arg = defaultArg, pair = activePair) => fn(arg, pair || activePair);

export const targetCode = withPair(bidi.targetCode);
export const baseCode = withPair(bidi.baseCode);
export const targetName = withPair(bidi.targetName);
export const baseName = withPair(bidi.baseName);
export const targetDirection = withPair(bidi.targetDirection);
export const baseDirection = withPair(bidi.baseDirection);
export const minWordLength = withPair(bidi.minWordLength);
export const minStemLength = withPair(bidi.minStemLength);
export const minSourceLength = withPair(bidi.minSourceLength);
export const isTargetLang = withArgPair(bidi.isTargetLang);
export const ttsProfile = withArgPair(bidi.ttsProfile);
export const isWordSpaced = withArgPair(bidi.isWordSpaced, 'target');
export const targetDirAttr = withPair(bidi.targetDirAttr);
export const proseDirection = withArgPair(bidi.proseDirection, 'bilingual');
export const targetLangAttr = withPair(bidi.targetLangAttr);
export const baseLangAttr = withPair(bidi.baseLangAttr);
export const targetTextAttrs = withPair(bidi.targetTextAttrs);
export const baseTextAttrs = withPair(bidi.baseTextAttrs);
export const readingTextAttrs = withArgPair(bidi.readingTextAttrs, '');
export const setTargetLang = withArgPair(bidi.setTargetLang);
export const setTargetTextAttrs = setTargetLang;
export const accentChars = withPair(bidi.accentChars);

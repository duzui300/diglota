import { escapeHtml } from './dom.js';
import { DEFAULT_PAIR } from './default-pair.js';

let activePair = clonePair(DEFAULT_PAIR);
let availablePairs = [clonePair(DEFAULT_PAIR)];
let availableProfiles = [cloneProfile(DEFAULT_PAIR.base), cloneProfile(DEFAULT_PAIR.target)];
const fullProfilesByCode = new Map();
let fullProfilesLoaded = false;
let fullProfilesPromise = null;

const pairChangeListeners = new Set();

export function onLanguagePairChange(fn) {
  if (typeof fn === 'function') pairChangeListeners.add(fn);
  return () => pairChangeListeners.delete(fn);
}

function notifyPairChange() {
  for (const fn of pairChangeListeners) {
    try { fn(activePair); } catch { /* ignore */ }
  }
}

function cloneReadingAid(aid) {
  if (!aid || typeof aid !== 'object') return null;
  return { ...aid, modes: Array.isArray(aid.modes) ? [...aid.modes] : ['off'] };
}

function cloneList(primary, fallback = []) {
  return Array.isArray(primary) ? [...primary] : [...(fallback || [])];
}

function cloneAids(primary, fallback = []) {
  const src = Array.isArray(primary) ? primary : (Array.isArray(fallback) ? fallback : []);
  return src.map(cloneReadingAid).filter(Boolean);
}

function cloneProfile(profile) {
  return {
    ...profile,
    tts_locales: cloneList(profile.tts_locales),
    stopwords: cloneList(profile.stopwords),
    derived_suffixes: cloneList(profile.derived_suffixes),
    abbreviations: cloneList(profile.abbreviations),
    proficiency_levels: cloneList(profile.proficiency_levels),
    reading_aids: cloneAids(profile.reading_aids),
    stem_rules: profile.stem_rules && typeof profile.stem_rules === 'object' ? { ...profile.stem_rules } : {},
  };
}

function clonePair(pair) {
  return {
    ...pair,
    base: cloneProfile(pair.base),
    target: cloneProfile(pair.target),
    reading_aids: Array.isArray(pair.reading_aids) ? cloneAids(pair.reading_aids) : undefined,
  };
}

export function getAvailablePairs() {
  return availablePairs.map(clonePair);
}

export function getAvailableProfiles() {
  return availableProfiles.map(cloneProfile);
}

export function getAllSupportedPairs() {
  const knownById = new Map();
  for (const pair of availablePairs) {
    const id = normalizeCode(pair?.id);
    if (id) knownById.set(id, pair);
  }
  if (activePair?.id && !knownById.has(normalizeCode(activePair.id))) {
    knownById.set(normalizeCode(activePair.id), activePair);
  }

  const profileMap = new Map();
  const addProfile = (prof) => {
    const code = normalizeCode(prof?.code);
    if (!code || !prof?.name) return;
    profileMap.set(code, enrichProfileFromAvailable(prof));
  };
  for (const prof of availableProfiles) addProfile(prof);

  const profiles = [...profileMap.values()];
  const result = [];
  const seenIds = new Set();

  if (profiles.length >= 2) {
    for (const base of profiles) {
      const baseCodeNorm = normalizeCode(base.code);
      for (const target of profiles) {
        const targetCodeNorm = normalizeCode(target.code);
        if (!baseCodeNorm || !targetCodeNorm || baseCodeNorm === targetCodeNorm) continue;
        const id = `${base.code}-${target.code}`;
        const idKey = normalizeCode(id);
        if (seenIds.has(idKey)) continue;
        seenIds.add(idKey);
        const known = knownById.get(idKey);
        if (known) {
          result.push(clonePair({
            ...known,
            id: known.id || id,
            label: known.label || `${base.name} → ${target.name}`,
            base: mergeProfile(base, known.base),
            target: mergeProfile(target, known.target),
          }));
        } else {
          result.push({
            id,
            label: `${base.name} → ${target.name}`,
            base: cloneProfile(base),
            target: cloneProfile(target),
          });
        }
      }
    }
  }

  for (const pair of [...availablePairs, activePair]) {
    const idKey = normalizeCode(pair?.id);
    if (!idKey || seenIds.has(idKey) || !pair?.base || !pair?.target) continue;
    seenIds.add(idKey);
    result.push(clonePair(pair));
  }

  return result;
}

function mergeProfile(fallback, incoming) {
  if (!incoming || typeof incoming !== 'object') return cloneProfile(fallback);
  return {
    ...fallback,
    ...incoming,
    tts_locales: Array.isArray(incoming.tts_locales) && incoming.tts_locales.length
      ? [...incoming.tts_locales]
      : cloneList(fallback.tts_locales),
    stopwords: cloneList(incoming.stopwords, fallback.stopwords),
    derived_suffixes: cloneList(incoming.derived_suffixes, fallback.derived_suffixes),
    abbreviations: cloneList(incoming.abbreviations, fallback.abbreviations),
    proficiency_levels: cloneList(incoming.proficiency_levels, fallback.proficiency_levels),
    reading_aids: cloneAids(incoming.reading_aids, fallback.reading_aids),
    stem_rules: incoming.stem_rules && typeof incoming.stem_rules === 'object'
      ? { ...incoming.stem_rules }
      : { ...(fallback.stem_rules || {}) },
  };
}

function normalizeCode(code) {
  return String(code || '').trim().toLowerCase();
}

function isFullProfilePayload(profile) {
  if (!profile || typeof profile !== 'object') return false;
  return (
    Array.isArray(profile.stopwords)
    && Array.isArray(profile.abbreviations)
    && typeof profile.accent_chars === 'string'
    && Boolean(profile.stem_rules && typeof profile.stem_rules === 'object')
  );
}

function recordFullProfile(profile) {
  if (!isFullProfilePayload(profile)) return;
  const code = normalizeCode(profile.code);
  if (code) fullProfilesByCode.set(code, cloneProfile(profile));
}

function hydrateProfileEntry(profile) {
  if (!profile || typeof profile !== 'object') return profile;
  const code = normalizeCode(profile.code);
  if (isFullProfilePayload(profile)) {
    recordFullProfile(profile);
    return cloneProfile(profile);
  }
  const cachedFull = code ? fullProfilesByCode.get(code) : null;
  return cachedFull ? mergeProfile(cachedFull, profile) : cloneProfile(profile);
}

function findAvailableProfile(code) {
  const needle = normalizeCode(code);
  if (!needle) return null;
  return availableProfiles.find((p) => normalizeCode(p?.code) === needle) || null;
}

function enrichProfileFromAvailable(profile) {
  if (!profile || typeof profile !== 'object') return profile;
  if (isFullProfilePayload(profile)) {
    recordFullProfile(profile);
    return cloneProfile(profile);
  }
  const match = findAvailableProfile(profile.code);
  if (match) return mergeProfile(match, profile);
  const cachedFull = fullProfilesByCode.get(normalizeCode(profile.code));
  return cachedFull ? mergeProfile(cachedFull, profile) : cloneProfile(profile);
}

function hydratePairFromProfiles(pair) {
  return {
    ...pair,
    base: enrichProfileFromAvailable(pair.base),
    target: enrichProfileFromAvailable(pair.target),
    reading_aids: Array.isArray(pair.reading_aids) ? cloneAids(pair.reading_aids) : undefined,
  };
}

export function resetFullProfileCache() {
  fullProfilesByCode.clear();
  fullProfilesLoaded = false;
  fullProfilesPromise = null;
}

export function hasFullLanguagePairMetadata(pairOrId) {
  const resolved = resolveLanguagePair(pairOrId, { fallback: null });
  if (!resolved || !resolved.base?.code || !resolved.target?.code) return false;
  return (
    fullProfilesByCode.has(normalizeCode(resolved.base.code))
    && fullProfilesByCode.has(normalizeCode(resolved.target.code))
  );
}

function hydrateFullProfiles(payload) {
  if (!payload || typeof payload !== 'object') return;
  let sawFullProfile = false;
  if (Array.isArray(payload.profiles) && payload.profiles.length) {
    const valid = payload.profiles.filter((p) => p && typeof p === 'object' && p.code && p.name);
    for (const p of valid) {
      if (isFullProfilePayload(p)) sawFullProfile = true;
    }
    if (valid.length) {
      availableProfiles = valid.map(hydrateProfileEntry);
    }
  }
  const list = Array.isArray(payload.pairs)
    ? payload.pairs
    : (Array.isArray(payload.languages) ? payload.languages : null);
  if (list && list.length) {
    for (const pair of list) {
      if (pair?.base) recordFullProfile(pair.base);
      if (pair?.target) recordFullProfile(pair.target);
    }
    availablePairs = list
      .filter((p) => p && typeof p === 'object' && p.id && p.target && p.base)
      .map(hydratePairFromProfiles);
  } else if (availablePairs.length) {
    availablePairs = availablePairs.map(hydratePairFromProfiles);
  }
  if (sawFullProfile) fullProfilesLoaded = true;
}

export async function ensureLanguagePairDetails(pairOrId, fetcher, { url = '/api/languages' } = {}) {
  if (!pairOrId || typeof pairOrId === 'object') return resolveLanguagePair(pairOrId);
  if (hasFullLanguagePairMetadata(pairOrId) || fullProfilesLoaded) {
    return resolveLanguagePair(pairOrId);
  }
  if (typeof fetcher !== 'function') return resolveLanguagePair(pairOrId);

  if (!fullProfilesPromise) {
    fullProfilesPromise = (async () => {
      const payload = await fetcher(url);
      hydrateFullProfiles(payload);
    })().catch(() => {
      // Non-fatal: fall back to slim profile metadata when /api/languages is unavailable.
    }).finally(() => {
      fullProfilesPromise = null;
    });
  }
  await fullProfilesPromise;
  return resolveLanguagePair(pairOrId);
}

export function getLanguagePair() {
  return activePair;
}

export function findPairById(pairId) {
  const id = normalizeCode(pairId);
  if (!id) return null;
  const hit = getAllSupportedPairs().find((p) => normalizeCode(p?.id) === id);
  if (hit) return hit;
  const active = getLanguagePair();
  return active && normalizeCode(active.id) === id ? active : null;
}

export function resolveLanguagePair(pairOrId, { fallback = activePair } = {}) {
  if (!pairOrId) return fallback;
  if (typeof pairOrId === 'object' && pairOrId.base && pairOrId.target) return pairOrId;
  const id = String(pairOrId).trim().toLowerCase();
  if (!id) return fallback;

  const matchesId = (pair) => Boolean(
    pair && (
      String(pair.id || '').toLowerCase() === id
      || (Array.isArray(pair.aliases) && pair.aliases.some((alias) => String(alias || '').toLowerCase() === id))
    ),
  );

  if (matchesId(activePair)) return activePair;
  const known = availablePairs.find(matchesId);
  if (known) return clonePair(known);

  const parts = id.split('-');
  if (parts.length === 2 && parts[0] && parts[1] && parts[0] !== parts[1]) {
    const baseProfile = availableProfiles.find((p) => String(p.code || '').toLowerCase() === parts[0]);
    const targetProfile = availableProfiles.find((p) => String(p.code || '').toLowerCase() === parts[1]);
    if (baseProfile && targetProfile) {
      return {
        id: `${baseProfile.code}-${targetProfile.code}`,
        base: cloneProfile(baseProfile),
        target: cloneProfile(targetProfile),
      };
    }
  }
  return fallback;
}

function emptyProfileDefaults(overrides) {
  return {
    script: 'latin', direction: 'ltr', word_spaced: true, cased: true, nouns_capitalized: false,
    min_word_length: 3, min_stem_length: 3, min_source_length: 4,
    derived_suffixes: [], abbreviations: [], stem_rules: {}, tts_locales: [],
    accent_chars: '', stopwords: [], reading_aids: [],
    ...overrides,
  };
}

export function setLanguagePair(pair) {
  if (!pair || typeof pair !== 'object') return activePair;
  recordFullProfile(pair.base);
  recordFullProfile(pair.target);
  const baseDefaults = pair.base && pair.base.code && pair.base.code !== DEFAULT_PAIR.base.code
    ? emptyProfileDefaults({ code: 'en', name: 'English', native_name: 'English', tts_rate: 1.0 })
    : DEFAULT_PAIR.base;
  const targetDefaults = pair.target && pair.target.code && pair.target.code !== DEFAULT_PAIR.target.code
    ? emptyProfileDefaults({ code: 'es', name: 'Spanish', native_name: 'Español', tts_rate: 0.92 })
    : DEFAULT_PAIR.target;

  activePair = {
    ...DEFAULT_PAIR,
    ...pair,
    base: mergeProfile(baseDefaults, pair.base),
    target: mergeProfile(targetDefaults, pair.target),
    reading_aids: Array.isArray(pair.reading_aids) ? cloneAids(pair.reading_aids) : undefined,
  };
  notifyPairChange();
  return activePair;
}

function normalizeReadingAid(aid, role, langCode) {
  return {
    id: String(aid.id),
    kind: String(aid.kind || 'ruby'),
    label: String(aid.label || aid.id),
    default_mode: String(aid.default_mode || 'off'),
    applies_to: String(aid.applies_to || 'target'),
    modes: Array.isArray(aid.modes) && aid.modes.length ? [...aid.modes] : ['off'],
    lang: String(aid.lang || langCode || ''),
    role: String(aid.role || role || 'target'),
  };
}

function appendUniqueAid(out, seen, aid, role, langCode) {
  if (!aid || !aid.id) return;
  const key = `${aid.id}:${langCode || ''}:${role || ''}`;
  if (seen.has(key)) return;
  seen.add(key);
  out.push(normalizeReadingAid(aid, role, langCode));
}

function collectRoleReadingAids(out, seen, profile, role) {
  const aids = profile?.reading_aids || [];
  for (const aid of aids) {
    if (aid.applies_to === role || aid.applies_to === 'both') {
      appendUniqueAid(out, seen, aid, role, profile?.code);
    }
  }
}

export function activeReadingAids(pair = activePair) {
  if (!pair || typeof pair !== 'object') return [];
  const out = [];
  const seen = new Set();

  if (Array.isArray(pair.reading_aids)) {
    for (const aid of pair.reading_aids) {
      const role = aid?.role || 'target';
      const fallbackLang = role === 'base' ? pair.base?.code : pair.target?.code;
      appendUniqueAid(out, seen, aid, role, aid?.lang || fallbackLang);
    }
    return out;
  }

  collectRoleReadingAids(out, seen, pair.target, 'target');
  collectRoleReadingAids(out, seen, pair.base, 'base');
  return out;
}

export function registeredReadingAids({ kinds = ['ruby', 'inline'], pair = null } = {}) {
  const allowed = Array.isArray(kinds) && kinds.length
    ? new Set(kinds.map((k) => String(k).trim().toLowerCase()))
    : null;
  const byId = new Map();
  const collect = (aid) => {
    if (!aid || !aid.id) return;
    const id = String(aid.id).trim().toLowerCase();
    const kind = String(aid.kind || 'ruby').trim().toLowerCase();
    if (!id || (allowed && !allowed.has(kind))) return;
    if (!byId.has(id)) {
      byId.set(id, {
        id,
        kind,
        label: String(aid.label || aid.id),
        default_mode: String(aid.default_mode || 'off'),
        applies_to: String(aid.applies_to || 'target'),
        modes: Array.isArray(aid.modes) && aid.modes.length ? [...aid.modes] : ['off'],
      });
    }
  };
  const collectProfile = (profile) => {
    for (const aid of (profile?.reading_aids || [])) collect(aid);
  };
  const collectPair = (p) => {
    if (!p || typeof p !== 'object') return;
    if (Array.isArray(p.reading_aids)) {
      for (const aid of p.reading_aids) collect(aid);
    }
    collectProfile(p.target);
    collectProfile(p.base);
  };
  if (pair) collectPair(pair);
  collectPair(activePair);
  for (const p of availablePairs) collectPair(p);
  for (const prof of availableProfiles) collectProfile(prof);
  for (const prof of fullProfilesByCode.values()) collectProfile(prof);
  return [...byId.values()];
}

export function registeredReadingAidIds(options = {}) {
  return registeredReadingAids(options).map((aid) => aid.id);
}

export function isRegisteredReadingAid(id, options = {}) {
  const key = String(id || '').trim().toLowerCase();
  if (!key) return false;
  return registeredReadingAidIds(options).includes(key);
}

export function pairLabel(pair = activePair) {
  if (!pair) return '';
  const base = pair.base && pair.base.name ? String(pair.base.name).trim() : '';
  const target = pair.target && pair.target.name ? String(pair.target.name).trim() : '';
  if (base && target) return `${base} → ${target}`;
  return pair.label || pair.id || '';
}

function recordEmbeddedPairProfiles(payload) {
  const sources = [payload.active, payload.language, payload.pair, payload.language_pair, payload];
  for (const rawPair of sources) {
    if (rawPair && typeof rawPair === 'object' && (rawPair.base || rawPair.target)) {
      recordFullProfile(rawPair.base);
      recordFullProfile(rawPair.target);
    }
  }
}

function hydratePayloadProfiles(profiles) {
  if (!Array.isArray(profiles) || !profiles.length) return;
  const valid = profiles.filter((p) => p && typeof p === 'object' && p.code && p.name);
  if (valid.some((p) => isFullProfilePayload(p))) {
    fullProfilesLoaded = true;
  }
  availableProfiles = valid.map(hydrateProfileEntry);
}

function hydratePayloadPairs(payload) {
  const list = Array.isArray(payload.pairs)
    ? payload.pairs
    : (Array.isArray(payload.languages) ? payload.languages : null);
  if (!list || !list.length) return;
  for (const p of list) {
    if (p?.base) recordFullProfile(p.base);
    if (p?.target) recordFullProfile(p.target);
  }
  availablePairs = list
    .filter((p) => p && typeof p === 'object' && p.id && p.target && p.base)
    .map(hydratePairFromProfiles);
}

function isObjectRecord(value) {
  return Boolean(value && typeof value === 'object');
}

function findAvailablePairById(id) {
  if (typeof id !== 'string') return null;
  const normalized = normalizeCode(id);
  if (!normalized) return null;
  const known = availablePairs.find((p) => (
    normalizeCode(p?.id) === normalized
    || (Array.isArray(p?.aliases) && p.aliases.some((alias) => normalizeCode(alias) === normalized))
  ));
  if (known) return known;
  const parts = normalized.split('-');
  if (parts.length === 2 && parts[0] && parts[1] && parts[0] !== parts[1]) {
    const baseProfile = findAvailableProfile(parts[0]);
    const targetProfile = findAvailableProfile(parts[1]);
    if (baseProfile && targetProfile) {
      return {
        id: `${baseProfile.code}-${targetProfile.code}`,
        label: `${baseProfile.name} → ${targetProfile.name}`,
        base: cloneProfile(baseProfile),
        target: cloneProfile(targetProfile),
      };
    }
  }
  return null;
}

function resolveHydratedPairCandidate(payload) {
  const activeCandidate = typeof payload.active === 'string'
    ? findAvailablePairById(payload.active)
    : (isObjectRecord(payload.active) ? payload.active : null);
  if (activeCandidate) return activeCandidate;
  if (isObjectRecord(payload.language)) return payload.language;
  const activePairCandidate = findAvailablePairById(payload.active_pair);
  if (activePairCandidate) return activePairCandidate;
  if (isObjectRecord(payload.pair)) return payload.pair;
  if (isObjectRecord(payload.language_pair)) return payload.language_pair;
  if (payload.base && payload.target) return payload;
  return null;
}

export function hydrateLanguage(payload) {
  if (!payload || typeof payload !== 'object') return activePair;
  recordEmbeddedPairProfiles(payload);
  hydratePayloadProfiles(payload.profiles);
  hydratePayloadPairs(payload);
  const candidate = resolveHydratedPairCandidate(payload);
  return (candidate && (candidate.base || candidate.target)) ? setLanguagePair(candidate) : activePair;
}

export async function loadLanguagePair(fetcher, url = '/api/languages') {
  if (typeof fetcher !== 'function') return activePair;
  try {
    return hydrateLanguage(await fetcher(url));
  } catch {
    return activePair;
  }
}

export const targetCode = (pair = activePair) => (pair || activePair).target?.code || 'es';
export const baseCode = (pair = activePair) => (pair || activePair).base?.code || 'en';
export const targetName = (pair = activePair) => (pair || activePair).target?.name || 'Spanish';
export const baseName = (pair = activePair) => (pair || activePair).base?.name || 'English';
export const targetDirection = (pair = activePair) => ((pair || activePair).target?.direction === 'rtl' ? 'rtl' : 'ltr');
export const baseDirection = (pair = activePair) => ((pair || activePair).base?.direction === 'rtl' ? 'rtl' : 'ltr');
export const minWordLength = (pair = activePair) => {
  const n = Number((pair || activePair).target?.min_word_length);
  return Number.isFinite(n) && n >= 1 ? n : 2;
};
export const minStemLength = (pair = activePair) => {
  const n = Number((pair || activePair).target?.min_stem_length);
  return Number.isFinite(n) && n >= 1 ? n : 3;
};
export const minSourceLength = (pair = activePair) => {
  const n = Number((pair || activePair).target?.min_source_length);
  return Number.isFinite(n) && n >= 1 ? n : (minStemLength(pair) + 1);
};

export function isTargetLang(lang, pair = activePair) {
  return String(lang || '') === targetCode(pair);
}

export function ttsProfile(role, pair = activePair) {
  const p = pair || activePair;
  return (role === 'base' || role === baseCode(p)) ? p.base : p.target;
}

export function isWordSpaced(role = 'target', pair = activePair) {
  return ttsProfile(role, pair).word_spaced !== false;
}

export function targetDirAttr(pair = activePair) {
  return targetDirection(pair) === 'rtl' ? ' dir="rtl"' : '';
}

export function proseDirection(readingMode = 'bilingual', pair = activePair) {
  if (baseDirection(pair) === 'rtl') return 'rtl';
  if (readingMode === 'target' && targetDirection(pair) === 'rtl') return 'rtl';
  return 'ltr';
}

const LATIN_SCRIPT_RE = /\p{Script=Latin}/u;

export const targetLangAttr = (pair = activePair) => `lang="${escapeHtml(targetCode(pair))}"`;
export const baseLangAttr = (pair = activePair) => `lang="${escapeHtml(baseCode(pair))}"`;
export const targetTextAttrs = (pair = activePair) => `lang="${escapeHtml(targetCode(pair))}" dir="${targetDirection(pair)}"`;
export const baseTextAttrs = (pair = activePair) => `lang="${escapeHtml(baseCode(pair))}" dir="${baseDirection(pair)}"`;
export const contextTextAttrs = () => 'dir="auto"';

export function setContextTextAttrs(el) {
  if (el && typeof el.setAttribute === 'function') {
    el.setAttribute('dir', 'auto');
    if (typeof el.removeAttribute === 'function') {
      el.removeAttribute('lang');
    }
  }
  return el;
}

export function wrapBdi(content, { attrs = '', escaped = false } = {}) {
  const body = escaped ? String(content ?? '') : escapeHtml(content);
  return `<bdi${attrs ? ` ${attrs}` : ''}>${body}</bdi>`;
}

export function readingTextAttrs(readingText = '', pair = activePair) {
  const p = pair || activePair;
  const text = String(readingText ?? '');
  if (targetDirection(p) === 'rtl' && (!text || LATIN_SCRIPT_RE.test(text))) {
    return `lang="${escapeHtml(targetCode(p))}-Latn" dir="ltr"`;
  }
  return targetTextAttrs(p);
}

export function setTargetLang(el, pair = activePair) {
  if (el && typeof el.setAttribute === 'function') {
    el.setAttribute('lang', targetCode(pair));
    el.setAttribute('dir', targetDirection(pair));
  }
  return el;
}

export const setTargetTextAttrs = setTargetLang;

export function accentChars() {
  const raw = String((activePair && activePair.target && activePair.target.accent_chars) || '');
  if (!raw) return [];
  const chars = [...raw];
  const lowerSet = new Set(chars.filter((c) => c === c.toLowerCase() && c !== c.toUpperCase()));
  const seen = new Set();
  const out = [];
  for (const ch of chars) {
    if (ch !== ch.toLowerCase() && lowerSet.has(ch.toLowerCase())) continue;
    if (seen.has(ch)) continue;
    seen.add(ch);
    out.push(ch);
  }
  return out;
}

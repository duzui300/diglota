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

export function activeReadingAids(pair = activePair) {
  if (!pair || typeof pair !== 'object') return [];
  const out = [];
  const seen = new Set();
  const pushAid = (aid, role, langCode) => {
    if (!aid || !aid.id) return;
    const key = `${aid.id}:${langCode || ''}:${role || ''}`;
    if (seen.has(key)) return;
    seen.add(key);
    out.push({
      id: String(aid.id),
      kind: String(aid.kind || 'ruby'),
      label: String(aid.label || aid.id),
      default_mode: String(aid.default_mode || 'off'),
      applies_to: String(aid.applies_to || 'target'),
      modes: Array.isArray(aid.modes) && aid.modes.length ? [...aid.modes] : ['off'],
      lang: String(aid.lang || langCode || ''),
      role: String(aid.role || role || 'target'),
    });
  };

  if (Array.isArray(pair.reading_aids)) {
    for (const aid of pair.reading_aids) {
      pushAid(aid, aid.role || 'target', aid.lang || (aid.role === 'base' ? pair.base?.code : pair.target?.code));
    }
    return out;
  }

  for (const aid of (pair.target?.reading_aids || [])) {
    if (aid.applies_to === 'target' || aid.applies_to === 'both') pushAid(aid, 'target', pair.target?.code);
  }
  for (const aid of (pair.base?.reading_aids || [])) {
    if (aid.applies_to === 'base' || aid.applies_to === 'both') pushAid(aid, 'base', pair.base?.code);
  }
  return out;
}

export function pairLabel(pair = activePair) {
  if (!pair) return '';
  const base = pair.base && pair.base.name ? String(pair.base.name).trim() : '';
  const target = pair.target && pair.target.name ? String(pair.target.name).trim() : '';
  if (base && target) return `${base} → ${target}`;
  return pair.label || pair.id || '';
}

export function hydrateLanguage(payload) {
  if (!payload || typeof payload !== 'object') return activePair;
  for (const rawPair of [payload.active, payload.language, payload.pair, payload.language_pair, payload]) {
    if (rawPair && typeof rawPair === 'object' && (rawPair.base || rawPair.target)) {
      recordFullProfile(rawPair.base);
      recordFullProfile(rawPair.target);
    }
  }
  if (Array.isArray(payload.profiles) && payload.profiles.length) {
    const valid = payload.profiles.filter((p) => p && typeof p === 'object' && p.code && p.name);
    if (valid.some((p) => isFullProfilePayload(p))) {
      fullProfilesLoaded = true;
    }
    availableProfiles = valid.map(hydrateProfileEntry);
  }
  const list = Array.isArray(payload.pairs)
    ? payload.pairs
    : (Array.isArray(payload.languages) ? payload.languages : null);
  if (list && list.length) {
    for (const p of list) {
      if (p?.base) recordFullProfile(p.base);
      if (p?.target) recordFullProfile(p.target);
    }
    availablePairs = list
      .filter((p) => p && typeof p === 'object' && p.id && p.target && p.base)
      .map(hydratePairFromProfiles);
  }

  let candidate = null;
  if (typeof payload.active === 'string') candidate = availablePairs.find((p) => p.id === payload.active) || null;
  else if (payload.active && typeof payload.active === 'object') candidate = payload.active;
  if (!candidate && payload.language && typeof payload.language === 'object') candidate = payload.language;
  if (!candidate && typeof payload.active_pair === 'string') {
    candidate = availablePairs.find((p) => p.id === payload.active_pair) || null;
  }
  if (!candidate && payload.pair && typeof payload.pair === 'object') candidate = payload.pair;
  if (!candidate && payload.language_pair && typeof payload.language_pair === 'object') candidate = payload.language_pair;
  if (!candidate && payload.base && payload.target) candidate = payload;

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

export const targetLangAttr = (pair = activePair) => `lang="${escapeHtml(targetCode(pair))}"`;
export const baseLangAttr = (pair = activePair) => `lang="${escapeHtml(baseCode(pair))}"`;
export const targetTextAttrs = (pair = activePair) => `lang="${escapeHtml(targetCode(pair))}" dir="${targetDirection(pair)}"`;
export const baseTextAttrs = (pair = activePair) => `lang="${escapeHtml(baseCode(pair))}" dir="${baseDirection(pair)}"`;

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

export function syncLanguageLabels() {
  if (typeof document === 'undefined') return;
  if (document.documentElement) document.documentElement.lang = 'en';
  const tName = targetName();
  const bName = baseName();
  if (!document.title || document.title === 'Diglota' || document.title.startsWith('Diglota:')) {
    document.title = `Diglota: ${pairLabel(activePair)}`;
  }
  const setLabel = (id, text, title) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = text;
    el.title = title;
  };
  setLabel('btn-mode-fade', `Fade ${bName}`, `Fade ${bName} so ${tName} stands out (F)`);
  setLabel('btn-mode-target', `${tName} only`, `Hide ${bName} and read only ${tName} (E)`);
  setLabel('player-target-only', `${tName} only`, `Read only ${tName} phrases aloud`);

  const baseSelect = document.getElementById('pair-base');
  const targetSelect = document.getElementById('pair-target');
  if (baseSelect && targetSelect) {
    const profileMap = new Map();
    const addProfile = (prof) => { if (prof?.code && !profileMap.has(prof.code)) profileMap.set(prof.code, prof); };
    for (const prof of availableProfiles) addProfile(prof);
    for (const pair of availablePairs) { addProfile(pair?.base); addProfile(pair?.target); }
    addProfile(activePair?.base);
    addProfile(activePair?.target);
    const profiles = [...profileMap.values()];
    const desired = profiles.map((p) => `${p.code}:${p.name}`).join('|');
    if (baseSelect.dataset.profiles !== desired) {
      const optionsHtml = profiles.map((p) => `<option value="${escapeHtml(p.code)}">${escapeHtml(p.name)}</option>`).join('');
      baseSelect.innerHTML = optionsHtml;
      targetSelect.innerHTML = optionsHtml;
      baseSelect.dataset.profiles = desired;
      targetSelect.dataset.profiles = desired;
    }
    baseSelect.value = baseCode();
    targetSelect.value = targetCode();
    baseSelect.dataset.current = baseCode();
    targetSelect.dataset.current = targetCode();
  }
  const switcher = document.getElementById('pair-switcher');
  if (switcher) {
    const pairs = availablePairs.length ? [...availablePairs] : [activePair];
    if (activePair?.id && !pairs.some((p) => p && p.id === activePair.id)) {
      pairs.push(activePair);
    }
    const desired = pairs.map((p) => `${p.id}:${pairLabel(p)}`).join('|');
    if (switcher.dataset.pairs !== desired) {
      switcher.innerHTML = pairs.map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(pairLabel(p))}</option>`).join('');
      switcher.dataset.pairs = desired;
    }
    switcher.value = activePair.id;
  }
}

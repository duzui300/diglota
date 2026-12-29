import {
  baseCode,
  getLanguagePair,
  resolveLanguagePair,
  targetCode,
  ttsProfile,
} from './language-state.js';

const DEFAULT_VOICE_PROVIDER = 'browser';
let activeVoiceProvider = DEFAULT_VOICE_PROVIDER;
let voiceOverrides = readLocalVoiceOverrides();
let preferOnlineBrowserVoices = readLocalPreferOnlineVoices();

export function normalizeLangCode(lang) {
  return String(lang || '').trim().toLowerCase().replace(/_/g, '-').split('-')[0];
}

function splitPairId(pairId) {
  const cleaned = String(pairId || '').trim().toLowerCase().replace(/_/g, '-');
  const parts = cleaned.split('-').map((p) => p.trim());
  if (parts.length !== 2 || !parts[0] || !parts[1]) return null;
  const baseLang = normalizeLangCode(parts[0]);
  const targetLang = normalizeLangCode(parts[1]);
  return (baseLang && targetLang) ? [baseLang, targetLang] : null;
}

function normalizeProviderKey(provider) {
  const cleaned = String(provider || '').trim().toLowerCase();
  return cleaned || activeVoiceProvider || DEFAULT_VOICE_PROVIDER;
}

export function getActiveVoiceProvider() {
  return activeVoiceProvider;
}

export function setActiveVoiceProvider(provider) {
  const cleaned = String(provider || '').trim().toLowerCase();
  activeVoiceProvider = cleaned || DEFAULT_VOICE_PROVIDER;
  return activeVoiceProvider;
}

function cleanPairRoles(roles) {
  if (!roles || typeof roles !== 'object' || Array.isArray(roles)) return null;
  const clean = {};
  if (typeof roles.target === 'string' && roles.target.trim()) clean.target = roles.target.trim().slice(0, 160);
  if (typeof roles.base === 'string' && roles.base.trim()) clean.base = roles.base.trim().slice(0, 160);
  return (clean.target || clean.base) ? clean : null;
}

function isFlatPairMap(map) {
  for (const val of Object.values(map)) {
    if (!val || typeof val !== 'object' || Array.isArray(val)) continue;
    if (typeof val.target === 'string' || typeof val.base === 'string') return true;
  }
  return false;
}

function isFlatLangMap(map) {
  const vals = Object.values(map);
  return vals.length > 0 && vals.every((val) => typeof val === 'string');
}

function orderedPairKeys(keys, activePairId = null) {
  const normActive = String(activePairId || '').trim().toLowerCase().replace(/_/g, '-');
  const ordered = [...keys].sort();
  if (normActive) {
    const idx = ordered.indexOf(normActive);
    if (idx > 0) {
      ordered.splice(idx, 1);
      ordered.unshift(normActive);
    }
  }
  return ordered;
}

function migratePairEntriesToLangMap(pairEntries, { activePairId = null, existing = null } = {}) {
  const langMap = { ...(existing || {}) };
  for (const pairKey of orderedPairKeys(Object.keys(pairEntries), activePairId)) {
    const split = splitPairId(pairKey);
    if (!split) continue;
    const [baseLang, targetLang] = split;
    const roles = pairEntries[pairKey];
    if (roles?.target && !langMap[targetLang]) langMap[targetLang] = roles.target;
    if (roles?.base && !langMap[baseLang]) langMap[baseLang] = roles.base;
  }
  return langMap;
}

function normalizeProviderBucket(bucket, activePairId = null) {
  const directLangs = {};
  const legacyPairs = {};
  for (const [rawKey, rawVal] of Object.entries(bucket)) {
    if (!rawKey) continue;
    if (typeof rawVal === 'string') {
      const voiceId = rawVal.trim().slice(0, 160);
      const langCode = normalizeLangCode(rawKey);
      if (langCode && voiceId) directLangs[langCode] = voiceId;
    } else if (rawVal && typeof rawVal === 'object' && !Array.isArray(rawVal)) {
      const roles = cleanPairRoles(rawVal);
      if (roles) legacyPairs[String(rawKey).trim().toLowerCase().replace(/_/g, '-')] = roles;
    }
  }
  if (!Object.keys(legacyPairs).length) return directLangs;
  return migratePairEntriesToLangMap(legacyPairs, { activePairId, existing: directLangs });
}

function normalizeVoiceOverridesMap(
  map,
  fallbackProvider = activeVoiceProvider,
  activePairId = getLanguagePair()?.id,
) {
  const next = {};
  if (!map || typeof map !== 'object' || Array.isArray(map)) return next;

  if (isFlatPairMap(map)) {
    const providerKey = normalizeProviderKey(fallbackProvider);
    const pairEntries = {};
    for (const [pairId, roles] of Object.entries(map)) {
      if (!pairId) continue;
      const clean = cleanPairRoles(roles);
      if (clean) pairEntries[String(pairId).trim().toLowerCase().replace(/_/g, '-')] = clean;
    }
    const langMap = migratePairEntriesToLangMap(pairEntries, { activePairId });
    if (Object.keys(langMap).length) next[providerKey] = langMap;
    return next;
  }

  if (isFlatLangMap(map)) {
    const providerKey = normalizeProviderKey(fallbackProvider);
    const langMap = normalizeProviderBucket(map, activePairId);
    if (Object.keys(langMap).length) next[providerKey] = langMap;
    return next;
  }

  for (const [providerKeyRaw, bucket] of Object.entries(map)) {
    if (!providerKeyRaw || !bucket || typeof bucket !== 'object' || Array.isArray(bucket)) continue;
    const providerKey = String(providerKeyRaw).trim().toLowerCase();
    if (!providerKey) continue;
    const langMap = normalizeProviderBucket(bucket, activePairId);
    if (Object.keys(langMap).length) next[providerKey] = langMap;
  }
  return next;
}

function resolveRoleLangCode(role = 'target', pairOrId = getLanguagePair()) {
  const active = getLanguagePair();
  const isPairObj = pairOrId && typeof pairOrId === 'object' && pairOrId.base && pairOrId.target;
  let pairBase = '';
  let pairTarget = '';

  if (isPairObj) {
    pairBase = normalizeLangCode(baseCode(pairOrId));
    pairTarget = normalizeLangCode(targetCode(pairOrId));
  } else if (typeof pairOrId === 'string' && pairOrId.trim()) {
    const resolved = resolveLanguagePair(pairOrId, { fallback: null });
    if (resolved) {
      pairBase = normalizeLangCode(baseCode(resolved));
      pairTarget = normalizeLangCode(targetCode(resolved));
    } else {
      const split = splitPairId(pairOrId);
      if (split) {
        [pairBase, pairTarget] = split;
      } else {
        pairBase = normalizeLangCode(baseCode(active));
        pairTarget = normalizeLangCode(targetCode(active));
      }
    }
  } else {
    pairBase = normalizeLangCode(baseCode(active));
    pairTarget = normalizeLangCode(targetCode(active));
  }

  if (role === 'base') return pairBase;
  if (role === 'target' || !role) return pairTarget;
  const normRole = normalizeLangCode(role);
  if (normRole === pairBase) return pairBase;
  if (normRole === pairTarget) return pairTarget;
  return normRole || pairTarget;
}

function readLocalPreferOnlineVoices() {
  try {
    const raw = typeof localStorage !== 'undefined' ? localStorage.getItem('diglot.ttsPreferOnline') : null;
    if (raw === null) return false;
    return raw === 'true' || raw === '1';
  } catch {
    return false;
  }
}

function writeLocalPreferOnlineVoices(enabled) {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem('diglot.ttsPreferOnline', enabled ? 'true' : 'false');
    }
  } catch { /* private mode */ }
}

export function getPreferOnlineBrowserVoices() {
  return preferOnlineBrowserVoices;
}

export function setPreferOnlineBrowserVoices(enabled, { persist = true } = {}) {
  preferOnlineBrowserVoices = Boolean(enabled);
  if (persist) writeLocalPreferOnlineVoices(preferOnlineBrowserVoices);
  return preferOnlineBrowserVoices;
}

function readLocalVoiceOverrides() {
  try {
    const raw = typeof localStorage !== 'undefined' ? localStorage.getItem('diglot.ttsVoices') : null;
    const parsed = raw ? JSON.parse(raw) : {};
    return normalizeVoiceOverridesMap(parsed, activeVoiceProvider);
  } catch {
    return {};
  }
}

function writeLocalVoiceOverrides(map) {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem('diglot.ttsVoices', JSON.stringify(map || {}));
    }
  } catch { /* private mode */ }
}

export function getVoiceOverrides(provider = null) {
  if (provider !== null && provider !== undefined && String(provider).trim()) {
    const provKey = normalizeProviderKey(provider);
    const bucket = voiceOverrides?.[provKey] || {};
    const out = {};
    for (const [langCode, voiceId] of Object.entries(bucket)) {
      if (typeof voiceId === 'string' && voiceId.trim()) out[langCode] = voiceId;
    }
    return out;
  }
  const out = {};
  for (const [provKey, langs] of Object.entries(voiceOverrides || {})) {
    if (!langs || typeof langs !== 'object') continue;
    const bucket = {};
    for (const [langCode, voiceId] of Object.entries(langs)) {
      if (typeof voiceId === 'string' && voiceId.trim()) bucket[langCode] = voiceId;
    }
    if (Object.keys(bucket).length) out[provKey] = bucket;
  }
  return out;
}

export function setVoiceOverrides(map, { persist = true, provider = null, activePairId = getLanguagePair()?.id } = {}) {
  const hasExplicitProvider = provider !== null && provider !== undefined && String(provider).trim() !== '';
  if (map && typeof map === 'object' && !Array.isArray(map) && (isFlatPairMap(map) || isFlatLangMap(map)) && hasExplicitProvider) {
    const provKey = normalizeProviderKey(provider);
    const next = getVoiceOverrides();
    const bucket = normalizeVoiceOverridesMap(map, provKey, activePairId)[provKey];
    if (bucket && Object.keys(bucket).length) next[provKey] = bucket;
    else delete next[provKey];
    voiceOverrides = next;
  } else {
    voiceOverrides = normalizeVoiceOverridesMap(
      map,
      hasExplicitProvider ? provider : activeVoiceProvider,
      activePairId,
    );
  }
  if (persist) writeLocalVoiceOverrides(voiceOverrides);
  return hasExplicitProvider ? getVoiceOverrides(provider) : getVoiceOverrides();
}

export function resolveVoiceOverride(
  map,
  role = 'target',
  pairOrId = getLanguagePair(),
  provider = null,
) {
  if (!map || typeof map !== 'object' || Array.isArray(map)) return '';
  const langCode = resolveRoleLangCode(role, pairOrId);
  if (!langCode) return '';
  const provKey = normalizeProviderKey(provider);
  const activePairId = typeof pairOrId === 'string'
    ? pairOrId
    : (pairOrId?.id || getLanguagePair()?.id || null);
  const normalized = normalizeVoiceOverridesMap(map, provKey, activePairId);
  return normalized[provKey]?.[langCode] || '';
}

export function getVoiceOverride(role = 'target', pairId = getLanguagePair().id, provider = null) {
  const langCode = resolveRoleLangCode(role, pairId);
  if (!langCode) return '';
  const provKey = normalizeProviderKey(provider);
  return voiceOverrides[provKey]?.[langCode] || '';
}

export function setVoiceOverride(role = 'target', voiceId = '', pairId = getLanguagePair().id, provider = null) {
  const langCode = resolveRoleLangCode(role, pairId);
  if (!langCode) return getVoiceOverrides();
  const provKey = normalizeProviderKey(provider);
  const next = getVoiceOverrides();
  const bucket = { ...(next[provKey] || {}) };
  const cleaned = String(voiceId || '').trim().slice(0, 160);
  if (cleaned) bucket[langCode] = cleaned;
  else delete bucket[langCode];
  if (Object.keys(bucket).length) next[provKey] = bucket;
  else delete next[provKey];
  return setVoiceOverrides(next, { persist: true });
}

const VOICE_NATURAL_RE = /\b(neural|natural)\b/i;
const VOICE_ENHANCED_RE = /\b(premium|enhanced|siri|wavenet|studio|hd)\b/i;
const VOICE_ONLINE_RE = /\b(online|cloud)\b/i;
const VOICE_PROVIDER_RE = /\b(google|microsoft|apple|aria|jenny|guy|dalia|elena|alvaro|nanami|keita|sunhi|injoon)\b/i;
const VOICE_COMPACT_RE = /\b(compact|espeak|festival|mbrola|flite|pico|eloquence)\b/i;

export function normalizeLocaleTag(tag) {
  return String(tag || '').trim().replace(/_/g, '-');
}

export function isOnlineBrowserVoice(voice) {
  return Boolean(voice && voice.localService === false);
}

export function formatBrowserVoiceLabel(voice) {
  if (!voice) return '';
  const value = voice.voiceURI || voice.name || '';
  const name = voice.name || value;
  const lang = normalizeLocaleTag(voice.lang);
  const langTag = lang ? ` (${lang})` : '';
  const onlineTag = isOnlineBrowserVoice(voice) ? ' · Online' : '';
  return `${name}${langTag}${onlineTag}`;
}

function matchesLocalePrefix(lang, prefix) {
  return Boolean(prefix) && (lang === prefix || lang.startsWith(`${prefix}-`));
}

export function scoreVoice(voice, roleOrProfile = 'target', options = {}) {
  if (!voice) return -1;
  const rawLang = normalizeLocaleTag(voice.lang);
  if (!rawLang) return -1;
  const profile = (roleOrProfile && typeof roleOrProfile === 'object')
    ? roleOrProfile
    : ttsProfile(roleOrProfile);
  const locales = profile.tts_locales && profile.tts_locales.length
    ? profile.tts_locales
    : [profile.code].filter(Boolean);

  const normalize = (tag) => normalizeLocaleTag(tag).toLowerCase();
  const vLang = normalize(rawLang);
  const code = normalize(profile.code || '');
  const specific = locales.filter((loc) => loc.includes('-') || loc.includes('_')).map(normalize);

  let localeScore = -1;
  const exactIdx = specific.indexOf(vLang);
  if (exactIdx >= 0) {
    localeScore = 100 - Math.min(exactIdx * 6, 30);
  } else if (code) {
    if (matchesLocalePrefix(vLang, code)) {
      const regionMatch = specific.some((loc) => {
        const region = loc.split('-')[1];
        return region && vLang.includes(`-${region}`);
      });
      localeScore = regionMatch ? 75 : 60;
    }
  }
  if (localeScore < 0) {
    for (let i = 0; i < locales.length; i += 1) {
      const want = normalize(locales[i]);
      if (!want) continue;
      if (matchesLocalePrefix(vLang, want)) {
        localeScore = 55 - Math.min(i * 4, 20);
        break;
      }
    }
  }
  if (localeScore < 0) return -1;

  const label = `${voice.name || ''} ${voice.voiceURI || ''}`;
  const preferOnline = options && typeof options.preferOnline === 'boolean'
    ? options.preferOnline
    : preferOnlineBrowserVoices;
  let quality = 0;
  if (VOICE_NATURAL_RE.test(label)) quality += 40;
  if (VOICE_ENHANCED_RE.test(label)) quality += 28;
  if (VOICE_PROVIDER_RE.test(label)) quality += 16;
  if (VOICE_COMPACT_RE.test(label)) quality -= 35;
  if (preferOnline) {
    if (voice.localService === false) {
      quality += 35;
      if (VOICE_ONLINE_RE.test(label)) quality += 10;
    }
  } else if (voice.localService === true) {
    quality += 30;
  } else if (voice.localService === false) {
    quality -= 30;
  }

  return localeScore + quality;
}

export function listVoicesFor(voices, role = 'target', options = {}) {
  const list = Array.isArray(voices) ? voices : [];
  if (!list.length) return [];
  const profile = ttsProfile(role, options?.pair || getLanguagePair());
  return list
    .map((voice, index) => ({ voice, score: scoreVoice(voice, profile, options), index }))
    .filter((item) => item.score >= 0)
    .sort((a, b) => (b.score - a.score) || (a.index - b.index))
    .map((item) => item.voice);
}

export function partitionVoicesFor(voices, role = 'target', options = {}) {
  const list = Array.isArray(voices) ? voices : [];
  if (!list.length) return { matching: [], matchingLocal: [], matchingOnline: [], other: [] };
  const profile = ttsProfile(role, options?.pair || getLanguagePair());
  const preferOnline = options && typeof options.preferOnline === 'boolean'
    ? options.preferOnline
    : preferOnlineBrowserVoices;
  const matchingItems = [];
  const otherItems = [];
  for (let index = 0; index < list.length; index += 1) {
    const voice = list[index];
    if (!voice || (!voice.voiceURI && !voice.name)) continue;
    const score = scoreVoice(voice, profile, { preferOnline });
    if (score >= 0) {
      matchingItems.push({ voice, score, index });
    } else {
      otherItems.push({ voice, index });
    }
  }
  matchingItems.sort((a, b) => (b.score - a.score) || (a.index - b.index));
  otherItems.sort((a, b) => {
    const aPreferred = preferOnline
      ? (a.voice.localService === false ? 1 : 0)
      : (a.voice.localService === true ? 1 : 0);
    const bPreferred = preferOnline
      ? (b.voice.localService === false ? 1 : 0)
      : (b.voice.localService === true ? 1 : 0);
    if (aPreferred !== bPreferred) return bPreferred - aPreferred;
    const aLang = normalizeLocaleTag(a.voice.lang).toLowerCase();
    const bLang = normalizeLocaleTag(b.voice.lang).toLowerCase();
    if (aLang !== bLang) return aLang.localeCompare(bLang);
    const aName = String(a.voice.name || a.voice.voiceURI || '').toLowerCase();
    const bName = String(b.voice.name || b.voice.voiceURI || '').toLowerCase();
    if (aName !== bName) return aName.localeCompare(bName);
    return a.index - b.index;
  });
  const matching = matchingItems.map((item) => item.voice);
  const matchingOnline = matching.filter((voice) => isOnlineBrowserVoice(voice));
  const matchingLocal = matching.filter((voice) => !isOnlineBrowserVoice(voice));
  return {
    matching,
    matchingLocal,
    matchingOnline,
    other: otherItems.map((item) => item.voice),
  };
}

export function buildBrowserVoiceGroups(partitioned, langLabel, { preferOnline = preferOnlineBrowserVoices } = {}) {
  const part = partitioned || { matching: [], matchingLocal: [], matchingOnline: [], other: [] };
  const toOption = (voice) => {
    const value = voice?.voiceURI || voice?.name;
    if (!value) return null;
    return { value, label: formatBrowserVoiceLabel(voice) };
  };
  const localOpts = (part.matchingLocal || []).map(toOption).filter(Boolean);
  const onlineOpts = (part.matchingOnline || []).map(toOption).filter(Boolean);
  const otherOpts = (part.other || []).map(toOption).filter(Boolean);

  const groups = [];
  if (localOpts.length && onlineOpts.length) {
    const onlineGroup = { label: `${langLabel} voices (Online)`, options: onlineOpts };
    const localGroup = { label: `${langLabel} voices (Local)`, options: localOpts };
    groups.push(...(preferOnline ? [onlineGroup, localGroup] : [localGroup, onlineGroup]));
  } else if (onlineOpts.length) {
    groups.push({ label: `${langLabel} voices (Online)`, options: onlineOpts });
  } else if (localOpts.length) {
    groups.push({ label: `${langLabel} voices`, options: localOpts });
  }
  if (otherOpts.length) {
    groups.push({ label: 'Other browser voices', options: otherOpts });
  }
  return groups;
}

export function pickVoiceFor(voices, role, preferredName = '', pair = getLanguagePair()) {
  const list = Array.isArray(voices) ? voices : [];
  if (!list.length) return null;
  const p = pair || getLanguagePair();

  const override = String(preferredName || getVoiceOverride(role, p.id, 'browser') || '').trim();
  if (override) {
    const lower = override.toLowerCase();
    const normOverride = normalizeLocaleTag(override).toLowerCase();
    const byUri = list.find((v) => v && v.voiceURI && String(v.voiceURI).toLowerCase() === lower);
    if (byUri) return byUri;
    const byName = list.find((v) => v && v.name && String(v.name).toLowerCase() === lower);
    if (byName) return byName;
    const byLang = list.find((v) => v && v.lang && normalizeLocaleTag(v.lang).toLowerCase() === normOverride);
    if (byLang) return byLang;
  }

  const ranked = listVoicesFor(list, role, { pair: p });
  return ranked.length ? ranked[0] : null;
}

export function ttsLangFor(role, voice, pair = getLanguagePair()) {
  const voiceLang = normalizeLocaleTag(voice?.lang);
  if (voiceLang) return voiceLang;
  const profile = ttsProfile(role, pair);
  const firstLocale = normalizeLocaleTag(profile.tts_locales && profile.tts_locales[0]);
  return firstLocale || normalizeLocaleTag(profile.code) || 'en-US';
}

export function ttsRateFor(role, pair = getLanguagePair()) {
  const profile = ttsProfile(role, pair);
  if (typeof profile.tts_rate === 'number') return profile.tts_rate;
  return (role === 'base' || role === baseCode(pair)) ? 1.0 : 0.92;
}

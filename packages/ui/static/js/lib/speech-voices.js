import { escapeRegExp } from './dom.js';
import {
  baseCode,
  getLanguagePair,
  resolveLanguagePair,
  ttsProfile,
} from './language-state.js';

let voiceOverrides = readLocalVoiceOverrides();
let preferOnlineBrowserVoices = readLocalPreferOnlineVoices();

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
    return (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) ? parsed : {};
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

export function getVoiceOverrides() {
  const out = {};
  for (const [pairId, roles] of Object.entries(voiceOverrides || {})) {
    if (roles && typeof roles === 'object') out[pairId] = { ...roles };
  }
  return out;
}

export function setVoiceOverrides(map, { persist = true } = {}) {
  const next = {};
  if (map && typeof map === 'object') {
    for (const [pairId, roles] of Object.entries(map)) {
      if (!pairId || !roles || typeof roles !== 'object') continue;
      const clean = {};
      if (typeof roles.target === 'string' && roles.target.trim()) clean.target = roles.target.trim();
      if (typeof roles.base === 'string' && roles.base.trim()) clean.base = roles.base.trim();
      if (clean.target || clean.base) next[String(pairId).toLowerCase()] = clean;
    }
  }
  voiceOverrides = next;
  if (persist) writeLocalVoiceOverrides(voiceOverrides);
  return getVoiceOverrides();
}

export function getVoiceOverride(role = 'target', pairId = getLanguagePair().id) {
  const active = getLanguagePair();
  const key = String(pairId || active.id || '').toLowerCase();
  const resolved = pairId ? resolveLanguagePair(pairId) : active;
  const roleKey = (role === 'base' || role === baseCode(resolved)) ? 'base' : 'target';
  return (voiceOverrides[key] && voiceOverrides[key][roleKey]) || '';
}

export function setVoiceOverride(role = 'target', voiceId = '', pairId = getLanguagePair().id) {
  const active = getLanguagePair();
  const key = String(pairId || active.id || '').toLowerCase();
  if (!key) return getVoiceOverrides();
  const resolved = pairId ? resolveLanguagePair(pairId) : active;
  const roleKey = (role === 'base' || role === baseCode(resolved)) ? 'base' : 'target';
  const next = getVoiceOverrides();
  const entry = { ...(next[key] || {}) };
  const cleaned = String(voiceId || '').trim();
  if (cleaned) entry[roleKey] = cleaned;
  else delete entry[roleKey];
  if (entry.target || entry.base) next[key] = entry;
  else delete next[key];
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
    const prefixRe = new RegExp(`^${escapeRegExp(code)}(?:$|-)`, 'i');
    if (prefixRe.test(vLang)) {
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
      const re = new RegExp(`^${escapeRegExp(want)}(?:$|-)`, 'i');
      if (re.test(vLang)) {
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

  const override = String(preferredName || getVoiceOverride(role, p.id) || '').trim();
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

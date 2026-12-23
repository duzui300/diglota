import { escapeHtml, escapeRegExp, fold } from './dom.js';
import { DEFAULT_PAIR } from './default-pair.js';

const SCRIPT_PATTERNS = {
  cjk: /[\u4e00-\u9fff\u3400-\u4dbf]/,
  kana: /[\u3040-\u30ff\u4e00-\u9fff\u3400-\u4dbf\u3005\u30fc]/,
  kana_only: /[\u3040-\u30ff]/,
  hangul: /[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]/,
  cyrillic: /[\u0400-\u04ff]/,
  arabic: /[\u0600-\u06ff]/,
  greek: /[\u0370-\u03ff]/,
  devanagari: /[\u0900-\u097f]/,
  thai: /[\u0e00-\u0e7f]/,
  hebrew: /[\u0590-\u05ff]/,
};

const NON_SPACED_CHAR_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/u;
const HANGUL_CHAR_RE = /[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]/;
const MIXED_SCRIPT_TOKEN_RE = /([\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]+|[\u3040-\u30ff\u4e00-\u9fff\u3400-\u4dbf\u3005\u30fc]+|[\p{Script=Latin}\p{N}]+(?:['’-][\p{Script=Latin}\p{N}]+)*|\s+|[^\s\p{L}\p{N}]+|[\p{L}\p{N}]+)/gu;
const TRIM_PUNCT_RE = /^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu;

let activePair = clonePair(DEFAULT_PAIR);
let availablePairs = [clonePair(DEFAULT_PAIR)];
let availableProfiles = [cloneProfile(DEFAULT_PAIR.base), cloneProfile(DEFAULT_PAIR.target)];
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

export function getVoiceOverride(role = 'target', pairId = activePair.id) {
  const key = String(pairId || activePair.id || '').toLowerCase();
  const resolved = pairId ? resolveLanguagePair(pairId) : activePair;
  const roleKey = (role === 'base' || role === baseCode(resolved)) ? 'base' : 'target';
  return (voiceOverrides[key] && voiceOverrides[key][roleKey]) || '';
}

export function setVoiceOverride(role = 'target', voiceId = '', pairId = activePair.id) {
  const key = String(pairId || activePair.id || '').toLowerCase();
  if (!key) return getVoiceOverrides();
  const resolved = pairId ? resolveLanguagePair(pairId) : activePair;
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

function cloneReadingAid(aid) {
  if (!aid || typeof aid !== 'object') return null;
  return {
    ...aid,
    modes: Array.isArray(aid.modes) ? [...aid.modes] : ['off'],
  };
}

function cloneProfile(profile) {
  return {
    ...profile,
    tts_locales: [...(profile.tts_locales || [])],
    stopwords: [...(profile.stopwords || [])],
    derived_suffixes: [...(profile.derived_suffixes || [])],
    abbreviations: [...(profile.abbreviations || [])],
    proficiency_levels: [...(profile.proficiency_levels || [])],
    reading_aids: Array.isArray(profile.reading_aids)
      ? profile.reading_aids.map(cloneReadingAid).filter(Boolean)
      : [],
    stem_rules: profile.stem_rules && typeof profile.stem_rules === 'object'
      ? { ...profile.stem_rules }
      : {},
  };
}

function clonePair(pair) {
  return {
    ...pair,
    base: cloneProfile(pair.base),
    target: cloneProfile(pair.target),
    reading_aids: Array.isArray(pair.reading_aids)
      ? pair.reading_aids.map(cloneReadingAid).filter(Boolean)
      : undefined,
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
      : [...(fallback.tts_locales || [])],
    stopwords: Array.isArray(incoming.stopwords)
      ? [...incoming.stopwords]
      : [...(fallback.stopwords || [])],
    derived_suffixes: Array.isArray(incoming.derived_suffixes)
      ? [...incoming.derived_suffixes]
      : [...(fallback.derived_suffixes || [])],
    abbreviations: Array.isArray(incoming.abbreviations)
      ? [...incoming.abbreviations]
      : [...(fallback.abbreviations || [])],
    proficiency_levels: Array.isArray(incoming.proficiency_levels)
      ? [...incoming.proficiency_levels]
      : [...(fallback.proficiency_levels || [])],
    reading_aids: Array.isArray(incoming.reading_aids)
      ? incoming.reading_aids.map(cloneReadingAid).filter(Boolean)
      : (Array.isArray(fallback.reading_aids)
        ? fallback.reading_aids.map(cloneReadingAid).filter(Boolean)
        : []),
    stem_rules: incoming.stem_rules && typeof incoming.stem_rules === 'object'
      ? { ...incoming.stem_rules }
      : { ...(fallback.stem_rules || {}) },
  };
}

export function getLanguagePair() {
  return activePair;
}

export function resolveLanguagePair(pairOrId, { fallback = activePair } = {}) {
  if (!pairOrId) return fallback;
  if (typeof pairOrId === 'object' && pairOrId.base && pairOrId.target) {
    return pairOrId;
  }
  const id = String(pairOrId).trim().toLowerCase();
  if (!id) return fallback;

  const matchesId = (pair) => {
    if (!pair) return false;
    if (String(pair.id || '').toLowerCase() === id) return true;
    return Array.isArray(pair.aliases)
      && pair.aliases.some((alias) => String(alias || '').toLowerCase() === id);
  };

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

let cachedAbbrevMatcher = undefined;
let cachedTargetStopwords = null;
const segmenterCache = new Map();

function invalidatePairCaches() {
  cachedAbbrevMatcher = undefined;
  cachedTargetStopwords = null;
}

function getWordSegmenter(locale) {
  if (typeof Intl === 'undefined' || typeof Intl.Segmenter !== 'function') return null;
  const key = String(locale || 'ja');
  let seg = segmenterCache.get(key);
  if (!seg) {
    seg = new Intl.Segmenter(key, { granularity: 'word' });
    segmenterCache.set(key, seg);
  }
  return seg;
}

function buildTargetStopwordSet(pair) {
  const stop = new Set();
  const stops = Array.isArray(pair?.target?.stopwords) ? pair.target.stopwords : [];
  for (const w of stops) {
    if (!w) continue;
    const folded = foldForCompare(w, pair);
    if (folded) stop.add(folded);
  }
  return stop;
}

function getTargetStopwordSet(pair = activePair) {
  const p = pair || activePair;
  if (p === activePair) {
    if (cachedTargetStopwords === null) {
      cachedTargetStopwords = buildTargetStopwordSet(activePair);
    }
    return cachedTargetStopwords;
  }
  return buildTargetStopwordSet(p);
}

export function setLanguagePair(pair) {
  if (!pair || typeof pair !== 'object') return activePair;
  const emptyBase = {
    code: 'en', name: 'English', native_name: 'English', script: 'latin', direction: 'ltr',
    word_spaced: true, cased: true, nouns_capitalized: false,
    min_word_length: 3, min_stem_length: 3, min_source_length: 4,
    derived_suffixes: [], abbreviations: [], stem_rules: {}, tts_locales: [], tts_rate: 1.0,
    accent_chars: '', stopwords: [], reading_aids: [],
  };
  const emptyTarget = {
    code: 'es', name: 'Spanish', native_name: 'Español', script: 'latin', direction: 'ltr',
    word_spaced: true, cased: true, nouns_capitalized: false,
    min_word_length: 3, min_stem_length: 3, min_source_length: 4,
    derived_suffixes: [], abbreviations: [], stem_rules: {}, tts_locales: [], tts_rate: 0.92,
    accent_chars: '', stopwords: [], reading_aids: [],
  };
  const baseDefaults = pair.base && pair.base.code && pair.base.code !== DEFAULT_PAIR.base.code
    ? emptyBase
    : DEFAULT_PAIR.base;
  const targetDefaults = pair.target && pair.target.code && pair.target.code !== DEFAULT_PAIR.target.code
    ? emptyTarget
    : DEFAULT_PAIR.target;

  activePair = {
    ...DEFAULT_PAIR,
    ...pair,
    base: mergeProfile(baseDefaults, pair.base),
    target: mergeProfile(targetDefaults, pair.target),
    reading_aids: Array.isArray(pair.reading_aids)
      ? pair.reading_aids.map(cloneReadingAid).filter(Boolean)
      : undefined,
  };
  invalidatePairCaches();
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
    if (aid.applies_to === 'target' || aid.applies_to === 'both') {
      pushAid(aid, 'target', pair.target?.code);
    }
  }
  for (const aid of (pair.base?.reading_aids || [])) {
    if (aid.applies_to === 'base' || aid.applies_to === 'both') {
      pushAid(aid, 'base', pair.base?.code);
    }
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
  const list = Array.isArray(payload.pairs)
    ? payload.pairs
    : (Array.isArray(payload.languages) ? payload.languages : null);
  if (list && list.length) {
    availablePairs = list.filter((p) => p && typeof p === 'object' && p.id && p.target && p.base);
  }
  if (Array.isArray(payload.profiles) && payload.profiles.length) {
    availableProfiles = payload.profiles
      .filter((p) => p && typeof p === 'object' && p.code && p.name)
      .map(cloneProfile);
  }

  let candidate = null;
  if (typeof payload.active === 'string') {
    candidate = availablePairs.find((p) => p.id === payload.active) || null;
  } else if (payload.active && typeof payload.active === 'object') {
    candidate = payload.active;
  }
  if (!candidate && payload.language && typeof payload.language === 'object') {
    candidate = payload.language;
  }
  if (!candidate && typeof payload.active_pair === 'string') {
    candidate = availablePairs.find((p) => p.id === payload.active_pair) || null;
  }
  if (!candidate && payload.pair && typeof payload.pair === 'object') {
    candidate = payload.pair;
  }
  if (!candidate && payload.language_pair && typeof payload.language_pair === 'object') {
    candidate = payload.language_pair;
  }
  if (!candidate && payload.base && payload.target) {
    candidate = payload;
  }

  if (candidate && (candidate.base || candidate.target)) {
    return setLanguagePair(candidate);
  }
  return activePair;
}

export async function loadLanguagePair(fetcher, url = '/api/languages') {
  if (typeof fetcher !== 'function') return activePair;
  try {
    const data = await fetcher(url);
    return hydrateLanguage(data);
  } catch {
    return activePair;
  }
}

export { syncLanguageLabels } from '../components/shell.js';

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

export function targetLangAttr(pair = activePair) {
  return `lang="${escapeHtml(targetCode(pair))}"`;
}

export function baseLangAttr(pair = activePair) {
  return `lang="${escapeHtml(baseCode(pair))}"`;
}

export function targetTextAttrs(pair = activePair) {
  return `lang="${escapeHtml(targetCode(pair))}" dir="${targetDirection(pair)}"`;
}

export function baseTextAttrs(pair = activePair) {
  return `lang="${escapeHtml(baseCode(pair))}" dir="${baseDirection(pair)}"`;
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

const CONTENT_WORD_SPLIT_RE = /[\s/,(]+/;
const KANJI_CHAR_RE = /[\u4e00-\u9fff\u3400-\u4dbf\u3005]/;
const JA_TOKEN_RE = /[\u4e00-\u9fff\u3400-\u4dbf\u3005]+(?:(?![はをにへのもやでとが])[\u3040-\u309f]){0,5}|[\u30a0-\u30ff\u30fc]+|[\u3040-\u309f\u30fc]{1,3}/g;
const KO_CONTRACTED_ENDINGS = new Set(['셨다', '셨어요', '셨습니다']);

function longestToken(tokens) {
  return tokens.reduce((best, tok) => (tok.length > best.length ? tok : best), tokens[0]);
}

function extractContentWord(word, profile) {
  const raw = String(word || '').trim();
  if (!raw) return '';
  if (profile && profile.word_spaced === false) {
    const normalized = raw.normalize('NFKC');
    const tokens = normalized.match(JA_TOKEN_RE);
    if (!tokens || !tokens.length) return normalized.replace(TRIM_PUNCT_RE, '');
    const kanjiTokens = tokens.filter((tok) => KANJI_CHAR_RE.test(tok));
    return longestToken(kanjiTokens.length ? kanjiTokens : tokens);
  }
  const pieces = raw
    .split(CONTENT_WORD_SPLIT_RE)
    .map((p) => p.replace(TRIM_PUNCT_RE, ''))
    .filter(Boolean);
  if (!pieces.length) return raw.replace(TRIM_PUNCT_RE, '');
  return longestToken(pieces);
}

function normalizeForStem(cleaned, rules, profile) {
  const useNfkc = rules.normalize === 'nfkc'
    || profile.script === 'cjk'
    || profile.script === 'kana'
    || profile.script === 'hangul';
  const text = useNfkc
    ? cleaned.normalize('NFKC').toLowerCase()
    : fold(cleaned).replace(/’/g, "'");
  return { text, useNfkc };
}

function stripProclitics(text, rules) {
  const proclitics = Array.isArray(rules.strip_proclitics) ? rules.strip_proclitics : [];
  for (const prefix of proclitics) {
    if (prefix && text.startsWith(prefix) && text.length > prefix.length) {
      return text.slice(prefix.length);
    }
  }
  return text;
}

function stripPreSuffixes(text, rules) {
  const preSuffixes = Array.isArray(rules.pre_suffixes) ? rules.pre_suffixes : [];
  const preMinLen = Number(rules.pre_suffix_min_len) || 7;
  if (!preSuffixes.length || text.length < preMinLen) return text;
  for (const suffix of preSuffixes) {
    if (suffix && text.endsWith(suffix) && text.length > suffix.length) {
      return text.slice(0, -suffix.length);
    }
  }
  return text;
}

function lookupIrregular(text, rules) {
  const irregulars = rules.irregulars && typeof rules.irregulars === 'object' ? rules.irregulars : null;
  if (irregulars && Object.prototype.hasOwnProperty.call(irregulars, text)) {
    return String(irregulars[text]);
  }
  return null;
}

function hasHangulJongseong(ch) {
  if (!ch) return false;
  const code = ch.charCodeAt(0);
  return code >= 0xac00 && code <= 0xd7a3 && ((code - 0xac00) % 28) !== 0;
}

function stripHangulSuffixes(text, rules) {
  if (text.length <= 1) return { trimmed: text, stripped: false };
  const suffixes = Array.isArray(rules.suffixes) ? rules.suffixes : [];
  const daIndex = suffixes.indexOf('다');
  const verbEndings = daIndex >= 0 ? suffixes.slice(0, daIndex) : suffixes;
  const compoundParticles = daIndex >= 0 ? suffixes.slice(daIndex + 1) : [];

  for (const ending of verbEndings) {
    if (ending && text.endsWith(ending)) {
      const candidate = text.slice(0, -ending.length);
      if (candidate.length >= 1 && (ending.length >= 2 || candidate.length >= 2)) {
        if (KO_CONTRACTED_ENDINGS.has(ending) && !hasHangulJongseong(candidate[candidate.length - 1])) {
          return { trimmed: `${candidate}시`, stripped: true };
        }
        return { trimmed: candidate, stripped: true };
      }
    }
  }

  if (daIndex >= 0 && text.endsWith('다')) {
    const candidate = text.slice(0, -1);
    if (candidate.length >= 2 || (candidate.length === 1 && hasHangulJongseong(candidate[0]))) {
      return { trimmed: candidate, stripped: true };
    }
  }

  if (text.length >= 3) {
    for (const particle of compoundParticles) {
      if (particle && text.endsWith(particle)) {
        const candidate = text.slice(0, -particle.length);
        if (candidate.length >= 2) {
          return { trimmed: candidate, stripped: true };
        }
      }
    }
  }

  const singleParticles = Array.isArray(rules.single_char_suffixes) ? rules.single_char_suffixes : [];
  for (const particle of singleParticles) {
    if (particle && text.endsWith(particle)) {
      const candidate = text.slice(0, -particle.length);
      if (candidate.length >= 1) {
        return { trimmed: candidate, stripped: true };
      }
    }
  }

  return { trimmed: text, stripped: false };
}

function stripKanaSuffixes(text, rules) {
  if (text.length <= 1) return { trimmed: text, stripped: false };
  const suffixes = Array.isArray(rules.suffixes) ? rules.suffixes : [];
  for (const suffix of suffixes) {
    if (suffix && text.endsWith(suffix)) {
      const candidate = text.slice(0, -suffix.length);
      if (candidate && (KANJI_CHAR_RE.test(candidate) || candidate.length >= 2)) {
        return { trimmed: candidate, stripped: true };
      }
    }
  }
  return { trimmed: text, stripped: false };
}

function stripSuffixes(text, rules, profile, minStem, minWordForSuffix) {
  if (profile.script === 'hangul') {
    return stripHangulSuffixes(text, rules);
  }
  if (profile.script === 'kana') {
    return stripKanaSuffixes(text, rules);
  }

  const suffixes = Array.isArray(rules.suffixes) ? rules.suffixes : [];
  if (suffixes.length && text.length >= minWordForSuffix) {
    for (const suffix of suffixes) {
      if (suffix && text.endsWith(suffix)) {
        const candidate = text.slice(0, -suffix.length);
        if (candidate.length >= minStem) {
          return { trimmed: candidate, stripped: true };
        }
      }
    }
  }

  if (Array.isArray(rules.single_char_suffixes) && rules.single_char_suffixes.length) {
    const minSingle = Number.isFinite(Number(rules.min_single_char_stem)) ? Number(rules.min_single_char_stem) : 1;
    for (const suffix of rules.single_char_suffixes) {
      if (suffix && text.endsWith(suffix)) {
        const candidate = text.slice(0, -suffix.length);
        if (candidate.length >= minSingle) {
          return { trimmed: candidate, stripped: true };
        }
      }
    }
  }

  return { trimmed: text, stripped: false };
}

function applyPostSuffixReplacements(trimmed, rules, minStem) {
  if (!Array.isArray(rules.post_suffix_replacements)) return trimmed;
  for (const pair of rules.post_suffix_replacements) {
    if (Array.isArray(pair) && pair.length === 2 && pair[0] && trimmed.endsWith(pair[0])) {
      const replaced = trimmed.slice(0, -pair[0].length) + pair[1];
      if (replaced.length >= minStem) {
        return replaced;
      }
    }
  }
  return trimmed;
}

function applyStemReplacements(text, rules, maxLen) {
  let out = text;
  const replacements = Array.isArray(rules.replacements) ? rules.replacements : [];
  for (const pair of replacements) {
    if (Array.isArray(pair) && pair.length === 2 && pair[0]) {
      out = out.split(pair[0]).join(pair[1]);
    }
  }
  return maxLen > 0 ? out.slice(0, maxLen) : out;
}

function applyStemRules(rawWord, rules, profile) {
  const r = rules && typeof rules === 'object' ? rules : {};
  const cleaned = extractContentWord(rawWord, profile);
  if (!cleaned) return '';

  const { text: normalized, useNfkc } = normalizeForStem(cleaned, r, profile);
  if (!normalized) return '';

  const preserveWords = Array.isArray(r.preserve_words) ? r.preserve_words : [];
  if (preserveWords.includes(normalized)) return normalized;

  let text = stripProclitics(normalized, r);
  text = stripPreSuffixes(text, r);

  const irregular = lookupIrregular(text, r);
  if (irregular !== null) return irregular;

  const profileMinStem = Number(profile?.min_stem_length);
  const fallbackMinStem = Number.isFinite(profileMinStem) && profileMinStem >= 1 ? profileMinStem : minStemLength();
  const minStem = Number.isFinite(Number(r.min_stem)) ? Number(r.min_stem) : fallbackMinStem;
  const minWordForSuffix = Number.isFinite(Number(r.min_word_len_for_suffix))
    ? Number(r.min_word_len_for_suffix)
    : (minStem + 1);
  const maxLen = Number.isFinite(Number(r.max_len)) ? Number(r.max_len) : (useNfkc ? 0 : 6);

  const { trimmed, stripped } = stripSuffixes(text, r, profile, minStem, minWordForSuffix);
  const adjusted = stripped ? applyPostSuffixReplacements(trimmed, r, minStem) : text;
  return applyStemReplacements(adjusted, r, maxLen);
}

export function stemWord(word, pair = activePair) {
  const raw = String(word || '').trim();
  if (!raw) return '';
  const target = (pair || activePair).target;
  return applyStemRules(raw, target.stem_rules, target);
}

export function isTargetStopword(word, pair = activePair) {
  const p = pair || activePair;
  const folded = foldForCompare(word, p);
  if (!folded) return true;
  return getTargetStopwordSet(p).has(folded);
}

export function isTargetLang(lang, pair = activePair) {
  return String(lang || '') === targetCode(pair);
}

export function ttsProfile(role, pair = activePair) {
  const p = pair || activePair;
  return (role === 'base' || role === baseCode(p)) ? p.base : p.target;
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
  const profile = ttsProfile(role, options?.pair || activePair);
  return list
    .map((voice, index) => ({ voice, score: scoreVoice(voice, profile, options), index }))
    .filter((item) => item.score >= 0)
    .sort((a, b) => (b.score - a.score) || (a.index - b.index))
    .map((item) => item.voice);
}

export function partitionVoicesFor(voices, role = 'target', options = {}) {
  const list = Array.isArray(voices) ? voices : [];
  if (!list.length) return { matching: [], matchingLocal: [], matchingOnline: [], other: [] };
  const profile = ttsProfile(role, options?.pair || activePair);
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

export function pickVoiceFor(voices, role, preferredName = '', pair = activePair) {
  const list = Array.isArray(voices) ? voices : [];
  if (!list.length) return null;
  const p = pair || activePair;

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

export function ttsLangFor(role, voice, pair = activePair) {
  const voiceLang = normalizeLocaleTag(voice?.lang);
  if (voiceLang) return voiceLang;
  const profile = ttsProfile(role, pair);
  const firstLocale = normalizeLocaleTag(profile.tts_locales && profile.tts_locales[0]);
  return firstLocale || normalizeLocaleTag(profile.code) || 'en-US';
}

export function ttsRateFor(role, pair = activePair) {
  const profile = ttsProfile(role, pair);
  if (typeof profile.tts_rate === 'number') return profile.tts_rate;
  return (role === 'base' || role === baseCode(pair)) ? 1.0 : 0.92;
}

export const SENTENCE_END = /(?:[.!?…]["'”’)\]]*|[。！？][」』”’"')】）\]]*)\s*$/;

const SENTENCE_BOUNDARY_RE = /(?<cjk>[。！？]+[」』"”'’)\]]*)|(?<latin>[.!?…]+["”'’)\]]*)(?=\s+|$)/gu;
const INITIAL_ABBREV_RE = /(?:^|[^\p{L}\p{N}_])[A-Z]\.$/u;

function buildAbbrevMatcher(abbreviations) {
  const seen = new Set();
  const cleaned = [];
  for (const item of abbreviations || []) {
    const trimmed = String(item || '').trim();
    if (trimmed && !seen.has(trimmed)) {
      seen.add(trimmed);
      cleaned.push(trimmed);
    }
  }
  if (!cleaned.length) return null;
  const joined = cleaned.map((item) => escapeRegExp(item)).join('|');
  const wordRe = new RegExp(`(?:^|[^\\p{L}\\p{N}_])(?:${joined})\\.$`, 'iu');
  return (candidate) => INITIAL_ABBREV_RE.test(candidate) || wordRe.test(candidate);
}

function getAbbrevMatcher(pair = activePair) {
  const p = pair || activePair;
  if (p === activePair) {
    if (cachedAbbrevMatcher === undefined) {
      cachedAbbrevMatcher = buildAbbrevMatcher([
        ...(activePair?.base?.abbreviations || []),
        ...(activePair?.target?.abbreviations || []),
      ]);
    }
    return cachedAbbrevMatcher;
  }
  return buildAbbrevMatcher([
    ...(p?.base?.abbreviations || []),
    ...(p?.target?.abbreviations || []),
  ]);
}

export function splitSentencePieces(text, pair = activePair) {
  const source = String(text ?? '');
  if (!source) return [];
  if (!source.trim()) return [source];

  const isAbbrev = getAbbrevMatcher(pair);

  const sentences = [];
  let start = 0;
  SENTENCE_BOUNDARY_RE.lastIndex = 0;
  for (const match of source.matchAll(SENTENCE_BOUNDARY_RE)) {
    const end = match.index + match[0].length;
    if (match.groups?.latin !== undefined && isAbbrev) {
      const candidate = source.slice(start, end).trimEnd();
      if (isAbbrev(candidate)) continue;
    }
    const piece = source.slice(start, end);
    if (piece.length) sentences.push(piece);
    start = end;
    while (start < source.length && /\s/.test(source[start])) {
      start += 1;
    }
  }
  if (start < source.length) {
    const tail = source.slice(start);
    if (tail.length) sentences.push(tail);
  }
  return sentences;
}

export function isNonSpacedProfile(profile, text = '') {
  if (profile && profile.word_spaced === false) return true;
  if (profile && (profile.script === 'cjk' || profile.script === 'kana')) return true;
  return profile?.script !== 'hangul' && NON_SPACED_CHAR_RE.test(text);
}

export function isNonSpacedRole(role = 'target', text = '', pair = activePair) {
  return isNonSpacedProfile(ttsProfile(role, pair), text);
}

export function splitTargetTokens(text, pair = activePair) {
  const raw = String(text ?? '');
  if (!raw) return [];
  const p = pair || activePair;

  if (isNonSpacedProfile(p.target, raw)) {
    const seg = getWordSegmenter(targetCode(p) || 'ja');
    if (seg) {
      const out = [];
      for (const part of seg.segment(raw)) {
        if (!part.segment) continue;
        if (!part.isWordLike) {
          out.push({ text: part.segment, isWord: false, word: '' });
          continue;
        }
        const clean = part.segment.replace(TRIM_PUNCT_RE, '');
        out.push({ text: part.segment, isWord: Boolean(clean), word: clean });
      }
      return out;
    }
    const parts = raw.match(MIXED_SCRIPT_TOKEN_RE) || [raw];
    return parts.map((part) => {
      if (!part.trim()) return { text: part, isWord: false, word: '' };
      const clean = part.replace(TRIM_PUNCT_RE, '');
      return { text: part, isWord: Boolean(clean), word: clean };
    });
  }

  if (p.target.script === 'hangul' || HANGUL_CHAR_RE.test(raw) || NON_SPACED_CHAR_RE.test(raw)) {
    const parts = raw.match(MIXED_SCRIPT_TOKEN_RE) || [raw];
    return parts.map((part) => {
      if (!part.trim()) return { text: part, isWord: false, word: '' };
      const clean = part.replace(TRIM_PUNCT_RE, '');
      return { text: part, isWord: Boolean(clean), word: clean };
    });
  }

  return raw.split(/(\s+)/).map((part) => {
    if (!part) return null;
    if (!part.trim()) return { text: part, isWord: false, word: '' };
    const clean = part.replace(TRIM_PUNCT_RE, '');
    return { text: part, isWord: Boolean(clean), word: clean };
  }).filter(Boolean);
}

export function tokenizeWords(text, role = 'target', pair = activePair) {
  const profile = ttsProfile(role, pair);
  const raw = String(text ?? '');
  if (!raw.trim()) return [];
  if (isNonSpacedProfile(profile, raw)) {
    const seg = getWordSegmenter(profile.code || 'ja');
    if (seg) {
      const words = [];
      for (const part of seg.segment(raw)) {
        if (!part.isWordLike) continue;
        const clean = part.segment.replace(TRIM_PUNCT_RE, '');
        if (clean) words.push(clean);
      }
      return words;
    }
    return (raw.match(MIXED_SCRIPT_TOKEN_RE) || [])
      .map((part) => part.replace(TRIM_PUNCT_RE, ''))
      .filter(Boolean);
  }
  return raw.split(/[\s/,(]+/)
    .map((w) => w.replace(TRIM_PUNCT_RE, ''))
    .filter(Boolean);
}

export function selectionTarget(text, pair = activePair) {
  const sample = String(text || '');
  const p = pair || activePair;
  const target = p.target;
  const base = p.base;

  if (target.script && base.script && target.script !== base.script) {
    const hanOverlap = (target.script === 'cjk' && base.script === 'kana')
      || (target.script === 'kana' && base.script === 'cjk');
    const targetRe = hanOverlap && target.script === 'kana'
      ? SCRIPT_PATTERNS.kana_only
      : SCRIPT_PATTERNS[target.script];
    const baseRe = hanOverlap && base.script === 'kana'
      ? SCRIPT_PATTERNS.kana_only
      : SCRIPT_PATTERNS[base.script];
    const hasTarget = Boolean(targetRe && targetRe.test(sample));
    const hasBase = Boolean(baseRe && baseRe.test(sample));
    if (hanOverlap) {
      // Shared Han characters are neutral until kana appears.
      const hasKana = SCRIPT_PATTERNS.kana_only.test(sample);
      if (hasKana) return target.script === 'kana' ? base.name : target.name;
      return target.script === 'cjk' ? base.name : target.name;
    }
    if (hasTarget && !hasBase) return base.name;
    if (hasBase && !hasTarget) return target.name;
    if (hasTarget && hasBase) {
      const targetCount = (sample.match(new RegExp(targetRe.source, 'g')) || []).length;
      const baseCount = (sample.match(new RegExp(baseRe.source, 'g')) || []).length;
      return targetCount >= baseCount ? base.name : target.name;
    }
    return target.name;
  }

  const targetAccentSet = new Set([...String(target.accent_chars || '')]);
  const baseAccentSet = new Set([...String(base.accent_chars || '')]);
  const targetOnlyAccents = [...targetAccentSet].filter((ch) => !baseAccentSet.has(ch)).join('');
  const baseOnlyAccents = [...baseAccentSet].filter((ch) => !targetAccentSet.has(ch)).join('');

  const hasTargetOnlyAccent = Boolean(
    targetOnlyAccents && new RegExp(`[${escapeRegExp(targetOnlyAccents)}]`).test(sample),
  );
  const hasBaseOnlyAccent = Boolean(
    baseOnlyAccents && new RegExp(`[${escapeRegExp(baseOnlyAccents)}]`).test(sample),
  );
  if (hasTargetOnlyAccent && !hasBaseOnlyAccent) return base.name;
  if (hasBaseOnlyAccent && !hasTargetOnlyAccent) return target.name;

  const baseSet = new Set((base.stopwords || []).map((w) => fold(w)));
  const rawCues = Array.isArray(target.stopwords) ? target.stopwords : [];
  const cues = rawCues.filter((w) => w && !baseSet.has(fold(w)));

  if (cues.length) {
    const cuePattern = cues.map((w) => escapeRegExp(w)).join('|');
    const cueRe = new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(?:${cuePattern})(?![\\p{L}\\p{N}\\p{M}])`, 'iu');
    if (cueRe.test(sample)) return base.name;
  }

  return target.name;
}

function activeBlankStopwords() {
  return getTargetStopwordSet(activePair);
}

export function blankOut(sentence, term) {
  const text = String(sentence ?? '');
  const targetTerm = String(term ?? '').trim();
  if (!text || !targetTerm) return null;

  if (isNonSpacedProfile(activePair.target, targetTerm) || HANGUL_CHAR_RE.test(targetTerm) || NON_SPACED_CHAR_RE.test(targetTerm)) {
    const cleanTerm = targetTerm.replace(TRIM_PUNCT_RE, '');
    if (cleanTerm && text.includes(cleanTerm)) {
      return { sentence: text.replace(cleanTerm, '_____'), kind: cleanTerm.includes(' ') ? 'phrase' : 'word' };
    }
    const tokens = tokenizeWords(targetTerm, 'target');
    if (tokens.length >= 2) {
      const first = tokens[0];
      const last = tokens[tokens.length - 1];
      const pattern = new RegExp(`(${escapeRegExp(first)}[^。！？.!?]{0,24}?${escapeRegExp(last)})`, 'u');
      if (pattern.test(text)) {
        return { sentence: text.replace(pattern, '_____'), kind: 'phrase' };
      }
    }
    for (const candidate of tokens) {
      if (text.includes(candidate)) {
        return { sentence: text.replace(candidate, '_____'), kind: 'word' };
      }
    }
    return null;
  }

  const clean = (word) => word.replace(/[.,;:!?¡¿"“”]/g, '');
  const trimmedTerm = clean(targetTerm).trim();
  const exactTermPattern = trimmedTerm
    ? new RegExp(
        `(?<![\\p{L}\\p{N}\\p{M}])(${trimmedTerm.split(/\s+/).map(escapeRegExp).join('\\s+')})(?![\\p{L}\\p{N}\\p{M}])`,
        'iu',
      )
    : null;
  if (exactTermPattern && exactTermPattern.test(text)) {
    const kind = trimmedTerm.includes(' ') ? 'phrase' : 'word';
    return { sentence: text.replace(exactTermPattern, '_____'), kind };
  }

  const words = targetTerm.split(/[\s/,(]+/).map(clean).filter(Boolean);
  const stopwords = activeBlankStopwords();
  const content = words.filter((w) => w.length >= 2 && !stopwords.has(fold(w)));

  if (content.length >= 2) {
    const first = content[0];
    const last = content[content.length - 1];
    const firstPart = first.length >= 4
      ? `${escapeRegExp(first.slice(0, Math.max(4, first.length - 2)))}[^\\s.,;:!?。！？]*`
      : escapeRegExp(first);
    const lastPart = last.length >= 4
      ? `${escapeRegExp(last.slice(0, Math.max(4, last.length - 2)))}[^\\s.,;:!?。！？]*`
      : `${escapeRegExp(last)}(?![\\p{L}\\p{N}\\p{M}])`;
    const pattern = new RegExp(
      `(?<![\\p{L}\\p{N}\\p{M}])(${firstPart}[^.!?。！？]{0,42}?${lastPart})`,
      'iu',
    );
    if (pattern.test(text)) {
      return { sentence: text.replace(pattern, '_____'), kind: 'phrase' };
    }
  }

  const candidates = content.length
    ? content
    : [...words].sort((a, b) => b.length - a.length);
  for (const candidate of candidates) {
    const exactRe = new RegExp(
      `(?<![\\p{L}\\p{N}\\p{M}])(${escapeRegExp(candidate)})(?![\\p{L}\\p{N}\\p{M}])`,
      'iu',
    );
    if (exactRe.test(text)) {
      return { sentence: text.replace(exactRe, '_____'), kind: 'word' };
    }
    if (candidate.length < 4) continue;
    const head = candidate.slice(0, Math.max(4, candidate.length - 2));
    const stemRe = new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(${escapeRegExp(head)}[^\\s.,;:!?。！？]*)`, 'iu');
    if (stemRe.test(text)) {
      return { sentence: text.replace(stemRe, '_____'), kind: 'word' };
    }
  }
  return null;
}

export function foldForCompare(text, pair = activePair) {
  const script = (pair || activePair).target?.script;
  if (script === 'cjk' || script === 'kana' || script === 'hangul') {
    return String(text ?? '').trim().toLowerCase().normalize('NFKC');
  }
  return fold(String(text ?? '').trim());
}

export function dictionaryForm(card) {
  const lemma = String((card && card.lemma) || '').trim();
  const term = String((card && card.term) || '').trim();
  if (!lemma || !term || foldForCompare(lemma) === foldForCompare(term)) return '';
  const label = String((card && card.pos) || '').toLowerCase() === 'verb' ? 'infinitive' : 'dictionary form';
  return `<div class="form-of">${escapeHtml(label)} <b ${targetTextAttrs()}>${escapeHtml(lemma)}</b></div>`;
}

export function highlightIn(sentence, term) {
  const raw = String(sentence ?? '');
  const head = String(term ?? '').trim().split(/\s+/)[0] || '';
  const stem = head.replace(TRIM_PUNCT_RE, '');
  if (!stem) return escapeHtml(raw);

  const escapedStem = escapeRegExp(stem);
  const pattern = isNonSpacedProfile(activePair.target, stem) || HANGUL_CHAR_RE.test(stem) || NON_SPACED_CHAR_RE.test(stem)
    ? new RegExp(`(${escapedStem})`, 'iu')
    : new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(${escapedStem}[\\p{L}\\p{M}]*)`, 'iu');

  const match = pattern.exec(raw);
  if (!match) return escapeHtml(raw);

  const start = match.index;
  const end = start + match[0].length;
  return `${escapeHtml(raw.slice(0, start))}<b>${escapeHtml(match[0])}</b>${escapeHtml(raw.slice(end))}`;
}

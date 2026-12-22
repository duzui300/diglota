import { escapeHtml, escapeRegExp, fold } from './dom.js';

const DEFAULT_BASE_STOPWORDS = [
  'the', 'and', 'for', 'that', 'with', 'this', 'from', 'have', 'been', 'were',
  'are', 'was', 'will', 'would', 'could', 'should', 'they', 'them', 'their',
  'there', 'here', 'what', 'when', 'where', 'which', 'while', 'whose', 'about',
  'into', 'over', 'than', 'then', 'more', 'most', 'some', 'such', 'only',
  'also', 'just', 'very', 'much', 'many', 'other', 'these', 'those', 'your',
  'our', 'ours', 'its', 'does', 'did', 'doing', 'done', 'make', 'makes', 'made',
  'a', 'an', 'of', 'in', 'on', 'at', 'by', 'to', 'as', 'is', 'am', 'it', 'or',
  'but', 'not', 'no', 'nor', 'so', 'if', 'be', 'being', 'do', 'has', 'had',
  'can', 'may', 'might', 'must', 'my', 'me', 'we', 'us', 'he', 'she', 'his',
  'her', 'him', 'one', 'two', 'all', 'any', 'out', 'up', 'down', 'off', 'own',
  'same', 'too', 'why', 'how', 'who', 'whom', 'both', 'each', 'few', 'i',
];

const DEFAULT_SPANISH_STOPWORDS = [
  'el', 'la', 'los', 'las', 'de', 'que', 'en', 'con', 'para', 'por',
  'un', 'una', 'es', 'son', 'se', 'del', 'al', 'y', 'o', 'su',
  'me', 'te', 'nos', 'os', 'lo', 'le',
];

const DEFAULT_PAIR = {
  id: 'en-es',
  label: 'English → Spanish',
  base: {
    code: 'en',
    name: 'English',
    native_name: 'English',
    script: 'latin',
    direction: 'ltr',
    word_spaced: true,
    cased: true,
    nouns_capitalized: false,
    proficiency_scale: 'CEFR',
    proficiency_levels: ['A1', 'A2', 'B1', 'B2', 'C1'],
    min_word_length: 3,
    min_stem_length: 3,
    min_source_length: 4,
    derived_suffixes: [],
    stem_rules: {},
    tts_locales: ['en-US', 'en-GB', 'en'],
    tts_rate: 1.0,
    accent_chars: '',
    stopwords: DEFAULT_BASE_STOPWORDS,
    reading_aids: [],
  },
  target: {
    code: 'es',
    name: 'Spanish',
    native_name: 'Español',
    script: 'latin',
    direction: 'ltr',
    word_spaced: true,
    cased: true,
    nouns_capitalized: false,
    proficiency_scale: 'CEFR',
    proficiency_levels: ['A1', 'A2', 'B1', 'B2', 'C1'],
    min_word_length: 3,
    min_stem_length: 3,
    min_source_length: 4,
    derived_suffixes: [],
    stem_rules: {
      normalize: 'fold',
      pre_suffixes: ['se', 'me', 'te', 'nos', 'os', 'lo', 'la', 'le', 'los', 'las', 'les'],
      pre_suffix_min_len: 7,
      replacements: [['ue', 'o'], ['ie', 'e']],
      suffixes: ['ando', 'iendo', 'ado', 'ido', 'ar', 'er', 'ir', 'es', 'os', 'as', 'o', 'a', 'e', 's'],
      post_suffix_replacements: [['qu', 'c'], ['gu', 'g']],
      min_stem: 3,
      max_len: 6,
    },
    tts_locales: ['es-ES', 'es-MX', 'es-US', 'es-AR', 'es-CO', 'es'],
    tts_rate: 0.92,
    accent_chars: 'áéíóúñü¿¡ÁÉÍÓÚÑÜ',
    stopwords: DEFAULT_SPANISH_STOPWORDS,
    reading_aids: [
      {
        id: 'ipa',
        kind: 'phonetic',
        label: 'IPA',
        default_mode: 'off',
        applies_to: 'target',
        modes: ['off', 'on'],
      },
    ],
  },
};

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
  const roleKey = (role === 'base' || role === baseCode()) ? 'base' : 'target';
  return (voiceOverrides[key] && voiceOverrides[key][roleKey]) || '';
}

export function setVoiceOverride(role = 'target', voiceId = '', pairId = activePair.id) {
  const key = String(pairId || activePair.id || '').toLowerCase();
  if (!key) return getVoiceOverrides();
  const roleKey = (role === 'base' || role === baseCode()) ? 'base' : 'target';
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

export function setLanguagePair(pair) {
  if (!pair || typeof pair !== 'object') return activePair;
  const emptyBase = {
    code: 'en', name: 'English', native_name: 'English', script: 'latin', direction: 'ltr',
    word_spaced: true, cased: true, nouns_capitalized: false,
    min_word_length: 3, min_stem_length: 3, min_source_length: 4,
    derived_suffixes: [], stem_rules: {}, tts_locales: [], tts_rate: 1.0,
    accent_chars: '', stopwords: [], reading_aids: [],
  };
  const emptyTarget = {
    code: 'es', name: 'Spanish', native_name: 'Español', script: 'latin', direction: 'ltr',
    word_spaced: true, cased: true, nouns_capitalized: false,
    min_word_length: 3, min_stem_length: 3, min_source_length: 4,
    derived_suffixes: [], stem_rules: {}, tts_locales: [], tts_rate: 0.92,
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

export function syncLanguageLabels() {
  if (typeof document === 'undefined') return;
  if (document.documentElement) {
    document.documentElement.lang = baseCode();
  }
  const tName = targetName();
  const bName = baseName();
  document.title = `Diglota: ${pairLabel(activePair)}`;

  const btnFade = document.getElementById('btn-mode-fade');
  if (btnFade) {
    btnFade.textContent = `Fade ${bName}`;
    btnFade.title = `Fade ${bName} so ${tName} stands out (F)`;
  }
  const btnTarget = document.getElementById('btn-mode-target');
  if (btnTarget) {
    btnTarget.textContent = `${tName} only`;
    btnTarget.title = `Hide ${bName} and read only ${tName} (E)`;
  }
  const playerTargetOnly = document.getElementById('player-target-only');
  if (playerTargetOnly) {
    playerTargetOnly.textContent = `${tName} only`;
    playerTargetOnly.title = `Read only ${tName} phrases aloud`;
  }

  const baseSelect = document.getElementById('pair-base');
  const targetSelect = document.getElementById('pair-target');
  if (baseSelect && targetSelect) {
    const profileMap = new Map();
    for (const prof of availableProfiles) {
      if (prof && prof.code) profileMap.set(prof.code, prof);
    }
    for (const pair of availablePairs) {
      if (pair?.base?.code && !profileMap.has(pair.base.code)) profileMap.set(pair.base.code, pair.base);
      if (pair?.target?.code && !profileMap.has(pair.target.code)) profileMap.set(pair.target.code, pair.target);
    }
    if (activePair?.base?.code && !profileMap.has(activePair.base.code)) {
      profileMap.set(activePair.base.code, activePair.base);
    }
    if (activePair?.target?.code && !profileMap.has(activePair.target.code)) {
      profileMap.set(activePair.target.code, activePair.target);
    }
    const profiles = [...profileMap.values()];
    const desired = profiles.map((p) => `${p.code}:${p.name}`).join('|');
    if (baseSelect.dataset.profiles !== desired) {
      const optionsHtml = profiles
        .map((p) => `<option value="${escapeHtml(p.code)}">${escapeHtml(p.name)}</option>`)
        .join('');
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
    const pairs = availablePairs.length ? availablePairs : [activePair];
    const desired = pairs.map((p) => `${p.id}:${pairLabel(p)}`).join('|');
    if (switcher.dataset.pairs !== desired) {
      switcher.innerHTML = pairs
        .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(pairLabel(p))}</option>`)
        .join('');
      switcher.dataset.pairs = desired;
    }
    switcher.value = activePair.id;
  }
}

export const targetCode = () => activePair.target.code || 'es';
export const baseCode = () => activePair.base.code || 'en';
export const targetName = () => activePair.target.name || 'Spanish';
export const baseName = () => activePair.base.name || 'English';
export const targetDirection = () => (activePair.target.direction === 'rtl' ? 'rtl' : 'ltr');
export const baseDirection = () => (activePair.base.direction === 'rtl' ? 'rtl' : 'ltr');
export const minWordLength = () => {
  const n = Number(activePair.target.min_word_length);
  return Number.isFinite(n) && n >= 1 ? n : 2;
};
export const minStemLength = () => {
  const n = Number(activePair.target.min_stem_length);
  return Number.isFinite(n) && n >= 1 ? n : 3;
};
export function isWordSpaced(role = 'target') {
  return ttsProfile(role).word_spaced !== false;
}

export function targetDirAttr() {
  return targetDirection() === 'rtl' ? ' dir="rtl"' : '';
}

export function proseDirection(readingMode = 'bilingual') {
  if (baseDirection() === 'rtl') return 'rtl';
  if (readingMode === 'target' && targetDirection() === 'rtl') return 'rtl';
  return 'ltr';
}

export function targetLangAttr() {
  return `lang="${escapeHtml(targetCode())}"`;
}

export function baseLangAttr() {
  return `lang="${escapeHtml(baseCode())}"`;
}

export function setTargetLang(el) {
  if (el && typeof el.setAttribute === 'function') {
    el.setAttribute('lang', targetCode());
  }
  return el;
}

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

function applyStemRules(cleaned, rules, profile) {
  const r = rules && typeof rules === 'object' ? rules : {};
  const useNfkc = r.normalize === 'nfkc'
    || profile.script === 'cjk'
    || profile.script === 'kana'
    || profile.script === 'hangul';
  let text = useNfkc
    ? cleaned.normalize('NFKC').toLowerCase()
    : fold(cleaned).replace(/’/g, "'");
  if (!text) return '';

  const preserveWords = Array.isArray(r.preserve_words) ? r.preserve_words : [];
  if (preserveWords.includes(text)) return text;

  const proclitics = Array.isArray(r.strip_proclitics) ? r.strip_proclitics : [];
  for (const prefix of proclitics) {
    if (prefix && text.startsWith(prefix) && text.length > prefix.length) {
      text = text.slice(prefix.length);
      break;
    }
  }

  const preSuffixes = Array.isArray(r.pre_suffixes) ? r.pre_suffixes : [];
  const preMinLen = Number(r.pre_suffix_min_len) || 7;
  if (preSuffixes.length && text.length >= preMinLen) {
    for (const suffix of preSuffixes) {
      if (suffix && text.endsWith(suffix) && text.length > suffix.length) {
        text = text.slice(0, -suffix.length);
        break;
      }
    }
  }

  const irregulars = r.irregulars && typeof r.irregulars === 'object' ? r.irregulars : null;
  if (irregulars && Object.prototype.hasOwnProperty.call(irregulars, text)) {
    return String(irregulars[text]);
  }

  const minStem = Number.isFinite(Number(r.min_stem)) ? Number(r.min_stem) : minStemLength();
  const minWordForSuffix = Number.isFinite(Number(r.min_word_len_for_suffix))
    ? Number(r.min_word_len_for_suffix)
    : (minStem + 1);
  const maxLen = Number.isFinite(Number(r.max_len)) ? Number(r.max_len) : (useNfkc ? 0 : 6);

  let trimmed = text;
  const suffixes = Array.isArray(r.suffixes) ? r.suffixes : [];
  let stripped = false;
  if (suffixes.length && text.length >= minWordForSuffix) {
    for (const suffix of suffixes) {
      if (suffix && text.endsWith(suffix)) {
        const candidate = text.slice(0, -suffix.length);
        if (candidate.length >= minStem) {
          trimmed = candidate;
          stripped = true;
          break;
        }
      }
    }
  }

  if (!stripped && Array.isArray(r.single_char_suffixes) && r.single_char_suffixes.length) {
    const minSingle = Number.isFinite(Number(r.min_single_char_stem)) ? Number(r.min_single_char_stem) : 1;
    for (const suffix of r.single_char_suffixes) {
      if (suffix && text.endsWith(suffix)) {
        const candidate = text.slice(0, -suffix.length);
        if (candidate.length >= minSingle) {
          trimmed = candidate;
          stripped = true;
          break;
        }
      }
    }
  }

  if (stripped && Array.isArray(r.post_suffix_replacements)) {
    for (const pair of r.post_suffix_replacements) {
      if (Array.isArray(pair) && pair.length === 2 && pair[0] && trimmed.endsWith(pair[0])) {
        const replaced = trimmed.slice(0, -pair[0].length) + pair[1];
        if (replaced.length >= minStem) {
          trimmed = replaced;
          break;
        }
      }
    }
  }

  let out = stripped ? trimmed : text;
  const replacements = Array.isArray(r.replacements) ? r.replacements : [];
  for (const pair of replacements) {
    if (Array.isArray(pair) && pair.length === 2 && pair[0]) {
      out = out.split(pair[0]).join(pair[1]);
    }
  }
  return maxLen > 0 ? out.slice(0, maxLen) : out;
}

export function stemWord(word) {
  const cleaned = String(word || '').trim().replace(TRIM_PUNCT_RE, '');
  if (!cleaned) return '';
  return applyStemRules(cleaned, activePair.target.stem_rules, activePair.target);
}

export function isTargetStopword(word) {
  const folded = foldForCompare(word);
  if (!folded) return true;
  const stops = Array.isArray(activePair.target.stopwords) ? activePair.target.stopwords : [];
  for (const stop of stops) {
    if (foldForCompare(stop) === folded) return true;
  }
  return false;
}

export function isTargetLang(lang) {
  return String(lang || '') === targetCode();
}

function ttsProfile(role) {
  return (role === 'base' || role === baseCode()) ? activePair.base : activePair.target;
}

const VOICE_NATURAL_RE = /\b(neural|natural)\b/i;
const VOICE_ENHANCED_RE = /\b(online|premium|enhanced|siri|wavenet|studio|hd)\b/i;
const VOICE_PROVIDER_RE = /\b(google|microsoft|apple|aria|jenny|guy|dalia|elena|alvaro|nanami|keita|sunhi|injoon)\b/i;
const VOICE_COMPACT_RE = /\b(compact|espeak|festival|mbrola|flite|pico|eloquence)\b/i;

export function scoreVoice(voice, roleOrProfile = 'target') {
  if (!voice || !voice.lang) return -1;
  const profile = (roleOrProfile && typeof roleOrProfile === 'object')
    ? roleOrProfile
    : ttsProfile(roleOrProfile);
  const locales = profile.tts_locales && profile.tts_locales.length
    ? profile.tts_locales
    : [profile.code].filter(Boolean);

  const normalize = (tag) => String(tag || '').replace(/_/g, '-').toLowerCase();
  const vLang = normalize(voice.lang);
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
      const re = new RegExp(`^${escapeRegExp(want)}(?:$|-)`, 'i');
      if (re.test(vLang)) {
        localeScore = 55 - Math.min(i * 4, 20);
        break;
      }
    }
  }
  if (localeScore < 0) return -1;

  const label = `${voice.name || ''} ${voice.voiceURI || ''}`;
  let quality = 0;
  if (VOICE_NATURAL_RE.test(label)) quality += 40;
  if (VOICE_ENHANCED_RE.test(label)) quality += 28;
  if (VOICE_PROVIDER_RE.test(label)) quality += 16;
  if (VOICE_COMPACT_RE.test(label)) quality -= 35;
  if (voice.localService === false) quality += 4;

  return localeScore + quality;
}

export function listVoicesFor(voices, role = 'target') {
  const list = Array.isArray(voices) ? voices : [];
  if (!list.length) return [];
  const profile = ttsProfile(role);
  return list
    .map((voice, index) => ({ voice, score: scoreVoice(voice, profile), index }))
    .filter((item) => item.score >= 0)
    .sort((a, b) => (b.score - a.score) || (a.index - b.index))
    .map((item) => item.voice);
}

export function pickVoiceFor(voices, role, preferredName = '') {
  const list = Array.isArray(voices) ? voices : [];
  if (!list.length) return null;

  const override = String(preferredName || getVoiceOverride(role) || '').trim();
  if (override) {
    const lower = override.toLowerCase();
    const byUri = list.find((v) => v && v.voiceURI && String(v.voiceURI).toLowerCase() === lower);
    if (byUri) return byUri;
    const byName = list.find((v) => v && v.name && String(v.name).toLowerCase() === lower);
    if (byName) return byName;
    const byLang = list.find((v) => v && v.lang && String(v.lang).replace(/_/g, '-').toLowerCase() === lower);
    if (byLang) return byLang;
  }

  const ranked = listVoicesFor(list, role);
  return ranked.length ? ranked[0] : null;
}

export function ttsLangFor(role, voice) {
  if (voice && voice.lang) return voice.lang;
  const profile = ttsProfile(role);
  return (profile.tts_locales && profile.tts_locales[0]) || profile.code || 'en-US';
}

export function ttsRateFor(role) {
  const profile = ttsProfile(role);
  if (typeof profile.tts_rate === 'number') return profile.tts_rate;
  return (role === 'base' || role === baseCode()) ? 1.0 : 0.92;
}

export const SENTENCE_END = /(?:[.!?…]["'”’)\]]*|[。！？][」』”’"')】）\]]*)\s*$/;

const SENTENCE_SPLIT_RE = /(?<=[.!?…]["'”’)\]]*)\s+|(?<=[。！？][」』”’"')】）\]]*)\s+|(?<=[。！？][」』”’"')】）\]]*)(?=[^\s])/u;

export function splitSentencePieces(text) {
  return String(text ?? '').split(SENTENCE_SPLIT_RE).filter((piece) => piece.length);
}

export function isNonSpacedProfile(profile, text = '') {
  if (profile && profile.word_spaced === false) return true;
  if (profile && (profile.script === 'cjk' || profile.script === 'kana')) return true;
  return profile?.script !== 'hangul' && NON_SPACED_CHAR_RE.test(text);
}

export function isNonSpacedRole(role = 'target', text = '') {
  return isNonSpacedProfile(ttsProfile(role), text);
}

export function splitTargetTokens(text) {
  const raw = String(text ?? '');
  if (!raw) return [];

  if (isNonSpacedProfile(activePair.target, raw)) {
    if (typeof Intl !== 'undefined' && typeof Intl.Segmenter === 'function') {
      const seg = new Intl.Segmenter(targetCode() || 'ja', { granularity: 'word' });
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

  if (activePair.target.script === 'hangul' || HANGUL_CHAR_RE.test(raw) || NON_SPACED_CHAR_RE.test(raw)) {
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

export function tokenizeWords(text, role = 'target') {
  const profile = ttsProfile(role);
  const raw = String(text ?? '');
  if (!raw.trim()) return [];
  if (isNonSpacedProfile(profile, raw)) {
    if (typeof Intl !== 'undefined' && typeof Intl.Segmenter === 'function') {
      const seg = new Intl.Segmenter(profile.code || 'ja', { granularity: 'word' });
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

export function selectionTarget(text) {
  const sample = String(text || '');
  const target = activePair.target;
  const base = activePair.base;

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
  const stop = new Set();
  for (const w of activePair.target.stopwords || []) {
    if (w) stop.add(foldForCompare(w));
  }
  return stop;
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

export function foldForCompare(text) {
  const script = activePair.target.script;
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
  return `<div class="form-of">${escapeHtml(label)} <b ${targetLangAttr()}>${escapeHtml(lemma)}</b></div>`;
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

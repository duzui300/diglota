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
    word_spaced: true,
    cased: true,
    proficiency_scale: 'CEFR',
    tts_locales: ['en-US', 'en-GB', 'en'],
    tts_rate: 1.0,
    stopwords: DEFAULT_BASE_STOPWORDS,
  },
  target: {
    code: 'es',
    name: 'Spanish',
    native_name: 'Español',
    script: 'latin',
    word_spaced: true,
    cased: true,
    proficiency_scale: 'CEFR',
    tts_locales: ['es-ES', 'es-MX', 'es-US', 'es-AR', 'es-CO', 'es'],
    tts_rate: 0.92,
    accent_chars: 'áéíóúñü¿¡ÁÉÍÓÚÑÜ',
    stopwords: DEFAULT_SPANISH_STOPWORDS,
  },
};

const DEFAULT_BLANK_STOPWORDS = new Set([
  'se', 'me', 'te', 'nos', 'os', 'lo', 'la', 'le', 'los', 'las',
  'el', 'un', 'una', 'de', 'del', 'a', 'al', 'en', 'con', 'por', 'para', 'que', 'y', 'o', 'su',
]);

const SCRIPT_PATTERNS = {
  cjk: /[\u4e00-\u9fff\u3400-\u4dbf]/,
  kana: /[\u3040-\u30ff\u4e00-\u9fff]/,
  hangul: /[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]/,
  cyrillic: /[\u0400-\u04ff]/,
  arabic: /[\u0600-\u06ff]/,
  greek: /[\u0370-\u03ff]/,
};

const NON_SPACED_CHAR_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/u;
const HANGUL_CHAR_RE = /[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]/;
const MIXED_SCRIPT_TOKEN_RE = /([\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]+|[\u3040-\u30ff\u4e00-\u9fff\u3400-\u4dbf\u3005\u30fc]+|[\p{Script=Latin}\p{N}]+(?:['’-][\p{Script=Latin}\p{N}]+)*|\s+|[^\s\p{L}\p{N}]+|[\p{L}\p{N}]+)/gu;
const TRIM_PUNCT_RE = /^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu;

const KO_PARTICLES = [
  '에서는', '으로는', '에게는', '한테서', '에서도', '으로도',
  '부터', '까지', '에서', '에게', '으로', '에는', '에도', '한테',
  '처럼', '보다', '마저', '조차', '밖에', '이나', '이랑',
  '은', '는', '이', '가', '을', '를', '에', '로', '와', '과', '도', '만', '의',
];

let activePair = clonePair(DEFAULT_PAIR);
let availablePairs = [clonePair(DEFAULT_PAIR)];

function clonePair(pair) {
  return {
    ...pair,
    base: { ...pair.base, tts_locales: [...(pair.base.tts_locales || [])], stopwords: [...(pair.base.stopwords || [])] },
    target: { ...pair.target, tts_locales: [...(pair.target.tts_locales || [])], stopwords: [...(pair.target.stopwords || [])] },
  };
}

export function getAvailablePairs() {
  return availablePairs.map(clonePair);
}

function mergeProfile(fallback, incoming) {
  if (!incoming || typeof incoming !== 'object') return { ...fallback };
  return {
    ...fallback,
    ...incoming,
    tts_locales: Array.isArray(incoming.tts_locales) && incoming.tts_locales.length
      ? [...incoming.tts_locales]
      : [...(fallback.tts_locales || [])],
    stopwords: Array.isArray(incoming.stopwords)
      ? [...incoming.stopwords]
      : [...(fallback.stopwords || [])],
  };
}

export function getLanguagePair() {
  return activePair;
}

export function setLanguagePair(pair) {
  if (!pair || typeof pair !== 'object') return activePair;
  const baseDefaults = pair.base && pair.base.code && pair.base.code !== DEFAULT_PAIR.base.code
    ? { code: 'en', name: 'English', native_name: 'English', script: 'latin', word_spaced: true, cased: true, tts_locales: [], tts_rate: 1.0, stopwords: [] }
    : DEFAULT_PAIR.base;
  const targetDefaults = pair.target && pair.target.code && pair.target.code !== DEFAULT_PAIR.target.code
    ? { code: 'es', name: 'Spanish', native_name: 'Español', script: 'latin', word_spaced: true, cased: true, tts_locales: [], tts_rate: 0.92, accent_chars: '', stopwords: [] }
    : DEFAULT_PAIR.target;

  activePair = {
    ...DEFAULT_PAIR,
    ...pair,
    base: mergeProfile(baseDefaults, pair.base),
    target: mergeProfile(targetDefaults, pair.target),
  };
  return activePair;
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

const ES_REFLEXIVE_RE = /(?:se|me|te|nos|os|lo|la|le|los|las|les)$/;
const ES_ENDING_RE = /(?:ando|iendo|ado|ido|ar|er|ir|es|os|as|o|a|e|s)$/;
const FR_ENDING_RE = /(?:aient|erait|irait|ions|iez|ons|ez|ent|ant|ais|ait|er|ir|re|es|s|e)$/;

export function stemWord(word) {
  const cleaned = String(word || '').trim().replace(TRIM_PUNCT_RE, '');
  if (!cleaned) return '';
  const code = targetCode();
  if (code === 'ko') {
    const norm = cleaned.normalize('NFKC');
    if (norm.length <= 2) return norm;
    for (const particle of KO_PARTICLES) {
      if (norm.endsWith(particle)) {
        const candidate = norm.slice(0, -particle.length);
        if (candidate.length >= 2) return candidate;
      }
    }
    return norm;
  }
  let text = fold(cleaned);
  if (!text) return '';
  if (code === 'es') {
    if (text.length > 6) text = text.replace(ES_REFLEXIVE_RE, '');
    text = text.replace(/ue/g, 'o').replace(/ie/g, 'e');
    const trimmed = text.replace(ES_ENDING_RE, '');
    return (trimmed.length >= 3 ? trimmed : text).slice(0, 6);
  }
  if (code === 'fr') {
    if (text.includes("'") || text.includes('’')) {
      text = text.split(/['’]/).pop() || text;
    }
    const trimmed = text.replace(FR_ENDING_RE, '');
    return (trimmed.length >= 3 ? trimmed : text).slice(0, 6);
  }
  return text.slice(0, 6);
}

export function isTargetStopword(word) {
  const folded = foldForCompare(word);
  if (!folded) return true;
  const stops = activePair.target.stopwords && activePair.target.stopwords.length
    ? activePair.target.stopwords
    : DEFAULT_SPANISH_STOPWORDS;
  for (const stop of stops) {
    if (foldForCompare(stop) === folded) return true;
  }
  return activePair.target.script === 'latin' && DEFAULT_BLANK_STOPWORDS.has(folded);
}

export function isTargetLang(lang) {
  return String(lang || '') === targetCode();
}

function ttsProfile(role) {
  return (role === 'base' || role === baseCode()) ? activePair.base : activePair.target;
}

export function pickVoiceFor(voices, role) {
  const list = Array.isArray(voices) ? voices : [];
  if (!list.length) return null;
  const profile = ttsProfile(role);
  const locales = profile.tts_locales && profile.tts_locales.length
    ? profile.tts_locales
    : [profile.code].filter(Boolean);

  const normalize = (tag) => String(tag || '').replace(/_/g, '-').toLowerCase();
  const specific = locales.filter((loc) => loc.includes('-') || loc.includes('_'));

  for (const loc of specific) {
    const want = normalize(loc);
    const hit = list.find((v) => normalize(v.lang) === want);
    if (hit) return hit;
  }

  const code = normalize(profile.code || '');
  if (code) {
    const prefixRe = new RegExp(`^${escapeRegExp(code)}(?:$|-)`, 'i');
    const regionalHit = specific.length
      ? list.find((v) => prefixRe.test(normalize(v.lang))
          && specific.some((loc) => normalize(v.lang).includes(normalize(loc).split('-')[1])))
      : null;
    if (regionalHit) return regionalHit;
    const anyHit = list.find((v) => prefixRe.test(normalize(v.lang)));
    if (anyHit) return anyHit;
  }

  for (const loc of locales) {
    const want = normalize(loc);
    const re = new RegExp(`^${escapeRegExp(want)}(?:$|-)`, 'i');
    const hit = list.find((v) => re.test(normalize(v.lang)));
    if (hit) return hit;
  }
  return null;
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

function isNonSpacedProfile(profile, text = '') {
  if (profile && profile.word_spaced === false) return true;
  if (profile && (profile.script === 'cjk' || profile.script === 'kana')) return true;
  return profile?.script !== 'hangul' && NON_SPACED_CHAR_RE.test(text);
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
    const targetRe = SCRIPT_PATTERNS[target.script];
    const baseRe = SCRIPT_PATTERNS[base.script];
    const hasTarget = Boolean(targetRe && targetRe.test(sample));
    const hasBase = Boolean(baseRe && baseRe.test(sample));
    if (hasTarget && !hasBase) return base.name;
    if (hasBase && !hasTarget) return target.name;
    if (hasTarget && hasBase) {
      const targetCount = (sample.match(new RegExp(targetRe.source, 'g')) || []).length;
      const baseCount = (sample.match(new RegExp(baseRe.source, 'g')) || []).length;
      return targetCount >= baseCount ? base.name : target.name;
    }
    return target.name;
  }

  if (target.accent_chars) {
    const accentRe = new RegExp(`[${escapeRegExp(target.accent_chars)}]`);
    if (accentRe.test(sample)) return base.name;
  }

  const baseSet = new Set((base.stopwords || DEFAULT_BASE_STOPWORDS).map((w) => fold(w)));
  const rawCues = target.code === 'es'
    ? DEFAULT_SPANISH_STOPWORDS
    : (target.stopwords || []);
  const cues = rawCues.filter((w) => w && !baseSet.has(fold(w)));

  if (cues.length) {
    const cuePattern = cues.map((w) => escapeRegExp(w)).join('|');
    const cueRe = new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(?:${cuePattern})(?![\\p{L}\\p{N}\\p{M}])`, 'iu');
    if (cueRe.test(sample)) return base.name;
  }

  return target.name;
}

function activeBlankStopwords() {
  const stop = new Set(activePair.target.script === 'latin' ? DEFAULT_BLANK_STOPWORDS : []);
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

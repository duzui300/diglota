import { escapeRegExp, fold } from './dom.js';
import {
  getLanguagePair,
  onLanguagePairChange,
  targetCode,
  ttsProfile,
} from './language-state.js';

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
  lao: /[\u0e80-\u0eff]/,
  khmer: /[\u1780-\u17ff]/,
  myanmar: /[\u1000-\u109f]/,
  hebrew: /[\u0590-\u05ff]/,
};

export const NON_SPACED_CHAR_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Thai}\p{Script=Lao}\p{Script=Khmer}\p{Script=Myanmar}]/u;
export const KANJI_CHAR_RE = /[\u4e00-\u9fff\u3400-\u4dbf\u3005]/;
const MIXED_SCRIPT_TOKEN_RE = /([\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]+|[\u3040-\u30ff\u4e00-\u9fff\u3400-\u4dbf\u3005\u30fc]+|[\p{Script=Latin}\p{N}\p{M}]+(?:['’-][\p{Script=Latin}\p{N}\p{M}]+)*|\s+|[^\s\p{L}\p{N}\p{M}]+|[\p{L}\p{N}\p{M}]+)/gu;
export const TRIM_PUNCT_RE = /^[^\p{L}\p{N}\p{M}]+|[^\p{L}\p{N}\p{M}]+$/gu;

export const SENTENCE_END = /(?:[.!?…؟؛।॥]["'”’)\]]*|[。！？][」』”’"')】）\]]*)\s*$/;
const DEFAULT_SPACED_SENTENCE_END = '[.!?…؟؛।॥]+["”\'’)\\]]*';
const SENTENCE_BOUNDARY_RE = /(?<cjk>[。！？]+[」』"”'’)\]]*)|(?<latin>[.!?…؟؛।॥]+["”'’)\]]*)(?=\s+|$)/gu;
const INITIAL_ABBREV_RE = /(?:^|[^\p{L}\p{N}_])[A-Z]\.$/u;

let cachedAbbrevMatcher = undefined;
let cachedSentenceBoundaryRe = undefined;
let cachedTargetStopwords = null;
let cachedSelectionMatcher = undefined;
const selectionMatcherByPair = new WeakMap();
const segmenterCache = new Map();

onLanguagePairChange(() => {
  cachedAbbrevMatcher = undefined;
  cachedSentenceBoundaryRe = undefined;
  cachedTargetStopwords = null;
  cachedSelectionMatcher = undefined;
});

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

export function foldForCompare(text, pair = getLanguagePair()) {
  const script = (pair || getLanguagePair()).target?.script;
  if (script === 'cjk' || script === 'kana' || script === 'hangul') {
    return String(text ?? '').trim().toLowerCase().normalize('NFKC');
  }
  return fold(String(text ?? '').trim());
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

export function getTargetStopwordSet(pair = getLanguagePair()) {
  const active = getLanguagePair();
  const p = pair || active;
  if (p !== active) return buildTargetStopwordSet(p);
  if (cachedTargetStopwords === null) cachedTargetStopwords = buildTargetStopwordSet(active);
  return cachedTargetStopwords;
}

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

function getAbbrevMatcher(pair = getLanguagePair()) {
  const active = getLanguagePair();
  const p = pair || active;
  if (p === active) {
    if (cachedAbbrevMatcher === undefined) {
      cachedAbbrevMatcher = buildAbbrevMatcher([
        ...(active?.base?.abbreviations || []),
        ...(active?.target?.abbreviations || []),
      ]);
    }
    return cachedAbbrevMatcher;
  }
  return buildAbbrevMatcher([
    ...(p?.base?.abbreviations || []),
    ...(p?.target?.abbreviations || []),
  ]);
}

function buildSentenceBoundaryRe(pair) {
  const patterns = [];
  const seen = new Set();
  for (const profile of [pair?.base, pair?.target]) {
    const raw = typeof profile?.sentence_end_pattern === 'string' ? profile.sentence_end_pattern.trim() : '';
    if (!raw || seen.has(raw) || raw.includes('。')) continue;
    seen.add(raw);
    patterns.push(raw);
  }
  if (!patterns.length) return SENTENCE_BOUNDARY_RE;
  const spaced = [DEFAULT_SPACED_SENTENCE_END, ...patterns].map((p) => `(?:${p})`).join('|');
  try {
    return new RegExp(`(?<cjk>[。！？]+[」』"”'’)\\]]*)|(?<latin>${spaced})(?=\\s+|$)`, 'gu');
  } catch {
    return SENTENCE_BOUNDARY_RE;
  }
}

function getSentenceBoundaryRe(pair = getLanguagePair()) {
  const active = getLanguagePair();
  const p = pair || active;
  if (p === active) {
    if (cachedSentenceBoundaryRe === undefined) {
      cachedSentenceBoundaryRe = buildSentenceBoundaryRe(active);
    }
    return cachedSentenceBoundaryRe;
  }
  return buildSentenceBoundaryRe(p);
}

export function splitSentencePieces(text, pair = getLanguagePair()) {
  const source = String(text ?? '');
  if (!source) return [];
  if (!source.trim()) return [source];

  const isAbbrev = getAbbrevMatcher(pair);
  const boundaryRe = getSentenceBoundaryRe(pair);
  const sentences = [];
  let start = 0;
  boundaryRe.lastIndex = 0;
  for (const match of source.matchAll(boundaryRe)) {
    const end = match.index + match[0].length;
    if (match.groups?.latin !== undefined && isAbbrev) {
      const candidate = source.slice(start, end).trimEnd();
      if (isAbbrev(candidate)) continue;
    }
    const piece = source.slice(start, end);
    if (piece.length) sentences.push(piece);
    start = end;
    while (start < source.length && /\s/.test(source[start])) start += 1;
  }
  if (start < source.length) {
    const tail = source.slice(start);
    if (tail.length) sentences.push(tail);
  }
  return sentences;
}

export function isNonSpacedProfile(profile, text = '') {
  if (profile && profile.word_spaced === false) return true;
  if (profile && (
    profile.script === 'cjk'
    || profile.script === 'kana'
    || profile.script === 'thai'
    || profile.script === 'lao'
    || profile.script === 'khmer'
    || profile.script === 'myanmar'
  )) return true;
  return profile?.script !== 'hangul' && NON_SPACED_CHAR_RE.test(text);
}

export function isNonSpacedRole(role = 'target', text = '', pair = getLanguagePair()) {
  return isNonSpacedProfile(ttsProfile(role, pair), text);
}

export function hasNonSpacedOrHangul(profile, text = '') {
  return isNonSpacedProfile(profile, text)
    || profile?.script === 'hangul'
    || SCRIPT_PATTERNS.hangul.test(text)
    || NON_SPACED_CHAR_RE.test(text);
}

function mapRawTokens(parts) {
  return parts.map((part) => {
    if (!part) return null;
    if (!part.trim()) return { text: part, isWord: false, word: '' };
    const clean = part.replace(TRIM_PUNCT_RE, '');
    return { text: part, isWord: Boolean(clean), word: clean };
  }).filter(Boolean);
}

export function splitTargetTokens(text, pair = getLanguagePair()) {
  const raw = String(text ?? '');
  if (!raw) return [];
  const p = pair || getLanguagePair();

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
    return mapRawTokens(raw.match(MIXED_SCRIPT_TOKEN_RE) || [raw]);
  }

  if (hasNonSpacedOrHangul(p.target, raw)) {
    return mapRawTokens(raw.match(MIXED_SCRIPT_TOKEN_RE) || [raw]);
  }

  return mapRawTokens(raw.split(/(\s+)/));
}

export function tokensFromOffsets(text, offsets, runOffset = 0, runLength = null) {
  if (!Array.isArray(offsets)) return null;
  const raw = String(text ?? '');
  if (
    runOffset === 0
    && offsets.length > 0
    && typeof offsets[0] === 'object'
    && offsets[0] !== null
    && !Array.isArray(offsets[0])
    && 'text' in offsets[0]
    && 'isWord' in offsets[0]
  ) {
    return offsets;
  }
  const len = Number.isFinite(runLength) ? Math.max(0, Math.trunc(runLength)) : raw.length;
  const valid = [];
  for (const entry of offsets) {
    const rawStart = Array.isArray(entry) ? Number(entry[0]) : Number(entry?.start);
    const rawEnd = Array.isArray(entry) ? Number(entry[1]) : Number(entry?.end);
    if (!Number.isFinite(rawStart) || !Number.isFinite(rawEnd)) continue;
    const relStart = Math.trunc(rawStart) - runOffset;
    const relEnd = Math.trunc(rawEnd) - runOffset;
    if (relEnd <= 0 || relStart >= len) continue;
    const start = Math.max(0, relStart);
    const end = Math.min(len, relEnd);
    if (end > start) valid.push([start, end]);
  }
  valid.sort((a, b) => a[0] - b[0] || a[1] - b[1]);

  const out = [];
  let cursor = 0;
  for (const [start, end] of valid) {
    if (start < cursor) continue;
    if (start > cursor) {
      out.push({ text: raw.slice(cursor, start), isWord: false, word: '' });
    }
    const slice = raw.slice(start, end);
    const clean = slice.replace(TRIM_PUNCT_RE, '');
    out.push({ text: slice, isWord: Boolean(clean), word: clean });
    cursor = end;
  }
  if (cursor < raw.length) {
    out.push({ text: raw.slice(cursor), isWord: false, word: '' });
  }
  return out;
}

export function tokenizeWords(text, role = 'target', pair = getLanguagePair()) {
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
  if (hasNonSpacedOrHangul(profile, raw)) {
    return (raw.match(MIXED_SCRIPT_TOKEN_RE) || [])
      .map((part) => part.replace(TRIM_PUNCT_RE, ''))
      .filter(Boolean);
  }
  return raw.split(/[\s/,(。、！？؟؛،।॥]+/)
    .map((w) => w.replace(TRIM_PUNCT_RE, ''))
    .filter(Boolean);
}

function buildSelectionMatcher(pair) {
  const { target = {}, base = {} } = pair || {};
  const hasDistinctScripts = Boolean(target.script && base.script && target.script !== base.script);
  const hanOverlap = hasDistinctScripts
    && ((target.script === 'cjk' && base.script === 'kana')
      || (target.script === 'kana' && base.script === 'cjk'));

  if (hanOverlap) {
    return {
      mode: 'hanOverlap',
      targetName: target.name,
      baseName: base.name,
      targetScript: target.script,
    };
  }

  if (hasDistinctScripts) {
    const targetRe = SCRIPT_PATTERNS[target.script] || null;
    const baseRe = SCRIPT_PATTERNS[base.script] || null;
    return {
      mode: 'script',
      targetName: target.name,
      baseName: base.name,
      targetRe,
      baseRe,
      targetCountRe: targetRe ? new RegExp(targetRe.source, 'g') : null,
      baseCountRe: baseRe ? new RegExp(baseRe.source, 'g') : null,
    };
  }

  const targetAccentSet = new Set([...String(target.accent_chars || '')]);
  const baseAccentSet = new Set([...String(base.accent_chars || '')]);
  const targetOnlyAccents = [...targetAccentSet].filter((ch) => !baseAccentSet.has(ch)).join('');
  const baseOnlyAccents = [...baseAccentSet].filter((ch) => !targetAccentSet.has(ch)).join('');
  const targetAccentRe = targetOnlyAccents ? new RegExp(`[${escapeRegExp(targetOnlyAccents)}]`) : null;
  const baseAccentRe = baseOnlyAccents ? new RegExp(`[${escapeRegExp(baseOnlyAccents)}]`) : null;

  const baseSet = new Set((base.stopwords || []).map((w) => fold(w)));
  const cues = (Array.isArray(target.stopwords) ? target.stopwords : []).filter((w) => w && !baseSet.has(fold(w)));
  const cueRe = cues.length
    ? new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(?:${cues.map((w) => escapeRegExp(w)).join('|')})(?![\\p{L}\\p{N}\\p{M}])`, 'iu')
    : null;

  return {
    mode: 'sameScript',
    targetName: target.name,
    baseName: base.name,
    targetAccentRe,
    baseAccentRe,
    cueRe,
  };
}

function getSelectionMatcher(pair = getLanguagePair()) {
  const active = getLanguagePair();
  const p = pair || active;
  if (p === active) {
    if (cachedSelectionMatcher === undefined) {
      cachedSelectionMatcher = buildSelectionMatcher(active);
    }
    return cachedSelectionMatcher;
  }
  if (p && typeof p === 'object') {
    let matcher = selectionMatcherByPair.get(p);
    if (!matcher) {
      matcher = buildSelectionMatcher(p);
      selectionMatcherByPair.set(p, matcher);
    }
    return matcher;
  }
  return buildSelectionMatcher(p);
}

function matchSelectionByScript(sample, matcher) {
  if (matcher.mode === 'hanOverlap') {
    const hasKana = SCRIPT_PATTERNS.kana_only.test(sample);
    if (hasKana) return matcher.targetScript === 'kana' ? matcher.baseName : matcher.targetName;
    return matcher.targetScript === 'cjk' ? matcher.baseName : matcher.targetName;
  }
  const hasTarget = Boolean(matcher.targetRe && matcher.targetRe.test(sample));
  const hasBase = Boolean(matcher.baseRe && matcher.baseRe.test(sample));
  if (hasTarget && !hasBase) return matcher.baseName;
  if (hasBase && !hasTarget) return matcher.targetName;
  if (hasTarget && hasBase) {
    const targetCount = (sample.match(matcher.targetCountRe) || []).length;
    const baseCount = (sample.match(matcher.baseCountRe) || []).length;
    return targetCount >= baseCount ? matcher.baseName : matcher.targetName;
  }
  return matcher.targetName;
}

function matchSelectionByAccent(sample, matcher) {
  const hasTargetOnlyAccent = Boolean(matcher.targetAccentRe && matcher.targetAccentRe.test(sample));
  const hasBaseOnlyAccent = Boolean(matcher.baseAccentRe && matcher.baseAccentRe.test(sample));
  if (hasTargetOnlyAccent && !hasBaseOnlyAccent) return matcher.baseName;
  if (hasBaseOnlyAccent && !hasTargetOnlyAccent) return matcher.targetName;
  return null;
}

function matchSelectionByStopword(sample, matcher) {
  return matcher.cueRe && matcher.cueRe.test(sample) ? matcher.baseName : null;
}

export function selectionTarget(text, pair = getLanguagePair()) {
  const sample = String(text || '');
  const matcher = getSelectionMatcher(pair);
  if (matcher.mode === 'hanOverlap' || matcher.mode === 'script') {
    return matchSelectionByScript(sample, matcher);
  }
  return matchSelectionByAccent(sample, matcher)
    || matchSelectionByStopword(sample, matcher)
    || matcher.targetName;
}

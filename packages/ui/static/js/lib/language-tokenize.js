import { escapeHtml, escapeRegExp, fold } from './dom.js';
import {
  getLanguagePair,
  onLanguagePairChange,
  targetCode,
  targetTextAttrs,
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
  hebrew: /[\u0590-\u05ff]/,
};

const NON_SPACED_CHAR_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/u;
const HANGUL_CHAR_RE = /[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]/;
const MIXED_SCRIPT_TOKEN_RE = /([\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]+|[\u3040-\u30ff\u4e00-\u9fff\u3400-\u4dbf\u3005\u30fc]+|[\p{Script=Latin}\p{N}\p{M}]+(?:['’-][\p{Script=Latin}\p{N}\p{M}]+)*|\s+|[^\s\p{L}\p{N}\p{M}]+|[\p{L}\p{N}\p{M}]+)/gu;
export const TRIM_PUNCT_RE = /^[^\p{L}\p{N}\p{M}]+|[^\p{L}\p{N}\p{M}]+$/gu;

export const SENTENCE_END = /(?:[.!?…؟؛।॥]["'”’)\]]*|[。！？][」』”’"')】）\]]*)\s*$/;
const DEFAULT_SPACED_SENTENCE_END = '[.!?…؟؛।॥]+["”\'’)\\]]*';
const SENTENCE_BOUNDARY_RE = /(?<cjk>[。！？]+[」』"”'’)\]]*)|(?<latin>[.!?…؟؛।॥]+["”'’)\]]*)(?=\s+|$)/gu;
const INITIAL_ABBREV_RE = /(?:^|[^\p{L}\p{N}_])[A-Z]\.$/u;

let cachedAbbrevMatcher = undefined;
let cachedSentenceBoundaryRe = undefined;
let cachedTargetStopwords = null;
const segmenterCache = new Map();

onLanguagePairChange(() => {
  cachedAbbrevMatcher = undefined;
  cachedSentenceBoundaryRe = undefined;
  cachedTargetStopwords = null;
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
  if (profile && (profile.script === 'cjk' || profile.script === 'kana')) return true;
  return profile?.script !== 'hangul' && NON_SPACED_CHAR_RE.test(text);
}

export function isNonSpacedRole(role = 'target', text = '', pair = getLanguagePair()) {
  return isNonSpacedProfile(ttsProfile(role, pair), text);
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

  if (p.target.script === 'hangul' || HANGUL_CHAR_RE.test(raw) || NON_SPACED_CHAR_RE.test(raw)) {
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
  if (profile?.script === 'hangul' || HANGUL_CHAR_RE.test(raw) || NON_SPACED_CHAR_RE.test(raw)) {
    return (raw.match(MIXED_SCRIPT_TOKEN_RE) || [])
      .map((part) => part.replace(TRIM_PUNCT_RE, ''))
      .filter(Boolean);
  }
  return raw.split(/[\s/,(。、！？؟؛،।॥]+/)
    .map((w) => w.replace(TRIM_PUNCT_RE, ''))
    .filter(Boolean);
}

export function selectionTarget(text, pair = getLanguagePair()) {
  const sample = String(text || '');
  const p = pair || getLanguagePair();
  const { target, base } = p;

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

  const hasTargetOnlyAccent = Boolean(targetOnlyAccents && new RegExp(`[${escapeRegExp(targetOnlyAccents)}]`).test(sample));
  const hasBaseOnlyAccent = Boolean(baseOnlyAccents && new RegExp(`[${escapeRegExp(baseOnlyAccents)}]`).test(sample));
  if (hasTargetOnlyAccent && !hasBaseOnlyAccent) return base.name;
  if (hasBaseOnlyAccent && !hasTargetOnlyAccent) return target.name;

  const baseSet = new Set((base.stopwords || []).map((w) => fold(w)));
  const cues = (Array.isArray(target.stopwords) ? target.stopwords : []).filter((w) => w && !baseSet.has(fold(w)));
  if (cues.length) {
    const cuePattern = cues.map((w) => escapeRegExp(w)).join('|');
    const cueRe = new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(?:${cuePattern})(?![\\p{L}\\p{N}\\p{M}])`, 'iu');
    if (cueRe.test(sample)) return base.name;
  }
  return target.name;
}

export function blankOut(sentence, term) {
  const active = getLanguagePair();
  const text = String(sentence ?? '');
  const targetTerm = String(term ?? '').trim();
  if (!text || !targetTerm) return null;

  if (isNonSpacedProfile(active.target, targetTerm) || HANGUL_CHAR_RE.test(targetTerm) || NON_SPACED_CHAR_RE.test(targetTerm)) {
    const cleanTerm = targetTerm.replace(TRIM_PUNCT_RE, '');
    if (cleanTerm && text.includes(cleanTerm)) {
      return {
        sentence: text.replace(cleanTerm, '_____'),
        kind: cleanTerm.includes(' ') ? 'phrase' : 'word',
        surface: cleanTerm,
      };
    }
    const tokens = tokenizeWords(targetTerm, 'target');
    if (tokens.length >= 2) {
      const pattern = new RegExp(`(${escapeRegExp(tokens[0])}[^。！？.!?]{0,24}?${escapeRegExp(tokens[tokens.length - 1])})`, 'u');
      const match = pattern.exec(text);
      if (match) return { sentence: text.replace(pattern, '_____'), kind: 'phrase', surface: match[1] };
    }
    for (const candidate of tokens) {
      if (text.includes(candidate)) {
        return { sentence: text.replace(candidate, '_____'), kind: 'word', surface: candidate };
      }
    }
    return null;
  }

  const clean = (word) => word.replace(/[.,;:!?¡¿؟؛،।॥"“”]/g, '');
  const trimmedTerm = clean(targetTerm).trim();
  const exactTermPattern = trimmedTerm
    ? new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(${trimmedTerm.split(/\s+/).map(escapeRegExp).join('\\s+')})(?![\\p{L}\\p{N}\\p{M}])`, 'iu')
    : null;
  const exactTermMatch = exactTermPattern ? exactTermPattern.exec(text) : null;
  if (exactTermMatch) {
    return {
      sentence: text.replace(exactTermPattern, '_____'),
      kind: trimmedTerm.includes(' ') ? 'phrase' : 'word',
      surface: exactTermMatch[1],
    };
  }

  const words = targetTerm.split(/[\s/,(]+/).map(clean).filter(Boolean);
  const stopwords = getTargetStopwordSet(active);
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
    const pattern = new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(${firstPart}[^.!?。！？]{0,42}?${lastPart})`, 'iu');
    const phraseMatch = pattern.exec(text);
    if (phraseMatch) return { sentence: text.replace(pattern, '_____'), kind: 'phrase', surface: phraseMatch[1] };
  }

  const candidates = content.length ? content : [...words].sort((a, b) => b.length - a.length);
  for (const candidate of candidates) {
    const exactRe = new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(${escapeRegExp(candidate)})(?![\\p{L}\\p{N}\\p{M}])`, 'iu');
    const exactMatch = exactRe.exec(text);
    if (exactMatch) return { sentence: text.replace(exactRe, '_____'), kind: 'word', surface: exactMatch[1] };
    if (candidate.length < 4) continue;
    const head = candidate.slice(0, Math.max(4, candidate.length - 2));
    const stemRe = new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(${escapeRegExp(head)}[^\\s.,;:!?。！？]*)`, 'iu');
    const stemMatch = stemRe.exec(text);
    if (stemMatch) return { sentence: text.replace(stemRe, '_____'), kind: 'word', surface: stemMatch[1] };
  }
  return null;
}

export function dictionaryForm(card) {
  const lemma = String((card && card.lemma) || '').trim();
  const term = String((card && card.term) || '').trim();
  if (!lemma || !term || foldForCompare(lemma) === foldForCompare(term)) return '';
  const label = String((card && card.pos) || '').toLowerCase() === 'verb' ? 'infinitive' : 'dictionary form';
  return `<div class="form-of">${escapeHtml(label)} <b ${targetTextAttrs()}>${escapeHtml(lemma)}</b></div>`;
}

export function highlightIn(sentence, term) {
  const active = getLanguagePair();
  const raw = String(sentence ?? '');
  const head = String(term ?? '').trim().split(/\s+/)[0] || '';
  const stem = head.replace(TRIM_PUNCT_RE, '');
  if (!stem) return escapeHtml(raw);

  const escapedStem = escapeRegExp(stem);
  const pattern = isNonSpacedProfile(active.target, stem) || HANGUL_CHAR_RE.test(stem) || NON_SPACED_CHAR_RE.test(stem)
    ? new RegExp(`(${escapedStem})`, 'iu')
    : new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(${escapedStem}[\\p{L}\\p{M}]*)`, 'iu');

  const match = pattern.exec(raw);
  if (!match) return escapeHtml(raw);
  const start = match.index;
  const end = start + match[0].length;
  return `${escapeHtml(raw.slice(0, start))}<b>${escapeHtml(match[0])}</b>${escapeHtml(raw.slice(end))}`;
}

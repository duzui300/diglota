/**
 * Pure speech text helpers: role resolution and clause-bounded chunking for
 * long Web Speech synthesis runs.
 */

import {
  baseName,
  getLanguagePair,
  isNonSpacedRole,
  isWordSpaced,
  selectionTarget,
} from './language.js';
import { activeInlineStripAid, stripInlineAid } from './inline-aid.js';

const SENTENCE_PUNCT_RE = /[.!?。！？؟]/;
const CLAUSE_PUNCT_RE = /[,;:，；：、—–،؛]/;
const COMBINING_ACUTE_RE = /\u0301/g;
const MIN_PUNCT_RATIO = 0.35;
const MIN_SPACE_RATIO = 0.3;

let speechPairGetter = () => getLanguagePair();

export function registerSpeechTextPairGetter(fn) {
  speechPairGetter = typeof fn === 'function' ? fn : () => getLanguagePair();
}

function currentPair(pair = null) {
  return pair || speechPairGetter();
}

export function resolveSpeakRole(text, role = 'target', pair = null) {
  if (role === 'base' || role === 'target') return role;
  if (role === 'es') return 'target';
  if (role === 'auto') {
    const effectivePair = currentPair(pair);
    const translateInto = selectionTarget(text, effectivePair);
    const bName = baseName(effectivePair).toLowerCase();
    return String(translateInto || '').toLowerCase() === bName ? 'target' : 'base';
  }
  return 'target';
}

/**
 * Strip active inline reading-aid marks (and stray combining acute U+0301)
 * before speech synthesis so TTS engines receive clean text.
 */
export function sanitizeSpeechText(text, { role = 'target', pair = null } = {}) {
  const raw = String(text ?? '');
  if (!raw) return raw;
  const effectivePair = currentPair(pair);
  const resolvedRole = resolveSpeakRole(raw, role, effectivePair);
  let cleaned = raw;
  if (resolvedRole === 'target') {
    const aid = activeInlineStripAid(effectivePair);
    if (aid) {
      cleaned = stripInlineAid(cleaned, aid);
    }
  }
  return cleaned.replace(COMBINING_ACUTE_RE, '');
}

function resolveChunkLimit(raw, role, maxChars, effectivePair) {
  const nonSpaced = !isWordSpaced(role, effectivePair) || isNonSpacedRole(role, raw, effectivePair);
  const limit = Number.isFinite(maxChars) && maxChars > 20
    ? Math.floor(maxChars)
    : (nonSpaced ? 90 : 140);
  return { nonSpaced, limit };
}

function findLastMatchBoundary(slice, minIndex, re) {
  for (let i = slice.length - 1; i >= minIndex; i -= 1) {
    if (re.test(slice[i])) return i + 1;
  }
  return -1;
}

function findChunkCut(slice, limit, nonSpaced) {
  const minPunctIndex = Math.floor(limit * MIN_PUNCT_RATIO);
  const sentenceCut = findLastMatchBoundary(slice, minPunctIndex, SENTENCE_PUNCT_RE);
  if (sentenceCut > 0) return sentenceCut;

  const clauseCut = findLastMatchBoundary(slice, minPunctIndex, CLAUSE_PUNCT_RE);
  if (clauseCut > 0) return clauseCut;

  if (!nonSpaced) {
    const ws = slice.lastIndexOf(' ');
    if (ws >= Math.floor(limit * MIN_SPACE_RATIO)) return ws;
  }
  return limit;
}

function skipLeadingWhitespace(raw, cursor) {
  let next = cursor;
  while (next < raw.length && /\s/.test(raw[next])) {
    next += 1;
  }
  return next;
}

/**
 * Split long runs into clause-bounded chunks to avoid Chromium's ~15-second
 * silent synthesis cutoff.
 */
export function chunkTextForSpeech(text, { role = 'target', maxChars, pair } = {}) {
  const effectivePair = currentPair(pair);
  const raw = sanitizeSpeechText(text, { role, pair: effectivePair }).trim();
  if (!raw) return [];
  const { nonSpaced, limit } = resolveChunkLimit(raw, role, maxChars, effectivePair);
  if (raw.length <= limit) return [{ text: raw, offset: 0 }];

  const chunks = [];
  let cursor = 0;

  while (cursor < raw.length) {
    cursor = skipLeadingWhitespace(raw, cursor);
    if (cursor >= raw.length) break;
    if (raw.length - cursor <= limit) {
      const piece = raw.slice(cursor).trim();
      if (piece) chunks.push({ text: piece, offset: cursor });
      break;
    }

    const cut = findChunkCut(raw.slice(cursor, cursor + limit), limit, nonSpaced);
    const piece = raw.slice(cursor, cursor + cut).trim();
    if (piece) chunks.push({ text: piece, offset: cursor });
    cursor += cut;
  }

  return chunks;
}

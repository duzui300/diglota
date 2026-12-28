import { escapeHtml, escapeRegExp } from './dom.js';
import { baseDirection, getLanguagePair, targetDirection, targetTextAttrs } from './language-state.js';
import {
  TRIM_PUNCT_RE,
  foldForCompare,
  getTargetStopwordSet,
  hasNonSpacedOrHangul,
  tokenizeWords,
} from './language-tokenize.js';

const SPACED_CLEAN_PUNCT_RE = /[.,;:!?¡¿؟؛،।॥"“”]/g;

function cleanSpacedWord(word) {
  return word.replace(SPACED_CLEAN_PUNCT_RE, '');
}

function blankOutNonSpaced(text, targetTerm) {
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

function blankOutSpacedPhrase(text, content) {
  const first = content[0];
  const last = content[content.length - 1];
  const firstPart = first.length >= 4
    ? `${escapeRegExp(first.slice(0, Math.max(4, first.length - 2)))}[^\\s.,;:!?。！？؟؛،।॥]*`
    : escapeRegExp(first);
  const lastPart = last.length >= 4
    ? `${escapeRegExp(last.slice(0, Math.max(4, last.length - 2)))}[^\\s.,;:!?。！？؟؛،।॥]*`
    : `${escapeRegExp(last)}(?![\\p{L}\\p{N}\\p{M}])`;
  const pattern = new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(${firstPart}[^.!?。！？؟؛।॥]{0,42}?${lastPart})`, 'iu');
  const phraseMatch = pattern.exec(text);
  if (phraseMatch) return { sentence: text.replace(pattern, '_____'), kind: 'phrase', surface: phraseMatch[1] };
  return null;
}

function blankOutSpacedCandidate(text, candidates) {
  for (const candidate of candidates) {
    const exactRe = new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(${escapeRegExp(candidate)})(?![\\p{L}\\p{N}\\p{M}])`, 'iu');
    const exactMatch = exactRe.exec(text);
    if (exactMatch) return { sentence: text.replace(exactRe, '_____'), kind: 'word', surface: exactMatch[1] };
    if (candidate.length < 4) continue;
    const head = candidate.slice(0, Math.max(4, candidate.length - 2));
    const stemRe = new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(${escapeRegExp(head)}[^\\s.,;:!?。！？؟؛،।॥]*)`, 'iu');
    const stemMatch = stemRe.exec(text);
    if (stemMatch) return { sentence: text.replace(stemRe, '_____'), kind: 'word', surface: stemMatch[1] };
  }
  return null;
}

function blankOutSpaced(text, targetTerm, active) {
  const trimmedTerm = cleanSpacedWord(targetTerm).trim();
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

  const words = targetTerm.split(/[\s/,(]+/).map(cleanSpacedWord).filter(Boolean);
  const stopwords = getTargetStopwordSet(active);
  const content = words.filter((w) => w.length >= 2 && !stopwords.has(foldForCompare(w, active)));

  if (content.length >= 2) {
    const phraseResult = blankOutSpacedPhrase(text, content);
    if (phraseResult) return phraseResult;
  }

  const candidates = content.length ? content : [...words].sort((a, b) => b.length - a.length);
  return blankOutSpacedCandidate(text, candidates);
}

export function blankOut(sentence, term) {
  const active = getLanguagePair();
  const text = String(sentence ?? '');
  const targetTerm = String(term ?? '').trim();
  if (!text || !targetTerm) return null;

  if (hasNonSpacedOrHangul(active.target, targetTerm)) {
    return blankOutNonSpaced(text, targetTerm);
  }

  return blankOutSpaced(text, targetTerm, active);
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
  const pattern = hasNonSpacedOrHangul(active.target, stem)
    ? new RegExp(`(${escapedStem})`, 'iu')
    : new RegExp(`(?<![\\p{L}\\p{N}\\p{M}])(${escapedStem}[\\p{L}\\p{M}]*)`, 'iu');

  const match = pattern.exec(raw);
  if (!match) return escapeHtml(raw);
  const start = match.index;
  const end = start + match[0].length;
  const needsBdi = targetDirection(active) === 'rtl'
    || baseDirection(active) === 'rtl'
    || /[\u0590-\u08ff\uFB1D-\uFDFF\uFE70-\uFEFF]/.test(raw);
  const highlighted = needsBdi ? `<bdi><b>${escapeHtml(match[0])}</b></bdi>` : `<b>${escapeHtml(match[0])}</b>`;
  return `${escapeHtml(raw.slice(0, start))}${highlighted}${escapeHtml(raw.slice(end))}`;
}

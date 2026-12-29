import { foldOrthography, normalizeApostrophes } from '../../lib/language-orthography.js';
import { getLanguagePair } from '../../lib/language-state.js';
import { foldForCompare } from '../../lib/language-tokenize.js';

const EDGE_PUNCT_RE = /^[\p{P}\p{S}\s]+|[\p{P}\p{S}\s]+$/gu;
const LATIN_SCRIPT_RE = /\p{Script=Latin}/u;
const ARABIC_COMBINING_MARKS_RE = /(?<=\p{Script=Arabic})\p{M}+/gu;
const PINYIN_TONE_DIGIT_RE = /(?<=\p{Script=Latin})[1-5](?![0-9])/gu;

function foldOptionalExactMarks(text, pair) {
  let out = String(text ?? '');
  if (!out) return '';
  const code = String(pair?.target?.code || '').toLowerCase();
  const script = String(pair?.target?.script || '').toLowerCase();
  if (script === 'arabic' || code === 'ar' || /\p{Script=Arabic}/u.test(out)) {
    out = out.replace(ARABIC_COMBINING_MARKS_RE, '');
  }
  if (code === 'ru') {
    out = out.replace(/ё/g, 'е');
  }
  return out;
}

export function normalizeProduceAnswer(value) {
  return normalizeApostrophes(String(value ?? '').normalize('NFKC'))
    .replace(EDGE_PUNCT_RE, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
}

export function katakanaToHiragana(text) {
  return String(text ?? '').replace(/[\u30A1-\u30F6]/g, (ch) => String.fromCharCode(ch.charCodeAt(0) - 0x60));
}

export function foldLatinProduceReading(text, { stripSpaces = false, stripToneDigits = false } = {}) {
  let out = String(text ?? '')
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .normalize('NFC');
  if (stripToneDigits) {
    out = out.replace(PINYIN_TONE_DIGIT_RE, '');
  }
  if (stripSpaces) {
    out = out.replace(/\s+/g, '');
  }
  return out;
}

export function foldProduceForCompare(text, pair = null, { isReading = false } = {}) {
  const script = pair?.target?.script || 'latin';
  const isNonSpaced = script === 'cjk' || script === 'kana';
  if (isReading && LATIN_SCRIPT_RE.test(text)) {
    return foldLatinProduceReading(text, {
      stripSpaces: isNonSpaced,
      stripToneDigits: script === 'cjk',
    });
  }
  if (script === 'kana') {
    return katakanaToHiragana(text).replace(/\s+/g, '');
  }
  if (script === 'cjk') {
    return String(text ?? '').replace(/\s+/g, '');
  }
  if (script === 'hangul') {
    return foldForCompare(text, pair);
  }
  return foldOrthography(String(text ?? '').trim(), pair);
}

export function evaluateProduceAnswer(answer, card, pair = null, options = null) {
  const activePair = pair || getLanguagePair();
  const expectedSurface = typeof options === 'string'
    ? options
    : (options?.expectedSurface ?? options?.surface ?? card?.expectedSurface ?? card?.surface ?? null);
  const normAnswer = normalizeProduceAnswer(answer);
  if (!normAnswer) return { kind: 'empty' };
  const normTerm = normalizeProduceAnswer(card?.term);
  const normLemma = normalizeProduceAnswer(card?.lemma);
  const normSurface = normalizeProduceAnswer(expectedSurface);
  const normReading = normalizeProduceAnswer(card?.reading);

  const exactAnswer = foldOptionalExactMarks(normAnswer, activePair);
  const exactTerm = foldOptionalExactMarks(normTerm, activePair);
  const exactLemma = foldOptionalExactMarks(normLemma, activePair);
  const exactSurface = foldOptionalExactMarks(normSurface, activePair);

  if (
    exactAnswer === exactTerm
    || (Boolean(exactLemma) && exactAnswer === exactLemma)
    || (Boolean(exactSurface) && exactAnswer === exactSurface)
  ) {
    return { kind: 'exact' };
  }
  if (Boolean(normReading)) {
    if (normAnswer === normReading) return { kind: 'reading' };
    const foldedReadingAnswer = foldProduceForCompare(normAnswer, activePair, { isReading: true });
    const foldedReadingTarget = foldProduceForCompare(normReading, activePair, { isReading: true });
    if (foldedReadingAnswer && foldedReadingAnswer === foldedReadingTarget) {
      return { kind: 'reading' };
    }
  }
  const foldedAnswer = foldProduceForCompare(normAnswer, activePair);
  const foldedMatch = foldedAnswer === foldProduceForCompare(normTerm, activePair)
    || (Boolean(normLemma) && foldedAnswer === foldProduceForCompare(normLemma, activePair))
    || (Boolean(normSurface) && foldedAnswer === foldProduceForCompare(normSurface, activePair));
  if (foldedMatch) {
    return { kind: 'close' };
  }
  return { kind: 'diff' };
}

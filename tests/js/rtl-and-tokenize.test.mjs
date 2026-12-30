import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  SENTENCE_END,
  TRIM_PUNCT_RE,
  getTargetStopwordSet,
  splitSentencePieces,
  splitTargetTokens,
  tokenizeWords,
} from '../../packages/ui/static/js/lib/language-tokenize.js';
import { getLanguagePair, setLanguagePair } from '../../packages/ui/static/js/lib/language-state.js';
import { blankOut } from '../../packages/ui/static/js/lib/study-text.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..', '..');

const AR_PAIR = {
  id: 'en-ar',
  base: {
    code: 'en',
    name: 'English',
    script: 'latin',
    direction: 'ltr',
    word_spaced: true,
    abbreviations: ['Mr', 'Dr'],
    sentence_end_pattern: '[.!?…]+["”\'’)\\]]*',
  },
  target: {
    code: 'ar',
    name: 'Arabic',
    script: 'arabic',
    direction: 'rtl',
    word_spaced: true,
    abbreviations: ['د'],
    sentence_end_pattern: '[.!?…؟؛]+["”\'’)\\]]*',
  },
};

const HI_PAIR = {
  id: 'en-hi',
  base: AR_PAIR.base,
  target: {
    code: 'hi',
    name: 'Hindi',
    script: 'devanagari',
    direction: 'ltr',
    word_spaced: true,
    sentence_end_pattern: '[।॥.!?…]+["”\'’)\\]]*',
  },
};

test('combining marks stay attached in vocalized Arabic and Devanagari tokenization', () => {
  const arabicWord = 'مَرْحَباً';
  const arTokens = splitTargetTokens(`«${arabicWord}!»`, AR_PAIR);
  const arWords = arTokens.filter((t) => t.isWord);
  assert.equal(arWords.length, 1);
  assert.equal(arWords[0].word, arabicWord);
  assert.equal(`«${arabicWord}!»`.replace(TRIM_PUNCT_RE, ''), arabicWord);

  const devanagariWord = 'नमस्ते';
  const hiTokens = splitTargetTokens(`(${devanagariWord})।`, HI_PAIR);
  const hiWords = hiTokens.filter((t) => t.isWord);
  assert.equal(hiWords.length, 1);
  assert.equal(hiWords[0].word, devanagariWord);
  assert.equal(`(${devanagariWord})।`.replace(TRIM_PUNCT_RE, ''), devanagariWord);

  // Mixed script containing Hangul/CJK forces MIXED_SCRIPT_TOKEN_RE path
  const mixedTokens = splitTargetTokens(`한글 ${arabicWord} ${devanagariWord}`, AR_PAIR);
  const mixedWords = mixedTokens.filter((t) => t.isWord).map((t) => t.word);
  assert.deepEqual(mixedWords, ['한글', arabicWord, devanagariWord]);

  assert.deepEqual(tokenizeWords('مَرْحَباً؟ كَيْفَ حَالُكَ؛', 'target', AR_PAIR), [
    'مَرْحَباً',
    'كَيْفَ',
    'حَالُكَ',
  ]);
});

test('sentence splitting supports Arabic (؟ ؛), Indic (। ॥), and custom profile patterns', () => {
  assert.equal(SENTENCE_END.test('كيف حالك؟'), true);
  assert.equal(SENTENCE_END.test('مرحباً؛ '), true);
  assert.equal(SENTENCE_END.test('नमस्ते।'), true);

  assert.deepEqual(
    splitSentencePieces('مَرْحَباً بِكَ؟ كَيْفَ حَالُكَ؛ أَنَا بِخَيْرٍ.', AR_PAIR),
    ['مَرْحَباً بِكَ؟', 'كَيْفَ حَالُكَ؛', 'أَنَا بِخَيْرٍ.'],
  );

  assert.deepEqual(
    splitSentencePieces('नमस्ते। कैसे हैं आप॥ धन्यवाद.', HI_PAIR),
    ['नमस्ते।', 'कैसे हैं आप॥', 'धन्यवाद.'],
  );

  const customPair = {
    id: 'en-xx',
    base: AR_PAIR.base,
    target: {
      code: 'xx',
      name: 'Custom',
      script: 'latin',
      direction: 'ltr',
      word_spaced: true,
      sentence_end_pattern: '[.!?…‽]+["”\'’)\\]]*',
    },
  };
  assert.deepEqual(
    splitSentencePieces('Really‽ Yes indeed.', customPair),
    ['Really‽', 'Yes indeed.'],
  );
});

test('UI stylesheets use CSS logical properties and RTL bidirectional isolation', () => {
  const styleCss = fs.readFileSync(path.join(ROOT, 'packages/ui/static/style.css'), 'utf8');
  const compCss = fs.readFileSync(path.join(ROOT, 'packages/ui/static/components.css'), 'utf8');

  for (const [name, css] of [['style.css', styleCss], ['components.css', compCss]]) {
    assert.match(css, /\[dir="rtl"\]/, `${name} should define [dir="rtl"] rules`);
    assert.match(css, /unicode-bidi:\s*isolate/, `${name} should define bidirectional isolation`);
    assert.match(css, /border-inline-start/, `${name} should use logical border-inline-start`);
    assert.match(css, /padding-inline-start/, `${name} should use logical padding-inline-start`);
    assert.match(css, /text-align:\s*start/, `${name} should use logical text-align: start`);
    assert.doesNotMatch(
      css,
      /\b(?:border|padding|margin)-(?:left|right)\s*:/,
      `${name} should not contain physical left/right border/padding/margin rules`,
    );
    assert.doesNotMatch(
      css,
      /\btext-align:\s*(?:left|right)\b/,
      `${name} should not contain physical text-align: left/right`,
    );
  }
});

test('blankOut respects Arabic punctuation boundaries without swallowing ؟ or ،', () => {
  const prev = getLanguagePair();
  try {
    setLanguagePair(AR_PAIR);
    const stemMatch = blankOut('هل قرأت الكتاب؟ نعم، قرأته.', 'الكتابة');
    assert.ok(stemMatch, 'expected stem match before Arabic question mark');
    assert.equal(stemMatch.surface, 'الكتاب');
    assert.equal(stemMatch.sentence, 'هل قرأت _____؟ نعم، قرأته.');

    const phraseMatch = blankOut('قرأت الكتاب القديم، ثم نمت.', 'الكتاب القديمة');
    assert.ok(phraseMatch, 'expected phrase match before Arabic comma');
    assert.equal(phraseMatch.surface, 'الكتاب القديم');
    assert.equal(phraseMatch.sentence, 'قرأت _____، ثم نمت.');
  } finally {
    setLanguagePair(prev);
  }
});

test('WeakMap tokenizer caches reuse Stopword Sets across active, cloned, stale, and synthetic pairs while staying isolated', () => {
  const prev = getLanguagePair();
  try {
    const esPair = {
      id: 'en-es',
      base: { code: 'en', name: 'English', script: 'latin', stopwords: ['the', 'and'], abbreviations: ['Mr'] },
      target: { code: 'es', name: 'Spanish', script: 'latin', stopwords: ['el', 'la', 'más'], abbreviations: ['Sr'] },
    };
    const frPair = {
      id: 'en-fr',
      base: { code: 'en', name: 'English', script: 'latin', stopwords: ['the'], abbreviations: ['Mr'] },
      target: { code: 'fr', name: 'French', script: 'latin', stopwords: ['le', 'la', 'les'], abbreviations: ['M'] },
    };

    const activeEs = setLanguagePair(esPair);
    const activeSet1 = getTargetStopwordSet();
    const activeSet2 = getTargetStopwordSet(activeEs);
    assert.equal(activeSet1, activeSet2, 'active pair should reuse cached Set instance');
    assert.equal(activeSet1.has('mas'), true);

    // Cloned non-active pair object reuses its own cached Set across repeated calls
    const clonedFr = structuredClone(frPair);
    const frSet1 = getTargetStopwordSet(clonedFr);
    const frSet2 = getTargetStopwordSet(clonedFr);
    assert.equal(frSet1, frSet2, 'cloned non-active pair should reuse cached Set instance');
    assert.notEqual(frSet1, activeSet1, 'distinct pair objects must remain isolated');
    assert.equal(frSet1.has('les'), true);
    assert.equal(frSet1.has('mas'), false);

    // Stale active pair reference still hits WeakMap after setLanguagePair allocates a new activePair
    setLanguagePair(frPair);
    const staleEsSet = getTargetStopwordSet(activeEs);
    assert.equal(staleEsSet, activeSet1, 'stale pair reference should continue hitting WeakMap cache');

    // Synthetic reverse pair object caches its own Set
    const syntheticReverse = { id: 'fr-en', base: frPair.target, target: frPair.base };
    const revSet1 = getTargetStopwordSet(syntheticReverse);
    const revSet2 = getTargetStopwordSet(syntheticReverse);
    assert.equal(revSet1, revSet2, 'synthetic pair should reuse cached Set instance');
    assert.equal(revSet1.has('the'), true);

    // Pair with no abbreviations caches null abbrev matcher and splits cleanly across repeated calls
    const noAbbrevPair = {
      id: 'en-noabbr',
      base: { code: 'en', name: 'English', script: 'latin', abbreviations: [] },
      target: { code: 'xx', name: 'NoAbbr', script: 'latin', abbreviations: [] },
    };
    assert.deepEqual(splitSentencePieces('One sentence. Two sentence.', noAbbrevPair), ['One sentence.', 'Two sentence.']);
    assert.deepEqual(splitSentencePieces('Dr. Smith arrived. Next.', noAbbrevPair), ['Dr.', 'Smith arrived.', 'Next.']);
  } finally {
    setLanguagePair(prev);
  }
});

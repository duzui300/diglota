import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';

import {
  blankOut,
  hydrateLanguage,
  tokenizeWords,
  tokensFromOffsets,
} from '../../packages/ui/static/js/lib/language.js';
import {
  renderParagraph,
  renderSentence,
  sliceRunTokens,
  splitIntoRuns,
  targetWordsHtml,
} from '../../packages/ui/static/js/views/reader/prose-renderer.js';
import {
  isSpanMature,
  normalizeKnownStages,
  refreshAdaptiveGlosses,
} from '../../packages/ui/static/js/views/reader/vocab-actions.js';

const EN_PROFILE = {
  code: 'en',
  name: 'English',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  min_word_length: 3,
  min_stem_length: 3,
  min_source_length: 4,
  stopwords: ['the'],
  reading_aids: [],
};

const ZH_PROFILE = {
  code: 'zh',
  name: 'Chinese',
  script: 'cjk',
  direction: 'ltr',
  word_spaced: false,
  min_word_length: 1,
  min_stem_length: 1,
  min_source_length: 1,
  stopwords: ['的', '了', '和'],
  reading_aids: [
    { id: 'pinyin', kind: 'ruby', label: 'Pinyin', default_mode: 'adaptive', modes: ['adaptive', 'all', 'off'], lang: 'zh', role: 'target' },
  ],
};

const JA_PROFILE = {
  code: 'ja',
  name: 'Japanese',
  script: 'kana',
  direction: 'ltr',
  word_spaced: false,
  min_word_length: 1,
  min_stem_length: 1,
  min_source_length: 1,
  stopwords: ['の', 'を', 'は', 'が', 'に'],
  reading_aids: [
    { id: 'furigana', kind: 'ruby', label: 'Furigana', default_mode: 'adaptive', modes: ['adaptive', 'all', 'off'], lang: 'ja', role: 'target' },
  ],
};

const KO_PROFILE = {
  code: 'ko',
  name: 'Korean',
  script: 'hangul',
  direction: 'ltr',
  word_spaced: true,
  min_word_length: 2,
  min_stem_length: 2,
  min_source_length: 2,
  stopwords: [],
  reading_aids: [],
};

const EN_ZH = { id: 'en-zh', base: EN_PROFILE, target: ZH_PROFILE, reading_aids: ZH_PROFILE.reading_aids };
const EN_JA = { id: 'en-ja', base: EN_PROFILE, target: JA_PROFILE, reading_aids: JA_PROFILE.reading_aids };
const JA_KO = { id: 'ja-ko', base: JA_PROFILE, target: KO_PROFILE, reading_aids: [] };

describe('Precomputed CJK span tokens and Korean CJK-punctuation splitting', () => {
  beforeEach(() => {
    hydrateLanguage({
      active: 'en-zh',
      pairs: [EN_ZH, EN_JA, JA_KO],
      profiles: [EN_PROFILE, ZH_PROFILE, JA_PROFILE, KO_PROFILE],
    });
  });

  afterEach(() => {
    hydrateLanguage({ active: 'en-zh', pairs: [EN_ZH, EN_JA, JA_KO], profiles: [EN_PROFILE, ZH_PROFILE, JA_PROFILE, KO_PROFILE] });
  });

  it('tokensFromOffsets reconstructs exact text with punctuation gaps and clamps run windows', () => {
    const text = '「公共汽车和博物馆。」';
    const segs = tokensFromOffsets(text, [[1, 5], [5, 6], [6, 9]]);
    assert.equal(segs.map((s) => s.text).join(''), text);
    assert.deepEqual(
      segs.filter((s) => s.isWord).map((s) => s.word),
      ['公共汽车', '和', '博物馆'],
    );

    // Non-array input returns null so callers fall back cleanly.
    assert.equal(tokensFromOffsets(text, null), null);
    assert.equal(tokensFromOffsets(text, undefined), null);

    // Multi-sentence run slicing shifts offsets relative to runOffset.
    const multiSpan = {
      lang: 'zh',
      text: '公共汽车来了。博物馆很近。',
      tokens: [[0, 4], [4, 5], [5, 6], [7, 10], [10, 11], [11, 12]],
    };
    const runs = splitIntoRuns([multiSpan], EN_ZH);
    assert.equal(runs.length, 2);
    const run1Tokens = sliceRunTokens(multiSpan, runs[0].offset, runs[0].text.length, runs[0].text);
    const run2Tokens = sliceRunTokens(multiSpan, runs[1].offset, runs[1].text.length, runs[1].text);
    assert.deepEqual(run1Tokens.filter((s) => s.isWord).map((s) => s.word), ['公共汽车', '来', '了']);
    assert.deepEqual(run2Tokens.filter((s) => s.isWord).map((s) => s.word), ['博物馆', '很', '近']);
    assert.equal(run1Tokens.map((s) => s.text).join(''), runs[0].text);
    assert.equal(run2Tokens.map((s) => s.text).join(''), runs[1].text);
  });

  it('renderSentence consumes server span.tokens, preserves ruby alignment, and marks mature glosses', () => {
    const stages = normalizeKnownStages({
      lemmas: { 公共汽车: 'mature', 博物馆: 'mature' },
      stems: {},
    });
    const span = {
      lang: 'zh',
      text: '公共汽车和博物馆。',
      gloss: 'bus and museum',
      annotations: [
        { base: '公共汽车', aid: 'gōnggòng qìchē', start: 0, end: 4 },
        { base: '博物馆', aid: 'bówùguǎn', start: 5, end: 8 },
      ],
      tokens: [[0, 4], [4, 5], [5, 8]],
    };

    const html = renderParagraph({ kind: 'p', spans: [span] }, stages, new Set(), EN_ZH);
    assert.match(html, /data-word="公共汽车" data-stage="mature"/);
    assert.match(html, /data-word="博物馆" data-stage="mature"/);
    assert.match(html, /<ruby class="aid-pinyin">公共汽车<rp>\(<\/rp><rt class="reading-aid">gōnggòng qìchē<\/rt><rp>\)<\/rp><\/ruby>/);
    assert.match(html, /<ruby class="aid-pinyin">博物馆<rp>\(<\/rp><rt class="reading-aid">bówùguǎn<\/rt><rp>\)<\/rp><\/ruby>/);
    assert.match(html, /class="gloss gloss-known"/);

    // Without span.tokens, renderSentence still falls back cleanly to splitTargetTokens.
    const fallbackSpan = { lang: 'ja', text: 'おはようございます', gloss: 'good morning' };
    const fallbackHtml = renderSentence(
      [{ span: fallbackSpan, text: fallbackSpan.text, offset: 0, endsSpan: true }],
      normalizeKnownStages({}),
      new Set(),
      EN_JA,
    );
    assert.match(fallbackHtml, /class="w"/);

    // targetWordsHtml also accepts raw offset arrays directly.
    const directHtml = targetWordsHtml('公共汽车', stages, new Set(), EN_ZH, [[0, 4]]);
    assert.match(directHtml, /data-word="公共汽车" data-stage="mature"/);
  });

  it('isSpanMature and refreshAdaptiveGlosses respect precomputed tokens and rendered .w nodes', () => {
    const stages = normalizeKnownStages({
      lemmas: { 公共汽车: 'mature' },
      stems: {},
    });
    assert.equal(isSpanMature('公共汽车', stages, new Set(), EN_ZH, [[0, 4]]), true);

    const glossClasses = new Set(['gloss']);
    const glossEl = {
      classList: {
        contains: (c) => glossClasses.has(c),
        toggle: (c, force) => (force ? glossClasses.add(c) : glossClasses.delete(c)),
        remove: (...cs) => cs.forEach((c) => glossClasses.delete(c)),
      },
      dataset: {},
      setAttribute() {},
      removeAttribute() {},
      previousElementSibling: {
        classList: { contains: (c) => c === 'es' },
        textContent: '公共汽车',
        querySelectorAll: (sel) => (sel === '.w' ? [{ dataset: { word: '公共汽车' } }] : []),
      },
    };
    const proseEl = {
      querySelectorAll: (sel) => (sel === '.gloss' ? [glossEl] : []),
    };
    refreshAdaptiveGlosses({ knownStages: stages, saved: new Set(), pair: EN_ZH }, proseEl);
    assert.equal(glossClasses.has('gloss-known'), true);
  });

  it('tokenizeWords and blankOut split Korean words cleanly across CJK punctuation', () => {
    hydrateLanguage({ active: 'ja-ko', pairs: [JA_KO], profiles: [JA_PROFILE, KO_PROFILE] });

    assert.deepEqual(
      tokenizeWords('확인되었다。독자가 파악했다。이는 한국어、일본어！정말？', 'target', JA_KO),
      ['확인되었다', '독자가', '파악했다', '이는', '한국어', '일본어', '정말'],
    );

    const cloze = blankOut('정착하는 경향이 확인되었다。독자가 추론할 때', '확인되었다');
    assert.deepEqual(cloze, {
      sentence: '정착하는 경향이 _____。독자가 추론할 때',
      kind: 'word',
      surface: '확인되었다',
    });

    // CJK punctuation also splits non-Hangul spaced scripts without gluing.
    assert.deepEqual(tokenizeWords('hello。world、again！ok？', 'base', EN_ZH), ['hello', 'world', 'again', 'ok']);
  });
});

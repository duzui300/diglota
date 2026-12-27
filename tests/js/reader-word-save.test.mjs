import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const {
  getLanguagePair,
  minSourceLength,
  setLanguagePair,
} = await importLocal('packages/ui/static/js/lib/language.js');

const {
  applySavedWordToProse,
  buildProseWordIndex,
} = await importLocal('packages/ui/static/js/views/reader.js');

const {
  findWordInProse,
  wordMastery,
} = await importLocal('packages/ui/static/js/views/reader/vocab-actions.js');

const EN_ES_PAIR = {
  id: 'en-es',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true },
  target: {
    code: 'es',
    name: 'Spanish',
    script: 'latin',
    word_spaced: true,
    min_word_length: 3,
    min_stem_length: 3,
    stopwords: ['el', 'la', 'de', 'y'],
    stem_rules: {
      min_stem: 3,
      suffixes: ['ando', 'iendo', 'aban', 'aron', 'ar', 'er', 'ir', 'es', 's'],
    },
  },
};

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add: (...cls) => cls.forEach((c) => set.add(c)),
    remove: (...cls) => cls.forEach((c) => set.delete(c)),
    toggle: (c, force) => {
      const next = force === undefined ? !set.has(c) : Boolean(force);
      if (next) set.add(c);
      else set.delete(c);
      return next;
    },
    contains: (c) => set.has(c),
    toArray: () => [...set],
  };
}

function makeWordEl(word) {
  return {
    dataset: { word },
    classList: makeClassList(['w']),
    nextElementSibling: null,
  };
}

function makeGlossEl(prevEsText) {
  const attrs = new Map();
  const prev = {
    classList: makeClassList(['es']),
    textContent: prevEsText,
    cloneNode() {
      return { textContent: prevEsText, querySelectorAll: () => [] };
    },
  };
  return {
    classList: makeClassList(['gloss']),
    previousElementSibling: prev,
    title: '',
    setAttribute: (k, v) => attrs.set(k, String(v)),
    removeAttribute: (k) => attrs.delete(k),
    getAttribute: (k) => attrs.get(k) ?? null,
  };
}

describe('Wave 12B: incremental word-save DOM index and maturity-guarded gloss refresh', () => {
  it('updates only matching .w spans (exact, diacritic, stem, multi-word) without rescanning #prose or refreshing glosses on stage="new"', () => {
    const originalPair = getLanguagePair();
    const prevDoc = globalThis.document;

    const wHablar = makeWordEl('hablar');
    const wHablando = makeWordEl('hablando');
    const wCafe = makeWordEl('café');
    const wLibro = makeWordEl('libro');
    const wUnrelated = makeWordEl('montaña');
    const allWords = [wHablar, wHablando, wCafe, wLibro, wUnrelated];
    const glossHablar = makeGlossEl('hablar');

    let wordQueryCount = 0;
    let glossQueryCount = 0;
    const prose = {
      isConnected: true,
      querySelectorAll(sel) {
        if (sel === '.w') {
          wordQueryCount += 1;
          return allWords;
        }
        if (sel === '.gloss') {
          glossQueryCount += 1;
          return [glossHablar];
        }
        return [];
      },
    };

    const railBtnAttrs = new Map();
    const railBtn = {
      dataset: { saveTerm: 'café' },
      disabled: false,
      textContent: 'Save',
      setAttribute(k, v) { railBtnAttrs.set(k, String(v)); },
      getAttribute(k) { return railBtnAttrs.get(k) ?? null; },
      removeAttribute(k) { railBtnAttrs.delete(k); },
    };

    globalThis.document = {
      querySelector: (sel) => (sel === '#prose' ? prose : null),
      querySelectorAll: (sel) => (sel === '.rail [data-save-term]' ? [railBtn] : []),
    };

    try {
      setLanguagePair(EN_ES_PAIR);
      const wordIndex = buildProseWordIndex(prose, EN_ES_PAIR);
      assert.equal(wordQueryCount, 1, 'Index build scans .w once');
      wordQueryCount = 0;

      const state = {
        article: { slug: 'es-test' },
        pair: EN_ES_PAIR,
        saved: new Set(),
        knownStages: { lemmas: {}, stems: {}, dueLemmas: new Set(), dueStems: new Set() },
        wordIndex,
      };

      // 1. Exact + stem match: saving 'hablar' matches both 'hablar' and 'hablando', not 'montaña'
      applySavedWordToProse({ term: 'hablar', lemma: 'hablar', word: 'hablar', stage: 'new' }, { state });
      assert.equal(wordQueryCount, 0, 'Indexed save must not rescan #prose .w nodes');
      assert.equal(glossQueryCount, 0, 'Saving stage="new" must skip refreshAdaptiveGlosses');
      assert.equal(wHablar.dataset.stage, 'new');
      assert.equal(wHablando.dataset.stage, 'new');
      assert.equal(wUnrelated.dataset.stage, undefined);
      assert.equal(wUnrelated.classList.contains('saved'), false);

      // 2. Diacritic + rail sync: saving 'cafe' (no accent) matches 'café' and disables Focus button
      applySavedWordToProse({ term: 'cafe', lemma: 'cafe', word: 'cafe', stage: 'new' }, { state });
      assert.equal(wordQueryCount, 0);
      assert.equal(glossQueryCount, 0);
      assert.equal(wCafe.dataset.stage, 'new');
      assert.equal(railBtn.disabled, false);
      assert.equal(railBtn.getAttribute('aria-disabled'), 'true');
      assert.equal(railBtn.textContent, 'Saved');

      // 3. Multi-word phrase save: 'el libro' matches 'libro'
      applySavedWordToProse({ term: 'el libro', lemma: 'el libro', word: 'el libro', stage: 'new' }, { state });
      assert.equal(wordQueryCount, 0);
      assert.equal(glossQueryCount, 0);
      assert.equal(wLibro.dataset.stage, 'new');
      assert.equal(wUnrelated.dataset.stage, undefined);

      // 4. Crossing into 'mature' triggers refreshAdaptiveGlosses and marks gloss-known
      applySavedWordToProse({ term: 'hablar', lemma: 'hablar', word: 'hablar', stage: 'mature' }, { state });
      assert.equal(wordQueryCount, 0, 'Mature update still uses wordIndex for .w spans');
      assert.equal(glossQueryCount, 1, 'Transitioning into mature must trigger refreshAdaptiveGlosses');
      assert.equal(wHablar.dataset.stage, 'mature');
      assert.equal(glossHablar.classList.contains('gloss-known'), true);
    } finally {
      globalThis.document = prevDoc;
      setLanguagePair(originalPair);
    }
  });

  it('refreshes adaptive glosses when saving an exact stage="new" overrides a mature stem', () => {
    const originalPair = getLanguagePair();
    const prevDoc = globalThis.document;

    const wHablando = makeWordEl('hablando');
    wHablando.classList.add('saved', 'stage-mature');
    wHablando.dataset.stage = 'mature';

    const glossHablando = makeGlossEl('hablando');
    glossHablando.classList.add('gloss-known');
    glossHablando.setAttribute('role', 'button');
    glossHablando.setAttribute('tabindex', '0');

    let glossQueryCount = 0;
    const prose = {
      isConnected: true,
      querySelectorAll(sel) {
        if (sel === '.w') return [wHablando];
        if (sel === '.gloss') {
          glossQueryCount += 1;
          return [glossHablando];
        }
        return [];
      },
    };

    globalThis.document = {
      querySelector: (sel) => (sel === '#prose' ? prose : null),
      querySelectorAll: () => [],
    };

    try {
      setLanguagePair(EN_ES_PAIR);
      const wordIndex = buildProseWordIndex(prose, EN_ES_PAIR);
      const state = {
        article: { slug: 'es-test' },
        pair: EN_ES_PAIR,
        saved: new Set(),
        knownStages: {
          lemmas: {},
          stems: { habl: 'mature' },
          dueLemmas: new Set(),
          dueStems: new Set(),
        },
        wordIndex,
      };

      // Saving 'hablando' as 'new' overrides the mature 'habl' stem via exact lemma precedence
      applySavedWordToProse({ term: 'hablando', lemma: 'hablando', word: 'hablando', stage: 'new' }, { state });
      assert.equal(wHablando.dataset.stage, 'new');
      assert.equal(wHablando.classList.contains('stage-new'), true);
      assert.equal(wHablando.classList.contains('stage-mature'), false);
      assert.equal(glossQueryCount, 1, 'Exact-over-stem maturity loss must trigger refreshAdaptiveGlosses');
      assert.equal(glossHablando.classList.contains('gloss-known'), false, 'Stale gloss-known class must be removed');
      assert.equal(glossHablando.getAttribute('role'), null);

      // Re-saving 'hablando' as 'new' when already overridden does not re-trigger gloss refresh
      applySavedWordToProse({ term: 'hablando', lemma: 'hablando', word: 'hablando', stage: 'new' }, { state });
      assert.equal(glossQueryCount, 1, 'Repeated non-maturity-changing save should skip refreshAdaptiveGlosses');
    } finally {
      globalThis.document = prevDoc;
      setLanguagePair(originalPair);
    }
  });

  it('highlights inflected Korean forms immediately when saving 2-syllable nouns (학교, 마을) and respects minSourceLength', () => {
    const originalPair = getLanguagePair();
    const prevDoc = globalThis.document;

    const JA_KO_PAIR = {
      id: 'ja-ko',
      base: { code: 'ja', name: 'Japanese', script: 'kana', word_spaced: false },
      target: {
        code: 'ko',
        name: 'Korean',
        script: 'hangul',
        word_spaced: true,
        min_word_length: 2,
        min_stem_length: 1,
        min_source_length: 1,
        stopwords: [],
        stem_rules: {
          normalize: 'nfkc',
          verb_endings: ['했습니다', '했어요', '합니다', '했다', '해요', '해서', '하다'],
          dictionary_ending: '다',
          compound_particles: ['에서는', '에서', '으로'],
          single_char_suffixes: ['은', '는', '이', '가', '을', '를', '에', '로', '의'],
          preserve_words: ['바다'],
          min_stem: 1,
          min_compound_particle_stem: 1,
          min_single_char_stem: 1,
          max_len: 0,
        },
      },
    };

    const wHakgyoEseo = makeWordEl('학교에서');
    const wHakgyoReul = makeWordEl('학교를');
    const wMaeulUi = makeWordEl('마을의');
    const wJipEseo = makeWordEl('집에서');
    const allWords = [wHakgyoEseo, wHakgyoReul, wMaeulUi, wJipEseo];

    const prose = {
      isConnected: true,
      querySelectorAll(sel) {
        if (sel === '.w') return allWords;
        return [];
      },
    };

    globalThis.document = {
      querySelector: (sel) => (sel === '#prose' ? prose : null),
      querySelectorAll: () => [],
    };

    try {
      setLanguagePair(JA_KO_PAIR);
      assert.equal(minSourceLength(JA_KO_PAIR), 1);
      assert.equal(minSourceLength(EN_ES_PAIR), 4);

      const wordIndex = buildProseWordIndex(prose, JA_KO_PAIR);
      const state = {
        article: { slug: 'ja-ko-test' },
        pair: JA_KO_PAIR,
        saved: new Set(),
        knownStages: { lemmas: {}, stems: {}, dueLemmas: new Set(), dueStems: new Set() },
        wordIndex,
      };

      // Saving '학교' immediately highlights '학교에서' and '학교를'
      applySavedWordToProse({ term: '학교', lemma: '학교', word: '학교', stage: 'new' }, { state });
      assert.equal(wHakgyoEseo.dataset.stage, 'new');
      assert.equal(wHakgyoEseo.classList.contains('saved'), true);
      assert.equal(wHakgyoReul.dataset.stage, 'new');
      assert.equal(wHakgyoReul.classList.contains('saved'), true);
      assert.equal(wMaeulUi.dataset.stage, undefined);

      // Saving '마을' (whose bare form over-stems to '마') immediately highlights '마을의' (stem '마을')
      applySavedWordToProse({ term: '마을', lemma: '마을', word: '마을', stage: 'learning' }, { state });
      assert.equal(wMaeulUi.dataset.stage, 'learning');
      assert.equal(wMaeulUi.classList.contains('saved'), true);
      assert.equal(wordMastery('마을의', state.knownStages, state.saved, JA_KO_PAIR).stage, 'learning');
      assert.equal(findWordInProse('마을', JA_KO_PAIR), wMaeulUi);

      // Saving 1-char noun '집' immediately highlights '집에서'
      applySavedWordToProse({ term: '집', lemma: '집', word: '집', stage: 'young' }, { state });
      assert.equal(wJipEseo.dataset.stage, 'young');
      assert.equal(wordMastery('집에서', state.knownStages, state.saved, JA_KO_PAIR).stage, 'young');
    } finally {
      globalThis.document = prevDoc;
      setLanguagePair(originalPair);
    }
  });
});

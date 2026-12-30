import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const {
  getLanguagePair,
  isTargetStopword,
  setLanguagePair,
  splitSentencePieces,
  splitTargetTokens,
  tokenizeWords,
} = await importLocal('packages/ui/static/js/lib/language.js');

const {
  ensureLanguagePairDetails,
  getCatalogVersion,
  hydrateLanguage,
  isRegisteredReadingAid,
  registeredReadingAidIds,
  registeredReadingAids,
  resetFullProfileCache,
  resolveReadingAidMeta,
} = await importLocal('packages/ui/static/js/lib/language-state.js');

const {
  activeInlineStripAid,
  buildInlineAidData,
  renderInlineAidHtml,
} = await importLocal('packages/ui/static/js/lib/inline-aid.js');

const { renderSentence } = await importLocal('packages/ui/static/js/views/reader.js');

const EN_ES_PAIR = {
  id: 'en-es',
  base: {
    code: 'en', name: 'English', script: 'latin', word_spaced: true,
    abbreviations: ['Mr', 'Dr'], stopwords: ['the', 'and'],
  },
  target: {
    code: 'es', name: 'Spanish', script: 'latin', word_spaced: true,
    abbreviations: ['Sr', 'Sra'], stopwords: ['el', 'la', 'de', 'más'],
    min_word_length: 3, min_stem_length: 3,
  },
};

const EN_DE_PAIR = {
  id: 'en-de',
  base: {
    code: 'en', name: 'English', script: 'latin', word_spaced: true,
    abbreviations: ['Prof'], stopwords: ['the'],
  },
  target: {
    code: 'de', name: 'German', script: 'latin', word_spaced: true,
    abbreviations: ['z.B', 'usw', 'Hr'], stopwords: ['der', 'die', 'das'],
    min_word_length: 3, min_stem_length: 3,
  },
};

const EN_JA_PAIR = {
  id: 'en-ja',
  base: {
    code: 'en', name: 'English', script: 'latin', word_spaced: true,
    abbreviations: ['Dr'], stopwords: ['the'],
  },
  target: {
    code: 'ja', name: 'Japanese', script: 'kana', word_spaced: false,
    abbreviations: [], stopwords: ['の', 'に', 'は'],
    min_word_length: 1, min_stem_length: 2,
  },
};

describe('Wave 12B: language primitive caches & single-pass span token reuse', () => {
  it('invalidates pair-scoped abbreviation and stopword caches on setLanguagePair', () => {
    const original = getLanguagePair();
    try {
      setLanguagePair(EN_ES_PAIR);
      assert.deepEqual(splitSentencePieces('Sr. López llegó. Luego salió.'), ['Sr. López llegó.', 'Luego salió.']);
      assert.equal(isTargetStopword('más'), true);
      assert.equal(isTargetStopword('der'), false);

      setLanguagePair(EN_DE_PAIR);
      // Immediately reflects German abbreviations and stopwords, not stale Spanish ones
      assert.deepEqual(splitSentencePieces('Hr. Weber kam. Dann ging er.'), ['Hr. Weber kam.', 'Dann ging er.']);
      assert.deepEqual(splitSentencePieces('Sr. López llegó.'), ['Sr.', 'López llegó.']);
      assert.equal(isTargetStopword('der'), true);
      assert.equal(isTargetStopword('más'), false);
    } finally {
      setLanguagePair(original);
    }
  });

  it('respects custom pair argument in splitSentencePieces without corrupting activePair cache', () => {
    const original = getLanguagePair();
    try {
      setLanguagePair(EN_ES_PAIR);
      assert.deepEqual(splitSentencePieces('Sr. Ana vino.'), ['Sr. Ana vino.']);

      // Custom pair with 'Hr' should keep 'Hr. Weber' together
      assert.deepEqual(splitSentencePieces('Hr. Weber kam.', EN_DE_PAIR), ['Hr. Weber kam.']);

      // Active pair cache remains Spanish
      assert.deepEqual(splitSentencePieces('Hr. Weber kam.'), ['Hr.', 'Weber kam.']);
      assert.deepEqual(splitSentencePieces('Sr. Ana vino.'), ['Sr. Ana vino.']);
    } finally {
      setLanguagePair(original);
    }
  });

  it('constructs Intl.Segmenter once per locale across splitTargetTokens and tokenizeWords', () => {
    const original = getLanguagePair();
    const OriginalSegmenter = Intl.Segmenter;
    let constructCount = 0;
    const uniqueLocale = 'ja-x-c1';
    const customJaPair = {
      ...EN_JA_PAIR,
      target: { ...EN_JA_PAIR.target, code: uniqueLocale },
    };

    class CountingSegmenter extends OriginalSegmenter {
      constructor(locale, options) {
        constructCount += 1;
        super(locale, options);
      }
    }

    try {
      Intl.Segmenter = CountingSegmenter;
      setLanguagePair(customJaPair);

      const t1 = splitTargetTokens('東京の朝は静かだ', customJaPair);
      const t2 = splitTargetTokens('新しい本を読む', customJaPair);
      const w1 = tokenizeWords('東京の朝は静かだ', 'target', customJaPair);
      const w2 = tokenizeWords('新しい本を読む', 'target', customJaPair);

      assert.ok(t1.length > 0 && t2.length > 0);
      assert.ok(w1.length > 0 && w2.length > 0);
      assert.equal(constructCount, 1, 'Intl.Segmenter should be constructed once per locale');
    } finally {
      Intl.Segmenter = OriginalSegmenter;
      setLanguagePair(original);
    }
  });

  it('reuses tokens once for single-run unannotated glossed spans and checks full span.text for multi-run spans', () => {
    const original = getLanguagePair();
    const OriginalSegmenter = Intl.Segmenter;
    let segmentCalls = 0;
    const uniqueLocale = 'ja-x-s1';
    const customJaPair = {
      ...EN_JA_PAIR,
      target: { ...EN_JA_PAIR.target, code: uniqueLocale },
    };

    class SpySegmenter extends OriginalSegmenter {
      segment(input) {
        segmentCalls += 1;
        return super.segment(input);
      }
    }

    try {
      Intl.Segmenter = SpySegmenter;
      setLanguagePair(customJaPair);

      const knownStages = {
        lemmas: { '東京': 'mature', '朝': 'mature', '静か': 'mature' },
        stems: {},
        dueLemmas: new Set(),
        dueStems: new Set(),
      };
      const savedSet = new Set(['東京', '朝', '静か']);

      // Single-run unannotated glossed span: should call segment() ONCE (not twice)
      const singleSpan = { lang: uniqueLocale, text: '東京の朝', gloss: 'Tokyo morning', target: true };
      const singleHtml = renderSentence(
        [{ span: singleSpan, text: '東京の朝', offset: 0, endsSpan: true }],
        knownStages,
        savedSet,
        customJaPair,
      );
      assert.equal(segmentCalls, 1, 'Single-run unannotated glossed span should tokenize once');
      assert.ok(singleHtml.includes('gloss-known'), 'Mature span should receive gloss-known class');

      // Multi-run span where first run has an immature word ('未知') and second run is mature ('東京'):
      // Full span.text is NOT mature, so gloss must NOT be marked gloss-known.
      segmentCalls = 0;
      const multiSpan = { lang: uniqueLocale, text: '未知。東京', gloss: 'unknown Tokyo', target: true };
      const multiHtml = renderSentence(
        [{ span: multiSpan, text: '東京', offset: 3, endsSpan: true }],
        knownStages,
        savedSet,
        customJaPair,
      );
      assert.equal(segmentCalls, 2, 'Multi-run span must still evaluate full span.text separately from run.text');
      assert.ok(!multiHtml.includes('gloss-known'), 'Multi-run span with immature word in earlier run must not be gloss-known');
    } finally {
      Intl.Segmenter = OriginalSegmenter;
      setLanguagePair(original);
    }
  });
});

describe('Reading-aid catalog index memoization and inline-aid caching', () => {
  const TASHKEEL_AID = {
    id: 'tashkeel',
    label: 'Tashkeel',
    kind: 'inline',
    default_mode: 'adaptive',
    applies_to: 'target',
    modes: ['adaptive', 'all', 'off'],
    strip_pattern: '[\\u064b-\\u065f\\u0670]',
  };
  const FURIGANA_AID = {
    id: 'furigana',
    label: 'Furigana',
    kind: 'ruby',
    default_mode: 'adaptive',
    applies_to: 'target',
    modes: ['adaptive', 'all', 'off'],
  };

  it('memoizes activeInlineStripAid and catalog index across repeated lookups without rescanning profiles', () => {
    const original = getLanguagePair();
    try {
      const enProf = { code: 'en', name: 'English', script: 'latin', direction: 'ltr', word_spaced: true, reading_aids: [] };
      const arProf = { code: 'ar', name: 'Arabic', script: 'arabic', direction: 'rtl', word_spaced: true, reading_aids: [TASHKEEL_AID] };
      const jaProf = { code: 'ja', name: 'Japanese', script: 'kana', direction: 'ltr', word_spaced: false, reading_aids: [FURIGANA_AID] };
      const enAr = { id: 'en-ar', base: enProf, target: arProf };
      const enJa = { id: 'en-ja', base: enProf, target: jaProf };

      hydrateLanguage({ active: 'en-ar', pairs: [enAr, enJa], profiles: [enProf, arProf, jaProf] });

      // Active inline aid descriptor is cached and frozen (read-only)
      const aid1 = activeInlineStripAid();
      const aid2 = activeInlineStripAid();
      assert.ok(aid1);
      assert.equal(aid1, aid2, 'repeated activeInlineStripAid() should return cached descriptor');
      assert.equal(Object.isFrozen(aid1), true, 'cached inline aid descriptor should be frozen');
      assert.equal(Object.isFrozen(aid1.modes), true, 'cached inline aid modes should be frozen');

      // Non-inline pair caches negative null result without rescanning pair.target.reading_aids
      let jaAidReads = 0;
      const spiedJaPair = {
        id: 'en-ja',
        base: enProf,
        target: {
          ...jaProf,
          get reading_aids() {
            jaAidReads += 1;
            return [FURIGANA_AID];
          },
        },
      };
      for (let i = 0; i < 50; i += 1) {
        assert.equal(activeInlineStripAid(spiedJaPair), null);
        assert.equal(buildInlineAidData('東京', spiedJaPair), null);
      }
      assert.equal(jaAidReads, 1, 'negative inline aid result should be cached after first lookup');

      // Inline pair caches positive result without rescanning pair.target.reading_aids
      let arAidReads = 0;
      const spiedArPair = {
        id: 'en-ar',
        base: enProf,
        target: {
          ...arProf,
          get reading_aids() {
            arAidReads += 1;
            return [TASHKEEL_AID];
          },
        },
      };
      for (let i = 0; i < 50; i += 1) {
        const data = buildInlineAidData('كِتَابٌ', spiedArPair);
        assert.equal(data?.aidId, 'tashkeel');
        assert.equal(data?.stripped, 'كتاب');
      }
      assert.equal(arAidReads, 1, 'positive inline aid result should be cached after first lookup');

      // registeredReadingAids returns fresh copies so caller mutations do not corrupt cache
      const list1 = registeredReadingAids();
      list1[0].label = 'MUTATED';
      list1[0].modes.push('bogus');
      const list2 = registeredReadingAids();
      assert.notEqual(list2[0].label, 'MUTATED');
      assert.equal(list2[0].modes.includes('bogus'), false);
      assert.equal(isRegisteredReadingAid('tashkeel'), true);
      assert.equal(isRegisteredReadingAid('tashkeel', { kinds: ['ruby'] }), false);
      assert.deepEqual(registeredReadingAidIds({ kinds: ['inline'] }), ['tashkeel']);
    } finally {
      setLanguagePair(original);
    }
  });

  it('invalidates reading-aid catalog and inline-aid caches on state mutations and isolates custom options', async () => {
    const original = getLanguagePair();
    try {
      resetFullProfileCache();
      const enProf = { code: 'en', name: 'English', script: 'latin', direction: 'ltr', word_spaced: true, reading_aids: [] };
      const slimAr = {
        code: 'ar',
        name: 'Arabic',
        script: 'arabic',
        direction: 'rtl',
        word_spaced: true,
        reading_aids: [{ id: 'tashkeel', label: 'Tashkeel', kind: 'inline', default_mode: 'adaptive', applies_to: 'target', modes: ['adaptive', 'off'] }],
      };
      const enArSlim = { id: 'en-ar', base: enProf, target: slimAr };

      const v0 = getCatalogVersion();
      hydrateLanguage({ active: 'en-ar', pairs: [enArSlim], profiles: [enProf, slimAr] });
      const v1 = getCatalogVersion();
      assert.ok(v1 > v0, 'hydrateLanguage should bump catalogVersion');

      // Slim Arabic profile lacks strip_pattern, so activeInlineStripAid initially returns null
      assert.equal(activeInlineStripAid(), null);
      assert.equal(renderInlineAidHtml('كِتَابٌ'), 'كِتَابٌ');

      // Custom catalog options work without polluting default cache
      const customNiqqud = { id: 'niqqud', kind: 'inline', label: 'Niqqud', strip_pattern: '[\\u0591-\\u05c7]', applies_to: 'target' };
      const customMeta = resolveReadingAidMeta('niqqud', 'target', 'he', {
        profiles: [{ code: 'he', name: 'Hebrew', reading_aids: [customNiqqud] }],
      });
      assert.equal(customMeta?.strip_pattern, '[\\u0591-\\u05c7]');
      assert.equal(isRegisteredReadingAid('niqqud'), false, 'custom options must not pollute default catalog cache');

      // Lazy full-profile hydration bumps catalogVersion and exposes strip_pattern immediately
      const fullEn = { ...enProf, stopwords: ['the'], abbreviations: ['Mr'], accent_chars: '', stem_rules: {} };
      const fullAr = {
        ...slimAr,
        stopwords: ['في'],
        abbreviations: ['د'],
        accent_chars: '',
        stem_rules: {},
        reading_aids: [TASHKEEL_AID],
      };
      await ensureLanguagePairDetails('en-ar', async () => ({ profiles: [fullEn, fullAr] }));
      const v2 = getCatalogVersion();
      assert.ok(v2 > v1, 'ensureLanguagePairDetails should bump catalogVersion');
      assert.equal(activeInlineStripAid()?.id, 'tashkeel');
      assert.ok(renderInlineAidHtml('كِتَابٌ').includes('data-aid-kind="tashkeel"'));

      // Switching active pair invalidates default activePair cache
      setLanguagePair(EN_ES_PAIR);
      const v3 = getCatalogVersion();
      assert.ok(v3 > v2, 'setLanguagePair should bump catalogVersion');
      assert.equal(activeInlineStripAid(), null);

      // resetFullProfileCache bumps catalogVersion
      resetFullProfileCache();
      assert.ok(getCatalogVersion() > v3, 'resetFullProfileCache should bump catalogVersion');
    } finally {
      setLanguagePair(original);
    }
  });
});

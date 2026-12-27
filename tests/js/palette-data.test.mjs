import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  CATEGORY_ORDER,
  EMPTY_LIMITS,
  QUERY_LIMITS,
  buildActionItems,
  mapLessons,
  mapWords,
  prepareSearchItem,
  rankPaletteSections,
  scoreMatch,
} from '../../packages/ui/static/js/components/palette-data.js';

describe('palette-data.js pure search and mapping', () => {
  it('scoreMatch ranks prefix > boundary > mid-word > haystack > fuzzy > none', () => {
    assert.equal(scoreMatch('', 'title', 'title'), 1);
    assert.equal(scoreMatch('   ', 'title', 'title'), 1);

    const prefix = scoreMatch('caf', 'cafe story', 'cafe story');
    const boundary = scoreMatch('sto', 'cafe story', 'cafe story');
    const mid = scoreMatch('afe', 'cafe story', 'cafe story');
    const haystack = scoreMatch('ana', 'cafe story', 'cafe story ana');
    const fuzzy = scoreMatch('csty', 'cafe story', 'cafe story');
    const none = scoreMatch('xyz', 'cafe story', 'cafe story');

    assert.equal(prefix, 120);
    assert.equal(boundary, 95);
    assert.equal(mid, 70);
    assert.equal(haystack, 45);
    assert.ok(fuzzy > 0 && fuzzy < haystack);
    assert.equal(none, 0);
  });

  it('prepareSearchItem pre-computes folded title and haystack with diacritics stripped', () => {
    const prepared = prepareSearchItem({
      id: 'lesson:cafe',
      title: 'Café de París',
      sub: 'José',
      meta: 'B1',
      keywords: 'crème brûlée',
    });

    assert.equal(prepared.titleFolded, 'cafe de paris');
    assert.equal(prepared.haystackFolded, 'cafe de paris jose b1 creme brulee');
  });

  it('buildActionItems builds global and reader actions without reading DOM or location globals', () => {
    const calls = [];
    const pairs = [
      { id: 'en-es', label: 'EN → ES' },
      { id: 'en-ja', label: 'EN → JA' },
    ];

    const libraryActions = buildActionItems({
      routeHash: '#/library',
      readerState: { loading: false, active: false, paused: false, rate: 1, targetOnly: false },
      pairs,
      currentPair: pairs[0],
      formatPairLabel: (p) => p.label,
      targetLangName: 'Spanish',
      callbacks: {
        navigate: (hash) => calls.push(`nav:${hash}`),
        openImport: () => calls.push('import'),
        openSettings: () => calls.push('settings'),
        openShortcuts: () => calls.push('shortcuts'),
        cycleLanguagePair: () => calls.push('pair'),
      },
    });

    assert.equal(libraryActions.some((a) => a.id === 'act-read-aloud'), false);
    const pairAction = libraryActions.find((a) => a.id === 'act-pair');
    assert.equal(pairAction.sub, 'Switch to EN → JA');
    assert.equal(pairAction.meta, 'EN → JA');
    assert.equal(pairAction.titleFolded, 'switch language pair');

    libraryActions.find((a) => a.id === 'act-library').run();
    libraryActions.find((a) => a.id === 'act-import').run();
    libraryActions.find((a) => a.id === 'act-review').run();
    libraryActions.find((a) => a.id === 'act-words').run();
    libraryActions.find((a) => a.id === 'act-progress').run();
    libraryActions.find((a) => a.id === 'act-settings').run();
    pairAction.run();
    libraryActions.find((a) => a.id === 'act-shortcuts').run();

    assert.deepEqual(calls, [
      'nav:#/library',
      'import',
      'nav:#/review',
      'nav:#/cards',
      'nav:#/stats',
      'settings',
      'pair',
      'shortcuts',
    ]);
  });

  it('buildActionItems reflects all reader states and single-pair fallback', () => {
    const readerCalls = [];
    const singlePair = [{ id: 'en-es', label: 'EN → ES' }];

    const states = [
      [{ loading: true, active: false, paused: false, rate: 1.25, targetOnly: false }, 'Cancel loading read aloud', 'Read aloud: Spanish only'],
      [{ loading: false, active: true, paused: false, rate: 1, targetOnly: true }, 'Pause read aloud', 'Read aloud: include both languages'],
      [{ loading: false, active: false, paused: true, rate: 0.9, targetOnly: false }, 'Resume read aloud', 'Read aloud: Spanish only'],
      [{ loading: false, active: false, paused: false, rate: 1, targetOnly: false }, 'Read article aloud', 'Read aloud: Spanish only'],
    ];

    for (const [readerState, expectedAloud, expectedTargetOnly] of states) {
      const actions = buildActionItems({
        routeHash: '#/read/demo',
        readerState,
        pairs: singlePair,
        currentPair: singlePair[0],
        formatPairLabel: (p) => p.label,
        targetLangName: 'Spanish',
        callbacks: {
          toggleReading: () => readerCalls.push('toggleReading'),
          cycleReadRate: () => readerCalls.push('cycleReadRate'),
          toggleReadTargetOnly: () => readerCalls.push('toggleReadTargetOnly'),
        },
      });

      assert.equal(actions.find((a) => a.id === 'act-read-aloud').title, expectedAloud);
      assert.equal(actions.find((a) => a.id === 'act-read-rate').sub, `Current speed: ${readerState.rate}×`);
      assert.equal(actions.find((a) => a.id === 'act-read-target-only').title, expectedTargetOnly);
      assert.equal(actions.find((a) => a.id === 'act-pair').sub, 'Switch active language pair');
      assert.equal(actions.find((a) => a.id === 'act-pair').meta, 'EN → ES');
    }

    const activeActions = buildActionItems({
      routeHash: '#/read/demo',
      readerState: { loading: false, active: false, paused: false, rate: 1, targetOnly: false },
      callbacks: {
        toggleReading: () => readerCalls.push('toggleReading'),
        cycleReadRate: () => readerCalls.push('cycleReadRate'),
        toggleReadTargetOnly: () => readerCalls.push('toggleReadTargetOnly'),
      },
    });
    activeActions.find((a) => a.id === 'act-read-aloud').run();
    activeActions.find((a) => a.id === 'act-read-rate').run();
    activeActions.find((a) => a.id === 'act-read-target-only').run();
    assert.deepEqual(readerCalls, ['toggleReading', 'cycleReadRate', 'toggleReadTargetOnly']);
  });

  it('mapLessons formats known coverage, target ratio fallback, legacy spanish_ratio, and pre-folded fields', () => {
    const opened = [];
    const lessons = mapLessons([
      {
        slug: 'cafe-story',
        title: 'Café Story',
        author: 'Ana',
        level: 'B1',
        shelf: 'Fiction',
        coverage: { text: { types: 12, token_ratio: 0.72 } },
        stats: { target_ratio: 0.35 },
      },
      {
        slug: 'train-ride',
        level: 'A2',
        stats: { spanish_ratio: 0.25 },
      },
    ], {
      targetLangName: 'Spanish',
      onOpenLesson: (slug) => opened.push(slug),
    });

    assert.equal(lessons.length, 2);
    assert.equal(lessons[0].id, 'lesson:cafe-story');
    assert.equal(lessons[0].meta, 'B1 · 72% known');
    assert.equal(lessons[0].titleFolded, 'cafe story');
    assert.match(lessons[0].haystackFolded, /fiction/);

    assert.equal(lessons[1].title, 'train-ride');
    assert.equal(lessons[1].meta, 'A2 · 25% Spanish');

    lessons[0].run();
    assert.deepEqual(opened, ['cafe-story']);
  });

  it('mapWords maps vocabulary entries with pre-folded fields and open callback', () => {
    const opened = [];
    const words = mapWords([
      { id: 7, term: 'canción', gloss: 'song', stage: 'learning', lemma: 'canción', pos: 'noun', article_title: 'Music' },
      { term: 'gato', gloss: 'cat' },
    ], {
      onOpenWord: (term) => opened.push(term),
    });

    assert.equal(words[0].id, 'word:7');
    assert.equal(words[0].titleFolded, 'cancion');
    assert.match(words[0].haystackFolded, /song/);
    assert.equal(words[1].id, 'word:gato');
    assert.equal(words[1].meta, 'new');

    words[0].run();
    assert.deepEqual(opened, ['canción']);
  });

  it('rankPaletteSections applies empty vs query limits, sorts by score then title, and uses pre-folded fields', () => {
    const manyLessons = Array.from({ length: 12 }, (_, idx) => prepareSearchItem({
      id: `lesson:${idx}`,
      category: 'lessons',
      title: `Lesson ${String(idx).padStart(2, '0')}`,
      sub: '',
      meta: '',
      keywords: 'matchall',
    }));

    const emptyRank = rankPaletteSections({ actions: [], lessons: manyLessons, words: [] }, '');
    assert.equal(emptyRank.sections.length, 1);
    assert.equal(emptyRank.sections[0].key, 'lessons');
    assert.equal(emptyRank.sections[0].startIdx, 0);
    assert.equal(emptyRank.flat.length, EMPTY_LIMITS.lessons);

    const queryRank = rankPaletteSections({ actions: [], lessons: manyLessons, words: [] }, 'matchall');
    assert.equal(queryRank.flat.length, QUERY_LIMITS.lessons);

    // Pre-folded fields are respected directly without re-folding title/haystack
    const prefoldedItem = {
      id: 'word:custom',
      category: 'words',
      title: 'Opaque',
      sub: '',
      meta: '',
      keywords: '',
      titleFolded: 'prefolded-match',
      haystackFolded: 'prefolded-match',
    };
    const directHit = rankPaletteSections({ actions: [], lessons: [], words: [prefoldedItem] }, 'prefolded');
    assert.equal(directHit.flat.length, 1);
    assert.equal(directHit.flat[0].id, 'word:custom');

    // Score tie-breaking sorts alphabetically by title and tracks section startIdx
    const tieRank = rankPaletteSections({
      actions: [prepareSearchItem({ id: 'a1', title: 'Alpha', keywords: 'shared' })],
      lessons: [
        prepareSearchItem({ id: 'l2', title: 'Beta Story', keywords: 'shared' }),
        prepareSearchItem({ id: 'l1', title: 'Alpha Story', keywords: 'shared' }),
      ],
      words: [],
    }, 'shared', { categories: CATEGORY_ORDER });

    assert.deepEqual(tieRank.sections.map((s) => [s.key, s.startIdx]), [['actions', 0], ['lessons', 1]]);
    assert.deepEqual(tieRank.sections[1].items.map((i) => i.title), ['Alpha Story', 'Beta Story']);
  });
});

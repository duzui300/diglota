import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  articleSections,
  groupSentences,
  renderToc,
  sliceRunAnnotations,
  splitIntoRuns,
} from '../../packages/ui/static/js/views/reader/prose-renderer.js';
import {
  isSpanMature,
  normalizeKnownStages,
  promoteStage,
  wordMastery,
} from '../../packages/ui/static/js/views/reader/vocab-actions.js';
import {
  computeScrollPosition,
  findCurrentSectionIndex,
  readProgressMetrics,
  restoreScroll,
} from '../../packages/ui/static/js/views/reader/scroll-toc.js';
import { createReaderKeydownHandler } from '../../packages/ui/static/js/views/reader/shortcuts.js';
import {
  articleMatchesFilter,
  articleMatchesQuery,
  countFilterMatches,
  nextLesson,
  sortArticles,
} from '../../packages/ui/static/js/views/library/query.js';
import { libraryShelvesHtml } from '../../packages/ui/static/js/views/library/templates.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

describe('views/reader sub-modules', () => {
  it('views/reader.js does not import from ./library.js and uses emitLibraryChanged', () => {
    const src = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/views/reader.js'), 'utf8');
    assert.equal(/from\s+['"]\.\/library\.js['"]/.test(src), false);
    assert.equal(src.includes('emitLibraryChanged()'), true);
    assert.equal(src.includes('pickNextLesson'), false);
  });

  it('splits spans into sentence runs, slices annotations, and builds unique TOC sections', () => {
    const runs = splitIntoRuns([
      { lang: 'en', text: 'First sentence. Second sentence.' },
    ]);
    const sentences = groupSentences(runs);
    assert.equal(sentences.length, 2);

    const anns = sliceRunAnnotations(
      { annotations: [{ start: 2, end: 8, aid: 'kana' }, { start: 20, end: 25, aid: 'skip' }] },
      4,
      6,
    );
    assert.deepEqual(anns, [{ start: 0, end: 4, aid: 'kana' }]);

    const article = {
      slug: 'demo',
      blocks: [
        { kind: 'h', level: 2, spans: [{ text: 'Intro' }] },
        { kind: 'p', spans: [{ text: 'Body' }] },
        { kind: 'h', level: 2, spans: [{ text: 'Dup' }] },
        { kind: 'h', level: 2, spans: [{ text: 'Dup' }] },
        { kind: 'h', level: 3, spans: [{ text: 'Outro' }] },
      ],
    };
    const sections = articleSections(article);
    assert.deepEqual(sections.map((s) => s.text), ['Intro', 'Outro']);
    const tocHtml = renderToc(article);
    assert.ok(tocHtml.includes('id="toc"'));
    assert.ok(tocHtml.includes('Intro'));
    assert.ok(!tocHtml.includes('Dup'));
  });

  it('evaluates word mastery, stage promotion, and mature span detection', () => {
    const stages = normalizeKnownStages({
      lemmas: { casa: 'mature', libro: 'young' },
      stems: {},
      due_lemmas: ['libro'],
    });
    assert.deepEqual(wordMastery('casa', stages, new Set()), { stage: 'mature', due: false });
    assert.deepEqual(wordMastery('libro', stages, new Set()), { stage: 'young', due: true });
    assert.equal(isSpanMature('casa', stages, new Set()), true);
    assert.equal(isSpanMature('libro', stages, new Set()), false);

    const promo = promoteStage(stages.lemmas, 'libro', 'mature');
    assert.deepEqual(promo, { changed: true, crossedMature: true });
    assert.equal(stages.lemmas.libro, 'mature');
  });

  it('finds current section index via binary search', () => {
    const entries = [
      { index: 1, top: 100 },
      { index: 4, top: 450 },
      { index: 9, top: 900 },
    ];
    assert.equal(findCurrentSectionIndex(entries, 50), -1);
    assert.equal(findCurrentSectionIndex(entries, 100), 1);
    assert.equal(findCurrentSectionIndex(entries, 600), 4);
    assert.equal(findCurrentSectionIndex(entries, 1200), 9);
  });

  it('aligns computeScrollPosition, readProgressMetrics, and restoreScroll across viewports and article heights', () => {
    // Guard height <= 0
    assert.equal(computeScrollPosition({ rect: { top: 0 }, height: 0, viewportHeight: 900 }), 0);

    // Normal articles (400px to 5000px) across 768px, 900px, 1080px viewports with ~205px footer below #prose
    for (const viewportHeight of [768, 900, 1080]) {
      for (const height of [400, 1200, 2400, 5000]) {
        const bottomTop = viewportHeight - 205 - height;
        const metrics = readProgressMetrics({ rect: { top: bottomTop }, height, viewportHeight });
        assert.equal(metrics.pct, 100, `pct should reach 100 for height=${height} vh=${viewportHeight}`);
        assert.ok(metrics.pos >= 0.98, `pos=${metrics.pos} should reach >= 0.98 for height=${height} vh=${viewportHeight}`);
      }
    }

    // Short article pushed below fold by tall header stays < 1 until bottom of #prose is visible
    const belowFold = computeScrollPosition({ rect: { top: 750 }, height: 300, viewportHeight: 900 });
    assert.equal(belowFold, 0.5);
    const fullyVisible = computeScrollPosition({ rect: { top: 550 }, height: 300, viewportHeight: 900 });
    assert.equal(fullyVisible, 1);

    // restoreScroll is the inverse of computeScrollPosition
    const origDoc = globalThis.document;
    const origWin = globalThis.window;
    const origRaf = globalThis.requestAnimationFrame;
    const scrolledTo = [];
    const fakeProse = {
      offsetTop: 200,
      offsetHeight: 2000,
      getBoundingClientRect: () => ({ top: 200 - (scrolledTo.at(-1)?.top || 0) }),
    };
    globalThis.document = {
      querySelector: (sel) => (sel === '#prose' ? fakeProse : null),
      getElementById: () => null,
    };
    globalThis.window = {
      innerHeight: 900,
      scrollTo: (opts) => scrolledTo.push(opts),
    };
    globalThis.requestAnimationFrame = (cb) => { cb(); return 1; };
    try {
      const state = { scrollRestored: false, lastPosition: 0 };
      restoreScroll(state, 0.5);
      const expectedTarget = 200 + 0.5 * (2000 - 450) - 360;
      assert.equal(scrolledTo.at(-1).top, expectedTarget);
      const recomputed = computeScrollPosition({
        rect: { top: 200 - expectedTarget },
        height: 2000,
        viewportHeight: 900,
      });
      assert.ok(Math.abs(recomputed - 0.5) < 1e-9);
    } finally {
      globalThis.document = origDoc;
      globalThis.window = origWin;
      globalThis.requestAnimationFrame = origRaf;
    }
  });

  it('guards currentReaderProgress unload auto-completion with a 3-second minimum dwell since openedAt', async () => {
    const { currentReaderProgress, viewReader } = await import('../../packages/ui/static/js/views/reader.js');
    const origDoc = globalThis.document;
    const origWin = globalThis.window;
    const origFetch = globalThis.fetch;
    const origRaf = globalThis.requestAnimationFrame;
    const origDateNow = Date.now;

    let fakeNow = 1_000_000;
    Date.now = () => fakeNow;

    const fakeEl = () => ({
      hidden: false,
      className: '',
      innerHTML: '',
      textContent: '',
      dataset: {},
      style: {},
      offsetTop: 100,
      offsetHeight: 2000,
      classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
      setAttribute() {},
      removeAttribute() {},
      getAttribute() { return null; },
      addEventListener() {},
      removeEventListener() {},
      appendChild() {},
      querySelector() { return null; },
      querySelectorAll() { return []; },
      getBoundingClientRect: () => ({ top: -1500 }),
    });

    const elements = new Map([
      ['#view', fakeEl()],
      ['#reader-bar', fakeEl()],
      ['#prose', fakeEl()],
      ['#btn-done', fakeEl()],
      ['#btn-share', fakeEl()],
      ['#selection-bar', fakeEl()],
    ]);

    globalThis.document = {
      documentElement: { style: { setProperty() {} } },
      body: fakeEl(),
      getElementById: (id) => elements.get(`#${id}`) || null,
      querySelector: (sel) => elements.get(sel) || null,
      querySelectorAll: () => [],
      createElement: () => fakeEl(),
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = {
      innerHeight: 900,
      scrollY: 0,
      scrollTo() {},
      addEventListener() {},
      removeEventListener() {},
      getSelection: () => null,
    };
    globalThis.requestAnimationFrame = (cb) => { cb(); return 1; };
    globalThis.fetch = async (url) => {
      if (String(url).includes('/api/article/dwell-demo')) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => '' },
          text: async () => JSON.stringify({
            slug: 'dwell-demo',
            title: 'Dwell Demo',
            language_pair: 'en-es',
            blocks: [{ kind: 'p', spans: [{ lang: 'es', text: 'Hola mundo.' }] }],
            stats: { words: 2, target_ratio: 1 },
            progress: { position: 0 },
          }),
        };
      }
      return { ok: true, status: 200, headers: { get: () => '' }, text: async () => JSON.stringify({ entries: {} }) };
    };

    try {
      await viewReader('dwell-demo');
      // At 1 second after open, position is 1.0 but completed must be false
      fakeNow += 1000;
      const early = currentReaderProgress('dwell-demo');
      assert.equal(early.position, 1);
      assert.equal(early.completed, false);

      // At 3 seconds after open, completed becomes true
      fakeNow += 2000;
      const settled = currentReaderProgress('dwell-demo');
      assert.equal(settled.position, 1);
      assert.equal(settled.completed, true);
      await new Promise((resolve) => setTimeout(resolve, 25));
    } finally {
      Date.now = origDateNow;
      globalThis.document = origDoc;
      globalThis.window = origWin;
      globalThis.fetch = origFetch;
      globalThis.requestAnimationFrame = origRaf;
    }
  });

  it('dispatches reader shortcuts with typing, overlay, and playback guards', () => {
    const calls = [];
    const prefs = { shortcutsEnabled: true, readingMode: 'bilingual', glossMode: 'adaptive' };
    const handler = createReaderKeydownHandler({
      prefs,
      savePref: (k, v) => { prefs[k] = v; calls.push(['pref', k, v]); },
      toast: (msg) => calls.push(['toast', msg]),
      hasOpenOverlay: () => false,
      speechReader: { active: true, paused: false },
      toggleReading: () => calls.push(['toggleReading']),
      stepReading: (d) => calls.push(['stepReading', d]),
      stepReadRate: (d) => { calls.push(['stepReadRate', d]); return 1.1; },
      speak: (t) => calls.push(['speak', t]),
      extractSelectionPlainText: () => '',
      baseName: () => 'English',
      targetName: () => 'Spanish',
    });

    const mkEvent = (key, extra = {}) => ({
      key,
      ctrlKey: false,
      metaKey: false,
      altKey: false,
      target: { tagName: 'DIV', isContentEditable: false },
      preventDefault: () => calls.push(['preventDefault', key]),
      ...extra,
    });

    handler(mkEvent('r'));
    handler(mkEvent('g'));
    handler(mkEvent('f'));
    handler(mkEvent('['));
    handler(mkEvent('+'));
    handler(mkEvent('r', { target: { tagName: 'INPUT', isContentEditable: false } }));

    assert.equal(calls.filter(([c]) => c === 'toggleReading').length, 1);
    assert.deepEqual(prefs.glossMode, 'all');
    assert.deepEqual(prefs.readingMode, 'fade');
    assert.ok(calls.some(([c, v]) => c === 'stepReading' && v === -1));
    assert.ok(calls.some(([c, v]) => c === 'stepReadRate' && v === 1));
  });

  it('allows speed shortcuts during loading while keeping sentence-step keys gated to active/paused', () => {
    const calls = [];
    const readerStub = { state: 'loading', active: false, loading: true, paused: false };
    const handler = createReaderKeydownHandler({
      prefs: { shortcutsEnabled: true, readingMode: 'bilingual', glossMode: 'adaptive' },
      toast: (msg) => calls.push(['toast', msg]),
      hasOpenOverlay: () => false,
      speechReader: readerStub,
      stepReading: (d) => calls.push(['stepReading', d]),
      stepReadRate: (d) => { calls.push(['stepReadRate', d]); return d > 0 ? 1.2 : 0.9; },
    });

    const mkEvent = (key) => ({
      key,
      ctrlKey: false,
      metaKey: false,
      altKey: false,
      target: { tagName: 'DIV', isContentEditable: false },
      preventDefault: () => calls.push(['preventDefault', key]),
    });

    // During loading: speed keys work, sentence-step keys are ignored
    handler(mkEvent('['));
    handler(mkEvent(']'));
    handler(mkEvent('='));
    handler(mkEvent('-'));
    assert.equal(calls.some(([c]) => c === 'stepReading'), false);
    assert.deepEqual(
      calls.filter(([c]) => c === 'stepReadRate'),
      [['stepReadRate', 1], ['stepReadRate', -1]],
    );

    // During idle: neither sentence-step nor speed keys fire
    calls.length = 0;
    Object.assign(readerStub, { state: 'idle', active: false, loading: false, paused: false });
    handler(mkEvent('['));
    handler(mkEvent('='));
    assert.equal(calls.length, 0);

    // Plain stub without state getter still works via loading flag fallback
    const plainCalls = [];
    const plainHandler = createReaderKeydownHandler({
      prefs: { shortcutsEnabled: true },
      toast: (msg) => plainCalls.push(['toast', msg]),
      hasOpenOverlay: () => false,
      speechReader: { active: false, loading: true, paused: false },
      stepReading: (d) => plainCalls.push(['stepReading', d]),
      stepReadRate: (d) => { plainCalls.push(['stepReadRate', d]); return 1.2; },
    });
    plainHandler(mkEvent('+'));
    plainHandler(mkEvent(']'));
    assert.equal(plainCalls.some(([c]) => c === 'stepReading'), false);
    assert.equal(plainCalls.some(([c, v]) => c === 'stepReadRate' && v === 1), true);
  });
});

describe('views/library sub-modules', () => {
  const sampleArticles = [
    {
      slug: 'a',
      title: 'Alpha Story',
      author: 'Ana',
      shelf: 'Starter',
      level: 'B1',
      stats: { words: 600, target_ratio: 0.3 },
      coverage: { text: { token_ratio: 0.4, types: 10 } },
      progress: { position: 0, completed: false },
    },
    {
      slug: 'b',
      title: 'Beta Essay',
      author: 'Beto',
      shelf: 'Starter',
      level: 'A2',
      stats: { words: 300, target_ratio: 0.15 },
      coverage: { text: { token_ratio: 0.85, types: 10 } },
      progress: { position: 0.45, completed: false, last_opened_at: '2026-02-01T10:00:00Z' },
    },
    {
      slug: 'c',
      title: 'Gamma Poem',
      author: 'Carla',
      shelf: 'Advanced',
      level: 'C1',
      stats: { words: 900, target_ratio: 0.7 },
      coverage: { text: { token_ratio: 0.9, types: 10 } },
      progress: { position: 1, completed: true, completed_at: '2026-03-01T10:00:00Z' },
    },
  ];

  it('filters, searches, counts, sorts, and picks next lesson accurately', () => {
    assert.equal(articleMatchesFilter(sampleArticles[0], 'unread'), true);
    assert.equal(articleMatchesFilter(sampleArticles[1], 'reading'), true);
    assert.equal(articleMatchesFilter(sampleArticles[2], 'finished'), true);
    assert.equal(articleMatchesQuery(sampleArticles[1], 'beto'), true);
    assert.equal(articleMatchesQuery(sampleArticles[1], 'gamma'), false);

    assert.deepEqual(countFilterMatches(sampleArticles), {
      all: 3,
      unread: 1,
      reading: 1,
      finished: 1,
    });
    assert.equal(nextLesson(sampleArticles).slug, 'b');
    assert.deepEqual(sortArticles(sampleArticles, 'shortest').map((a) => a.slug), ['b', 'a', 'c']);
    assert.deepEqual(sortArticles(sampleArticles, 'level').map((a) => a.slug), ['b', 'a', 'c']);
    assert.deepEqual(sortArticles(sampleArticles, 'known').map((a) => a.slug), ['c', 'b', 'a']);
  });

  it('sorts CEFR, JLPT, TOPIK, and HSK lessons accurately from beginner to advanced', () => {
    const mk = (slug, level) => ({ slug, level, stats: { words: 200, target_ratio: 0.3 } });

    const jlpt = [mk('n1', 'N1'), mk('n5', 'N5'), mk('n3', ' n3 '), mk('n2', 'N2'), mk('n4', 'N4')];
    assert.deepEqual(sortArticles(jlpt, 'level').map((a) => a.slug), ['n5', 'n4', 'n3', 'n2', 'n1']);

    const topik = [
      mk('t6', 'TOPIK II-6'),
      mk('t1', 'TOPIK I-1'),
      mk('t4', 'topik  ii-4'),
      mk('t2', 'TOPIK I-2'),
      mk('t5', 'TOPIK II-5'),
      mk('t3', 'TOPIK II 3'),
    ];
    assert.deepEqual(sortArticles(topik, 'level').map((a) => a.slug), ['t1', 't2', 't3', 't4', 't5', 't6']);

    const hsk = [
      mk('h6', 'HSK 6'),
      mk('h2', 'hsk2'),
      mk('h1', 'HSK 1'),
      mk('h5', 'HSK 5'),
      mk('h4', 'HSK  4'),
      mk('h3', 'HSK 3'),
    ];
    assert.deepEqual(sortArticles(hsk, 'level').map((a) => a.slug), ['h1', 'h2', 'h3', 'h4', 'h5', 'h6']);

    const cefr = [
      mk('unk', 'Unknown'),
      mk('c2', 'C2'),
      mk('a1', 'A1'),
      mk('b2', 'B2'),
      mk('none', null),
      mk('a2', 'A2'),
      mk('c1', 'C1'),
      mk('b1', 'B1'),
    ];
    assert.deepEqual(
      sortArticles(cefr, 'level').map((a) => a.slug),
      ['a1', 'a2', 'b1', 'b2', 'c1', 'c2', 'unk', 'none'],
    );
  });

  it('renders empty and sorted shelf templates', () => {
    const emptySearch = libraryShelvesHtml([], 'xyz', 'recommended', 'all');
    assert.ok(emptySearch.includes('library-search-clear'));
    const sorted = libraryShelvesHtml(sampleArticles, '', 'shortest', 'all');
    assert.ok(sorted.includes('Sorted by Shortest'));
    assert.ok(sorted.includes('data-slug="b"'));
  });

  it('caches folded article haystacks including URL host and folds query once in filterArticles', async () => {
    const {
      articleSearchHaystack,
      filterArticles,
    } = await import('../../packages/ui/static/js/views/library/query.js');
    const article = {
      slug: 'cafe',
      title: 'Café en París',
      author: 'Inés',
      preview: 'Un texto breve',
      level: 'A2',
      shelf: 'Starter',
      url: 'https://www.example.org/story',
      progress: { position: 0, completed: false },
    };
    const first = articleSearchHaystack(article);
    const second = articleSearchHaystack(article);
    assert.equal(first, second);
    assert.ok(first.includes('cafe en paris'));
    assert.ok(first.includes('example.org'));

    const matched = filterArticles([article], 'all', 'EXAMPLE.ORG');
    assert.deepEqual(matched.map((a) => a.slug), ['cafe']);
    assert.deepEqual(filterArticles([article], 'all', 'nomatch'), []);
  });

  it('removes circular #/library link when candidate is null and renders pair-aware presets for zero-starter pairs', async () => {
    const {
      emptyLibraryHtml,
      onboardingStripHtml,
    } = await import('../../packages/ui/static/js/views/library/templates.js');
    const {
      isZeroStarterPair,
      recommendedStarterPairId,
      starterPresetsForPair,
    } = await import('../../packages/ui/static/js/views/library/starter-presets.js');
    const { hydrateLanguage } = await import('../../packages/ui/static/js/lib/language.js');

    const esPresets = [
      { id: 'es-a1-cafe', level: 'A1', title: 'Café de mañana', summary: 'Escena corta.', text: 'Esta mañana entré en la panadería.' },
      { id: 'es-a2-estacion', level: 'A2', title: 'Estación de tren', summary: 'Lectura breve.', text: 'El tren llegó tarde bajo la lluvia.' },
      { id: 'es-b1-mercado', level: 'B1', title: 'Mercados locales', summary: 'Ensayo corto.', text: 'Los mercados de barrio conectan vecinos.' },
    ];
    hydrateLanguage({
      active: 'es-en',
      pairs: [
        { id: 'es-en', base: { code: 'es', name: 'Spanish', starter_presets: esPresets }, target: { code: 'en', name: 'English' } },
        { id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
      ],
    });

    assert.equal(isZeroStarterPair(undefined, { starterPairs: ['en-es'] }), true);
    assert.equal(recommendedStarterPairId(undefined, { starterPairs: ['en-es'] }), 'en-es');
    const presets = starterPresetsForPair();
    assert.equal(presets.length, 3);
    assert.deepEqual(presets.map((p) => p.level), ['A1', 'A2', 'B1']);

    const stripNull = onboardingStripHtml(null);
    assert.ok(!stripNull.includes('href="#/library"'), 'onboardingStripHtml(null) must not emit circular #/library link');
    assert.ok(stripNull.includes('Weave your first English lesson'));

    const stripWithCandidate = onboardingStripHtml({ slug: 'alpha' });
    assert.ok(stripWithCandidate.includes('href="#/read/alpha"'));

    const emptyHtml = emptyLibraryHtml({ words: 0, articles: [], starterPairs: ['en-es'] });
    assert.ok(emptyHtml.includes('data-zero-starter="1"'));
    assert.ok(emptyHtml.includes('data-starter-preset="es-a1-cafe"'));
    assert.ok(emptyHtml.includes('data-starter-level="B1"'));
    assert.ok(emptyHtml.includes('id="empty-connect-ai"'));
    assert.ok(emptyHtml.includes('data-switch-starter-pair="en-es"'));
    assert.ok(!emptyHtml.includes('href="#/library"'));
    assert.ok(emptyHtml.includes('<span class="meta" style="margin-bottom:6px">'));
    const presetButtons = emptyHtml.match(/<button[^>]*data-starter-preset=[\s\S]*?<\/button>/g) || [];
    assert.equal(presetButtons.length, 3);
    for (const btnHtml of presetButtons) {
      assert.doesNotMatch(btnHtml, /<div\b/i, 'starter preset <button> must not contain block <div> descendants');
    }
  });

  it('serves dynamic backend-provided starter presets for any registered base language without hardcoded maps', async () => {
    const { starterPresetsForPair } = await import('../../packages/ui/static/js/views/library/starter-presets.js');
    const backendPresets = {
      it: [
        { id: 'it-a1', level: 'A1', title: 'Il forno', summary: 'Breve.', text: 'La mattina al forno.' },
        { id: 'it-a2', level: 'A2', title: 'La stazione', summary: 'Breve.', text: 'Il treno arriva in stazione.' },
        { id: 'it-b1', level: 'B1', title: 'I mercati', summary: 'Breve.', text: 'I mercati rionali del quartiere.' },
      ],
      pl: [
        { id: 'pl-a1', level: 'A1', title: 'Poranna kawa', summary: 'Krótki tekst.', text: 'Rano piję ciepłą kawę.' },
      ],
    };
    const itPresets = starterPresetsForPair(
      { id: 'it-ja', base: { code: 'it', name: 'Italian' }, target: { code: 'ja', name: 'Japanese' } },
      { starterPresets: backendPresets },
    );
    assert.equal(itPresets.length, 3);
    assert.deepEqual(itPresets.map((p) => p.level), ['A1', 'A2', 'B1']);

    const plPresets = starterPresetsForPair(
      { id: 'pl-en', base: { code: 'pl', name: 'Polish' }, target: { code: 'en', name: 'English' } },
      { starterPresets: backendPresets },
    );
    assert.equal(plPresets.length, 1);
    assert.equal(plPresets[0].id, 'pl-a1');

    const fallbackPresets = starterPresetsForPair(
      { id: 'xx-yy', base: { code: 'xx', name: 'Unknown' }, target: { code: 'yy', name: 'Target' } },
      { starterPresets: {} },
    );
    assert.equal(fallbackPresets.length, 3);
    assert.equal(fallbackPresets[0].id, 'xx-a1-morning');
  });

  it('renders shared vocab and reading progress bars consistently across articleCard and featuredLessonHtml', async () => {
    const { articleCard, featuredLessonHtml } = await import('../../packages/ui/static/js/views/library/templates.js');
    const { hydrateLanguage } = await import('../../packages/ui/static/js/lib/language.js');

    hydrateLanguage({
      active: 'en-es',
      pairs: [
        { id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
      ],
    });

    const startedArticle = {
      slug: 'started-story',
      title: 'Café & Rain',
      author: 'Ana',
      preview: 'A short preview.',
      level: 'A2',
      stats: { words: 240, target_ratio: 0.35 },
      coverage: {
        band: 'comfort',
        advice: 'Comfortable read for your deck.',
        text: { types: 12, token_ratio: 1.05 },
      },
      progress: { position: 0.42, completed: false },
    };

    const startedCard = articleCard(startedArticle);
    assert.ok(!startedCard.includes('role="progressbar"'), 'articleCard link must not nest role="progressbar"');
    assert.ok(startedCard.includes('<div class="bar thin band-comfort" aria-hidden="true" title="105% of the Spanish words in this article are already in your deck"><i style="width:100%" aria-hidden="true"></i></div>'));
    assert.ok(startedCard.includes('<div class="bar thin" aria-hidden="true" title="Where you left off"><i style="width:42%" aria-hidden="true"></i></div><span class="sr-only">Reading progress: 42%</span>'));
    assert.ok(startedCard.includes('105% of Spanish known'));

    const startedFeatured = featuredLessonHtml(startedArticle, false);
    const coverLink = startedFeatured.match(/<a class="cover"[\s\S]*?<\/a>/)?.[0] || '';
    assert.ok(coverLink.length > 0);
    assert.ok(!coverLink.includes('role="progressbar"'), 'featuredLessonHtml cover link must not nest role="progressbar"');
    assert.ok(coverLink.includes('<span class="bar" aria-hidden="true" title="Where you left off"><i style="width:42%" aria-hidden="true"></i></span><span class="sr-only">Reading progress: 42%</span>'));
    assert.ok(startedFeatured.includes('<span class="bar band-comfort" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="100" aria-label="Spanish vocabulary known for Café &amp; Rain" title="Comfortable read for your deck."><i style="width:100%" aria-hidden="true"></i></span>'));

    const completedArticle = {
      ...startedArticle,
      slug: 'completed-story',
      coverage: {
        band: 'stretch',
        advice: 'Good stretch lesson.',
        text: { types: 10, token_ratio: 0.64 },
      },
      progress: { position: 0.95, completed: true },
    };

    const completedCard = articleCard(completedArticle);
    assert.ok(completedCard.includes('<span class="complete-tick">Read</span>'));
    assert.ok(completedCard.includes('class="bar thin band-stretch"'));
    assert.ok(!completedCard.includes('Reading progress:'));

    const completedFeatured = featuredLessonHtml(completedArticle, true);
    assert.ok(completedFeatured.includes('<span class="complete-tick">Read</span>'));
    assert.ok(completedFeatured.includes('class="bar band-stretch"'));
    assert.ok(!completedFeatured.includes('Reading progress:'));

    const zeroDeckArticle = {
      slug: 'zero-deck-story',
      title: 'Fresh Start',
      stats: { words: 120, target_ratio: 0.2 },
      coverage: { band: 'immersion', text: { types: 0, token_ratio: 0 } },
      progress: { position: 0.02, completed: false },
    };

    const zeroDeckCard = articleCard(zeroDeckArticle);
    assert.ok(!zeroDeckCard.includes('role="progressbar"'));

    const zeroDeckFeatured = featuredLessonHtml(zeroDeckArticle, false);
    assert.ok(!zeroDeckFeatured.includes('role="progressbar"'));
  });

  it('preserves focus on empty-library starter preset and no-AI fallback buttons across background refreshes', async () => {
    const {
      captureLibraryFocus,
      restoreLibraryFocus,
    } = await import('../../packages/ui/static/js/views/library/focus.js');

    const origDoc = globalThis.document;
    const mkBtn = (dataset = {}, attrs = {}) => {
      const btn = {
        id: '',
        dataset,
        isConnected: true,
        focusedCount: 0,
        focus() { this.focusedCount += 1; },
        hasAttribute(name) { return Object.prototype.hasOwnProperty.call(attrs, name); },
        getAttribute(name) { return attrs[name] ?? null; },
        closest() { return null; },
      };
      return btn;
    };

    const presetA = mkBtn({ starterPreset: 'en-a1-cafe' });
    const presetB = mkBtn({ starterPreset: 'en-a2-train' });
    const shareFallback = mkBtn({ emptyShareFallback: '1' }, { 'data-empty-share-fallback': '1' });
    const switchPair = mkBtn({ switchStarterPair: 'en-es' });
    const heading = mkBtn();
    const allButtons = [presetA, presetB, shareFallback, switchPair];

    const view = {
      contains: (el) => allButtons.includes(el) || el === heading,
      querySelector: (sel) => {
        if (sel === '[data-empty-share-fallback]') return shareFallback;
        if (sel === '[data-switch-starter-pair]') return switchPair;
        if (sel === '.empty h1, .empty h2') return heading;
        return null;
      },
      querySelectorAll: (sel) => {
        if (sel === '[data-starter-preset]') return [presetA, presetB];
        if (sel === '[data-switch-starter-pair]') return [switchPair];
        return [];
      },
      focus() {},
    };

    globalThis.document = {
      activeElement: null,
      getElementById: () => null,
      querySelector: () => null,
    };

    try {
      for (const target of [presetB, shareFallback, switchPair]) {
        globalThis.document.activeElement = target;
        const saved = captureLibraryFocus(view);
        assert.ok(saved, 'captureLibraryFocus must capture empty-library action button');
        const before = target.focusedCount;
        restoreLibraryFocus(view, saved, null);
        assert.equal(target.focusedCount, before + 1, 'restoreLibraryFocus must restore focus to button');
        assert.equal(heading.focusedCount, 0, 'heading must not steal focus on background refresh');
      }
    } finally {
      globalThis.document = origDoc;
    }
  });
});

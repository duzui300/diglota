import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';

import {
  activeReadingAids,
  ensureLanguagePairDetails,
  foldForCompare,
  getLanguagePair,
  hasFullLanguagePairMetadata,
  hydrateLanguage,
  isTargetLang,
  isTargetStopword,
  isWordSpaced,
  minStemLength,
  minWordLength,
  pickVoiceFor,
  proseDirection,
  resetFullProfileCache,
  resolveLanguagePair,
  selectionTarget,
  setVoiceOverride,
  splitSentencePieces,
  stemWord,
  targetCode,
  targetDirAttr,
  targetLangAttr,
  targetName,
  ttsLangFor,
  ttsProfile,
} from '../../packages/ui/static/js/lib/language.js';
import {
  clearPrefetchCache,
  fetchTtsAudioUrl,
  getSpeechPair,
  setSpeechPair,
  utteranceFor,
} from '../../packages/ui/static/js/lib/speech-engine.js';
import {
  ensureGlossary,
  invalidateGlossary,
  localEntry,
  preloadArticleGlossary,
} from '../../packages/ui/static/js/lib/glossary-cache.js';
import {
  hydrateInlineIpaCues,
  quickSaveWord,
  renderSentence,
} from '../../packages/ui/static/js/views/reader.js';
import {
  isSpanMature,
  normalizeKnownStages,
  wordMastery,
} from '../../packages/ui/static/js/views/reader/vocab-actions.js';
import {
  acceptShared,
  buildShareTeachesHtml,
  downloadShare,
  shareReport,
} from '../../packages/ui/static/js/modals/share-modal.js';
import { doOfflineDiglotImport } from '../../packages/ui/static/js/modals/import-file.js';

const EN_PROFILE = {
  code: 'en',
  name: 'English',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  tts_locales: ['en-US'],
  tts_rate: 1.0,
  stopwords: ['the', 'and'],
};

const ES_PROFILE = {
  code: 'es',
  name: 'Spanish',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  tts_locales: ['es-ES'],
  tts_rate: 0.92,
  stopwords: ['el', 'la'],
};

const FR_PROFILE = {
  code: 'fr',
  name: 'French',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  tts_locales: ['fr-FR'],
  tts_rate: 0.94,
  stopwords: ['le', 'la'],
};

const AR_PROFILE = {
  code: 'ar',
  name: 'Arabic',
  script: 'arabic',
  direction: 'rtl',
  word_spaced: true,
  tts_locales: ['ar-SA'],
  tts_rate: 0.88,
  stopwords: ['في'],
};

const EN_ES = { id: 'en-es', base: EN_PROFILE, target: ES_PROFILE };
const EN_FR = { id: 'en-fr', base: EN_PROFILE, target: FR_PROFILE };
const EN_AR = { id: 'en-ar', base: EN_PROFILE, target: AR_PROFILE };

function seedLanguages() {
  hydrateLanguage({
    active: 'en-es',
    pairs: [EN_ES, EN_FR],
    profiles: [EN_PROFILE, ES_PROFILE, FR_PROFILE, AR_PROFILE],
  });
}

describe('language.js pair-parameterized helpers', () => {
  beforeEach(() => {
    seedLanguages();
    setSpeechPair(null);
  });

  it('keeps zero-argument calls backward-compatible with activePair', () => {
    assert.equal(getLanguagePair().id, 'en-es');
    assert.equal(targetCode(), 'es');
    assert.equal(targetName(), 'Spanish');
    assert.equal(targetLangAttr(), 'lang="es"');
    assert.equal(targetDirAttr(), '');
    assert.equal(proseDirection('target'), 'ltr');
    assert.equal(isTargetLang('es'), true);
    assert.equal(isTargetLang('fr'), false);
    assert.equal(ttsProfile('target').code, 'es');
    assert.equal(ttsProfile('base').code, 'en');
  });

  it('evaluates explicit pair overrides for LTR and RTL pairs without mutating activePair', () => {
    const arPair = resolveLanguagePair('en-ar');
    assert.equal(arPair.id, 'en-ar');
    assert.equal(arPair.target.direction, 'rtl');

    assert.equal(targetCode(EN_FR), 'fr');
    assert.equal(targetName(EN_FR), 'French');
    assert.equal(targetLangAttr(EN_FR), 'lang="fr"');
    assert.equal(targetDirAttr(EN_FR), '');
    assert.equal(isTargetLang('fr', EN_FR), true);
    assert.equal(isTargetLang('es', EN_FR), false);
    assert.equal(ttsProfile('target', EN_FR).code, 'fr');

    assert.equal(targetCode(arPair), 'ar');
    assert.equal(targetName(arPair), 'Arabic');
    assert.equal(targetLangAttr(arPair), 'lang="ar"');
    assert.equal(targetDirAttr(arPair), ' dir="rtl"');
    assert.equal(proseDirection('bilingual', arPair), 'ltr');
    assert.equal(proseDirection('target', arPair), 'rtl');
    assert.equal(isTargetLang('ar', arPair), true);
    assert.equal(ttsProfile('target', arPair).code, 'ar');

    // Global activePair must remain untouched.
    assert.equal(getLanguagePair().id, 'en-es');
    assert.equal(targetCode(), 'es');
  });
});

describe('cross-pair renderSentence and TTS scoping', () => {
  const origWindow = globalThis.window;
  const origUtterance = globalThis.SpeechSynthesisUtterance;

  beforeEach(() => {
    seedLanguages();
    setSpeechPair(null);
  });

  afterEach(() => {
    setSpeechPair(null);
    if (origWindow === undefined) delete globalThis.window;
    else globalThis.window = origWindow;
    if (origUtterance === undefined) delete globalThis.SpeechSynthesisUtterance;
    else globalThis.SpeechSynthesisUtterance = origUtterance;
  });

  it('renders clickable .w spans, glosses, and lang/dir attributes for cross-pair French and Arabic sentences', () => {
    const frRuns = [
      { span: { lang: 'en', text: 'The art becomes ' }, text: 'The art becomes ', offset: 0, endsSpan: true },
      { span: { lang: 'fr', text: 'plus personnel', target: true, gloss: 'more personal' }, text: 'plus personnel', offset: 0, endsSpan: true },
    ];
    const frHtml = renderSentence(frRuns, null, new Set(), EN_FR);
    assert.ok(frHtml.includes('<bdi class="es target" lang="fr" dir="ltr">'));
    assert.ok(frHtml.includes('class="w" data-word="plus"'));
    assert.ok(frHtml.includes('class="w" data-word="personnel"'));
    assert.ok(frHtml.includes('<span class="gloss-text">more personal</span>'));
    assert.equal(getLanguagePair().id, 'en-es');

    const arPair = resolveLanguagePair('en-ar');
    const arRuns = [
      { span: { lang: 'en', text: 'Hello ' }, text: 'Hello ', offset: 0, endsSpan: true },
      { span: { lang: 'ar', text: 'مرحبا', target: true, gloss: 'hello' }, text: 'مرحبا', offset: 0, endsSpan: true },
    ];
    const arHtml = renderSentence(arRuns, null, new Set(), arPair);
    assert.ok(arHtml.includes('<bdi class="es target" lang="ar" dir="rtl">'));
    assert.ok(arHtml.includes('class="w" data-word="مرحبا"'));
    assert.ok(arHtml.includes('<span class="gloss-text">hello</span>'));
    assert.equal(getLanguagePair().id, 'en-es');
  });

  it('selects cross-pair TTS voice profile via setSpeechPair without mutating activePair', () => {
    const voices = [
      { name: 'Spanish Local', voiceURI: 'es-local', lang: 'es-ES', localService: true },
      { name: 'French Local', voiceURI: 'fr-local', lang: 'fr-FR', localService: true },
      { name: 'Arabic Local', voiceURI: 'ar-local', lang: 'ar-SA', localService: true },
      { name: 'English Local', voiceURI: 'en-local', lang: 'en-US', localService: true },
    ];
    globalThis.SpeechSynthesisUtterance = class MockUtterance {
      constructor(text) {
        this.text = text;
        this.lang = '';
        this.voice = null;
        this.rate = 1;
      }
    };
    globalThis.window = {
      speechSynthesis: {
        getVoices: () => voices,
      },
    };

    assert.equal(pickVoiceFor(voices, 'target', '', EN_FR)?.name, 'French Local');
    assert.equal(ttsLangFor('target', null, EN_AR), 'ar-SA');

    setSpeechPair(EN_FR);
    assert.equal(getSpeechPair().id, 'en-fr');
    assert.equal(getLanguagePair().id, 'en-es');
    const frUtt = utteranceFor('Bonjour', 'target');
    assert.equal(frUtt.voice?.name, 'French Local');
    assert.equal(frUtt.lang, 'fr-FR');

    setSpeechPair(EN_AR);
    const arUtt = utteranceFor('مرحبا', 'target');
    assert.equal(arUtt.voice?.name, 'Arabic Local');
    assert.equal(arUtt.lang, 'ar-SA');
    assert.equal(getLanguagePair().id, 'en-es');

    setSpeechPair(null);
    const esUtt = utteranceFor('Hola', 'target');
    assert.equal(esUtt.voice?.name, 'Spanish Local');
    assert.equal(esUtt.lang, 'es-ES');
  });
});

describe('share-modal.js preview chips, export hardening, and sibling button disabling', () => {
  const origDocument = globalThis.document;
  const origFetch = globalThis.fetch;
  const origURL = globalThis.URL;
  const origLocation = globalThis.location;

  beforeEach(() => {
    seedLanguages();
  });

  afterEach(() => {
    if (origDocument === undefined) delete globalThis.document;
    else globalThis.document = origDocument;
    if (origFetch === undefined) delete globalThis.fetch;
    else globalThis.fetch = origFetch;
    if (origURL === undefined) delete globalThis.URL;
    else globalThis.URL = origURL;
    if (origLocation === undefined) delete globalThis.location;
    else globalThis.location = origLocation;
  });

  it('emits lesson target lang and dir="rtl" in share preview chips', () => {
    const frHtml = buildShareTeachesHtml([{ es: 'bonjour', en: 'hello' }], EN_FR);
    assert.ok(frHtml.includes('<span lang="fr" dir="ltr">bonjour</span>'));
    assert.ok(!frHtml.includes('dir="rtl"'));

    const arHtml = buildShareTeachesHtml([{ es: 'مرحبا', en: 'hello' }], EN_AR);
    assert.ok(arHtml.includes('<span lang="ar" dir="rtl">مرحبا</span>'));

    const reportHtml = shareReport({
      ok: true,
      title: 'Arabic Lesson',
      language_pair: 'en-ar',
      stats: { words: 120, paragraphs: 2, target_ratio: 0.3 },
      teaches: [{ es: 'كتاب', en: 'book' }],
    });
    assert.ok(reportHtml.includes('<span lang="ar" dir="rtl">كتاب</span>'));
  });

  it('downloadShare triggers blob download with response filename on success and shows error toast on failure', async () => {
    const createdLinks = [];
    const toasts = [];
    const toastHost = {
      append(el) {
        toasts.push({ text: el.textContent, className: el.className });
        return el;
      },
    };
    const liveEl = { textContent: '', setAttribute() {} };
    globalThis.document = {
      getElementById() { return liveEl; },
      querySelector(sel) {
        if (sel === '#toasts') return toastHost;
        return null;
      },
      createElement(tag) {
        const el = {
          tagName: tag.toUpperCase(),
          className: '',
          textContent: '',
          href: '',
          download: '',
          clicked: false,
          removed: false,
          setAttribute() {},
          click() { this.clicked = true; },
          remove() { this.removed = true; },
        };
        if (tag === 'a') createdLinks.push(el);
        return el;
      },
      body: {
        appendChild() {},
      },
    };
    const origCreateObjectURL = URL.createObjectURL;
    const origRevokeObjectURL = URL.revokeObjectURL;
    URL.createObjectURL = () => 'blob:mock-export';
    URL.revokeObjectURL = () => {};

    try {
      // Failure response must toast an error and NOT trigger download or success toast.
      globalThis.fetch = async () => ({
        ok: false,
        status: 404,
        statusText: 'Not Found',
        json: async () => ({ detail: 'Article not found' }),
      });
      const failed = await downloadShare('missing-slug');
      assert.equal(failed, false);
      assert.equal(createdLinks.length, 0);
      assert.equal(toasts.length, 1);
      assert.equal(toasts[0].text, 'Article not found');
      assert.ok(toasts[0].className.includes('err'));

      // Success response must download blob using Content-Disposition filename.
      globalThis.fetch = async () => ({
        ok: true,
        status: 200,
        headers: new Headers({ 'Content-Disposition': 'attachment; filename="my-lesson-abc123.md"' }),
        blob: async () => new Blob(['# Lesson'], { type: 'text/markdown' }),
      });
      const ok = await downloadShare('my-lesson');
      assert.equal(ok, true);
      assert.equal(createdLinks.length, 1);
      assert.equal(createdLinks[0].href, 'blob:mock-export');
      assert.equal(createdLinks[0].download, 'my-lesson-abc123.md');
      assert.equal(createdLinks[0].clicked, true);
      assert.equal(createdLinks[0].removed, true);
      assert.equal(toasts[1].text, 'Exported lesson as .md');
    } finally {
      URL.createObjectURL = origCreateObjectURL;
      URL.revokeObjectURL = origRevokeObjectURL;
    }
  });

  it('marks all sibling buttons aria-disabled and aria-busy during in-flight POST in acceptShared and clears them on error', async () => {
    const makeBtn = (id) => {
      const attrs = new Map();
      return {
        id,
        disabled: false,
        closest: () => null,
        setAttribute(k, v) { attrs.set(k, String(v)); },
        getAttribute(k) { return attrs.get(k) ?? null; },
        removeAttribute(k) { attrs.delete(k); },
      };
    };
    const btnSwitch = makeBtn('share-accept-switch');
    const btnDirect = makeBtn('share-accept');
    const toasts = [];
    const toastHost = {
      append(el) {
        toasts.push({ text: el.textContent, className: el.className });
        return el;
      },
    };
    const liveEl = { textContent: '', setAttribute() {} };
    globalThis.document = {
      getElementById() { return liveEl; },
      querySelector(sel) {
        if (sel === '#share-accept-switch') return btnSwitch;
        if (sel === '#share-accept') return btnDirect;
        if (sel === '#toasts') return toastHost;
        return null;
      },
      createElement() {
        return { className: '', textContent: '', setAttribute() {}, remove() {} };
      },
      body: { appendChild() {} },
    };

    let fetchCalls = 0;
    let rejectPost;
    globalThis.fetch = () => {
      fetchCalls += 1;
      return new Promise((_, reject) => { rejectPost = reject; });
    };

    const pending = acceptShared('# Lesson', { button: btnDirect });
    assert.equal(btnDirect.disabled, false);
    assert.equal(btnSwitch.disabled, false);
    assert.equal(btnDirect.getAttribute('aria-disabled'), 'true');
    assert.equal(btnDirect.getAttribute('aria-busy'), 'true');
    assert.equal(btnSwitch.getAttribute('aria-disabled'), 'true');
    assert.equal(btnSwitch.getAttribute('aria-busy'), 'true');

    // Duplicate activation while busy must be ignored
    await acceptShared('# Lesson', { button: btnSwitch });
    assert.equal(fetchCalls, 1);

    rejectPost(new Error('Network down'));
    await pending;

    assert.equal(btnDirect.disabled, false);
    assert.equal(btnSwitch.disabled, false);
    assert.equal(btnDirect.getAttribute('aria-disabled'), null);
    assert.equal(btnDirect.getAttribute('aria-busy'), null);
    assert.equal(btnSwitch.getAttribute('aria-disabled'), null);
    assert.equal(btnSwitch.getAttribute('aria-busy'), null);
    assert.ok(toasts.some((t) => t.className.includes('err')));
  });

  it('marks all sibling buttons aria-disabled and aria-busy during in-flight POST in doOfflineDiglotImport and clears them on error', async () => {
    const makeBtn = (id, textContent) => {
      const attrs = new Map();
      return {
        id,
        disabled: false,
        textContent,
        innerHTML: '',
        closest: () => null,
        setAttribute(k, v) { attrs.set(k, String(v)); },
        getAttribute(k) { return attrs.get(k) ?? null; },
        removeAttribute(k) { attrs.delete(k); },
      };
    };
    const btnSwitch = makeBtn('import-diglot-switch', 'Import & switch');
    const btnDirect = makeBtn('import-diglot-direct', 'Import only');
    const toastHost = { append() {} };
    const liveEl = { textContent: '', setAttribute() {} };
    globalThis.document = {
      getElementById() { return liveEl; },
      querySelector(sel) {
        if (sel === '#import-diglot-switch') return btnSwitch;
        if (sel === '#import-diglot-direct') return btnDirect;
        if (sel === '#toasts') return toastHost;
        return null;
      },
      createElement() {
        return { className: '', textContent: '', setAttribute() {}, remove() {} };
      },
      body: { appendChild() {} },
    };

    let fetchCalls = 0;
    let rejectPost;
    globalThis.fetch = () => {
      fetchCalls += 1;
      return new Promise((_, reject) => { rejectPost = reject; });
    };

    const pending = doOfflineDiglotImport(btnDirect, '# Lesson', { switchPair: false, lessonPairId: 'en-fr' });
    assert.equal(btnDirect.disabled, false);
    assert.equal(btnSwitch.disabled, false);
    assert.equal(btnDirect.getAttribute('aria-disabled'), 'true');
    assert.equal(btnDirect.getAttribute('aria-busy'), 'true');
    assert.equal(btnSwitch.getAttribute('aria-disabled'), 'true');
    assert.equal(btnSwitch.getAttribute('aria-busy'), 'true');

    // Duplicate activation while busy must be ignored
    await doOfflineDiglotImport(btnSwitch, '# Lesson', { switchPair: true, lessonPairId: 'en-fr' });
    assert.equal(fetchCalls, 1);

    rejectPost(new Error('Import failed'));
    await pending;

    assert.equal(btnDirect.disabled, false);
    assert.equal(btnSwitch.disabled, false);
    assert.equal(btnDirect.getAttribute('aria-disabled'), null);
    assert.equal(btnDirect.getAttribute('aria-busy'), null);
    assert.equal(btnSwitch.getAttribute('aria-disabled'), null);
    assert.equal(btnSwitch.getAttribute('aria-busy'), null);
    assert.equal(btnDirect.textContent, 'Import only');
  });

  it('explainPassage and selection-bar stream helpers forward article slug and pair', async () => {
    const { explainPassage } = await import('../../packages/ui/static/js/components/lookup-popover.js');
    const {
      streamSelectionExplain,
      streamSelectionTranslate,
      wireSelectionBar,
    } = await import('../../packages/ui/static/js/components/selection-bar.js');

    const seenRequests = [];
    const origFetch = globalThis.fetch;
    const origDoc = globalThis.document;
    const origWin = globalThis.window;

    const makeEl = (id = '') => ({
      id,
      hidden: false,
      textContent: '',
      innerHTML: '',
      offsetWidth: 300,
      offsetHeight: 160,
      style: {},
      dataset: {},
      classList: { contains: () => false, add() {}, remove() {} },
      setAttribute() {},
      removeAttribute() {},
      addEventListener() {},
      insertAdjacentHTML() {},
      remove() {},
      focus() {},
      contains: () => false,
      querySelector: () => null,
      getBoundingClientRect: () => ({ left: 20, top: 40, right: 80, bottom: 60, width: 60, height: 20 }),
    });
    const elements = new Map([
      ['#popover', makeEl('popover')],
      ['#pop-term', makeEl('pop-term')],
      ['#pop-sub', makeEl('pop-sub')],
      ['#pop-body', makeEl('pop-body')],
      ['#pop-actions', makeEl('pop-actions')],
      ['#selection-bar', makeEl('selection-bar')],
      ['#live-polite', makeEl('live-polite')],
      ['#live-assertive', makeEl('live-assertive')],
    ]);

    globalThis.window = {
      scrollX: 0,
      scrollY: 0,
      innerWidth: 1024,
      innerHeight: 768,
      getSelection: () => ({ isCollapsed: true }),
    };
    globalThis.document = {
      body: { classList: { contains: () => false } },
      activeElement: null,
      getElementById(id) { return elements.get(`#${id}`) || null; },
      querySelector(sel) { return elements.get(sel) || null; },
      querySelectorAll() { return []; },
      addEventListener() {},
    };
    globalThis.fetch = async (url, init = {}) => {
      seenRequests.push({ url, body: init.body ? JSON.parse(init.body) : null });
      const ssePayload = url.includes('/translate/')
        ? 'event: done\ndata: {"translation":"the rain","target":"English","cached":false}\n\n'
        : 'event: done\ndata: {"explanation":"French noun.","cached":false}\n\n';
      const bytes = new TextEncoder().encode(ssePayload);
      return {
        ok: true,
        status: 200,
        headers: new Headers({ 'Content-Type': 'text/event-stream' }),
        body: new ReadableStream({
          start(controller) {
            controller.enqueue(bytes);
            controller.close();
          },
        }),
      };
    };

    try {
      const frPair = resolveLanguagePair('en-fr');
      const anchor = makeEl('anchor');

      wireSelectionBar('fr-cafe-rain-conversation', frPair);
      await streamSelectionExplain('la pluie', anchor);
      await streamSelectionTranslate('la pluie', 'English', anchor);
      await explainPassage('peignent', 'Les artistes peignent.', anchor, {
        slug: 'fr-cafe-rain-conversation',
        pair: frPair,
      });

      assert.equal(seenRequests.length, 3);
      assert.equal(seenRequests[0].url, '/api/explain/stream');
      assert.equal(seenRequests[0].body.slug, 'fr-cafe-rain-conversation');
      assert.equal(seenRequests[0].body.pair, 'en-fr');

      assert.equal(seenRequests[1].url, '/api/translate/stream');
      assert.equal(seenRequests[1].body.slug, 'fr-cafe-rain-conversation');
      assert.equal(seenRequests[1].body.pair, 'en-fr');

      assert.equal(seenRequests[2].url, '/api/explain/stream');
      assert.equal(seenRequests[2].body.slug, 'fr-cafe-rain-conversation');
      assert.equal(seenRequests[2].body.pair, 'en-fr');
    } finally {
      globalThis.fetch = origFetch;
      globalThis.document = origDoc;
      globalThis.window = origWin;
    }
  });

  it('bypasses active-pair glossary in localEntry, quickSaveWord, and hydrateInlineIpaCues for cross-pair articles', async () => {
    const origFetch = globalThis.fetch;
    const origDoc = globalThis.document;
    const origWin = globalThis.window;

    hydrateLanguage({
      active: 'en-es',
      pairs: [
        EN_ES,
        {
          ...EN_FR,
          reading_aids: [{ id: 'ipa', label: 'IPA', default_mode: 'on', applies_to: 'target', modes: ['on', 'off'] }],
        },
      ],
      profiles: [EN_PROFILE, ES_PROFILE, FR_PROFILE, AR_PROFILE],
    });
    invalidateGlossary();

    const apiCalls = [];
    let articleLexiconEntries = {};
    globalThis.fetch = async (url, init = {}) => {
      const body = init.body ? JSON.parse(init.body) : null;
      apiCalls.push({ url, body });
      if (url === '/api/glossary') {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            entries: {
              'w:sale': [{ term: 'sale', lemma: 'salir', gloss: 'he/she leaves', ipa: '/ˈsa.le/', article: 'es-lesson' }],
            },
          }),
        };
      }
      if (url === '/api/glossary/article/fr-lesson') {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({ slug: 'fr-lesson', entries: articleLexiconEntries }),
        };
      }
      if (url === '/api/word/lookup') {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            term: 'sale',
            lemma: 'sale',
            gloss: 'dirty',
            ipa: '/sal/',
            pos: 'adj',
          }),
        };
      }
      if (url === '/api/word/save') {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({ ok: true, word: body, total: 1 }),
        };
      }
      if (url === '/api/due') {
        return { ok: true, status: 200, text: async () => JSON.stringify({ due: 0 }) };
      }
      return { ok: true, status: 200, text: async () => '{}' };
    };

    const makeWordEl = (word) => {
      const el = {
        dataset: { word },
        nextElementSibling: null,
        classList: { contains: () => false, add() {}, remove() {}, toggle() {} },
        closest: () => null,
        insertAdjacentElement(_pos, node) {
          el.nextElementSibling = node;
        },
      };
      return el;
    };

    const wordElForQuickSave = makeWordEl('sale');
    const wordElForIpa = makeWordEl('sale');
    const prose = {
      querySelectorAll(sel) {
        return sel === '.w' ? [wordElForIpa] : [];
      },
    };
    globalThis.window = { dispatchEvent() {} };
    globalThis.document = {
      body: { classList: { contains: () => false }, appendChild() {} },
      querySelector: () => null,
      querySelectorAll: () => [],
      getElementById: () => null,
      createElement(tag) {
        return {
          tagName: tag.toUpperCase(),
          className: '',
          textContent: '',
          setAttribute() {},
          appendChild() {},
          classList: {
            contains(cls) { return this.className.split(/\s+/).includes(cls); },
          },
        };
      },
    };

    try {
      await ensureGlossary();
      const frPair = resolveLanguagePair('en-fr');

      // Same-pair lookup still uses active-pair glossary.
      assert.equal(localEntry('sale', 'es-lesson', { pair: 'en-es', activePair: 'en-es' })?.gloss, 'he/she leaves');

      // Cross-pair localEntry skips active-pair glossary when article lexicon has no entry.
      assert.equal(localEntry('sale', 'fr-lesson', { pair: 'en-fr', activePair: 'en-es' }), null);

      // quickSaveWord on cross-pair French word must call /api/word/lookup (not save Spanish gloss).
      await quickSaveWord(wordElForQuickSave, 'fr-lesson', { pair: frPair });
      const lookupCall = apiCalls.find((c) => c.url === '/api/word/lookup');
      const saveCall = apiCalls.find((c) => c.url === '/api/word/save');
      assert.ok(lookupCall, 'quickSaveWord must call /api/word/lookup for uncovered cross-pair word');
      assert.equal(lookupCall.body.pair, 'en-fr');
      assert.equal(lookupCall.body.slug, 'fr-lesson');
      assert.ok(saveCall, 'quickSaveWord must call /api/word/save');
      assert.equal(saveCall.body.gloss, 'dirty');
      assert.equal(saveCall.body.ipa, '/sal/');

      // hydrateInlineIpaCues must not attach Spanish IPA when French article lexicon has no entry.
      hydrateInlineIpaCues('fr-lesson', { pair: frPair, prose });
      assert.equal(wordElForIpa.nextElementSibling, null);

      // Once French article lexicon has an entry for 'sale', cross-pair IPA cue uses French IPA.
      articleLexiconEntries = {
        'w:sale': [{ term: 'sale', lemma: 'sale', gloss: 'dirty', ipa: '/sal/' }],
      };
      await preloadArticleGlossary('fr-lesson');
      assert.equal(localEntry('sale', 'fr-lesson', { pair: 'en-fr', activePair: 'en-es' })?.ipa, '/sal/');
      hydrateInlineIpaCues('fr-lesson', { pair: frPair, prose });
      assert.equal(wordElForIpa.nextElementSibling?.textContent, '/sal/');
    } finally {
      invalidateGlossary();
      globalThis.fetch = origFetch;
      globalThis.document = origDoc;
      globalThis.window = origWin;
    }
  });

  it('fetchTtsAudioUrl sends article pair and omits active-pair voice override for cross-pair TTS', async () => {
    const origFetch = globalThis.fetch;
    const origCreateObjectUrl = URL.createObjectURL;
    const origRevokeObjectUrl = URL.revokeObjectURL;
    seedLanguages();
    clearPrefetchCache();
    setVoiceOverride('target', 'spanish_voice', 'en-es');
    setVoiceOverride('target', '', 'en-fr');

    const ttsCalls = [];
    globalThis.fetch = async (url, init = {}) => {
      ttsCalls.push({ url, body: init.body ? JSON.parse(init.body) : null });
      return {
        ok: true,
        status: 200,
        blob: async () => new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/mpeg' }),
      };
    };
    URL.createObjectURL = () => 'blob:mock-tts';
    URL.revokeObjectURL = () => {};

    try {
      const frPair = resolveLanguagePair('en-fr');
      setSpeechPair(frPair);
      await fetchTtsAudioUrl('Bonjour tout le monde', 'target', 1.0);
      assert.equal(ttsCalls.length, 1);
      assert.equal(ttsCalls[0].url, '/api/tts/speak');
      assert.equal(ttsCalls[0].body.lang, 'fr');
      assert.equal(ttsCalls[0].body.pair, 'en-fr');
      assert.equal(ttsCalls[0].body.voice, undefined);
    } finally {
      clearPrefetchCache();
      setSpeechPair(null);
      setVoiceOverride('target', '', 'en-es');
      globalThis.fetch = origFetch;
      URL.createObjectURL = origCreateObjectUrl;
      URL.revokeObjectURL = origRevokeObjectUrl;
    }
  });

  it('hydrates cross-pair reading aids, script, word_spaced, and TTS metadata from slim /api/status summaries', async () => {
    const origFetch = globalThis.fetch;
    const origDoc = globalThis.document;
    const origWin = globalThis.window;

    hydrateLanguage({
      active_pair: 'en-es',
      language: {
        id: 'en-es',
        label: 'Spanish in English',
        aliases: [],
        base: {
          ...EN_PROFILE,
          native_name: 'English',
          min_word_length: 3,
          min_stem_length: 3,
          reading_aids: [],
        },
        target: {
          ...ES_PROFILE,
          native_name: 'Español',
          min_word_length: 3,
          min_stem_length: 3,
          reading_aids: [{
            id: 'ipa',
            label: 'IPA',
            kind: 'inline',
            default_mode: 'off',
            applies_to: 'target',
            modes: ['off', 'on'],
          }],
        },
        reading_aids: [{
          id: 'ipa',
          label: 'IPA',
          kind: 'inline',
          default_mode: 'off',
          applies_to: 'target',
          modes: ['off', 'on'],
          lang: 'es',
          role: 'target',
        }],
      },
      languages: [
        {
          id: 'en-es',
          label: 'Spanish in English',
          aliases: [],
          base_code: 'en',
          target_code: 'es',
          base: { code: 'en', name: 'English' },
          target: { code: 'es', name: 'Spanish' },
        },
        {
          id: 'en-fr',
          label: 'French in English',
          aliases: [],
          base_code: 'en',
          target_code: 'fr',
          base: { code: 'en', name: 'English' },
          target: { code: 'fr', name: 'French' },
        },
        {
          id: 'en-ja',
          label: 'Japanese in English',
          aliases: ['en-jp'],
          base_code: 'en',
          target_code: 'ja',
          base: { code: 'en', name: 'English' },
          target: { code: 'ja', name: 'Japanese' },
        },
      ],
      profiles: [
        {
          code: 'en',
          name: 'English',
          native_name: 'English',
          script: 'latin',
          direction: 'ltr',
          word_spaced: true,
          min_word_length: 3,
          min_stem_length: 3,
          tts_locales: ['en-US', 'en'],
          tts_rate: 1.0,
          reading_aids: [],
        },
        {
          code: 'es',
          name: 'Spanish',
          native_name: 'Español',
          script: 'latin',
          direction: 'ltr',
          word_spaced: true,
          min_word_length: 3,
          min_stem_length: 3,
          tts_locales: ['es-ES', 'es'],
          tts_rate: 0.92,
          reading_aids: [{
            id: 'ipa',
            label: 'IPA',
            kind: 'inline',
            default_mode: 'off',
            applies_to: 'target',
            modes: ['off', 'on'],
          }],
        },
        {
          code: 'fr',
          name: 'French',
          native_name: 'Français',
          script: 'latin',
          direction: 'ltr',
          word_spaced: true,
          min_word_length: 2,
          min_stem_length: 3,
          tts_locales: ['fr-FR', 'fr'],
          tts_rate: 0.94,
          reading_aids: [{
            id: 'ipa',
            label: 'IPA',
            kind: 'inline',
            default_mode: 'off',
            applies_to: 'target',
            modes: ['off', 'on'],
          }],
        },
        {
          code: 'ja',
          name: 'Japanese',
          native_name: '日本語',
          script: 'kana',
          direction: 'ltr',
          word_spaced: false,
          min_word_length: 1,
          min_stem_length: 1,
          tts_locales: ['ja-JP', 'ja'],
          tts_rate: 0.92,
          reading_aids: [{
            id: 'furigana',
            label: 'Furigana',
            kind: 'ruby',
            default_mode: 'adaptive',
            applies_to: 'target',
            modes: ['adaptive', 'all', 'off'],
          }],
        },
      ],
    });

    const frPair = resolveLanguagePair('en-fr');
    assert.deepEqual(frPair.target.reading_aids.map((a) => a.id), ['ipa']);
    assert.deepEqual(activeReadingAids(frPair).map((a) => a.id), ['ipa']);
    assert.equal(ttsLangFor('target', null, frPair), 'fr-FR');

    const jaPair = resolveLanguagePair('en-ja');
    assert.deepEqual(jaPair.target.reading_aids.map((a) => a.id), ['furigana']);
    assert.deepEqual(activeReadingAids(jaPair).map((a) => `${a.id}:${a.kind}`), ['furigana:ruby']);
    assert.equal(minWordLength(jaPair), 1);
    assert.equal(minStemLength(jaPair), 1);
    assert.equal(isWordSpaced('target', jaPair), false);
    assert.equal(ttsLangFor('target', null, jaPair), 'ja-JP');
    assert.equal(foldForCompare('ＴＥＳＴ', jaPair), 'test');

    // Ruby aid class uses furigana (not generic aid-ruby fallback) for cross-pair Japanese prose.
    const jaHtml = renderSentence(
      [{
        span: {
          lang: 'ja',
          text: '東京',
          annotations: [{ start: 0, end: 2, aid: 'とうきょう' }],
        },
        text: '東京',
        offset: 0,
        endsSpan: true,
      }],
      null,
      new Set(),
      jaPair,
    );
    assert.match(jaHtml, /<ruby class="aid-furigana">/);
    assert.doesNotMatch(jaHtml, /aid-ruby/);

    // hydrateInlineIpaCues must hydrate French inline IPA cues for cross-pair articles.
    globalThis.window = { location: { origin: 'http://localhost' } };
    globalThis.fetch = async (url) => {
      if (String(url).includes('/api/glossary/article/fr-slim')) {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            slug: 'fr-slim',
            entries: { 'w:bonjour': [{ term: 'bonjour', lemma: 'bonjour', gloss: 'hello', ipa: '/bɔ̃.ʒuʁ/' }] },
          }),
        };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    };
    const wordEl = {
      dataset: { word: 'bonjour' },
      nextElementSibling: null,
      insertAdjacentElement(pos, el) {
        if (pos === 'afterend') this.nextElementSibling = el;
      },
    };
    const prose = { querySelectorAll: () => [wordEl] };
    globalThis.document = {
      createElement() {
        return {
          className: '',
          textContent: '',
          classList: { contains(cls) { return this.className.split(/\s+/).includes(cls); } },
        };
      },
    };

    try {
      invalidateGlossary();
      await preloadArticleGlossary('fr-slim');
      hydrateInlineIpaCues('fr-slim', { pair: frPair, prose });
      assert.equal(wordEl.nextElementSibling?.textContent, '/bɔ̃.ʒuʁ/');
    } finally {
      invalidateGlossary();
      globalThis.fetch = origFetch;
      globalThis.document = origDoc;
      globalThis.window = origWin;
    }
  });

  it('lazily fetches full /api/languages profiles for cross-pair NLP metadata and preserves them across slim /api/status re-hydration', async () => {
    resetFullProfileCache();
    const slimStatus = {
      active_pair: 'en-es',
      language: {
        id: 'en-es',
        label: 'Spanish in English',
        base: {
          ...EN_PROFILE,
          abbreviations: ['Mr', 'Mrs', 'Dr'],
          accent_chars: '',
          stem_rules: { suffixes: ['ing', 'ed'] },
          stopwords: ['the', 'and', 'in'],
        },
        target: {
          ...ES_PROFILE,
          abbreviations: ['Sr', 'Sra', 'Dr'],
          accent_chars: 'áéíóúüñ',
          stem_rules: { suffixes: ['ando', 'iendo'] },
          stopwords: ['el', 'la', 'de'],
        },
      },
      languages: [
        {
          id: 'en-es',
          label: 'Spanish in English',
          aliases: [],
          base_code: 'en',
          target_code: 'es',
          base: { code: 'en', name: 'English' },
          target: { code: 'es', name: 'Spanish' },
        },
        {
          id: 'en-fr',
          label: 'French in English',
          aliases: [],
          base_code: 'en',
          target_code: 'fr',
          base: { code: 'en', name: 'English' },
          target: { code: 'fr', name: 'French' },
        },
      ],
      profiles: [
        {
          code: 'en',
          name: 'English',
          native_name: 'English',
          script: 'latin',
          direction: 'ltr',
          word_spaced: true,
          min_word_length: 2,
          min_stem_length: 3,
          tts_locales: ['en-US', 'en'],
          tts_rate: 1.0,
          reading_aids: [],
        },
        {
          code: 'es',
          name: 'Spanish',
          native_name: 'Español',
          script: 'latin',
          direction: 'ltr',
          word_spaced: true,
          min_word_length: 2,
          min_stem_length: 3,
          tts_locales: ['es-ES', 'es'],
          tts_rate: 0.92,
          reading_aids: [],
        },
        {
          code: 'fr',
          name: 'French',
          native_name: 'Français',
          script: 'latin',
          direction: 'ltr',
          word_spaced: true,
          min_word_length: 2,
          min_stem_length: 3,
          tts_locales: ['fr-FR', 'fr'],
          tts_rate: 0.94,
          reading_aids: [{
            id: 'ipa',
            label: 'IPA',
            kind: 'inline',
            default_mode: 'off',
            applies_to: 'target',
            modes: ['off', 'on'],
          }],
        },
      ],
    };

    const fullLanguagesPayload = {
      active: 'en-es',
      pairs: [
        slimStatus.language,
        {
          id: 'en-fr',
          label: 'French in English',
          base: slimStatus.language.base,
          target: {
            ...FR_PROFILE,
            min_word_length: 2,
            min_stem_length: 3,
            abbreviations: ['M', 'Mme', 'Dr'],
            accent_chars: 'éèêëàâçùûôîï',
            stem_rules: { irregulars: { pris: 'prend' }, suffixes: ['ment', 'tion'] },
            stopwords: ['le', 'la', 'pour', 'cette', 'il'],
          },
        },
      ],
      profiles: [
        slimStatus.language.base,
        slimStatus.language.target,
        {
          ...FR_PROFILE,
          min_word_length: 2,
          min_stem_length: 3,
          abbreviations: ['M', 'Mme', 'Dr'],
          accent_chars: 'éèêëàâçùûôîï',
          stem_rules: { irregulars: { pris: 'prend' }, suffixes: ['ment', 'tion'] },
          stopwords: ['le', 'la', 'pour', 'cette', 'il'],
        },
      ],
    };

    try {
      hydrateLanguage(slimStatus);
      assert.equal(hasFullLanguagePairMetadata('en-es'), true);
      assert.equal(hasFullLanguagePairMetadata('en-fr'), false);

      let fetchCalls = 0;
      const failOnceFetcher = async () => {
        fetchCalls += 1;
        if (fetchCalls === 1) throw new Error('temporary network error');
        return fullLanguagesPayload;
      };

      // Same-pair needs 0 fetches.
      await ensureLanguagePairDetails('en-es', failOnceFetcher);
      assert.equal(fetchCalls, 0);

      // Transient error falls back gracefully and allows retry.
      const fallbackFr = await ensureLanguagePairDetails('en-fr', failOnceFetcher);
      assert.equal(fetchCalls, 1);
      assert.equal(fallbackFr.id, 'en-fr');
      assert.equal(hasFullLanguagePairMetadata('en-fr'), false);

      // Retry succeeds and hydrates full French NLP metadata without changing activePair.
      const frPair = await ensureLanguagePairDetails('en-fr', failOnceFetcher);
      assert.equal(fetchCalls, 2);
      assert.equal(getLanguagePair().id, 'en-es');
      assert.equal(hasFullLanguagePairMetadata('en-fr'), true);

      assert.equal(stemWord('pris', frPair), 'prend');
      assert.equal(isTargetStopword('pour', frPair), true);
      assert.deepEqual(
        splitSentencePieces('Dr. Martin arrive. Il part.', frPair),
        ['Dr. Martin arrive.', 'Il part.'],
      );
      assert.equal(selectionTarget('Il écrit', frPair), 'English');
      assert.deepEqual(
        wordMastery('pris', normalizeKnownStages({ stems: { prend: 'mature' } }), new Set(), frPair),
        { stage: 'mature', due: false },
      );
      assert.equal(
        isSpanMature('Cette chat', normalizeKnownStages({ lemmas: { chat: 'mature' } }), new Set(), frPair),
        true,
      );

      // Re-hydrating with a slim /api/status payload preserves cached full profiles.
      hydrateLanguage(slimStatus);
      const frAfterPoll = await ensureLanguagePairDetails('en-fr', failOnceFetcher);
      assert.equal(fetchCalls, 2);
      assert.equal(stemWord('pris', frAfterPoll), 'prend');
      assert.equal(isTargetStopword('pour', frAfterPoll), true);
    } finally {
      resetFullProfileCache();
    }
  });
});

describe('cross-pair selection extraction in selection-bar and reader s shortcut', () => {
  const origWindow = globalThis.window;
  const origDocument = globalThis.document;
  const origFetch = globalThis.fetch;
  const origUtterance = globalThis.SpeechSynthesisUtterance;

  const JA_PROFILE = {
    code: 'ja',
    name: 'Japanese',
    script: 'kana',
    direction: 'ltr',
    word_spaced: false,
    min_word_length: 1,
    min_stem_length: 1,
    tts_locales: ['ja-JP'],
    tts_rate: 0.92,
    stopwords: [],
  };
  const EN_JA = { id: 'en-ja', base: EN_PROFILE, target: JA_PROFILE };

  function makeSelectionForTargetWords(words, separator = ' ') {
    const esSpan = {
      nodeType: 1,
      tagName: 'SPAN',
      classList: { contains: (cls) => cls === 'es' },
      closest(sel) {
        if (sel.includes('.es')) return esSpan;
        return null;
      },
      childNodes: [],
    };
    const textNodes = [];
    words.forEach((word, idx) => {
      const wordSpan = {
        nodeType: 1,
        tagName: 'SPAN',
        classList: { contains: (cls) => cls === 'w' },
        closest(sel) {
          if (sel.includes('.es')) return esSpan;
          return null;
        },
        childNodes: [],
      };
      const textNode = {
        nodeType: 3,
        textContent: word,
        parentElement: wordSpan,
        parentNode: wordSpan,
      };
      wordSpan.childNodes.push(textNode);
      esSpan.childNodes.push(wordSpan);
      textNodes.push(textNode);
      if (separator && idx < words.length - 1) {
        const sepNode = {
          nodeType: 3,
          textContent: separator,
          parentElement: esSpan,
          parentNode: esSpan,
        };
        esSpan.childNodes.push(sepNode);
        textNodes.push(sepNode);
      }
    });
    const range = {
      collapsed: false,
      commonAncestorContainer: esSpan,
      startContainer: textNodes[0],
      startOffset: 0,
      endContainer: textNodes[textNodes.length - 1],
      endOffset: textNodes[textNodes.length - 1].textContent.length,
      intersectsNode: () => true,
      getBoundingClientRect: () => ({ left: 40, top: 120, right: 160, bottom: 140, width: 120, height: 20 }),
    };
    return {
      isCollapsed: false,
      rangeCount: 1,
      anchorNode: textNodes[0],
      focusNode: textNodes[textNodes.length - 1],
      getRangeAt: () => range,
      toString: () => words.join(separator),
    };
  }

  afterEach(() => {
    setSpeechPair(null);
    if (origWindow === undefined) delete globalThis.window;
    else globalThis.window = origWindow;
    if (origDocument === undefined) delete globalThis.document;
    else globalThis.document = origDocument;
    if (origFetch === undefined) delete globalThis.fetch;
    else globalThis.fetch = origFetch;
    if (origUtterance === undefined) delete globalThis.SpeechSynthesisUtterance;
    else globalThis.SpeechSynthesisUtterance = origUtterance;
  });

  it('preserves spaces for spaced-script cross-pair articles when a non-spaced pair is active, and keeps non-spaced cross-pair tokens joined', async () => {
    const { createReaderKeydownHandler } = await import('../../packages/ui/static/js/views/reader/shortcuts.js');
    const { wireSelectionBar } = await import('../../packages/ui/static/js/components/selection-bar.js?cross-pair-selection');

    hydrateLanguage({
      active: 'en-ja',
      pairs: [EN_JA, EN_FR, EN_ES],
      profiles: [EN_PROFILE, JA_PROFILE, FR_PROFILE, ES_PROFILE],
    });

    // 1. Reader 's' shortcut: reading en-fr while en-ja is active must preserve spaces in target runs.
    const spokenShortcutCalls = [];
    globalThis.window = {
      getSelection: () => makeSelectionForTargetWords(['plus', 'personnel'], ' '),
    };
    const frHandler = createReaderKeydownHandler({
      pair: EN_FR,
      prefs: { shortcutsEnabled: true },
      hasOpenOverlay: () => false,
      speakBilingualText: (text, opts) => spokenShortcutCalls.push({ text, opts }),
      speak: () => {},
    });
    frHandler({ key: 's', target: null, ctrlKey: false, metaKey: false, altKey: false });
    assert.equal(spokenShortcutCalls.length, 1);
    assert.equal(spokenShortcutCalls[0].text, 'plus personnel');
    assert.deepEqual(spokenShortcutCalls[0].opts.runs, [{ role: 'target', text: 'plus personnel' }]);
    assert.equal(spokenShortcutCalls[0].opts.pair, EN_FR);

    // 2. Reader 's' shortcut: null pair falls back to active en-ja (non-spaced).
    const fallbackCalls = [];
    const fallbackHandler = createReaderKeydownHandler({
      pair: null,
      prefs: { shortcutsEnabled: true },
      hasOpenOverlay: () => false,
      speakBilingualText: (text, opts) => fallbackCalls.push({ text, opts }),
      speak: () => {},
    });
    fallbackHandler({ key: 's', target: null, ctrlKey: false, metaKey: false, altKey: false });
    assert.equal(fallbackCalls.length, 1);
    assert.deepEqual(fallbackCalls[0].opts.runs, [{ role: 'target', text: 'pluspersonnel' }]);

    // 3. Reader 's' shortcut: reading en-ja while en-es is active must omit spaces between Japanese tokens.
    hydrateLanguage({
      active: 'en-es',
      pairs: [EN_ES, EN_JA, EN_FR],
      profiles: [EN_PROFILE, ES_PROFILE, JA_PROFILE, FR_PROFILE],
    });
    globalThis.window = {
      getSelection: () => makeSelectionForTargetWords(['東京', '駅'], ''),
    };
    const jaShortcutCalls = [];
    const jaHandler = createReaderKeydownHandler({
      pair: EN_JA,
      prefs: { shortcutsEnabled: true },
      hasOpenOverlay: () => false,
      speakBilingualText: (text, opts) => jaShortcutCalls.push({ text, opts }),
      speak: () => {},
    });
    jaHandler({ key: 's', target: null, ctrlKey: false, metaKey: false, altKey: false });
    assert.equal(jaShortcutCalls.length, 1);
    assert.deepEqual(jaShortcutCalls[0].opts.runs, [{ role: 'target', text: '東京駅' }]);
    assert.equal(jaShortcutCalls[0].opts.pair, EN_JA);

    // 4. Selection bar: showSelectionBar (cached runs) and click handler (live runs) both pass selectionPair.
    hydrateLanguage({
      active: 'en-ja',
      pairs: [EN_JA, EN_FR, EN_ES],
      profiles: [EN_PROFILE, JA_PROFILE, FR_PROFILE, ES_PROFILE],
    });

    const docListeners = new Map();
    const speakBtnListeners = new Map();
    const speakBtn = {
      dataset: { sel: 'speak' },
      addEventListener(type, fn) { speakBtnListeners.set(type, fn); },
      focus() {},
    };
    const bar = {
      hidden: true,
      offsetWidth: 200,
      offsetHeight: 36,
      style: {},
      contains: () => false,
      addEventListener() {},
      querySelector: () => speakBtn,
      querySelectorAll: () => [speakBtn],
    };
    const prose = { contains: () => true };

    let currentSelection = makeSelectionForTargetWords(['plus', 'personnel'], ' ');
    const spokenUtterances = [];
    globalThis.SpeechSynthesisUtterance = class MockUtterance {
      constructor(text) {
        this.text = text;
        this.lang = '';
        this.voice = null;
        this.rate = 1;
      }
    };
    globalThis.window = {
      scrollX: 0,
      scrollY: 0,
      innerWidth: 1024,
      innerHeight: 768,
      getSelection: () => currentSelection,
      speechSynthesis: {
        getVoices: () => [{ name: 'French Local', voiceURI: 'fr-local', lang: 'fr-FR', localService: true }],
        cancel() {},
        speak(utt) {
          spokenUtterances.push({ text: utt.text, lang: utt.lang });
          utt.onstart?.();
          utt.onend?.();
        },
      },
    };
    globalThis.document = {
      body: { classList: { contains: () => false } },
      activeElement: null,
      querySelector(sel) {
        if (sel === '#selection-bar') return bar;
        if (sel === '#prose') return prose;
        return null;
      },
      querySelectorAll(sel) {
        if (sel === '#selection-bar button') return [speakBtn];
        return [];
      },
      addEventListener(type, fn) { docListeners.set(type, fn); },
    };

    wireSelectionBar('fr-article', EN_FR);

    // Trigger showSelectionBar via mouseup -> setTimeout(..., 0) to populate cachedSelectionRuns.
    docListeners.get('mouseup')();
    await new Promise((resolve) => setTimeout(resolve, 10));
    assert.equal(bar.hidden, false);

    // Click speak with live selection -> uses live extractSelectionBilingual(activeSelection, { pair: EN_FR }).
    await speakBtnListeners.get('click')();
    assert.equal(spokenUtterances.length, 1);
    assert.equal(spokenUtterances[0].text, 'plus personnel');
    assert.equal(spokenUtterances[0].lang, 'fr-FR');

    // Re-show bar to cache runs, then collapse live selection before clicking speak -> uses cachedSelectionRuns.
    docListeners.get('mouseup')();
    await new Promise((resolve) => setTimeout(resolve, 10));
    assert.equal(bar.hidden, false);
    currentSelection = { isCollapsed: true, rangeCount: 0 };
    await speakBtnListeners.get('click')();
    assert.equal(spokenUtterances.length, 2);
    assert.equal(spokenUtterances[1].text, 'plus personnel');
    assert.equal(spokenUtterances[1].lang, 'fr-FR');
  });
});

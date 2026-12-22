import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';

import {
  getLanguagePair,
  hydrateLanguage,
  isTargetLang,
  pickVoiceFor,
  proseDirection,
  resolveLanguagePair,
  targetCode,
  targetDirAttr,
  targetLangAttr,
  targetName,
  ttsLangFor,
  ttsProfile,
} from '../../packages/ui/static/js/lib/language.js';
import {
  getSpeechPair,
  setSpeechPair,
  utteranceFor,
} from '../../packages/ui/static/js/lib/speech-engine.js';
import { renderSentence } from '../../packages/ui/static/js/views/reader.js';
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
    assert.ok(frHtml.includes('<bdi class="es target" lang="fr">'));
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
    assert.ok(frHtml.includes('<span lang="fr">bonjour</span>'));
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

  it('disables all sibling buttons during in-flight POST in acceptShared and re-enables them on error', async () => {
    const btnSwitch = { id: 'share-accept-switch', disabled: false, closest: () => null };
    const btnDirect = { id: 'share-accept', disabled: false, closest: () => null };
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

    let rejectPost;
    globalThis.fetch = () => new Promise((_, reject) => { rejectPost = reject; });

    const pending = acceptShared('# Lesson', { button: btnDirect });
    assert.equal(btnDirect.disabled, true);
    assert.equal(btnSwitch.disabled, true);

    rejectPost(new Error('Network down'));
    await pending;

    assert.equal(btnDirect.disabled, false);
    assert.equal(btnSwitch.disabled, false);
    assert.ok(toasts.some((t) => t.className.includes('err')));
  });

  it('disables all sibling buttons during in-flight POST in doOfflineDiglotImport and re-enables them on error', async () => {
    const btnSwitch = { id: 'import-diglot-switch', disabled: false, textContent: 'Import & switch', innerHTML: '', closest: () => null };
    const btnDirect = { id: 'import-diglot-direct', disabled: false, textContent: 'Import only', innerHTML: '', closest: () => null };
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

    let rejectPost;
    globalThis.fetch = () => new Promise((_, reject) => { rejectPost = reject; });

    const pending = doOfflineDiglotImport(btnDirect, '# Lesson', { switchPair: false, lessonPairId: 'en-fr' });
    assert.equal(btnDirect.disabled, true);
    assert.equal(btnSwitch.disabled, true);

    rejectPost(new Error('Import failed'));
    await pending;

    assert.equal(btnDirect.disabled, false);
    assert.equal(btnSwitch.disabled, false);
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
});

import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  clearRecentErrors,
  getRecentErrors,
  installGlobalErrorHandlers,
  logError,
  logWarn,
} from '../../packages/ui/static/js/lib/diag.js';
import {
  APP_EVENTS,
  emitEvent,
  emitLibraryChanged,
  emitPairChanged,
  emitReaderPairChanged,
  emitReadingModeChanged,
  emitSwitchToPaste,
  emitWordSaved,
  onLibraryChanged,
  onPairChanged,
  onReaderPairChanged,
  onReadingModeChanged,
  onSwitchToPaste,
  onWordSaved,
  subscribeEvent,
} from '../../packages/ui/static/js/lib/events.js';
import { DEFAULT_PAIR } from '../../packages/ui/static/js/lib/default-pair.js';
import { store } from '../../packages/ui/static/js/lib/state.js';
import {
  bindWeaveControls,
  renderWeaveControlsHtml,
  weaveExampleHtml,
} from '../../packages/ui/static/js/lib/weave-controls.js';
import {
  closeModal,
  initModalShell,
  openModal,
} from '../../packages/ui/static/js/components/modal-shell.js';
import * as overlays from '../../packages/ui/static/js/components/overlays.js';
import {
  importChoice,
  importControlsHtml,
  invalidateImportOptions,
  loadImportOptions,
  wireImportControls,
} from '../../packages/ui/static/js/components/import-controls.js';
import {
  getLanguagePair,
  hydrateLanguage,
  pairLabel,
  proseDirection,
} from '../../packages/ui/static/js/lib/language-state.js';
import { isTargetStopword, stemWord } from '../../packages/ui/static/js/lib/language-stemmer.js';
import {
  KANJI_CHAR_RE,
  TRIM_PUNCT_RE,
  foldForCompare,
  selectionTarget,
  splitSentencePieces,
} from '../../packages/ui/static/js/lib/language-tokenize.js';
import {
  blankOut,
  dictionaryForm,
  highlightIn,
} from '../../packages/ui/static/js/lib/study-text.js';
import {
  isAbortError,
  prefetchKey,
  updateTtsConfig,
  useNeuralTts,
} from '../../packages/ui/static/js/lib/speech-neural.js';
import {
  formatBrowserVoiceLabel,
  normalizeLocaleTag,
  scoreVoice,
} from '../../packages/ui/static/js/lib/speech-voices.js';
import {
  captureLibraryFocus,
  findCardBySlug,
  focusEmptyHeadingOrView,
  restoreLibraryFocus,
} from '../../packages/ui/static/js/views/library/focus.js';
import {
  focusDismissFallback,
  wireOnboardingButtons,
  wireRemoveLesson,
  wireWorthSavingButtons,
} from '../../packages/ui/static/js/views/library/actions.js';

function makeEl(tag = 'div', { id = '', dataset = {}, value = '', hidden = false } = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set();
  return {
    tagName: tag.toUpperCase(),
    id,
    dataset: { ...dataset },
    value,
    hidden,
    disabled: false,
    textContent: '',
    innerHTML: '',
    focused: false,
    inert: false,
    isConnected: true,
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => (force === undefined ? (classes.has(c) ? (classes.delete(c), false) : (classes.add(c), true)) : (force ? (classes.add(c), true) : (classes.delete(c), false))),
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type);
      if (list) listeners.set(type, list.filter((f) => f !== fn));
    },
    async trigger(type, event = {}) {
      for (const fn of (listeners.get(type) || [])) await fn(event);
    },
    focus() { this.focused = true; },
    closest() { return null; },
    contains(other) { return other === this; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
}

describe('lib/diag.js', () => {
  it('redacts sensitive metadata, strips query strings from URLs, caps buffer, and installs global handlers', () => {
    clearRecentErrors();
    const err = Object.assign(new Error('Request failed'), { status: 502, requestId: 'req-123' });
    const entry = logWarn('test-scope', 'Background fetch failed', err, {
      url: 'https://example.com/api/items?token=secret#frag',
      apiKey: 'should-be-stripped',
      body: 'private-article-body',
      attempt: 2,
    });
    assert.equal(entry.level, 'warn');
    assert.equal(entry.error.status, 502);
    assert.equal(entry.error.requestId, 'req-123');
    assert.equal(entry.meta.url, 'https://example.com/api/items');
    assert.equal(entry.meta.attempt, 2);
    assert.equal('apiKey' in entry.meta, false);
    assert.equal('body' in entry.meta, false);

    for (let i = 0; i < 60; i += 1) {
      logError('cap', `err-${i}`);
    }
    const recent = getRecentErrors();
    assert.equal(recent.length, 50);
    assert.equal(recent.at(-1).message, 'err-59');

    const targetListeners = new Map();
    const fakeTarget = {
      addEventListener(type, fn) { targetListeners.set(type, fn); },
      removeEventListener(type) { targetListeners.delete(type); },
    };
    const uninstall = installGlobalErrorHandlers('custom-scope', fakeTarget);
    // Second install on same target is a no-op
    installGlobalErrorHandlers('custom-scope', fakeTarget);

    targetListeners.get('error')({ message: 'boom', filename: 'http://127.0.0.1/app.js?k=1', lineno: 9, colno: 4 });
    targetListeners.get('unhandledrejection')({ reason: new Error('rejected') });

    const logged = getRecentErrors();
    assert.ok(logged.some((e) => e.scope === 'custom-scope' && e.meta?.filename === 'http://127.0.0.1/app.js'));
    assert.ok(logged.some((e) => e.scope === 'custom-scope' && e.error?.message === 'rejected'));
    uninstall();
    assert.equal(targetListeners.size, 0);
    clearRecentErrors();
  });
});

describe('lib/events.js', () => {
  it('emits and subscribes typed app events and cleans up on unsubscribe', () => {
    const prevWin = globalThis.window;
    const prevCustomEvent = globalThis.CustomEvent;
    const bus = new EventTarget();
    globalThis.window = bus;
    if (typeof globalThis.CustomEvent === 'undefined') {
      globalThis.CustomEvent = class extends Event {
        constructor(type, init) {
          super(type);
          this.detail = init?.detail;
        }
      };
    }

    try {
      const received = [];
      const unsubs = [
        onPairChanged((e) => received.push(['pair', e.detail.pairId])),
        onReaderPairChanged((e) => received.push(['reader-pair', e.detail.pairId])),
        onWordSaved((e) => received.push(['word', e.detail.term])),
        onLibraryChanged((e) => received.push(['lib', e.detail.reason])),
        onReadingModeChanged((e) => received.push(['mode', e.detail.readingMode])),
        onSwitchToPaste((e) => received.push(['paste', e.detail.url])),
        subscribeEvent('diglota:custom', (e) => received.push(['custom', e.detail])),
      ];

      emitPairChanged('en-fr');
      emitReaderPairChanged({ id: 'en-ja' });
      emitWordSaved({ term: 'café' });
      emitLibraryChanged({ reason: 'import' });
      emitReadingModeChanged('fade');
      emitSwitchToPaste({ url: 'https://example.com' });
      emitEvent('diglota:custom', 42);

      assert.deepEqual(received, [
        ['pair', 'en-fr'],
        ['reader-pair', 'en-ja'],
        ['word', 'café'],
        ['lib', 'import'],
        ['mode', 'fade'],
        ['paste', 'https://example.com'],
        ['custom', 42],
      ]);
      assert.equal(APP_EVENTS.PAIR_CHANGED, 'diglota:pair-changed');

      unsubs.forEach((fn) => fn());
      emitPairChanged('en-ko');
      assert.equal(received.length, 7);
    } finally {
      globalThis.window = prevWin;
      globalThis.CustomEvent = prevCustomEvent;
    }
  });
});

describe('lib/default-pair.js', () => {
  it('exports a valid auto-generated en-es DEFAULT_PAIR shape', () => {
    assert.equal(DEFAULT_PAIR.id, 'en-es');
    assert.equal(DEFAULT_PAIR.base.code, 'en');
    assert.equal(DEFAULT_PAIR.target.code, 'es');
    assert.ok(Array.isArray(DEFAULT_PAIR.target.tts_locales));
    assert.ok(DEFAULT_PAIR.target.tts_locales.length > 0);
    assert.equal(typeof DEFAULT_PAIR.reading_aids, 'object');
  });
});

describe('lib/weave-controls.js', () => {
  it('renders weave controls HTML, handles interactions, and logs preview errors via diag.js', async () => {
    clearRecentErrors();
    assert.equal(
      weaveExampleHtml('Hello **mundo** (*world*)', 'es'),
      'Hello <bdi><strong lang="es">mundo</strong></bdi> (<em>world</em>)',
    );

    const options = {
      default_level: 'B1',
      min_ratio: 0.15,
      max_ratio: 0.75,
      levels: [
        { code: 'A2', name: 'Elementary', grammar: 'Present', suggested_ratio: 0.25 },
        { code: 'B1', name: 'Intermediate', grammar: 'Past', suggested_ratio: 0.40 },
      ],
      amounts: [
        { label: 'Light', ratio: 0.20, note: '20%' },
        { label: 'Medium', ratio: 0.40, note: '40%' },
      ],
      weaves: [
        { code: 'chunk', name: 'Phrase weave', blurb: 'Mixes phrases', example: 'One **dos** (*two*)' },
        { code: 'sentence', name: 'Sentence weave', blurb: 'Mixes sentences', example: '**Hola** (*Hi*)' },
      ],
    };
    const choice = { level: 'B1', ratio: 0.40, weave: 'chunk' };
    const html = renderWeaveControlsHtml(options, choice, { targetLabel: 'Spanish', targetLang: 'es' });
    assert.ok(html.includes('id="import-ratio"'));
    assert.ok(html.includes('data-level="B1"'));
    assert.ok(html.includes('data-weave="chunk"'));

    const levelA2 = makeEl('button', { dataset: { level: 'A2' } });
    const levelB1 = makeEl('button', { dataset: { level: 'B1' } });
    const amountLight = makeEl('button', { dataset: { amount: '0.2' } });
    const weaveSent = makeEl('button', { dataset: { weave: 'sentence' } });
    const ratioLabel = makeEl('span', { id: 'ratio-value' });
    const slider = makeEl('input', { id: 'import-ratio', value: '40' });
    const blurb = makeEl('p', { id: 'weave-blurb' });
    const example = makeEl('pre', { id: 'weave-example' });
    const previewBox = makeEl('p', { id: 'import-preview' });

    const root = {
      querySelector(sel) {
        return {
          '#ratio-value': ratioLabel,
          '#import-ratio': slider,
          '#weave-blurb': blurb,
          '#weave-example': example,
          '#import-preview': previewBox,
        }[sel] || null;
      },
      querySelectorAll(sel) {
        return {
          '[data-level]': [levelA2, levelB1],
          '[data-amount]': [amountLight],
          '[data-weave]': [weaveSent],
        }[sel] || [];
      },
    };

    let shouldFail = false;
    let changes = 0;
    const ctrl = bindWeaveControls(root, options, choice, {
      targetLang: 'es',
      onChange: () => { changes += 1; },
      fetchPreview: async () => {
        if (shouldFail) throw new Error('preview offline');
        return { description: 'Estimated ~25% Spanish', ratio: 0.25 };
      },
    });

    await new Promise((r) => setTimeout(r, 10));
    assert.equal(previewBox.textContent, 'Estimated ~25% Spanish');

    await levelA2.trigger('click');
    assert.equal(choice.level, 'A2');
    assert.equal(choice.ratio, 0.25);

    await amountLight.trigger('click');
    assert.equal(choice.ratio, 0.2);

    await weaveSent.trigger('click');
    assert.equal(choice.weave, 'sentence');
    assert.equal(blurb.textContent, 'Mixes sentences');
    assert.ok(changes >= 3);

    shouldFail = true;
    await ctrl.refresh();
    const logs = getRecentErrors();
    assert.ok(logs.some((e) => e.scope === 'weave-controls' && e.level === 'warn' && e.error?.message === 'preview offline'));
    clearRecentErrors();
  });
});

describe('components/modal-shell.js & components/overlays.js', () => {
  it('opens and closes modal, invokes onClose, restores focus, and initializes overlays once', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;

    const triggerBtn = makeEl('button', { id: 'trigger' });
    const modal = makeEl('div', { id: 'modal', hidden: true });
    const modalCard = makeEl('div', { id: 'modal-card' });
    const modalTitle = makeEl('h2', { id: 'modal-title' });
    const modalBody = makeEl('div', { id: 'modal-body' });
    const modalClose = makeEl('button', { id: 'modal-close' });
    modal.querySelector = (sel) => (sel === '.modal-card' ? modalCard : null);

    const els = new Map([
      ['#modal', modal],
      ['#modal-title', modalTitle],
      ['#modal-body', modalBody],
      ['#modal-close', modalClose],
      ['.modal-card', modalCard],
    ]);

    globalThis.document = {
      activeElement: triggerBtn,
      body: { children: [modal, triggerBtn], contains: () => true },
      querySelector: (sel) => els.get(sel) || null,
      querySelectorAll: () => [],
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = { addEventListener() {}, removeEventListener() {} };

    try {
      initModalShell();
      overlays.initOverlays();
      overlays.initOverlays(); // idempotent

      let closedCount = 0;
      openModal('Test Dialog', '<p>Hello</p>', { onClose: () => { closedCount += 1; } });
      assert.equal(modal.hidden, false);
      assert.equal(modalTitle.textContent, 'Test Dialog');
      assert.equal(modalBody.innerHTML, '<p>Hello</p>');

      // Backdrop click closes modal
      await modal.trigger('click', { target: { id: 'modal' } });
      assert.equal(modal.hidden, true);
      assert.equal(closedCount, 1);
      assert.equal(triggerBtn.focused, true);

      // Direct closeModal on already-closed modal is safe
      closeModal();
      assert.equal(typeof overlays.openModal, 'function');
      assert.equal(typeof overlays.closeModal, 'function');
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });
});

describe('components/import-controls.js', () => {
  it('caches loadImportOptions, invalidates cleanly, and renders/wires controls', async () => {
    const prevFetch = globalThis.fetch;
    const prevDoc = globalThis.document;
    let calls = 0;
    globalThis.fetch = async () => {
      calls += 1;
      const payload = {
        default_level: 'B1',
        min_ratio: 0.15,
        max_ratio: 0.75,
        levels: [{ code: 'B1', name: 'Intermediate', grammar: 'Past', suggested_ratio: 0.35 }],
        amounts: [],
        weaves: [],
      };
      return {
        ok: true,
        status: 200,
        headers: { get: () => 'application/json' },
        async json() {
          return payload;
        },
        async text() {
          return JSON.stringify(payload);
        },
      };
    };
    globalThis.document = { querySelector: () => null, querySelectorAll: () => [] };

    try {
      invalidateImportOptions();
      const first = await loadImportOptions();
      const second = await loadImportOptions();
      assert.equal(calls, 1);
      assert.equal(first, second);

      invalidateImportOptions();
      await loadImportOptions();
      assert.equal(calls, 2);

      const html = importControlsHtml(first);
      assert.ok(html.includes('id="import-ratio"'));
      wireImportControls(() => {});
      assert.equal(typeof importChoice.level, 'string');
    } finally {
      invalidateImportOptions();
      globalThis.fetch = prevFetch;
      globalThis.document = prevDoc;
    }
  });

  it('resets stored importLevel when switching to a pair with a different proficiency scale', async () => {
    const prevFetch = globalThis.fetch;
    const prevDoc = globalThis.document;
    const prevStorage = globalThis.localStorage;
    const memStorage = new Map();
    globalThis.localStorage = {
      getItem: (k) => (memStorage.has(k) ? memStorage.get(k) : null),
      setItem: (k, v) => memStorage.set(k, String(v)),
      removeItem: (k) => memStorage.delete(k),
    };
    let activePayload = {
      default_level: 'auto',
      min_ratio: 0.15,
      max_ratio: 0.75,
      levels: [
        { code: 'N5', name: 'Beginner', grammar: 'Basic', suggested_ratio: 0.22 },
        { code: 'N3', name: 'Intermediate', grammar: 'Mid', suggested_ratio: 0.4 },
        { code: 'auto', name: 'Let the app estimate', grammar: 'Auto', suggested_ratio: 0.38 },
      ],
      amounts: [],
      weaves: [],
    };
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      async json() {
        return activePayload;
      },
      async text() {
        return JSON.stringify(activePayload);
      },
    });
    globalThis.document = { querySelector: () => null, querySelectorAll: () => [] };

    try {
      importChoice.level = 'B1';
      store.set('importLevel', 'B1');
      invalidateImportOptions();

      // Switching from CEFR ('B1') to JLPT resets stale level to 'auto'
      const jaOptions = await loadImportOptions();
      assert.equal(importChoice.level, 'auto');
      assert.equal(store.get('importLevel'), 'auto');
      const jaHtml = importControlsHtml(jaOptions);
      assert.ok(jaHtml.includes('data-level="N3"'));

      // Selecting a valid JLPT level is preserved on reload of same scale
      importChoice.level = 'N3';
      store.set('importLevel', 'N3');
      invalidateImportOptions();
      await loadImportOptions();
      assert.equal(importChoice.level, 'N3');

      // Switching from JLPT ('N3') to TOPIK resets to 'auto'
      activePayload = {
        ...activePayload,
        levels: [
          { code: 'TOPIK I-1', name: 'Beginner', grammar: 'Basic', suggested_ratio: 0.22 },
          { code: 'TOPIK II-3', name: 'Intermediate', grammar: 'Mid', suggested_ratio: 0.4 },
          { code: 'auto', name: 'Let the app estimate', grammar: 'Auto', suggested_ratio: 0.38 },
        ],
      };
      invalidateImportOptions();
      const koOptions = await loadImportOptions();
      assert.equal(importChoice.level, 'auto');
      assert.equal(store.get('importLevel'), 'auto');
      assert.ok(importControlsHtml(koOptions).includes('data-level="TOPIK II-3"'));
    } finally {
      importChoice.level = 'auto';
      store.set('importLevel', 'auto');
      invalidateImportOptions();
      globalThis.fetch = prevFetch;
      globalThis.document = prevDoc;
      globalThis.localStorage = prevStorage;
    }
  });
});

describe('modularized language, speech, and library helpers', () => {
  it('exercises language-state, language-stemmer, and language-tokenize directly', () => {
    hydrateLanguage({ active: 'en-es', pairs: [DEFAULT_PAIR] });
    assert.equal(getLanguagePair().id, 'en-es');
    assert.equal(pairLabel(), 'English → Spanish');
    assert.equal(proseDirection('bilingual'), 'ltr');

    assert.equal(typeof stemWord('hablando'), 'string');
    assert.equal(typeof isTargetStopword('el'), 'boolean');
    assert.equal(isTargetStopword('biblioteca'), false);

    assert.equal(foldForCompare('Café'), 'cafe');
    assert.ok(splitSentencePieces('Hola mundo. ¿Qué tal?').length >= 2);
    assert.equal(KANJI_CHAR_RE.test('東京'), true);
    assert.equal(KANJI_CHAR_RE.test('かな'), false);
    assert.equal('«hola!»'.replace(TRIM_PUNCT_RE, ''), 'hola');
    assert.match(blankOut('El café está caliente.', 'café').sentence, /____/);
    assert.ok(dictionaryForm({ term: 'casas', lemma: 'casa' }).includes('casa'));
    assert.ok(highlightIn('El café está caliente.', 'café').includes('café'));
  });

  it('invalidates selectionTarget cache on pair switches, isolates explicit pairs, and short-circuits hanOverlap', () => {
    const enEs = {
      id: 'en-es',
      base: { code: 'en', name: 'English', script: 'latin', accent_chars: '', stopwords: ['the'] },
      target: { code: 'es', name: 'Spanish', script: 'latin', accent_chars: 'ñá', stopwords: ['para'] },
    };
    const enFr = {
      id: 'en-fr',
      base: { code: 'en', name: 'English', script: 'latin', accent_chars: '', stopwords: ['the'] },
      target: { code: 'fr', name: 'French', script: 'latin', accent_chars: 'çœ', stopwords: ['avec'] },
    };
    const zhJa = {
      id: 'zh-ja',
      base: { code: 'zh', name: 'Chinese', script: 'cjk' },
      target: { code: 'ja', name: 'Japanese', script: 'kana' },
    };
    const jaZh = {
      id: 'ja-zh',
      base: { code: 'ja', name: 'Japanese', script: 'kana' },
      target: { code: 'zh', name: 'Chinese', script: 'cjk' },
    };
    const koJa = {
      id: 'ko-ja',
      base: { code: 'ko', name: 'Korean', script: 'hangul' },
      target: { code: 'ja', name: 'Japanese', script: 'kana' },
    };

    hydrateLanguage({ active: 'en-es', pairs: [enEs, enFr, zhJa, jaZh, koJa] });
    assert.equal(selectionTarget('mañana'), 'English');
    assert.equal(selectionTarget('para todos'), 'English');
    assert.equal(selectionTarget('ça marche'), 'Spanish');

    // Explicit ad-hoc pair does not read stale active-pair cache or overwrite active cache
    assert.equal(selectionTarget('ça marche', enFr), 'English');
    assert.equal(selectionTarget('avec toi', enFr), 'English');
    assert.equal(selectionTarget('ça marche'), 'Spanish');

    // Switching active pair invalidates active cache
    hydrateLanguage({ active: 'en-fr', pairs: [enEs, enFr] });
    assert.equal(selectionTarget('ça marche'), 'English');
    assert.equal(selectionTarget('mañana'), 'French');
    assert.equal(selectionTarget('avec toi'), 'English');
    assert.equal(selectionTarget('para todos'), 'French');

    // hanOverlap short-circuit in both directions
    assert.equal(selectionTarget('ひらがな', zhJa), 'Chinese');
    assert.equal(selectionTarget('漢字', zhJa), 'Japanese');
    assert.equal(selectionTarget('ひらがな', jaZh), 'Chinese');
    assert.equal(selectionTarget('漢字', jaZh), 'Japanese');

    // Distinct non-overlap scripts count characters cleanly across repeated calls
    assert.equal(selectionTarget('한국어 日本語かな', koJa), 'Korean');
    assert.equal(selectionTarget('한국어문장 日', koJa), 'Japanese');

    hydrateLanguage({ active: 'en-es', pairs: [DEFAULT_PAIR] });
  });

  it('exercises study-text.js helpers across spaced, non-spaced, and edge inputs', () => {
    hydrateLanguage({ active: 'en-es', pairs: [DEFAULT_PAIR] });
    assert.equal(blankOut('', 'hola'), null);
    assert.equal(blankOut('Hola mundo.', ''), null);
    assert.deepEqual(blankOut('El gato negro duerme.', 'gato negro'), {
      sentence: 'El _____ duerme.',
      kind: 'phrase',
      surface: 'gato negro',
    });
    assert.equal(dictionaryForm({ term: 'casa', lemma: 'casa' }), '');
    assert.match(dictionaryForm({ term: 'hablaba', lemma: 'hablar', pos: 'verb' }), /infinitive.*hablar/);
    assert.match(dictionaryForm({ term: 'casas', lemma: 'casa', pos: 'noun' }), /dictionary form.*casa/);
    assert.equal(highlightIn('A < B & C', '!!!'), 'A &lt; B &amp; C');
    assert.equal(highlightIn('El café está listo.', 'noexiste'), 'El café está listo.');
    assert.equal(highlightIn('私は学校へ行きます。', '学校'), '私は<b>学校</b>へ行きます。');
  });

  it('exercises speech-neural and speech-voices helpers directly', () => {
    assert.equal(isAbortError(Object.assign(new Error('aborted'), { name: 'AbortError' })), true);
    assert.equal(isAbortError(new Error('other')), false);
    updateTtsConfig({ provider: 'openai', ready: true, reachable: true, model: 'tts-1', voices: {} });
    assert.equal(typeof useNeuralTts(), 'boolean');
    assert.equal(typeof prefetchKey('Hola', 'target', 1.0, DEFAULT_PAIR), 'string');
    updateTtsConfig({ provider: 'browser', ready: true, model: '', voices: {} });
    assert.equal(useNeuralTts(), false);

    assert.equal(normalizeLocaleTag('es_MX'), 'es-MX');
    assert.ok(formatBrowserVoiceLabel({ name: 'Paulina', lang: 'es-MX', localService: true }).includes('Paulina'));
    assert.ok(scoreVoice({ name: 'Paulina', lang: 'es-ES', localService: true }, DEFAULT_PAIR.target) > 0);
  });

  it('exercises views/library/focus.js and views/library/actions.js directly', () => {
    const card = makeEl('article', { dataset: { slug: 'demo-slug' } });
    const cardLink = makeEl('a');
    card.querySelector = () => cardLink;
    const h1 = makeEl('h1');
    const view = makeEl('main');
    view.querySelector = (sel) => {
      if (sel.includes('h1')) return h1;
      if (sel.includes('demo-slug')) return card;
      return null;
    };
    view.querySelectorAll = (sel) => (sel.includes('data-slug') ? [card] : []);

    const prevDoc = globalThis.document;
    globalThis.document = {
      activeElement: null,
      contains: () => true,
      body: { contains: () => true },
      querySelector: (sel) => (sel.includes('h1') ? h1 : null),
    };
    try {
      assert.equal(captureLibraryFocus(view), null);
      assert.equal(findCardBySlug(view, 'demo-slug'), card);
      focusEmptyHeadingOrView(view);
      assert.equal(h1.focused, true);

      card.focused = false;
      cardLink.focused = false;
      restoreLibraryFocus(view, null, { slugs: ['demo-slug'] });
      assert.equal(card.focused || cardLink.focused, true);

      view.focused = false;
      focusDismissFallback(view, '#missing');
      assert.equal(view.focused, true);

      // Wiring helpers are safe on empty scopes
      wireOnboardingButtons(view, { onDismissFocus: () => {} });
      wireRemoveLesson(view, view, { onDeleted: () => {}, registerCleanup: () => {} });
      wireWorthSavingButtons(view, { onSaved: () => {} });
    } finally {
      globalThis.document = prevDoc;
    }
  });
});

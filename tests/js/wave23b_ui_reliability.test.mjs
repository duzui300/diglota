import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  APP_EVENTS,
  emitVocabChanged,
  emitWordSaved,
  onVocabChanged,
  onWordSaved,
} from '../../packages/ui/static/js/lib/events.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import {
  refreshDuePill,
  registerRouteCleanup,
  runRouteCleanups,
  setReaderPair,
} from '../../packages/ui/static/js/lib/state.js';
import {
  invalidateGlossary,
  preloadArticleGlossary,
  ensureGlossary,
} from '../../packages/ui/static/js/lib/glossary-cache.js';
import { syncLanguageLabels } from '../../packages/ui/static/js/components/shell.js';
import { lookupWord, paintEntry } from '../../packages/ui/static/js/components/lookup-popover.js';
import { speakBilingualText } from '../../packages/ui/static/js/lib/speech-reader.js';
import { createFileImportController } from '../../packages/ui/static/js/modals/import-file.js';
import { renderPreflightResult } from '../../packages/ui/static/js/modals/import-preflight.js';
import { createPopupCaptureController } from '../../packages/extension/lib/popup-capture.js';
import {
  invalidateLibraryCache,
  viewLibrary,
} from '../../packages/ui/static/js/views/library.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

const EN = { code: 'en', name: 'English', script: 'latin', direction: 'ltr', stopwords: [] };
const ES = { code: 'es', name: 'Spanish', script: 'latin', direction: 'ltr', stopwords: [] };
const FR = { code: 'fr', name: 'French', script: 'latin', direction: 'ltr', stopwords: [] };
const EN_ES = { id: 'en-es', base: EN, target: ES };
const EN_FR = { id: 'en-fr', base: EN, target: FR };

function makeEl(tag = 'div', { id = '', hidden = false, value = '', attrs = {} } = {}) {
  const listeners = new Map();
  const attrMap = new Map(Object.entries(attrs));
  const classes = new Set();
  const el = {
    tagName: tag.toUpperCase(),
    id,
    hidden,
    disabled: false,
    value,
    textContent: '',
    innerHTML: '',
    title: '',
    dataset: {},
    style: {},
    files: [],
    classList: {
      add: (...names) => names.forEach((n) => classes.add(n)),
      remove: (...names) => names.forEach((n) => classes.delete(n)),
      toggle: (name, force) => {
        if (force === undefined) {
          if (classes.has(name)) { classes.delete(name); return false; }
          classes.add(name); return true;
        }
        if (force) classes.add(name); else classes.delete(name);
        return Boolean(force);
      },
      contains: (name) => classes.has(name),
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type);
      if (!list) return;
      const idx = list.indexOf(fn);
      if (idx >= 0) list.splice(idx, 1);
    },
    dispatchEvent(event) {
      const evt = event || { type: '' };
      evt.target = evt.target || el;
      evt.preventDefault = evt.preventDefault || (() => {});
      evt.stopPropagation = evt.stopPropagation || (() => {});
      for (const fn of [...(listeners.get(evt.type) || [])]) fn(evt);
      return true;
    },
    setAttribute(k, v) { attrMap.set(k, String(v)); },
    getAttribute(k) { return attrMap.has(k) ? attrMap.get(k) : null; },
    hasAttribute(k) { return attrMap.has(k); },
    removeAttribute(k) { attrMap.delete(k); },
    focus() {},
    click() { el.dispatchEvent({ type: 'click' }); },
    contains() { return false; },
    closest() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    getBoundingClientRect() { return { top: 0, left: 0, bottom: 20, right: 80, width: 80, height: 20 }; },
  };
  return el;
}

describe('Wave 23B Part 1: Import preflight, visible short-file warnings, and gated offline callout', () => {
  it('places #import-chapter-preview outside #import-chapter-field while keeping ARIA attributes intact', () => {
    const src = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/modals/import-modal.js'), 'utf8');
    const chapterBlockMatch = src.match(/id="import-chapter-field"[\s\S]*?<\/div>\s*<p[^>]*id="import-chapter-preview"/);
    assert.ok(chapterBlockMatch, '#import-chapter-preview should be rendered outside #import-chapter-field');
    assert.match(src, /id="import-chapter-preview"[^>]*role="status"[^>]*aria-live="polite"/);
    assert.match(src, /id="import-chapter"[^>]*aria-describedby="import-chapter-preview"/);
  });

  it('shows single-chapter short-file warning outside hidden chapter field and hides offline callout on HTTP 400', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [EN_ES, EN_FR] });
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;

    const elements = {
      '#import-dropzone': makeEl('div', { id: 'import-dropzone' }),
      '#import-file-input': makeEl('input', { id: 'import-file-input' }),
      '#import-file-status': makeEl('div', { id: 'import-file-status' }),
      '#import-file-error': makeEl('p', { id: 'import-file-error', hidden: true }),
      '#import-chapter-field': makeEl('div', { id: 'import-chapter-field', hidden: true }),
      '#import-chapter': makeEl('select', { id: 'import-chapter', attrs: { 'aria-describedby': 'import-chapter-preview' } }),
      '#import-chapter-preview': makeEl('p', { id: 'import-chapter-preview', hidden: true }),
      '#import-diglot-callout': makeEl('div', { id: 'import-diglot-callout', hidden: true }),
      '#import-title': makeEl('input', { id: 'import-title' }),
      '#import-form': makeEl('div', { id: 'import-form' }),
      '#live-polite': makeEl('div', { id: 'live-polite' }),
      '#live-assertive': makeEl('div', { id: 'live-assertive' }),
    };

    globalThis.document = {
      querySelector: (sel) => elements[sel] || null,
      querySelectorAll: () => [],
      getElementById: (id) => elements[`#${id}`] || null,
    };

    globalThis.fetch = async (url) => {
      if (String(url).includes('/api/import/extract')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers(),
          text: async () => JSON.stringify({
            title: 'Short Notes',
            kind: 'md',
            is_diglot: false,
            chapters: [{ index: 0, title: 'Short Notes', words: 18, preview: '## Read', text: '## Read\n\nToo short.' }],
          }),
        };
      }
      if (String(url).includes('/api/transfer/inspect')) {
        return {
          ok: false,
          status: 400,
          headers: new Headers(),
          text: async () => JSON.stringify({ detail: 'this does not look like a diglot lesson' }),
        };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    };

    let resetCount = 0;
    try {
      const ctrl = createFileImportController({
        applyImportMode: () => {},
        resetSubmitButton: () => { resetCount += 1; },
        findPairById: (id) => (id === 'en-fr' ? EN_FR : EN_ES),
      });

      const fakeFile = {
        name: 'notes.md',
        arrayBuffer: async () => new TextEncoder().encode('## Read\n\nToo short.').buffer,
      };
      elements['#import-file-input'].files = [fakeFile];
      elements['#import-file-input'].dispatchEvent({ type: 'change' });

      await new Promise((r) => setTimeout(r, 20));

      assert.equal(ctrl.isChapterTooShort(), true);
      assert.equal(elements['#import-chapter-field'].hidden, true);
      assert.equal(elements['#import-chapter-preview'].hidden, false);
      assert.match(elements['#import-chapter-preview'].innerHTML, /Choose a longer file\./);
      assert.equal(elements['#import-dropzone'].getAttribute('aria-invalid'), 'true');
      assert.equal(elements['#import-diglot-callout'].hidden, true);
      assert.equal(elements['#import-diglot-callout'].innerHTML, '');
      assert.ok(resetCount > 0);
    } finally {
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
    }
  });

  it('renders Share warnings in offline callout and refreshes cross-pair state on refreshPairState()', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [EN_ES, EN_FR] });
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;

    const elements = {
      '#import-dropzone': makeEl('div', { id: 'import-dropzone' }),
      '#import-file-input': makeEl('input', { id: 'import-file-input' }),
      '#import-file-status': makeEl('div', { id: 'import-file-status' }),
      '#import-file-error': makeEl('p', { id: 'import-file-error', hidden: true }),
      '#import-chapter-field': makeEl('div', { id: 'import-chapter-field', hidden: true }),
      '#import-chapter': makeEl('select', { id: 'import-chapter' }),
      '#import-chapter-preview': makeEl('p', { id: 'import-chapter-preview', hidden: true }),
      '#import-diglot-callout': makeEl('div', { id: 'import-diglot-callout', hidden: true }),
      '#import-title': makeEl('input', { id: 'import-title' }),
      '#import-form': makeEl('div', { id: 'import-form' }),
      '#live-polite': makeEl('div', { id: 'live-polite' }),
    };

    globalThis.document = {
      querySelector: (sel) => elements[sel] || null,
      querySelectorAll: () => [],
      getElementById: (id) => elements[`#${id}`] || null,
    };

    globalThis.fetch = async (url) => {
      if (String(url).includes('/api/import/extract')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers(),
          text: async () => JSON.stringify({
            title: 'Bonjour',
            kind: 'md',
            is_diglot: true,
            chapters: [{ index: 0, title: 'Bonjour', words: 240, preview: 'Bonjour', text: 'diglot/1\n## Read\nBonjour' }],
          }),
        };
      }
      if (String(url).includes('/api/transfer/inspect')) {
        return {
          ok: true,
          status: 200,
          headers: new Headers(),
          text: async () => JSON.stringify({
            ok: true,
            language_pair: 'en-fr',
            intact: false,
            duplicate: { slug: 'bonjour-fr', title: 'Bonjour FR' },
          }),
        };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    };

    try {
      const ctrl = createFileImportController({
        applyImportMode: () => {},
        resetSubmitButton: () => {},
        findPairById: (id) => (id === 'en-fr' ? EN_FR : EN_ES),
      });

      const fakeFile = {
        name: 'bonjour.md',
        arrayBuffer: async () => new TextEncoder().encode('diglot/1\n## Read\nBonjour').buffer,
      };
      elements['#import-file-input'].files = [fakeFile];
      elements['#import-file-input'].dispatchEvent({ type: 'change' });
      await new Promise((r) => setTimeout(r, 20));

      const calloutHtmlBefore = elements['#import-diglot-callout'].innerHTML;
      assert.equal(elements['#import-diglot-callout'].hidden, false);
      assert.match(calloutHtmlBefore, /edited after export/);
      assert.match(calloutHtmlBefore, /Already in your library/);
      assert.match(calloutHtmlBefore, /#\/read\/bonjour-fr/);
      assert.match(calloutHtmlBefore, /import-diglot-switch/);

      // Switch active language pair to en-fr and refresh callout without re-uploading
      hydrateLanguage({ active: 'en-fr', pairs: [EN_ES, EN_FR] });
      ctrl.refreshPairState();
      const calloutHtmlAfter = elements['#import-diglot-callout'].innerHTML;
      assert.doesNotMatch(calloutHtmlAfter, /import-diglot-switch/);
      assert.match(calloutHtmlAfter, /Import offline/);
      assert.match(calloutHtmlAfter, /edited after export/);
      assert.match(calloutHtmlAfter, /Already in your library/);
    } finally {
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
    }
  });

  it('renders non-blocking duplicate notice in Weave preflight and Clipper popup', () => {
    hydrateLanguage({ active: 'en-es', pairs: [EN_ES, EN_FR] });
    const prevDoc = globalThis.document;
    const host = makeEl('div', { id: 'import-link-preflight' });
    const livePolite = makeEl('div', { id: 'live-polite' });
    globalThis.document = {
      querySelector: (sel) => (sel === '#import-link-preflight' ? host : (sel === '#live-polite' ? livePolite : null)),
      querySelectorAll: () => [],
    };

    try {
      renderPreflightResult('link', {
        ok: true,
        title: 'Coffee in Madrid',
        words: 450,
        paragraphs: 6,
        lang: 'en',
        excerpt: 'A morning story.',
        warnings: [],
        duplicate: { slug: 'coffee-madrid', title: 'Coffee in Madrid', match: 'same source' },
      });
      assert.match(host.innerHTML, /Already in your library/);
      assert.match(host.innerHTML, /#\/read\/coffee-madrid/);
      assert.match(host.innerHTML, /You can still weave a new copy/);
    } finally {
      globalThis.document = prevDoc;
    }

    // Clipper popup duplicate notice
    const openedUrls = [];
    const dupLink = makeEl('a');
    const warningsEl = makeEl('div', { id: 'clip-warnings', hidden: true });
    warningsEl.querySelector = (sel) => (sel === '[data-open-duplicate-lesson]' ? dupLink : null);
    const metaEl = makeEl('div', { id: 'clip-meta' });
    const clipDoc = {
      querySelector: (sel) => (sel === '#clip-warnings' ? warningsEl : (sel === '#clip-meta' ? metaEl : null)),
      querySelectorAll: () => [],
    };
    const announcements = [];
    const controller = createPopupCaptureController({
      state: {
        baseUrl: 'http://127.0.0.1:8787',
        mode: 'page',
        lastAnnouncements: new Map(),
      },
      doc: clipDoc,
      chromeApi: {
        tabs: { create: (opts) => openedUrls.push(opts.url) },
      },
      announceOnce: (key, msg) => announcements.push({ key, msg }),
    });

    controller.renderInspectMeta(
      {
        words: 320,
        paragraphs: 4,
        source_url: 'https://example.com/coffee',
        warnings: [],
        duplicate: { slug: 'coffee-madrid', title: 'Coffee in Madrid', match: 'same source' },
      },
      'https://example.com/coffee',
    );

    assert.equal(warningsEl.hidden, false);
    assert.match(warningsEl.innerHTML, /clip-duplicate-notice/);
    assert.match(warningsEl.innerHTML, /http:\/\/127\.0\.0\.1:8787\/#\/read\/coffee-madrid/);
    assert.ok(announcements.some((a) => a.key === 'clip-duplicate'));
    dupLink.click();
    assert.deepEqual(openedUrls, ['http://127.0.0.1:8787/#/read/coffee-madrid']);
  });
});

describe('Wave 23B Part 2: Bilingual playback mismatch guard & VOCAB_CHANGED bus', () => {
  it('falls back to inferBilingualRuns in speakBilingualText when runs do not match edited text', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [EN_ES] });
    const prevWin = globalThis.window;
    const prevUtter = globalThis.SpeechSynthesisUtterance;
    const spoken = [];

    class FakeUtterance {
      constructor(text) {
        this.text = text;
        this.lang = '';
        this.rate = 1;
      }
    }
    globalThis.SpeechSynthesisUtterance = FakeUtterance;
    globalThis.window = {
      speechSynthesis: {
        getVoices: () => [],
        cancel: () => {},
        speak: (utter) => {
          spoken.push({ text: utter.text, lang: utter.lang });
          setTimeout(() => utter.onend?.(), 0);
        },
      },
    };

    try {
      await speakBilingualText('We visited el museo yesterday.', {
        runs: [
          { role: 'base', text: 'I ordered' },
          { role: 'target', text: 'un café' },
        ],
        term: 'el museo',
        pair: EN_ES,
        provider: 'browser',
      });
      assert.deepEqual(
        spoken.map((s) => ({ text: s.text, langPrefix: String(s.lang).toLowerCase().split(/[-_]/)[0] })),
        [
          { text: 'We visited', langPrefix: 'en' },
          { text: 'el museo', langPrefix: 'es' },
          { text: 'yesterday.', langPrefix: 'en' },
        ],
      );

      spoken.length = 0;
      await speakBilingualText('I ordered un café.', {
        runs: [
          { role: 'base', text: 'I ordered' },
          { role: 'target', text: 'un café' },
        ],
        term: 'un café',
        pair: EN_ES,
        provider: 'browser',
      });
      assert.deepEqual(
        spoken.map((s) => s.text),
        ['I ordered', 'un café'],
      );
    } finally {
      globalThis.window = prevWin;
      globalThis.SpeechSynthesisUtterance = prevUtter;
    }
  });

  it('routes emitWordSaved and emitVocabChanged through VOCAB_CHANGED while preserving WORD_SAVED', () => {
    const prevWin = globalThis.window;
    const prevCustomEvent = globalThis.CustomEvent;
    const target = new EventTarget();
    globalThis.window = target;
    if (typeof globalThis.CustomEvent === 'undefined') {
      globalThis.CustomEvent = class CustomEvent extends Event {
        constructor(type, init = {}) {
          super(type);
          this.detail = init.detail;
        }
      };
    }

    const savedEvents = [];
    const vocabEvents = [];
    const offSaved = onWordSaved((e) => savedEvents.push(e.detail));
    const offVocab = onVocabChanged((e) => vocabEvents.push(e.detail));

    try {
      assert.equal(APP_EVENTS.VOCAB_CHANGED, 'diglota:vocab-changed');
      emitWordSaved({ term: 'café' });
      emitVocabChanged({ action: 'edit', wordId: '7' });
      emitVocabChanged({ action: 'delete', wordId: '7' });

      assert.equal(savedEvents.length, 1);
      assert.equal(savedEvents[0].term, 'café');
      assert.deepEqual(
        vocabEvents.map((d) => d.action),
        ['save', 'edit', 'delete'],
      );
    } finally {
      offSaved();
      offVocab();
      globalThis.window = prevWin;
      globalThis.CustomEvent = prevCustomEvent;
    }
  });

  it('verifies cards.js emits VOCAB_CHANGED on edit and delete and main.js invalidates glossary + palette words', () => {
    const cardsSrc = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/views/cards.js'), 'utf8');
    const mainSrc = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/main.js'), 'utf8');
    assert.match(cardsSrc, /emitVocabChanged\(\{\s*action:\s*'edit'/);
    assert.match(cardsSrc, /emitVocabChanged\(\{\s*action:\s*'delete'/);
    assert.match(mainSrc, /onVocabChanged\([\s\S]*invalidateGlossary\(\)[\s\S]*invalidatePaletteCache\('words'\)/);
  });
});

describe('Wave 23B Part 3: Navigation races, cross-pair labels, and cross-pair glossary lookups', () => {
  it('guards main.js route() with a generation counter before title/focus sync and error fallback', () => {
    const mainSrc = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/main.js'), 'utf8');
    assert.match(mainSrc, /let routeGen = 0;/);
    assert.match(mainSrc, /const gen = \+\+routeGen;/);
    assert.match(mainSrc, /if \(gen !== routeGen\) return;\s*syncRouteTitleAndFocus/);
    assert.match(mainSrc, /catch \(err\) \{\s*if \(gen !== routeGen \|\| err\?\.name === 'AbortError'\) return;/);
  });

  it('aborts stale viewLibrary fetches on route cleanup and cancels revalidation on invalidateLibraryCache', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [EN_ES, EN_FR] });
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;
    const prevLoc = globalThis.location;

    const view = makeEl('main', { id: 'view' });
    const readerBar = makeEl('div', { id: 'reader-bar' });
    const livePolite = makeEl('div', { id: 'live-polite' });
    const body = makeEl('body');
    body.appendChild = () => {};
    globalThis.document = {
      body,
      createElement: (tag) => makeEl(tag),
      querySelector: (sel) => (sel === '#view' ? view : (sel === '#reader-bar' ? readerBar : (sel === '#live-polite' ? livePolite : null))),
      querySelectorAll: () => [],
      getElementById: () => null,
    };
    globalThis.location = { hash: '#/library' };

    const capturedSignals = [];
    let resolveFetch;
    globalThis.fetch = (_url, init = {}) => new Promise((resolve, reject) => {
      capturedSignals.push(init.signal);
      if (init.signal) {
        init.signal.addEventListener('abort', () => {
          const err = new Error('Aborted');
          err.name = 'AbortError';
          reject(err);
        });
      }
      resolveFetch = resolve;
    });

    try {
      invalidateLibraryCache();
      const pending = viewLibrary();
      await Promise.resolve();
      assert.equal(capturedSignals.length, 1);
      assert.equal(capturedSignals[0].aborted, false);

      // Navigate away to Reader before /api/library resolves
      globalThis.location.hash = '#/read/some-article';
      runRouteCleanups();
      view.innerHTML = '<h1>Reader Article</h1>';

      assert.equal(capturedSignals[0].aborted, true);
      await pending;
      assert.equal(view.innerHTML, '<h1>Reader Article</h1>');

      // Seed cache, then trigger background revalidation and switch pair (invalidateLibraryCache)
      globalThis.location.hash = '#/library';
      globalThis.fetch = async () => ({
        ok: true,
        status: 200,
        headers: new Headers(),
        text: async () => JSON.stringify({ articles: [], words: 0 }),
      });
      await viewLibrary();

      // Now second viewLibrary hits cache and starts revalidateLibrary
      const revalSignals = [];
      let resolveReval;
      globalThis.fetch = (_url, init = {}) => new Promise((resolve) => {
        revalSignals.push(init.signal);
        resolveReval = resolve;
      });
      await viewLibrary();
      assert.equal(revalSignals.length, 1);
      assert.equal(revalSignals[0].aborted, false);

      invalidateLibraryCache();
      assert.equal(revalSignals[0].aborted, true);
      resolveReval({
        ok: true,
        status: 200,
        headers: new Headers(),
        text: async () => JSON.stringify({ articles: [{ slug: 'stale-es', title: 'Stale ES', stats: {} }], words: 1 }),
      });
      await new Promise((r) => setTimeout(r, 10));
      assert.doesNotMatch(view.innerHTML, /Stale ES/);
    } finally {
      invalidateLibraryCache();
      runRouteCleanups();
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
      globalThis.location = prevLoc;
    }
  });

  it('resolves reader and player button labels from effective reader pair while keeping global selects bound to active pair', () => {
    const prevDoc = globalThis.document;
    const elements = new Map();
    for (const id of ['btn-mode-fade', 'btn-mode-target', 'player-target-only', 'pair-base', 'pair-target', 'pair-switcher']) {
      elements.set(id, makeEl('button', { id }));
    }
    globalThis.document = {
      title: 'Diglota',
      documentElement: { lang: '' },
      getElementById: (id) => elements.get(id) || null,
    };

    try {
      hydrateLanguage({ active: 'en-es', pairs: [EN_ES, EN_FR], profiles: [EN, ES, FR] });
      setReaderPair(EN_FR);
      syncLanguageLabels();

      assert.equal(elements.get('btn-mode-fade').textContent, 'Fade English');
      assert.equal(elements.get('btn-mode-target').textContent, 'French only');
      assert.equal(elements.get('player-target-only').textContent, 'French only');
      assert.equal(elements.get('pair-base').value, 'en');
      assert.equal(elements.get('pair-target').value, 'es');
      assert.equal(elements.get('pair-switcher').value, 'en-es');

      setReaderPair(null);
      syncLanguageLabels();
      assert.equal(elements.get('btn-mode-target').textContent, 'Spanish only');
      assert.equal(elements.get('player-target-only').textContent, 'Spanish only');
    } finally {
      setReaderPair(null);
      globalThis.document = prevDoc;
    }
  });

  it('uses preloaded article glossary for cross-pair lookupWord without leaking global glossary entries', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [EN_ES, EN_FR] });
    invalidateGlossary();

    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;
    const prevWin = globalThis.window;

    const popEls = {
      '#popover': makeEl('div', { id: 'popover', hidden: true }),
      '#pop-term': makeEl('div', { id: 'pop-term' }),
      '#pop-sub': makeEl('div', { id: 'pop-sub' }),
      '#pop-body': makeEl('div', { id: 'pop-body' }),
      '#pop-actions': makeEl('div', { id: 'pop-actions' }),
      '#pop-hear': makeEl('button', { id: 'pop-hear' }),
      '#pop-say': makeEl('button', { id: 'pop-say' }),
      '#pop-explain': makeEl('button', { id: 'pop-explain' }),
      '#pop-save': makeEl('button', { id: 'pop-save' }),
      '#pop-deep': makeEl('button', { id: 'pop-deep' }),
      '#live-polite': makeEl('div', { id: 'live-polite' }),
    };
    const popBody = makeEl('body');
    popBody.appendChild = () => {};
    globalThis.document = {
      body: popBody,
      createElement: (tag) => makeEl(tag),
      querySelector: (sel) => popEls[sel] || null,
      querySelectorAll: () => [],
      getElementById: (id) => popEls[`#${id}`] || null,
      activeElement: null,
    };
    globalThis.window = { innerWidth: 1024, innerHeight: 768, scrollX: 0, scrollY: 0 };

    let resolveLookup;
    globalThis.fetch = (url) => {
      if (String(url) === '/api/glossary') {
        return Promise.resolve({
          ok: true,
          status: 200,
          headers: new Headers(),
          text: async () => JSON.stringify({
            entries: {
              'w:pain': [{ term: 'pain', gloss: 'GLOBAL SPANISH LEAK', source: 'your deck' }],
            },
          }),
        });
      }
      if (String(url) === '/api/glossary/article/paris-cafe') {
        return Promise.resolve({
          ok: true,
          status: 200,
          headers: new Headers(),
          text: async () => JSON.stringify({
            entries: {
              'w:bonjour': [{ term: 'bonjour', gloss: 'hello (article glossary)', source: 'article' }],
            },
            ipa: {},
          }),
        });
      }
      if (String(url) === '/api/word/lookup') {
        return new Promise((resolve) => {
          resolveLookup = resolve;
        });
      }
      throw new Error(`Unexpected fetch: ${url}`);
    };

    try {
      await ensureGlossary();
      await preloadArticleGlossary('paris-cafe');

      const anchor = makeEl('span');
      const p1 = lookupWord('bonjour', 'Bonjour tout le monde.', 'paris-cafe', anchor, new Set(), { pair: EN_FR });
      // Provisional entry from preloaded article glossary renders immediately before /api/word/lookup resolves
      assert.match(popEls['#pop-body'].innerHTML, /hello \(article glossary\)/);
      resolveLookup({
        ok: true,
        status: 200,
        headers: new Headers(),
        text: async () => JSON.stringify({ term: 'bonjour', gloss: 'good day' }),
      });
      await p1;

      // Global en-es glossary entry must NOT leak into cross-pair en-fr lookup
      const anchor2 = makeEl('span');
      const p2 = lookupWord('pain', 'Du pain frais.', 'paris-cafe', anchor2, new Set(), { pair: EN_FR });
      assert.doesNotMatch(popEls['#pop-body'].innerHTML, /GLOBAL SPANISH LEAK/);
      resolveLookup({
        ok: true,
        status: 200,
        headers: new Headers(),
        text: async () => JSON.stringify({ term: 'pain', gloss: 'bread' }),
      });
      await p2;
    } finally {
      invalidateGlossary();
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
      globalThis.window = prevWin;
    }
  });
});

describe('Lookup popover deep fallback and AI action readiness gating', () => {
  function setupPopoverDom() {
    const popEls = {
      '#popover': makeEl('div', { id: 'popover', hidden: true }),
      '#pop-term': makeEl('div', { id: 'pop-term' }),
      '#pop-sub': makeEl('div', { id: 'pop-sub' }),
      '#pop-body': makeEl('div', { id: 'pop-body' }),
      '#pop-actions': makeEl('div', { id: 'pop-actions' }),
      '#live-polite': makeEl('div', { id: 'live-polite' }),
      '#live-assertive': makeEl('div', { id: 'live-assertive' }),
    };
    const dynamicButtons = {};
    const bindButtonsFromHtml = (html) => {
      for (const id of ['pop-save', 'pop-say', 'pop-deep', 'pop-explain', 'pop-retry']) {
        if (String(html).includes(`id="${id}"`)) {
          dynamicButtons[`#${id}`] = makeEl('button', { id });
        }
      }
    };
    const origActions = popEls['#pop-actions'];
    let actionsHtml = '';
    Object.defineProperty(origActions, 'innerHTML', {
      get: () => actionsHtml,
      set: (v) => {
        actionsHtml = String(v);
        for (const id of ['pop-save', 'pop-say', 'pop-deep', 'pop-explain']) {
          delete dynamicButtons[`#${id}`];
        }
        bindButtonsFromHtml(actionsHtml);
      },
    });
    const origBody = popEls['#pop-body'];
    let bodyHtml = '';
    Object.defineProperty(origBody, 'innerHTML', {
      get: () => bodyHtml,
      set: (v) => {
        bodyHtml = String(v);
        delete dynamicButtons['#pop-retry'];
        bindButtonsFromHtml(bodyHtml);
      },
    });
    origBody.insertAdjacentHTML = (_pos, html) => {
      bodyHtml += String(html);
      bindButtonsFromHtml(html);
    };

    const body = makeEl('body');
    body.appendChild = () => {};
    globalThis.document = {
      body,
      createElement: (tag) => makeEl(tag),
      querySelector: (sel) => dynamicButtons[sel] || popEls[sel] || null,
      querySelectorAll: () => [],
      getElementById: (id) => dynamicButtons[`#${id}`] || popEls[`#${id}`] || null,
      activeElement: null,
    };
    globalThis.window = { innerWidth: 1024, innerHeight: 768, scrollX: 0, scrollY: 0 };
    return { popEls, dynamicButtons };
  }

  it('restores offline entry with Save word and Hear it intact on deep lookup error and supports inline retry', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [EN_ES] });
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;
    const prevWin = globalThis.window;
    const { popEls, dynamicButtons } = setupPopoverDom();

    let lookupAttempt = 0;
    const requests = [];
    globalThis.fetch = async (url, init = {}) => {
      if (String(url) === '/api/status') {
        return {
          ok: true,
          status: 200,
          headers: new Headers(),
          text: async () => JSON.stringify({ llm: { ready: true, lookup: { ready: true } } }),
        };
      }
      if (String(url) === '/api/word/lookup') {
        const body = JSON.parse(init.body || '{}');
        requests.push(body);
        lookupAttempt += 1;
        if (lookupAttempt === 1) {
          // Non-retryable unconfigured tutor error
          return {
            ok: true,
            status: 200,
            headers: new Headers(),
            text: async () => JSON.stringify({
              term: 'casa',
              gloss: null,
              error: 'full entry requires an AI model; configure a default or lookup model in Settings',
              retryable: false,
            }),
          };
        }
        if (lookupAttempt === 2) {
          // Network failure -> retryable
          throw new Error('Network unavailable');
        }
        // Retry succeeds with full model entry
        return {
          ok: true,
          status: 200,
          headers: new Headers(),
          text: async () => JSON.stringify({
            term: 'casa',
            lemma: 'casa',
            gloss: 'house; home',
            note: 'Feminine noun.',
            model: true,
          }),
        };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    };

    try {
      await refreshDuePill();
      const anchor = makeEl('span');
      const offlineEntry = { term: 'casa', lemma: 'casa', gloss: 'house (offline)', source: 'glossary' };

      // Initial paint of working offline entry
      paintEntry(offlineEntry, {
        word: 'casa',
        sentence: 'La casa es grande.',
        slug: 'demo',
        anchor,
        savedTerm: new Set(),
        provisional: false,
        pair: EN_ES,
      });
      assert.ok(dynamicButtons['#pop-deep'], 'Full entry button should be present');
      assert.ok(dynamicButtons['#pop-save'], 'Save word button should be present');
      assert.ok(dynamicButtons['#pop-say'], 'Hear it button should be present');

      // 1. Non-retryable deep error restores offline entry + Save word + Hear it, shows inline notice without Retry.
      await lookupWord('casa', 'La casa es grande.', 'demo', anchor, new Set(), {
        deep: true,
        pair: EN_ES,
        fallbackEntry: offlineEntry,
      });
      assert.equal(requests.length, 1);
      assert.equal(requests[0].deep, true);
      assert.match(popEls['#pop-body'].innerHTML, /house \(offline\)/);
      assert.match(popEls['#pop-body'].innerHTML, /configure a default or lookup model in Settings/);
      assert.ok(dynamicButtons['#pop-save'], 'Save word must remain intact after deep failure');
      assert.ok(dynamicButtons['#pop-say'], 'Hear it must remain intact after deep failure');
      assert.equal(dynamicButtons['#pop-retry'], undefined, 'non-retryable error must not show Retry');

      // 2. Network error on deep lookup restores offline entry + renders inline Retry button.
      await lookupWord('casa', 'La casa es grande.', 'demo', anchor, new Set(), {
        deep: true,
        pair: EN_ES,
        fallbackEntry: offlineEntry,
      });
      assert.match(popEls['#pop-body'].innerHTML, /house \(offline\)/);
      assert.match(popEls['#pop-body'].innerHTML, /Network unavailable/);
      assert.ok(dynamicButtons['#pop-save'], 'Save word must remain intact after network failure');
      assert.ok(dynamicButtons['#pop-say'], 'Hear it must remain intact after network failure');
      assert.ok(dynamicButtons['#pop-retry'], 'retryable network error must render inline Retry button');

      // 3. Clicking inline Retry triggers fresh deep lookup and paints full entry on success.
      dynamicButtons['#pop-retry'].click();
      await new Promise((r) => setTimeout(r, 20));
      assert.equal(requests.length, 3);
      assert.equal(requests[2].deep, true);
      assert.equal(requests[2].fresh, true);
      assert.match(popEls['#pop-body'].innerHTML, /house; home/);
      assert.match(popEls['#pop-body'].innerHTML, /Feminine noun\./);
    } finally {
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
      globalThis.window = prevWin;
    }
  });

  it('hides #pop-deep and #pop-explain when statusInfo llm readiness flags are false', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [EN_ES] });
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;
    const prevWin = globalThis.window;
    const { dynamicButtons } = setupPopoverDom();

    let statusPayload = { llm: { ready: false, lookup: { ready: false } } };
    globalThis.fetch = async (url) => {
      if (String(url) === '/api/status') {
        return {
          ok: true,
          status: 200,
          headers: new Headers(),
          text: async () => JSON.stringify(statusPayload),
        };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    };

    try {
      const anchor = makeEl('span');
      const entry = { term: 'casa', lemma: 'casa', gloss: 'house', source: 'glossary' };
      const ctx = {
        word: 'casa',
        sentence: 'La casa.',
        slug: 'demo',
        anchor,
        savedTerm: new Set(),
        provisional: false,
        pair: EN_ES,
      };

      // Both AI endpoints unavailable -> hide both #pop-deep and #pop-explain, keep Save & Hear.
      await refreshDuePill();
      paintEntry(entry, ctx);
      assert.ok(dynamicButtons['#pop-save']);
      assert.ok(dynamicButtons['#pop-say']);
      assert.equal(dynamicButtons['#pop-deep'], undefined);
      assert.equal(dynamicButtons['#pop-explain'], undefined);

      // Lookup-only override ready while default tutor is not -> show #pop-deep, hide #pop-explain.
      statusPayload = { llm: { ready: false, lookup: { ready: true } } };
      await refreshDuePill();
      paintEntry(entry, ctx);
      assert.ok(dynamicButtons['#pop-deep']);
      assert.equal(dynamicButtons['#pop-explain'], undefined);

      // Reset statusInfo to ready/unset so subsequent tests are unaffected.
      statusPayload = {};
      await refreshDuePill();
      paintEntry(entry, ctx);
      assert.ok(dynamicButtons['#pop-deep']);
      assert.ok(dynamicButtons['#pop-explain']);
    } finally {
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
      globalThis.window = prevWin;
    }
  });
});

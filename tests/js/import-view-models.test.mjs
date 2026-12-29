import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  findPairById,
  hydrateLanguage,
} from '../../packages/ui/static/js/lib/language.js';
import { buildShareWarnings } from '../../packages/ui/static/js/lib/share-warnings.js';
import {
  buildChapterOptionsHtml,
  buildChapterSelectionModel,
  buildDiglotCalloutModel,
  buildFileStatusText,
  buildLinkImportBody,
  buildPreflightErrorModel,
  buildPreflightResultModel,
  MAX_TEXT_CHARS,
  MAX_TITLE_CHARS,
  MAX_URL_CHARS,
  MIN_SOURCE_WORDS,
  validateImportInputValues,
  validatePreflightInputValues,
} from '../../packages/ui/static/js/lib/import-view-models.js';
import { buildShareWarnings as shareModalBuildShareWarnings } from '../../packages/ui/static/js/modals/share-modal.js';
import {
  createPreflightRunner,
  findPairById as preflightFindPairById,
  primaryLangSubtag as preflightPrimaryLangSubtag,
  renderPreflightResult,
} from '../../packages/ui/static/js/modals/import-preflight.js';
import {
  createFileImportController,
} from '../../packages/ui/static/js/modals/import-file.js';
import {
  findPairById as modalFindPairById,
  openImport,
  primaryLangSubtag as modalPrimaryLangSubtag,
} from '../../packages/ui/static/js/modals/import-modal.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '../..');

const EN = { code: 'en', name: 'English', script: 'latin', direction: 'ltr', stopwords: [] };
const ES = { code: 'es', name: 'Spanish', script: 'latin', direction: 'ltr', stopwords: [] };
const FR = { code: 'fr', name: 'French', script: 'latin', direction: 'ltr', stopwords: [] };
const EN_ES = { id: 'en-es', base: EN, target: ES };
const EN_FR = { id: 'en-fr', base: EN, target: FR };
const FR_ES = { id: 'fr-es', base: FR, target: ES };

function makeNode(tag = 'div', { id = '', value = '', hidden = false, dataset = {}, textContent = '' } = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set();
  return {
    tagName: tag.toUpperCase(),
    id,
    value,
    hidden,
    disabled: false,
    textContent,
    innerHTML: '',
    focusedCount: 0,
    files: [],
    dataset: { ...dataset },
    style: {},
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
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    async trigger(type, event = {}) {
      for (const fn of [...(listeners.get(type) || [])]) {
        await fn({ target: this, preventDefault() {}, stopPropagation() {}, ...event });
      }
    },
    focus() { this.focusedCount += 1; },
    contains(other) { return other === this; },
    closest() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
}

describe('Shared helpers & modal facade compatibility exports', () => {
  it('re-exports findPairById, primaryLangSubtag, and buildShareWarnings cleanly with zero cross-modal imports', () => {
    assert.equal(preflightFindPairById, findPairById);
    assert.equal(modalFindPairById, findPairById);
    assert.equal(shareModalBuildShareWarnings, buildShareWarnings);
    assert.equal(preflightPrimaryLangSubtag, modalPrimaryLangSubtag);

    const shareSrc = fs.readFileSync(path.join(REPO_ROOT, 'packages/ui/static/js/modals/share-modal.js'), 'utf8');
    const fileSrc = fs.readFileSync(path.join(REPO_ROOT, 'packages/ui/static/js/modals/import-file.js'), 'utf8');
    const preflightSrc = fs.readFileSync(path.join(REPO_ROOT, 'packages/ui/static/js/modals/import-preflight.js'), 'utf8');

    assert.match(shareSrc, /from\s+['"]\.\.\/lib\/language\.js['"]/);
    assert.doesNotMatch(shareSrc, /from\s+['"]\.\/import-preflight\.js['"]/);
    assert.doesNotMatch(shareSrc, /from\s+['"]\.\/import-file\.js['"]/);

    assert.match(fileSrc, /buildShareWarnings[^;]*from\s+['"]\.\.\/lib\/share-warnings\.js['"]/);
    assert.doesNotMatch(fileSrc, /from\s+['"]\.\/share-modal\.js['"]/);
    assert.doesNotMatch(fileSrc, /from\s+['"]\.\/import-preflight\.js['"]/);

    assert.doesNotMatch(preflightSrc, /from\s+['"]\.\/share-modal\.js['"]/);
    assert.doesNotMatch(preflightSrc, /from\s+['"]\.\/import-file\.js['"]/);
    assert.doesNotMatch(preflightSrc, /#import-pair-select/);
    assert.doesNotMatch(preflightSrc, /switchSource/);
    assert.doesNotMatch(preflightSrc, /dispatchEvent\s*\(\s*new\s+Event\s*\(\s*['"]change['"]/);
  });
});

describe('Pure import view-model builders', () => {
  it('builds diglot callout markup and announcement from one shared model', () => {
    assert.equal(buildDiglotCalloutModel(null), null);
    assert.equal(buildDiglotCalloutModel({ ok: false }), null);

    const samePair = buildDiglotCalloutModel(
      { ok: true, language_pair: 'en-es', intact: true },
      { activePair: EN_ES, findPairById: (id) => (id === 'en-es' ? EN_ES : null) },
    );
    assert.equal(samePair.isCrossPair, false);
    assert.match(samePair.html, /Ready-made lesson detected \(English → Spanish\)\./);
    assert.match(samePair.html, /id="import-diglot-direct">Import offline/);
    assert.equal(
      samePair.announcement,
      'Ready-made lesson detected (English → Spanish). Import directly into your library with no AI model needed.',
    );

    const crossPair = buildDiglotCalloutModel(
      {
        ok: true,
        language_pair: 'en-fr',
        intact: false,
        duplicate: { slug: 'dup-1', title: 'Duplicate <Story>' },
      },
      { activePair: EN_ES, findPairById: (id) => (id === 'en-fr' ? EN_FR : null) },
    );
    assert.equal(crossPair.isCrossPair, true);
    assert.match(crossPair.html, /id="import-diglot-switch"/);
    assert.match(crossPair.html, /edited after export/);
    assert.match(crossPair.html, /Duplicate &lt;Story&gt;/);
    assert.ok(crossPair.announcement.includes(crossPair.headline));
    assert.ok(crossPair.announcement.includes(crossPair.subtext));
    assert.ok(crossPair.announcement.includes('This lesson was edited after export.'));
    assert.ok(crossPair.announcement.includes('Already in your library: matches Duplicate <Story>.'));
  });

  it('builds chapter options, file status text, and chapter validation models', () => {
    const tooLongText = 'a'.repeat(MAX_TEXT_CHARS + 5);
    const chapters = [
      { title: 'Intro', words: 40, text: 'short text' },
      { title: 'Main', words: 250, text: 'valid prose', preview: 'Once upon a time' },
      { title: 'Epic', words: 5000, text: tooLongText },
    ];

    const optsHtml = buildChapterOptionsHtml(chapters);
    assert.match(optsHtml, /Chapter 1: Intro \(40 words — too short\)/);
    assert.match(optsHtml, /Chapter 2: Main \(250 words\)/);
    assert.match(optsHtml, /Chapter 3: Epic \(5,000 words — too long\)/);

    assert.equal(buildFileStatusText('book.epub', chapters), 'book.epub (3 chapters, 5,290 words)');
    assert.equal(buildFileStatusText('note.txt', [chapters[1]]), 'note.txt (250 words)');

    assert.equal(buildChapterSelectionModel(null, 0), null);

    const shortMulti = buildChapterSelectionModel({ title: 'Book', chapters }, 0);
    assert.equal(shortMulti.tooShort, true);
    assert.equal(shortMulti.tooLong, false);
    assert.equal(shortMulti.isBlocked, true);
    assert.equal(shortMulti.title, 'Book: Intro');
    assert.match(shortMulti.warningText, new RegExp(`minimum ${MIN_SOURCE_WORDS} words required\\)\\. Pick another chapter\\.`));
    assert.equal(shortMulti.announcement, shortMulti.warningText);

    const validMulti = buildChapterSelectionModel({ title: 'Book', chapters }, 1);
    assert.equal(validMulti.isBlocked, false);
    assert.equal(validMulti.previewText, '250 words — Once upon a time');
    assert.equal(validMulti.announcement, '');

    const longSingle = buildChapterSelectionModel(
      { title: 'T'.repeat(MAX_TITLE_CHARS + 20), chapters: [{ title: '', words: 5000, text: tooLongText }] },
      0,
    );
    assert.equal(longSingle.tooLong, true);
    assert.equal(longSingle.title.length, MAX_TITLE_CHARS);
    assert.match(longSingle.warningText, /Split the file into smaller parts\./);

    const shortSingle = buildChapterSelectionModel(
      { title: 'Short', chapters: [{ title: 'Short', words: 12, text: 'tiny' }] },
      0,
    );
    assert.equal(shortSingle.tooShort, true);
    assert.match(shortSingle.warningText, /Choose a longer file\./);
  });

  it('builds preflight result and error models and validates input limits', () => {
    assert.equal(buildPreflightResultModel(null), null);

    const model = buildPreflightResultModel(
      {
        title: 'Le Monde',
        words: 420,
        paragraphs: 5,
        lang: 'fr',
        excerpt: 'Un article',
        warnings: ['Trimmed footer.'],
        duplicate: { slug: 'le-monde', title: 'Le Monde' },
      },
      { activePair: EN_ES, supportedPairs: [EN_ES, FR_ES] },
    );
    assert.match(model.html, /data-preflight-switch-pair="fr-es"/);
    assert.match(model.html, /Trimmed footer\./);
    assert.match(model.html, /Already in your library/);
    assert.equal(model.hasLangMismatch, true);
    assert.equal(model.hasDuplicate, true);
    assert.equal(model.requiresConfirmation, true);
    assert.match(model.pauseAnnouncement, /Weave paused\./);
    assert.match(model.pauseAnnouncement, /Detected fr/);
    assert.match(model.pauseAnnouncement, /Already in your library: matches Le Monde\./);
    assert.match(model.pauseAnnouncement, /Weave anyway/);
    assert.match(model.announcement, /Le Monde: 420 words, 5 paragraphs, ready to weave\./);
    assert.match(model.announcement, /Trimmed footer\./);
    assert.match(model.announcement, /Detected fr, which differs from your active base language English\./);
    assert.match(model.announcement, /Already in your library: matches Le Monde\./);

    const cleanModel = buildPreflightResultModel(
      {
        title: 'Clean Story',
        words: 300,
        paragraphs: 4,
        lang: 'en-US',
        warnings: ['Trimmed sidebar.'],
      },
      { activePair: EN_ES, supportedPairs: [EN_ES, FR_ES] },
    );
    assert.equal(cleanModel.hasLangMismatch, false);
    assert.equal(cleanModel.hasDuplicate, false);
    assert.equal(cleanModel.requiresConfirmation, false);
    assert.equal(cleanModel.pauseAnnouncement, '');

    const dupOnlyModel = buildPreflightResultModel(
      {
        title: 'Dup Story',
        words: 300,
        paragraphs: 4,
        lang: 'en',
        duplicate: { slug: 'dup-story', title: 'Dup Story' },
      },
      { activePair: EN_ES, supportedPairs: [EN_ES, FR_ES] },
    );
    assert.equal(dupOnlyModel.hasLangMismatch, false);
    assert.equal(dupOnlyModel.hasDuplicate, true);
    assert.equal(dupOnlyModel.requiresConfirmation, true);
    assert.match(dupOnlyModel.pauseAnnouncement, /Already in your library: matches Dup Story\./);

    const linkErr = buildPreflightErrorModel('link', new Error('Paywall'));
    assert.equal(linkErr.canSwitchToPaste, true);
    assert.match(linkErr.html, /id="import-preflight-paste"/);
    assert.equal(linkErr.announcement, 'Paywall');

    const pasteErr = buildPreflightErrorModel('paste', null);
    assert.equal(pasteErr.canSwitchToPaste, false);
    assert.doesNotMatch(pasteErr.html, /import-preflight-paste/);
    assert.equal(pasteErr.announcement, 'Could not inspect this article.');

    assert.equal(validatePreflightInputValues('link', { url: '' }).field, 'url');
    assert.equal(validatePreflightInputValues('link', { url: 'x'.repeat(MAX_URL_CHARS + 1) }).field, 'url');
    assert.equal(validatePreflightInputValues('paste', { text: '' }).field, 'text');
    assert.equal(validatePreflightInputValues('paste', { text: 'x'.repeat(MAX_TEXT_CHARS + 1) }).field, 'text');
    assert.equal(validatePreflightInputValues('link', { url: 'https://a.test', title: 'x'.repeat(MAX_TITLE_CHARS + 1) }).field, 'title');
    assert.equal(validatePreflightInputValues('paste', { text: 'hello', sourceUrl: 'x'.repeat(MAX_URL_CHARS + 1) }).field, 'sourceUrl');

    const okLink = validatePreflightInputValues('link', { url: ' https://a.test ', title: ' My Title ' });
    assert.equal(okLink.ok, true);
    assert.equal(okLink.url, 'https://a.test');
    assert.equal(okLink.title, 'My Title');
  });

  it('validates file mode inputs alongside link and paste modes in validateImportInputValues', () => {
    const missingFile = validateImportInputValues('file', { text: '   ' });
    assert.equal(missingFile.ok, false);
    assert.equal(missingFile.field, 'file');
    assert.match(missingFile.message, /Drop or choose an \.epub, \.txt, or \.md file first\./);

    const oversizedFile = validateImportInputValues('file', { text: 'x'.repeat(MAX_TEXT_CHARS + 1) });
    assert.equal(oversizedFile.ok, false);
    assert.equal(oversizedFile.field, 'file');
    assert.match(oversizedFile.message, /Selected text is too long/);
    assert.match(oversizedFile.message, /500,000/);

    const flaggedLongChapter = validateImportInputValues('file', {
      text: 'word '.repeat(MIN_SOURCE_WORDS),
      isChapterTooLong: true,
    });
    assert.equal(flaggedLongChapter.ok, false);
    assert.equal(flaggedLongChapter.field, 'file');
    assert.match(flaggedLongChapter.message, /Selected text is too long/);

    const shortWithPicker = validateImportInputValues('file', {
      text: 'word '.repeat(20),
      hasChapterPicker: true,
    });
    assert.equal(shortWithPicker.ok, false);
    assert.equal(shortWithPicker.field, 'file');
    assert.equal(shortWithPicker.message, `Selected chapter has fewer than ${MIN_SOURCE_WORDS} words. Pick another chapter.`);

    const shortWithoutPicker = validateImportInputValues('file', {
      text: 'word '.repeat(20),
      hasChapterPicker: false,
    });
    assert.equal(shortWithoutPicker.ok, false);
    assert.equal(shortWithoutPicker.field, 'file');
    assert.equal(shortWithoutPicker.message, `Selected file has fewer than ${MIN_SOURCE_WORDS} words. Choose a longer file.`);

    const shortByWords = validateImportInputValues('file', {
      text: 'short',
      words: MIN_SOURCE_WORDS - 1,
      hasChapterPicker: true,
    });
    assert.equal(shortByWords.ok, false);
    assert.equal(shortByWords.field, 'file');
    assert.match(shortByWords.message, /Pick another chapter\./);

    const validCjkByFlag = validateImportInputValues('file', {
      text: '日本語の文章です。',
      isChapterTooShort: false,
      title: '  My Chapter  ',
    });
    assert.equal(validCjkByFlag.ok, true);
    assert.equal(validCjkByFlag.isLink, false);
    assert.equal(validCjkByFlag.url, '');
    assert.equal(validCjkByFlag.text, '日本語の文章です。');
    assert.equal(validCjkByFlag.title, 'My Chapter');
    assert.equal(validCjkByFlag.sourceUrl, '');

    const oversizedTitle = validateImportInputValues('file', {
      text: 'word '.repeat(MIN_SOURCE_WORDS),
      title: 'T'.repeat(MAX_TITLE_CHARS + 1),
    });
    assert.equal(oversizedTitle.ok, false);
    assert.equal(oversizedTitle.field, 'title');
    assert.match(oversizedTitle.message, /Title is too long/);

    const okPaste = validateImportInputValues('paste', {
      text: '  Hello world  ',
      title: '  Note  ',
      sourceUrl: '  https://example.com/post  ',
    });
    assert.equal(okPaste.ok, true);
    assert.equal(okPaste.isLink, false);
    assert.equal(okPaste.text, 'Hello world');
    assert.equal(okPaste.title, 'Note');
    assert.equal(okPaste.sourceUrl, 'https://example.com/post');
  });

  it('builds reusable text payloads in buildLinkImportBody and falls back to raw url only when plain_text is missing or oversized', () => {
    const reused = buildLinkImportBody(
      'https://example.com/raw',
      {
        title: 'Fetched Headline',
        source_url: 'https://example.com/final',
        plain_text: '  Paragraph one.\n\nParagraph two.  ',
      },
      { titleHint: '', level: 'B1', ratio: 0.35, weave: 'default' },
    );
    assert.deepEqual(reused, {
      url: null,
      text: 'Paragraph one.\n\nParagraph two.',
      source_url: 'https://example.com/final',
      title_hint: 'Fetched Headline',
      level: 'B1',
      ratio: 0.35,
      weave: 'default',
    });

    const userTitleOverride = buildLinkImportBody(
      'example.com/no-scheme',
      {
        title: 'Fetched Headline',
        plain_text: 'Body text.',
      },
      { titleHint: '  Custom Title  ', level: 'A2', ratio: 0.25, weave: 'default' },
    );
    assert.equal(userTitleOverride.url, null);
    assert.equal(userTitleOverride.text, 'Body text.');
    assert.equal(userTitleOverride.source_url, 'https://example.com/no-scheme');
    assert.equal(userTitleOverride.title_hint, 'Custom Title');

    const clampedTitle = buildLinkImportBody(
      'https://example.com/long-title',
      {
        title: 'T'.repeat(MAX_TITLE_CHARS + 50),
        source_url: 'https://example.com/long-title',
        plain_text: 'Body text.',
      },
      { titleHint: '', level: 'B1', ratio: 0.35, weave: 'default' },
    );
    assert.equal(clampedTitle.title_hint.length, MAX_TITLE_CHARS);

    const missingText = buildLinkImportBody(
      'https://example.com/missing',
      { title: 'No Text', source_url: 'https://example.com/missing', plain_text: '   ' },
      { titleHint: 'Override', level: 'B1', ratio: 0.35, weave: 'default' },
    );
    assert.deepEqual(missingText, {
      url: 'https://example.com/missing',
      text: null,
      source_url: null,
      title_hint: 'Override',
      level: 'B1',
      ratio: 0.35,
      weave: 'default',
    });

    const oversizedText = buildLinkImportBody(
      'https://example.com/huge',
      {
        title: 'Huge Article',
        source_url: 'https://example.com/huge',
        plain_text: 'a'.repeat(MAX_TEXT_CHARS + 1),
      },
      { titleHint: '', level: 'B1', ratio: 0.35, weave: 'default' },
    );
    assert.deepEqual(oversizedText, {
      url: 'https://example.com/huge',
      text: null,
      source_url: null,
      title_hint: null,
      level: 'B1',
      ratio: 0.35,
      weave: 'default',
    });
  });
});

describe('Explicit onSwitchPair callback flow and stale request cancellation', () => {
  it('routes preflight mismatch switch through import-modal onSwitchPair and recovers focus to #import-pair-base', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [EN_ES, FR_ES] });
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const wayLink = makeNode('button', { dataset: { way: 'link' } });
    const wayFile = makeNode('button', { dataset: { way: 'file' } });
    const wayPaste = makeNode('button', { dataset: { way: 'paste' } });
    const pairBase = makeNode('select', { id: 'import-pair-base', value: 'en', dataset: { current: 'en' } });
    const pairTarget = makeNode('select', { id: 'import-pair-target', value: 'es', dataset: { current: 'es' } });
    const pairSwap = makeNode('button', { id: 'import-pair-swap' });
    const linkHost = makeNode('div', { id: 'import-link-preflight' });
    let mismatchBtn = null;
    Object.defineProperty(linkHost, 'innerHTML', {
      get() { return this._html || ''; },
      set(val) {
        this._html = String(val);
        const match = this._html.match(/data-preflight-switch-pair="([^"]+)"/);
        mismatchBtn = match ? makeNode('button', { dataset: { preflightSwitchPair: match[1] } }) : null;
      },
    });
    linkHost.querySelector = (sel) => (sel === '[data-preflight-switch-pair]' ? mismatchBtn : null);

    const nodes = {
      '#modal': makeNode('div', { id: 'modal' }),
      '#modal-title': makeNode('h2', { id: 'modal-title' }),
      '#modal-body': makeNode('div', { id: 'modal-body' }),
      '#modal-close': makeNode('button', { id: 'modal-close' }),
      '#import-form': makeNode('div', { id: 'import-form' }),
      '#import-pair-base': pairBase,
      '#import-pair-target': pairTarget,
      '#import-pair-swap': pairSwap,
      '#import-controls-host': makeNode('div', { id: 'import-controls-host' }),
      '#import-link-fields': makeNode('div', { id: 'import-link-fields' }),
      '#import-file-fields': makeNode('div', { id: 'import-file-fields', hidden: true }),
      '#import-paste-fields': makeNode('div', { id: 'import-paste-fields', hidden: true }),
      '#import-source-field': makeNode('div', { id: 'import-source-field', hidden: true }),
      '#import-lede': makeNode('p', { id: 'import-lede' }),
      '#import-title-note': makeNode('span', { id: 'import-title-note' }),
      '#import-url': makeNode('input', { id: 'import-url', value: 'https://example.fr/story' }),
      '#import-url-error': makeNode('p', { id: 'import-url-error', hidden: true }),
      '#import-link-preflight': linkHost,
      '#import-preview-btn': makeNode('button', { id: 'import-preview-btn', textContent: 'Preview' }),
      '#import-paste-preflight': makeNode('div', { id: 'import-paste-preflight' }),
      '#import-paste-preview-btn': makeNode('button', { id: 'import-paste-preview-btn', textContent: 'Preview text' }),
      '#import-file-error': makeNode('p', { id: 'import-file-error', hidden: true }),
      '#import-text': makeNode('textarea', { id: 'import-text' }),
      '#import-text-error': makeNode('p', { id: 'import-text-error', hidden: true }),
      '#import-title': makeNode('input', { id: 'import-title' }),
      '#import-title-error': makeNode('p', { id: 'import-title-error', hidden: true }),
      '#import-source-url': makeNode('input', { id: 'import-source-url' }),
      '#import-source-url-error': makeNode('p', { id: 'import-source-url-error', hidden: true }),
      '#import-go': makeNode('button', { id: 'import-go' }),
      '#import-job': makeNode('div', { id: 'import-job' }),
      '#live-polite': makeNode('div', { id: 'live-polite' }),
    };

    const jsonResp = (obj) => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify(obj),
      json: async () => obj,
    });

    const pairPosts = [];
    let inspectCalls = 0;
    globalThis.document = {
      activeElement: null,
      body: { ...makeNode('body'), children: [nodes['#modal']] },
      querySelector: (sel) => nodes[sel] || null,
      querySelectorAll: (sel) => (sel === '[data-way]' ? [wayLink, wayFile, wayPaste] : []),
      getElementById: (id) => nodes[`#${id}`] || null,
      createElement: (tag) => makeNode(tag),
    };
    globalThis.window = new EventTarget();
    globalThis.fetch = async (url, opts = {}) => {
      if (url === '/api/import/options') {
        return jsonResp({ default_level: 'B1', levels: [{ code: 'B1', name: 'B1', grammar: '', suggested_ratio: 0.35 }], amounts: [], weaves: [] });
      }
      if (url === '/api/import/inspect') {
        inspectCalls += 1;
        return jsonResp({ ok: true, title: 'Histoire', words: 300, paragraphs: 4, lang: 'fr', excerpt: 'Bonjour' });
      }
      if (url === '/api/settings' && opts.method === 'POST') {
        const body = JSON.parse(opts.body);
        pairPosts.push(body.active_pair);
        return jsonResp({ active_pair: body.active_pair });
      }
      return jsonResp({ active: 'fr-es', pairs: [EN_ES, FR_ES] });
    };

    try {
      await openImport('https://example.fr/story', '', { mode: 'link' });
      await nodes['#import-preview-btn'].trigger('click');
      assert.ok(mismatchBtn, 'expected preflight mismatch switch button');
      assert.equal(mismatchBtn.dataset.preflightSwitchPair, 'fr-es');

      await mismatchBtn.trigger('click');
      await new Promise((r) => setTimeout(r, 15));
      assert.deepEqual(pairPosts, ['fr-es']);
      assert.equal(pairBase.value, 'fr');
      assert.equal(pairTarget.value, 'es');
      assert.equal(pairBase.dataset.switchSource, undefined);
      assert.ok(pairBase.focusedCount >= 1, 'focus should return to #import-pair-base after preflight switch');
      assert.ok(inspectCalls >= 2, 'link preflight should re-inspect after pair switch');
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });

  it('cancels stale local file extraction requests when a newer file is chosen', async () => {
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;

    const nodes = {
      '#import-dropzone': makeNode('div', { id: 'import-dropzone' }),
      '#import-file-input': makeNode('input', { id: 'import-file-input' }),
      '#import-file-status': makeNode('div', { id: 'import-file-status' }),
      '#import-file-error': makeNode('p', { id: 'import-file-error', hidden: true }),
      '#import-chapter-field': makeNode('div', { id: 'import-chapter-field', hidden: true }),
      '#import-chapter': makeNode('select', { id: 'import-chapter' }),
      '#import-chapter-preview': makeNode('p', { id: 'import-chapter-preview', hidden: true }),
      '#import-diglot-callout': makeNode('div', { id: 'import-diglot-callout', hidden: true }),
      '#import-title': makeNode('input', { id: 'import-title' }),
      '#import-form': makeNode('div', { id: 'import-form' }),
      '#live-polite': makeNode('div', { id: 'live-polite' }),
    };

    globalThis.document = {
      querySelector: (sel) => nodes[sel] || null,
      querySelectorAll: () => [],
      getElementById: (id) => nodes[`#${id}`] || null,
    };

    let abortCount = 0;
    let resolveSecond = null;
    let callIdx = 0;
    globalThis.fetch = (_url, opts = {}) => {
      callIdx += 1;
      if (callIdx === 1) {
        return new Promise((_resolve, reject) => {
          opts.signal?.addEventListener('abort', () => {
            abortCount += 1;
            const err = new Error('Aborted');
            err.name = 'AbortError';
            reject(err);
          });
        });
      }
      return new Promise((resolve) => {
        resolveSecond = () => resolve({
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({
            title: 'Second File',
            kind: 'txt',
            is_diglot: false,
            chapters: [{ title: 'Second File', words: 220, text: 'word '.repeat(220) }],
          }),
        });
      });
    };

    try {
      const ctrl = createFileImportController({
        applyImportMode: () => {},
        resetSubmitButton: () => {},
        findPairById,
      });

      const file1 = { name: 'first.txt', arrayBuffer: async () => new TextEncoder().encode('first').buffer };
      const file2 = { name: 'second.txt', arrayBuffer: async () => new TextEncoder().encode('second').buffer };

      nodes['#import-file-input'].files = [file1];
      const p1 = nodes['#import-file-input'].trigger('change');
      await new Promise((r) => setTimeout(r, 5));

      nodes['#import-file-input'].files = [file2];
      const p2 = nodes['#import-file-input'].trigger('change');
      await new Promise((r) => setTimeout(r, 5));

      assert.equal(abortCount, 1, 'second file selection should abort first extraction');
      resolveSecond();
      await Promise.all([p1, p2]);
      await new Promise((r) => setTimeout(r, 15));

      assert.equal(nodes['#import-title'].value, 'Second File');
      assert.match(nodes['#import-file-status'].textContent, /second\.txt \(220 words\)/);
      assert.equal(ctrl.isChapterTooShort(), false);
    } finally {
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
    }
  });

  it('passes onSwitchPair from createPreflightRunner to renderPreflightResult without touching global #import-pair-select', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [EN_ES, FR_ES] });
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;

    const host = makeNode('div', { id: 'import-link-preflight' });
    const switchBtn = makeNode('button', { dataset: { preflightSwitchPair: 'fr-es' } });
    host.querySelector = (sel) => (sel === '[data-preflight-switch-pair]' ? switchBtn : null);

    const els = {
      urlInput: makeNode('input', { value: 'https://example.fr/news' }),
      urlError: makeNode('p'),
      textInput: makeNode('textarea'),
      textError: makeNode('p'),
      titleInput: makeNode('input'),
      titleError: makeNode('p'),
      sourceUrlInput: makeNode('input'),
      sourceUrlError: makeNode('p'),
      linkPreviewBtn: makeNode('button', { textContent: 'Preview' }),
      pastePreviewBtn: makeNode('button', { textContent: 'Preview text' }),
      linkPreflight: host,
      pastePreflight: makeNode('div'),
      submitBtn: makeNode('button'),
    };

    globalThis.document = {
      querySelector: () => null,
      getElementById: () => null,
    };
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify({
        ok: true,
        title: 'French News',
        words: 310,
        paragraphs: 4,
        lang: 'fr',
      }),
    });

    const switched = [];
    try {
      const preflightState = { inFlight: false, submitting: false, lastKey: '', lastData: null };
      const run = createPreflightRunner({
        preflightState,
        applyImportMode: () => {},
        resetSubmitButton: () => {},
        isFileBlocked: () => false,
        onSwitchPair: (pairId) => switched.push(pairId),
        els,
      });

      const result = await run('link');
      assert.equal(result.title, 'French News');
      await switchBtn.trigger('click');
      assert.deepEqual(switched, ['fr-es']);

      // Direct renderPreflightResult also respects explicit host + onSwitchPair
      renderPreflightResult('link', { title: 'French News', words: 310, paragraphs: 4, lang: 'fr' }, {
        silent: true,
        host,
        onSwitchPair: (pairId) => switched.push(`direct:${pairId}`),
      });
      await switchBtn.trigger('click');
      assert.equal(switched.includes('direct:fr-es'), true);
    } finally {
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
    }
  });
});

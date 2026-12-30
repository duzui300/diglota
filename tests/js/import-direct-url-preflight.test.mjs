import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import { emitSwitchToPaste } from '../../packages/ui/static/js/lib/events.js';
import { MAX_TEXT_CHARS } from '../../packages/ui/static/js/lib/import-view-models.js';
import { openImport } from '../../packages/ui/static/js/modals/import-modal.js';

const EN = { code: 'en', name: 'English', script: 'latin', direction: 'ltr', stopwords: [] };
const ES = { code: 'es', name: 'Spanish', script: 'latin', direction: 'ltr', stopwords: [] };
const FR = { code: 'fr', name: 'French', script: 'latin', direction: 'ltr', stopwords: [] };
const EN_ES = { id: 'en-es', base: EN, target: ES };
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
    isConnected: true,
    focusedCount: 0,
    files: [],
    dataset: { ...dataset },
    style: { setProperty() {}, removeProperty() {} },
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
    removeEventListener(type, fn) {
      const list = listeners.get(type);
      if (list) listeners.set(type, list.filter((f) => f !== fn));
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

function jsonResp(payload, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => 'application/json' },
    text: async () => JSON.stringify(payload),
    json: async () => payload,
  };
}

async function waitForCondition(check, { timeoutMs = 500, intervalMs = 5 } = {}) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (check()) return;
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
  }
  assert.ok(check(), 'timed out waiting for expected UI state');
}

function createDirectUrlHarness({ inspectHandler, onImport } = {}) {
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

  let switchBtn = null;
  let dupLink = null;
  let pasteErrorBtn = null;
  const linkHost = makeNode('div', { id: 'import-link-preflight' });
  Object.defineProperty(linkHost, 'innerHTML', {
    get() { return this._html || ''; },
    set(val) {
      this._html = String(val);
      const switchMatch = this._html.match(/data-preflight-switch-pair="([^"]+)"/);
      switchBtn = switchMatch ? makeNode('button', { dataset: { preflightSwitchPair: switchMatch[1] } }) : null;
      dupLink = this._html.includes('data-import-open-duplicate') ? makeNode('a') : null;
      pasteErrorBtn = this._html.includes('id="import-preflight-paste"') ? makeNode('button', { id: 'import-preflight-paste' }) : null;
    },
  });
  linkHost.querySelector = (sel) => {
    if (sel === '[data-preflight-switch-pair]') return switchBtn;
    if (sel === '[data-import-open-duplicate]') return dupLink;
    if (sel === '#import-preflight-paste') return pasteErrorBtn;
    return null;
  };

  const nodes = {
    '#view': makeNode('main', { id: 'view' }),
    '#modal': makeNode('div', { id: 'modal', hidden: false }),
    '#modal-title': makeNode('h2', { id: 'modal-title' }),
    '#modal-body': makeNode('div', { id: 'modal-body' }),
    '#modal-close': makeNode('button', { id: 'modal-close' }),
    '#popover': makeNode('div', { id: 'popover', hidden: true }),
    '#selection-bar': makeNode('div', { id: 'selection-bar', hidden: true }),
    '#activity': makeNode('div', { id: 'activity', hidden: true }),
    '#palette': makeNode('div', { id: 'palette', hidden: true }),
    '#toast': makeNode('div', { id: 'toast', hidden: true }),
    '#live-polite': makeNode('div', { id: 'live-polite' }),
    '#live-assertive': makeNode('div', { id: 'live-assertive' }),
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
    '#import-url': makeNode('input', { id: 'import-url' }),
    '#import-url-error': makeNode('p', { id: 'import-url-error', hidden: true }),
    '#import-link-preflight': linkHost,
    '#import-preview-btn': makeNode('button', { id: 'import-preview-btn', textContent: 'Preview' }),
    '#import-paste-preflight': makeNode('div', { id: 'import-paste-preflight' }),
    '#import-paste-preview-btn': makeNode('button', { id: 'import-paste-preview-btn', textContent: 'Preview text' }),
    '#import-file-error': makeNode('p', { id: 'import-file-error', hidden: true }),
    '#import-dropzone': makeNode('div', { id: 'import-dropzone' }),
    '#import-file-input': makeNode('input', { id: 'import-file-input' }),
    '#import-file-status': makeNode('div', { id: 'import-file-status' }),
    '#import-chapter-field': makeNode('div', { id: 'import-chapter-field', hidden: true }),
    '#import-chapter': makeNode('select', { id: 'import-chapter' }),
    '#import-chapter-preview': makeNode('p', { id: 'import-chapter-preview', hidden: true }),
    '#import-diglot-callout': makeNode('div', { id: 'import-diglot-callout', hidden: true }),
    '#import-text': makeNode('textarea', { id: 'import-text' }),
    '#import-text-error': makeNode('p', { id: 'import-text-error', hidden: true }),
    '#import-title': makeNode('input', { id: 'import-title' }),
    '#import-title-error': makeNode('p', { id: 'import-title-error', hidden: true }),
    '#import-source-url': makeNode('input', { id: 'import-source-url' }),
    '#import-source-url-error': makeNode('p', { id: 'import-source-url-error', hidden: true }),
    '#import-go': makeNode('button', { id: 'import-go' }),
    '#import-job': makeNode('div', { id: 'import-job' }),
  };

  const inspectBodies = [];
  const importBodies = [];
  const pairPosts = [];
  let activePairId = 'en-es';

  const body = makeNode('body');
  body.children = [nodes['#modal'], nodes['#view']];
  body.appendChild = (el) => {
    body.children.push(el);
    if (el?.id) nodes[`#${el.id}`] = el;
    return el;
  };
  body.removeChild = (el) => {
    body.children = body.children.filter((c) => c !== el);
    return el;
  };

  globalThis.document = {
    body,
    documentElement: makeNode('html'),
    activeElement: null,
    querySelector: (sel) => nodes[sel] || null,
    querySelectorAll: (sel) => (sel === '[data-way]' ? [wayLink, wayFile, wayPaste] : []),
    getElementById: (id) => nodes[`#${id}`] || null,
    createElement: (tag) => makeNode(tag),
    addEventListener() {},
    removeEventListener() {},
  };
  globalThis.window = new EventTarget();
  globalThis.fetch = async (url, opts = {}) => {
    if (url === '/api/import/options') {
      return jsonResp({
        default_level: 'B1',
        levels: [{ code: 'B1', name: 'B1', grammar: '', suggested_ratio: 0.35 }],
        amounts: [],
        weaves: [],
      });
    }
    if (url === '/api/import/preview') {
      return jsonResp({ level: 'B1', ratio: 0.35, weave: 'default', weave_name: 'Default', description: '' });
    }
    if (url === '/api/import/inspect') {
      const parsed = JSON.parse(opts.body);
      inspectBodies.push(parsed);
      const res = await inspectHandler(parsed, { activePairId, callIndex: inspectBodies.length, signal: opts.signal });
      if (res && typeof res.ok === 'boolean' && typeof res.text === 'function') return res;
      return jsonResp(res);
    }
    if (url === '/api/import/extract') {
      return jsonResp({
        kind: 'txt',
        is_diglot: false,
        chapters: [{
          title: 'Dropped Note',
          words: 150,
          text: Array.from({ length: 150 }, (_, i) => `word${i}`).join(' '),
        }],
      });
    }
    if (url === '/api/import') {
      const parsed = JSON.parse(opts.body);
      importBodies.push(parsed);
      if (onImport) onImport(parsed);
      return jsonResp({ job_id: `job-${importBodies.length}`, status: 'queued', queued: false });
    }
    if (String(url).startsWith('/api/jobs/')) {
      const jobId = String(url).split('/').pop();
      return jsonResp({ id: jobId, status: 'running', title: 'Weaving…', progress: 0.1 });
    }
    if (url === '/api/settings' && opts.method === 'POST') {
      const parsed = JSON.parse(opts.body);
      activePairId = parsed.active_pair;
      pairPosts.push(activePairId);
      return jsonResp({ active_pair: activePairId });
    }
    if (url === '/api/status') {
      return jsonResp({ active: activePairId, pairs: [EN_ES, FR_ES] });
    }
    return jsonResp({ active: activePairId, pairs: [EN_ES, FR_ES] });
  };

  return {
    nodes,
    ways: { link: wayLink, file: wayFile, paste: wayPaste },
    inspectBodies,
    importBodies,
    pairPosts,
    getSwitchBtn: () => switchBtn,
    getDupLink: () => dupLink,
    getPasteErrorBtn: () => pasteErrorBtn,
    restore() {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    },
  };
}

describe('Direct URL weave preflight warning pause and extracted-text reuse', () => {
  it('pauses direct URL submit on language mismatch, announces warning, and allows switching pairs without queueing a job', async () => {
    const h = createDirectUrlHarness({
      inspectHandler: (_body, { activePairId }) => ({
        ok: true,
        title: 'Histoire de Paris',
        words: 410,
        paragraphs: 6,
        lang: 'fr',
        source_url: 'https://example.fr/paris',
        plain_text: 'Bonjour Paris.\n\nCeci est un article.',
        excerpt: 'Bonjour Paris.',
        warnings: [],
        duplicate: null,
        _pair: activePairId,
      }),
    });

    try {
      await openImport('', '', { mode: 'link' });
      h.nodes['#import-url'].value = 'https://example.fr/paris';

      await h.nodes['#import-go'].trigger('click');

      assert.equal(h.inspectBodies.length, 1, 'direct submit should run /api/import/inspect once');
      assert.equal(h.importBodies.length, 0, 'mismatch warning must pause before calling /api/import');
      assert.match(h.nodes['#import-link-preflight'].innerHTML, /import-lang-mismatch/);
      assert.equal(h.nodes['#import-go'].textContent, 'Weave anyway');
      assert.equal(h.nodes['#import-go'].getAttribute('aria-disabled'), null);
      await waitForCondition(() => h.nodes['#live-polite'].textContent.includes('Weave paused.'));
      assert.match(h.nodes['#live-polite'].textContent, /Detected fr/);

      const switchBtn = h.getSwitchBtn();
      assert.ok(switchBtn, 'mismatch banner should render switch-pair button');
      await switchBtn.trigger('click');
      await waitForCondition(() => h.pairPosts.length === 1 && h.inspectBodies.length === 2);

      assert.deepEqual(h.pairPosts, ['fr-es']);
      assert.equal(h.importBodies.length, 0, 'switching pair must not queue a job for the previous pair');
      assert.equal(h.nodes['#import-go'].textContent, 'Weave into Spanish');

      // Submitting after switching pairs uses the freshly inspected text without a third inspect
      await h.nodes['#import-go'].trigger('click');
      assert.equal(h.inspectBodies.length, 2);
      assert.equal(h.importBodies.length, 1);
      assert.equal(h.importBodies[0].url, null);
      assert.equal(h.importBodies[0].text, 'Bonjour Paris.\n\nCeci est un article.');
      assert.equal(h.importBodies[0].source_url, 'https://example.fr/paris');
      assert.equal(h.importBodies[0].title_hint, 'Histoire de Paris');
    } finally {
      h.restore();
    }
  });

  it('pauses direct URL submit on duplicate lesson and submits cached text on second click', async () => {
    const h = createDirectUrlHarness({
      inspectHandler: () => ({
        ok: true,
        title: 'Coffee in Madrid',
        words: 350,
        paragraphs: 5,
        lang: 'en',
        source_url: 'https://example.com/coffee',
        plain_text: 'Morning coffee in Madrid.\n\nSecond paragraph.',
        warnings: [],
        duplicate: { slug: 'coffee-in-madrid', title: 'Coffee in Madrid', match: 'same source' },
      }),
    });

    try {
      await openImport('', '', { mode: 'link' });
      h.nodes['#import-url'].value = 'https://example.com/coffee';

      await h.nodes['#import-go'].trigger('click');
      assert.equal(h.inspectBodies.length, 1);
      assert.equal(h.importBodies.length, 0, 'duplicate warning must pause before calling /api/import');
      assert.match(h.nodes['#import-link-preflight'].innerHTML, /import-duplicate-notice/);
      assert.equal(h.nodes['#import-go'].textContent, 'Weave anyway');
      assert.equal(h.nodes['#import-go'].getAttribute('aria-disabled'), null);
      await waitForCondition(() => h.nodes['#live-polite'].textContent.includes('Already in your library'));

      // Explicit second click proceeds using cached preflight text without re-inspecting
      await h.nodes['#import-go'].trigger('click');
      assert.equal(h.inspectBodies.length, 1, 'second click must reuse cached preflight without re-inspecting');
      assert.equal(h.importBodies.length, 1);
      assert.equal(h.importBodies[0].url, null);
      assert.equal(h.importBodies[0].text, 'Morning coffee in Madrid.\n\nSecond paragraph.');
      assert.equal(h.importBodies[0].source_url, 'https://example.com/coffee');
      assert.equal(h.importBodies[0].title_hint, 'Coffee in Madrid');
      assert.equal(h.nodes['#import-go'].textContent, 'Weaving in background');
    } finally {
      h.restore();
    }
  });

  it('lets the user open the duplicate lesson or edit #import-url to clear the paused state', async () => {
    const h = createDirectUrlHarness({
      inspectHandler: () => ({
        ok: true,
        title: 'Duplicate Story',
        words: 300,
        paragraphs: 4,
        lang: 'en',
        source_url: 'https://example.com/dup',
        plain_text: 'Story text.',
        warnings: [],
        duplicate: { slug: 'dup-story', title: 'Duplicate Story', match: 'same source' },
      }),
    });

    try {
      await openImport('', '', { mode: 'link' });
      h.nodes['#import-url'].value = 'https://example.com/dup';

      await h.nodes['#import-go'].trigger('click');
      assert.equal(h.nodes['#import-go'].textContent, 'Weave anyway');
      assert.equal(h.importBodies.length, 0);

      // Editing the URL clears paused confirmation state and resets submit label
      h.nodes['#import-url'].value = 'https://example.com/different';
      await h.nodes['#import-url'].trigger('input');
      assert.equal(h.nodes['#import-go'].textContent, 'Weave into Spanish');
      assert.equal(h.nodes['#import-link-preflight'].innerHTML, '');

      // Pause again and open the duplicate lesson link
      h.nodes['#import-url'].value = 'https://example.com/dup';
      await h.nodes['#import-go'].trigger('click');
      const dupLink = h.getDupLink();
      assert.ok(dupLink, 'duplicate notice should render open-duplicate link');
      await dupLink.trigger('click');
      assert.equal(h.nodes['#modal'].hidden, true);
      assert.equal(h.importBodies.length, 0);
    } finally {
      h.restore();
    }
  });

  it('queues clean direct URL submits in one click using extracted plain_text and source_url', async () => {
    const h = createDirectUrlHarness({
      inspectHandler: () => ({
        ok: true,
        title: 'Clean English Essay',
        words: 520,
        paragraphs: 7,
        lang: 'en',
        source_url: 'https://example.com/essay-canonical',
        plain_text: '## Clean English Essay\n\nThis is a clean essay body.',
        warnings: ['Trimmed footer links.'],
        duplicate: null,
      }),
    });

    try {
      await openImport('', '', { mode: 'link' });
      h.nodes['#import-url'].value = 'https://example.com/essay';

      await h.nodes['#import-go'].trigger('click');

      assert.equal(h.inspectBodies.length, 1);
      assert.equal(h.importBodies.length, 1, 'clean URL must queue in one click without pausing');
      assert.deepEqual(h.importBodies[0], {
        url: null,
        text: '## Clean English Essay\n\nThis is a clean essay body.',
        source_url: 'https://example.com/essay-canonical',
        title_hint: 'Clean English Essay',
        level: 'B1',
        ratio: 0.35,
        weave: 'chunk',
      });
      assert.equal(h.nodes['#import-go'].textContent, 'Weaving in background');
    } finally {
      h.restore();
    }
  });

  it('treats Preview followed by Weave as intentional confirmation and reuses cached preflight text', async () => {
    const h = createDirectUrlHarness({
      inspectHandler: () => ({
        ok: true,
        title: 'Article Français',
        words: 400,
        paragraphs: 5,
        lang: 'fr',
        source_url: 'https://example.fr/previewed',
        plain_text: 'Texte français prévisualisé.',
        warnings: [],
        duplicate: null,
      }),
    });

    try {
      await openImport('', '', { mode: 'link' });
      h.nodes['#import-url'].value = 'https://example.fr/previewed';

      await h.nodes['#import-preview-btn'].trigger('click');
      assert.equal(h.inspectBodies.length, 1);
      assert.match(h.nodes['#import-link-preflight'].innerHTML, /import-lang-mismatch/);
      assert.equal(h.nodes['#import-go'].textContent, 'Weave into Spanish');

      await h.nodes['#import-go'].trigger('click');
      assert.equal(h.inspectBodies.length, 1, 'Preview then Weave must not re-inspect');
      assert.equal(h.importBodies.length, 1);
      assert.equal(h.importBodies[0].url, null);
      assert.equal(h.importBodies[0].text, 'Texte français prévisualisé.');
      assert.equal(h.importBodies[0].source_url, 'https://example.fr/previewed');
      assert.equal(h.importBodies[0].title_hint, 'Article Français');
    } finally {
      h.restore();
    }
  });

  it('falls back to submitting raw url when plain_text is missing or exceeds MAX_TEXT_CHARS', async () => {
    const hMissing = createDirectUrlHarness({
      inspectHandler: () => ({
        ok: true,
        title: 'No Plain Text',
        words: 200,
        paragraphs: 3,
        lang: 'en',
        source_url: 'https://example.com/no-text',
        plain_text: '',
        warnings: [],
        duplicate: null,
      }),
    });

    try {
      await openImport('', '', { mode: 'link' });
      hMissing.nodes['#import-url'].value = 'https://example.com/no-text';
      await hMissing.nodes['#import-go'].trigger('click');
      assert.equal(hMissing.importBodies.length, 1);
      assert.equal(hMissing.importBodies[0].url, 'https://example.com/no-text');
      assert.equal(hMissing.importBodies[0].text, null);
      assert.equal(hMissing.importBodies[0].source_url, null);
    } finally {
      hMissing.restore();
    }

    const hOversized = createDirectUrlHarness({
      inspectHandler: () => ({
        ok: true,
        title: 'Oversized Article',
        words: 90000,
        paragraphs: 120,
        lang: 'en',
        source_url: 'https://example.com/huge',
        plain_text: 'x'.repeat(MAX_TEXT_CHARS + 10),
        warnings: [],
        duplicate: null,
      }),
    });

    try {
      await openImport('', '', { mode: 'link' });
      hOversized.nodes['#import-url'].value = 'https://example.com/huge';
      await hOversized.nodes['#import-go'].trigger('click');
      assert.equal(hOversized.importBodies.length, 1);
      assert.equal(hOversized.importBodies[0].url, 'https://example.com/huge');
      assert.equal(hOversized.importBodies[0].text, null);
      assert.equal(hOversized.importBodies[0].source_url, null);
    } finally {
      hOversized.restore();
    }
  });
});

describe('Import modal mode-switch preflight cancellation and submit/pair guards', () => {
  it('aborts in-flight Link preview and unlocks #import-go when switching to Paste or File', async () => {
    const signals = [];
    let releaseInspect;
    const h = createDirectUrlHarness({
      inspectHandler: (_body, { signal }) => new Promise((resolve, reject) => {
        signals.push(signal);
        signal?.addEventListener('abort', () => {
          const err = new Error('Aborted');
          err.name = 'AbortError';
          reject(err);
        });
        releaseInspect = () => resolve({
          ok: true, title: 'Slow', words: 300, paragraphs: 3, lang: 'en',
          source_url: 'https://slow.example/a', plain_text: 'Slow body.', warnings: [], duplicate: null,
        });
      }),
    });

    try {
      await openImport('', '', { mode: 'link' });
      h.nodes['#import-url'].value = 'https://slow.example/a';

      const previewPending = h.nodes['#import-preview-btn'].trigger('click');
      await waitForCondition(() => signals.length === 1);
      assert.equal(h.nodes['#import-go'].getAttribute('aria-disabled'), 'true');

      // Switch to Paste mode mid-preview
      await h.ways.paste.trigger('click');
      assert.equal(signals[0].aborted, true, 'switching mode must abort /api/import/inspect');
      assert.equal(h.nodes['#import-go'].getAttribute('aria-disabled'), null, '#import-go must unlock immediately');
      assert.equal(h.nodes['#import-link-preflight'].innerHTML, '');
      assert.equal(h.nodes['#import-paste-fields'].hidden, false);

      releaseInspect?.();
      await previewPending;
      assert.equal(h.nodes['#import-go'].getAttribute('aria-disabled'), null);
    } finally {
      h.restore();
    }
  });

  it('prevents hidden Link URL POST /api/import and unlocks #import-go when switching modes during submitImport preflight', async () => {
    const signals = [];
    let resolveLateInspect;
    const h = createDirectUrlHarness({
      inspectHandler: (_body, { signal }) => new Promise((resolve) => {
        signals.push(signal);
        resolveLateInspect = () => resolve({
          ok: true, title: 'Hidden Link', words: 400, paragraphs: 4, lang: 'en',
          source_url: 'https://slow.example/hidden', plain_text: 'Hidden link text.', warnings: [], duplicate: null,
        });
      }),
    });

    try {
      await openImport('', '', { mode: 'link' });
      h.nodes['#import-url'].value = 'https://slow.example/hidden';

      const linkSubmitPromise = h.nodes['#import-go'].trigger('click');
      await waitForCondition(() => signals.length === 1);
      assert.equal(h.nodes['#import-go'].getAttribute('aria-disabled'), 'true');

      // Switch to Paste while submitImport awaits runPreflight
      await h.ways.paste.trigger('click');
      assert.equal(signals[0].aborted, true);
      assert.equal(h.nodes['#import-go'].getAttribute('aria-disabled'), null);

      // Even if inspect resolves late, hidden Link URL must NOT be posted
      resolveLateInspect();
      await linkSubmitPromise;
      assert.equal(h.importBodies.length, 0, 'hidden Link URL must never be submitted after mode switch');

      // User can immediately submit Paste content
      h.nodes['#import-text'].value = 'Pasted article body with enough words to weave cleanly into Spanish.';
      await h.nodes['#import-go'].trigger('click');
      assert.equal(h.importBodies.length, 1);
      assert.equal(h.importBodies[0].url, null);
      assert.equal(h.importBodies[0].text, 'Pasted article body with enough words to weave cleanly into Spanish.');
    } finally {
      h.restore();
    }
  });

  it('cancels preflight and resets state on Switch to Paste error button, onSwitchToPaste event, and file drop', async () => {
    const signals = [];
    let failFirst = true;
    const h = createDirectUrlHarness({
      inspectHandler: (_body, { signal }) => {
        signals.push(signal);
        if (failFirst) {
          failFirst = false;
          return jsonResp({ detail: 'Blocked by paywall' }, 422);
        }
        return new Promise((_resolve, reject) => {
          signal?.addEventListener('abort', () => {
            const err = new Error('Aborted');
            err.name = 'AbortError';
            reject(err);
          });
        });
      },
    });

    try {
      await openImport('', '', { mode: 'link' });
      h.nodes['#import-url'].value = 'https://paywall.example/story';

      // 1. Preflight error -> Switch to Paste button clears preflight card and copies URL
      await h.nodes['#import-preview-btn'].trigger('click');
      const pasteErrorBtn = h.getPasteErrorBtn();
      assert.ok(pasteErrorBtn, 'preflight error should render Switch to Paste button');
      await pasteErrorBtn.trigger('click');
      assert.equal(h.nodes['#import-paste-fields'].hidden, false);
      assert.equal(h.nodes['#import-source-url'].value, 'https://paywall.example/story');
      assert.equal(h.nodes['#import-link-preflight'].innerHTML, '');
      assert.equal(h.nodes['#import-go'].getAttribute('aria-disabled'), null);

      // 2. Switch back to Link, start slow preview, then fire onSwitchToPaste event
      await h.ways.link.trigger('click');
      const pendingEventCheck = h.nodes['#import-preview-btn'].trigger('click');
      await waitForCondition(() => signals.length === 2);
      emitSwitchToPaste({ url: 'https://event.example/story', title: 'From Event' });
      await pendingEventCheck;
      assert.equal(signals[1].aborted, true, 'onSwitchToPaste must cancel active preflight');
      assert.equal(h.nodes['#import-paste-fields'].hidden, false);
      assert.equal(h.nodes['#import-source-url'].value, 'https://event.example/story');
      assert.equal(h.nodes['#import-go'].getAttribute('aria-disabled'), null);

      // 3. Switch back to Link, start slow preview, then drop a file onto #import-form
      await h.ways.link.trigger('click');
      const pendingDropCheck = h.nodes['#import-preview-btn'].trigger('click');
      await waitForCondition(() => signals.length === 3);
      await h.nodes['#import-form'].trigger('drop', {
        dataTransfer: {
          files: [{
            name: 'note.txt',
            async arrayBuffer() { return new Uint8Array([72, 105]).buffer; },
          }],
        },
      });
      await pendingDropCheck;
      assert.equal(signals[2].aborted, true, 'file drop must cancel active Link preflight');
      assert.equal(h.nodes['#import-file-fields'].hidden, false);
      assert.equal(h.nodes['#import-go'].getAttribute('aria-disabled'), null);
    } finally {
      h.restore();
    }
  });

  it('does not re-inspect hidden Link URL when switching language pair in File or Paste mode', async () => {
    const h = createDirectUrlHarness({
      inspectHandler: () => ({
        ok: true,
        title: 'Previewed Link',
        words: 320,
        paragraphs: 4,
        lang: 'en',
        source_url: 'https://example.com/link',
        plain_text: 'Previewed link body.',
        warnings: [],
        duplicate: null,
      }),
    });

    try {
      await openImport('', '', { mode: 'link' });
      h.nodes['#import-url'].value = 'https://example.com/link';
      await h.nodes['#import-preview-btn'].trigger('click');
      assert.equal(h.inspectBodies.length, 1);

      // Switch to Paste mode, then switch language pair en-es -> fr-es
      await h.ways.paste.trigger('click');
      h.nodes['#import-pair-base'].value = 'fr';
      await h.nodes['#import-pair-base'].trigger('change');
      await waitForCondition(() => h.nodes['#import-lede'].textContent.includes('French'));
      assert.deepEqual(h.pairPosts, ['fr-es']);
      assert.equal(h.inspectBodies.length, 1, 'pair switch in Paste mode must not inspect hidden Link URL');
    } finally {
      h.restore();
    }
  });
});

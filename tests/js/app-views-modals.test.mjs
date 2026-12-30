import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { clearRecentErrors, getRecentErrors } from '../../packages/ui/static/js/lib/diag.js';
import { DEFAULT_PAIR } from '../../packages/ui/static/js/lib/default-pair.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import { registerRouteCleanup } from '../../packages/ui/static/js/lib/state.js';
import { stopPolling } from '../../packages/ui/static/js/components/jobs.js';
import { viewStats } from '../../packages/ui/static/js/views/stats.js';
import { openSettings } from '../../packages/ui/static/js/modals/settings-modal.js';
import { openImport } from '../../packages/ui/static/js/modals/import-modal.js';

function createNode(tag = 'div', { id = '', value = '', hidden = false, checked = false, dataset = {} } = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set();
  const node = {
    tagName: tag.toUpperCase(),
    id,
    value,
    hidden,
    checked,
    disabled: false,
    textContent: '',
    innerHTML: '',
    placeholder: '',
    className: '',
    focused: false,
    inert: false,
    isConnected: true,
    dataset: { ...dataset },
    style: { setProperty() {}, removeProperty() {} },
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => (force === undefined
        ? (classes.has(c) ? (classes.delete(c), false) : (classes.add(c), true))
        : (force ? (classes.add(c), true) : (classes.delete(c), false))),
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
      for (const fn of (listeners.get(type) || [])) {
        await fn(event);
      }
    },
    focus() { this.focused = true; },
    blur() { this.focused = false; },
    getBoundingClientRect() { return { top: 0, left: 0, width: 100, height: 24, bottom: 24, right: 100 }; },
    closest() { return null; },
    contains(other) { return other === this; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
  return node;
}

function createAppDom(extraElements = {}, extraLists = {}) {
  const bySelector = new Map(Object.entries({
    '#view': createNode('main', { id: 'view' }),
    '#reader-bar': createNode('div', { id: 'reader-bar', hidden: true }),
    '#modal': createNode('div', { id: 'modal', hidden: true }),
    '#modal-title': createNode('h2', { id: 'modal-title' }),
    '#modal-body': createNode('div', { id: 'modal-body' }),
    '#modal-close': createNode('button', { id: 'modal-close' }),
    '#popover': createNode('div', { id: 'popover', hidden: true }),
    '#selection-bar': createNode('div', { id: 'selection-bar', hidden: true }),
    '#activity': createNode('div', { id: 'activity', hidden: true }),
    '#palette': createNode('div', { id: 'palette', hidden: true }),
    '#toast': createNode('div', { id: 'toast', hidden: true }),
    '#sr-live': createNode('div', { id: 'sr-live' }),
    '#sr-live-assertive': createNode('div', { id: 'sr-live-assertive' }),
    '#due-pill': createNode('span', { id: 'due-pill', hidden: true }),
    '#btn-read-aloud': createNode('button', { id: 'btn-read-aloud' }),
    '#btn-import': createNode('button', { id: 'btn-import' }),
    '#btn-settings': createNode('button', { id: 'btn-settings' }),
    '#btn-palette': createNode('button', { id: 'btn-palette' }),
    '#btn-activity': createNode('button', { id: 'btn-activity' }),
    '#font-up': createNode('button', { id: 'font-up' }),
    '#font-down': createNode('button', { id: 'font-down' }),
    '#reader-back': createNode('button', { id: 'reader-back' }),
    '#pair-base': createNode('select', { id: 'pair-base' }),
    '#pair-target': createNode('select', { id: 'pair-target' }),
    '#pair-swap': createNode('button', { id: 'pair-swap' }),
    '#btn-reset': createNode('button', { id: 'btn-reset' }),
    ...extraElements,
  }));

  const lists = new Map(Object.entries({
    ...extraLists,
  }));

  const body = createNode('body');
  body.children = [bySelector.get('#modal'), bySelector.get('#view')];
  body.contains = () => true;
  body.appendChild = (el) => {
    body.children.push(el);
    if (el?.id) bySelector.set(`#${el.id}`, el);
    return el;
  };
  body.removeChild = (el) => {
    body.children = body.children.filter((c) => c !== el);
    return el;
  };

  const docListeners = new Map();
  const doc = {
    title: '',
    activeElement: null,
    documentElement: createNode('html'),
    body,
    getElementById(id) {
      return bySelector.get(`#${id}`) || null;
    },
    querySelector(sel) {
      return bySelector.get(sel) || null;
    },
    querySelectorAll(sel) {
      return lists.get(sel) || [];
    },
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, []);
      docListeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = docListeners.get(type);
      if (list) docListeners.set(type, list.filter((f) => f !== fn));
    },
    async trigger(type, event = {}) {
      for (const fn of (docListeners.get(type) || [])) await fn(event);
    },
    createElement(tag) {
      return createNode(tag);
    },
  };

  return { doc, bySelector, lists };
}

function jsonResponse(payload, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => 'application/json' },
    async json() { return payload; },
    async text() { return JSON.stringify(payload); },
  };
}

describe('views/stats.js', () => {
  it('renders empty 30-day activity state and populated activity chart, data table, and reading history progress bars', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [DEFAULT_PAIR] });
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;

    const { doc, bySelector } = createAppDom();
    globalThis.document = doc;

    try {
      // 1. Empty 30-day activity state
      globalThis.fetch = async () => jsonResponse({
        articles_finished: 0,
        articles_total: 4,
        articles_started: 0,
        target_words_read: 0,
        words_saved: 0,
        due_today: 0,
        streak_days: 0,
        stages: { new: 0, learning: 0, young: 0, mature: 0 },
        activity_30d: [],
        articles: [],
        frequent_lookups: [],
      });
      await viewStats();
      const emptyHtml = bySelector.get('#view').innerHTML;
      assert.ok(emptyHtml.includes('No reading or review activity in the last 30 days yet.'));
      assert.ok(emptyHtml.includes('Browse your library'));

      // 2. Populated activity chart, accessible table, and reading history progress bars
      globalThis.fetch = async () => jsonResponse({
        articles_finished: 1,
        articles_total: 5,
        articles_started: 1,
        target_words_read: 1240,
        words_saved: 12,
        due_today: 3,
        streak_days: 4,
        streak: { current: 4, longest: 7 },
        stages: { new: 2, learning: 3, young: 4, mature: 3 },
        activity_30d: [
          { day: '2026-12-20', reads: 2, reviews: 5 },
          { day: '2026-12-21', reads: 1, reviews: 0 },
        ],
        articles: [
          { slug: 'done-story', title: 'Done Story', target_words: 500, completed: true, scroll_pct: 1 },
          { slug: 'wip-story', title: 'WIP Story', target_words: 300, completed: false, scroll_pct: 0.45 },
        ],
        frequent_lookups: [
          { term: 'café', lemma: 'café', gloss: 'coffee', times: 4, article_slug: 'wip-story', context: 'Un café.' },
        ],
      });
      await viewStats();
      const html = bySelector.get('#view').innerHTML;
      assert.ok(html.includes('id="activity-chart"'));
      assert.ok(html.includes('class="chart-data-table"'));
      assert.ok(html.includes('2026-12-20'));
      assert.ok(html.includes('Finished'));
      assert.ok(!html.includes('role="progressbar"'));
      assert.ok(html.includes('<span class="history-pct">45%<span class="sr-only"> read</span></span>'));
      assert.ok(html.includes('<span class="bar thin history-bar" aria-hidden="true"><i style="width:45%"></i></span>'));
      assert.ok(html.includes('Words you keep looking up'));
    } finally {
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
    }
  });
});

describe('modals/settings-modal.js', () => {
  it('applies provider and lookup presets and submits full settings payload', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [DEFAULT_PAIR] });
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const openaiBtn = createNode('button', { dataset: { preset: 'openai' } });
    const ollamaLookupBtn = createNode('button', { dataset: { lookupPreset: 'ollama' } });
    const baseUrlInput = createNode('input', { id: 'set-base-url', value: '' });
    const modelInput = createNode('input', { id: 'set-model', value: '' });
    const keyInput = createNode('input', { id: 'set-key', value: 'sk-test' });
    const lookupUrlInput = createNode('input', { id: 'set-lookup-base-url', value: '' });
    const lookupModelInput = createNode('input', { id: 'set-lookup-model', value: '' });
    const lookupKeyInput = createNode('input', { id: 'set-lookup-key', value: '' });
    const ttsBaseUrl = createNode('input', { id: 'set-tts-base-url', value: '' });
    const ttsModel = createNode('input', { id: 'set-tts-model', value: '' });
    const ttsKey = createNode('input', { id: 'set-tts-key', value: '' });
    const ttsTargetVoice = createNode('select', { id: 'set-tts-target-voice', value: '' });
    const ttsBaseVoice = createNode('select', { id: 'set-tts-base-voice', value: '' });
    const saveBtn = createNode('button', { id: 'settings-save' });
    const clearBtn = createNode('button', { id: 'settings-clear' });
    const lookupClearBtn = createNode('button', { id: 'set-lookup-clear' });
    const testBtn = createNode('button', { id: 'settings-test' });
    const lookupTestBtn = createNode('button', { id: 'settings-lookup-test' });
    const testResult = createNode('div', { id: 'settings-test-result', hidden: true });
    const lookupTestResult = createNode('div', { id: 'settings-lookup-test-result', hidden: true });

    const { doc } = createAppDom(
      {
        '#set-base-url': baseUrlInput,
        '#set-model': modelInput,
        '#set-key': keyInput,
        '#set-lookup-base-url': lookupUrlInput,
        '#set-lookup-model': lookupModelInput,
        '#set-lookup-key': lookupKeyInput,
        '#set-tts-base-url': ttsBaseUrl,
        '#set-tts-model': ttsModel,
        '#set-tts-key': ttsKey,
        '#set-tts-target-voice': ttsTargetVoice,
        '#set-tts-base-voice': ttsBaseVoice,
        '#settings-save': saveBtn,
        '#settings-clear': clearBtn,
        '#set-lookup-clear': lookupClearBtn,
        '#settings-test': testBtn,
        '#settings-lookup-test': lookupTestBtn,
        '#settings-test-result': testResult,
        '#settings-lookup-test-result': lookupTestResult,
      },
      {
        '#settings-presets [data-preset]': [openaiBtn],
        '#settings-lookup-presets [data-lookup-preset]': [ollamaLookupBtn],
      },
    );

    const posted = [];
    globalThis.document = doc;
    globalThis.window = new EventTarget();
    globalThis.fetch = async (url, opts = {}) => {
      if (url === '/api/settings' && opts.method === 'POST') {
        posted.push(JSON.parse(opts.body));
        return jsonResponse({
          llm: { ready: true, model: 'gpt-4o-mini' },
          lookup_llm: { override: true, ready: true, effective_model: 'qwen2.5:7b' },
          tts: { provider: 'browser', ready: true, voices: {} },
        });
      }
      if (url === '/api/settings') {
        return jsonResponse({
          llm: { ready: false, base_url: '', model: '' },
          lookup_llm: { override: false, base_url: '', model: '' },
          tts: { provider: 'browser', ready: true, voices: {} },
        });
      }
      if (url === '/api/tts/voices') {
        return jsonResponse({ provider: 'browser', voices: [] });
      }
      if (url === '/api/status') {
        return jsonResponse({ due_today: 0, llm: { ready: true }, tts: { provider: 'browser', ready: true } });
      }
      return jsonResponse({});
    };

    try {
      await openSettings();
      await openaiBtn.trigger('click');
      assert.equal(baseUrlInput.value, 'https://api.openai.com/v1');
      assert.equal(modelInput.value, 'gpt-4o-mini');

      await ollamaLookupBtn.trigger('click');
      assert.equal(lookupUrlInput.value, 'http://localhost:11434/v1');
      assert.equal(lookupModelInput.value, 'qwen2.5:7b');

      await saveBtn.trigger('click');
      await new Promise((r) => setTimeout(r, 20));
      assert.equal(posted.length, 1);
      assert.equal(posted[0].llm_base_url, 'https://api.openai.com/v1');
      assert.equal(posted[0].llm_model, 'gpt-4o-mini');
      assert.equal(posted[0].llm_api_key, 'sk-test');
      assert.equal(posted[0].lookup_llm_base_url, 'http://localhost:11434/v1');
      assert.equal(posted[0].lookup_llm_model, 'qwen2.5:7b');
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });
});

describe('modals/import-modal.js', () => {
  it('switches import modes and submits pasted article payload to /api/import/text', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [DEFAULT_PAIR] });
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const wayLink = createNode('button', { dataset: { way: 'link' } });
    const wayFile = createNode('button', { dataset: { way: 'file' } });
    const wayPaste = createNode('button', { dataset: { way: 'paste' } });
    const linkFields = createNode('div', { id: 'import-link-fields' });
    const fileFields = createNode('div', { id: 'import-file-fields', hidden: true });
    const pasteFields = createNode('div', { id: 'import-paste-fields', hidden: true });
    const sourceField = createNode('div', { id: 'import-source-field', hidden: true });
    const lede = createNode('p', { id: 'import-lede' });
    const titleNote = createNode('span', { id: 'import-title-note' });
    const urlInput = createNode('input', { id: 'import-url' });
    const urlErr = createNode('p', { id: 'import-url-error', hidden: true });
    const fileErr = createNode('p', { id: 'import-file-error', hidden: true });
    const textInput = createNode('textarea', {
      id: 'import-text',
      value: 'This is a long enough pasted article with plenty of words so that validation passes cleanly and submits to the backend weaving endpoint without error. '.repeat(8),
    });
    const textErr = createNode('p', { id: 'import-text-error', hidden: true });
    const titleInput = createNode('input', { id: 'import-title', value: 'Pasted Essay' });
    const sourceUrlInput = createNode('input', { id: 'import-source-url', value: 'https://example.com/essay' });
    const form = createNode('form', { id: 'import-form' });
    const submitBtn = createNode('button', { id: 'import-go' });
    const jobHost = createNode('div', { id: 'import-job' });
    const dropzone = createNode('div', { id: 'import-dropzone' });
    const chapter = createNode('select', { id: 'import-chapter' });
    const pairBase = createNode('select', { id: 'import-pair-base', value: 'en' });
    const pairTarget = createNode('select', { id: 'import-pair-target', value: 'es' });
    const pairSwap = createNode('button', { id: 'import-pair-swap' });

    const { doc } = createAppDom(
      {
        '#import-link-fields': linkFields,
        '#import-file-fields': fileFields,
        '#import-paste-fields': pasteFields,
        '#import-source-field': sourceField,
        '#import-lede': lede,
        '#import-title-note': titleNote,
        '#import-url': urlInput,
        '#import-url-error': urlErr,
        '#import-file-error': fileErr,
        '#import-text': textInput,
        '#import-text-error': textErr,
        '#import-title': titleInput,
        '#import-source-url': sourceUrlInput,
        '#import-form': form,
        '#import-go': submitBtn,
        '#import-job': jobHost,
        '#import-dropzone': dropzone,
        '#import-chapter': chapter,
        '#import-pair-base': pairBase,
        '#import-pair-target': pairTarget,
        '#import-pair-swap': pairSwap,
      },
      {
        '[data-way]': [wayLink, wayFile, wayPaste],
      },
    );

    const submitted = [];
    globalThis.document = doc;
    globalThis.window = new EventTarget();
    globalThis.fetch = async (url, opts = {}) => {
      if (url === '/api/import/options') {
        return jsonResponse({
          default_level: 'B1',
          min_ratio: 0.15,
          max_ratio: 0.75,
          levels: [{ code: 'B1', name: 'Intermediate', grammar: 'Past', suggested_ratio: 0.35 }],
          amounts: [],
          weaves: [],
        });
      }
      if (url === '/api/import' && opts.method === 'POST') {
        submitted.push(JSON.parse(opts.body));
        return jsonResponse({ job_id: 'job-paste-1', status: 'queued', kind: 'import' });
      }
      if (url === '/api/jobs/job-paste-1') {
        return jsonResponse({ id: 'job-paste-1', status: 'queued', kind: 'import' });
      }
      return jsonResponse({});
    };

    try {
      await openImport('', 'Pasted Essay', { mode: 'link' });
      assert.equal(linkFields.hidden, false);
      assert.equal(pasteFields.hidden, true);

      await wayPaste.trigger('click');
      assert.equal(pasteFields.hidden, false);
      assert.equal(linkFields.hidden, true);
      assert.equal(sourceField.hidden, false);

      await submitBtn.trigger('click');
      await new Promise((r) => setTimeout(r, 20));
      assert.equal(submitted.length, 1);
      assert.equal(submitted[0].title_hint, 'Pasted Essay');
      assert.equal(submitted[0].source_url, 'https://example.com/essay');
      assert.ok(submitted[0].text.includes('plenty of words'));
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });
});

describe('main.js shell routing, title/focus sync, and startup diagnostics', () => {
  it('routes hash changes, runs route cleanups, updates document.title & h1 focus, and logs startup TTS voice failures', async () => {
    clearRecentErrors();
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;
    const prevSetInterval = globalThis.setInterval;
    const prevEventSource = globalThis.EventSource;

    const viewH1 = createNode('h1');
    viewH1.textContent = 'Progress';
    const { doc, bySelector } = createAppDom();
    const viewEl = bySelector.get('#view');
    viewEl.querySelector = (sel) => (sel === 'h1' ? viewH1 : null);

    const winListeners = new Map();
    const winStub = {
      scrollTo() {},
      addEventListener(type, fn) {
        if (!winListeners.has(type)) winListeners.set(type, []);
        winListeners.get(type).push(fn);
      },
      removeEventListener(type, fn) {
        const list = winListeners.get(type);
        if (list) winListeners.set(type, list.filter((f) => f !== fn));
      },
      dispatchEvent() { return true; },
    };

    const locStub = { hash: '#/stats' };
    const intervalIds = [];

    globalThis.document = doc;
    globalThis.window = winStub;
    globalThis.location = locStub;
    globalThis.setInterval = () => {
      const id = intervalIds.length + 1;
      intervalIds.push(id);
      return id;
    };
    globalThis.EventSource = class {
      addEventListener(type, fn) {
        if (type === 'snapshot') {
          queueMicrotask(() => fn({ data: '[]' }));
        }
      }
      close() {}
    };
    globalThis.fetch = async (url) => {
      if (url === '/api/status') {
        return jsonResponse({
          due_today: 0,
          language: { active: 'en-es', pairs: [DEFAULT_PAIR] },
          llm: { ready: false },
          tts: { provider: 'kokoro', ready: true, voices: {} },
        });
      }
      if (url === '/api/tts/voices') {
        return jsonResponse({ detail: 'TTS voices unavailable' }, 503);
      }
      if (url === '/api/stats') {
        return jsonResponse({
          articles_finished: 0,
          articles_total: 0,
          stages: { new: 0, learning: 0, young: 0, mature: 0 },
          activity_30d: [],
          articles: [],
          frequent_lookups: [],
        });
      }
      return jsonResponse({ articles: [], due_today: 0 });
    };

    try {
      await import(`../../packages/ui/static/js/main.js?test=${Date.now()}`);
      await new Promise((r) => setTimeout(r, 40));

      assert.equal(doc.title, 'Progress — Diglota');
      assert.equal(viewH1.focused, true, 'routing should move focus to view h1');
      assert.equal(viewH1.getAttribute('tabindex'), '-1');

      let cleaned = false;
      registerRouteCleanup(() => { cleaned = true; });
      locStub.hash = '#/library';
      viewH1.textContent = 'Library';
      for (const fn of (winListeners.get('hashchange') || [])) {
        await fn();
      }
      await new Promise((r) => setTimeout(r, 30));
      assert.equal(cleaned, true, 'hashchange route transition should execute registered route cleanup');
      assert.equal(doc.title, 'Library — Diglota');

      const diagEntries = getRecentErrors();
      assert.ok(
        diagEntries.some((e) => e.scope === 'ui' && e.level === 'warn' && /Failed to fetch TTS voices on startup/.test(e.message)),
        `expected startup TTS voices warning in diag log, got ${JSON.stringify(diagEntries)}`,
      );
    } finally {
      stopPolling();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
      globalThis.setInterval = prevSetInterval;
      globalThis.EventSource = prevEventSource;
      clearRecentErrors();
    }
  });
});

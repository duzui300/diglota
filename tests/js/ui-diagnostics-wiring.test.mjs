import assert from 'node:assert/strict';
import { afterEach, beforeEach, describe, it } from 'node:test';

import { clearRecentErrors, getRecentErrors } from '../../packages/ui/static/js/lib/diag.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language-state.js';
import { acceptShared, downloadShare, openSharedLesson } from '../../packages/ui/static/js/modals/share-modal.js';
import { streamSelectionExplain, streamSelectionTranslate } from '../../packages/ui/static/js/components/selection-bar.js';
import { closePopover, explainPassage, lookupWord, runPopoverStream, showLookupPanel } from '../../packages/ui/static/js/components/lookup-popover.js';
import { pendingSaveTerms, wireSaveButton } from '../../packages/ui/static/js/components/popover-save.js';
import { createFileImportController, doOfflineDiglotImport } from '../../packages/ui/static/js/modals/import-file.js';
import { createPreflightRunner } from '../../packages/ui/static/js/modals/import-preflight.js';
import { openImport } from '../../packages/ui/static/js/modals/import-modal.js';
import { invalidateImportOptions } from '../../packages/ui/static/js/components/import-controls.js';
import { playPreviewBlob, stopPreviewAudio } from '../../packages/ui/static/js/modals/settings-tts/preview.js';

const EN_PROFILE = { code: 'en', name: 'English', script: 'latin', direction: 'ltr', word_spaced: true, stopwords: [] };
const ES_PROFILE = { code: 'es', name: 'Spanish', script: 'latin', direction: 'ltr', word_spaced: true, stopwords: [] };
const EN_ES = { id: 'en-es', base: EN_PROFILE, target: ES_PROFILE };

function createHeaders(map = {}) {
  const normalized = new Map(Object.entries(map).map(([k, v]) => [k.toLowerCase(), v]));
  return {
    get(name) {
      return normalized.get(String(name).toLowerCase()) ?? null;
    },
  };
}

function createSseBody(chunks) {
  const encoder = new TextEncoder();
  let idx = 0;
  return {
    getReader() {
      return {
        async read() {
          if (idx >= chunks.length) return { value: undefined, done: true };
          return { value: encoder.encode(chunks[idx++]), done: false };
        },
        releaseLock() {},
      };
    },
  };
}

function makeEl(id = '', tag = 'div') {
  const attrs = new Map();
  const listeners = new Map();
  const classes = new Set();
  return {
    id,
    tagName: tag.toUpperCase(),
    value: '',
    hidden: false,
    disabled: false,
    textContent: '',
    innerHTML: '',
    outerHTML: '',
    className: '',
    dataset: {},
    style: {},
    files: [],
    children: [],
    offsetWidth: 300,
    offsetHeight: 160,
    append(...nodes) { this.children.push(...nodes); },
    appendChild(node) { this.children.push(node); return node; },
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) { classes.delete(c); return false; }
          classes.add(c);
          return true;
        }
        if (force) classes.add(c);
        else classes.delete(c);
        return Boolean(force);
      },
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
    async dispatch(type, evt = {}) {
      const list = listeners.get(type) || [];
      for (const fn of [...list]) await fn(evt);
    },
    async click() {
      await this.dispatch('click', { preventDefault() {}, stopPropagation() {} });
    },
    focus() {},
    remove() {},
    closest() { return null; },
    contains() { return false; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    insertAdjacentHTML(_pos, html) { this.innerHTML += html; },
    getBoundingClientRect() { return { left: 20, top: 80, right: 120, bottom: 100, width: 100, height: 20 }; },
  };
}

function createDomEnv(ids = []) {
  const map = new Map();
  for (const id of ids) {
    map.set(`#${id}`, makeEl(id));
  }
  const body = makeEl('body', 'body');
  body.children = [];
  body.appendChild = (el) => {
    body.children.push(el);
    return el;
  };
  const doc = {
    activeElement: null,
    body,
    documentElement: { lang: 'en', dataset: {}, style: { setProperty() {} } },
    querySelector(sel) { return map.get(sel) || null; },
    querySelectorAll() { return []; },
    getElementById(id) { return map.get(`#${id}`) || null; },
    createElement(tag) { return makeEl('', tag); },
    addEventListener() {},
    removeEventListener() {},
  };
  const win = {
    scrollX: 0,
    scrollY: 0,
    innerWidth: 1024,
    innerHeight: 768,
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() { return true; },
  };
  return { map, doc, win, el: (id) => map.get(`#${id}`) };
}

describe('UI diagnostics and requestId wiring across modals, popovers, and blob export', () => {
  const origFetch = globalThis.fetch;
  const origDocument = globalThis.document;
  const origWindow = globalThis.window;
  const origLocation = globalThis.location;
  const origAudio = globalThis.Audio;
  const origUrlCreate = URL.createObjectURL;
  const origUrlRevoke = URL.revokeObjectURL;

  beforeEach(() => {
    clearRecentErrors();
    pendingSaveTerms.clear();
    invalidateImportOptions();
    hydrateLanguage({
      active: 'en-es',
      pairs: [EN_ES],
      profiles: [EN_PROFILE, ES_PROFILE],
    });
  });

  afterEach(() => {
    stopPreviewAudio();
    closePopover({ restore: false });
    clearRecentErrors();
    pendingSaveTerms.clear();
    if (origFetch === undefined) delete globalThis.fetch;
    else globalThis.fetch = origFetch;
    if (origDocument === undefined) delete globalThis.document;
    else globalThis.document = origDocument;
    if (origWindow === undefined) delete globalThis.window;
    else globalThis.window = origWindow;
    if (origLocation === undefined) delete globalThis.location;
    else globalThis.location = origLocation;
    if (origAudio === undefined) delete globalThis.Audio;
    else globalThis.Audio = origAudio;
    URL.createObjectURL = origUrlCreate;
    URL.revokeObjectURL = origUrlRevoke;
  });

  it('share-modal.js logs downloadShare, lookAtShared, and acceptShared failures with requestId', async () => {
    const env = createDomEnv([
      'toasts', 'modal', 'modal-title', 'modal-body',
      'share-file', 'share-paste', 'share-paste-error', 'share-look', 'share-report', 'share-accept',
    ]);
    env.el('modal').hidden = true;
    env.el('modal').querySelector = () => makeEl('modal-card');
    globalThis.document = env.doc;
    globalThis.window = env.win;

    // 1. downloadShare HTTP 500 with X-Request-ID
    globalThis.fetch = async () => ({
      ok: false,
      status: 500,
      headers: createHeaders({ 'X-Request-ID': 'req-share-export-1' }),
      text: async () => JSON.stringify({ detail: 'Export storage error' }),
    });
    const ok = await downloadShare('demo-story');
    assert.equal(ok, false);
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'share' && e.error?.requestId === 'req-share-export-1' && e.meta?.slug === 'demo-story'),
      'downloadShare HTTP failure should record share entry with requestId',
    );

    // 2. lookAtShared HTTP 500 with X-Request-ID
    clearRecentErrors();
    openSharedLesson();
    env.el('share-paste').value = '---\ntitle: Broken\n---\nBody';
    globalThis.fetch = async () => ({
      ok: false,
      status: 500,
      headers: createHeaders({ 'X-Request-ID': 'req-share-inspect-2' }),
      text: async () => JSON.stringify({ detail: 'Inspect failed' }),
    });
    await env.el('share-look').click();
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'share' && e.error?.requestId === 'req-share-inspect-2'),
      'lookAtShared failure should record share entry with requestId',
    );

    // 3. acceptShared HTTP 500 with X-Request-ID
    clearRecentErrors();
    globalThis.fetch = async () => ({
      ok: false,
      status: 500,
      headers: createHeaders({ 'X-Request-ID': 'req-share-import-3' }),
      text: async () => JSON.stringify({ detail: 'Import failed' }),
    });
    await acceptShared('---\ntitle: Shared\n---', { button: env.el('share-accept') });
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'share' && e.error?.requestId === 'req-share-import-3'),
      'acceptShared failure should record share entry with requestId',
    );
  });

  it('streaming popovers log explain/translate SSE errors with requestId and ignore AbortError/stale requests', async () => {
    const env = createDomEnv(['popover', 'pop-term', 'pop-sub', 'pop-body', 'pop-actions', 'live-polite', 'live-assertive']);
    env.el('popover').hidden = true;
    globalThis.document = env.doc;
    globalThis.window = env.win;

    const anchor = makeEl('anchor');

    // 1. streamSelectionExplain SSE error frame with request_id
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: createHeaders({ 'content-type': 'text/event-stream', 'X-Request-ID': 'req-explain-hdr' }),
      body: createSseBody([
        'event: error\ndata: {"detail":"Explain LLM timeout","request_id":"req-explain-frame-1"}\n\n',
      ]),
    });
    await streamSelectionExplain('hola mundo', anchor, { slug: 'es-story', pair: EN_ES });
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'selection-explain' && e.error?.requestId === 'req-explain-frame-1'),
      'streamSelectionExplain should record selection-explain entry with requestId',
    );

    // 2. streamSelectionTranslate non-OK HTTP with X-Request-ID
    clearRecentErrors();
    globalThis.fetch = async () => ({
      ok: false,
      status: 502,
      headers: createHeaders({ 'X-Request-ID': 'req-translate-http-2' }),
      text: async () => JSON.stringify({ detail: 'Translate unavailable' }),
    });
    await streamSelectionTranslate('hola mundo', 'English', anchor, EN_ES, 'es-story');
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'selection-translate' && e.error?.requestId === 'req-translate-http-2'),
      'streamSelectionTranslate should record selection-translate entry with requestId',
    );

    // 3. lookup-popover explainPassage SSE error frame with request_id
    clearRecentErrors();
    showLookupPanel('hola', anchor, '');
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: createHeaders({ 'content-type': 'text/event-stream' }),
      body: createSseBody([
        'event: error\ndata: {"detail":"Passage explain error","request_id":"req-passage-3"}\n\n',
      ]),
    });
    await explainPassage('hola', 'Hola mundo.', anchor, { slug: 'es-story', pair: EN_ES });
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'lookup-explain' && e.error?.requestId === 'req-passage-3'),
      'explainPassage should record lookup-explain entry with requestId',
    );

    // 4. AbortError adds zero entries
    clearRecentErrors();
    showLookupPanel('hola', anchor, '');
    globalThis.fetch = async () => {
      const err = new Error('aborted');
      err.name = 'AbortError';
      throw err;
    };
    await runPopoverStream({
      url: '/api/explain/stream',
      body: { text: 'hola' },
      anchor,
      onFrame() {},
      onFinish() {},
      onFail() { assert.fail('onFail must not run on AbortError'); },
    });
    assert.equal(getRecentErrors().length, 0, 'AbortError must add zero diagnostic entries');

    // 5. Stale popover (closed/superseded before rejection) adds zero entries
    clearRecentErrors();
    const otherAnchor = makeEl('other-anchor');
    showLookupPanel('hola', anchor, '');
    globalThis.fetch = async () => {
      showLookupPanel('adios', otherAnchor, '');
      const err = new Error('late failure');
      err.requestId = 'req-stale-ignored';
      throw err;
    };
    await runPopoverStream({
      url: '/api/explain/stream',
      body: { text: 'hola' },
      anchor,
      onFrame() {},
      onFinish() {},
      onFail() { assert.fail('onFail must not run on stale anchor'); },
    });
    assert.equal(getRecentErrors().length, 0, 'Stale popover error must add zero diagnostic entries');
  });

  it('lookup-popover.js and popover-save.js log word lookup and save failures with requestId', async () => {
    const env = createDomEnv(['popover', 'pop-term', 'pop-sub', 'pop-body', 'pop-actions', 'pop-save', 'toasts', 'live-polite', 'live-assertive']);
    env.el('popover').hidden = true;
    globalThis.document = env.doc;
    globalThis.window = env.win;

    const anchor = makeEl('word-anchor');

    // 1. lookupWord HTTP 500 with X-Request-ID
    globalThis.fetch = async () => ({
      ok: false,
      status: 500,
      headers: createHeaders({ 'X-Request-ID': 'req-lookup-http-1' }),
      text: async () => JSON.stringify({ detail: 'Lookup backend down' }),
    });
    await lookupWord('gato', 'El gato.', 'es-story', anchor, new Set(), { pair: EN_ES });
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'lookup-popover' && e.error?.requestId === 'req-lookup-http-1'),
      'lookupWord catch should log lookup-popover entry with requestId',
    );

    // 2. lookupWord data.error branch with request_id
    clearRecentErrors();
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: createHeaders(),
      text: async () => JSON.stringify({ error: 'Dictionary miss', detail: 'No entry', request_id: 'req-lookup-data-2' }),
    });
    await lookupWord('gato', 'El gato.', 'es-story', anchor, new Set(), { pair: EN_ES });
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'lookup-popover' && e.error?.requestId === 'req-lookup-data-2'),
      'lookupWord data.error should log lookup-popover entry with requestId',
    );

    // 3. lookupWord AbortError logs nothing
    clearRecentErrors();
    globalThis.fetch = async () => {
      const err = new Error('aborted');
      err.name = 'AbortError';
      throw err;
    };
    await lookupWord('gato', 'El gato.', 'es-story', anchor, new Set(), { pair: EN_ES });
    assert.equal(getRecentErrors().length, 0);

    // 4. popover-save wireSaveButton HTTP 500 with X-Request-ID resets button & logs
    clearRecentErrors();
    const saveBtn = env.el('pop-save');
    saveBtn.textContent = 'Save word';
    wireSaveButton(
      { term: 'gato', lemma: 'gato', gloss: 'cat' },
      { word: 'gato', sentence: 'El gato.', slug: 'es-story', anchor, savedTerm: new Set(), pair: EN_ES },
    );
    globalThis.fetch = async () => ({
      ok: false,
      status: 500,
      headers: createHeaders({ 'X-Request-ID': 'req-save-500' }),
      text: async () => JSON.stringify({ detail: 'DB write failed' }),
    });
    await saveBtn.click();
    assert.equal(saveBtn.textContent, 'Save word');
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'popover-save' && e.error?.requestId === 'req-save-500'),
      'popover-save failure should log popover-save entry with requestId',
    );
  });

  it('import-file.js, import-preflight.js, and import-modal.js log failures with requestId and ignore AbortError', async () => {
    const env = createDomEnv([
      'toasts', 'modal', 'modal-title', 'modal-body', 'live-polite', 'live-assertive',
      'import-form', 'import-link-fields', 'import-file-fields', 'import-paste-fields', 'import-source-field',
      'import-dropzone', 'import-file-input', 'import-file-status', 'import-file-error',
      'import-chapter-field', 'import-chapter', 'import-chapter-preview', 'import-diglot-callout',
      'import-title', 'import-title-error', 'import-url', 'import-url-error', 'import-text', 'import-text-error',
      'import-source-url', 'import-source-url-error', 'import-preview-btn', 'import-paste-preview-btn',
      'import-link-preflight', 'import-paste-preflight', 'import-go', 'import-job',
    ]);
    env.el('modal').hidden = true;
    env.el('modal').querySelector = () => makeEl('modal-card');
    globalThis.document = env.doc;
    globalThis.window = env.win;

    // 1. import-file: doOfflineDiglotImport failure (/api/share/import)
    const offlineBtn = makeEl('import-diglot-direct', 'button');
    offlineBtn.textContent = 'Import now';
    globalThis.fetch = async () => ({
      ok: false,
      status: 500,
      headers: createHeaders({ 'X-Request-ID': 'req-share-offline-1' }),
      text: async () => JSON.stringify({ detail: 'Share import failed' }),
    });
    await doOfflineDiglotImport(offlineBtn, '---\ntitle: Demo\n---', { lessonPairId: 'en-es' });
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'import-file' && e.error?.requestId === 'req-share-offline-1'),
      'doOfflineDiglotImport should log import-file entry with requestId',
    );

    // 2. import-file: /api/import/extract failure
    clearRecentErrors();
    createFileImportController({
      applyImportMode() {},
      resetSubmitButton() {},
      findPairById: () => EN_ES,
    });
    const fakeFile = {
      name: 'story.txt',
      arrayBuffer: async () => new TextEncoder().encode('Hello world').buffer,
    };
    env.el('import-file-input').files = [fakeFile];
    globalThis.fetch = async () => ({
      ok: false,
      status: 500,
      headers: createHeaders({ 'X-Request-ID': 'req-extract-2' }),
      text: async () => JSON.stringify({ detail: 'Extract failed' }),
    });
    await env.el('import-file-input').dispatch('change');
    for (let i = 0; i < 20 && !getRecentErrors().some((e) => e.scope === 'import-file' && e.error?.requestId === 'req-extract-2'); i += 1) {
      await Promise.resolve();
    }
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'import-file' && e.error?.requestId === 'req-extract-2'),
      'extractLocalFile failure should log import-file entry with requestId',
    );

    // 3. import-preflight: /api/import/inspect failure + AbortError silence
    clearRecentErrors();
    const preflightState = { inFlight: false, submitting: false, lastKey: '', lastData: null };
    env.el('import-url').value = 'https://example.com/article?token=secret';
    const runPreflight = createPreflightRunner({
      preflightState,
      applyImportMode() {},
      resetSubmitButton() {},
      isFileBlocked: () => false,
    });
    globalThis.fetch = async () => ({
      ok: false,
      status: 502,
      headers: createHeaders({ 'X-Request-ID': 'req-preflight-3' }),
      text: async () => JSON.stringify({ detail: 'Upstream blocked' }),
    });
    await runPreflight('link');
    const preflightErr = getRecentErrors().find((e) => e.scope === 'import-preflight');
    assert.ok(preflightErr, 'preflight failure should log import-preflight entry');
    assert.equal(preflightErr.error?.requestId, 'req-preflight-3');
    assert.equal(JSON.stringify(preflightErr).includes('token=secret'), false, 'must not leak URL query string');

    clearRecentErrors();
    globalThis.fetch = async () => {
      const err = new Error('aborted');
      err.name = 'AbortError';
      throw err;
    };
    await runPreflight('link');
    assert.equal(getRecentErrors().length, 0, 'aborted preflight must log zero entries');

    // 4. import-modal: submitImport failure on /api/import and /api/jobs/{id}
    clearRecentErrors();
    let importCall = 0;
    globalThis.fetch = async (url) => {
      const s = String(url);
      if (s === '/api/import/options') {
        return {
          ok: true,
          status: 200,
          headers: createHeaders(),
          text: async () => JSON.stringify({
            levels: [{ id: 'A2', label: 'A2' }],
            ratios: [{ value: 0.3, label: '30%' }],
            weaves: [{ id: 'words', label: 'Words' }],
            defaults: { level: 'A2', ratio: 0.3, weave: 'words' },
          }),
        };
      }
      if (s === '/api/import') {
        importCall += 1;
        if (importCall === 1) {
          return {
            ok: false,
            status: 500,
            headers: createHeaders({ 'X-Request-ID': 'req-import-submit-4' }),
            text: async () => JSON.stringify({ detail: 'Queue full' }),
          };
        }
        return {
          ok: true,
          status: 200,
          headers: createHeaders(),
          text: async () => JSON.stringify({ job_id: 'job-99' }),
        };
      }
      if (s === '/api/jobs/job-99') {
        return {
          ok: false,
          status: 503,
          headers: createHeaders({ 'X-Request-ID': 'req-import-job-5' }),
          text: async () => JSON.stringify({ detail: 'Job lookup failed' }),
        };
      }
      return { ok: true, status: 200, headers: createHeaders(), text: async () => '{}' };
    };
    await openImport('', 'My Paste', {
      mode: 'paste',
      text: 'This is a long enough sample paragraph with plenty of words for weaving a lesson cleanly.',
    });
    await env.el('import-go').click();
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'import-modal' && e.error?.requestId === 'req-import-submit-4'),
      '/api/import failure should log import-modal entry with requestId',
    );

    clearRecentErrors();
    await env.el('import-go').click();
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'import-modal' && e.error?.requestId === 'req-import-job-5'),
      '/api/jobs/{id} failure should log import-modal entry with requestId',
    );
  });

  it('settings-tts/preview.js logs settings-tts warning inside audio.onerror and ignores stale onerror', async () => {
    const env = createDomEnv(['live-polite', 'live-assertive']);
    globalThis.document = env.doc;
    globalThis.window = env.win;

    const createdAudio = [];
    URL.createObjectURL = () => 'blob:preview-1';
    URL.revokeObjectURL = () => {};
    globalThis.Audio = class FakeAudio {
      constructor(src) {
        this.src = src;
        this.error = { name: 'MediaError', message: 'MEDIA_ERR_DECODE' };
        createdAudio.push(this);
      }
      async play() {}
      pause() {}
    };

    const resultEl = makeEl('settings-tts-test-result');
    await playPreviewBlob({
      resultEl,
      loadBlob: async () => new Blob(['audio'], { type: 'audio/mpeg' }),
      playbackWarnMessage: 'Voice sample playback failed',
    });
    assert.equal(createdAudio.length, 1);

    // Fire audio.onerror while active -> must log settings-tts warning
    createdAudio[0].onerror({});
    assert.ok(
      getRecentErrors().some((e) => e.scope === 'settings-tts' && e.message === 'Voice sample playback failed'),
      'audio.onerror should record settings-tts warning',
    );
    assert.match(resultEl.textContent, /Voice sample playback failed/);

    // Fire audio.onerror after stopPreviewAudio() -> must log zero entries
    clearRecentErrors();
    await playPreviewBlob({
      resultEl,
      loadBlob: async () => new Blob(['audio'], { type: 'audio/mpeg' }),
      playbackWarnMessage: 'Voice sample playback failed',
    });
    const staleHandler = createdAudio[1].onerror;
    stopPreviewAudio();
    staleHandler({});
    assert.equal(getRecentErrors().length, 0, 'stale audio.onerror must add zero diagnostic entries');
  });
});

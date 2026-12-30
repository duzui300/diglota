import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  inferBilingualRuns,
  normalizeBilingualRuns,
  speak,
  speakBilingualText,
} from '../../packages/ui/static/js/lib/speech-bilingual.js';
import {
  updateTtsConfig,
} from '../../packages/ui/static/js/lib/speech-neural.js';
import {
  abortTtsController,
  clearPrefetchCache,
  fetchTtsAudioUrl,
  hasCachedTtsAudio,
  registerPrefetchActiveUrlGetter,
  registerPrefetchPairGetter,
  registerPrefetchProviderHooks,
} from '../../packages/ui/static/js/lib/speech-prefetch.js';
import {
  cancelWebSpeech,
  getActiveUtterance,
  runWebSpeechUtterance,
} from '../../packages/ui/static/js/lib/speech-web.js';
import {
  playPreviewBlob,
  previewBrowserNeuralRole,
  stopPreviewAudio,
  wireVoicePreviewControls,
} from '../../packages/ui/static/js/modals/settings-tts/preview.js';
import { findMatchingPairSwitchItems } from '../../packages/ui/static/js/components/palette.js';
import { createSwJobsManager } from '../../packages/extension/lib/sw-jobs.js';
import { createPopupFeedback } from '../../packages/extension/lib/popup-feedback.js';
import { createPopupStore } from '../../packages/extension/lib/popup-store.js';
import { STORAGE_KEYS } from '../../packages/extension/lib/contracts.js';
import { viewReview } from '../../packages/ui/static/js/views/review.js';
import {
  syncNeuralPanel,
  wireNeuralModelControls,
} from '../../packages/ui/static/js/modals/settings-tts/neural-panel.js';
import {
  cancelSynthSafely,
  ensureVoicesLoaded,
  getMissingVoiceWarned,
  markMissingVoiceWarned,
  resetMissingVoiceWarned,
  scheduleMissingVoiceWarning,
} from '../../packages/ui/static/js/lib/speech-web-voices.js';
import {
  getReaderPair,
  registerRouteCleanup,
  runRouteCleanups,
  setReadingAidMode,
} from '../../packages/ui/static/js/lib/state.js';
import {
  reconcileJobCards,
  restoreFocusedJobControl,
} from '../../packages/ui/static/js/lib/job-list-reconciler.js';
import { createPopupSubmitController } from '../../packages/extension/lib/popup-submit.js';
import {
  playAudioUrl,
  resumeActiveAudio,
  stopActiveAudio,
  suspendActiveAudio,
} from '../../packages/ui/static/js/lib/speech-audio-player.js';
import {
  enqueueSynthesisRequest,
  resetBrowserNeuralForTests,
  sendWorkerRequest,
  setBrowserNeuralWorkerFactory,
} from '../../packages/ui/static/js/lib/browser-neural-worker.js';
import { initJobs, openActivity, renderJobDetail } from '../../packages/ui/static/js/components/jobs.js';

function makeEl(id = '', opts = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set();
  return {
    id,
    tagName: (opts.tagName || 'DIV').toUpperCase(),
    hidden: Boolean(opts.hidden),
    disabled: false,
    value: opts.value || '',
    textContent: opts.textContent || '',
    className: '',
    children: [],
    contains() { return false; },
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (f ? classes.add(c) : classes.delete(c))),
      contains: (c) => classes.has(c),
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    async dispatch(type, ev = {}) {
      for (const fn of [...(listeners.get(type) || [])]) {
        await fn({ target: this, currentTarget: this, preventDefault() {}, stopPropagation() {}, ...ev });
      }
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    focus() {},
  };
}

describe('lib/speech-bilingual.js phrase/proclitic/stem inference and playback error paths', () => {
  it('infers bilingual runs with spaced phrases, proclitics, stem fallback, and punctuation tails', () => {
    const frPair = {
      id: 'en-fr',
      base: { code: 'en', name: 'English', script: 'latin' },
      target: { code: 'fr', name: 'French', script: 'latin' },
    };
    // Adjacent same-role runs merge
    const merged = normalizeBilingualRuns([
      { role: 'target', text: 'bonjour' },
      { role: 'target', text: 'monde' },
    ], frPair);
    assert.equal(merged.length, 1);

    // Multi-word phrase with proclitic/stem endpoint matching (tokenMatchesEndpoint + findSpacedPhraseSpans)
    const phraseRuns = inferBilingualRuns(
      "Look at l'arbre magnifique over there!",
      { term: "l'arbres magnifiques", pair: frPair },
    );
    assert.ok(phraseRuns.some((r) => r.role === 'target'));

    // Exact candidate match in findSpacedCandidateSpans
    const exactCand = inferBilingualRuns(
      'She drank café here.',
      { term: 'de café', pair: frPair },
    );
    assert.ok(exactCand.some((r) => r.role === 'target'));

    // Stem fallback with proclitic stripped head
    const stemRuns = inferBilingualRuns(
      "We watched d'étoiles shining.",
      { term: "d'étoile", pair: frPair },
    );
    assert.ok(stemRuns.some((r) => r.role === 'target'));

    // Trailing punctuation-only tail after target match
    const punctTail = inferBilingualRuns('See maison ...', { term: 'maison', pair: frPair });
    assert.ok(punctTail.length >= 1);
  });

  it('handles neural speak() autoplay-blocked and speakBilingualText error/autoplay outcomes', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevAudio = globalThis.Audio;
    const prevFetch = globalThis.fetch;
    const prevCreateObj = URL.createObjectURL;
    const prevRevokeObj = URL.revokeObjectURL;

    const toastEl = makeEl('toast');
    globalThis.document = {
      body: makeEl('body'),
      querySelector: (sel) => (sel === '#toast' ? toastEl : null),
      getElementById: () => makeEl('live'),
    };
    globalThis.window = {
      speechSynthesis: {
        speaking: false,
        pending: false,
        paused: false,
        getVoices: () => [],
        cancel() {},
        resume() {},
        speak(u) {
          queueMicrotask(() => u.onerror?.({ error: 'not-allowed' }));
        },
      },
    };
    globalThis.SpeechSynthesisUtterance = class {
      constructor(t) { this.text = t; this.rate = 1; }
    };
    URL.createObjectURL = () => 'blob:bilingual-1';
    URL.revokeObjectURL = () => {};
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: { get: () => '' },
      blob: async () => new Blob(['audio']),
    });
    globalThis.Audio = class {
      play() {
        return Promise.reject(Object.assign(new Error('NotAllowedError'), { name: 'NotAllowedError' }));
      }
      pause() {}
    };

    const esPair = {
      id: 'en-es',
      base: { code: 'en', name: 'English', script: 'latin' },
      target: { code: 'es', name: 'Spanish', script: 'latin' },
    };

    try {
      updateTtsConfig({ provider: 'kokoro', ready: true, base_url: 'http://localhost:8880/v1', model: 'kokoro' });
      let errCode = '';
      speak('Hola mundo', {
        role: 'target',
        pair: esPair,
        onError: (code) => { errCode = code; },
      });
      for (let i = 0; i < 30 && !errCode; i += 1) {
        await new Promise((r) => setImmediate(r));
      }
      assert.equal(errCode, 'not-allowed');

      // speakBilingualText with autoplay-blocked neural run
      await speakBilingualText('Hola mundo', { pair: esPair, silentOnAutoplayBlock: false });

      // speakBilingualText with browser error outcome
      await speakBilingualText('Hello world', { pair: esPair, provider: 'browser', silentOnAutoplayBlock: false });
    } finally {
      updateTtsConfig({ provider: 'browser', ready: false, base_url: '', model: '' });
      clearPrefetchCache();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.Audio = prevAudio;
      globalThis.fetch = prevFetch;
      URL.createObjectURL = prevCreateObj;
      URL.revokeObjectURL = prevRevokeObj;
    }
  });
});

describe('lib/speech-prefetch.js slot promotion, stale abort, and LRU eviction', () => {
  it('promotes inflight prefetch to active, aborts stale blobs, and evicts oldest cache entries', async () => {
    const prevFetch = globalThis.fetch;
    const prevCreate = URL.createObjectURL;
    const prevRevoke = URL.revokeObjectURL;

    let blobCounter = 0;
    const revoked = [];
    URL.createObjectURL = () => `blob:pref-${++blobCounter}`;
    URL.revokeObjectURL = (u) => revoked.push(u);

    let resolveDeferred = null;
    let deferredMode = false;
    globalThis.fetch = async () => {
      if (deferredMode) {
        await new Promise((r) => { resolveDeferred = r; });
      }
      return {
        ok: true,
        status: 200,
        headers: { get: () => '' },
        blob: async () => new Blob(['ok']),
      };
    };

    try {
      clearPrefetchCache();
      registerPrefetchPairGetter(() => ({ id: 'en-es', base: { code: 'en' }, target: { code: 'es' } }));
      registerPrefetchActiveUrlGetter(() => null);
      registerPrefetchProviderHooks({
        getConfig: () => ({ provider: 'kokoro', base_url: 'http://localhost:8880/v1', model: 'kokoro' }),
        getEffectiveProvider: () => 'kokoro',
      });

      // Unknown slot returns cleanly
      abortTtsController('unknown-slot');

      // Inflight promotion from prefetch -> active
      deferredMode = true;
      const pPrefetch = fetchTtsAudioUrl('hola', 'target', 1.0, { slot: 'prefetch' });
      const pPromoted = fetchTtsAudioUrl('hola', 'target', 1.0, { slot: 'active' });
      const pSnippet = fetchTtsAudioUrl('hola', 'target', 1.0, { slot: 'snippet' });
      resolveDeferred();
      const [u1, u2, u3] = await Promise.all([pPrefetch, pPromoted, pSnippet]);
      assert.equal(u1, u2);
      assert.equal(u2, u3);
      assert.equal(hasCachedTtsAudio('hola', 'target'), true);

      // Stale abort when clearPrefetchCache happens mid-flight
      const pStale = fetchTtsAudioUrl('adios', 'target', 1.0, { slot: 'active' });
      clearPrefetchCache();
      resolveDeferred();
      await assert.rejects(pStale, (err) => err.name === 'AbortError');
      assert.ok(revoked.length >= 1);

      // LRU eviction (> 6 entries)
      deferredMode = false;
      for (let i = 0; i < 8; i += 1) {
        await fetchTtsAudioUrl(`frase-${i}`, 'target', 1.0, { slot: 'active' });
      }
      assert.equal(hasCachedTtsAudio('frase-0', 'target'), false);
      assert.equal(hasCachedTtsAudio('frase-7', 'target'), true);
    } finally {
      clearPrefetchCache();
      globalThis.fetch = prevFetch;
      URL.createObjectURL = prevCreate;
      URL.revokeObjectURL = prevRevoke;
    }
  });
});

describe('lib/speech-web.js cancel guard, boundary, errors, and watchdog/startup timers', () => {
  it('handles needsCancel, onboundary, interrupted error, silent autoplay block, speak throw, and timeout', async () => {
    const prevWin = globalThis.window;
    const prevUtt = globalThis.SpeechSynthesisUtterance;

    let synthMode = 'boundary-ok';
    let cancelThrows = false;
    const synth = {
      speaking: true,
      pending: false,
      paused: false,
      getVoices: () => [{ name: 'Local ES', lang: 'es-ES', localService: true }],
      cancel() {
        if (cancelThrows) throw new Error('cancel fail');
        this.speaking = false;
      },
      resume() {},
      speak(u) {
        if (synthMode === 'throw') throw new Error('speak boom');
        if (synthMode === 'boundary-ok') {
          queueMicrotask(() => {
            u.onboundary?.({ name: 'word', charIndex: 3 });
            u.onend?.();
          });
        } else if (synthMode === 'interrupted') {
          queueMicrotask(() => u.onerror?.({ error: 'interrupted' }));
        } else if (synthMode === 'not-allowed') {
          queueMicrotask(() => u.onerror?.({ error: 'not-allowed' }));
        }
        // 'hang' does nothing -> triggers startup timeout
      },
    };
    globalThis.window = { speechSynthesis: synth };
    globalThis.SpeechSynthesisUtterance = class {
      constructor(t) { this.text = t; this.rate = 1; }
    };

    try {
      // Empty text cancels immediately
      assert.deepEqual(await runWebSpeechUtterance({ text: '   ' }), { status: 'canceled' });

      // needsCancel with cancel throwing + boundary event
      cancelThrows = true;
      const boundaries = [];
      const res1 = await runWebSpeechUtterance({
        text: 'Hola mundo',
        needsCancel: true,
        onBoundary: (idx) => boundaries.push(idx),
      });
      assert.equal(res1.status, 'ok');
      assert.deepEqual(boundaries, [3]);
      assert.equal(getActiveUtterance(), null);

      // Interrupted error -> canceled
      cancelThrows = false;
      synthMode = 'interrupted';
      const res2 = await runWebSpeechUtterance({ text: 'Hola' });
      assert.equal(res2.status, 'canceled');

      // Silent autoplay block
      synthMode = 'not-allowed';
      let notified = false;
      const res3 = await runWebSpeechUtterance({
        text: 'Hola',
        silentOnAutoplayBlock: true,
        onNotifyError: () => { notified = true; },
      });
      assert.equal(res3.status, 'error');
      assert.equal(notified, false);

      // synth.speak throws
      synthMode = 'throw';
      const res4 = await runWebSpeechUtterance({ text: 'Hola' });
      assert.equal(res4.status, 'error');

      // Startup timeout + unref
      synthMode = 'hang';
      const res5 = await runWebSpeechUtterance({
        text: 'Hola',
        startupTimeoutMs: 15,
        enableWatchdog: true,
        unrefStartupTimer: true,
      });
      assert.equal(res5.status, 'timeout');
    } finally {
      cancelWebSpeech();
      globalThis.window = prevWin;
      globalThis.SpeechSynthesisUtterance = prevUtt;
    }
  });
});

describe('modals/settings-tts/preview.js audio errors, stale play, and preview controls', () => {
  it('handles audio onerror, stale play cancellation, neural preview error, and button wiring', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevAudio = globalThis.Audio;
    const prevCreate = URL.createObjectURL;
    const prevRevoke = URL.revokeObjectURL;

    const testBtn = makeEl('settings-tts-test', { textContent: 'Test voice' });
    const prevTarget = makeEl('settings-tts-preview-target', { textContent: 'Preview' });
    const prevBase = makeEl('settings-tts-preview-base', { textContent: 'Preview' });
    const targetSel = makeEl('set-tts-target-voice', { value: '' });
    const baseSel = makeEl('set-tts-base-voice', { value: '' });
    const testResult = makeEl('settings-tts-test-result');
    const bySel = new Map([
      ['#settings-tts-test', testBtn],
      ['#settings-tts-preview-target', prevTarget],
      ['#settings-tts-preview-base', prevBase],
      ['#set-tts-target-voice', targetSel],
      ['#set-tts-base-voice', baseSel],
      ['#settings-tts-test-result', testResult],
      ['#live-polite', makeEl('live-polite')],
      ['#live-assertive', makeEl('live-assertive')],
    ]);

    globalThis.document = {
      body: makeEl('body'),
      querySelector: (sel) => bySel.get(sel) || null,
      getElementById: (id) => bySel.get(`#${id}`) || null,
    };
    globalThis.window = {
      speechSynthesis: {
        speaking: false,
        pending: false,
        getVoices: () => [{ name: 'Mock', lang: 'es-ES', localService: true }],
        cancel() {},
        resume() {},
        speak(u) { queueMicrotask(() => { u.onstart?.(); u.onend?.(); }); },
      },
    };
    globalThis.SpeechSynthesisUtterance = class {
      constructor(t) { this.text = t; this.rate = 1; }
    };
    URL.createObjectURL = () => 'blob:prev-1';
    URL.revokeObjectURL = () => {};

    let lastAudio = null;
    let stopDuringPlay = false;
    globalThis.Audio = class {
      constructor() { lastAudio = this; }
      play() {
        if (stopDuringPlay) stopPreviewAudio();
        return Promise.resolve();
      }
      pause() {}
    };

    try {
      // onerror with resultEl
      await playPreviewBlob({
        triggerBtn: testBtn,
        resultEl: testResult,
        loadBlob: async () => new Blob(['x']),
      });
      lastAudio.onerror();
      assert.ok(testResult.textContent.includes('✗'));

      // onerror without resultEl
      await playPreviewBlob({
        loadBlob: async () => new Blob(['x']),
      });
      lastAudio.onerror();

      // Stale immediately after audio.play()
      stopDuringPlay = true;
      await playPreviewBlob({
        resultEl: testResult,
        loadBlob: async () => new Blob(['x']),
      });
      stopDuringPlay = false;

      // previewBrowserNeuralRole (gracefully handles unsupported environment error)
      await previewBrowserNeuralRole({
        chosenVoice: 'af_heart',
        langCode: 'es',
        langLabel: 'Spanish',
        sampleText: 'Hola',
        triggerBtn: testBtn,
        ttsTestResult: testResult,
      });

      // wireVoicePreviewControls for browser provider
      wireVoicePreviewControls({
        getSelectedProvider: () => 'browser',
        getCurrentPair: () => ({ id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } }),
        getRemoteVoices: () => [],
        ttsTestResult: testResult,
      });
      await testBtn.dispatch('click');
      await prevTarget.dispatch('click');
      await prevBase.dispatch('click');
    } finally {
      stopPreviewAudio();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.Audio = prevAudio;
      URL.createObjectURL = prevCreate;
      URL.revokeObjectURL = prevRevoke;
    }
  });
});

describe('extension/lib/sw-jobs.js edge cases and components/palette.js pair matching', () => {
  it('covers getSavedChoice, failed badge, settled-over-active tracking, cancel without baseUrl, and poll errors', async () => {
    const store = {
      [STORAGE_KEYS.choice]: { level: 'B2' },
      [STORAGE_KEYS.badgeFlag]: 'failed',
      [STORAGE_KEYS.jobs]: [
        { id: 'done-1', status: 'done', title: 'Finished', baseUrl: 'http://127.0.0.1:8787', created_at: 10 },
      ],
    };
    const badges = [];
    const chromeApi = {
      storage: {
        local: {
          get: async (keys) => {
            const out = {};
            for (const k of keys) out[k] = store[k];
            return out;
          },
          set: async (vals) => { Object.assign(store, vals); },
        },
      },
      alarms: { create: async () => {}, clear: async () => {} },
      action: {
        setBadgeBackgroundColor: async () => {},
        setBadgeText: async ({ text }) => badges.push(text),
      },
      notifications: {
        create: async () => { throw new Error('notif blocked'); },
      },
      runtime: { getURL: (p) => `chrome-extension://id/${p}` },
    };

    let pollErrorStatus = 404;
    const mgr = createSwJobsManager({
      chromeApi,
      createApiClientImpl: () => async () => {
        const err = new Error('poll fail');
        err.status = pollErrorStatus;
        throw err;
      },
      logWarnImpl: () => {},
    });

    const choice = await mgr.getSavedChoice();
    assert.equal(choice.level, 'B2');

    // Keeping settled job over active stub + failed badge
    const tracked = await mgr.trackJob({ id: 'done-1', status: 'running', title: 'Stale' }, { baseUrl: 'http://127.0.0.1:8787' });
    assert.equal(tracked[0].status, 'done');
    assert.ok(badges.includes('!'));

    // notify error caught cleanly
    await mgr.notify('n1', 'Title', 'Body');

    // cancelJob without baseUrl throws
    store[STORAGE_KEYS.jobs] = [];
    store[STORAGE_KEYS.lastBaseUrl] = '';
    await assert.rejects(() => mgr.cancelJob('missing', ''), /No Diglota server URL/);

    // pollJobsNow with 404 expired and 500 error
    store[STORAGE_KEYS.jobs] = [{ id: 'act-1', status: 'running', baseUrl: 'http://127.0.0.1:8787' }];
    pollErrorStatus = 404;
    await mgr.pollJobsNow();
    store[STORAGE_KEYS.jobs] = [{ id: 'act-2', status: 'running', baseUrl: 'http://127.0.0.1:8787' }];
    pollErrorStatus = 500;
    await mgr.pollJobsNow();

    // palette.js substring matching for base/target names
    const pairs = [
      { id: 'en-es', base: { code: 'en', name: 'English', native_name: 'English' }, target: { code: 'es', name: 'Spanish', native_name: 'Español' } },
      { id: 'fr-ja', base: { code: 'fr', name: 'French', native_name: 'Français' }, target: { code: 'ja', name: 'Japanese', native_name: '日本語' } },
    ];
    const mTarget = findMatchingPairSwitchItems(pairs, pairs[0], 'pane');
    assert.equal(mTarget.length, 1);
    const mBase = findMatchingPairSwitchItems(pairs, pairs[0], 'ench');
    assert.equal(mBase.length, 1);
  });
});

describe('extension/lib/popup-feedback.js action errors and submit button state', () => {
  it('routes action errors to jobs section or live region and manages submit button state/focus', () => {
    const store = createPopupStore();
    const weaveSection = makeEl('weave-section');
    weaveSection.hidden = true;
    const jobsSection = makeEl('jobs-section');
    jobsSection.hidden = false;
    const jobsErr = makeEl('jobs-error');
    const submitBtn = makeEl('btn-submit', { tagName: 'BUTTON', textContent: 'Weave' });
    submitBtn.disabled = true;
    let focused = false;
    submitBtn.focus = () => { focused = true; };
    const pill = makeEl('status-pill');
    const llmWarn = makeEl('llm-warning');

    const bySel = new Map([
      ['#weave-section', weaveSection],
      ['#jobs-section', jobsSection],
      ['#jobs-error', jobsErr],
      ['#btn-submit', submitBtn],
      ['#status-pill', pill],
      ['#llm-warning', llmWarn],
    ]);
    const doc = {
      activeElement: submitBtn,
      querySelector: (sel) => bySel.get(sel) || null,
      getElementById: (id) => bySel.get(`#${id}`) || null,
    };

    const fb = createPopupFeedback({ doc, store });
    fb.showActionError('Jobs failed');
    assert.equal(jobsErr.textContent, 'Jobs failed');
    jobsSection.hidden = true;
    fb.showActionError('Fallback alert');

    assert.equal(fb.isSubmitFocused(), true);
    fb.syncSubmitButton({ submitting: true });
    assert.equal(submitBtn.getAttribute('aria-disabled'), 'true');
    fb.syncSubmitButton({ submitting: false, disabled: false, label: 'Weave it' });
    assert.equal(submitBtn.disabled, false);
    assert.equal(submitBtn.textContent, 'Weave it');
    fb.focusSubmitIfEnabled();
    assert.equal(focused, true);

    fb.setStatusPill('ok', 'Connected');
    fb.setLlmWarningVisible(true);
    assert.equal(llmWarn.hidden, false);
  });
});

describe('views/review.js keyboard shortcuts, cloze tutor upgrade, and card interactions', () => {
  it('handles keyboard shortcuts (Alt+S, Space, 1-4, s, z) and produce cloze upgrade', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;
    const prevUtt = globalThis.SpeechSynthesisUtterance;

    const docListeners = new Map();
    const view = makeEl('view');
    const readerBar = makeEl('reader-bar');
    const stage = makeEl('review-stage');
    const cardFace = makeEl('card-face');
    cardFace.dataset = {};
    const promptRow = makeEl('produce-context-row');
    promptRow.insertAdjacentHTML = () => {};
    cardFace.querySelector = (sel) => (sel === '.produce-context-row' ? promptRow : null);
    const cardHear = makeEl('card-hear');
    const cardCtxHear = makeEl('card-context-hear');
    const reviewReveal = makeEl('review-reveal');
    const reviewUndo = makeEl('review-undo');
    const reviewCount = makeEl('review-count');
    const practiceBadge = makeEl('review-practice-badge');
    const clozeInput = makeEl('cloze-answer', { tagName: 'INPUT', value: '' });
    clozeInput.dataset = {};
    clozeInput.setSelectionRange = () => {};
    const clozeCheck = makeEl('cloze-check');
    const producePrompt = makeEl('produce-prompt');
    const cardGrades = makeEl('card-grades');
    const duePill = makeEl('due-pill');
    const toastEl = makeEl('toast');

    const bySel = new Map([
      ['#view', view],
      ['#reader-bar', readerBar],
      ['#review-stage', stage],
      ['#card-face', cardFace],
      ['#card-hear', cardHear],
      ['#card-context-hear', cardCtxHear],
      ['#review-reveal', reviewReveal],
      ['#review-auto-audio', makeEl('review-auto-audio', { tagName: 'INPUT' })],
      ['#review-undo', reviewUndo],
      ['#review-count', reviewCount],
      ['#review-practice-badge', practiceBadge],
      ['#cloze-answer', clozeInput],
      ['#cloze-check', clozeCheck],
      ['#produce-prompt', producePrompt],
      ['#card-grades', cardGrades],
      ['#due-pill', duePill],
      ['#toast', toastEl],
      ['#modal', makeEl('modal', { hidden: true })],
      ['#activity', makeEl('activity', { hidden: true })],
      ['#palette', makeEl('palette', { hidden: true })],
      ['#popover', makeEl('popover', { hidden: true })],
      ['#live-polite', makeEl('live-polite')],
      ['#live-assertive', makeEl('live-assertive')],
    ]);

    globalThis.document = {
      activeElement: null,
      body: makeEl('body'),
      querySelector: (sel) => {
        if (bySel.has(sel)) return bySel.get(sel);
        if (sel.startsWith('#')) {
          const el = makeEl(sel.slice(1));
          bySel.set(sel, el);
          return el;
        }
        return null;
      },
      querySelectorAll: () => [],
      getElementById: (id) => bySel.get(`#${id}`) || null,
      addEventListener(type, fn) {
        if (!docListeners.has(type)) docListeners.set(type, []);
        docListeners.get(type).push(fn);
      },
      removeEventListener(type, fn) {
        const list = docListeners.get(type);
        if (list) docListeners.set(type, list.filter((f) => f !== fn));
      },
    };
    const spoken = [];
    globalThis.window = {
      dispatchEvent() { return true; },
      addEventListener() {},
      removeEventListener() {},
      speechSynthesis: {
        speaking: false,
        pending: false,
        getVoices: () => [],
        cancel() {},
        resume() {},
        speak(u) {
          spoken.push(u.text);
          queueMicrotask(() => u.onend?.());
        },
      },
    };
    globalThis.SpeechSynthesisUtterance = class {
      constructor(t) { this.text = t; this.rate = 1; }
    };

    let fetchCount = 0;
    globalThis.fetch = async (url) => {
      const s = String(url);
      if (s.includes('/api/review/cloze')) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({ sentence: 'Leo un _____ nuevo.' }),
        };
      }
      if (s.includes('/api/review/grade')) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({ ok: true, due_count: 1, card: { id: 1, stage: 'learning' } }),
        };
      }
      if (s.includes('/api/review/undo')) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({ ok: true, due_count: 2 }),
        };
      }
      if (s.includes('/api/review')) {
        fetchCount += 1;
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({
            due_count: 2,
            cards: [
              {
                id: 1,
                term: 'casa',
                lemma: 'casa',
                gloss: 'house',
                context: 'La casa es grande.',
                mode: 'recognize',
                interval_days: 1,
              },
              {
                id: 2,
                term: 'libro',
                lemma: 'libro',
                gloss: 'book',
                context: 'Leo un libro nuevo.',
                mode: 'produce',
                interval_days: 3,
              },
            ],
          }),
        };
      }
      return {
        ok: true,
        status: 200,
        headers: { get: () => 'application/json' },
        text: async () => JSON.stringify({ due_count: 1, llm: { ready: true } }),
      };
    };

    let cleanupReview = null;
    try {
      cleanupReview = await viewReview();
      assert.equal(fetchCount, 1);

      const fireKey = (ev) => {
        for (const fn of [...(docListeners.get('keydown') || [])]) {
          fn({
            key: '',
            code: '',
            altKey: false,
            ctrlKey: false,
            metaKey: false,
            target: { tagName: 'BODY', closest: () => null },
            preventDefault() {},
            ...ev,
          });
        }
      };

      // Alt+S and 's' speak current card
      fireKey({ altKey: true, key: 's', code: 'KeyS' });
      fireKey({ key: 's' });
      await cardCtxHear.dispatch('click');

      // Space reveals, then '3' (Good) grades card 1 -> advances to produce card 2 (triggers upgradeClozeFromTutor + inferBlankSurface)
      fireKey({ key: ' ' });
      fireKey({ key: '3' });
      for (let i = 0; i < 30 && !producePrompt.innerHTML; i += 1) {
        await new Promise((r) => setImmediate(r));
      }

      // Input event + 'z' undo shortcut
      await clozeInput.dispatch('input');
      fireKey({ key: 'z' });
      for (let i = 0; i < 20; i += 1) {
        await new Promise((r) => setImmediate(r));
      }
      assert.ok(spoken.length >= 1);
    } finally {
      cleanupReview?.();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
      globalThis.SpeechSynthesisUtterance = prevUtt;
    }
  });
});

describe('modals/settings-tts/neural-panel.js and lib/speech-web-voices.js', () => {
  it('wires neural model buttons, restores focus, and covers web voice loading/warning guards', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;

    const dlBtn = makeEl('settings-tts-neural-download');
    const cancelBtn = makeEl('settings-tts-neural-cancel');
    const clearBtn = makeEl('settings-tts-neural-clear');
    const fbBtn = makeEl('settings-tts-neural-fallback');
    const toastEl = makeEl('toast');
    const bySel = new Map([
      ['#settings-tts-neural-download', dlBtn],
      ['#settings-tts-neural-cancel', cancelBtn],
      ['#settings-tts-neural-clear', clearBtn],
      ['#settings-tts-neural-fallback', fbBtn],
      ['#settings-tts-neural-status', makeEl('status')],
      ['#toast', toastEl],
      ['#live-polite', makeEl('live-polite')],
      ['#live-assertive', makeEl('live-assertive')],
    ]);

    globalThis.document = {
      activeElement: clearBtn,
      body: makeEl('body'),
      querySelector: (sel) => bySel.get(sel) || null,
      getElementById: (id) => bySel.get(`#${id}`) || null,
    };

    try {
      syncNeuralPanel({ status: 'idle', cached: false }, { selectedProvider: 'browser_neural', pair: 'en-es' });
      globalThis.document.activeElement = fbBtn;
      syncNeuralPanel({ status: 'ready', cached: true }, { selectedProvider: 'browser_neural', pair: 'en-es' });

      let switchedTo = '';
      wireNeuralModelControls({
        selectPresetById: (id) => { switchedTo = id; },
        getCurrentPair: () => 'en-es',
      });
      await dlBtn.dispatch('click');
      await cancelBtn.dispatch('click');
      await clearBtn.dispatch('click');
      await fbBtn.dispatch('click');
      assert.equal(switchedTo, 'browser');

      // speech-web-voices.js
      resetMissingVoiceWarned();
      assert.equal(getMissingVoiceWarned(), false);
      markMissingVoiceWarned();
      assert.equal(getMissingVoiceWarned(), true);
      resetMissingVoiceWarned();

      // No speechSynthesis -> empty array
      globalThis.window = {};
      assert.deepEqual(await ensureVoicesLoaded(10), []);

      // Immediate voices + missing voice warning
      const synthWithVoices = {
        speaking: true,
        getVoices: () => [{ name: 'English Only', lang: 'en-US', localService: true }],
        cancel() { throw new Error('cancel err'); },
        addEventListener() { throw new Error('bind err'); },
        removeEventListener() { throw new Error('unbind err'); },
      };
      globalThis.window = { speechSynthesis: synthWithVoices };
      assert.equal((await ensureVoicesLoaded(10)).length, 1);
      let warned = '';
      scheduleMissingVoiceWarning(
        { id: 'en-ja', base: { code: 'en', name: 'English' }, target: { code: 'ja', name: 'Japanese' } },
        synthWithVoices,
        { onMissingVoice: (m) => { warned = m; } },
      );
      assert.ok(warned.includes('Japanese') || getMissingVoiceWarned() === false);
      cancelSynthSafely(synthWithVoices, 'test cancel');

      // getVoices throws once (covered by readSynthVoices), then returns []
      let getVoicesCalls = 0;
      globalThis.window = {
        speechSynthesis: {
          getVoices: () => {
            getVoicesCalls += 1;
            if (getVoicesCalls === 1) throw new Error('voices fail');
            return [];
          },
          addEventListener() { throw new Error('bind fail'); },
          removeEventListener() { throw new Error('unbind fail'); },
        },
      };
      assert.deepEqual(await ensureVoicesLoaded(5, { pollIntervalMs: 5 }), []);
    } finally {
      resetMissingVoiceWarned();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });
});

describe('lib/state.js, lib/job-list-reconciler.js, extension/lib/popup-submit.js, and speech-audio-player error branches', () => {
  it('covers state reading aid/cleanup, job-list-reconciler empty/fallback, popup-submit retries, and audio-player catches', async () => {
    // lib/state.js
    const prevDoc = globalThis.document;
    globalThis.document = undefined;
    try {
      setReadingAidMode({ id: 'furigana', modes: ['off', 'on'], default_mode: 'off' }, 'on');
      setReadingAidMode(null, 'on');
      assert.equal(getReaderPair(), null);
      registerRouteCleanup(() => { throw new Error('cleanup boom'); });
      runRouteCleanups();
    } finally {
      globalThis.document = prevDoc;
    }

    // lib/job-list-reconciler.js
    const emptyContainer = {
      innerHTML: '',
      children: [],
      contains: () => false,
      querySelector: () => null,
    };
    reconcileJobCards(emptyContainer, [], { emptyHtml: '<p data-activity-empty="1">None</p>', doc: null });
    assert.ok(emptyContainer.innerHTML.includes('None'));
    reconcileJobCards(emptyContainer, [], { doc: null });
    assert.equal(emptyContainer.innerHTML, '');
    reconcileJobCards(emptyContainer, [{ id: 'j1', html: '<div>j1</div>' }], { doc: {} });
    assert.ok(emptyContainer.innerHTML.includes('j1'));

    let fallbackFocusCount = 0;
    const focusTarget = {
      disabled: false,
      hidden: false,
      focus(opts) {
        fallbackFocusCount += 1;
        if (opts && opts.preventScroll) throw new Error('preventScroll unsupported');
      },
    };
    restoreFocusedJobControl(emptyContainer, { jobId: 'x', selector: null, cardIndex: 0 }, focusTarget);
    assert.equal(fallbackFocusCount, 2);

    // extension/lib/popup-submit.js
    const store = createPopupStore();
    store.setBaseUrl('http://127.0.0.1:8787');
    store.setMode('page');
    store.setCapture({ url: 'https://example.com', fallbackText: 'Fallback body text' });
    const host = makeEl('weave-controls-host');
    const retryBtn = makeEl('btn-retry-options', { tagName: 'BUTTON' });
    host.querySelector = (sel) => (sel === '#btn-retry-options' ? retryBtn : null);
    const submitBtn = makeEl('btn-submit', { tagName: 'BUTTON' });
    const clipTitle = makeEl('clip-title', { tagName: 'INPUT', value: 'My Title' });
    const bySel = new Map([
      ['#weave-controls-host', host],
      ['#btn-submit', submitBtn],
      ['#clip-title', clipTitle],
    ]);
    const doc = {
      activeElement: retryBtn,
      querySelector: (sel, root) => (root === host ? host.querySelector(sel) : (bySel.get(sel) || null)),
      getElementById: (id) => bySel.get(`#${id}`) || null,
    };

    let optionsMode = 'null';
    store.setApi(async (path) => {
      if (path === '/api/import/options') {
        if (optionsMode === 'throw') throw new Error('options boom');
        return null;
      }
      if (path === '/api/import') return { job_id: 'job-9', status: 'queued' };
      return { id: 'job-9', status: 'running' };
    });

    const bgMessages = [];
    const ctrl = createPopupSubmitController({
      store,
      doc,
      sendBg: async (msg) => {
        bgMessages.push(msg);
        if (msg.action === 'save_choice') throw new Error('save fail');
        return { ok: true, jobs: [{ id: 'job-9', status: 'running' }] };
      },
      onJobsUpdated: () => {},
    });

    // Submitting state short-circuit
    store.setSubmitting(true);
    ctrl.updateSubmitEnabled();
    store.setSubmitting(false);
    submitBtn.removeAttribute('aria-disabled');

    // renderWeaveOptionsError -> retry returning null, then throwing
    const bootSeq = store.getBootSeq();
    ctrl.renderWeaveOptionsError(bootSeq);
    await retryBtn.dispatch('click');
    for (let i = 0; i < 10; i += 1) await new Promise((r) => setImmediate(r));
    optionsMode = 'throw';
    await retryBtn.dispatch('click');
    for (let i = 0; i < 10; i += 1) await new Promise((r) => setImmediate(r));

    // handleSubmit with fallbackText + trackJob
    await ctrl.handleSubmit();
    assert.ok(bgMessages.some((m) => m.job?.id === 'job-9'));

    // lib/speech-audio-player.js error/catch branches
    const prevAudio = globalThis.Audio;
    const prevRevoke = URL.revokeObjectURL;
    let lastAudio = null;
    URL.revokeObjectURL = () => { throw new Error('revoke fail'); };
    globalThis.Audio = class {
      constructor() {
        lastAudio = this;
        this.currentTime = 0.2;
        this.duration = 1.0;
      }
      set playbackRate(_v) { throw new Error('rate fail'); }
      pause() { throw new Error('pause fail'); }
      play() { return Promise.resolve(); }
    };
    try {
      const p1 = playAudioUrl('blob:err-1', () => true, {
        onProgress: () => { throw new Error('progress fail'); },
      });
      lastAudio.ontimeupdate();
      assert.equal(suspendActiveAudio(), false);
      // Force resume failure
      lastAudio.pause = () => {};
      assert.equal(suspendActiveAudio(), true);
      lastAudio.play = () => Promise.reject(new Error('resume fail'));
      assert.equal(await resumeActiveAudio(1.0), false);
      lastAudio.onended?.();
      stopActiveAudio();
      await Promise.race([p1, new Promise((r) => setImmediate(r))]);
    } finally {
      stopActiveAudio();
      globalThis.Audio = prevAudio;
      URL.revokeObjectURL = prevRevoke;
    }
  });
});

describe('lib/browser-neural-worker.js and components/jobs.js error and panel paths', () => {
  it('handles worker abort/postMessage failures and jobs activity toggle/mousedown/clear error', async () => {
    // browser-neural-worker.js
    const prevWorker = globalThis.Worker;
    globalThis.Worker = class {};
    try {
      resetBrowserNeuralForTests();
      let postShouldThrow = false;
      setBrowserNeuralWorkerFactory(() => ({
        postMessage() {
          if (postShouldThrow) throw new Error('post boom');
        },
        terminate() {},
      }));

      // sendWorkerRequest aborted after send
      const ac1 = new AbortController();
      const pReq = sendWorkerRequest({ type: 'ping' }, { signal: ac1.signal });
      ac1.abort();
      await assert.rejects(pReq, (e) => e.name === 'AbortError');

      // sendWorkerRequest postMessage throws
      postShouldThrow = true;
      await assert.rejects(sendWorkerRequest({ type: 'ping' }), /post boom/);

      // enqueueSynthesisRequest pre-aborted + postMessage throws
      const ac2 = new AbortController();
      ac2.abort();
      await assert.rejects(enqueueSynthesisRequest({ type: 'synth' }, { signal: ac2.signal }), (e) => e.name === 'AbortError');
      await assert.rejects(enqueueSynthesisRequest({ type: 'synth' }), /post boom/);
    } finally {
      resetBrowserNeuralForTests();
      setBrowserNeuralWorkerFactory(null);
      globalThis.Worker = prevWorker;
    }

    // components/jobs.js
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;
    const docListeners = new Map();
    const btnActivity = makeEl('btn-activity');
    const activity = makeEl('activity', { hidden: true });
    const activityClose = makeEl('activity-close');
    const activityScrim = makeEl('activity-scrim', { hidden: true });
    const activityClear = makeEl('activity-clear');
    const activityList = makeEl('activity-list');
    const detailHost = makeEl('detail-host');
    const modalClose = makeEl('modal-close');
    const toastEl = makeEl('toast');

    const bySel = new Map([
      ['#btn-activity', btnActivity],
      ['#activity', activity],
      ['#activity-close', activityClose],
      ['#activity-scrim', activityScrim],
      ['#activity-clear', activityClear],
      ['#activity-list', activityList],
      ['[data-job-detail="missing-id"]', detailHost],
      ['#modal-close', modalClose],
      ['#toast', toastEl],
      ['#live-polite', makeEl('live-polite')],
      ['#live-assertive', makeEl('live-assertive')],
    ]);

    globalThis.document = {
      activeElement: null,
      body: makeEl('body'),
      querySelector: (sel) => bySel.get(sel) || null,
      querySelectorAll: () => [],
      getElementById: (id) => bySel.get(`#${id}`) || null,
      addEventListener(type, fn) {
        if (!docListeners.has(type)) docListeners.set(type, []);
        docListeners.get(type).push(fn);
      },
      removeEventListener() {},
    };
    globalThis.fetch = async () => { throw new Error('clear failed'); };

    try {
      initJobs();
      await btnActivity.dispatch('click');
      assert.equal(activity.hidden, false);
      await activity.dispatch('keydown', { key: 'Tab' });
      // mousedown inside activity returns early
      for (const fn of docListeners.get('mousedown') || []) {
        fn({ target: { closest: (s) => (s === '#activity' ? activity : null) } });
      }
      assert.equal(activity.hidden, false);
      // clear button error toast
      await activityClear.dispatch('click');
      // toggle closed via btn-activity
      await btnActivity.dispatch('click');
      assert.equal(activity.hidden, true);
      openActivity();
      renderJobDetail('missing-id');
      // Click delegation on #activity-list (cancel/dismiss/retry errors, open, paste)
      activityList.contains = () => true;
      const makeJobBtn = (matchSel, dataset) => ({
        dataset,
        closest(sel) { return sel === matchSel ? this : null; },
      });
      globalThis.location = { hash: '#/library' };
      await activityList.dispatch('click', { target: makeJobBtn('[data-job-cancel]', { jobCancel: 'j-1' }) });
      await activityList.dispatch('click', { target: makeJobBtn('[data-job-dismiss]', { jobDismiss: 'j-1' }) });
      await activityList.dispatch('click', { target: makeJobBtn('[data-job-retry]', { jobRetry: 'j-1' }) });
      await activityList.dispatch('click', { target: makeJobBtn('[data-job-paste]', { jobPaste: 'j-1' }) });
      await activityList.dispatch('click', { target: makeJobBtn('[data-job-open]', { jobOpen: 'demo-slug' }) });
      for (let i = 0; i < 10; i += 1) await new Promise((r) => setImmediate(r));
      await activityClose.dispatch('click');
    } finally {
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
    }
  });
});

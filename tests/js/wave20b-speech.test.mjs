import { describe, it, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');

class FakeClassList {
  constructor(initial = []) {
    this._set = new Set(initial);
  }
  add(...names) { for (const n of names) this._set.add(n); }
  remove(...names) { for (const n of names) this._set.delete(n); }
  toggle(name, force) {
    if (force === undefined) {
      if (this._set.has(name)) { this._set.delete(name); return false; }
      this._set.add(name);
      return true;
    }
    if (force) this._set.add(name);
    else this._set.delete(name);
    return Boolean(force);
  }
  contains(name) { return this._set.has(name); }
}

class FakeEl {
  constructor(tag = 'span', classes = [], text = '', children = []) {
    this.tagName = tag.toUpperCase();
    this.classList = new FakeClassList(classes);
    this.textContent = text;
    this.children = children;
    this.hidden = false;
    this.disabled = false;
    this.value = '';
    this.label = '';
    this.dataset = {};
    this.attrs = {};
    this._listeners = {};
  }
  get childNodes() {
    if (this.children.length) return this.children;
    return this.textContent ? [{ nodeType: 3, textContent: this.textContent }] : [];
  }
  set innerHTML(v) {
    if (v === '') this.children = [];
  }
  get innerHTML() { return ''; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener(evt, fn) { (this._listeners[evt] ||= []).push(fn); }
  dispatchEvent(evt) {
    const type = typeof evt === 'string' ? evt : evt?.type;
    for (const fn of this._listeners[type] || []) fn(evt);
  }
  querySelectorAll(sel) {
    const out = [];
    const walk = (node) => {
      for (const ch of node.children || []) {
        if (sel === '.w' && ch.classList?.contains('w')) out.push(ch);
        walk(ch);
      }
    };
    walk(this);
    return out;
  }
  appendChild(child) {
    this.children.push(child);
    return child;
  }
  append(...nodes) {
    for (const n of nodes) this.children.push(n);
  }
  cloneNode() {
    const clonedChildren = this.children.map((c) => c.cloneNode(true));
    const clone = new FakeEl(this.tagName, [...this.classList._set], this.textContent, clonedChildren);
    const attachRemove = (parent) => {
      parent.children.forEach((ch) => {
        ch.remove = () => {
          const idx = parent.children.indexOf(ch);
          if (idx >= 0) parent.children.splice(idx, 1);
        };
        attachRemove(ch);
      });
    };
    attachRemove(clone);
    return clone;
  }
  scrollIntoView() {}
  remove() {}
}

const toasts = [];
const localStore = new Map();

globalThis.localStorage = {
  getItem: (k) => (localStore.has(k) ? localStore.get(k) : null),
  setItem: (k, v) => { localStore.set(k, String(v)); },
  removeItem: (k) => { localStore.delete(k); },
  clear: () => { localStore.clear(); },
};

const toastHost = {
  append(el) { toasts.push({ text: el.textContent, kind: el.className }); },
};

globalThis.document = {
  body: { classList: new FakeClassList(), appendChild() {} },
  documentElement: { lang: 'en', dataset: {}, style: { setProperty() {} } },
  getElementById: () => null,
  querySelector: (sel) => (sel === '#toasts' ? toastHost : null),
  querySelectorAll: () => [],
  createElement: (tag) => new FakeEl(tag),
};

globalThis.SpeechSynthesisUtterance = class {
  constructor(text) {
    this.text = text;
    this.lang = '';
    this.voice = null;
    this.rate = 1;
    this.onend = null;
    this.onerror = null;
    this.onboundary = null;
  }
};

const spokenUtterances = [];
let mockVoices = [
  { name: 'German Natural', lang: 'de-DE', voiceURI: 'de-natural', localService: true },
  { name: 'Spanish Natural', lang: 'es-ES', voiceURI: 'es-natural', localService: true },
  { name: 'English Natural', lang: 'en-US', voiceURI: 'en-natural', localService: true },
];

globalThis.window = {
  addEventListener() {},
  removeEventListener() {},
  dispatchEvent() {},
  speechSynthesis: {
    speaking: false,
    pending: false,
    paused: false,
    getVoices: () => mockVoices,
    cancel() {},
    pause() {},
    resume() {},
    speak(u) {
      spokenUtterances.push(u);
      queueMicrotask(() => u.onend?.());
    },
    addEventListener() {},
    removeEventListener() {},
  },
};

let audioPlayBehavior = 'resolve';
const createdAudios = [];
globalThis.Audio = class FakeAudio {
  constructor(src) {
    this.src = src;
    this.onended = null;
    this.onerror = null;
    this.paused = false;
    this.playbackRate = 1;
    createdAudios.push(this);
  }
  play() {
    if (audioPlayBehavior === 'autoplay-blocked') {
      const err = new Error('play() failed because the user didn\'t interact with the document first.');
      err.name = 'NotAllowedError';
      return Promise.reject(err);
    }
    return Promise.resolve();
  }
  pause() { this.paused = true; }
};

let blobSeq = 0;
URL.createObjectURL = () => `blob:wave20b-${++blobSeq}`;
URL.revokeObjectURL = () => {};

const workerMessages = [];
let activeWorkerInstance = null;
globalThis.Worker = class FakeWorker {
  constructor(url, opts) {
    this.url = url;
    this.opts = opts;
    this.onmessage = null;
    this.onerror = null;
    activeWorkerInstance = this;
  }
  postMessage(msg) {
    workerMessages.push(msg);
  }
  terminate() {
    if (activeWorkerInstance === this) activeWorkerInstance = null;
  }
};

const {
  getActiveVoiceProvider,
  getVoiceOverride,
  getVoiceOverrides,
  pickVoiceFor,
  setActiveVoiceProvider,
  setLanguagePair,
  setVoiceOverride,
  setVoiceOverrides,
} = await import('../../packages/ui/static/js/lib/language.js');

const { fillGroupedSelect } = await import('../../packages/ui/static/js/lib/voice-picker.js');

const {
  getBrowserNeuralCacheStatus,
  isKokoroLangSupported,
  preloadBrowserNeuralModel,
  resetBrowserNeuralForTests,
} = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');

const {
  isNeuralRoleSupported,
  getFallbackWarned,
} = await import('../../packages/ui/static/js/lib/speech-engine.js');

const {
  pauseReading,
  readAloud,
  reader,
  registerReaderPresenter,
  stopReading,
  syncTtsConfig,
} = await import('../../packages/ui/static/js/lib/speech-reader.js');

const EN_ES = {
  id: 'en-es',
  label: 'English → Spanish',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, tts_locales: ['en-US'] },
  target: { code: 'es', name: 'Spanish', script: 'latin', word_spaced: true, tts_locales: ['es-ES'] },
};

const EN_DE = {
  id: 'en-de',
  label: 'English → German',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, tts_locales: ['en-US'] },
  target: { code: 'de', name: 'German', script: 'latin', word_spaced: true, tts_locales: ['de-DE'] },
};

const waitFor = async (predicate, timeoutMs = 1500) => {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const val = predicate();
    if (val) return val;
    await new Promise((r) => setTimeout(r, 10));
  }
  return predicate();
};

beforeEach(() => {
  localStore.clear();
  toasts.length = 0;
  spokenUtterances.length = 0;
  createdAudios.length = 0;
  workerMessages.length = 0;
  audioPlayBehavior = 'resolve';
  resetBrowserNeuralForTests();
  stopReading({ announceStatus: false });
  registerReaderPresenter(null);
  setLanguagePair(EN_ES);
  setActiveVoiceProvider('browser');
  setVoiceOverrides({});
  syncTtsConfig({ provider: 'browser', ready: false });
});

describe('Wave 20B: Presenter inversion & DOM isolation (5d089d02)', () => {
  it('speech-reader.js contains zero direct #prose .sent, #reader-bar, or #read-player queries', () => {
    const src = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/lib/speech-reader.js'),
      'utf8',
    );
    assert.equal(src.includes('#prose .sent'), false);
    assert.equal(src.includes('#reader-bar'), false);
    assert.equal(src.includes('#read-player'), false);
  });

  it('registerReaderPresenter delegates sentence discovery and highlighting to injected presenter', async () => {
    const esSpan = new FakeEl('span', ['es'], 'hola mundo');
    const sent = new FakeEl('span', ['sent'], '', [esSpan]);
    const events = [];
    registerReaderPresenter({
      getSentences: () => [sent],
      scrollSentenceIntoView: (s) => events.push(['scroll', s]),
      highlightSentence: (_prev, next, opts) => events.push(['sentence', next, opts.paused]),
      highlightRun: (run) => events.push(['run', run.text]),
      clearRunAndWordHighlights: () => events.push(['clear']),
    });

    await readAloud(sent);
    assert.ok(events.some(([k, v]) => k === 'sentence' && v === sent));
    assert.ok(events.some(([k, v]) => k === 'run' && v === 'hola mundo'));
    assert.ok(events.some(([k]) => k === 'scroll'));
    assert.ok(events.some(([k]) => k === 'clear'));
  });
});

describe('Wave 20B: Provider-scoped voice overrides & fillGroupedSelect (59cafc06)', () => {
  it('namespaces overrides per provider and keeps browser pickVoiceFor isolated', () => {
    setVoiceOverride('target', 'es-natural', 'en-es', 'browser');
    setVoiceOverride('target', 'ef_dora', 'en-es', 'browser_neural');
    setVoiceOverride('target', 'nova', 'en-es', 'openai');

    assert.equal(getVoiceOverride('target', 'en-es', 'browser'), 'es-natural');
    assert.equal(getVoiceOverride('target', 'en-es', 'browser_neural'), 'ef_dora');
    assert.equal(getVoiceOverride('target', 'en-es', 'openai'), 'nova');

    setActiveVoiceProvider('browser_neural');
    assert.equal(getActiveVoiceProvider(), 'browser_neural');
    assert.equal(getVoiceOverride('target', 'en-es'), 'ef_dora');

    const picked = pickVoiceFor(mockVoices, 'target', EN_ES);
    assert.equal(picked?.voiceURI, 'es-natural');
  });

  it('migrates legacy flat pair override map into active provider bucket', () => {
    setActiveVoiceProvider('openai');
    setVoiceOverrides({ 'en-es': { target: 'nova', base: 'alloy' } });
    const all = getVoiceOverrides();
    assert.deepEqual(all, { openai: { es: 'nova', en: 'alloy' } });
    assert.equal(getVoiceOverride('target', 'en-es', 'openai'), 'nova');
    assert.equal(getVoiceOverride('target', 'en-es', 'browser_neural'), '');
  });

  it('fillGroupedSelect falls back to Auto when unknown selection is disallowed', () => {
    const sel = new FakeEl('select');
    fillGroupedSelect(
      sel,
      {
        groups: [{ label: 'Spanish', options: [{ value: 'ef_dora', label: 'Dora' }] }],
        allowUnknown: false,
      },
      'nova',
    );
    assert.equal(sel.value, '');

    const selAllowed = new FakeEl('select');
    fillGroupedSelect(
      selAllowed,
      {
        groups: [{ label: 'Spanish', options: [{ value: 'ef_dora', label: 'Dora' }] }],
        allowUnknown: true,
        formatUnknownLabel: (v) => `Custom (${v})`,
      },
      'nova',
    );
    assert.equal(selAllowed.value, 'nova');
  });
});

describe('Wave 20B: Kokoro cold-start loading, cache checks & autoplay pause (03cdbdd3)', () => {
  it('enters loading state for uncached browser_neural and cancels cleanly during loading', async () => {
    const sent = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'hola')]);
    registerReaderPresenter({ getSentences: () => [sent] });
    syncTtsConfig({ provider: 'browser_neural', ready: true });

    const p = readAloud(sent);
    await waitFor(() => reader.state === 'loading');
    assert.equal(reader.state, 'loading');
    assert.equal(reader.loading, true);

    pauseReading({ announceStatus: false });
    assert.equal(reader.state, 'paused');
    await p;
  });

  it('pauses cleanly on autoplay-blocked without neural fallback warning or Web Speech fallback', async () => {
    const sent = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'hola')]);
    registerReaderPresenter({ getSentences: () => [sent] });
    syncTtsConfig({ provider: 'browser_neural', ready: true });
    audioPlayBehavior = 'autoplay-blocked';

    const p = readAloud(sent);
    const synthMsg = await waitFor(() => workerMessages.find((m) => m.type === 'synthesize'));
    assert.equal(reader.state, 'loading');
    assert.ok(synthMsg, 'expected synthesize message to Kokoro worker');
    activeWorkerInstance.onmessage({
      data: { type: 'audio', id: synthMsg.id, wavBuffer: new ArrayBuffer(44) },
    });

    await p;
    assert.equal(reader.state, 'paused');
    assert.equal(spokenUtterances.length, 0, 'must not fall back to Web Speech on autoplay-blocked');
    assert.equal(getFallbackWarned(), false, 'must not mark neural fallback warned on autoplay-blocked');
    assert.ok(toasts.some((t) => t.kind.includes('err')));
  });

  it('getBrowserNeuralCacheStatus rejects partial tokenizer-only cache and accepts complete ONNX weights', async () => {
    const origCaches = globalThis.caches;
    try {
      globalThis.caches = {
        keys: async () => ['transformers-cache'],
        open: async () => ({
          keys: async () => [
            { url: 'https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/resolve/main/tokenizer.json' },
            { url: 'https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/resolve/main/config.json' },
          ],
          match: async () => ({
            headers: { get: () => '2048' },
          }),
        }),
      };
      const partial = await getBrowserNeuralCacheStatus();
      assert.equal(partial.cached, false);

      globalThis.caches = {
        keys: async () => ['transformers-cache'],
        open: async () => ({
          keys: async () => [
            { url: 'https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/resolve/main/onnx/model_q8f16.onnx' },
          ],
          match: async () => ({
            headers: { get: (k) => (k.toLowerCase() === 'content-length' ? String(90 * 1024 * 1024) : null) },
          }),
        }),
      };
      const complete = await getBrowserNeuralCacheStatus();
      assert.equal(complete.cached, true);
    } finally {
      globalThis.caches = origCaches;
    }
  });
});

describe('Wave 20B: Unsupported-language gating & worker chunking (ecad02fc, eb883883)', () => {
  it('gates unsupported Kokoro languages cleanly and routes German target directly to Web Speech', async () => {
    assert.equal(isKokoroLangSupported('es'), true);
    assert.equal(isKokoroLangSupported('en'), true);
    assert.equal(isKokoroLangSupported('de'), false);
    assert.equal(isKokoroLangSupported('ko'), false);

    setLanguagePair(EN_DE);
    syncTtsConfig({ provider: 'browser_neural', ready: true });
    assert.equal(isNeuralRoleSupported('target', EN_DE), false);
    assert.equal(isNeuralRoleSupported('base', EN_DE), true);

    const deSent = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'Guten Morgen')]);
    registerReaderPresenter({ getSentences: () => [deSent] });

    await readAloud(deSent);
    assert.equal(workerMessages.filter((m) => m.type === 'synthesize').length, 0);
    assert.equal(spokenUtterances.length, 1);
    assert.equal(spokenUtterances[0].text, 'Guten Morgen');
    assert.equal(getFallbackWarned(), false);
  });

  it('preloadBrowserNeuralModel forwards preloadEspeak flag to worker load message', async () => {
    const p = preloadBrowserNeuralModel({ preloadEspeak: true });
    const loadMsg = await waitFor(() => workerMessages.find((m) => m.type === 'load'));
    assert.ok(loadMsg);
    assert.equal(loadMsg.preloadEspeak, true);
    activeWorkerInstance.onmessage({ data: { type: 'loaded', id: loadMsg.id } });
    await p;
  });
});

describe('Wave 20B: Parallel eSpeak initialization & checksum integrity (2464231f)', () => {
  it('espeak.mjs fetches manifest, wasm, and lang data concurrently in Promise.all', async () => {
    const espeakSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/vendor/espeak-phonemizer/espeak.mjs'),
      'utf8',
    );
    const versionTxt = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/vendor/espeak-phonemizer/VERSION.txt'),
      'utf8',
    );
    const normalizedSrc = espeakSrc.replace(/\r\n/g, '\n');
    const digest = crypto.createHash('sha256').update(normalizedSrc, 'utf8').digest('hex');
    assert.ok(versionTxt.includes(digest), 'VERSION.txt must include current SHA-256 of espeak.mjs');
    assert.ok(espeakSrc.includes('Promise.all'), 'espeak.mjs initialize must fetch assets concurrently');
  });

  it('kokoro pipeline modules chunk long text, stitch PCM with 90ms silence, and overlap eSpeak init', () => {
    const audioSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/lib/kokoro-audio.js'),
      'utf8',
    );
    const chunkingSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/lib/kokoro-chunking.js'),
      'utf8',
    );
    const controllerSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/lib/kokoro-worker-controller.js'),
      'utf8',
    );
    assert.ok(audioSrc.includes('CHUNK_SILENCE_MS = 90'));
    assert.ok(audioSrc.includes('stitchAudioChunks'));
    assert.ok(chunkingSrc.includes('buildTokenSafePhonemeChunks'));
    assert.ok(controllerSrc.includes('stitchAudioChunks'));
    assert.ok(controllerSrc.includes('buildTokenSafePhonemeChunks'));
    assert.ok(controllerSrc.includes('activeEspeakVoice'));
    assert.ok(controllerSrc.includes('preloadEspeak'));
  });
});

describe('Wave 25.2c: speech-reader decomposition & single-source presenter', () => {
  it('keeps speech-reader.js under 350 lines with zero direct prose CSS selectors', () => {
    const src = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/lib/speech-reader.js'),
      'utf8',
    );
    const lineCount = src.split(/\r?\n/).length;
    assert.ok(lineCount < 350, `Expected speech-reader.js < 350 lines, got ${lineCount}`);
    for (const selector of ["'.w'", "'.gloss'", "'.sent-play'", "'.reading-aid'", "'.ipa-cue'", "'.es'", "'w'"]) {
      assert.equal(src.includes(selector), false, `speech-reader.js must not hardcode ${selector}`);
    }
  });

  it('unifies DOM presenter, ARIA labels, and effectiveProviderForRole without duplicates', async () => {
    const speechSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/lib/speech.js'),
      'utf8',
    );
    assert.equal(speechSrc.includes('createFallbackDomPresenter'), false);
    assert.equal(speechSrc.includes('registerSpeechInitHook'), false);

    const presenterMod = await import('../../packages/ui/static/js/lib/speech-presenter.js');
    const speechMod = await import('../../packages/ui/static/js/lib/speech.js');
    const engineMod = await import('../../packages/ui/static/js/lib/speech-engine.js');
    const bilingualMod = await import('../../packages/ui/static/js/lib/speech-bilingual.js');

    assert.equal(speechMod.PLAYER_TOGGLE_ARIA_LABELS, presenterMod.PLAYER_TOGGLE_ARIA_LABELS);
    assert.equal(speechMod.PLAYER_TOGGLE_ARIA_LABELS.cancelLoading, 'Cancel loading read aloud');
    assert.equal(speechMod.formatPlaybackSpeedAriaLabel, presenterMod.formatPlaybackSpeedAriaLabel);

    setLanguagePair(EN_DE);
    syncTtsConfig({ provider: 'browser_neural', ready: true });
    assert.equal(engineMod.effectiveProviderForRole('target', EN_DE), 'browser');
    assert.equal(engineMod.effectiveProviderForRole('base', EN_DE), 'browser_neural');

    const inferred = bilingualMod.inferBilingualRuns('I saw hola today', { term: 'hola', pair: EN_ES });
    assert.deepEqual(inferred, [
      { role: 'base', text: 'I saw' },
      { role: 'target', text: 'hola' },
      { role: 'base', text: 'today' },
    ]);

    const enJa = {
      id: 'en-ja',
      base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, tts_locales: ['en-US'] },
      target: { code: 'ja', name: 'Japanese', script: 'kana', word_spaced: false, tts_locales: ['ja-JP'] },
    };
    const jaInferred = bilingualMod.inferBilingualRuns('I visited 東京 yesterday', { term: '東京', pair: enJa });
    assert.deepEqual(jaInferred, [
      { role: 'base', text: 'I visited' },
      { role: 'target', text: '東京' },
      { role: 'base', text: 'yesterday' },
    ]);
  });
});

describe('Wave 25.3: shared reader state helpers & per-role effectiveProviderForRole', () => {
  it('exposes reader.open, reader.engaged, isReaderOpen, and isReaderEngaged across all states and plain stubs', async () => {
    const speechMod = await import('../../packages/ui/static/js/lib/speech.js');
    const readerMod = await import('../../packages/ui/static/js/lib/speech-reader.js');
    assert.equal(speechMod.isReaderOpen, readerMod.isReaderOpen);
    assert.equal(speechMod.isReaderEngaged, readerMod.isReaderEngaged);

    stopReading({ announceStatus: false });
    assert.equal(reader.state, 'idle');
    assert.equal(reader.open, false);
    assert.equal(reader.engaged, false);
    assert.equal(speechMod.isReaderOpen(), false);
    assert.equal(speechMod.isReaderEngaged(), false);

    reader.state = 'loading';
    assert.equal(reader.active, false);
    assert.equal(reader.loading, true);
    assert.equal(reader.open, true);
    assert.equal(reader.engaged, true);
    assert.equal(speechMod.isReaderOpen(), true);
    assert.equal(speechMod.isReaderEngaged(), true);

    reader.state = 'playing';
    assert.equal(reader.active, true);
    assert.equal(reader.open, true);
    assert.equal(reader.engaged, true);

    reader.state = 'paused';
    assert.equal(reader.paused, true);
    assert.equal(reader.open, true);
    assert.equal(reader.engaged, false);
    assert.equal(speechMod.isReaderOpen(), true);
    assert.equal(speechMod.isReaderEngaged(), false);

    // Plain object test stubs lacking state/open/engaged getters
    assert.equal(speechMod.isReaderOpen(null), false);
    assert.equal(speechMod.isReaderEngaged(null), false);
    assert.equal(speechMod.isReaderOpen({ active: true, paused: false }), true);
    assert.equal(speechMod.isReaderEngaged({ active: true, paused: false }), true);
    assert.equal(speechMod.isReaderOpen({ active: false, paused: true }), true);
    assert.equal(speechMod.isReaderEngaged({ active: false, paused: true }), false);
    assert.equal(speechMod.isReaderOpen({ active: false, loading: true, paused: false }), true);
    assert.equal(speechMod.isReaderEngaged({ active: false, loading: true, paused: false }), true);
    assert.equal(speechMod.isReaderOpen({ state: 'loading' }), true);
    assert.equal(speechMod.isReaderEngaged({ state: 'loading' }), true);
    assert.equal(speechMod.isReaderOpen({ state: 'idle' }), false);
    assert.equal(speechMod.isReaderEngaged({ state: 'paused' }), false);

    stopReading({ announceStatus: false });
  });

  it('restarts playback from setReadTargetOnly while loading and checks Escape/word-lookup guards', async () => {
    const readerMod = await import('../../packages/ui/static/js/lib/speech-reader.js');
    resetBrowserNeuralForTests();
    setLanguagePair(EN_ES);
    syncTtsConfig({ provider: 'browser_neural', ready: true });

    const s1 = new FakeEl('span', ['sent'], '', [
      new FakeEl('span', ['en'], 'Hello '),
      new FakeEl('span', ['es'], 'mundo.'),
    ]);
    registerReaderPresenter({
      getSentences: () => [s1],
      getSentenceRuns: (sent, { targetOnly }) => (targetOnly
        ? [{ role: 'target', text: 'mundo.', nodes: [sent.children[1]] }]
        : [
            { role: 'base', text: 'Hello', nodes: [sent.children[0]] },
            { role: 'target', text: 'mundo.', nodes: [sent.children[1]] },
          ]),
    });

    readerMod.setReadTargetOnly(false);
    const prevToken = reader.token;
    const playPromise = readAloud(s1);
    await waitFor(() => reader.state === 'loading');
    const loadingToken = reader.token;
    assert.ok(loadingToken > prevToken);

    // Toggling targetOnly while loading must restart readAloud (bumping reader.token)
    readerMod.setReadTargetOnly(true);
    assert.ok(reader.token > loadingToken);
    assert.equal(reader.targetOnly, true);

    stopReading({ announceStatus: false });
    await playPromise;
    readerMod.setReadTargetOnly(false);
    registerReaderPresenter(null);

    // Verify main.js Escape guard and reader.js word lookup guard use open/engaged
    const mainSrc = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/main.js'), 'utf8');
    const readerViewSrc = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/views/reader.js'), 'utf8');
    assert.ok(mainSrc.includes('if (reader.open) { stopReading(); return; }'));
    assert.ok(readerViewSrc.includes('if (speechReader.engaged) pauseReading();'));
  });

  it('supports provider strings and { provider, ready } config objects in effectiveProviderForRole', async () => {
    const voicePickerMod = await import('../../packages/ui/static/js/lib/voice-picker.js');
    const engineMod = await import('../../packages/ui/static/js/lib/speech-engine.js');
    assert.equal(voicePickerMod.effectiveProviderForRole, engineMod.effectiveProviderForRole);

    assert.equal(voicePickerMod.effectiveProviderForRole('target', EN_DE, 'browser_neural'), 'browser');
    assert.equal(voicePickerMod.effectiveProviderForRole('base', EN_DE, 'browser_neural'), 'browser_neural');
    assert.equal(voicePickerMod.effectiveProviderForRole('target', EN_ES, 'browser_neural'), 'browser_neural');
    assert.equal(voicePickerMod.effectiveProviderForRole('target', EN_DE, 'browser'), 'browser');
    assert.equal(voicePickerMod.effectiveProviderForRole('target', EN_DE, 'kokoro'), 'browser');
    assert.equal(voicePickerMod.effectiveProviderForRole('base', EN_DE, 'kokoro'), 'kokoro');
    assert.equal(voicePickerMod.effectiveProviderForRole('target', EN_ES, { provider: 'kokoro', ready: false }), 'browser');
    assert.equal(voicePickerMod.effectiveProviderForRole('target', EN_ES, { provider: 'kokoro', ready: true }), 'kokoro');
    assert.equal(voicePickerMod.effectiveProviderForRole('target', EN_DE, { provider: 'browser_neural', ready: true }), 'browser');
  });
});

describe('Bilingual script segmentation with combining marks (6c051fb1)', () => {
  it('keeps vocalized Arabic harakat, stressed Russian, and NFD Latin diacritics attached to base letters', async () => {
    const bilingualMod = await import('../../packages/ui/static/js/lib/speech-bilingual.js');

    const enAr = {
      id: 'en-ar',
      base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, tts_locales: ['en-US'] },
      target: { code: 'ar', name: 'Arabic', script: 'arabic', word_spaced: true, tts_locales: ['ar-SA'] },
    };
    const arRuns = bilingualMod.inferBilingualRuns('She greeted مَرْحَبًا بِكُمْ today', { pair: enAr });
    assert.deepEqual(arRuns, [
      { role: 'base', text: 'She greeted' },
      { role: 'target', text: 'مَرْحَبًا بِكُمْ' },
      { role: 'base', text: 'today' },
    ]);

    const enRu = {
      id: 'en-ru',
      base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, tts_locales: ['en-US'] },
      target: { code: 'ru', name: 'Russian', script: 'cyrillic', word_spaced: true, tts_locales: ['ru-RU'] },
    };
    const ruRuns = bilingualMod.inferBilingualRuns('I said приве\u0301т today', { pair: enRu });
    assert.deepEqual(ruRuns, [
      { role: 'base', text: 'I said' },
      { role: 'target', text: 'приве\u0301т' },
      { role: 'base', text: 'today' },
    ]);

    // NFD-decomposed Latin next to Cyrillic/Arabic keeps Latin marks on the base branch
    const nfdRuRuns = bilingualMod.inferBilingualRuns('cafe\u0301 приве\u0301т', { pair: enRu });
    assert.deepEqual(nfdRuRuns, [
      { role: 'base', text: 'cafe\u0301' },
      { role: 'target', text: 'приве\u0301т' },
    ]);

    const nfdArRuns = bilingualMod.inferBilingualRuns('re\u0301sume\u0301 مَرْحَبًا', { pair: enAr });
    assert.deepEqual(nfdArRuns, [
      { role: 'base', text: 're\u0301sume\u0301' },
      { role: 'target', text: 'مَرْحَبًا' },
    ]);

    // Orphan combining marks at string start never emit standalone runs
    const orphanAr = bilingualMod.inferBilingualRuns('\u064eمَرْحَبًا', { pair: enAr });
    assert.deepEqual(orphanAr, [{ role: 'target', text: 'مَرْحَبًا' }]);

    const orphanLatin = bilingualMod.inferBilingualRuns('\u0301hello', { pair: enRu });
    assert.deepEqual(orphanLatin, [{ role: 'base', text: 'hello' }]);
  });
});

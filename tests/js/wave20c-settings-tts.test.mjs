import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import { clearRecentErrors, getRecentErrors } from '../../packages/ui/static/js/lib/diag.js';
import { DEFAULT_PAIR } from '../../packages/ui/static/js/lib/default-pair.js';
import { hydrateLanguage, pickVoiceFor, setVoiceOverrides } from '../../packages/ui/static/js/lib/language.js';
import {
  resetBrowserNeuralForTests,
  setBrowserNeuralWorkerFactory,
} from '../../packages/ui/static/js/lib/browser-neural-tts.js';
import {
  TTS_PRESETS,
  isRemoteProvider,
  populateVoiceSelects,
  stopPreviewAudio,
  ttsSectionHtml,
  wireTtsSection,
} from '../../packages/ui/static/js/modals/settings-tts.js';
import {
  browserNeuralPanelHtml,
  deriveNeuralPanelState,
  getKokoroPairSupport,
  syncNeuralPanel,
} from '../../packages/ui/static/js/modals/settings-tts/neural-panel.js';
import { playPreviewBlob } from '../../packages/ui/static/js/modals/settings-tts/preview.js';
import { bindLiveVoicesChanged } from '../../packages/ui/static/js/modals/settings-tts/voice-controls.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

const EN_JA_PAIR = {
  ...DEFAULT_PAIR,
  id: 'en-ja',
  base: { ...DEFAULT_PAIR.base, code: 'en', name: 'English', tts_locales: ['en-US'] },
  target: { ...DEFAULT_PAIR.target, code: 'ja', name: 'Japanese', tts_locales: ['ja-JP'] },
};

const DE_JA_PAIR = {
  ...DEFAULT_PAIR,
  id: 'de-ja',
  base: { ...DEFAULT_PAIR.base, code: 'de', name: 'German', tts_locales: ['de-DE'] },
  target: { ...DEFAULT_PAIR.target, code: 'ja', name: 'Japanese', tts_locales: ['ja-JP'] },
};

const EN_DE_PAIR = {
  ...DEFAULT_PAIR,
  id: 'en-de',
  base: { ...DEFAULT_PAIR.base, code: 'en', name: 'English', tts_locales: ['en-US'] },
  target: { ...DEFAULT_PAIR.target, code: 'de', name: 'German', tts_locales: ['de-DE'] },
};

function createNode(tag = 'div', { id = '', value = '', hidden = false, textContent = '', dataset = {} } = {}) {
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
    placeholder: '',
    className: '',
    title: '',
    isConnected: true,
    dataset: { ...dataset },
    style: { width: '' },
    children: [],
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
    appendChild(child) {
      this.children.push(child);
      return child;
    },
    focus() {},
    contains(other) { return other === this; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
}

function createFakeDom(elements = {}, lists = {}) {
  const bySelector = new Map(Object.entries(elements));
  const listBySelector = new Map(Object.entries(lists));
  return {
    activeElement: null,
    createElement(tag) {
      return createNode(tag);
    },
    querySelector(sel) {
      return bySelector.get(sel) || null;
    },
    querySelectorAll(sel) {
      return listBySelector.get(sel) || [];
    },
  };
}

function createFakeTtsDom({ provider = 'openai', baseUrl = '', model = '', apiKey = '' } = {}) {
  const targetSel = createNode('select', { id: 'set-tts-target-voice' });
  const baseSel = createNode('select', { id: 'set-tts-base-voice' });
  const baseUrlInput = createNode('input', { id: 'set-tts-base-url', value: baseUrl });
  const modelInput = createNode('input', { id: 'set-tts-model', value: model });
  const keyInput = createNode('input', { id: 'set-tts-key', value: apiKey });
  const stateEl = createNode('div', { id: 'settings-tts-state' });
  const testResult = createNode('div', { id: 'settings-tts-test-result', hidden: true });
  const voiceNote = createNode('div', { id: 'settings-tts-voice-note', hidden: true });
  const checkConnBtn = createNode('button', { id: 'settings-tts-check-connection', textContent: 'Check connection' });
  const refreshVoicesBtn = createNode('button', { id: 'settings-tts-refresh-voices', textContent: 'Refresh voices' });
  const browserOptsEl = createNode('div', { id: 'settings-tts-browser-options' });
  const preferOnlineToggle = createNode('input', { id: 'set-tts-prefer-online' });
  preferOnlineToggle.checked = false;
  const testBtn = createNode('button', { id: 'settings-tts-test', textContent: 'Test voice' });
  const previewTargetBtn = createNode('button', { id: 'settings-tts-preview-target', textContent: 'Preview' });
  const previewBaseBtn = createNode('button', { id: 'settings-tts-preview-base', textContent: 'Preview' });
  const neuralStatus = createNode('span', { id: 'settings-tts-neural-status' });
  const progBar = createNode('div');
  const progWrap = createNode('div', { id: 'settings-tts-neural-progress-wrap', hidden: true });
  progWrap.querySelector = (sel) => (sel === '[role="progressbar"]' ? progBar : null);
  const progFill = createNode('div', { id: 'settings-tts-neural-progress-fill' });
  const dlBtn = createNode('button', { id: 'settings-tts-neural-download', textContent: 'Download model' });
  const cancelBtn = createNode('button', { id: 'settings-tts-neural-cancel', hidden: true });
  const clearBtn = createNode('button', { id: 'settings-tts-neural-clear', hidden: true });
  const fbBtn = createNode('button', { id: 'settings-tts-neural-fallback', hidden: true });
  const endpointFields = createNode('div', { id: 'settings-tts-endpoint-fields', hidden: !isRemoteProvider(provider) });
  const neuralPanel = createNode('div', { id: 'settings-tts-browser-neural-panel', hidden: provider !== 'browser_neural' });

  const presetButtons = TTS_PRESETS.map((p) => createNode('button', {
    dataset: { ttsPreset: p.id },
    textContent: p.label,
  }));
  const presetMap = Object.fromEntries(
    presetButtons.map((b) => [`#settings-tts-presets [data-tts-preset="${b.dataset.ttsPreset}"]`, b]),
  );

  const elements = {
    '#set-tts-target-voice': targetSel,
    '#set-tts-base-voice': baseSel,
    '#set-tts-base-url': baseUrlInput,
    '#set-tts-model': modelInput,
    '#set-tts-key': keyInput,
    '#settings-tts-state': stateEl,
    '#settings-tts-test-result': testResult,
    '#settings-tts-voice-note': voiceNote,
    '#settings-tts-check-connection': checkConnBtn,
    '#settings-tts-refresh-voices': refreshVoicesBtn,
    '#settings-tts-browser-options': browserOptsEl,
    '#set-tts-prefer-online': preferOnlineToggle,
    '#settings-tts-test': testBtn,
    '#settings-tts-preview-target': previewTargetBtn,
    '#settings-tts-preview-base': previewBaseBtn,
    '#settings-tts-neural-status': neuralStatus,
    '#settings-tts-neural-progress-wrap': progWrap,
    '#settings-tts-neural-progress-fill': progFill,
    '#settings-tts-neural-download': dlBtn,
    '#settings-tts-neural-cancel': cancelBtn,
    '#settings-tts-neural-clear': clearBtn,
    '#settings-tts-neural-fallback': fbBtn,
    '#settings-tts-endpoint-fields': endpointFields,
    '#settings-tts-browser-neural-panel': neuralPanel,
    '#live-polite': createNode('div', { id: 'live-polite' }),
    '#live-assertive': createNode('div', { id: 'live-assertive' }),
    ...presetMap,
  };
  const doc = createFakeDom(elements, {
    '#settings-tts-presets [data-tts-preset]': presetButtons,
  });
  return {
    doc,
    elements,
    presetButtons,
    targetSel,
    baseSel,
    baseUrlInput,
    modelInput,
    keyInput,
    testResult,
    voiceNote,
    checkConnBtn,
    refreshVoicesBtn,
    browserOptsEl,
    preferOnlineToggle,
    previewTargetBtn,
    previewBaseBtn,
    neuralStatus,
    dlBtn,
    fbBtn,
  };
}

describe('Wave 20C: settings-tts ES submodules, deriveNeuralPanelState, playPreviewBlob, readValues, and probe API key', () => {
  it('keeps settings-tts.js under 200 LOC and removes all #set-tts-* queries from settings-modal.js', () => {
    const facadeSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/modals/settings-tts.js'),
      'utf8',
    );
    const lineCount = facadeSrc.split('\n').length;
    assert.ok(lineCount < 200, `Expected settings-tts.js < 200 LOC, got ${lineCount}`);
    assert.equal(typeof TTS_PRESETS, 'object');
    assert.equal(typeof stopPreviewAudio, 'function');
    assert.equal(typeof ttsSectionHtml, 'function');
    assert.equal(typeof populateVoiceSelects, 'function');
    assert.equal(typeof wireTtsSection, 'function');
    assert.equal(typeof isRemoteProvider, 'function');

    const modalSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/modals/settings-modal.js'),
      'utf8',
    );
    assert.equal(modalSrc.includes('#set-tts-'), false, 'settings-modal.js must not query #set-tts-* directly');

    const voicesSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/modals/settings-tts/voices.js'),
      'utf8',
    );
    const voiceControlsSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/modals/settings-tts/voice-controls.js'),
      'utf8',
    );
    assert.equal(voicesSrc.includes('resolveSavedVoice'), false, 'voices.js must delegate saved-voice lookup to speech-voices.js');
    assert.equal(voicesSrc.includes('resolveVoiceOverride'), true);
    assert.equal(voicesSrc.includes('populateRoleVoiceSelect'), true);
    assert.equal(voicesSrc.includes('formatUnsupportedLangFallbackNotice'), true);
    assert.equal(voicesSrc.includes('createVoiceProber'), false, 'probing must live in voice-controls.js');
    assert.equal(voiceControlsSrc.includes('export function createVoiceProber'), true);
    assert.equal(voiceControlsSrc.includes('export function wireConnectionCheck'), true);
    assert.equal(voiceControlsSrc.includes('export function bindLiveVoicesChanged'), true);
    assert.equal(voiceControlsSrc.includes('export function wireVoiceUtilityControls'), true);
  });

  it('derives all 5 neural panel states and keeps browserNeuralPanelHtml and syncNeuralPanel identical on cached st.device', () => {
    const unsupported = deriveNeuralPanelState({ status: 'idle' }, { supported: false });
    assert.equal(unsupported.unsupported, true);
    assert.equal(unsupported.hideDownload, true);
    assert.equal(unsupported.hideFallback, false);
    assert.match(unsupported.statusText, /Web Workers or WebAssembly/);

    const downloading = deriveNeuralPanelState(
      { status: 'downloading', progress: 42.6, file: 'model.onnx' },
      { supported: true },
    );
    assert.equal(downloading.pct, 43);
    assert.equal(downloading.showProgress, true);
    assert.equal(downloading.hideDownload, true);
    assert.equal(downloading.hideCancel, false);
    assert.equal(downloading.statusText, 'Downloading Kokoro ONNX model (43%) · model.onnx…');

    const cachedWithDevice = deriveNeuralPanelState(
      { status: 'ready', cached: true, device: 'webgpu' },
      { supported: true },
    );
    assert.equal(cachedWithDevice.pct, 100);
    assert.equal(cachedWithDevice.hideClear, false);
    assert.equal(
      cachedWithDevice.statusText,
      'Kokoro ONNX model is cached in this browser for offline neural speech (WEBGPU).',
    );

    const errored = deriveNeuralPanelState(
      { status: 'error', error: 'network timeout' },
      { supported: true },
    );
    assert.equal(errored.hideFallback, false);
    assert.equal(errored.statusText, 'Download failed: network timeout');

    const idle = deriveNeuralPanelState({ status: 'idle', progress: 0 }, { supported: true });
    assert.equal(idle.hideDownload, false);
    assert.equal(idle.hideFallback, true);
    assert.match(idle.statusText, /Zero-setup neural voices/);

    const pairUnsupported = deriveNeuralPanelState(
      { status: 'idle', progress: 0 },
      { supported: true, pairSupported: false },
    );
    assert.equal(pairUnsupported.hideDownload, true);
    assert.equal(pairUnsupported.hideFallback, false);

    // Parity check between browserNeuralPanelHtml and syncNeuralPanel with cached st.device
    hydrateLanguage({ active: 'en-es', pairs: [DEFAULT_PAIR] });
    resetBrowserNeuralForTests();
    const prevDoc = globalThis.document;
    const { doc, neuralStatus } = createFakeTtsDom({ provider: 'browser_neural' });
    globalThis.document = doc;
    setBrowserNeuralWorkerFactory(() => ({
      listeners: {},
      addEventListener(type, fn) { this.listeners[type] = fn; },
      postMessage() {},
      terminate() {},
    }));
    try {
      syncNeuralPanel({ status: 'ready', cached: true, device: 'wasm' }, { selectedProvider: 'browser_neural', pair: DEFAULT_PAIR });
      assert.equal(
        neuralStatus.textContent,
        'Kokoro ONNX model is cached in this browser for offline neural speech (WASM).',
      );
      const html = browserNeuralPanelHtml('browser_neural', DEFAULT_PAIR);
      assert.match(html, /id="settings-tts-neural-status"/);
    } finally {
      globalThis.document = prevDoc;
      resetBrowserNeuralForTests();
    }
  });

  it('playPreviewBlob manages spinner, object URL revocation, play() warning fallback, and error cleanup', async () => {
    const prevDoc = globalThis.document;
    const prevAudio = globalThis.Audio;
    const prevCreate = URL.createObjectURL;
    const prevRevoke = URL.revokeObjectURL;

    const livePolite = createNode('div', { id: 'live-polite' });
    const liveAssertive = createNode('div', { id: 'live-assertive' });
    globalThis.document = createFakeDom({ '#live-polite': livePolite, '#live-assertive': liveAssertive });

    const createdUrls = [];
    const revokedUrls = [];
    URL.createObjectURL = () => {
      const u = `blob:test-${createdUrls.length + 1}`;
      createdUrls.push(u);
      return u;
    };
    URL.revokeObjectURL = (u) => { revokedUrls.push(u); };

    const audioInstances = [];
    let playShouldReject = false;
    globalThis.Audio = class FakeAudio {
      constructor(url) {
        this.url = url;
        this.onended = null;
        this.onerror = null;
        this.paused = false;
        audioInstances.push(this);
      }
      pause() { this.paused = true; }
      play() {
        return playShouldReject
          ? Promise.reject(new Error('autoplay blocked'))
          : Promise.resolve();
      }
    };

    try {
      const btn = createNode('button', { textContent: 'Preview' });
      const resultEl = createNode('div', { hidden: true });
      let sawSpinner = false;

      await playPreviewBlob({
        triggerBtn: btn,
        resultEl,
        pendingText: 'Loading…',
        loadBlob: async () => {
          sawSpinner = !btn.disabled
            && btn.getAttribute('aria-disabled') === 'true'
            && btn.getAttribute('aria-busy') === 'true'
            && btn.innerHTML.includes('aria-hidden="true"');
          return { blob: new Blob(['abc']), latency: '15' };
        },
        formatSuccess: ({ latency }) => `✓ OK in ${latency} ms`,
        endedAnnouncement: 'Done playing.',
      });

      assert.equal(sawSpinner, true);
      assert.equal(btn.disabled, false);
      assert.equal(btn.getAttribute('aria-disabled'), null);
      assert.equal(btn.getAttribute('aria-busy'), null);
      assert.equal(btn.textContent, 'Preview');
      assert.equal(resultEl.textContent, '✓ OK in 15 ms');
      assert.equal(createdUrls.length, 1);

      audioInstances[0].onended();
      assert.deepEqual(revokedUrls, ['blob:test-1']);

      // play() rejection logs warning via diag.js, shows error banner, and revokes URL immediately
      clearRecentErrors();
      playShouldReject = true;
      await playPreviewBlob({
        triggerBtn: btn,
        resultEl,
        loadBlob: async () => new Blob(['xyz']),
        playbackWarnMessage: 'Playback blocked',
      });
      assert.ok(getRecentErrors().some((e) => e.scope === 'settings-tts' && e.message === 'Playback blocked'));
      assert.equal(resultEl.className, 'settings-test-result err');
      assert.equal(resultEl.textContent, '✗ autoplay blocked');
      assert.equal(audioInstances[1].paused, true);
      assert.deepEqual(revokedUrls, ['blob:test-1', 'blob:test-2']);
      assert.equal(audioInstances[1].onerror, null);

      // loadBlob error sets error status and restores button
      await playPreviewBlob({
        triggerBtn: btn,
        resultEl,
        loadBlob: async () => { throw new Error('boom'); },
      });
      assert.equal(btn.disabled, false);
      assert.equal(btn.getAttribute('aria-disabled'), null);
      assert.equal(btn.getAttribute('aria-busy'), null);
      assert.equal(btn.textContent, 'Preview');
      assert.equal(resultEl.className, 'settings-test-result err');
      assert.equal(resultEl.textContent, '✗ boom');
    } finally {
      stopPreviewAudio();
      globalThis.document = prevDoc;
      globalThis.Audio = prevAudio;
      URL.createObjectURL = prevCreate;
      URL.revokeObjectURL = prevRevoke;
    }
  });

  it('ttsSection.readValues reads remote and non-remote inputs without leaking unchanged API keys', () => {
    hydrateLanguage({ active: 'en-es', pairs: [DEFAULT_PAIR] });
    setVoiceOverrides({}, { persist: false });
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;

    const fake = createFakeTtsDom({
      provider: 'openai',
      baseUrl: 'https://api.openai.com/v1',
      model: 'tts-1',
      apiKey: '',
    });
    fake.targetSel.value = 'nova';
    fake.baseSel.value = 'alloy';
    globalThis.document = fake.doc;
    globalThis.window = new EventTarget();

    try {
      const handle = wireTtsSection({
        tts: { provider: 'openai', base_url: 'https://api.openai.com/v1', model: 'tts-1', ready: true, voices: {} },
        activePair: DEFAULT_PAIR,
        ttsVoicesPayload: { provider: 'openai', voices: [{ id: 'nova' }, { id: 'alloy' }] },
      });
      // Re-apply select values after populateVoiceSelects
      fake.targetSel.value = 'nova';
      fake.baseSel.value = 'alloy';

      const withoutKey = handle.readValues(DEFAULT_PAIR);
      assert.equal(withoutKey.tts_provider, 'openai');
      assert.equal(withoutKey.tts_base_url, 'https://api.openai.com/v1');
      assert.equal(withoutKey.tts_model, 'tts-1');
      assert.equal('tts_api_key' in withoutKey, false);
      assert.deepEqual(withoutKey.tts_voices.openai, { es: 'nova', en: 'alloy' });

      fake.keyInput.value = 'sk-typed-999';
      const withKey = handle.readValues(DEFAULT_PAIR);
      assert.equal(withKey.tts_api_key, 'sk-typed-999');

      handle.cleanup();

      // Non-remote provider clears url/model/key
      const browserHandle = wireTtsSection({
        tts: { provider: 'browser', ready: true, voices: {} },
        activePair: DEFAULT_PAIR,
        ttsVoicesPayload: null,
      });
      fake.keyInput.value = '';
      const browserVals = browserHandle.readValues(DEFAULT_PAIR);
      assert.equal(browserVals.tts_provider, 'browser');
      assert.equal(browserVals.tts_base_url, '');
      assert.equal(browserVals.tts_model, '');
      assert.equal(browserVals.tts_api_key, '');
      browserHandle.cleanup();
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });

  it('forwards typed #set-tts-key in Check connection but NOT on preset switch', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [DEFAULT_PAIR] });
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const fake = createFakeTtsDom({
      provider: 'openai',
      baseUrl: 'https://api.openai.com/v1',
      model: 'tts-1',
      apiKey: 'sk-candidate-key',
    });
    globalThis.document = fake.doc;
    globalThis.window = new EventTarget();

    const probeBodies = [];
    globalThis.fetch = async (url, opts = {}) => {
      if (url === '/api/tts/voices/probe') {
        probeBodies.push(JSON.parse(opts.body));
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({
            provider: 'openai',
            ready: true,
            reachable: true,
            latency_ms: 42,
            voices: [{ id: 'alloy', name: 'Alloy' }],
          }),
          text: async () => '',
        };
      }
      return { ok: true, status: 200, headers: new Headers(), json: async () => ({}), text: async () => '' };
    };

    try {
      const handle = wireTtsSection({
        tts: { provider: 'openai', base_url: 'https://api.openai.com/v1', model: 'tts-1', ready: false, voices: {} },
        activePair: DEFAULT_PAIR,
        ttsVoicesPayload: null,
      });

      // Clicking Check connection MUST forward #set-tts-key
      await fake.checkConnBtn.trigger('click');
      assert.equal(probeBodies.length, 1);
      assert.equal(probeBodies[0].api_key, 'sk-candidate-key');
      assert.equal(probeBodies[0].base_url, 'https://api.openai.com/v1');

      // Switching preset to kokoro MUST NOT forward #set-tts-key
      const kokoroBtn = fake.presetButtons.find((b) => b.dataset.ttsPreset === 'kokoro');
      await kokoroBtn.trigger('click');
      await new Promise((r) => setTimeout(r, 10));
      assert.equal(probeBodies.length, 2);
      assert.equal('api_key' in probeBodies[1], false);
      assert.equal(probeBodies[1].provider, 'kokoro');

      handle.cleanup();
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });

  it('handles Kokoro language support warnings, browser fallback voices, button visibility, preview fallback, and preloadEspeak', async () => {
    hydrateLanguage({ active: 'en-ja', pairs: [DEFAULT_PAIR, EN_JA_PAIR, DE_JA_PAIR, EN_DE_PAIR] });
    resetBrowserNeuralForTests();
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;

    assert.equal(getKokoroPairSupport(DEFAULT_PAIR).needsEspeak, true);
    assert.equal(getKokoroPairSupport(EN_DE_PAIR).needsEspeak, false);
    assert.equal(getKokoroPairSupport(DE_JA_PAIR).anySupported, false);

    const spokenUtterances = [];
    const fake = createFakeTtsDom({ provider: 'browser_neural' });
    globalThis.document = fake.doc;
    globalThis.window = Object.assign(new EventTarget(), {
      speechSynthesis: {
        getVoices: () => [
          { name: 'Kyoko', voiceURI: 'Kyoko', lang: 'ja-JP', localService: true },
          { name: 'Anna', voiceURI: 'Anna', lang: 'de-DE', localService: true },
        ],
        speak: (u) => { spokenUtterances.push(u); },
        cancel: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
      },
    });
    const prevUtterance = globalThis.SpeechSynthesisUtterance;
    globalThis.SpeechSynthesisUtterance = class FakeUtterance {
      constructor(text) { this.text = text; this.lang = ''; this.rate = 1; }
    };

    try {
      // Partial support (en-ja): target Japanese unsupported -> warning + browser voices for target, Kokoro for base
      await populateVoiceSelects('browser_neural', {
        tts: { provider: 'browser_neural', voices: {} },
        activePair: EN_JA_PAIR,
        remoteVoices: [],
        waitForVoices: false,
      });
      assert.equal(fake.voiceNote.hidden, false);
      assert.match(fake.voiceNote.textContent, /Japanese/);
      assert.match(fake.voiceNote.textContent, /Browser Web Speech/);

      // Neither supported (de-ja): download hidden, fallback visible
      const handle = wireTtsSection({
        tts: { provider: 'browser_neural', ready: true, voices: {} },
        activePair: DE_JA_PAIR,
        ttsVoicesPayload: null,
      });
      syncNeuralPanel({ status: 'idle', progress: 0 }, { selectedProvider: 'browser_neural', pair: DE_JA_PAIR });
      assert.equal(fake.dlBtn.hidden, true);
      assert.equal(fake.fbBtn.hidden, false);

      // Previewing unsupported Japanese target in browser_neural falls back to Browser Web Speech
      await fake.previewTargetBtn.trigger('click');
      assert.equal(spokenUtterances.length, 1);
      handle.cleanup();
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.SpeechSynthesisUtterance = prevUtterance;
      resetBrowserNeuralForTests();
    }
  });

  it('persists, hydrates, and refreshes hybrid Kokoro fallback voices in the browser bucket consistently', async () => {
    hydrateLanguage({ active: 'en-ja', pairs: [DEFAULT_PAIR, EN_JA_PAIR, DE_JA_PAIR] });
    setVoiceOverrides({}, { persist: false });
    resetBrowserNeuralForTests();
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;

    // ttsSectionHtml keeps browser options & refresh button visible on hybrid (en-ja) and unsupported (de-ja) pairs,
    // and hides them on fully Kokoro-supported (en-es) pairs.
    const hybridHtml = ttsSectionHtml({ provider: 'browser_neural', ready: true, voices: {} }, null, EN_JA_PAIR);
    assert.ok(hybridHtml.includes('id="settings-tts-browser-options" class="settings-browser-options" >'));
    assert.ok(hybridHtml.includes('id="settings-tts-refresh-voices" >Refresh voices</button>'));

    const supportedHtml = ttsSectionHtml({ provider: 'browser_neural', ready: true, voices: {} }, null, DEFAULT_PAIR);
    assert.ok(supportedHtml.includes('id="settings-tts-browser-options" class="settings-browser-options" hidden>'));
    assert.ok(supportedHtml.includes('id="settings-tts-refresh-voices" hidden>Refresh voices</button>'));

    const browserVoices = [
      { name: 'Google 日本語', voiceURI: 'Google 日本語', lang: 'ja-JP', localService: false },
      { name: 'Kyoko', voiceURI: 'Kyoko', lang: 'ja-JP', localService: true },
    ];
    let voicesChangedCb = null;
    const fake = createFakeTtsDom({ provider: 'browser_neural' });
    globalThis.document = fake.doc;
    globalThis.window = Object.assign(new EventTarget(), {
      speechSynthesis: {
        getVoices: () => browserVoices,
        speak: () => {},
        cancel: () => {},
        addEventListener: (evt, fn) => { if (evt === 'voiceschanged') voicesChangedCb = fn; },
        removeEventListener: (evt, fn) => { if (evt === 'voiceschanged' && voicesChangedCb === fn) voicesChangedCb = null; },
      },
    });

    try {
      const tts = {
        provider: 'browser_neural',
        ready: true,
        voices: {
          browser: { 'en-ja': { target: 'Kyoko' } },
          browser_neural: { 'en-ja': { base: 'af_heart' } },
        },
      };
      const handle = wireTtsSection({
        tts,
        activePair: EN_JA_PAIR,
        ttsVoicesPayload: null,
      });

      // Wait a tick for initial populateVoiceSelects
      await new Promise((r) => setTimeout(r, 10));

      // Split-bucket hydration: target from browser bucket, base from browser_neural bucket
      assert.equal(fake.targetSel.value, 'Kyoko');
      assert.equal(fake.baseSel.value, 'af_heart');
      assert.equal(fake.refreshVoicesBtn.hidden, false);
      assert.equal(fake.browserOptsEl.hidden, false);

      // Saving persists target (ja) in browser bucket and base (en) in browser_neural bucket by language code
      fake.targetSel.value = 'Kyoko';
      fake.baseSel.value = 'af_bella';
      const saved = handle.readValues(EN_JA_PAIR);
      assert.equal(saved.tts_voices.browser.ja, 'Kyoko');
      assert.equal(saved.tts_voices.browser_neural.en, 'af_bella');
      assert.equal(saved.tts_voices.browser_neural.ja, undefined);

      // Runtime Web Speech playback pickVoiceFor aligns with the saved browser bucket override
      const pickedTarget = pickVoiceFor(browserVoices, 'target', null, EN_JA_PAIR);
      assert.equal(pickedTarget?.name, 'Kyoko');

      // Refresh voices reports the browser voice count (2), not the Kokoro list length
      await fake.refreshVoicesBtn.trigger('click');
      assert.match(fake.testResult.textContent, /Found 2 browser voices\./);

      // Toggling prefer-online repopulates selects under browser_neural on hybrid pair
      fake.preferOnlineToggle.checked = true;
      await fake.preferOnlineToggle.trigger('change');
      assert.match(fake.targetSel.innerHTML, /prefer online browser voice/i);

      // Live voiceschanged refreshes fallback select when new OS voices arrive under browser_neural
      browserVoices.push({ name: 'Otoya', voiceURI: 'Otoya', lang: 'ja-JP', localService: true });
      assert.equal(typeof voicesChangedCb, 'function');
      voicesChangedCb();
      await new Promise((r) => setTimeout(r, 10));
      assert.match(fake.targetSel.innerHTML, /Otoya/);
      assert.equal(fake.targetSel.value, 'Kyoko');

      // Switching to fully Kokoro-supported pair hides browser utility controls
      handle.onPairChanged(DEFAULT_PAIR);
      await new Promise((r) => setTimeout(r, 10));
      assert.equal(fake.refreshVoicesBtn.hidden, true);
      assert.equal(fake.browserOptsEl.hidden, true);

      handle.cleanup();

      // bindLiveVoicesChanged safe fallback when getCurrentPair is omitted
      let refreshCount = 0;
      const fallbackBinding = bindLiveVoicesChanged({
        targetSel: fake.targetSel,
        getSelectedProvider: () => 'browser_neural',
        onBrowserVoicesChanged: () => { refreshCount += 1; },
      });
      fallbackBinding.onChanged();
      assert.equal(refreshCount, 1);
      fallbackBinding.unbind();
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      setVoiceOverrides({}, { persist: false });
      resetBrowserNeuralForTests();
    }
  });

  it('groups Browser Neural and remote TTS voices by matching language first in Settings', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [DEFAULT_PAIR] });
    setVoiceOverrides({}, { persist: false });
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const fake = createFakeTtsDom({ provider: 'browser_neural' });
    globalThis.document = fake.doc;
    globalThis.window = new EventTarget();

    try {
      await populateVoiceSelects('browser_neural', {
        tts: { provider: 'browser_neural', ready: true, voices: {} },
        activePair: DEFAULT_PAIR,
        remoteVoices: [],
        waitForVoices: false,
      });

      const targetHtml = fake.targetSel.innerHTML;
      const baseHtml = fake.baseSel.innerHTML;
      assert.ok(targetHtml.includes('<optgroup label="Spanish voices">'));
      assert.ok(targetHtml.includes('<optgroup label="Other languages">'));
      assert.ok(
        targetHtml.indexOf('<optgroup label="Spanish voices">') < targetHtml.indexOf('<optgroup label="Other languages">'),
        'matching target language optgroup must appear before Other languages',
      );
      assert.ok(baseHtml.includes('<optgroup label="English voices">'));
      assert.ok(baseHtml.includes('<optgroup label="Other languages">'));
      assert.ok(
        baseHtml.indexOf('<optgroup label="English voices">') < baseHtml.indexOf('<optgroup label="Other languages">'),
        'matching base language optgroup must appear before Other languages',
      );

      // Remote Kokoro server voices (even without explicit lang field) are also grouped by language
      await populateVoiceSelects('kokoro', {
        tts: { provider: 'kokoro', ready: true, voices: {} },
        activePair: DEFAULT_PAIR,
        remoteVoices: [
          { id: 'af_heart', name: 'af_heart', lang: '' },
          { id: 'ef_dora', name: 'ef_dora', lang: '' },
          { id: 'ff_siwis', name: 'ff_siwis', lang: '' },
        ],
        waitForVoices: false,
      });
      const remoteTargetHtml = fake.targetSel.innerHTML;
      assert.ok(remoteTargetHtml.includes('<optgroup label="Spanish voices">'));
      assert.ok(remoteTargetHtml.includes('ef_dora (es)'));
      assert.ok(remoteTargetHtml.includes('<optgroup label="Other languages">'));
      assert.ok(
        remoteTargetHtml.indexOf('<optgroup label="Spanish voices">') < remoteTargetHtml.indexOf('<optgroup label="Other languages">'),
      );
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      setVoiceOverrides({}, { persist: false });
    }
  });

  it('handles remote Kokoro unsupported-language fallback in Settings, preview, and cross-pair voice retention', async () => {
    const EN_DE_PAIR = {
      id: 'en-de',
      base: { code: 'en', name: 'English', tts_locales: ['en-US'], tts_rate: 1.0 },
      target: { code: 'de', name: 'German', tts_locales: ['de-DE'], tts_rate: 0.95 },
    };
    const EN_FR_PAIR = {
      id: 'en-fr',
      base: { code: 'en', name: 'English', tts_locales: ['en-US'], tts_rate: 1.0 },
      target: { code: 'fr', name: 'French', tts_locales: ['fr-FR'], tts_rate: 0.95 },
    };
    hydrateLanguage({ active: 'en-de', pairs: [DEFAULT_PAIR, EN_DE_PAIR, EN_FR_PAIR, EN_JA_PAIR] });
    setVoiceOverrides({}, { persist: false });

    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;
    const prevUtter = globalThis.SpeechSynthesisUtterance;

    const browserVoices = [
      { name: 'Anna', voiceURI: 'Anna', lang: 'de-DE', localService: true },
      { name: 'Samantha', voiceURI: 'Samantha', lang: 'en-US', localService: true },
    ];
    const spoken = [];
    const fetchCalls = [];
    const fake = createFakeTtsDom({ provider: 'kokoro', baseUrl: 'http://localhost:8880/v1', model: 'kokoro' });
    globalThis.document = fake.doc;
    globalThis.SpeechSynthesisUtterance = class {
      constructor(text) { this.text = text; this.lang = ''; this.rate = 1; this.voice = null; }
    };
    globalThis.window = Object.assign(new EventTarget(), {
      speechSynthesis: {
        getVoices: () => browserVoices,
        speak: (u) => { spoken.push(u); u.onstart?.(); u.onend?.(); },
        cancel: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
      },
    });
    globalThis.fetch = async (url, init) => {
      fetchCalls.push({ url, init });
      return { ok: true, status: 200, headers: new Headers(), blob: async () => new Blob(['ok']) };
    };

    try {
      const tts = {
        provider: 'kokoro',
        base_url: 'http://localhost:8880/v1',
        model: 'kokoro',
        ready: true,
        voices: {
          kokoro: { en: 'bm_george' },
          browser: { de: 'Anna' },
        },
      };
      const kokoroVoices = [
        { id: 'af_heart', name: 'Heart', lang: 'en' },
        { id: 'bm_george', name: 'George', lang: 'en' },
        { id: 'jf_alpha', name: 'Alpha', lang: 'ja' },
      ];
      const handle = wireTtsSection({
        tts,
        activePair: EN_DE_PAIR,
        ttsVoicesPayload: { provider: 'kokoro', ready: true, reachable: true, voices: kokoroVoices },
      });
      await new Promise((r) => setTimeout(r, 10));

      // German falls back to Browser Web Speech, English stays on Kokoro
      assert.equal(fake.voiceNote.hidden, false);
      assert.match(fake.voiceNote.textContent, /Kokoro-FastAPI does not support German/i);
      assert.equal(fake.refreshVoicesBtn.hidden, false);
      assert.equal(fake.browserOptsEl.hidden, false);
      assert.match(fake.targetSel.innerHTML, /Anna/);
      assert.equal(fake.targetSel.value, 'Anna');
      assert.match(fake.baseSel.innerHTML, /George/);
      assert.equal(fake.baseSel.value, 'bm_george');

      // Clicking Preview for German previews via Browser Web Speech and does NOT call /api/tts/test
      await fake.previewTargetBtn.trigger('click');
      assert.equal(spoken.length, 1);
      assert.equal(fetchCalls.length, 0);

      // Switching pair to en-fr retains saved English voice (bm_george) without clearing German browser voice
      handle.onPairChanged(EN_FR_PAIR);
      await new Promise((r) => setTimeout(r, 10));
      assert.equal(fake.baseSel.value, 'bm_george');
      assert.equal(fake.voiceNote.hidden, true);
      assert.equal(fake.refreshVoicesBtn.hidden, true);

      // Switching to en-ja keeps both roles on remote Kokoro (no browser fallback)
      handle.onPairChanged(EN_JA_PAIR);
      await new Promise((r) => setTimeout(r, 10));
      assert.equal(fake.voiceNote.hidden, true);
      assert.equal(fake.refreshVoicesBtn.hidden, true);
      assert.match(fake.targetSel.innerHTML, /Alpha/);

      handle.cleanup();
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
      globalThis.SpeechSynthesisUtterance = prevUtter;
      setVoiceOverrides({}, { persist: false });
    }
  });

  it('cancels in-flight preview synthesis on stopPreviewAudio and supersedes overlapping previews without ghost audio', async () => {
    const prevDoc = globalThis.document;
    const prevAudio = globalThis.Audio;
    const prevCreate = URL.createObjectURL;
    const prevRevoke = URL.revokeObjectURL;
    const prevFetch = globalThis.fetch;

    const livePolite = createNode('div', { id: 'live-polite' });
    const liveAssertive = createNode('div', { id: 'live-assertive' });
    const fake = createFakeTtsDom({ provider: 'kokoro', baseUrl: 'http://localhost:8880/v1', model: 'kokoro' });
    globalThis.document = fake.doc;

    const createdUrls = [];
    const revokedUrls = [];
    URL.createObjectURL = () => {
      const u = `blob:cancel-test-${createdUrls.length + 1}`;
      createdUrls.push(u);
      return u;
    };
    URL.revokeObjectURL = (u) => { revokedUrls.push(u); };

    const audioInstances = [];
    globalThis.Audio = class FakeAudio {
      constructor(url) {
        this.url = url;
        this.onended = null;
        this.onerror = null;
        this.paused = false;
        this.played = false;
        audioInstances.push(this);
      }
      pause() { this.paused = true; }
      play() { this.played = true; return Promise.resolve(); }
    };

    try {
      // 1. stopPreviewAudio aborts in-flight loadBlob and prevents late ghost audio or error banners
      clearRecentErrors();
      const btn1 = createNode('button', { textContent: 'Preview 1' });
      const resultEl = createNode('div', { hidden: true });
      let receivedSignal1 = null;
      let resolveFirst = null;
      const p1 = playPreviewBlob({
        triggerBtn: btn1,
        resultEl,
        pendingText: 'Loading 1…',
        loadBlob: ({ signal }) => {
          receivedSignal1 = signal;
          return new Promise((resolve) => { resolveFirst = resolve; });
        },
        formatSuccess: () => '✓ First OK',
      });
      assert.ok(receivedSignal1 instanceof AbortSignal);
      assert.equal(receivedSignal1.aborted, false);
      stopPreviewAudio();
      assert.equal(receivedSignal1.aborted, true);
      resolveFirst(new Blob(['stale']));
      await p1;
      assert.equal(audioInstances.length, 0);
      assert.equal(createdUrls.length, 0);
      assert.equal(resultEl.textContent, 'Loading 1…');
      assert.equal(getRecentErrors().length, 0);

      // 2. AbortError rejection during stopPreviewAudio produces no error banner or warning
      const abortErr = Object.assign(new Error('The operation was aborted'), { name: 'AbortError' });
      let rejectAborted = null;
      const pAbort = playPreviewBlob({
        triggerBtn: btn1,
        resultEl,
        pendingText: 'Loading abort…',
        loadBlob: ({ signal }) => new Promise((_resolve, reject) => {
          rejectAborted = () => reject(abortErr);
          signal.addEventListener('abort', () => reject(abortErr), { once: true });
        }),
      });
      stopPreviewAudio();
      rejectAborted();
      await pAbort;
      assert.equal(resultEl.textContent, 'Loading abort…');
      assert.equal(getRecentErrors().length, 0);

      // 3. Overlapping previews supersede earlier request without ghost audio
      const btnA = createNode('button', { textContent: 'Preview target' });
      const btnB = createNode('button', { textContent: 'Preview base' });
      let signalA = null;
      let resolveA = null;
      let resolveB = null;
      const pA = playPreviewBlob({
        triggerBtn: btnA,
        resultEl,
        pendingText: 'Loading A…',
        loadBlob: ({ signal }) => {
          signalA = signal;
          return new Promise((resolve) => { resolveA = resolve; });
        },
        formatSuccess: () => '✓ A OK',
      });
      const pB = playPreviewBlob({
        triggerBtn: btnB,
        resultEl,
        pendingText: 'Loading B…',
        loadBlob: () => new Promise((resolve) => { resolveB = resolve; }),
        formatSuccess: () => '✓ B OK',
      });
      assert.equal(signalA.aborted, true);
      resolveA(new Blob(['stale-a']));
      await pA;
      assert.equal(audioInstances.length, 0);
      resolveB(new Blob(['fresh-b']));
      await pB;
      assert.equal(audioInstances.length, 1);
      assert.equal(audioInstances[0].played, true);
      assert.equal(resultEl.className, 'settings-test-result ok');
      assert.equal(resultEl.textContent, '✓ B OK');
      audioInstances[0].onended();
      assert.deepEqual(revokedUrls, ['blob:cancel-test-1']);

      // 4. Remote TTS test forwards AbortSignal to fetch('/api/tts/test') and cancels cleanly on cleanup
      let fetchSignal = null;
      globalThis.fetch = (_url, opts = {}) => {
        fetchSignal = opts.signal;
        return new Promise((_resolve, reject) => {
          opts.signal?.addEventListener('abort', () => reject(abortErr), { once: true });
        });
      };
      const handle = wireTtsSection({
        tts: { provider: 'kokoro', base_url: 'http://localhost:8880/v1', model: 'kokoro', ready: true, voices: {} },
        activePair: DEFAULT_PAIR,
        ttsVoicesPayload: { provider: 'kokoro', ready: true, reachable: true, voices: [{ id: 'ef_dora', name: 'Dora', lang: 'es' }] },
      });
      const previewPromise = fake.previewTargetBtn.trigger('click');
      assert.ok(fetchSignal instanceof AbortSignal);
      assert.equal(fetchSignal.aborted, false);
      handle.cleanup();
      assert.equal(fetchSignal.aborted, true);
      await previewPromise;
      assert.equal(audioInstances.length, 1);
    } finally {
      stopPreviewAudio();
      globalThis.document = prevDoc;
      globalThis.Audio = prevAudio;
      URL.createObjectURL = prevCreate;
      URL.revokeObjectURL = prevRevoke;
      globalThis.fetch = prevFetch;
    }
  });

  it('preserves unavailable saved voices across offline remote servers, pre-voiceschanged loads, Auto clear, and probe provider transitions', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [DEFAULT_PAIR, EN_DE_PAIR] });
    setVoiceOverrides({}, { persist: false });

    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    try {
      // 1. Offline remote Kokoro server preserves saved custom voice overrides on save, and Auto clears them
      const fakeRemote = createFakeTtsDom({ provider: 'kokoro', baseUrl: 'http://localhost:8880/v1', model: 'kokoro' });
      globalThis.document = fakeRemote.doc;
      globalThis.window = new EventTarget();
      const offlineHandle = wireTtsSection({
        tts: {
          provider: 'kokoro',
          base_url: 'http://localhost:8880/v1',
          model: 'kokoro',
          ready: true,
          voices: { kokoro: { es: 'ef_dora', en: 'af_heart' } },
        },
        activePair: DEFAULT_PAIR,
        ttsVoicesPayload: { provider: 'kokoro', ready: true, reachable: false, fallback_used: true, voices: [] },
      });
      await populateVoiceSelects('kokoro', {
        tts: { provider: 'kokoro', voices: { kokoro: { es: 'ef_dora', en: 'af_heart' } } },
        activePair: DEFAULT_PAIR,
        remoteVoices: [],
        probe: { reachable: false, fallback_used: true },
        waitForVoices: false,
      });
      assert.equal(fakeRemote.targetSel.value, 'ef_dora');
      assert.match(fakeRemote.targetSel.innerHTML, /ef_dora \(saved, unavailable\)/);
      assert.equal(fakeRemote.baseSel.value, 'af_heart');
      assert.match(fakeRemote.baseSel.innerHTML, /af_heart \(saved, unavailable\)/);

      const savedOffline = offlineHandle.readValues(DEFAULT_PAIR);
      assert.equal(savedOffline.tts_voices.kokoro.es, 'ef_dora');
      assert.equal(savedOffline.tts_voices.kokoro.en, 'af_heart');

      // Explicitly selecting Auto ('') clears the unavailable voice override
      fakeRemote.targetSel.value = '';
      const clearedTarget = offlineHandle.readValues(DEFAULT_PAIR);
      assert.equal(clearedTarget.tts_voices.kokoro.es, undefined);
      assert.equal(clearedTarget.tts_voices.kokoro.en, 'af_heart');
      offlineHandle.cleanup();

      // 2. Saving before browser voiceschanged fires preserves saved browser voice, and voiceschanged promotes live option
      setVoiceOverrides({}, { persist: false });
      const fakeBrowser = createFakeTtsDom({ provider: 'browser' });
      globalThis.document = fakeBrowser.doc;
      let browserVoices = [];
      const voicesChangedListeners = new Set();
      globalThis.window = Object.assign(new EventTarget(), {
        speechSynthesis: {
          getVoices: () => browserVoices,
          speak: () => {},
          cancel: () => {},
          addEventListener: (evt, fn) => { if (evt === 'voiceschanged') voicesChangedListeners.add(fn); },
          removeEventListener: (evt, fn) => { if (evt === 'voiceschanged') voicesChangedListeners.delete(fn); },
        },
      });
      const browserTts = {
        provider: 'browser',
        ready: true,
        voices: { browser: { es: 'monica-local', en: 'samantha-local' } },
      };
      const browserHandle = wireTtsSection({
        tts: browserTts,
        activePair: DEFAULT_PAIR,
        ttsVoicesPayload: null,
      });
      assert.equal(fakeBrowser.targetSel.value, 'monica-local');
      assert.match(fakeBrowser.targetSel.innerHTML, /monica-local \(saved, unavailable\)/);
      const savedBeforeLoad = browserHandle.readValues(DEFAULT_PAIR);
      assert.equal(savedBeforeLoad.tts_voices.browser.es, 'monica-local');
      assert.equal(savedBeforeLoad.tts_voices.browser.en, 'samantha-local');

      // Now voiceschanged supplies Monica and Samantha -> temporary unavailable option is replaced by live voice
      browserVoices = [
        { name: 'Monica', voiceURI: 'monica-local', lang: 'es-ES', localService: true },
        { name: 'Samantha', voiceURI: 'samantha-local', lang: 'en-US', localService: true },
      ];
      for (const fn of [...voicesChangedListeners]) fn();
      await populateVoiceSelects('browser', {
        tts: browserTts,
        activePair: DEFAULT_PAIR,
        remoteVoices: [],
        waitForVoices: false,
        preserveSelection: true,
      });
      assert.equal(fakeBrowser.targetSel.value, 'monica-local');
      assert.equal(fakeBrowser.targetSel.innerHTML.includes('(saved, unavailable)'), false);
      browserHandle.cleanup();

      // 3. Switching from browser fallback to remote Kokoro after successful probe restores saved Kokoro voice
      setVoiceOverrides({}, { persist: false });
      hydrateLanguage({ active: 'en-de', pairs: [DEFAULT_PAIR, EN_DE_PAIR] });
      const fakeProbe = createFakeTtsDom({ provider: 'kokoro', baseUrl: 'http://localhost:8880/v1', model: 'kokoro' });
      globalThis.document = fakeProbe.doc;
      globalThis.window = Object.assign(new EventTarget(), {
        speechSynthesis: {
          getVoices: () => [{ name: 'Anna', voiceURI: 'Anna', lang: 'de-DE', localService: true }],
          speak: () => {},
          cancel: () => {},
          addEventListener: () => {},
          removeEventListener: () => {},
        },
      });
      globalThis.fetch = async (url) => {
        if (url === '/api/tts/voices/probe') {
          const payload = {
            provider: 'kokoro',
            ready: true,
            reachable: true,
            latency_ms: 12,
            voices: [
              { id: 'gf_custom', name: 'Custom DE', lang: 'de-DE' },
              { id: 'bm_george', name: 'George', lang: 'en' },
            ],
          };
          return {
            ok: true,
            status: 200,
            headers: new Headers({ 'content-type': 'application/json' }),
            json: async () => payload,
            text: async () => JSON.stringify(payload),
          };
        }
        return { ok: true, status: 200, headers: new Headers(), json: async () => ({}), text: async () => '{}' };
      };
      const probeTts = {
        provider: 'kokoro',
        base_url: 'http://localhost:8880/v1',
        model: 'kokoro',
        ready: true,
        voices: {
          browser: { de: 'Anna' },
          kokoro: { de: 'gf_custom', en: 'bm_george' },
        },
      };
      const probeHandle = wireTtsSection({
        tts: probeTts,
        activePair: EN_DE_PAIR,
        ttsVoicesPayload: { provider: 'kokoro', ready: true, reachable: false, fallback_used: true, voices: [] },
      });
      await populateVoiceSelects('kokoro', {
        tts: probeTts,
        activePair: EN_DE_PAIR,
        remoteVoices: [],
        waitForVoices: false,
      });
      // Before probe: German falls back to browser ('Anna'), English is Kokoro ('bm_george')
      assert.equal(fakeProbe.targetSel.dataset.effectiveProvider, 'browser');
      assert.equal(fakeProbe.targetSel.value, 'Anna');
      assert.equal(fakeProbe.baseSel.dataset.effectiveProvider, 'kokoro');
      assert.equal(fakeProbe.baseSel.value, 'bm_george');

      // Probe succeeds with a German Kokoro voice -> target switches to 'kokoro' and restores 'gf_custom'
      await fakeProbe.checkConnBtn.trigger('click');
      assert.equal(fakeProbe.targetSel.dataset.effectiveProvider, 'kokoro');
      assert.equal(fakeProbe.targetSel.value, 'gf_custom');
      assert.equal(fakeProbe.baseSel.dataset.effectiveProvider, 'kokoro');
      assert.equal(fakeProbe.baseSel.value, 'bm_george');
      probeHandle.cleanup();
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
      setVoiceOverrides({}, { persist: false });
    }
  });

  it('renders presets and previews samples from ttsVoicesPayload with aligned fallbacks', async () => {
    const enEsPair = { id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } };
    const customPresets = [
      { id: 'browser', label: 'API Browser Speech', base_url: '', model: '', local: true, default_voice: '' },
      {
        id: 'kokoro',
        label: 'API Kokoro Custom',
        base_url: 'http://localhost:9999/v1',
        model: 'kokoro-v2',
        local: true,
        default_voice: 'ef_dora',
      },
    ];
    const customSamples = {
      es: 'Texto de prueba desde API.',
      en: 'Sample text from API.',
    };
    const htmlFromPayload = ttsSectionHtml(
      { provider: 'browser', ready: true },
      { provider: 'browser', ready: true, presets: customPresets, samples: customSamples, voices: [] },
      enEsPair,
    );
    assert.ok(htmlFromPayload.includes('API Browser Speech'));
    assert.ok(htmlFromPayload.includes('API Kokoro Custom'));
    assert.ok(!htmlFromPayload.includes('data-tts-preset="openedai"'));

    const htmlFallback = ttsSectionHtml({ provider: 'browser', ready: true }, null, enEsPair);
    assert.ok(htmlFallback.includes('Browser Web Speech'));
    assert.ok(htmlFallback.includes('data-tts-preset="openedai"'));

    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;
    const prevAudio = globalThis.Audio;
    const prevCreateObjectURL = URL.createObjectURL;
    const prevRevokeObjectURL = URL.revokeObjectURL;
    const capturedBodies = [];
    try {
      const fake = createFakeTtsDom({
        provider: 'browser',
        baseUrl: '',
        model: '',
      });
      globalThis.document = fake.doc;
      globalThis.window = {
        speechSynthesis: {
          getVoices: () => [{ name: 'Mock Spanish', lang: 'es-ES', localService: true }],
          addEventListener() {},
          removeEventListener() {},
          cancel() {},
        },
      };
      globalThis.Audio = class FakeAudio {
        constructor() { this.onended = null; this.onerror = null; }
        play() { return Promise.resolve(); }
        pause() {}
      };
      URL.createObjectURL = () => 'blob:mock';
      URL.revokeObjectURL = () => {};
      globalThis.fetch = async (url, init = {}) => {
        if (String(url).includes('/api/tts/test')) {
          capturedBodies.push(JSON.parse(init.body));
          return {
            ok: true,
            status: 200,
            headers: new Headers({ 'X-TTS-Latency-Ms': '15' }),
            blob: async () => new Blob(['audio']),
          };
        }
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ provider: 'kokoro', ready: true, reachable: true, voices: [{ id: 'ef_dora', lang: 'es' }] }),
          text: async () => JSON.stringify({ provider: 'kokoro', ready: true, reachable: true, voices: [{ id: 'ef_dora', lang: 'es' }] }),
        };
      };

      const handle = wireTtsSection({
        tts: { provider: 'browser', base_url: '', model: '', ready: true },
        activePair: enEsPair,
        ttsVoicesPayload: {
          provider: 'browser',
          ready: true,
          reachable: true,
          voices: [],
          presets: customPresets,
          samples: customSamples,
        },
      });
      await fake.presetButtons.find((b) => b.dataset.ttsPreset === 'kokoro').trigger('click');
      await new Promise((r) => setTimeout(r, 0));
      assert.equal(fake.baseUrlInput.value, 'http://localhost:9999/v1');
      assert.equal(fake.modelInput.value, 'kokoro-v2');

      const testBtn = fake.elements['#settings-tts-test'];
      await testBtn.trigger('click');
      assert.equal(capturedBodies.length, 1);
      assert.equal(capturedBodies[0].text, 'Texto de prueba desde API.');
      handle.cleanup();
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
      globalThis.Audio = prevAudio;
      URL.createObjectURL = prevCreateObjectURL;
      URL.revokeObjectURL = prevRevokeObjectURL;
    }
  });

  it('Wave 49A: Auto browser preview ignores saved voice override and remote Auto preview sends voice: ""', async () => {
    const enEsPair = {
      ...DEFAULT_PAIR,
      id: 'en-es',
      base: { ...DEFAULT_PAIR.base, code: 'en', name: 'English', tts_locales: ['en-US'] },
      target: { ...DEFAULT_PAIR.target, code: 'es', name: 'Spanish', tts_locales: ['es-ES'] },
    };
    hydrateLanguage(enEsPair);

    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;
    const prevAudio = globalThis.Audio;
    const prevUtterance = globalThis.SpeechSynthesisUtterance;
    const prevCreateObjectURL = URL.createObjectURL;
    const prevRevokeObjectURL = URL.revokeObjectURL;

    const autoEsVoice = { name: 'Monica Auto', lang: 'es-ES', voiceURI: 'es-auto', localService: true };
    const savedEsVoice = { name: 'Jorge Saved', lang: 'es-ES', voiceURI: 'es-saved', localService: true };
    const spokenUtterances = [];
    const capturedBodies = [];

    try {
      setVoiceOverrides({ browser: { es: 'es-saved' } });
      const fake = createFakeTtsDom({ provider: 'browser' });
      globalThis.document = fake.doc;
      globalThis.SpeechSynthesisUtterance = class FakeUtterance {
        constructor(text) {
          this.text = text;
          this.voice = null;
          this.lang = '';
          this.rate = 1;
        }
      };
      globalThis.window = {
        speechSynthesis: {
          getVoices: () => [autoEsVoice, savedEsVoice],
          speak: (u) => {
            spokenUtterances.push(u);
            u.onstart?.();
            u.onend?.();
          },
          cancel() {},
          addEventListener() {},
          removeEventListener() {},
        },
        SpeechSynthesisUtterance: globalThis.SpeechSynthesisUtterance,
      };
      globalThis.Audio = class FakeAudio {
        constructor() { this.onended = null; this.onerror = null; }
        play() { return Promise.resolve(); }
        pause() {}
      };
      URL.createObjectURL = () => 'blob:auto-preview';
      URL.revokeObjectURL = () => {};
      globalThis.fetch = async (url, init = {}) => {
        if (String(url).includes('/api/tts/test')) {
          capturedBodies.push(JSON.parse(init.body));
          return {
            ok: true,
            status: 200,
            headers: new Headers({ 'X-TTS-Latency-Ms': '12' }),
            blob: async () => new Blob(['audio']),
          };
        }
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'application/json' }),
          json: async () => ({ provider: 'kokoro', ready: true, reachable: true, voices: [{ id: 'ef_dora', lang: 'es' }] }),
          text: async () => JSON.stringify({ provider: 'kokoro', ready: true, reachable: true, voices: [{ id: 'ef_dora', lang: 'es' }] }),
        };
      };

      const handle = wireTtsSection({
        tts: { provider: 'browser', ready: true, voices: { browser: { es: 'es-saved' } } },
        activePair: enEsPair,
        ttsVoicesPayload: { provider: 'browser', ready: true, voices: [] },
      });

      // User changes dropdown to Auto ("") and clicks Preview Target without saving
      fake.targetSel.value = '';
      await fake.previewTargetBtn.trigger('click');
      assert.equal(spokenUtterances.length, 1);
      assert.equal(spokenUtterances[0].voice?.voiceURI, 'es-auto', 'Auto browser preview must ignore saved override');

      // Switch to remote Kokoro preset, select Auto (""), and preview -> must send voice: ""
      await fake.presetButtons.find((b) => b.dataset.ttsPreset === 'kokoro').trigger('click');
      await new Promise((r) => setTimeout(r, 0));
      fake.targetSel.value = '';
      await fake.previewTargetBtn.trigger('click');
      assert.equal(capturedBodies.length, 1);
      assert.strictEqual(capturedBodies[0].voice, '', 'Remote Auto preview must send explicit empty string');

      handle.cleanup();
    } finally {
      setVoiceOverrides({});
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
      globalThis.Audio = prevAudio;
      globalThis.SpeechSynthesisUtterance = prevUtterance;
      URL.createObjectURL = prevCreateObjectURL;
      URL.revokeObjectURL = prevRevokeObjectURL;
    }
  });

  it('Wave 49A: sequence guard cancels stale async browser, neural fallback, remote fallback, and refresh loads', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    let voicesList = [];
    const voiceListeners = [];
    const fireVoicesChanged = (nextVoices) => {
      voicesList = nextVoices;
      for (const fn of [...voiceListeners]) fn();
    };

    try {
      const fake = createFakeTtsDom({ provider: 'browser' });
      globalThis.document = fake.doc;
      globalThis.window = {
        speechSynthesis: {
          getVoices: () => voicesList,
          addEventListener(type, fn) {
            if (type === 'voiceschanged') voiceListeners.push(fn);
          },
          removeEventListener(type, fn) {
            const idx = voiceListeners.indexOf(fn);
            if (idx >= 0) voiceListeners.splice(idx, 1);
          },
          cancel() {},
        },
      };
      globalThis.fetch = async () => ({
        ok: true,
        status: 200,
        headers: new Headers({ 'content-type': 'application/json' }),
        json: async () => ({ provider: 'openai', ready: true, reachable: true, voices: [{ id: 'alloy', lang: 'en' }] }),
        text: async () => JSON.stringify({ provider: 'openai', ready: true, reachable: true, voices: [{ id: 'alloy', lang: 'en' }] }),
      });

      // 1. Delayed browser load superseded by switching to remote provider
      const handle = wireTtsSection({
        tts: { provider: 'browser', ready: true, voices: {} },
        activePair: EN_JA_PAIR,
        ttsVoicesPayload: { provider: 'browser', ready: true, voices: [] },
      });
      await fake.presetButtons.find((b) => b.dataset.ttsPreset === 'openai').trigger('click');
      await new Promise((r) => setTimeout(r, 0));
      const openaiTargetHtml = fake.targetSel.innerHTML;
      assert.ok(openaiTargetHtml.includes('alloy'));

      // Now resolve the earlier browser voiceschanged -> must NOT overwrite OpenAI selects
      fireVoicesChanged([{ name: 'Stale Browser Voice', lang: 'ja-JP', voiceURI: 'stale-ja', localService: true }]);
      await new Promise((r) => setTimeout(r, 15));
      assert.equal(fake.targetSel.innerHTML, openaiTargetHtml, 'Stale browser load must not overwrite remote selects');

      // 2. Delayed browser_neural fallback load superseded by cleanup()
      voicesList = [];
      const pNeural = populateVoiceSelects('browser_neural', {
        tts: { provider: 'browser_neural', ready: true, voices: {} },
        activePair: EN_DE_PAIR,
        remoteVoices: [],
        waitForVoices: true,
        timeoutMs: 200,
      });
      fake.targetSel.innerHTML = '<option value="keep">Keep</option>';
      handle.cleanup();
      fireVoicesChanged([{ name: 'Late German', lang: 'de-DE', voiceURI: 'late-de', localService: true }]);
      await pNeural;
      assert.equal(fake.targetSel.innerHTML, '<option value="keep">Keep</option>', 'cleanup() must invalidate in-flight neural fallback load');

      // 3. Delayed remote fallback load superseded by pair change
      voicesList = [];
      const pRemoteFb = populateVoiceSelects('kokoro', {
        tts: { provider: 'kokoro', ready: true, voices: {} },
        activePair: EN_DE_PAIR,
        remoteVoices: [{ id: 'af_heart', lang: 'en' }],
        waitForVoices: true,
        timeoutMs: 200,
      });
      // Supersede with a synchronous en-ja load
      await populateVoiceSelects('kokoro', {
        tts: { provider: 'kokoro', ready: true, voices: {} },
        activePair: EN_JA_PAIR,
        remoteVoices: [{ id: 'jf_alpha', lang: 'ja' }, { id: 'af_heart', lang: 'en' }],
        waitForVoices: false,
      });
      const jaTargetHtml = fake.targetSel.innerHTML;
      assert.ok(jaTargetHtml.includes('jf_alpha'));
      fireVoicesChanged([{ name: 'Late German 2', lang: 'de-DE', voiceURI: 'late-de-2', localService: true }]);
      await pRemoteFb;
      assert.equal(fake.targetSel.innerHTML, jaTargetHtml, 'Stale remote fallback load must not overwrite newer pair selects');

      // 4. Refresh voices click followed by pair change must not overwrite ttsTestResult
      voicesList = [];
      const fake2 = createFakeTtsDom({ provider: 'browser' });
      globalThis.document = fake2.doc;
      const handle2 = wireTtsSection({
        tts: { provider: 'browser', ready: true, voices: {} },
        activePair: EN_JA_PAIR,
        ttsVoicesPayload: { provider: 'browser', ready: true, voices: [] },
      });
      fake2.testResult.textContent = 'Keep status';
      const refreshClick = fake2.refreshVoicesBtn.trigger('click');
      handle2.onPairChanged(EN_DE_PAIR);
      fireVoicesChanged([{ name: 'Late Voice', lang: 'ja-JP', voiceURI: 'late-ja', localService: true }]);
      await refreshClick;
      assert.equal(fake2.testResult.textContent, 'Keep status', 'Stale refresh handler must not overwrite ttsTestResult after pair change');
      handle2.cleanup();
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });
});

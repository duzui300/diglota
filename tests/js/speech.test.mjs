import { describe, it, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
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
    this.dataset = {};
    this.attrs = {};
    this._listeners = {};
  }
  get childNodes() {
    if (this.children.length) return this.children;
    return this.textContent ? [{ nodeType: 3, textContent: this.textContent }] : [];
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(evt, fn) { (this._listeners[evt] ||= []).push(fn); }
  dispatchEvent(evt) {
    const type = typeof evt === 'string' ? evt : evt?.type;
    for (const fn of this._listeners[type] || []) fn(evt);
  }
  click() { this.dispatchEvent({ type: 'click', currentTarget: this, target: this }); }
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
  scrollIntoView() {}
  remove() {}
  appendChild(child) {
    this.children.push(child);
    return child;
  }
}

const toasts = [];
let proseSentences = [];
const mockElements = new Map();
const localStore = new Map();

globalThis.localStorage = {
  getItem: (k) => (localStore.has(k) ? localStore.get(k) : null),
  setItem: (k, v) => { localStore.set(k, String(v)); },
  removeItem: (k) => { localStore.delete(k); },
  clear: () => { localStore.clear(); },
};

const toastBox = {
  append(el) {
    toasts.push({ text: el.textContent, kind: el.className || '' });
    return el;
  },
  appendChild(el) {
    return this.append(el);
  },
};

globalThis.document = {
  body: new FakeEl('body'),
  getElementById(id) {
    return mockElements.get(`#${id}`) || null;
  },
  querySelector(sel) {
    if (sel === '#toasts') return toastBox;
    return mockElements.get(sel) || null;
  },
  querySelectorAll(sel) {
    if (sel === '#prose .sent') return proseSentences;
    const hit = mockElements.get(sel);
    if (Array.isArray(hit)) return hit;
    return [];
  },
  createElement(tag) {
    const el = new FakeEl(tag);
    el.className = '';
    return el;
  },
};

globalThis.SpeechSynthesisUtterance = class FakeUtterance {
  constructor(text) {
    this.text = text;
    this.lang = '';
    this.voice = null;
    this.rate = 1;
    this.onstart = null;
    this.onend = null;
    this.onerror = null;
    this.onboundary = null;
  }
};

function createMockSynth(initialVoices = []) {
  const listeners = new Map();
  const state = {
    voices: initialVoices,
    speaking: false,
    pending: false,
    paused: false,
    spoken: [],
    cancelCount: 0,
    pauseCount: 0,
    resumeCount: 0,
    onSpeak: null,
  };
  const synth = {
    get speaking() { return state.speaking; },
    get pending() { return state.pending; },
    get paused() { return state.paused; },
    getVoices: () => state.voices,
    cancel() {
      state.cancelCount += 1;
      state.speaking = false;
      state.pending = false;
    },
    pause() {
      state.pauseCount += 1;
      state.paused = true;
    },
    resume() {
      state.resumeCount += 1;
      state.paused = false;
    },
    speak(utterance) {
      state.speaking = true;
      state.spoken.push(utterance);
      if (typeof state.onSpeak === 'function') {
        state.onSpeak(utterance, state);
      }
    },
    addEventListener(evt, fn) {
      if (!listeners.has(evt)) listeners.set(evt, []);
      listeners.get(evt).push(fn);
    },
    removeEventListener(evt, fn) {
      const list = listeners.get(evt) || [];
      const idx = list.indexOf(fn);
      if (idx >= 0) list.splice(idx, 1);
    },
    dispatchVoicesChanged() {
      for (const fn of [...(listeners.get('voiceschanged') || [])]) fn();
    },
  };
  return { synth, state };
}

globalThis.window = {
  speechSynthesis: createMockSynth().synth,
  addEventListener() {},
};

const {
  buildBrowserVoiceGroups,
  formatBrowserVoiceLabel,
  getPreferOnlineBrowserVoices,
  getVoiceOverride,
  isOnlineBrowserVoice,
  listVoicesFor,
  normalizeLocaleTag,
  partitionVoicesFor,
  pickVoiceFor,
  scoreVoice,
  setLanguagePair,
  setPreferOnlineBrowserVoices,
  setVoiceOverride,
  ttsLangFor,
} = await import('../../packages/ui/static/js/lib/language.js');

const {
  LOCAL_STARTUP_TIMEOUT_MS,
  ONLINE_STARTUP_TIMEOUT_MS,
  chunkTextForSpeech,
  ensureVoicesLoaded,
  formatSpeechErrorMessage,
  pickVoice,
  speakChunkWebSpeech,
  speakViaWebSpeech,
  startupTimeoutForVoice,
} = await import('../../packages/ui/static/js/lib/speech-engine.js');

const {
  readAloud,
  reader,
  speak,
  stopReading,
} = await import('../../packages/ui/static/js/lib/speech-reader.js');

const speechBarrel = await import('../../packages/ui/static/js/lib/speech.js');
const readPlayer = await import('../../packages/ui/static/js/components/read-player.js');
const settingsTts = await import('../../packages/ui/static/js/modals/settings-tts.js');

const EN_ES_PAIR = {
  id: 'en-es',
  label: 'English → Spanish',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, tts_locales: ['en-US', 'en-GB'] },
  target: { code: 'es', name: 'Spanish', script: 'latin', word_spaced: true, tts_locales: ['es-ES', 'es-MX'] },
};

beforeEach(() => {
  stopReading();
  toasts.length = 0;
  proseSentences = [];
  mockElements.clear();
  localStore.clear();
  setLanguagePair(EN_ES_PAIR);
  setVoiceOverride('target', '');
  setVoiceOverride('base', '');
  setPreferOnlineBrowserVoices(false);
});

describe('language.js voice scoring and selection', () => {
  it('prefers local voices over remote/online voices for equivalent locales', () => {
    const voices = [
      { name: 'Google español', lang: 'es-ES', voiceURI: 'google-es', localService: false },
      { name: 'Microsoft Dalia Online (Natural)', lang: 'es-MX', voiceURI: 'ms-dalia-online', localService: false },
      { name: 'Monica', lang: 'es-ES', voiceURI: 'monica-local', localService: true },
      { name: 'Google US English', lang: 'en-US', voiceURI: 'google-en', localService: false },
      { name: 'Microsoft Aria Online (Natural)', lang: 'en-US', voiceURI: 'ms-aria-online', localService: false },
      { name: 'Samantha', lang: 'en-US', voiceURI: 'samantha-local', localService: true },
    ];

    assert.ok(scoreVoice(voices[2], 'target') > scoreVoice(voices[0], 'target'));
    assert.ok(scoreVoice(voices[2], 'target') > scoreVoice(voices[1], 'target'));
    assert.equal(pickVoiceFor(voices, 'target').voiceURI, 'monica-local');
    assert.equal(pickVoiceFor(voices, 'base').voiceURI, 'samantha-local');

    const rankedTarget = listVoicesFor(voices, 'target').map((v) => v.voiceURI);
    assert.equal(rankedTarget[0], 'monica-local');
  });

  it('honors explicit user voice overrides even for remote/online voices', () => {
    const voices = [
      { name: 'Monica', lang: 'es-ES', voiceURI: 'monica-local', localService: true },
      { name: 'Microsoft Dalia Online (Natural)', lang: 'es-MX', voiceURI: 'ms-dalia-online', localService: false },
    ];
    setVoiceOverride('target', 'ms-dalia-online');
    assert.equal(pickVoiceFor(voices, 'target').voiceURI, 'ms-dalia-online');
    setVoiceOverride('target', '');
    assert.equal(pickVoiceFor(voices, 'target').voiceURI, 'monica-local');
  });
});

describe('speech-engine.js chunking, cancel/resume guards, and automatic voice fallback', () => {
  it('uses tighter default chunk limits (140 spaced / 90 non-spaced)', () => {
    const spacedText = 'Esta es una oración larga para probar el límite de fragmentos de síntesis de voz. '.repeat(5);
    const spacedChunks = chunkTextForSpeech(spacedText, { role: 'target' });
    assert.ok(spacedChunks.length >= 3);
    assert.ok(spacedChunks.every((c) => c.text.length <= 140));

    setLanguagePair({
      id: 'en-ja',
      label: 'English → Japanese',
      base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, tts_locales: ['en-US'] },
      target: { code: 'ja', name: 'Japanese', script: 'kana', word_spaced: false, tts_locales: ['ja-JP'] },
    });
    const jaText = '東京の静かな公園を歩きながら季節の移り変わりを感じました。'.repeat(6);
    const jaChunks = chunkTextForSpeech(jaText, { role: 'target' });
    assert.ok(jaChunks.length >= 2);
    assert.ok(jaChunks.every((c) => c.text.length <= 90));
  });

  it('resumes paused synthesis and avoids synth.cancel() when idle', async () => {
    const { synth, state } = createMockSynth([
      { name: 'Monica', lang: 'es-ES', voiceURI: 'monica-local', localService: true },
    ]);
    state.paused = true;
    state.onSpeak = (u) => {
      assert.equal(state.paused, false, 'synth.resume() must be called before synth.speak()');
      assert.equal(state.cancelCount, 0, 'synth.cancel() must not be called when idle');
      setTimeout(() => {
        u.onstart?.();
        u.onend?.();
      }, 5);
    };
    globalThis.window.speechSynthesis = synth;
    pickVoice();

    const res = await speakChunkWebSpeech('Hola mundo', 'target', 1.0, () => true, {
      needsCancel: true,
      startupTimeoutMs: 100,
    });
    assert.equal(res.status, 'ok');
    assert.equal(state.resumeCount, 1);
    assert.equal(state.cancelCount, 0);
    assert.equal(state.pauseCount, 0);
  });

  it('cancels and defers speaking when synth is already active', async () => {
    const { synth, state } = createMockSynth([
      { name: 'Monica', lang: 'es-ES', voiceURI: 'monica-local', localService: true },
    ]);
    state.speaking = true;
    globalThis.window.speechSynthesis = synth;
    pickVoice();

    const promise = speakChunkWebSpeech('Buenos días', 'target', 1.0, () => true, {
      needsCancel: true,
      startupTimeoutMs: 200,
    });

    // Must cancel immediately and NOT speak synchronously in the same tick.
    assert.equal(state.cancelCount, 1);
    assert.equal(state.spoken.length, 0);

    await new Promise((r) => setTimeout(r, 60));
    assert.equal(state.spoken.length, 1);
    state.spoken[0].onstart?.();
    state.spoken[0].onend?.();

    const res = await promise;
    assert.equal(res.status, 'ok');
  });

  it('falls back to a local voice when a remote voice fails with an error', async () => {
    const remoteVoice = { name: 'Google español', lang: 'es-ES', voiceURI: 'google-es', localService: false };
    const localVoice = { name: 'Monica', lang: 'es-ES', voiceURI: 'monica-local', localService: true };
    const { synth, state } = createMockSynth([remoteVoice, localVoice]);
    setVoiceOverride('target', 'google-es');

    state.onSpeak = (u) => {
      setTimeout(() => {
        if (u.voice?.voiceURI === 'google-es') {
          state.speaking = false;
          u.onerror?.({ error: 'network' });
        } else {
          u.onstart?.();
          state.speaking = false;
          u.onend?.();
        }
      }, 5);
    };
    globalThis.window.speechSynthesis = synth;
    pickVoice();

    const res = await speakChunkWebSpeech('Hola amigo', 'target', 1.0, () => true, {
      startupTimeoutMs: 200,
    });
    assert.equal(res.status, 'ok');
    assert.equal(state.spoken.length, 2);
    assert.equal(state.spoken[0].voice.voiceURI, 'google-es');
    assert.equal(state.spoken[1].voice.voiceURI, 'monica-local');
  });

  it('falls back to browser default (voice = null) when a remote voice stalls without firing onstart', async () => {
    const remoteVoice = { name: 'Google español', lang: 'es-ES', voiceURI: 'google-es', localService: false };
    const { synth, state } = createMockSynth([remoteVoice]);

    state.onSpeak = (u) => {
      if (u.voice === null) {
        setTimeout(() => {
          u.onstart?.();
          state.speaking = false;
          u.onend?.();
        }, 5);
      }
      // First attempt with remoteVoice intentionally never fires onstart/onend.
    };
    globalThis.window.speechSynthesis = synth;
    pickVoice();

    const res = await speakChunkWebSpeech('Buenas tardes', 'target', 1.0, () => true, {
      startupTimeoutMs: 40,
    });
    assert.equal(res.status, 'ok');
    assert.equal(state.spoken.length, 2);
    assert.equal(state.spoken[0].voice.voiceURI, 'google-es');
    assert.equal(state.spoken[1].voice, null);
    assert.equal(state.spoken[1].lang, 'es-ES');
  });

  it('returns timeout when both primary and fallback utterances never fire onstart', async () => {
    const remoteVoice = { name: 'Google español', lang: 'es-ES', voiceURI: 'google-es', localService: false };
    const { synth, state } = createMockSynth([remoteVoice]);
    globalThis.window.speechSynthesis = synth;
    pickVoice();

    const res = await speakChunkWebSpeech('Sin respuesta', 'target', 1.0, () => true, {
      startupTimeoutMs: 30,
    });
    assert.equal(res.status, 'timeout');
    assert.equal(state.spoken.length, 2);
  });

  it('speakViaWebSpeech falls back to local voice on error and avoids cancel when idle', async () => {
    const remoteVoice = { name: 'Google español', lang: 'es-ES', voiceURI: 'google-es', localService: false };
    const localVoice = { name: 'Monica', lang: 'es-ES', voiceURI: 'monica-local', localService: true };
    const { synth, state } = createMockSynth([remoteVoice, localVoice]);
    setVoiceOverride('target', 'google-es');

    state.onSpeak = (u) => {
      setTimeout(() => {
        if (u.voice?.voiceURI === 'google-es') {
          state.speaking = false;
          u.onerror?.({ error: 'synthesis-failed' });
        } else {
          u.onstart?.();
          state.speaking = false;
          u.onend?.();
        }
      }, 5);
    };
    globalThis.window.speechSynthesis = synth;
    pickVoice();

    speakViaWebSpeech('Hola', 'target', 1.0, () => true, { startupTimeoutMs: 200 });
    await new Promise((r) => setTimeout(r, 40));

    assert.equal(state.cancelCount, 0);
    assert.equal(state.spoken.length, 2);
    assert.equal(state.spoken[0].voice.voiceURI, 'google-es');
    assert.equal(state.spoken[1].voice.voiceURI, 'monica-local');
    assert.equal(toasts.length, 0);
  });
});

describe('speech-reader.js readAloud reliability', () => {
  it('recovers via voice fallback and completes all sentences without idle cancel', async () => {
    const remoteVoice = { name: 'Google español', lang: 'es-ES', voiceURI: 'google-es', localService: false };
    const localVoice = { name: 'Monica', lang: 'es-ES', voiceURI: 'monica-local', localService: true };
    const { synth, state } = createMockSynth([remoteVoice, localVoice]);
    setVoiceOverride('target', 'google-es');

    state.onSpeak = (u) => {
      assert.equal(state.cancelCount, 0, 'readAloud must not call synth.cancel() while speaking from idle');
      setTimeout(() => {
        if (u.voice?.voiceURI === 'google-es') {
          state.speaking = false;
          u.onerror?.({ error: 'synthesis-failed' });
        } else {
          u.onstart?.();
          state.speaking = false;
          u.onend?.();
        }
      }, 5);
    };
    globalThis.window.speechSynthesis = synth;
    pickVoice();

    const s1 = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'Hola')]);
    const s2 = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'Adiós')]);
    proseSentences = [s1, s2];

    await readAloud(s1);

    assert.equal(reader.state, 'idle');
    assert.equal(state.spoken.filter((u) => u.voice?.voiceURI === 'monica-local').length, 2);
    assert.equal(toasts.filter((t) => t.kind.includes('err')).length, 0);
  });

  it('pauses playback and shows an error toast instead of skipping on timeout', async () => {
    const localVoice = { name: 'Monica', lang: 'es-ES', voiceURI: 'monica-local', localService: true };
    const { synth, state } = createMockSynth([localVoice]);
    // Never fire onstart/onend — force real startup timeout on both primary and default fallback.
    // Override setTimeout locally just for this test? No, we can test directly by triggering
    // fast timeout via a short watchdog/startup using fake timers isn't needed if we keep it clean,
    // wait: readAloud uses default STARTUP_TIMEOUT_MS (2800ms), so use a minimal mock or check error path.
    globalThis.window.speechSynthesis = synth;
    pickVoice();

    const s1 = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'Hola')]);
    const s2 = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'Mundo')]);
    proseSentences = [s1, s2];

    const origSetTimeout = globalThis.setTimeout;
    globalThis.setTimeout = (fn, ms, ...args) => origSetTimeout(fn, Math.min(Number(ms) || 0, 25), ...args);
    try {
      await readAloud(s1);
    } finally {
      globalThis.setTimeout = origSetTimeout;
    }

    assert.equal(reader.state, 'paused');
    assert.equal(reader.index, 0);
    assert.equal(reader.node, s1);
    assert.ok(state.spoken.length >= 2);
    assert.ok(toasts.some((t) => t.kind.includes('err') && t.text.includes('timed out') || t.text.includes('startup-timeout')));
  });

  it('speak() does not call synth.cancel() when idle and resumes paused synth', () => {
    const localVoice = { name: 'Monica', lang: 'es-ES', voiceURI: 'monica-local', localService: true };
    const { synth, state } = createMockSynth([localVoice]);
    state.paused = true;
    globalThis.window.speechSynthesis = synth;
    pickVoice();

    speak('Hola');
    assert.equal(state.cancelCount, 0);
    assert.equal(state.resumeCount, 1);
    assert.equal(state.spoken.length, 1);
    state.spoken[0].onend?.();
  });
});

describe('speech.js / read-player.js acyclic module graph', () => {
  it('enforces strict layer isolation between lib/speech.js and components/read-player.js', () => {
    const readPlayerSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/components/read-player.js'),
      'utf8',
    );
    const speechBarrelSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/lib/speech.js'),
      'utf8',
    );
    assert.equal(
      /from\s+['"]\.\.\/lib\/speech\.js['"]/.test(readPlayerSrc),
      false,
      'read-player.js must not import from lib/speech.js',
    );
    assert.equal(
      /from\s+['"]\.\.\/components\/read-player\.js['"]/.test(speechBarrelSrc),
      false,
      'lib/speech.js must not import or re-export from components/read-player.js',
    );
    assert.equal(readPlayer.PLAYER_TOGGLE_ARIA_LABELS.play, 'Play read aloud (R)');
    assert.equal(readPlayer.PLAYER_TOGGLE_ARIA_LABELS.pause, 'Pause read aloud (R)');
    assert.equal(readPlayer.formatPlaybackSpeedAriaLabel('1.2×'), 'Playback speed 1.2×');
  });
});

describe('locale normalization, voice partitioning, and async voice loading', () => {
  it('normalizes underscore/mixed-case locale tags and exposes both matching and other browser voices', () => {
    assert.equal(normalizeLocaleTag(' es_ES '), 'es-ES');
    assert.equal(ttsLangFor('target', { name: 'Paulina', lang: 'es_MX' }), 'es-MX');

    const voices = [
      { name: 'Paulina', lang: 'es_MX', voiceURI: 'paulina-es-mx', localService: true },
      { name: 'Google Spanish', lang: 'ES-es', voiceURI: 'google-es-es', localService: false },
      { name: 'Samantha', lang: 'en_US', voiceURI: 'samantha-en', localService: true },
      { name: 'Generic System', lang: '', voiceURI: 'generic-sys', localService: true },
    ];

    const part = partitionVoicesFor(voices, 'target');
    assert.deepEqual(
      part.matching.map((v) => v.voiceURI),
      ['paulina-es-mx', 'google-es-es'],
    );
    assert.deepEqual(
      part.other.map((v) => v.voiceURI),
      ['generic-sys', 'samantha-en'],
    );

    // User can pick a voice from "Other browser voices" and have pickVoiceFor honor it.
    setVoiceOverride('target', 'samantha-en');
    assert.equal(getVoiceOverride('target'), 'samantha-en');
    assert.equal(pickVoiceFor(voices, 'target').voiceURI, 'samantha-en');
    assert.ok(localStore.get('diglot.ttsVoices').includes('samantha-en'));
  });

  it('ensureVoicesLoaded resolves via voiceschanged and via bounded polling when voiceschanged never fires', async () => {
    // 1. Resolves on voiceschanged
    const m1 = createMockSynth([]);
    globalThis.window.speechSynthesis = m1.synth;
    const p1 = ensureVoicesLoaded(300, { pollIntervalMs: 100 });
    setTimeout(() => {
      m1.state.voices = [{ name: 'Monica', lang: 'es-ES', voiceURI: 'monica-local', localService: true }];
      m1.synth.dispatchVoicesChanged();
    }, 15);
    const loaded1 = await p1;
    assert.equal(loaded1.length, 1);
    assert.equal(loaded1[0].voiceURI, 'monica-local');

    // 2. Resolves via bounded poll even when voiceschanged is NOT fired
    const m2 = createMockSynth([]);
    globalThis.window.speechSynthesis = m2.synth;
    const p2 = ensureVoicesLoaded(300, { pollIntervalMs: 20 });
    setTimeout(() => {
      m2.state.voices = [{ name: 'Paulina', lang: 'es_MX', voiceURI: 'paulina-mx', localService: true }];
    }, 25);
    const loaded2 = await p2;
    assert.equal(loaded2.length, 1);
    assert.equal(loaded2[0].voiceURI, 'paulina-mx');
  });
});

describe('Settings TTS & read-player voice selectors, refresh, preview, and empty-voices hint', () => {
  function mountSettingsTtsDom() {
    const targetSel = new FakeEl('select');
    targetSel.value = '';
    targetSel.innerHTML = '';
    const baseSel = new FakeEl('select');
    baseSel.value = '';
    baseSel.innerHTML = '';
    const noteEl = new FakeEl('div');
    noteEl.hidden = true;
    const testResultEl = new FakeEl('div');
    testResultEl.hidden = true;
    const testBtn = new FakeEl('button', [], 'Test voice');
    const previewTargetBtn = new FakeEl('button', [], 'Preview');
    const previewBaseBtn = new FakeEl('button', [], 'Preview');
    const refreshBtn = new FakeEl('button', [], 'Refresh voices');

    mockElements.set('#set-tts-target-voice', targetSel);
    mockElements.set('#set-tts-base-voice', baseSel);
    mockElements.set('#settings-tts-voice-note', noteEl);
    mockElements.set('#settings-tts-test-result', testResultEl);
    mockElements.set('#settings-tts-test', testBtn);
    mockElements.set('#settings-tts-preview-target', previewTargetBtn);
    mockElements.set('#settings-tts-preview-base', previewBaseBtn);
    mockElements.set('#settings-tts-refresh-voices', refreshBtn);

    return { targetSel, baseSel, noteEl, testResultEl, testBtn, previewTargetBtn, previewBaseBtn, refreshBtn };
  }

  it('populates Settings and player dropdowns with matching + other optgroups and updates on voiceschanged', async () => {
    const dom = mountSettingsTtsDom();
    const playerSel = new FakeEl('select');
    playerSel.value = '';
    playerSel.innerHTML = '';
    mockElements.set('#player-voice', playerSel);

    const { synth, state } = createMockSynth([]);
    globalThis.window.speechSynthesis = synth;

    settingsTts.wireTtsSection({
      tts: { provider: 'browser', ready: true, voices: {} },
      activePair: EN_ES_PAIR,
      ttsVoicesPayload: { voices: [] },
    });

    // Initially empty -> shows checking hint
    assert.equal(dom.noteEl.hidden, false);

    // Simulate async browser voices arriving via voiceschanged
    state.voices = [
      { name: 'Paulina', lang: 'es_MX', voiceURI: 'paulina-mx', localService: true },
      { name: 'Samantha', lang: 'en-US', voiceURI: 'samantha-en', localService: true },
      { name: 'Generic', lang: '', voiceURI: 'generic-voice', localService: true },
    ];
    synth.dispatchVoicesChanged();
    await new Promise((r) => setTimeout(r, 20));

    assert.ok(dom.targetSel.innerHTML.includes('<optgroup label="Spanish voices">'));
    assert.ok(dom.targetSel.innerHTML.includes('paulina-mx'));
    assert.ok(dom.targetSel.innerHTML.includes('<optgroup label="Other browser voices">'));
    assert.ok(dom.targetSel.innerHTML.includes('samantha-en'));
    assert.ok(dom.targetSel.innerHTML.includes('generic-voice'));
    assert.ok(dom.baseSel.innerHTML.includes('<optgroup label="English voices">'));
    assert.ok(dom.baseSel.innerHTML.includes('<optgroup label="Other browser voices">'));
    assert.equal(dom.noteEl.hidden, true);

    // Player dropdown also exposes both optgroups
    readPlayer.syncPlayerVoiceOptions();
    assert.ok(playerSel.innerHTML.includes('<optgroup label="Spanish voices">'));
    assert.ok(playerSel.innerHTML.includes('<optgroup label="Other browser voices">'));
    assert.ok(playerSel.innerHTML.includes('samantha-en'));
  });

  it('shows actionable inline hint when 0 browser voices are reported and refreshes on button click', async () => {
    const dom = mountSettingsTtsDom();
    const { synth, state } = createMockSynth([]);
    globalThis.window.speechSynthesis = synth;

    await settingsTts.populateVoiceSelects('browser', {
      tts: { provider: 'browser', ready: true, voices: {} },
      activePair: EN_ES_PAIR,
      remoteVoices: [],
      timeoutMs: 30,
    });

    assert.equal(dom.noteEl.hidden, false);
    assert.ok(dom.noteEl.textContent.includes('0 Web Speech voices'));

    // Wire section and click Refresh voices after voices become available
    settingsTts.wireTtsSection({
      tts: { provider: 'browser', ready: true, voices: {} },
      activePair: EN_ES_PAIR,
      ttsVoicesPayload: { voices: [] },
    });
    state.voices = [
      { name: 'Samantha', lang: 'en-US', voiceURI: 'samantha-en', localService: true },
    ];
    dom.refreshBtn.click();
    await new Promise((r) => setTimeout(r, 30));

    // Only English voice installed -> Spanish select still exposes it in "Other browser voices" + info note
    assert.ok(dom.targetSel.innerHTML.includes('<optgroup label="Other browser voices">'));
    assert.ok(dom.targetSel.innerHTML.includes('samantha-en'));
    assert.equal(dom.noteEl.hidden, false);
    assert.ok(dom.noteEl.textContent.includes('Other browser voices'));
    assert.ok(dom.testResultEl.textContent.includes('Found 1 browser voice'));
  });

  it('previews chosen target and base voices and surfaces real playback errors', () => {
    const dom = mountSettingsTtsDom();
    const esVoice = { name: 'Monica', lang: 'es-ES', voiceURI: 'monica-local', localService: true };
    const enVoice = { name: 'Samantha', lang: 'en-US', voiceURI: 'samantha-local', localService: true };
    const { synth, state } = createMockSynth([esVoice, enVoice]);
    globalThis.window.speechSynthesis = synth;

    settingsTts.wireTtsSection({
      tts: { provider: 'browser', ready: true, voices: {} },
      activePair: EN_ES_PAIR,
      ttsVoicesPayload: { voices: [] },
    });

    // Pick Monica for target and Samantha for base
    dom.targetSel.value = 'monica-local';
    dom.baseSel.value = 'samantha-local';

    dom.previewTargetBtn.click();
    assert.equal(state.spoken.length, 1);
    assert.equal(state.spoken[0].voice.voiceURI, 'monica-local');
    state.spoken[0].onstart?.();
    assert.ok(dom.testResultEl.textContent.includes('Playing Spanish voice'));
    state.spoken[0].onend?.();
    assert.ok(dom.testResultEl.textContent.includes('Played Spanish voice'));

    // Preview base voice and simulate not-allowed error
    state.speaking = false;
    dom.previewBaseBtn.click();
    assert.equal(state.spoken.length, 2);
    assert.equal(state.spoken[1].voice.voiceURI, 'samantha-local');
    // Force error on primary and fallback (if any)
    state.spoken[1].onerror?.({ error: 'not-allowed' });
    if (state.spoken.length === 3) {
      state.spoken[2].onerror?.({ error: 'not-allowed' });
    }
    assert.ok(dom.testResultEl.className.includes('err'));
    assert.ok(dom.testResultEl.textContent.includes('not-allowed'));
  });
});

describe('synchronous user-gesture speak() and readAloud() when getVoices() is empty', () => {
  it('calls synth.speak() synchronously when idle even if getVoices() returns [] (voice=null, lang set)', () => {
    const { synth, state } = createMockSynth([]);
    globalThis.window.speechSynthesis = synth;

    // 1. Single-word / snippet speak()
    speak('Hola mundo', 'target');
    assert.equal(state.spoken.length, 1, 'speak() must invoke synth.speak() synchronously within user gesture');
    assert.equal(state.spoken[0].voice, null);
    assert.equal(state.spoken[0].lang, 'es-ES');
    state.spoken[0].onend?.();
    state.speaking = false;

    // 2. Full-article readAloud()
    const s1 = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'Buenos días')]);
    proseSentences = [s1];
    const readPromise = readAloud(s1);
    assert.equal(state.spoken.length, 2, 'readAloud() must invoke first synth.speak() synchronously when idle');
    assert.equal(state.spoken[1].voice, null);
    assert.equal(state.spoken[1].lang, 'es-ES');
    state.spoken[1].onstart?.();
    state.spoken[1].onend?.();
    return readPromise.then(() => {
      assert.equal(reader.state, 'idle');
    });
  });

  it('uses user-selected voice in both speak() and readAloud() and formats error codes clearly', async () => {
    const esVoice = { name: 'Paulina', lang: 'es_MX', voiceURI: 'paulina-mx', localService: true };
    const { synth, state } = createMockSynth([esVoice]);
    globalThis.window.speechSynthesis = synth;
    setVoiceOverride('target', 'paulina-mx');
    pickVoice();

    speak('Gracias', 'target');
    assert.equal(state.spoken.length, 1);
    assert.equal(state.spoken[0].voice.voiceURI, 'paulina-mx');
    assert.equal(state.spoken[0].lang, 'es-MX');
    state.spoken[0].onend?.();
    state.speaking = false;

    const s1 = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'Hasta luego')]);
    proseSentences = [s1];
    const p = readAloud(s1);
    assert.equal(state.spoken.length, 2);
    assert.equal(state.spoken[1].voice.voiceURI, 'paulina-mx');
    state.spoken[1].onstart?.();
    state.spoken[1].onend?.();
    await p;

    assert.ok(formatSpeechErrorMessage('not-allowed').includes('not-allowed'));
    assert.ok(formatSpeechErrorMessage('synthesis-failed').includes('synthesis-failed'));
    assert.ok(formatSpeechErrorMessage('startup-timeout').includes('startup-timeout'));
  });
});

describe('online browser voices: preference, scoring, grouping, non-truncation, and timeouts', () => {
  it('boosts Online/Natural cloud voices when preferOnline is enabled while honoring explicit overrides', () => {
    const voices = [
      { name: 'Monica', lang: 'es-ES', voiceURI: 'monica-local', localService: true },
      { name: 'Google español', lang: 'es-ES', voiceURI: 'google-es', localService: false },
      { name: 'Microsoft Dalia Online (Natural)', lang: 'es-MX', voiceURI: 'ms-dalia-online', localService: false },
      { name: 'Samantha', lang: 'en-US', voiceURI: 'samantha-local', localService: true },
      { name: 'Microsoft Aria Online (Natural)', lang: 'en-US', voiceURI: 'ms-aria-online', localService: false },
    ];

    assert.equal(getPreferOnlineBrowserVoices(), false);
    assert.equal(pickVoiceFor(voices, 'target').voiceURI, 'monica-local');
    assert.equal(pickVoiceFor(voices, 'base').voiceURI, 'samantha-local');

    setPreferOnlineBrowserVoices(true);
    assert.equal(getPreferOnlineBrowserVoices(), true);
    assert.equal(localStore.get('diglot.ttsPreferOnline'), 'true');
    assert.ok(scoreVoice(voices[2], 'target') > scoreVoice(voices[1], 'target'));
    assert.ok(scoreVoice(voices[1], 'target') > scoreVoice(voices[0], 'target'));
    assert.equal(pickVoiceFor(voices, 'target').voiceURI, 'ms-dalia-online');
    assert.equal(pickVoiceFor(voices, 'base').voiceURI, 'ms-aria-online');

    // Explicit local voice override is still honored even when preferOnline is enabled.
    setVoiceOverride('target', 'monica-local');
    assert.equal(pickVoiceFor(voices, 'target').voiceURI, 'monica-local');

    // Explicit online voice override is still honored when preferOnline is disabled.
    setPreferOnlineBrowserVoices(false);
    assert.equal(localStore.get('diglot.ttsPreferOnline'), 'false');
    setVoiceOverride('target', 'google-es');
    assert.equal(pickVoiceFor(voices, 'target').voiceURI, 'google-es');
  });

  it('labels online voices, groups Online vs Local cleanly, and never slices off online voices in Settings or player', async () => {
    const manyLocalSpanish = Array.from({ length: 40 }, (_, i) => ({
      name: `Local ES ${i + 1}`,
      lang: 'es-ES',
      voiceURI: `local-es-${i + 1}`,
      localService: true,
    }));
    const manyLocalOther = Array.from({ length: 55 }, (_, i) => ({
      name: `Local FR ${i + 1}`,
      lang: 'fr-FR',
      voiceURI: `local-fr-${i + 1}`,
      localService: true,
    }));
    const onlineSpanish = {
      name: 'Microsoft Dalia Online (Natural)',
      lang: 'es-MX',
      voiceURI: 'ms-dalia-online',
      localService: false,
    };
    const googleSpanish = {
      name: 'Google español',
      lang: 'es-ES',
      voiceURI: 'google-es',
      localService: false,
    };
    const onlineOther = {
      name: 'Google français',
      lang: 'fr-FR',
      voiceURI: 'google-fr',
      localService: false,
    };
    const allVoices = [...manyLocalSpanish, googleSpanish, onlineSpanish, ...manyLocalOther, onlineOther];

    assert.equal(isOnlineBrowserVoice(onlineSpanish), true);
    assert.equal(isOnlineBrowserVoice(manyLocalSpanish[0]), false);
    assert.equal(formatBrowserVoiceLabel(googleSpanish), 'Google español (es-ES) · Online');
    assert.equal(formatBrowserVoiceLabel(manyLocalSpanish[0]), 'Local ES 1 (es-ES)');

    const part = partitionVoicesFor(allVoices, 'target');
    assert.equal(part.matchingLocal.length, 40);
    assert.equal(part.matchingOnline.length, 2);

    const groupsDefault = buildBrowserVoiceGroups(part, 'Spanish', { preferOnline: false });
    assert.equal(groupsDefault[0].label, 'Spanish voices (Local)');
    assert.equal(groupsDefault[1].label, 'Spanish voices (Online)');
    assert.equal(groupsDefault[2].label, 'Other browser voices');

    const groupsPreferOnline = buildBrowserVoiceGroups(part, 'Spanish', { preferOnline: true });
    assert.equal(groupsPreferOnline[0].label, 'Spanish voices (Online)');
    assert.equal(groupsPreferOnline[1].label, 'Spanish voices (Local)');

    // Mount Settings + player DOM and verify neither truncates online voices
    const targetSel = new FakeEl('select');
    targetSel.value = '';
    targetSel.innerHTML = '';
    const baseSel = new FakeEl('select');
    baseSel.value = '';
    baseSel.innerHTML = '';
    const noteEl = new FakeEl('div');
    const preferOnlineToggle = new FakeEl('input');
    preferOnlineToggle.checked = false;
    const playerSel = new FakeEl('select');
    playerSel.value = '';
    playerSel.innerHTML = '';

    mockElements.set('#set-tts-target-voice', targetSel);
    mockElements.set('#set-tts-base-voice', baseSel);
    mockElements.set('#settings-tts-voice-note', noteEl);
    mockElements.set('#set-tts-prefer-online', preferOnlineToggle);
    mockElements.set('#player-voice', playerSel);

    const { synth } = createMockSynth(allVoices);
    globalThis.window.speechSynthesis = synth;
    pickVoice();

    settingsTts.wireTtsSection({
      tts: { provider: 'browser', ready: true, voices: {} },
      activePair: EN_ES_PAIR,
      ttsVoicesPayload: { voices: [] },
    });
    readPlayer.syncPlayerVoiceOptions();

    // Even with 40 local Spanish voices + 55 local French voices, all online voices appear in both selects
    for (const sel of [targetSel, playerSel]) {
      assert.ok(sel.innerHTML.includes('<optgroup label="Spanish voices (Local)">'));
      assert.ok(sel.innerHTML.includes('<optgroup label="Spanish voices (Online)">'));
      assert.ok(sel.innerHTML.includes('ms-dalia-online'));
      assert.ok(sel.innerHTML.includes('google-es'));
      assert.ok(sel.innerHTML.includes('Google español (es-ES) · Online'));
      assert.ok(sel.innerHTML.includes('google-fr'));
      assert.ok(sel.innerHTML.includes('Google français (fr-FR) · Online'));
    }

    // Toggle "Prefer online browser voices" in Settings -> Online group moves first and player Auto shows Online voice
    preferOnlineToggle.checked = true;
    preferOnlineToggle.dispatchEvent({ type: 'change', target: preferOnlineToggle });
    assert.equal(getPreferOnlineBrowserVoices(), true);
    assert.ok(
      targetSel.innerHTML.indexOf('Spanish voices (Online)')
      < targetSel.innerHTML.indexOf('Spanish voices (Local)'),
    );
    assert.ok(targetSel.innerHTML.includes('Auto (prefer online browser voice)'));
    assert.ok(playerSel.innerHTML.includes('Auto (Microsoft Dalia Online (Natural) · Online)'));
  });

  it('uses a longer startup timeout for online voices (8000ms) than local/default voices (4500ms)', async () => {
    const localVoice = { name: 'Monica', lang: 'es-ES', voiceURI: 'monica-local', localService: true };
    const onlineVoice = { name: 'Google español', lang: 'es-ES', voiceURI: 'google-es', localService: false };

    assert.equal(LOCAL_STARTUP_TIMEOUT_MS, 4500);
    assert.equal(ONLINE_STARTUP_TIMEOUT_MS, 8000);
    assert.equal(startupTimeoutForVoice(onlineVoice), 8000);
    assert.equal(startupTimeoutForVoice(localVoice), 4500);
    assert.equal(startupTimeoutForVoice(null), 4500);
    assert.equal(startupTimeoutForVoice(onlineVoice, 250), 250);

    // Verify speakChunkWebSpeech schedules 8000ms for online voice and 4500ms for local voice
    const scheduled = [];
    const origSetTimeout = globalThis.setTimeout;
    globalThis.setTimeout = (fn, ms, ...args) => {
      scheduled.push(ms);
      return origSetTimeout(fn, ms, ...args);
    };
    try {
      const { synth, state } = createMockSynth([onlineVoice, localVoice]);
      globalThis.window.speechSynthesis = synth;
      setVoiceOverride('target', 'google-es');
      pickVoice();
      state.onSpeak = (u) => {
        origSetTimeout(() => {
          u.onstart?.();
          state.speaking = false;
          u.onend?.();
        }, 5);
      };

      const resOnline = await speakChunkWebSpeech('Hola en línea', 'target', 1.0, () => true);
      assert.equal(resOnline.status, 'ok');
      assert.ok(scheduled.includes(ONLINE_STARTUP_TIMEOUT_MS), `expected ${ONLINE_STARTUP_TIMEOUT_MS}ms timeout, got ${scheduled}`);

      scheduled.length = 0;
      setVoiceOverride('target', 'monica-local');
      pickVoice();
      const resLocal = await speakChunkWebSpeech('Hola local', 'target', 1.0, () => true);
      assert.equal(resLocal.status, 'ok');
      assert.ok(scheduled.includes(LOCAL_STARTUP_TIMEOUT_MS), `expected ${LOCAL_STARTUP_TIMEOUT_MS}ms timeout, got ${scheduled}`);
    } finally {
      globalThis.setTimeout = origSetTimeout;
    }
  });

  it('falls back from a timing-out online voice to a local matching voice when preferOnline is enabled', async () => {
    const onlineVoice = {
      name: 'Microsoft Dalia Online (Natural)',
      lang: 'es-MX',
      voiceURI: 'ms-dalia-online',
      localService: false,
    };
    const localVoice = {
      name: 'Monica',
      lang: 'es-ES',
      voiceURI: 'monica-local',
      localService: true,
    };
    const { synth, state } = createMockSynth([onlineVoice, localVoice]);
    setPreferOnlineBrowserVoices(true);
    globalThis.window.speechSynthesis = synth;
    pickVoice();

    state.onSpeak = (u) => {
      if (u.voice?.voiceURI === 'monica-local') {
        setTimeout(() => {
          u.onstart?.();
          state.speaking = false;
          u.onend?.();
        }, 5);
      }
      // Online voice intentionally stalls without firing onstart -> triggers startup-timeout fallback
    };

    const res = await speakChunkWebSpeech('Buenos días', 'target', 1.0, () => true, {
      startupTimeoutMs: 35,
    });
    assert.equal(res.status, 'ok');
    assert.equal(state.spoken.length, 2);
    assert.equal(state.spoken[0].voice.voiceURI, 'ms-dalia-online');
    assert.equal(state.spoken[1].voice.voiceURI, 'monica-local');
  });
});

describe('Wave 12A: cold-load deferral, ephemeral preview, neural pause/speed/word tracking, & browser neural ONNX', () => {
  it('defers missing-voice toast on cold load until voiceschanged and emits zero toasts when matching voice arrives', async () => {
    const { synth, state } = createMockSynth([]);
    globalThis.window.speechSynthesis = synth;
    pickVoice();
    toasts.length = 0;

    state.onSpeak = (u) => {
      setTimeout(() => {
        u.onstart?.();
        state.speaking = false;
        u.onend?.();
      }, 2);
    };

    speak('Hola mundo', 'target');
    // Immediately after click gesture with empty voices: zero premature toasts
    assert.equal(toasts.length, 0);

    // Voices arrive via voiceschanged with a matching Spanish voice
    state.voices = [{ name: 'Monica', lang: 'es-ES', voiceURI: 'monica', localService: true }];
    synth.dispatchVoicesChanged();
    await new Promise((r) => setTimeout(r, 30));

    assert.equal(toasts.length, 0, 'matching voice arrived via voiceschanged so no missing-voice toast should fire');
  });

  it('keeps Settings browser voice previews ephemeral without mutating localStorage or saved overrides', async () => {
    const esVoiceA = { name: 'Monica', lang: 'es-ES', voiceURI: 'monica-es', localService: true };
    const esVoiceB = { name: 'Paulina', lang: 'es-MX', voiceURI: 'paulina-es', localService: true };
    const { synth, state } = createMockSynth([esVoiceA, esVoiceB]);
    globalThis.window.speechSynthesis = synth;
    setVoiceOverride('target', 'monica-es');
    const beforeStorage = localStorage.getItem('diglot.ttsVoices');

    const targetSel = new FakeEl('select');
    const baseSel = new FakeEl('select');
    const noteEl = new FakeEl('div');
    const testResultEl = new FakeEl('div');
    const testBtn = new FakeEl('button', [], 'Test voice');
    const previewTargetBtn = new FakeEl('button', [], 'Preview');
    const previewBaseBtn = new FakeEl('button', [], 'Preview');

    mockElements.set('#set-tts-target-voice', targetSel);
    mockElements.set('#set-tts-base-voice', baseSel);
    mockElements.set('#settings-tts-voice-note', noteEl);
    mockElements.set('#settings-tts-test-result', testResultEl);
    mockElements.set('#settings-tts-test', testBtn);
    mockElements.set('#settings-tts-preview-target', previewTargetBtn);
    mockElements.set('#settings-tts-preview-base', previewBaseBtn);

    const tts = { provider: 'browser', ready: true, voices: { 'en-es': { target: 'monica-es' } } };
    const section = settingsTts.wireTtsSection({ tts, activePair: EN_ES_PAIR, ttsVoicesPayload: null });
    await new Promise((r) => setTimeout(r, 15));

    // User auditions Paulina without clicking Save
    targetSel.value = 'paulina-es';
    state.onSpeak = (u) => {
      setTimeout(() => {
        u.onstart?.();
        state.speaking = false;
        u.onend?.();
      }, 2);
    };
    previewTargetBtn.click();
    await new Promise((r) => setTimeout(r, 20));

    assert.equal(state.spoken[state.spoken.length - 1].voice.voiceURI, 'paulina-es');
    assert.equal(localStorage.getItem('diglot.ttsVoices'), beforeStorage, 'preview must not mutate localStorage');
    assert.equal(getVoiceOverride('target', 'en-es'), 'monica-es', 'saved override must remain unchanged');
    section.cleanup();
  });

  it('preserves neural Audio across pause/resume, applies live playbackRate without re-fetching, and highlights words on timeupdate', async () => {
    const engine = await import('../../packages/ui/static/js/lib/speech-engine.js');
    const readerMod = await import('../../packages/ui/static/js/lib/speech-reader.js');
    const origFetch = globalThis.fetch;
    const origAudio = globalThis.Audio;
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;

    const fetchCalls = [];
    const audioInstances = [];
    let urlSeq = 0;

    class FakeNeuralAudio {
      constructor(src) {
        this.src = src;
        this.currentTime = 0;
        this.duration = 4.0;
        this.playbackRate = 1.0;
        this.preservesPitch = false;
        this.paused = true;
        this.playCalls = 0;
        this.pauseCalls = 0;
        this.onended = null;
        this.onerror = null;
        this.ontimeupdate = null;
        audioInstances.push(this);
      }

      play() {
        this.paused = false;
        this.playCalls += 1;
        return Promise.resolve();
      }

      pause() {
        this.paused = true;
        this.pauseCalls += 1;
      }
    }

    globalThis.Audio = FakeNeuralAudio;
    URL.createObjectURL = () => `blob:neural-${++urlSeq}`;
    URL.revokeObjectURL = () => {};
    globalThis.fetch = async (url, opts) => {
      fetchCalls.push({ url, body: JSON.parse(opts.body) });
      return { ok: true, blob: async () => new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/mpeg' }) };
    };

    try {
      readerMod.syncTtsConfig({
        provider: 'kokoro',
        ready: true,
        model: 'kokoro',
        base_url: 'http://localhost:8880/v1',
        voices: [{ id: 'ef_dora', name: 'Dora', lang: 'es' }],
      });

      const w1 = new FakeEl('span', ['es', 'w'], 'Hola');
      const w2 = new FakeEl('span', ['es', 'w'], 'mundo');
      const sent = new FakeEl('span', ['sent'], '', [w1, w2]);
      proseSentences = [sent];

      const readPromise = readerMod.readAloud(sent);
      await new Promise((r) => setTimeout(r, 20));

      assert.equal(fetchCalls.length, 1);
      assert.equal(fetchCalls[0].body.speed, 1.0, 'neural fetch must always send fixed 1.0 speed');
      assert.equal(fetchCalls[0].body.lang, 'es');
      assert.equal(audioInstances.length, 1);
      const audio = audioInstances[0];
      assert.equal(audio.preservesPitch, true);

      // Proportional word highlighting on timeupdate
      audio.currentTime = 0.2;
      audio.ontimeupdate?.();
      assert.equal(w1.classList.contains('speaking-word'), true);

      audio.currentTime = 3.2;
      audio.ontimeupdate?.();
      assert.equal(w2.classList.contains('speaking-word'), true);
      assert.equal(w1.classList.contains('speaking-word'), false);

      // Live speed change updates playbackRate in place with zero new fetches
      readerMod.stepReadRate(1);
      assert.equal(fetchCalls.length, 1, 'speed change must not re-fetch neural audio');
      assert.ok(audio.playbackRate > 1.0, `expected playbackRate > 1.0, got ${audio.playbackRate}`);

      // Pause suspends activeAudio in place without destroying it or clearing src
      audio.currentTime = 2.1;
      readerMod.pauseReading();
      assert.equal(readerMod.reader.state, 'paused');
      assert.equal(engine.hasSuspendedAudio(), true);
      assert.equal(audio.paused, true);
      assert.ok(audio.src.startsWith('blob:neural-'));

      // Resume continues the exact same Audio element from 2.1s without re-fetching
      readerMod.resumeReading();
      await new Promise((r) => setTimeout(r, 15));
      assert.equal(readerMod.reader.state, 'playing');
      assert.equal(audio.paused, false);
      assert.equal(audio.currentTime, 2.1);
      assert.equal(audio.playCalls, 2);
      assert.equal(fetchCalls.length, 1);

      // Finish playback cleanly
      audio.onended?.();
      await readPromise;
      assert.equal(readerMod.reader.state, 'idle');

      // prefetchKey includes model and base_url and ignores speed
      const k1 = engine.prefetchKey('hola', 'target', 0.6);
      const k2 = engine.prefetchKey('hola', 'target', 1.5);
      assert.equal(k1, k2, 'prefetchKey must be independent of rateMultiplier');
      assert.ok(k1.includes('http://localhost:8880/v1') && k1.includes('kokoro'));
    } finally {
      readerMod.stopReading();
      readerMod.syncTtsConfig({ provider: 'browser', ready: true });
      globalThis.fetch = origFetch;
      globalThis.Audio = origAudio;
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
    }
  });

  it('supports Browser Neural (Kokoro ONNX) worker lifecycle, progress reporting, synthesis, and cancellation', async () => {
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');
    const progressEvents = [];
    const posted = [];

    neural.setBrowserNeuralWorkerFactory(() => {
      const listeners = new Map();
      const emit = (type, data) => {
        for (const fn of listeners.get(type) || []) fn({ data });
      };
      return {
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, []);
          listeners.get(type).push(fn);
        },
        postMessage(msg) {
          posted.push(msg);
          if (msg.type === 'load') {
            setTimeout(() => emit('message', { type: 'progress', progress: 50, loaded: 43, total: 86, device: 'wasm' }), 5);
            setTimeout(() => emit('message', { type: 'loaded', id: msg.id, model: msg.model, device: 'wasm' }), 15);
          } else if (msg.type === 'synthesize') {
            const wav = new ArrayBuffer(48);
            setTimeout(() => emit('message', { type: 'audio', id: msg.id, wavBuffer: wav, sampleRate: 24000, duration: 0.5 }), 5);
          }
        },
        terminate() {},
      };
    });

    try {
      const res = await neural.preloadBrowserNeuralModel({
        onProgress: (st) => progressEvents.push(st.progress),
      });
      assert.equal(res.device, 'wasm');
      assert.ok(progressEvents.includes(50));
      assert.equal(neural.getBrowserNeuralState().status, 'ready');

      const blob = await neural.synthesizeBrowserNeural('Hola mundo', { lang: 'es' });
      assert.equal(blob.type, 'audio/wav');
      const synthReq = posted.find((m) => m.type === 'synthesize');
      assert.equal(synthReq.voice, 'ef_dora', 'Spanish text should auto-select ef_dora');

      await neural.clearBrowserNeuralCache();
      assert.equal(neural.getBrowserNeuralState().status, 'idle');
      assert.equal(neural.getBrowserNeuralState().cached, false);
    } finally {
      neural.resetBrowserNeuralForTests();
    }
  });

  it('ignores stale remote model/base_url when switching from Kokoro/OpenAI to browser_neural', async () => {
    const engine = await import('../../packages/ui/static/js/lib/speech-engine.js');
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;
    const posted = [];

    neural.setBrowserNeuralWorkerFactory(() => {
      const listeners = new Map();
      const emit = (type, data) => {
        for (const fn of listeners.get(type) || []) fn({ data });
      };
      return {
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, []);
          listeners.get(type).push(fn);
        },
        postMessage(msg) {
          posted.push(msg);
          if (msg.type === 'synthesize') {
            const wav = new ArrayBuffer(48);
            setTimeout(() => emit('message', { type: 'audio', id: msg.id, wavBuffer: wav, sampleRate: 24000, duration: 0.4 }), 2);
          }
        },
        terminate() {},
      };
    });
    URL.createObjectURL = () => 'blob:browser-neural-switch';
    URL.revokeObjectURL = () => {};

    try {
      // Simulate saved Kokoro-FastAPI config, then switch to browser_neural with stale remote model/base_url
      engine.updateTtsConfig({
        provider: 'kokoro',
        ready: true,
        model: 'kokoro',
        base_url: 'http://localhost:8880/v1',
      });
      engine.updateTtsConfig({
        provider: 'browser_neural',
        ready: true,
        model: 'kokoro',
        base_url: 'http://localhost:8880/v1',
      });
      assert.equal(engine.getTtsConfig().model, neural.DEFAULT_BROWSER_NEURAL_MODEL);
      assert.equal(engine.getTtsConfig().base_url, '');

      const url = await engine.fetchTtsAudioUrl('Hola mundo', 'target', 1.0, { slot: 'active', pair: EN_ES_PAIR });
      assert.equal(url, 'blob:browser-neural-switch');
      const synthMsg = posted.find((m) => m.type === 'synthesize');
      assert.ok(synthMsg, 'expected synthesize message to browser neural worker');
      assert.equal(synthMsg.model, neural.DEFAULT_BROWSER_NEURAL_MODEL);

      // Also verify switching from OpenAI clears hidden endpoint inputs in Settings UI
      const baseUrlInput = new FakeEl('input');
      baseUrlInput.value = 'https://api.openai.com/v1';
      const modelInput = new FakeEl('input');
      modelInput.value = 'tts-1';
      const keyInput = new FakeEl('input');
      keyInput.value = 'sk-old';
      const endpointFields = new FakeEl('div');
      const neuralPanel = new FakeEl('div');
      const browserNeuralBtn = new FakeEl('button');
      browserNeuralBtn.dataset = { ttsPreset: 'browser_neural' };
      const targetSel = new FakeEl('select');
      const baseSel = new FakeEl('select');
      const noteEl = new FakeEl('div');
      const testResultEl = new FakeEl('div');
      mockElements.set('#set-tts-base-url', baseUrlInput);
      mockElements.set('#set-tts-model', modelInput);
      mockElements.set('#set-tts-key', keyInput);
      mockElements.set('#settings-tts-endpoint-fields', endpointFields);
      mockElements.set('#settings-tts-browser-neural-panel', neuralPanel);
      mockElements.set('#set-tts-target-voice', targetSel);
      mockElements.set('#set-tts-base-voice', baseSel);
      mockElements.set('#settings-tts-voice-note', noteEl);
      mockElements.set('#settings-tts-test-result', testResultEl);
      mockElements.set('#settings-tts-presets', new FakeEl('div', [], '', [browserNeuralBtn]));
      mockElements.set('#settings-tts-presets [data-tts-preset]', [browserNeuralBtn]);
      mockElements.set('#settings-tts-presets [data-tts-preset="browser_neural"]', browserNeuralBtn);

      const section = settingsTts.wireTtsSection({
        tts: { provider: 'openai', ready: true, base_url: 'https://api.openai.com/v1', model: 'tts-1', voices: {} },
        activePair: EN_ES_PAIR,
        ttsVoicesPayload: null,
      });
      browserNeuralBtn.click();
      assert.equal(baseUrlInput.value, '');
      assert.equal(modelInput.value, '');
      assert.equal(keyInput.value, '');
      section.cleanup();
    } finally {
      engine.updateTtsConfig({ provider: 'browser', ready: true });
      neural.resetBrowserNeuralForTests();
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
    }
  });

  it('phonemizes non-English Kokoro voices with the bundled multilingual eSpeak runtime', async () => {
    const origSelf = globalThis.self;
    const origNavigatorDesc = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
    const workerMessages = [];
    const listeners = new Map();
    globalThis.self = {
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      postMessage(msg) {
        workerMessages.push(msg);
      },
    };
    Object.defineProperty(globalThis, 'navigator', {
      configurable: true,
      value: {},
    });

    const calls = { init: [], setVoice: [], phonemes: [], tokenize: [], genIds: [], generate: [] };
    const mockRuntime = {
      env: { wasmPaths: '' },
      KokoroTTS: {
        async from_pretrained() {
          return {
            async generate(...args) {
              calls.generate.push(args);
              return { audio: new Float32Array([0.1]), sampling_rate: 24000 };
            },
            tokenizer(text, opts) {
              calls.tokenize.push([text, opts]);
              return { input_ids: { dims: [1, 4] } };
            },
            async generate_from_ids(ids, opts) {
              calls.genIds.push([ids, opts]);
              return { audio: new Float32Array([0.1, -0.1]), sampling_rate: 24000 };
            },
          };
        },
      },
    };

    let workerMod;
    try {
      workerMod = await import(`../../packages/ui/static/js/lib/kokoro-worker.js?multilingual=${Date.now()}`);
      workerMod.setKokoroRuntimeLoaderForTests(async () => mockRuntime);
      workerMod.setKokoroPhonemizerLoaderForTests(async () => ({
        async initialize(base) {
          calls.init.push(base);
        },
        async setVoice(lang) {
          calls.setVoice.push(lang);
        },
        getPhonemes(text) {
          calls.phonemes.push(text);
          return [
            { phonemes: 'ˈola', terminator: ',', isSentenceEnd: false },
            { phonemes: 'mˈundo- ðe- βˈoθ', terminator: '.', isSentenceEnd: true },
          ];
        },
      }));
      const onMessage = listeners.get('message')?.[0];
      await onMessage({
        data: {
          type: 'synthesize',
          id: 7,
          text: 'Hola, mundo de voz.',
          voice: 'ef_dora',
          model: 'onnx-community/Kokoro-82M-v1.0-ONNX',
        },
      });

      assert.equal(calls.init.length, 1);
      assert.match(calls.init[0], /\/vendor\/espeak-phonemizer$/);
      assert.deepEqual(calls.setVoice, ['es']);
      assert.deepEqual(calls.phonemes, ['Hola, mundo de voz.']);
      assert.deepEqual(calls.generate, [], 'non-English voices must bypass kokoro-js English-only generate');
      assert.equal(calls.tokenize.length, 1);
      assert.equal(calls.tokenize[0][0], 'ˈola, mˈundo ðe βˈoθ.');
      assert.equal(calls.tokenize[0][1].truncation, true);
      assert.equal(calls.genIds.length, 1);
      assert.equal(calls.genIds[0][1].voice, 'ef_dora');
      assert.ok(workerMessages.some((m) => m.type === 'audio' && m.id === 7));

      await onMessage({
        data: { type: 'synthesize', id: 8, text: 'こんにちは', voice: 'jf_alpha' },
      });
      const unsupported = workerMessages.find((m) => m.type === 'error' && m.id === 8);
      assert.ok(unsupported, 'unsupported voice should produce an error message');
      assert.match(unsupported.error, /does not support voice "jf_alpha" offline/);

      // Mismatched English voice with Spanish utterance language must use Spanish eSpeak phonemizer and Spanish voice
      await onMessage({
        data: {
          type: 'synthesize',
          id: 9,
          text: 'Buenos días.',
          voice: 'af_heart',
          lang: 'es-ES',
          model: 'onnx-community/Kokoro-82M-v1.0-ONNX',
        },
      });
      assert.deepEqual(calls.generate, [], 'Spanish utterance with English voice must not use English generate()');
      assert.equal(calls.genIds.length, 2);
      assert.equal(calls.genIds[1][1].voice, 'ef_dora');
      assert.ok(workerMessages.some((m) => m.type === 'audio' && m.id === 9));

      // Mismatched Spanish voice with English utterance language must use English generate() and English voice
      await onMessage({
        data: {
          type: 'synthesize',
          id: 10,
          text: 'Good morning.',
          voice: 'ef_dora',
          lang: 'en-US',
          model: 'onnx-community/Kokoro-82M-v1.0-ONNX',
        },
      });
      assert.equal(calls.generate.length, 1);
      assert.equal(calls.generate[0][0], 'Good morning.');
      assert.equal(calls.generate[0][1].voice, 'af_heart');
      assert.ok(workerMessages.some((m) => m.type === 'audio' && m.id === 10));

      // Unsupported utterance language with a supported Kokoro voice must return an error instead of mispronouncing
      await onMessage({
        data: { type: 'synthesize', id: 11, text: 'こんにちは', voice: 'af_heart', lang: 'ja' },
      });
      const unsupportedLang = workerMessages.find((m) => m.type === 'error' && m.id === 11);
      assert.ok(unsupportedLang, 'unsupported utterance language must produce an error message');
      assert.match(unsupportedLang.error, /does not support "ja" offline/);
    } finally {
      workerMod?.setKokoroRuntimeLoaderForTests(null);
      workerMod?.setKokoroPhonemizerLoaderForTests(null);
      if (origSelf === undefined) delete globalThis.self;
      else globalThis.self = origSelf;
      if (origNavigatorDesc) Object.defineProperty(globalThis, 'navigator', origNavigatorDesc);
      else delete globalThis.navigator;
    }
  });

  it('rejects unsupported Browser Neural languages before dispatching a worker request', async () => {
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');
    const posted = [];
    neural.setBrowserNeuralWorkerFactory(() => ({
      addEventListener() {},
      postMessage(msg) { posted.push(msg); },
      terminate() {},
    }));
    try {
      assert.equal(neural.defaultKokoroVoiceForLang('ja'), '');
      assert.equal(neural.defaultKokoroVoiceForLang('es'), 'ef_dora');
      assert.equal(neural.KOKORO_BROWSER_VOICES.some((v) => v.id.startsWith('jf_') || v.id.startsWith('zf_')), false);
      await assert.rejects(
        () => neural.synthesizeBrowserNeural('こんにちは', { lang: 'ja' }),
        /does not support ja offline/,
      );
      await assert.rejects(
        () => neural.synthesizeBrowserNeural('hola', { voice: 'jf_alpha' }),
        /does not support jf_alpha offline/,
      );
      await assert.rejects(
        () => neural.synthesizeBrowserNeural('こんにちは', { voice: 'af_heart', lang: 'ja' }),
        /does not support ja offline/,
      );
      assert.equal(posted.length, 0);
    } finally {
      neural.resetBrowserNeuralForTests();
    }
  });

  it('warns and falls back to language-matched Kokoro voice on mismatched voice/lang and passes lang to worker', async () => {
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');
    const diag = await import('../../packages/ui/static/js/lib/diag.js');
    diag.clearRecentErrors();
    const posted = [];
    let workerListeners = {};
    neural.setBrowserNeuralWorkerFactory(() => ({
      addEventListener(type, fn) { workerListeners[type] = fn; },
      postMessage(msg) {
        posted.push(msg);
        if (msg.type === 'synthesize') {
          queueMicrotask(() => {
            workerListeners.message?.({
              data: { type: 'audio', id: msg.id, wavBuffer: new ArrayBuffer(44), sampleRate: 24000, duration: 0.1 },
            });
          });
        }
      },
      terminate() {},
    }));
    try {
      assert.equal(neural.kokoroVoiceLang('af_heart'), 'en');
      assert.equal(neural.kokoroVoiceLang('ef_dora'), 'es');
      assert.equal(neural.kokoroVoiceLang('jf_alpha'), '');
      assert.equal(neural.isKokoroVoiceCompatibleWithLang('ef_dora', 'es-MX'), true);
      assert.equal(neural.isKokoroVoiceCompatibleWithLang('af_heart', 'es'), false);

      await neural.synthesizeBrowserNeural('Hola mundo', { voice: 'af_heart', lang: 'es' });
      assert.equal(posted.length, 1);
      assert.equal(posted[0].voice, 'ef_dora');
      assert.equal(posted[0].lang, 'es');
      assert.ok(
        diag.getRecentErrors().some((e) => e.scope === 'browser-neural-tts' && /language-mismatched/i.test(e.message)),
        'must log warning when falling back from mismatched Kokoro voice',
      );

      await neural.synthesizeBrowserNeural('Hello world', { voice: 'ef_dora', lang: 'en-GB' });
      assert.equal(posted.length, 2);
      assert.equal(posted[1].voice, 'af_heart');
      assert.equal(posted[1].lang, 'en');
    } finally {
      neural.resetBrowserNeuralForTests();
    }
  });

  it('groups neural and remote voices by language and preserves language labels in Read Player', async () => {
    const prevAudio = globalThis.Audio;
    const prevCreate = URL.createObjectURL;
    const prevWorker = globalThis.Worker;
    globalThis.Audio = class FakeAudio {};
    URL.createObjectURL = () => 'blob:fake';
    globalThis.Worker = class FakeWorker {};

    const targetSel = new FakeEl('select');
    targetSel.value = '';
    targetSel.innerHTML = '';
    const baseSel = new FakeEl('select');
    baseSel.value = '';
    baseSel.innerHTML = '';
    mockElements.set('#player-voice', targetSel);
    mockElements.set('#player-base-voice', baseSel);

    try {
      speechBarrel.syncTtsConfig({ provider: 'browser_neural', ready: true });
      readPlayer.syncPlayerVoiceOptions();

      assert.ok(targetSel.innerHTML.includes('<optgroup label="Spanish voices">'));
      assert.ok(targetSel.innerHTML.includes('<optgroup label="Other languages">'));
      assert.ok(
        targetSel.innerHTML.indexOf('<optgroup label="Spanish voices">') < targetSel.innerHTML.indexOf('<optgroup label="Other languages">'),
      );
      assert.ok(targetSel.innerHTML.includes('Kokoro ONNX: Dora (Spanish) (es)'));
      assert.ok(targetSel.innerHTML.includes('Kokoro ONNX: Heart (US English) (en)'));

      assert.ok(baseSel.innerHTML.includes('<optgroup label="English voices">'));
      assert.ok(baseSel.innerHTML.includes('<optgroup label="Other languages">'));
      assert.ok(
        baseSel.innerHTML.indexOf('<optgroup label="English voices">') < baseSel.innerHTML.indexOf('<optgroup label="Other languages">'),
      );

      // Remote provider voices also group by language and include language labels
      speechBarrel.syncTtsConfig({
        provider: 'openedai',
        ready: true,
        voices: [
          { id: 'es-elena', name: 'Elena', lang: 'es-ES' },
          { id: 'en-sam', name: 'Sam', lang: 'en-US' },
        ],
      });
      readPlayer.syncPlayerVoiceOptions();
      assert.ok(targetSel.innerHTML.includes('<optgroup label="Spanish voices">'));
      assert.ok(targetSel.innerHTML.includes('OpenedAI: Elena (es-ES)'));
      assert.ok(targetSel.innerHTML.includes('<optgroup label="Other languages">'));
      assert.ok(targetSel.innerHTML.includes('OpenedAI: Sam (en-US)'));
    } finally {
      speechBarrel.syncTtsConfig({ provider: 'browser', ready: true });
      globalThis.Audio = prevAudio;
      URL.createObjectURL = prevCreate;
      globalThis.Worker = prevWorker;
    }
  });

  it('kokoro-worker coalesces concurrent loads and always uses local WASM q8 even when WebGPU is advertised', async () => {
    const origSelf = globalThis.self;
    const origNavigatorDesc = Object.getOwnPropertyDescriptor(globalThis, 'navigator');

    const workerMessages = [];
    const listeners = new Map();
    globalThis.self = {
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      postMessage(msg) {
        workerMessages.push(msg);
      },
    };
    let adapterRequests = 0;
    Object.defineProperty(globalThis, 'navigator', {
      configurable: true,
      value: {
        gpu: {
          async requestAdapter() {
            adapterRequests += 1;
            await new Promise((r) => setTimeout(r, 15));
            return { name: 'mock-webgpu-adapter' };
          },
        },
      },
    });

    const loadCalls = [];
    const mockEnv = { wasmPaths: '' };
    const mockRuntime = {
      env: mockEnv,
      KokoroTTS: {
        async from_pretrained(modelId, opts) {
          loadCalls.push({ modelId, device: opts.device, dtype: opts.dtype });
          opts.progress_callback?.({ status: 'downloading', file: 'model.onnx', progress: 100, loaded: 10, total: 10 });
          return {
            async generate(text, { voice }) {
              return { audio: new Float32Array([0.1, -0.1, 0.2, -0.2]), sampling_rate: 24000 };
            },
          };
        },
      },
    };

    let workerMod;
    try {
      workerMod = await import(`../../packages/ui/static/js/lib/kokoro-worker.js?test=${Date.now()}`);
      workerMod.setKokoroRuntimeLoaderForTests(async () => mockRuntime);
      const onMessage = listeners.get('message')?.[0];
      assert.equal(typeof onMessage, 'function', 'worker must register message listener');

      // Post active synthesize and immediate prefetch concurrently while a WebGPU adapter is advertised
      const p1 = onMessage({
        data: {
          type: 'synthesize',
          id: 1,
          text: 'Primera oración',
          voice: 'ef_dora',
          model: 'onnx-community/Kokoro-82M-v1.0-ONNX',
        },
      });
      const p2 = onMessage({
        data: {
          type: 'synthesize',
          id: 2,
          text: 'Segunda oración',
          voice: 'ef_dora',
          model: 'onnx-community/Kokoro-82M-v1.0-ONNX',
        },
      });
      await Promise.all([p1, p2]);

      assert.equal(adapterRequests, 0, 'worker must not probe WebGPU when pinned to local WASM');
      assert.deepEqual(
        loadCalls,
        [
          { modelId: 'onnx-community/Kokoro-82M-v1.0-ONNX', device: 'wasm', dtype: 'q8' },
        ],
        'must coalesce concurrent loads and always load with wasm/q8',
      );
      assert.match(mockEnv.wasmPaths, /\/vendor\/kokoro\/$/, 'worker must point ONNX wasmPaths at local vendor directory');
      const errors = workerMessages.filter((m) => m.type === 'error');
      assert.equal(errors.length, 0, `unexpected worker errors: ${JSON.stringify(errors)}`);
      const progressMsgs = workerMessages.filter((m) => m.type === 'progress');
      assert.ok(progressMsgs.length > 0, 'worker should report progress while loading');
      for (const msg of progressMsgs) {
        assert.equal(msg.device, 'wasm', `progress message must report wasm device: ${JSON.stringify(msg)}`);
      }
      const audios = workerMessages.filter((m) => m.type === 'audio');
      assert.deepEqual(audios.map((m) => m.id).sort(), [1, 2]);
      const readyMsg = workerMessages.find((m) => m.type === 'ready');
      assert.equal(readyMsg?.device, 'wasm');
      await onMessage({ data: { type: 'load', id: 3, model: 'onnx-community/Kokoro-82M-v1.0-ONNX' } });
      const loadedMsg = workerMessages.find((m) => m.type === 'loaded' && m.id === 3);
      assert.equal(loadedMsg?.device, 'wasm');
      assert.equal(loadCalls.length, 1, 'cached load must not re-run from_pretrained');
    } finally {
      workerMod?.setKokoroRuntimeLoaderForTests(null);
      if (origSelf === undefined) delete globalThis.self;
      else globalThis.self = origSelf;
      if (origNavigatorDesc) Object.defineProperty(globalThis, 'navigator', origNavigatorDesc);
      else delete globalThis.navigator;
    }
  });
});

describe('Wave 12B: audio live regions, aria-pressed, and reduced-motion scroll', () => {
  it('toggles #btn-read-aloud aria-pressed and keeps #player-pos silent during playback while announcing pause, stop, and paused step', async () => {
    const { syncTtsConfig, pauseReading, stopReading, stepReading, readAloud, reader } = await import('../../packages/ui/static/js/lib/speech.js');
    const { syncPlayerUi } = readPlayer;
    syncTtsConfig({ provider: 'browser', ready: false });

    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;

    const makeClassList = () => {
      const s = new Set();
      return {
        add: (...c) => c.forEach((x) => s.add(x)),
        remove: (...c) => c.forEach((x) => s.delete(x)),
        toggle: (c, f) => (f === undefined ? (s.has(c) ? (s.delete(c), false) : (s.add(c), true)) : (f ? (s.add(c), true) : (s.delete(c), false))),
        contains: (c) => s.has(c),
      };
    };

    const makeEl = (id) => {
      const attrs = new Map();
      return {
        id,
        hidden: false,
        disabled: false,
        textContent: '',
        classList: makeClassList(),
        dataset: {},
        setAttribute: (k, v) => attrs.set(k, String(v)),
        getAttribute: (k) => attrs.get(k) ?? null,
        scrollIntoViewCalls: [],
        scrollIntoView(opts) { this.scrollIntoViewCalls.push(opts); },
      };
    };

    const headerBtn = makeEl('btn-read-aloud');
    const playerBar = makeEl('read-player');
    const posEl = makeEl('player-pos');
    const livePolite = makeEl('live-polite');
    const liveAssertive = makeEl('live-assertive');

    const makeTargetRun = (text) => ({
      nodeType: 1,
      classList: makeClassList(['es']),
      textContent: text,
      childNodes: [{ nodeType: 3, textContent: text }],
      querySelectorAll: () => [],
      cloneNode() { return { textContent: text, querySelectorAll: () => [] }; },
    });
    const sent1 = makeEl('s1');
    sent1.children = [makeTargetRun('Hola mundo.')];
    sent1.childNodes = sent1.children;
    const sent2 = makeEl('s2');
    sent2.children = [makeTargetRun('Adiós mundo.')];
    sent2.childNodes = sent2.children;

    globalThis.document = {
      body: { classList: makeClassList(), appendChild: () => {} },
      getElementById: (id) => ({ 'live-polite': livePolite, 'live-assertive': liveAssertive }[id] || null),
      createElement: () => makeEl('tmp'),
      querySelector: (sel) => ({
        '#btn-read-aloud': headerBtn,
        '#read-player': playerBar,
        '#player-pos': posEl,
      }[sel] || null),
      querySelectorAll: (sel) => (sel === '#prose .sent' ? [sent1, sent2] : []),
    };

    const utterances = [];
    globalThis.window = {
      matchMedia: () => ({ matches: true }),
      speechSynthesis: {
        speaking: false,
        pending: false,
        getVoices: () => [{ name: 'Monica', lang: 'es-ES', localService: true }],
        cancel: () => {},
        speak: (u) => {
          utterances.push(u);
          setTimeout(() => u.onstart?.(), 0);
        },
      },
    };
    const prevUtterance = globalThis.SpeechSynthesisUtterance;
    globalThis.SpeechSynthesisUtterance = class {
      constructor(text) { this.text = text; }
    };

    try {
      // Idle -> aria-pressed="false"
      stopReading({ announceStatus: false });
      syncPlayerUi();
      assert.equal(headerBtn.getAttribute('aria-pressed'), 'false');

      // Start playing -> aria-pressed="true", #player-pos updates visually, no live-polite chatter, reduced-motion scroll='auto'
      livePolite.textContent = '';
      readAloud(sent1);
      await new Promise((r) => setTimeout(r, 40));
      assert.equal(headerBtn.getAttribute('aria-pressed'), 'true');
      assert.equal(posEl.textContent, '1 / 2');
      assert.equal(livePolite.textContent, '', 'Playback start/position update must not announce into #live-polite');
      assert.equal(sent1.scrollIntoViewCalls[0]?.behavior, 'auto', 'prefers-reduced-motion: reduce must downgrade smooth scroll to auto');

      // Explicit pause -> aria-pressed="false" and polite announcement
      pauseReading();
      await new Promise((r) => setTimeout(r, 40));
      assert.equal(headerBtn.getAttribute('aria-pressed'), 'false');
      assert.match(livePolite.textContent, /paused/i);

      // Paused step -> announces new sentence position and respects reduced motion
      livePolite.textContent = '';
      stepReading(1);
      await new Promise((r) => setTimeout(r, 40));
      assert.equal(posEl.textContent, '2 / 2');
      assert.match(livePolite.textContent, /Sentence 2 of 2/);
      assert.equal(sent2.scrollIntoViewCalls[0]?.behavior, 'auto');

      // Explicit stop -> announces stopped
      livePolite.textContent = '';
      stopReading();
      await new Promise((r) => setTimeout(r, 40));
      assert.match(livePolite.textContent, /stopped/i);
      assert.equal(reader.state, 'idle');
    } finally {
      stopReading({ announceStatus: false });
      globalThis.SpeechSynthesisUtterance = prevUtterance;
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });

  it('scrollIntoViewRespectingMotion preserves smooth when matchMedia is absent or not reduced, and uses auto when reduced', async () => {
    const { scrollIntoViewRespectingMotion } = await import('../../packages/ui/static/js/lib/dom.js');
    const prevWin = globalThis.window;
    const calls = [];
    const el = { scrollIntoView: (opts) => calls.push(opts) };

    try {
      globalThis.window = {};
      scrollIntoViewRespectingMotion(el, { behavior: 'smooth', block: 'start' });
      assert.deepEqual(calls.at(-1), { behavior: 'smooth', block: 'start' });

      globalThis.window = { matchMedia: () => ({ matches: false }) };
      scrollIntoViewRespectingMotion(el, { behavior: 'smooth', block: 'center' });
      assert.deepEqual(calls.at(-1), { behavior: 'smooth', block: 'center' });

      globalThis.window = { matchMedia: () => ({ matches: true }) };
      scrollIntoViewRespectingMotion(el, { behavior: 'smooth', block: 'center' });
      assert.deepEqual(calls.at(-1), { behavior: 'auto', block: 'center' });
    } finally {
      globalThis.window = prevWin;
    }
  });

  it('routes Settings TTS test result through single-channel announce() without redundant inline role="status"', async () => {
    const { ttsSectionHtml, wireTtsSection } = await import('../../packages/ui/static/js/modals/settings-tts.js');
    const html = ttsSectionHtml({ provider: 'browser', cache: { files: 0, bytes: 0 } }, { voices: [] });
    assert.ok(
      html.includes('id="settings-tts-test-result" class="settings-test-result" hidden'),
      '#settings-tts-test-result must not carry inline role="status" or aria-live="polite"',
    );

    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevUtterance = globalThis.SpeechSynthesisUtterance;

    const livePolite = { id: 'live-polite', textContent: '' };
    const liveAssertive = { id: 'live-assertive', textContent: '' };
    const testResult = { id: 'settings-tts-test-result', hidden: true, className: '', textContent: '' };
    const listeners = new Map();
    const makeBtn = (id) => ({
      id,
      textContent: 'Test voice',
      addEventListener: (t, fn) => listeners.set(`${id}:${t}`, fn),
    });
    const testBtn = makeBtn('settings-tts-test');

    globalThis.document = {
      body: { appendChild: () => {}, classList: { contains: () => false, toggle: () => {} } },
      getElementById: (id) => ({ 'live-polite': livePolite, 'live-assertive': liveAssertive }[id] || null),
      createElement: () => ({ setAttribute: () => {}, appendChild: () => {} }),
      querySelector: (sel) => ({
        '#settings-tts-test': testBtn,
        '#settings-tts-test-result': testResult,
        '#set-tts-target-voice': { value: '', innerHTML: '', dataset: {} },
        '#set-tts-base-voice': { value: '', innerHTML: '', dataset: {} },
      }[sel] || null),
      querySelectorAll: () => [],
    };

    const spoken = [];
    globalThis.SpeechSynthesisUtterance = class {
      constructor(text) { this.text = text; }
    };
    globalThis.window = {
      speechSynthesis: {
        speaking: false,
        pending: false,
        getVoices: () => [{ name: 'Monica', lang: 'es-ES', localService: true }],
        cancel: () => {},
        speak: (u) => { spoken.push(u); },
      },
    };

    try {
      wireTtsSection({ tts: { provider: 'browser' }, ttsVoicesPayload: { voices: [] } });
      await listeners.get('settings-tts-test:click')?.();
      assert.equal(spoken.length, 1);
      const utt = spoken[0];

      // onStart updates text visually but must NOT announce
      utt.onstart?.();
      await new Promise((r) => setTimeout(r, 40));
      assert.match(testResult.textContent, /Playing/);
      assert.equal(livePolite.textContent, '', 'onStart must remain silent in #live-polite');

      // onEnd updates #settings-tts-test-result and announces politely via #live-polite
      utt.onend?.();
      await new Promise((r) => setTimeout(r, 40));
      assert.match(testResult.textContent, /Played/);
      assert.match(livePolite.textContent, /Played/, 'onEnd must announce politely via #live-polite');

      // Trigger another preview and fire onError (plus retry utterance onError) -> assertive announcement
      await listeners.get('settings-tts-test:click')?.();
      const utt2 = spoken[1];
      utt2.onerror?.({ error: 'synthesis-failed' });
      await new Promise((r) => setTimeout(r, 40));
      if (spoken[2]) {
        spoken[2].onerror?.({ error: 'synthesis-failed' });
        await new Promise((r) => setTimeout(r, 40));
      }
      assert.ok(liveAssertive.textContent.length > 0, 'onError must announce assertively');
    } finally {
      globalThis.SpeechSynthesisUtterance = prevUtterance;
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });

  it('announces Check connection and Refresh voices results politely on success and assertively on error', async () => {
    const { wireTtsSection } = await import('../../packages/ui/static/js/modals/settings-tts.js');

    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const livePolite = { id: 'live-polite', textContent: '' };
    const liveAssertive = { id: 'live-assertive', textContent: '' };
    const testResult = { id: 'settings-tts-test-result', hidden: true, className: '', textContent: '' };
    const listeners = new Map();
    const makeBtn = (id, label) => ({
      id,
      disabled: false,
      textContent: label,
      addEventListener: (t, fn) => listeners.set(`${id}:${t}`, fn),
    });
    const checkConnBtn = makeBtn('settings-tts-check-connection', 'Check connection');
    const refreshVoicesBtn = makeBtn('settings-tts-refresh-voices', 'Refresh voices');
    const targetSel = { value: '', innerHTML: '', dataset: {}, isConnected: true };
    const baseSel = { value: '', innerHTML: '', dataset: {}, isConnected: true };
    const baseUrlInput = { value: 'http://127.0.0.1:8880' };

    globalThis.document = {
      body: { appendChild: () => {}, classList: { contains: () => false, toggle: () => {} } },
      getElementById: (id) => ({ 'live-polite': livePolite, 'live-assertive': liveAssertive }[id] || null),
      createElement: () => ({ setAttribute: () => {}, appendChild: () => {} }),
      querySelector: (sel) => ({
        '#settings-tts-check-connection': checkConnBtn,
        '#settings-tts-refresh-voices': refreshVoicesBtn,
        '#settings-tts-test-result': testResult,
        '#set-tts-target-voice': targetSel,
        '#set-tts-base-voice': baseSel,
        '#set-tts-base-url': baseUrlInput,
      }[sel] || null),
      querySelectorAll: () => [],
    };

    try {
      // 1. Check connection (remote provider): success -> polite, failure -> assertive
      let mockPayload = {
        provider: 'kokoro_local',
        reachable: true,
        latency_ms: 42,
        voices: [{ id: 'ef_dora', name: 'Dora', lang: 'es' }],
      };
      globalThis.fetch = async () => ({
        ok: true,
        status: 200,
        headers: { get: () => 'application/json' },
        json: async () => mockPayload,
        text: async () => JSON.stringify(mockPayload),
      });

      wireTtsSection({
        tts: { provider: 'kokoro_local', base_url: 'http://127.0.0.1:8880' },
        ttsVoicesPayload: { voices: [] },
      });

      livePolite.textContent = '';
      liveAssertive.textContent = '';
      await listeners.get('settings-tts-check-connection:click')?.();
      await new Promise((r) => setTimeout(r, 40));
      assert.equal(testResult.className, 'settings-test-result ok');
      assert.match(testResult.textContent, /Connected in 42 ms \(1 voices\)/);
      assert.match(livePolite.textContent, /Connected in 42 ms \(1 voices\)/, 'Check connection success announces politely via #live-polite');
      assert.equal(liveAssertive.textContent, '');

      mockPayload = {
        provider: 'kokoro_local',
        reachable: false,
        error: 'Connection refused',
        voices: [],
      };
      livePolite.textContent = '';
      liveAssertive.textContent = '';
      await listeners.get('settings-tts-check-connection:click')?.();
      await new Promise((r) => setTimeout(r, 40));
      assert.equal(testResult.className, 'settings-test-result err');
      assert.match(testResult.textContent, /Connection refused/);
      assert.match(liveAssertive.textContent, /Connection refused/);
      assert.equal(livePolite.textContent, '');

      // 2. Refresh voices (browser provider): found voices -> polite, 0 voices -> assertive
      listeners.clear();
      let browserVoices = [{ name: 'Monica', lang: 'es-ES', localService: true }];
      globalThis.window = {
        speechSynthesis: {
          speaking: false,
          pending: false,
          getVoices: () => browserVoices,
          cancel: () => {},
          addEventListener: () => {},
          removeEventListener: () => {},
        },
      };

      wireTtsSection({
        tts: { provider: 'browser' },
        ttsVoicesPayload: { voices: [] },
      });

      livePolite.textContent = '';
      liveAssertive.textContent = '';
      await listeners.get('settings-tts-refresh-voices:click')?.();
      await new Promise((r) => setTimeout(r, 40));
      assert.equal(testResult.className, 'settings-test-result ok');
      assert.match(testResult.textContent, /Found 1 browser voice\./);
      assert.match(livePolite.textContent, /Found 1 browser voice\./, 'Refresh voices success announces politely via #live-polite');
      assert.equal(liveAssertive.textContent, '');

      browserVoices = [];
      globalThis.window = {};
      livePolite.textContent = '';
      liveAssertive.textContent = '';
      await listeners.get('settings-tts-refresh-voices:click')?.();
      await new Promise((r) => setTimeout(r, 40));
      assert.equal(testResult.className, 'settings-test-result err');
      assert.match(testResult.textContent, /0 Web Speech voices/);
      assert.match(liveAssertive.textContent, /0 Web Speech voices/);
      assert.equal(livePolite.textContent, '');
    } finally {
      globalThis.fetch = prevFetch;
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });
});

describe('Wave 15B: Kokoro local bundling, moduleUrl rejection, single-flight queue, and deferred prefetch', () => {
  it('rejects https://, http://, and data: moduleUrl overrides in kokoro-worker and never imports external CDN URLs', async () => {
    const origSelf = globalThis.self;
    const origNavigatorDesc = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
    const workerMessages = [];
    const listeners = new Map();
    const interceptedExternalUrls = [];
    const resolvedVendorUrls = [];

    // Confirm vendored local assets exist on disk
    const vendorDir = path.join(ROOT, 'packages/ui/static/vendor/kokoro');
    assert.equal(fs.existsSync(path.join(vendorDir, 'index.js')), true, 'vendored kokoro index.js must exist');
    assert.equal(
      fs.existsSync(path.join(vendorDir, 'ort-wasm-simd-threaded.jsep.mjs')),
      true,
      'vendored ort-wasm .mjs must exist',
    );
    assert.equal(
      fs.existsSync(path.join(vendorDir, 'ort-wasm-simd-threaded.jsep.wasm')),
      true,
      'vendored ort-wasm .wasm must exist',
    );

    globalThis.self = {
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      postMessage(msg) {
        workerMessages.push(msg);
      },
    };
    Object.defineProperty(globalThis, 'navigator', {
      configurable: true,
      value: {},
    });

    const hook = registerHooks({
      resolve(specifier, context, nextResolve) {
        if (specifier.startsWith('https://') || specifier.startsWith('http://') || specifier.startsWith('data:')) {
          interceptedExternalUrls.push(specifier);
          throw new Error(`Blocked external import: ${specifier}`);
        }
        if (specifier.endsWith('/vendor/kokoro/index.js')) {
          resolvedVendorUrls.push(specifier);
          return { url: 'kokoro-local-stub://index.js', shortCircuit: true };
        }
        return nextResolve(specifier, context);
      },
      load(url, context, nextLoad) {
        if (url === 'kokoro-local-stub://index.js') {
          return {
            format: 'module',
            shortCircuit: true,
            source: `
              export const env = { wasmPaths: '' };
              export const KokoroTTS = {
                async from_pretrained() {
                  return {
                    async generate() {
                      return { audio: new Float32Array([0.1, -0.1]), sampling_rate: 24000 };
                    },
                  };
                },
              };
            `,
          };
        }
        return nextLoad(url, context);
      },
    });

    try {
      await import(`../../packages/ui/static/js/lib/kokoro-worker.js?wave15b=${Date.now()}`);
      const onMessage = listeners.get('message')?.[0];
      assert.equal(typeof onMessage, 'function');

      // Default load resolves local vendor bundle and never hits CDN
      await onMessage({ data: { type: 'load', id: 1 } });
      assert.equal(interceptedExternalUrls.length, 0, 'default load must never import http/https/data URLs');
      assert.equal(resolvedVendorUrls.length, 1, 'default load must import local vendor/kokoro/index.js');
      assert.ok(
        workerMessages.some((m) => m.type === 'loaded' && m.id === 1),
        'default load should succeed via local vendor bundle',
      );

      // Malicious moduleUrl overrides on load & synthesize must be rejected without calling import()
      const maliciousUrls = [
        'https://cdn.jsdelivr.net/npm/kokoro-js@1.2.1/+esm',
        'http://127.0.0.1:9999/evil.js',
        'data:text/javascript;base64,ZXhwb3J0IGNvbnN0IEtva29yb1RUUyA9IHt9Ow==',
      ];
      let nextId = 10;
      for (const badUrl of maliciousUrls) {
        const loadId = nextId++;
        await onMessage({ data: { type: 'load', id: loadId, model: 'canary', moduleUrl: badUrl } });
        const loadErr = workerMessages.find((m) => m.type === 'error' && m.id === loadId);
        assert.ok(loadErr, `load must reject moduleUrl=${badUrl}`);
        assert.match(loadErr.error, /not permitted/i);

        const synthId = nextId++;
        await onMessage({
          data: { type: 'synthesize', id: synthId, text: 'hola', voice: 'ef_dora', moduleUrl: badUrl },
        });
        const synthErr = workerMessages.find((m) => m.type === 'error' && m.id === synthId);
        assert.ok(synthErr, `synthesize must reject moduleUrl=${badUrl}`);
        assert.match(synthErr.error, /not permitted/i);
      }
      assert.equal(interceptedExternalUrls.length, 0, 'rejected moduleUrl overrides must never reach import()');
    } finally {
      hook.deregister();
      if (origSelf === undefined) delete globalThis.self;
      else globalThis.self = origSelf;
      if (origNavigatorDesc) Object.defineProperty(globalThis, 'navigator', origNavigatorDesc);
      else delete globalThis.navigator;
    }
  });

  it('drops aborted queued synthesizeBrowserNeural calls with zero postMessage calls and resolves active request', async () => {
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');
    const posted = [];
    const inflight = [];

    neural.setBrowserNeuralWorkerFactory(() => {
      const listeners = new Map();
      const emit = (type, data) => {
        for (const fn of listeners.get(type) || []) fn({ data });
      };
      return {
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, []);
          listeners.get(type).push(fn);
        },
        postMessage(msg) {
          posted.push(msg);
          if (msg.type === 'synthesize') {
            inflight.push({
              msg,
              finish: () => emit('message', {
                type: 'audio',
                id: msg.id,
                wavBuffer: new ArrayBuffer(64),
                sampleRate: 24000,
                duration: 0.2,
              }),
            });
          }
        },
        terminate() {},
      };
    });

    try {
      const c0 = new AbortController();
      const p0 = neural.synthesizeBrowserNeural('Sentence 0', { lang: 'es', signal: c0.signal, priority: 'active' });
      assert.equal(posted.length, 1, 'first active request dispatches immediately');

      // Enqueue 5 intermediate requests and abort them before Sentence 0 finishes
      const abortedControllers = [];
      const abortedPromises = [];
      for (let i = 1; i <= 5; i += 1) {
        const ctrl = new AbortController();
        abortedControllers.push(ctrl);
        abortedPromises.push(
          neural.synthesizeBrowserNeural(`Sentence ${i}`, { lang: 'es', signal: ctrl.signal, priority: 'active' }),
        );
      }
      const cFinal = new AbortController();
      const pFinal = neural.synthesizeBrowserNeural('Sentence final', {
        lang: 'es',
        signal: cFinal.signal,
        priority: 'active',
      });

      // Abort the in-flight request and all 5 queued intermediate requests
      c0.abort();
      for (const ctrl of abortedControllers) ctrl.abort();

      await assert.rejects(p0, (err) => err?.name === 'AbortError');
      for (const p of abortedPromises) {
        await assert.rejects(p, (err) => err?.name === 'AbortError');
      }

      // Single-flight: worker still only received Sentence 0 plus its cancel_synthesize
      const synthMsgsBefore = posted.filter((m) => m.type === 'synthesize');
      const cancelMsgs = posted.filter((m) => m.type === 'cancel_synthesize');
      assert.deepEqual(synthMsgsBefore.map((m) => m.text), ['Sentence 0']);
      assert.deepEqual(cancelMsgs, [{ type: 'cancel_synthesize', id: synthMsgsBefore[0].id }]);

      // Complete Sentence 0 in worker -> abandoned reply discarded, Sentence final dispatches next
      inflight.shift().finish();
      assert.deepEqual(
        posted.filter((m) => m.type === 'synthesize').map((m) => m.text),
        ['Sentence 0', 'Sentence final'],
        'aborted queued entries must never be posted to worker',
      );

      inflight.shift().finish();
      const finalBlob = await pFinal;
      assert.equal(finalBlob.type, 'audio/wav');
    } finally {
      neural.resetBrowserNeuralForTests();
    }
  });

  it('preempts queued prefetch requests when an active synthesis request is queued', async () => {
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');
    const posted = [];
    const inflight = [];

    neural.setBrowserNeuralWorkerFactory(() => {
      const listeners = new Map();
      const emit = (type, data) => {
        for (const fn of listeners.get(type) || []) fn({ data });
      };
      return {
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, []);
          listeners.get(type).push(fn);
        },
        postMessage(msg) {
          posted.push(msg);
          if (msg.type === 'synthesize') {
            inflight.push({
              msg,
              finish: () => emit('message', {
                type: 'audio',
                id: msg.id,
                wavBuffer: new ArrayBuffer(48),
                sampleRate: 24000,
                duration: 0.1,
              }),
            });
          }
        },
        terminate() {},
      };
    });

    try {
      const pFirst = neural.synthesizeBrowserNeural('First', { lang: 'es', priority: 'active' });
      const pPrefetch = neural.synthesizeBrowserNeural('Prefetch next', { lang: 'es', priority: 'prefetch' });
      const pActive = neural.synthesizeBrowserNeural('Active jump', { lang: 'es', priority: 'active' });

      assert.deepEqual(posted.map((m) => m.text), ['First']);

      inflight.shift().finish();
      await pFirst;
      assert.deepEqual(
        posted.map((m) => m.text),
        ['First', 'Active jump'],
        'active request must dispatch ahead of queued prefetch request',
      );

      inflight.shift().finish();
      await pActive;
      assert.deepEqual(posted.map((m) => m.text), ['First', 'Active jump', 'Prefetch next']);

      inflight.shift().finish();
      await pPrefetch;
    } finally {
      neural.resetBrowserNeuralForTests();
    }
  });

  it('rejects both in-flight and queued requests cleanly on cancelBrowserNeuralDownload and worker errors', async () => {
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');
    let emitError = null;
    let terminatedCount = 0;

    neural.setBrowserNeuralWorkerFactory(() => {
      const listeners = new Map();
      emitError = (message) => {
        for (const fn of listeners.get('error') || []) fn({ message });
      };
      return {
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, []);
          listeners.get(type).push(fn);
        },
        postMessage() {},
        terminate() { terminatedCount += 1; },
      };
    });

    try {
      // 1. cancelBrowserNeuralDownload rejects both in-flight and queued requests with AbortError
      const pInflight = neural.synthesizeBrowserNeural('In-flight 1', { lang: 'es' });
      const pQueued = neural.synthesizeBrowserNeural('Queued 1', { lang: 'es', priority: 'prefetch' });
      neural.cancelBrowserNeuralDownload();
      await assert.rejects(pInflight, (err) => err?.name === 'AbortError');
      await assert.rejects(pQueued, (err) => err?.name === 'AbortError');
      assert.equal(terminatedCount, 1);

      // 2. Worker error rejects both in-flight and queued requests with Error
      const pInflight2 = neural.synthesizeBrowserNeural('In-flight 2', { lang: 'es' });
      const pQueued2 = neural.synthesizeBrowserNeural('Queued 2', { lang: 'es', priority: 'prefetch' });
      emitError('WASM runtime crashed');
      await assert.rejects(pInflight2, /WASM runtime crashed/);
      await assert.rejects(pQueued2, /WASM runtime crashed/);
      assert.equal(terminatedCount, 2);
      assert.equal(neural.getBrowserNeuralState().status, 'error');
    } finally {
      neural.resetBrowserNeuralForTests();
    }
  });

  it('defers prefetchNextRun in readAloud until active synthesis resolves and caches next sentence during playback', async () => {
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');
    const readerMod = await import('../../packages/ui/static/js/lib/speech-reader.js');
    const engine = await import('../../packages/ui/static/js/lib/speech-engine.js');

    const origAudio = globalThis.Audio;
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;

    const posted = [];
    const inflight = [];
    const audios = [];
    let blobSeq = 0;

    neural.setBrowserNeuralWorkerFactory(() => {
      const listeners = new Map();
      const emit = (type, data) => {
        for (const fn of listeners.get(type) || []) fn({ data });
      };
      return {
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, []);
          listeners.get(type).push(fn);
        },
        postMessage(msg) {
          posted.push(msg);
          if (msg.type === 'synthesize') {
            inflight.push({
              msg,
              finish: () => emit('message', {
                type: 'audio',
                id: msg.id,
                wavBuffer: new ArrayBuffer(64),
                sampleRate: 24000,
                duration: 0.5,
              }),
            });
          }
        },
        terminate() {},
      };
    });

    globalThis.Audio = class FakeAudio {
      constructor(src) {
        this.src = src;
        this.paused = true;
        this.playbackRate = 1.0;
        audios.push(this);
      }
      play() {
        this.paused = false;
        return Promise.resolve();
      }
      pause() {
        this.paused = true;
      }
    };
    URL.createObjectURL = () => `blob:wave15b-${++blobSeq}`;
    URL.revokeObjectURL = () => {};

    const s1 = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'Primera frase.')]);
    const s2 = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'Segunda frase.')]);
    const prevProseSentences = proseSentences;
    proseSentences = [s1, s2];

    try {
      engine.setSpeechPair(EN_ES_PAIR);
      readerMod.syncTtsConfig({ provider: 'browser_neural', ready: true });

      const readPromise = readerMod.readAloud(s1);
      await new Promise((r) => setTimeout(r, 15));

      // Before active synthesis resolves, ONLY sentence 1 should be requested (no prefetch yet)
      assert.deepEqual(
        posted.map((m) => m.text),
        ['Primera frase.'],
        'prefetchNextRun must not compete with active synthesis before active URL resolves',
      );
      assert.equal(audios.length, 0);

      // Resolve sentence 1 -> audio starts playing AND prefetch for sentence 2 starts during playback
      inflight.shift().finish();
      await new Promise((r) => setTimeout(r, 15));
      assert.equal(audios.length, 1, 'sentence 1 should begin playing');
      assert.deepEqual(
        posted.map((m) => m.text),
        ['Primera frase.', 'Segunda frase.'],
        'prefetchNextRun should start after active synthesis resolves while audio plays',
      );

      // Complete prefetch for sentence 2 while sentence 1 is still playing
      inflight.shift().finish();
      await new Promise((r) => setTimeout(r, 15));

      // Finish sentence 1 playback -> sentence 2 plays from cache with zero additional synthesize calls
      audios[0].onended?.();
      await new Promise((r) => setTimeout(r, 160));
      assert.equal(audios.length, 2, 'sentence 2 should play from prefetch cache');
      assert.equal(posted.length, 2, 'sentence 2 must reuse cached audio without re-synthesizing');

      audios[1].onended?.();
      await readPromise;
      assert.equal(readerMod.reader.state, 'idle');
    } finally {
      proseSentences = prevProseSentences;
      readerMod.stopReading({ announceStatus: false });
      readerMod.syncTtsConfig({ provider: 'browser', ready: true });
      neural.resetBrowserNeuralForTests();
      globalThis.Audio = origAudio;
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
    }
  });
});

describe('Wave 16A: neural TTS ARIA, focus handoff, serialized preview audio, toast placement, and voice dropdown perf', () => {
  it('renders labeled progressbar and polite status live regions in ttsSectionHtml', () => {
    const html = settingsTts.ttsSectionHtml(
      { provider: 'browser_neural', cache: { files: 0, bytes: 0 } },
      { voices: [] },
    );
    assert.ok(
      html.includes('id="settings-tts-neural-status" role="status" aria-live="polite"'),
      '#settings-tts-neural-status must have role="status" aria-live="polite"',
    );
    assert.ok(
      html.includes('role="progressbar" aria-label="Kokoro model download progress"'),
      'Kokoro progressbar must have aria-label="Kokoro model download progress"',
    );
    assert.ok(
      html.includes('id="settings-tts-test-result" class="settings-test-result" hidden'),
      '#settings-tts-test-result must rely on single-channel announce() without inline role="status"',
    );
  });

  it('preserves keyboard focus across Kokoro button and panel transitions without stealing unrelated focus', async () => {
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevWorker = globalThis.Worker;
    const prevWasm = globalThis.WebAssembly;

    const focusLog = [];
    const makeFocusEl = (id, { hidden = false } = {}) => {
      const listeners = new Map();
      const el = {
        id,
        hidden,
        disabled: false,
        textContent: id,
        dataset: {},
        style: {},
        attrs: new Map(),
        classList: { toggle: () => {}, add: () => {}, remove: () => {}, contains: () => false },
        setAttribute(k, v) { this.attrs.set(k, String(v)); },
        getAttribute(k) { return this.attrs.get(k) ?? null; },
        addEventListener(type, fn) { listeners.set(type, fn); },
        click() { return listeners.get('click')?.(); },
        focus() {
          focusLog.push(id);
          globalThis.document.activeElement = el;
        },
        contains(node) { return node === el; },
      };
      return el;
    };

    const dlBtn = makeFocusEl('settings-tts-neural-download', { hidden: false });
    const cancelBtn = makeFocusEl('settings-tts-neural-cancel', { hidden: true });
    const clearBtn = makeFocusEl('settings-tts-neural-clear', { hidden: true });
    const fallbackBtn = makeFocusEl('settings-tts-neural-fallback', { hidden: true });
    const browserPresetBtn = makeFocusEl('preset-browser', { hidden: false });
    browserPresetBtn.dataset.ttsPreset = 'browser';
    const unrelatedInput = makeFocusEl('unrelated-input', { hidden: false });
    const neuralPanel = makeFocusEl('settings-tts-browser-neural-panel', { hidden: false });
    neuralPanel.contains = (node) => [neuralPanel, dlBtn, cancelBtn, clearBtn, fallbackBtn].includes(node);
    const progWrap = makeFocusEl('settings-tts-neural-progress-wrap', { hidden: true });
    const progBar = makeFocusEl('prog-bar');
    progWrap.querySelector = () => progBar;
    const progFill = makeFocusEl('settings-tts-neural-progress-fill');
    const neuralStatus = makeFocusEl('settings-tts-neural-status');

    let workerMsgHandler = null;
    globalThis.Worker = class {
      addEventListener(type, fn) { if (type === 'message') workerMsgHandler = fn; }
      postMessage(msg) {
        if (msg.type === 'preload') {
          workerMsgHandler?.({ data: { type: 'progress', progress: 25, file: 'model.onnx' } });
        }
      }
      terminate() {}
    };
    globalThis.WebAssembly = { instantiate: () => {} };

    const bySel = {
      '#settings-tts-neural-status': neuralStatus,
      '#settings-tts-neural-progress-wrap': progWrap,
      '#settings-tts-neural-progress-fill': progFill,
      '#settings-tts-neural-download': dlBtn,
      '#settings-tts-neural-cancel': cancelBtn,
      '#settings-tts-neural-clear': clearBtn,
      '#settings-tts-neural-fallback': fallbackBtn,
      '#settings-tts-browser-neural-panel': neuralPanel,
      '#settings-tts-presets [data-tts-preset="browser"]': browserPresetBtn,
      '#set-tts-target-voice': { value: '', innerHTML: '', dataset: {}, isConnected: true },
      '#set-tts-base-voice': { value: '', innerHTML: '', dataset: {}, isConnected: true },
    };

    globalThis.document = {
      activeElement: dlBtn,
      body: { appendChild: () => {}, classList: { contains: () => false, toggle: () => {} } },
      getElementById: () => null,
      createElement: () => ({ setAttribute: () => {}, appendChild: () => {} }),
      querySelector: (sel) => bySel[sel] || null,
      querySelectorAll: (sel) => (sel === '#settings-tts-presets [data-tts-preset]' ? [browserPresetBtn] : []),
    };
    globalThis.window = {};

    try {
      neural.resetBrowserNeuralForTests();
      const handle = settingsTts.wireTtsSection({
        tts: { provider: 'browser_neural' },
        ttsVoicesPayload: { voices: [] },
      });

      // 1. Download button focused -> downloading hides download, moves focus to cancel
      dlBtn.focus();
      const preloadPromise = neural.preloadBrowserNeuralModel().catch(() => {});
      await new Promise((r) => setTimeout(r, 10));
      assert.equal(dlBtn.hidden, true);
      assert.equal(cancelBtn.hidden, false);
      assert.equal(globalThis.document.activeElement, cancelBtn, 'focus must move from download to cancel');

      // 2. Cancel button focused -> canceling hides cancel, moves focus back to download
      cancelBtn.focus();
      neural.cancelBrowserNeuralDownload();
      await preloadPromise;
      assert.equal(cancelBtn.hidden, true);
      assert.equal(dlBtn.hidden, false);
      assert.equal(globalThis.document.activeElement, dlBtn, 'focus must move from cancel back to download');

      // 3. Unrelated focus must NOT be stolen by background neural state updates
      unrelatedInput.focus();
      const preloadPromise2 = neural.preloadBrowserNeuralModel().catch(() => {});
      await new Promise((r) => setTimeout(r, 10));
      assert.equal(globalThis.document.activeElement, unrelatedInput, 'background state update must not steal unrelated focus');
      neural.cancelBrowserNeuralDownload();
      await preloadPromise2;

      // 4. Fallback button focused -> clicking fallback hides neural panel and moves focus to browser preset
      fallbackBtn.hidden = false;
      fallbackBtn.focus();
      fallbackBtn.click();
      assert.equal(neuralPanel.hidden, true);
      assert.equal(globalThis.document.activeElement, browserPresetBtn, 'fallback must move focus to browser preset button');

      handle.cleanup();
    } finally {
      neural.resetBrowserNeuralForTests();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.Worker = prevWorker;
      globalThis.WebAssembly = prevWasm;
    }
  });

  it('serializes preview Audio playback via stopPreviewAudio and marks decorative spinners aria-hidden="true"', async () => {
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;
    const prevAudio = globalThis.Audio;
    const prevCreateUrl = URL.createObjectURL;
    const prevRevokeUrl = URL.revokeObjectURL;

    const createdAudios = [];
    const revokedUrls = [];
    let urlSeq = 0;

    globalThis.Audio = class {
      constructor(src) {
        this.src = src;
        this.paused = false;
        this.playCalls = 0;
        this.pauseCalls = 0;
        createdAudios.push(this);
      }
      play() {
        this.playCalls += 1;
        return Promise.resolve();
      }
      pause() {
        this.paused = true;
        this.pauseCalls += 1;
      }
    };
    URL.createObjectURL = () => `blob:preview-${++urlSeq}`;
    URL.revokeObjectURL = (u) => { revokedUrls.push(u); };

    const spinnerHtmlSnapshots = [];
    const testResult = { id: 'settings-tts-test-result', hidden: true, className: '', textContent: '' };
    const listeners = new Map();
    const testBtn = {
      id: 'settings-tts-test',
      disabled: false,
      textContent: 'Test voice',
      _html: '',
      get innerHTML() { return this._html; },
      set innerHTML(v) { this._html = v; spinnerHtmlSnapshots.push(v); },
      addEventListener: (type, fn) => listeners.set(type, fn),
    };

    globalThis.document = {
      body: { appendChild: () => {}, classList: { contains: () => false, toggle: () => {} } },
      getElementById: () => null,
      createElement: () => ({ setAttribute: () => {}, appendChild: () => {} }),
      querySelector: (sel) => ({
        '#settings-tts-test': testBtn,
        '#settings-tts-test-result': testResult,
        '#set-tts-target-voice': { value: 'alloy', innerHTML: '', dataset: {}, isConnected: true },
        '#set-tts-base-voice': { value: 'nova', innerHTML: '', dataset: {}, isConnected: true },
        '#set-tts-base-url': { value: 'http://127.0.0.1:8880/v1' },
        '#set-tts-model': { value: 'kokoro' },
      }[sel] || null),
      querySelectorAll: () => [],
    };
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: { get: () => '25' },
      blob: async () => new Blob(['audio']),
    });

    try {
      const handle = settingsTts.wireTtsSection({
        tts: { provider: 'kokoro', base_url: 'http://127.0.0.1:8880/v1', model: 'kokoro' },
        ttsVoicesPayload: { voices: [] },
      });

      await listeners.get('click')?.();
      assert.equal(createdAudios.length, 1);
      assert.ok(
        spinnerHtmlSnapshots.some((h) => h.includes('<span class="spinner" aria-hidden="true"></span>')),
        'remote TTS spinner must include aria-hidden="true"',
      );

      // Second preview must pause and revoke the first preview Audio
      await listeners.get('click')?.();
      assert.equal(createdAudios.length, 2);
      assert.equal(createdAudios[0].pauseCalls, 1, 'first preview audio must be paused before starting second');
      assert.ok(revokedUrls.includes('blob:preview-1'), 'first preview URL must be revoked');

      // Cleanup must stop the active preview audio too
      handle.cleanup();
      assert.equal(createdAudios[1].pauseCalls, 1, 'cleanup must stop active preview audio');
      assert.ok(revokedUrls.includes('blob:preview-2'), 'cleanup must revoke active preview URL');
    } finally {
      settingsTts.stopPreviewAudio();
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
      globalThis.Audio = prevAudio;
      URL.createObjectURL = prevCreateUrl;
      URL.revokeObjectURL = prevRevokeUrl;
    }
  });

  it('toggles body.voices-popover-open and decouples voice dropdown rebuilds from syncPlayerUi', () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;

    const bodyClasses = new Set();
    const pop = { hidden: true };
    const voicesBtn = {
      attrs: new Map(),
      classList: { toggle: () => {}, remove: () => {} },
      setAttribute(k, v) { this.attrs.set(k, String(v)); },
      focus() {},
    };
    const targetSel = {
      value: '',
      innerHTML: '',
      dataset: {},
      setAttribute() {},
      focus() {},
    };
    const baseSel = {
      value: '',
      innerHTML: '',
      dataset: {},
      setAttribute() {},
    };
    const bar = { hidden: true };
    const posEl = { textContent: '' };

    let getVoicesCalls = 0;
    const sampleVoices = [
      { name: 'Monica', voiceURI: 'monica', lang: 'es-ES', localService: true },
      { name: 'Samantha', voiceURI: 'samantha', lang: 'en-US', localService: true },
    ];

    globalThis.document = {
      body: {
        classList: {
          toggle(cls, force) {
            const next = force === undefined ? !bodyClasses.has(cls) : Boolean(force);
            if (next) bodyClasses.add(cls); else bodyClasses.delete(cls);
            return next;
          },
          remove(...cls) { cls.forEach((c) => bodyClasses.delete(c)); },
          contains(cls) { return bodyClasses.has(cls); },
        },
      },
      querySelector: (sel) => ({
        '#player-voices-popover': pop,
        '#player-voices-btn': voicesBtn,
        '#player-voice': targetSel,
        '#player-base-voice': baseSel,
        '#read-player': bar,
        '#player-pos': posEl,
      }[sel] || null),
      querySelectorAll: () => [],
    };
    globalThis.window = {
      speechSynthesis: {
        getVoices() {
          getVoicesCalls += 1;
          return sampleVoices;
        },
      },
    };

    try {
      // Simulate active playback sentence updates: syncPlayerUi must NOT call getVoices or rebuild selects
      reader.state = 'playing';
      reader.index = 0;
      reader.total = 5;
      getVoicesCalls = 0;
      readPlayer.syncPlayerUi();
      reader.index = 1;
      readPlayer.syncPlayerUi();
      reader.index = 2;
      readPlayer.syncPlayerUi();
      assert.equal(getVoicesCalls, 0, 'syncPlayerUi must not call speechSynthesis.getVoices during sentence updates');
      assert.equal(posEl.textContent, '3 / 5');
      assert.equal(targetSel.innerHTML, '', 'syncPlayerUi must not rebuild #player-voice');

      // Explicit syncPlayerVoiceOptions rebuilds selects
      readPlayer.syncPlayerVoiceOptions();
      assert.equal(getVoicesCalls, 1);
      assert.ok(targetSel.innerHTML.includes('Monica'));
      assert.ok(baseSel.innerHTML.includes('Samantha'));

      // Closing player via syncPlayerUi clears body.voices-popover-open
      bodyClasses.add('voices-popover-open');
      pop.hidden = false;
      reader.state = 'idle';
      readPlayer.syncPlayerUi();
      assert.equal(pop.hidden, true);
      assert.equal(bodyClasses.has('voices-popover-open'), false, 'closing player must clear voices-popover-open');
    } finally {
      reader.state = 'idle';
      reader.index = -1;
      reader.total = 0;
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });

  it('scoreVoice produces identical scores for exact, region, prefix, and fallback locales without RegExp allocation', () => {
    const profile = {
      code: 'es',
      tts_locales: ['es-ES', 'es-MX', 'es'],
    };
    assert.equal(
      scoreVoice({ name: 'Local', voiceURI: 'a', lang: 'es-ES', localService: true }, profile, { preferOnline: false }),
      130, // 100 exact[0] + 30 local
    );
    assert.equal(
      scoreVoice({ name: 'Local', voiceURI: 'b', lang: 'es-MX', localService: true }, profile, { preferOnline: false }),
      124, // 94 exact[1] + 30 local
    );
    assert.equal(
      scoreVoice({ name: 'Local', voiceURI: 'c', lang: 'es-AR', localService: true }, profile, { preferOnline: false }),
      90, // 60 prefix without region match + 30 local
    );
    assert.equal(
      scoreVoice({ name: 'Local', voiceURI: 'd', lang: 'es_ES', localService: true }, profile, { preferOnline: false }),
      130, // underscore normalized to hyphen
    );
    assert.equal(
      scoreVoice({ name: 'Local', voiceURI: 'e', lang: 'es-419-MX', localService: true }, profile, { preferOnline: false }),
      105, // 75 prefix with -mx region match + 30 local
    );
    assert.equal(
      scoreVoice({ name: 'Local', voiceURI: 'f', lang: 'esperanto', localService: true }, profile, { preferOnline: false }),
      -1, // must not match non-boundary prefix
    );
    const fallbackProfile = {
      code: 'zh',
      tts_locales: ['cmn-CN', 'zh-CN'],
    };
    assert.equal(
      scoreVoice({ name: 'Local', voiceURI: 'g', lang: 'cmn-CN-x-test', localService: true }, fallbackProfile, { preferOnline: false }),
      85, // 55 fallback locale[0] prefix + 30 local
    );
  });

  it('kokoro-worker installs global error and unhandledrejection listeners on self via diag.js', async () => {
    const diag = await import('../../packages/ui/static/js/lib/diag.js');
    diag.clearRecentErrors();
    const origSelf = globalThis.self;
    const listeners = new Map();
    globalThis.self = {
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      removeEventListener() {},
      postMessage() {},
    };

    try {
      await import(`../../packages/ui/static/js/lib/kokoro-worker.js?diag=${Date.now()}`);
      const onError = listeners.get('error')?.[0];
      const onRej = listeners.get('unhandledrejection')?.[0];
      assert.equal(typeof onError, 'function');
      assert.equal(typeof onRej, 'function');

      onError({ message: 'worker boom', filename: 'https://example.local/worker.js?token=secret', lineno: 42 });
      onRej({ reason: new Error('worker promise failed') });

      const entries = diag.getRecentErrors();
      assert.ok(entries.some((e) => e.scope === 'kokoro-worker' && e.level === 'error' && e.error?.message === 'worker boom'));
      assert.ok(entries.some((e) => e.scope === 'kokoro-worker' && e.level === 'error' && e.error?.message === 'worker promise failed'));
    } finally {
      globalThis.self = origSelf;
      diag.clearRecentErrors();
    }
  });

  it('browser-neural-tts logs worker crashes, listener errors, and cache failures via diag.js', async () => {
    const diag = await import('../../packages/ui/static/js/lib/diag.js');
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');
    diag.clearRecentErrors();
    neural.resetBrowserNeuralForTests();

    const origCaches = globalThis.caches;
    let workerErrorHandler = null;
    neural.setBrowserNeuralWorkerFactory(() => ({
      addEventListener(type, fn) {
        if (type === 'error') workerErrorHandler = fn;
      },
      postMessage() {},
      terminate() {},
    }));

    const unsub = neural.subscribeBrowserNeuralState(() => {
      throw new Error('listener exploded');
    });

    try {
      const pending = neural.preloadBrowserNeuralModel().catch(() => {});
      assert.equal(typeof workerErrorHandler, 'function');
      workerErrorHandler({ message: 'worker crashed hard' });
      await pending;

      globalThis.caches = {
        async keys() {
          throw new Error('cache blocked');
        },
      };
      const status = await neural.getBrowserNeuralCacheStatus();
      assert.equal(status.entries, 0);
      const cleared = await neural.clearBrowserNeuralCache();
      assert.equal(cleared.cleared, 0);

      const entries = diag.getRecentErrors();
      assert.ok(entries.some((e) => e.scope === 'browser-neural-tts' && e.level === 'warn' && e.error?.message === 'listener exploded'));
      assert.ok(entries.some((e) => e.scope === 'browser-neural-tts' && e.level === 'error' && e.error?.message === 'worker crashed hard'));
      assert.ok(entries.filter((e) => e.scope === 'browser-neural-tts' && e.level === 'warn' && e.error?.message === 'cache blocked').length >= 2);
    } finally {
      unsub();
      neural.resetBrowserNeuralForTests();
      globalThis.caches = origCaches;
      diag.clearRecentErrors();
    }
  });
});

describe('Wave 19E: voices popover bindOverlayFocus, Tab trap, and Escape stack', () => {
  function makeInteractiveEl(tag, { id = '', parent = null } = {}) {
    const el = new FakeEl(tag);
    el.id = id;
    el.isConnected = true;
    el.parentElement = parent;
    el.focus = () => {
      if (globalThis.document) globalThis.document.activeElement = el;
    };
    el.contains = (node) => {
      let cur = node;
      while (cur) {
        if (cur === el) return true;
        cur = cur.parentElement;
      }
      return false;
    };
    el.closest = (selector) => {
      let cur = el;
      while (cur) {
        if (selector === '[hidden]' && cur.hidden) return cur;
        if (selector === '[inert]' && cur.inert) return cur;
        cur = cur.parentElement;
      }
      return null;
    };
    el.getBoundingClientRect = () => ({ height: 40 });
    el.querySelector = () => null;
    el.querySelectorAll = () => [];
    if (parent) parent.children.push(el);
    return el;
  }

  it('traps Tab/Shift+Tab inside #player-voices-popover, dismisses on Escape without stopping playback, and guards restoreFocus', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;

    const view = makeInteractiveEl('main', { id: 'view' });
    const bar = makeInteractiveEl('div', { id: 'read-player' });
    const voicesBtn = makeInteractiveEl('button', { id: 'player-voices-btn', parent: bar });
    const pop = makeInteractiveEl('div', { id: 'player-voices-popover', parent: bar });
    pop.hidden = true;
    const targetSel = makeInteractiveEl('select', { id: 'player-voice', parent: pop });
    const baseSel = makeInteractiveEl('select', { id: 'player-base-voice', parent: pop });
    pop.querySelectorAll = () => [targetSel, baseSel];
    const outsideEl = makeInteractiveEl('button', { id: 'outside-target' });

    const docListeners = new Map();
    const bySelector = {
      '#view': view,
      '#read-player': bar,
      '#player-voices-btn': voicesBtn,
      '#player-voices-popover': pop,
      '#player-voice': targetSel,
      '#player-base-voice': baseSel,
    };

    globalThis.document = {
      activeElement: null,
      body: makeInteractiveEl('body'),
      querySelector: (sel) => bySelector[sel] || null,
      querySelectorAll: () => [],
      addEventListener: (type, fn) => {
        if (!docListeners.has(type)) docListeners.set(type, []);
        docListeners.get(type).push(fn);
      },
      removeEventListener: (type, fn) => {
        const list = docListeners.get(type);
        if (list) docListeners.set(type, list.filter((f) => f !== fn));
      },
      dispatchEvent: (event) => {
        for (const fn of [...(docListeners.get(event.type) || [])]) fn(event);
      },
    };
    globalThis.window = {
      speechSynthesis: createMockSynth([]).synth,
      addEventListener: () => {},
      removeEventListener: () => {},
    };

    try {
      const freshReadPlayer = await import(`../../packages/ui/static/js/components/read-player.js?wave19e=${Date.now()}`);
      reader.state = 'playing';
      bar.hidden = false;
      freshReadPlayer.wirePlayerControls();

      // No late-bound document keydown listener should be registered by read-player.js.
      assert.equal((docListeners.get('keydown') || []).length, 0);

      // Open voices popover via button click -> focuses #player-voice.
      voicesBtn.dispatchEvent({ type: 'click', stopPropagation: () => {} });
      assert.equal(pop.hidden, false);
      assert.equal(globalThis.document.activeElement, targetSel);

      // Tab from #player-base-voice wraps to #player-voice.
      baseSel.focus();
      const tabEvt = {
        type: 'keydown',
        key: 'Tab',
        shiftKey: false,
        defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; },
      };
      pop.dispatchEvent(tabEvt);
      assert.equal(tabEvt.defaultPrevented, true);
      assert.equal(globalThis.document.activeElement, targetSel);

      // Shift+Tab from #player-voice wraps to #player-base-voice.
      const shiftTabEvt = {
        type: 'keydown',
        key: 'Tab',
        shiftKey: true,
        defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; },
      };
      pop.dispatchEvent(shiftTabEvt);
      assert.equal(shiftTabEvt.defaultPrevented, true);
      assert.equal(globalThis.document.activeElement, baseSel);

      // Escape inside #player-voices-popover closes only the popover, stops propagation,
      // keeps #read-player open, and restores focus to #player-voices-btn.
      const escEvt = {
        type: 'keydown',
        key: 'Escape',
        defaultPrevented: false,
        stopped: false,
        preventDefault() { this.defaultPrevented = true; },
        stopPropagation() { this.stopped = true; },
      };
      pop.dispatchEvent(escEvt);
      assert.equal(escEvt.defaultPrevented, true);
      assert.equal(escEvt.stopped, true);
      assert.equal(pop.hidden, true);
      assert.equal(voicesBtn.getAttribute('aria-expanded'), 'false');
      assert.equal(reader.state, 'playing');
      assert.equal(bar.hidden, false);
      assert.equal(globalThis.document.activeElement, voicesBtn);

      // Clicking outside closes the popover without stealing focus from the clicked target.
      voicesBtn.dispatchEvent({ type: 'click', stopPropagation: () => {} });
      assert.equal(pop.hidden, false);
      outsideEl.focus();
      globalThis.document.dispatchEvent({ type: 'click', target: outsideEl });
      assert.equal(pop.hidden, true);
      assert.equal(globalThis.document.activeElement, outsideEl);

      // Guarded restoreFocus falls back to #view if #player-voices-btn is hidden or disconnected.
      pop.hidden = false;
      voicesBtn.hidden = true;
      freshReadPlayer.closeVoicesPopover({ restoreFocus: true });
      assert.equal(pop.hidden, true);
      assert.equal(globalThis.document.activeElement, view);
    } finally {
      reader.state = 'idle';
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });

  it('main.js Escape stack closes #player-voices-popover before stopReading() and stops reading on second Escape', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;
    const prevSetInterval = globalThis.setInterval;
    const prevEventSource = globalThis.EventSource;
    const prevResizeObserver = globalThis.ResizeObserver;

    const docListeners = new Map();
    const view = makeInteractiveEl('main', { id: 'view' });
    const modal = makeInteractiveEl('div', { id: 'modal' });
    modal.hidden = true;
    const palette = makeInteractiveEl('div', { id: 'palette' });
    palette.hidden = true;
    const popover = makeInteractiveEl('div', { id: 'popover' });
    popover.hidden = true;
    const selectionBar = makeInteractiveEl('div', { id: 'selection-bar' });
    selectionBar.hidden = true;
    const activity = makeInteractiveEl('div', { id: 'activity' });
    activity.hidden = true;
    const readPlayerBar = makeInteractiveEl('div', { id: 'read-player' });
    readPlayerBar.hidden = true;
    const voicesBtn = makeInteractiveEl('button', { id: 'player-voices-btn', parent: readPlayerBar });
    const voicesPopover = makeInteractiveEl('div', { id: 'player-voices-popover', parent: readPlayerBar });
    voicesPopover.hidden = true;
    const targetSel = makeInteractiveEl('select', { id: 'player-voice', parent: voicesPopover });
    const baseSel = makeInteractiveEl('select', { id: 'player-base-voice', parent: voicesPopover });
    voicesPopover.querySelectorAll = () => [targetSel, baseSel];

    const bySelector = {
      '#view': view,
      '#modal': modal,
      '#palette': palette,
      '#popover': popover,
      '#selection-bar': selectionBar,
      '#activity': activity,
      '#read-player': readPlayerBar,
      '#player-voices-btn': voicesBtn,
      '#player-voices-popover': voicesPopover,
      '#player-voice': targetSel,
      '#player-base-voice': baseSel,
      '#font-up': makeInteractiveEl('button', { id: 'font-up' }),
      '#font-down': makeInteractiveEl('button', { id: 'font-down' }),
      '#btn-import': makeInteractiveEl('button', { id: 'btn-import' }),
      '#btn-settings': makeInteractiveEl('button', { id: 'btn-settings' }),
      '#reader-back': makeInteractiveEl('button', { id: 'reader-back' }),
      '#btn-read-aloud': makeInteractiveEl('button', { id: 'btn-read-aloud' }),
      '#due-pill': makeInteractiveEl('span', { id: 'due-pill' }),
      '#reader-bar': makeInteractiveEl('div', { id: 'reader-bar' }),
      '#reader-aids': makeInteractiveEl('div', { id: 'reader-aids' }),
      '.topbar': makeInteractiveEl('header'),
    };

    const body = makeInteractiveEl('body');
    globalThis.document = {
      title: '',
      activeElement: null,
      body,
      documentElement: { lang: 'en', dataset: {}, style: { setProperty: () => {} } },
      querySelector: (sel) => bySelector[sel] || null,
      querySelectorAll: () => [],
      getElementById: (id) => bySelector[`#${id}`] || null,
      createElement: (tag) => makeInteractiveEl(tag),
      addEventListener: (type, fn) => {
        if (!docListeners.has(type)) docListeners.set(type, []);
        docListeners.get(type).push(fn);
      },
      removeEventListener: (type, fn) => {
        const list = docListeners.get(type);
        if (list) docListeners.set(type, list.filter((f) => f !== fn));
      },
      dispatchEvent: (event) => {
        for (const fn of [...(docListeners.get(event.type) || [])]) fn(event);
      },
    };
    globalThis.window = {
      speechSynthesis: createMockSynth([]).synth,
      scrollTo: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => true,
    };
    globalThis.location = { hash: '#/library' };
    globalThis.setInterval = () => 1;
    globalThis.ResizeObserver = undefined;
    globalThis.EventSource = class {
      addEventListener() {}
      close() {}
    };
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ due_today: 0, articles: [], language: { active: 'en-es', pairs: [EN_ES_PAIR] } }),
    });

    const { stopPolling } = await import('../../packages/ui/static/js/components/jobs.js');
    try {
      await import(`../../packages/ui/static/js/main.js?wave19e=${Date.now()}`);
      await new Promise((r) => setTimeout(r, 20));

      // Simulate active read-aloud with the voices popover open.
      reader.state = 'playing';
      readPlayerBar.hidden = false;
      voicesPopover.hidden = false;
      targetSel.focus();

      // Global single-key '?' shortcut must be suppressed while #player-voices-popover is open.
      const shortcutEvt = {
        type: 'keydown',
        key: '?',
        target: body,
        defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; },
      };
      globalThis.document.dispatchEvent(shortcutEvt);
      assert.equal(shortcutEvt.defaultPrevented, false);
      assert.equal(modal.hidden, true);

      // First Escape closes only #player-voices-popover, keeps #read-player open, and restores focus.
      const firstEsc = {
        type: 'keydown',
        key: 'Escape',
        target: body,
        defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; },
      };
      globalThis.document.dispatchEvent(firstEsc);
      assert.equal(firstEsc.defaultPrevented, true);
      assert.equal(voicesPopover.hidden, true);
      assert.equal(reader.state, 'playing');
      assert.equal(readPlayerBar.hidden, false);
      assert.equal(globalThis.document.activeElement, voicesBtn);

      // Second Escape calls stopReading() and hides #read-player, restoring focus to #btn-read-aloud.
      const secondEsc = {
        type: 'keydown',
        key: 'Escape',
        target: voicesBtn,
        defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; },
      };
      globalThis.document.dispatchEvent(secondEsc);
      assert.equal(reader.state, 'idle');
      assert.equal(readPlayerBar.hidden, true);
      assert.equal(globalThis.document.activeElement, bySelector['#btn-read-aloud']);
    } finally {
      stopPolling();
      stopReading();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
      globalThis.setInterval = prevSetInterval;
      globalThis.EventSource = prevEventSource;
      globalThis.ResizeObserver = prevResizeObserver;
    }
  });
});

describe('Wave 26E: Kokoro per-request cancellation and Web Speech fallback rate changes', () => {
  it('cancels an in-flight multi-chunk English Kokoro prefetch without reloading model and dispatches queued active request', async () => {
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');
    const origSelf = globalThis.self;
    const origNavigatorDesc = Object.getOwnPropertyDescriptor(globalThis, 'navigator');

    const workerListeners = new Map();
    const clientListeners = new Map();
    const postedToWorker = [];
    const postedToClient = [];

    globalThis.self = {
      addEventListener(type, fn) {
        if (!workerListeners.has(type)) workerListeners.set(type, []);
        workerListeners.get(type).push(fn);
      },
      removeEventListener() {},
      postMessage(msg) {
        postedToClient.push(msg);
        for (const fn of clientListeners.get('message') || []) fn({ data: msg });
      },
    };
    Object.defineProperty(globalThis, 'navigator', {
      configurable: true,
      value: {},
    });

    let loadCount = 0;
    const generateCalls = [];
    let abortPrefetchOnFirstChunk = null;

    const workerMod = await import(`../../packages/ui/static/js/lib/kokoro-worker.js?wave26e_en=${Date.now()}`);
    workerMod.setKokoroRuntimeLoaderForTests(async () => ({
      env: { wasmPaths: '' },
      KokoroTTS: {
        async from_pretrained() {
          loadCount += 1;
          return {
            async generate(text, opts) {
              generateCalls.push({ text, voice: opts.voice });
              if (abortPrefetchOnFirstChunk) {
                const trigger = abortPrefetchOnFirstChunk;
                abortPrefetchOnFirstChunk = null;
                trigger();
              }
              return { audio: new Float32Array([0.1, -0.1, 0.2]), sampling_rate: 24000 };
            },
          };
        },
      },
    }));

    const onWorkerMessage = workerListeners.get('message')?.[0];
    assert.equal(typeof onWorkerMessage, 'function');

    neural.setBrowserNeuralWorkerFactory(() => ({
      addEventListener(type, fn) {
        if (!clientListeners.has(type)) clientListeners.set(type, []);
        clientListeners.get(type).push(fn);
      },
      postMessage(msg) {
        postedToWorker.push(msg);
        setTimeout(() => { onWorkerMessage({ data: msg }); }, 0);
      },
      terminate() {},
    }));

    try {
      await neural.preloadBrowserNeuralModel();
      assert.equal(loadCount, 1);
      assert.equal(neural.getBrowserNeuralState().status, 'ready');

      const longPrefetchText = Array.from(
        { length: 24 },
        (_, i) => `Prefetch sentence number ${i} with several words to force multiple chunks.`,
      ).join(' ');

      const prefetchCtrl = new AbortController();
      abortPrefetchOnFirstChunk = () => prefetchCtrl.abort();

      const prefetchPromise = neural.synthesizeBrowserNeural(longPrefetchText, {
        lang: 'en',
        signal: prefetchCtrl.signal,
        priority: 'prefetch',
      });
      const activePromise = neural.synthesizeBrowserNeural('Quick active word.', {
        lang: 'en',
        priority: 'active',
      });

      await assert.rejects(prefetchPromise, (err) => err?.name === 'AbortError');
      const activeBlob = await activePromise;
      assert.equal(activeBlob.type, 'audio/wav');

      const prefetchSynthMsg = postedToWorker.find((m) => m.type === 'synthesize' && m.text === longPrefetchText);
      const cancelMsg = postedToWorker.find((m) => m.type === 'cancel_synthesize');
      assert.ok(prefetchSynthMsg, 'prefetch synthesize message must be posted');
      assert.deepEqual(cancelMsg, { type: 'cancel_synthesize', id: prefetchSynthMsg.id });

      const canceledReply = postedToClient.find((m) => m.type === 'canceled' && m.id === prefetchSynthMsg.id);
      assert.ok(canceledReply, 'worker must reply with { type: "canceled", id } for early exit');
      assert.equal(
        postedToClient.some((m) => m.type === 'audio' && m.id === prefetchSynthMsg.id),
        false,
        'canceled prefetch must not emit WAV audio',
      );

      // Only 1 chunk of the multi-chunk prefetch + 1 chunk for the active word should have run
      assert.equal(generateCalls.length, 2, `expected 1 prefetch chunk + 1 active chunk, got ${generateCalls.length}`);
      assert.equal(generateCalls[1].text, 'Quick active word.');
      assert.equal(loadCount, 1, 'canceling synthesis must never reload the ONNX model');
      assert.equal(neural.getBrowserNeuralState().status, 'ready');
    } finally {
      neural.resetBrowserNeuralForTests();
      workerMod.setKokoroRuntimeLoaderForTests(null);
      workerMod.setKokoroPhonemizerLoaderForTests(null);
      if (origSelf === undefined) delete globalThis.self;
      else globalThis.self = origSelf;
      if (origNavigatorDesc) Object.defineProperty(globalThis, 'navigator', origNavigatorDesc);
      else delete globalThis.navigator;
    }
  });

  it('cancels multi-chunk non-English Kokoro synthesis between phoneme chunks and after eSpeak phonemization', async () => {
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');
    const origSelf = globalThis.self;
    const origNavigatorDesc = Object.getOwnPropertyDescriptor(globalThis, 'navigator');

    const workerListeners = new Map();
    const clientListeners = new Map();
    const postedToClient = [];

    globalThis.self = {
      addEventListener(type, fn) {
        if (!workerListeners.has(type)) workerListeners.set(type, []);
        workerListeners.get(type).push(fn);
      },
      removeEventListener() {},
      postMessage(msg) {
        postedToClient.push(msg);
        for (const fn of clientListeners.get('message') || []) fn({ data: msg });
      },
    };
    Object.defineProperty(globalThis, 'navigator', {
      configurable: true,
      value: {},
    });

    let loadCount = 0;
    const genIdsCalls = [];
    let abortOnFirstChunk = null;
    let abortDuringPhonemize = null;

    const workerMod = await import(`../../packages/ui/static/js/lib/kokoro-worker.js?wave26e_es=${Date.now()}`);
    workerMod.setKokoroRuntimeLoaderForTests(async () => ({
      env: { wasmPaths: '' },
      KokoroTTS: {
        async from_pretrained() {
          loadCount += 1;
          return {
            tokenizer(ph) {
              return { input_ids: { dims: [1, ph.length * 12] } };
            },
            async generate_from_ids(ids, opts) {
              genIdsCalls.push({ ids, voice: opts.voice });
              if (abortOnFirstChunk) {
                const trigger = abortOnFirstChunk;
                abortOnFirstChunk = null;
                trigger();
              }
              return { audio: new Float32Array([0.1, -0.1]), sampling_rate: 24000 };
            },
          };
        },
      },
    }));
    workerMod.setKokoroPhonemizerLoaderForTests(async () => ({
      async initialize() {},
      async setVoice() {
        if (abortDuringPhonemize) {
          const trigger = abortDuringPhonemize;
          abortDuringPhonemize = null;
          trigger();
          await new Promise((r) => setTimeout(r, 5));
        }
      },
      getPhonemes(text) {
        if (text === 'MULTI_ES') {
          return [
            { phonemes: 'uno dos tres cuatro cinco seis siete ocho nueve diez', terminator: '.', isSentenceEnd: true },
            { phonemes: 'once doce trece catorce quince dieciseis diecisiete', terminator: '.', isSentenceEnd: true },
          ];
        }
        return [{ phonemes: 'ˈola', terminator: '.', isSentenceEnd: true }];
      },
    }));

    const onWorkerMessage = workerListeners.get('message')?.[0];
    neural.setBrowserNeuralWorkerFactory(() => ({
      addEventListener(type, fn) {
        if (!clientListeners.has(type)) clientListeners.set(type, []);
        clientListeners.get(type).push(fn);
      },
      postMessage(msg) {
        setTimeout(() => { onWorkerMessage({ data: msg }); }, 0);
      },
      terminate() {},
    }));

    try {
      await neural.preloadBrowserNeuralModel();

      // 1. Cancel during eSpeak phonemization (before any generate_from_ids runs)
      const cPhon = new AbortController();
      abortDuringPhonemize = () => cPhon.abort();
      const pPhon = neural.synthesizeBrowserNeural('MULTI_ES', {
        lang: 'es',
        signal: cPhon.signal,
        priority: 'prefetch',
      });
      await assert.rejects(pPhon, (err) => err?.name === 'AbortError');
      await new Promise((r) => setTimeout(r, 25));
      assert.equal(genIdsCalls.length, 0, 'cancellation during eSpeak phonemization must skip inference');

      // 2. Cancel between Spanish phoneme chunks -> unblocks queued active request
      const cMulti = new AbortController();
      abortOnFirstChunk = () => cMulti.abort();
      const pMulti = neural.synthesizeBrowserNeural('MULTI_ES', {
        lang: 'es',
        signal: cMulti.signal,
        priority: 'prefetch',
      });
      const pActive = neural.synthesizeBrowserNeural('Hola', { lang: 'es', priority: 'active' });

      await assert.rejects(pMulti, (err) => err?.name === 'AbortError');
      const activeBlob = await pActive;
      assert.equal(activeBlob.type, 'audio/wav');
      assert.equal(genIdsCalls.length, 2, 'expected 1 canceled Spanish chunk + 1 active Spanish chunk');
      assert.equal(loadCount, 1, 'model must stay loaded across synthesis cancellations');
      assert.equal(neural.getBrowserNeuralState().status, 'ready');

      // 3. Stale cancel_synthesize for an already-finished ID is a no-op
      const msgCountBefore = postedToClient.length;
      await onWorkerMessage({ data: { type: 'cancel_synthesize', id: 999999 } });
      assert.equal(postedToClient.length, msgCountBefore);
    } finally {
      neural.resetBrowserNeuralForTests();
      workerMod.setKokoroRuntimeLoaderForTests(null);
      workerMod.setKokoroPhonemizerLoaderForTests(null);
      if (origSelf === undefined) delete globalThis.self;
      else globalThis.self = origSelf;
      if (origNavigatorDesc) Object.defineProperty(globalThis, 'navigator', origNavigatorDesc);
      else delete globalThis.navigator;
    }
  });

  it('restarts Web Speech fallback on stepReadRate and cycleReadRate for unsupported Browser Neural languages without clearing prefetch cache', async () => {
    const engine = await import('../../packages/ui/static/js/lib/speech-engine.js');
    const readerMod = await import('../../packages/ui/static/js/lib/speech-reader.js');
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');

    const origAudio = globalThis.Audio;
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;
    const origSynth = window.speechSynthesis;

    const EN_DE_PAIR = {
      id: 'en-de',
      label: 'English → German',
      base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, tts_locales: ['en-US'] },
      target: { code: 'de', name: 'German', script: 'latin', word_spaced: true, tts_locales: ['de-DE'] },
    };

    const mock = createMockSynth([
      { name: 'Anna', lang: 'de-DE', voiceURI: 'de-anna', localService: true },
      { name: 'Samantha', lang: 'en-US', voiceURI: 'en-samantha', localService: true },
    ]);
    mock.state.onSpeak = (u) => {
      u.onstart?.();
    };
    window.speechSynthesis = mock.synth;

    let urlSeq = 0;
    globalThis.Audio = class FakeAudio {
      constructor(src) { this.src = src; this.playbackRate = 1.0; }
      play() { return Promise.resolve(); }
      pause() {}
    };
    URL.createObjectURL = () => `blob:de-fallback-${++urlSeq}`;
    URL.revokeObjectURL = () => {};

    neural.setBrowserNeuralWorkerFactory(() => {
      const listeners = new Map();
      const emit = (type, data) => {
        for (const fn of listeners.get(type) || []) fn({ data });
      };
      return {
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, []);
          listeners.get(type).push(fn);
        },
        postMessage(msg) {
          if (msg.type === 'synthesize') {
            emit('message', {
              type: 'audio',
              id: msg.id,
              wavBuffer: new ArrayBuffer(48),
              sampleRate: 24000,
              duration: 0.2,
            });
          }
        },
        terminate() {},
      };
    });

    try {
      setLanguagePair(EN_DE_PAIR);
      engine.setSpeechPair(EN_DE_PAIR);
      readerMod.syncTtsConfig({ provider: 'browser_neural', ready: true });
      readerMod.reader.rate = 1.0;

      // Cache an English base run to verify prefetch cache survives speed changes
      await engine.fetchTtsAudioUrl('Hello world', 'base', 1.0, { slot: 'prefetch' });
      assert.equal(engine.hasCachedTtsAudio('Hello world', 'base', 1.0), true);

      const sent = new FakeEl('span', ['sent'], '', [
        new FakeEl('span', ['es', 'w'], 'Guten'),
        new FakeEl('span', ['es', 'w'], 'Tag'),
      ]);
      proseSentences = [sent];

      const readPromise = readerMod.readAloud(sent);
      await new Promise((r) => setTimeout(r, 60));

      assert.equal(readerMod.reader.state, 'playing');
      assert.equal(mock.state.spoken.length, 1);
      const initialRate = mock.state.spoken[0].rate;

      // stepReadRate(1) should restart Web Speech fallback at higher rate without clearing neural cache
      readerMod.stepReadRate(1);
      await new Promise((r) => setTimeout(r, 70));
      assert.equal(mock.state.spoken.length, 2, 'stepReadRate must restart active Web Speech fallback');
      assert.ok(mock.state.spoken[1].rate > initialRate, 'restarted utterance must use faster rate');
      assert.equal(engine.hasCachedTtsAudio('Hello world', 'base', 1.0), true, 'neural prefetch cache must remain intact');

      // cycleReadRate() should also restart Web Speech fallback at the next rate step
      const rateBeforeCycle = mock.state.spoken[1].rate;
      readerMod.cycleReadRate();
      await new Promise((r) => setTimeout(r, 70));
      assert.equal(mock.state.spoken.length, 3, 'cycleReadRate must restart active Web Speech fallback');
      assert.notEqual(mock.state.spoken[2].rate, rateBeforeCycle);

      // Paused during Web Speech fallback: stepReadRate updates reader.rate without restarting playback
      readerMod.pauseReading({ announceStatus: false });
      assert.equal(readerMod.reader.state, 'paused');
      const spokenWhenPaused = mock.state.spoken.length;
      readerMod.stepReadRate(-1);
      await new Promise((r) => setTimeout(r, 60));
      assert.equal(mock.state.spoken.length, spokenWhenPaused, 'speed change while paused must not restart speech');

      readerMod.stopReading({ announceStatus: false });
      await readPromise;
    } finally {
      readerMod.stopReading({ announceStatus: false });
      readerMod.reader.rate = 1.0;
      readerMod.syncTtsConfig({ provider: 'browser', ready: true });
      setLanguagePair(EN_ES_PAIR);
      engine.setSpeechPair(EN_ES_PAIR);
      neural.resetBrowserNeuralForTests();
      window.speechSynthesis = origSynth;
      globalThis.Audio = origAudio;
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
    }
  });

  it('restarts Web Speech fallback on stepReadRate after neural error fallback, and does not restart during loading or in-flight remote fetch', async () => {
    const engine = await import('../../packages/ui/static/js/lib/speech-engine.js');
    const readerMod = await import('../../packages/ui/static/js/lib/speech-reader.js');
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');

    const origAudio = globalThis.Audio;
    const origFetch = globalThis.fetch;
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;
    const origSynth = window.speechSynthesis;

    const mock = createMockSynth([
      { name: 'Monica', lang: 'es-ES', voiceURI: 'es-monica', localService: true },
    ]);
    mock.state.onSpeak = (u) => { u.onstart?.(); };
    window.speechSynthesis = mock.synth;

    let urlSeq = 0;
    globalThis.Audio = class FakeAudio {
      constructor(src) { this.src = src; this.playbackRate = 1.0; }
      play() { return Promise.resolve(); }
      pause() {}
    };
    URL.createObjectURL = () => `blob:err-fallback-${++urlSeq}`;
    URL.revokeObjectURL = () => {};

    let workerMode = 'error';
    const workerPosted = [];
    neural.setBrowserNeuralWorkerFactory(() => {
      const listeners = new Map();
      const emit = (type, data) => {
        for (const fn of listeners.get(type) || []) fn({ data });
      };
      return {
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, []);
          listeners.get(type).push(fn);
        },
        postMessage(msg) {
          workerPosted.push(msg);
          if (msg.type === 'synthesize' && workerMode === 'error') {
            setTimeout(() => emit('message', { type: 'error', id: msg.id, error: 'ONNX failure' }), 0);
          }
        },
        terminate() {},
      };
    });

    try {
      engine.setSpeechPair(EN_ES_PAIR);
      readerMod.syncTtsConfig({ provider: 'browser_neural', ready: true });
      readerMod.reader.rate = 1.0;

      const sent = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es', 'w'], 'Hola')]);
      proseSentences = [sent];

      // 1. Neural error fallback -> Web Speech speaks, stepReadRate restarts Web Speech at new rate
      const readErrPromise = readerMod.readAloud(sent);
      await new Promise((r) => setTimeout(r, 70));
      assert.equal(readerMod.reader.state, 'playing');
      assert.equal(mock.state.spoken.length, 1);
      const firstFallbackRate = mock.state.spoken[0].rate;

      readerMod.stepReadRate(1);
      await new Promise((r) => setTimeout(r, 80));
      assert.equal(mock.state.spoken.length, 2, 'stepReadRate must restart Web Speech after neural error fallback');
      assert.ok(mock.state.spoken[1].rate > firstFallbackRate);

      readerMod.stopReading({ announceStatus: false });
      await readErrPromise;

      // 2. Browser Neural loading state -> stepReadRate updates reader.rate without restarting synthesis
      workerMode = 'pending';
      workerPosted.length = 0;
      const readLoadPromise = readerMod.readAloud(sent);
      await new Promise((r) => setTimeout(r, 20));
      assert.equal(readerMod.reader.state, 'loading');
      assert.equal(workerPosted.filter((m) => m.type === 'synthesize').length, 1);

      readerMod.stepReadRate(1);
      await new Promise((r) => setTimeout(r, 20));
      assert.equal(readerMod.reader.state, 'loading');
      assert.equal(
        workerPosted.filter((m) => m.type === 'synthesize').length,
        1,
        'speed change during Browser Neural loading must not restart synthesis',
      );
      readerMod.stopReading({ announceStatus: false });
      await readLoadPromise;

      // 3. In-flight remote neural fetch (reader.state === 'loading', activeAudio === null) -> must NOT cancel fetch
      let fetchCount = 0;
      let fetchAborted = false;
      globalThis.fetch = (_url, opts) => {
        fetchCount += 1;
        return new Promise((_resolve, reject) => {
          opts?.signal?.addEventListener('abort', () => {
            fetchAborted = true;
            const err = new Error('Aborted');
            err.name = 'AbortError';
            reject(err);
          }, { once: true });
        });
      };
      readerMod.syncTtsConfig({
        provider: 'kokoro',
        ready: true,
        model: 'kokoro',
        base_url: 'http://localhost:8880/v1',
        voices: [{ id: 'ef_dora', name: 'Dora', lang: 'es' }],
      });
      const readRemotePromise = readerMod.readAloud(sent);
      await new Promise((r) => setTimeout(r, 20));
      assert.equal(readerMod.reader.state, 'loading');
      assert.equal(fetchCount, 1);

      readerMod.stepReadRate(1);
      await new Promise((r) => setTimeout(r, 20));
      assert.equal(readerMod.reader.state, 'loading');
      assert.equal(fetchCount, 1, 'speed change during in-flight remote neural fetch must not restart fetch');
      assert.equal(fetchAborted, false, 'speed change during in-flight remote neural fetch must not abort fetch');

      readerMod.stopReading({ announceStatus: false });
      await readRemotePromise;
    } finally {
      readerMod.stopReading({ announceStatus: false });
      readerMod.reader.rate = 1.0;
      readerMod.syncTtsConfig({ provider: 'browser', ready: true });
      neural.resetBrowserNeuralForTests();
      window.speechSynthesis = origSynth;
      globalThis.fetch = origFetch;
      globalThis.Audio = origAudio;
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
    }
  });
});

describe('Wave 24D: Kokoro worker resilience and eSpeak asset parity', () => {
  it('validates phonemizer exports, resets phonemizerPromise for retry, rejects empty phonemes and missing input_ids, and splits long chunks', async () => {
    const origSelf = globalThis.self;
    const origNavigatorDesc = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
    const workerMessages = [];
    const listeners = new Map();
    globalThis.self = {
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      removeEventListener() {},
      postMessage(msg) {
        workerMessages.push(msg);
      },
    };
    Object.defineProperty(globalThis, 'navigator', {
      configurable: true,
      value: {},
    });

    let tokenizerMode = 'normal';
    let phonemizerAttempts = 0;
    let phonemizerMode = 'invalid';
    const setVoiceCalls = [];
    const genIdsCalls = [];
    const genCalls = [];

    const mockRuntime = {
      env: { wasmPaths: '' },
      KokoroTTS: {
        async from_pretrained(_modelId, opts) {
          opts.progress_callback?.({ status: 'downloading', file: 'model.onnx', loaded: 5, total: 10 });
          return {
            async generate(text, opts2) {
              genCalls.push({ text, voice: opts2.voice });
              return { audio: new Float32Array([0.2, -0.2]), sampling_rate: 24000 };
            },
            tokenizer(text) {
              if (tokenizerMode === 'missing_ids') {
                return {};
              }
              if (tokenizerMode === 'long') {
                return { input_ids: { dims: [1, text.length * 10] } };
              }
              return { input_ids: { dims: [1, Math.max(1, text.length)] } };
            },
            async generate_from_ids(ids, opts2) {
              genIdsCalls.push({ ids, voice: opts2.voice });
              return { audio: new Float32Array([0.1, -0.1, 0.3]), sampling_rate: 24000 };
            },
          };
        },
      },
    };

    let workerMod;
    try {
      workerMod = await import('../../packages/ui/static/js/lib/kokoro-worker.js');
      workerMod.setKokoroRuntimeLoaderForTests(async () => mockRuntime);
      workerMod.setKokoroPhonemizerLoaderForTests(async () => {
        phonemizerAttempts += 1;
        if (phonemizerMode === 'invalid') {
          return { initialize: async () => {}, setVoice: async () => {} }; // missing getPhonemes
        }
        if (phonemizerMode === 'init_fail') {
          return {
            async initialize() { throw new Error('espeak wasm fetch failed'); },
            async setVoice() {},
            getPhonemes() { return []; },
          };
        }
        if (phonemizerMode === 'empty') {
          return {
            async initialize() {},
            async setVoice(lang) { setVoiceCalls.push(lang); },
            getPhonemes() {
              return [{ phonemes: '###', terminator: '', isSentenceEnd: false }];
            },
          };
        }
        return {
          async initialize() {},
          async setVoice(lang) { setVoiceCalls.push(lang); },
          getPhonemes(text) {
            if (text === 'LONG_PHONEMES') {
              return [
                { phonemes: 'uno dos tres cuatro cinco seis siete ocho nueve diez', terminator: '.', isSentenceEnd: true },
                { phonemes: 'once doce trece catorce quince dieciseis diecisiete', terminator: '.', isSentenceEnd: true },
              ];
            }
            return [{ phonemes: 'ˈola mˈundo', terminator: '', isSentenceEnd: true }];
          },
        };
      });

      const onMessage = listeners.get('message')?.[0];
      assert.equal(typeof onMessage, 'function');

      // 1. Invalid phonemizer exports -> error and phonemizerPromise resets
      await onMessage({ data: { type: 'synthesize', id: 101, text: 'Hola', voice: 'ef_dora' } });
      const err101 = workerMessages.find((m) => m.type === 'error' && m.id === 101);
      assert.ok(err101);
      assert.match(err101.error, /Failed to initialize multilingual Kokoro phonemizer/);
      const attemptsAfter101 = phonemizerAttempts;
      assert.ok(attemptsAfter101 >= 1, 'invalid phonemizer must be attempted at least once');

      // 2. initialize() rejection -> error and phonemizerPromise resets for subsequent retry
      phonemizerMode = 'init_fail';
      await onMessage({ data: { type: 'synthesize', id: 102, text: 'Hola', voice: 'ef_dora' } });
      const err102 = workerMessages.find((m) => m.type === 'error' && m.id === 102);
      assert.ok(err102);
      assert.match(err102.error, /espeak wasm fetch failed/);
      const attemptsAfter102 = phonemizerAttempts;
      assert.ok(attemptsAfter102 > attemptsAfter101, 'phonemizerPromise must reset and retry after invalid export');

      // 3. Retry succeeds after reset, but empty sanitized phonemes reject cleanly
      phonemizerMode = 'empty';
      await onMessage({ data: { type: 'synthesize', id: 103, text: 'Hola', voice: 'ef_dora' } });
      const err103 = workerMessages.find((m) => m.type === 'error' && m.id === 103);
      assert.ok(err103);
      assert.match(err103.error, /could not phonemize this text/);
      assert.ok(phonemizerAttempts > attemptsAfter102, 'phonemizerPromise must reset and retry after init failure');
      assert.deepEqual(setVoiceCalls, ['es']);

      // 4. Reset loader to valid phonemizer, test missing input_ids rejection
      workerMod.setKokoroPhonemizerLoaderForTests(async () => ({
        async initialize() {},
        async setVoice(lang) { setVoiceCalls.push(lang); },
        getPhonemes(text) {
          if (text === 'LONG_PHONEMES') {
            return [
              { phonemes: 'uno dos tres cuatro cinco seis siete ocho nueve diez', terminator: '.', isSentenceEnd: true },
              { phonemes: 'once doce trece catorce quince dieciseis diecisiete', terminator: '.', isSentenceEnd: true },
            ];
          }
          return [{ phonemes: 'ˈola mˈundo', terminator: '', isSentenceEnd: true }];
        },
      }));
      tokenizerMode = 'missing_ids';
      await onMessage({ data: { type: 'synthesize', id: 104, text: 'Bonjour', voice: 'ff_siwis' } });
      const err104 = workerMessages.find((m) => m.type === 'error' && m.id === 104);
      assert.ok(err104);
      assert.match(err104.error, /Failed to tokenize Kokoro phonemes/);

      // 5. Normal multilingual synthesis + multi-chunk phoneme splitting + audio stitching
      tokenizerMode = 'long';
      await onMessage({ data: { type: 'synthesize', id: 105, text: 'LONG_PHONEMES', voice: 'ef_dora' } });
      const audio105 = workerMessages.find((m) => m.type === 'audio' && m.id === 105);
      assert.ok(audio105, 'long phoneme input should split and stitch audio');
      assert.ok(genIdsCalls.length >= 2);
      assert.ok(audio105.wavBuffer instanceof ArrayBuffer);

      // 6. Long English text splitting (>250 chars) & load with preloadEspeak & cancel
      tokenizerMode = 'normal';
      const longEnglish = Array.from({ length: 45 }, (_, i) => `Sentence number ${i} has words.`).join(' ');
      await onMessage({ data: { type: 'synthesize', id: 106, text: longEnglish, voice: 'af_heart' } });
      assert.ok(workerMessages.some((m) => m.type === 'audio' && m.id === 106));
      assert.ok(genCalls.length >= 2);

      await onMessage({ data: { type: 'load', id: 107, preloadEspeak: true } });
      assert.ok(workerMessages.some((m) => m.type === 'loaded' && m.id === 107));

      await onMessage({ data: { type: 'cancel', id: 108 } });
      assert.ok(workerMessages.some((m) => m.type === 'canceled' && m.id === 108));
    } finally {
      workerMod?.setKokoroRuntimeLoaderForTests(null);
      workerMod?.setKokoroPhonemizerLoaderForTests(null);
      if (origSelf === undefined) delete globalThis.self;
      else globalThis.self = origSelf;
      if (origNavigatorDesc) Object.defineProperty(globalThis, 'navigator', origNavigatorDesc);
      else delete globalThis.navigator;
    }
  });

  it('verifies eSpeak lang/manifest.json voice parity and vendored WASM/data asset integrity', async () => {
    const fs = await import('node:fs');
    const path = await import('node:path');
    const { fileURLToPath } = await import('node:url');

    const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
    const catalogSrc = fs.readFileSync(
      path.join(repoRoot, 'packages/ui/static/js/lib/kokoro-catalog.js'),
      'utf8',
    );

    // Extract mapped voices from ESPEAK_VOICE_BY_LANG_PREFIX in kokoro-catalog.js
    const mapBlockMatch = catalogSrc.match(/ESPEAK_VOICE_BY_LANG_PREFIX\s*=\s*Object\.freeze\(\{([\s\S]*?)\}\)/);
    assert.ok(mapBlockMatch, 'ESPEAK_VOICE_BY_LANG_PREFIX must exist in kokoro-catalog.js');
    const mappedVoices = [...mapBlockMatch[1].matchAll(/:\s*'([^']+)'/g)].map((m) => m[1]);
    assert.deepEqual(mappedVoices.sort(), ['es', 'fr', 'hi', 'it', 'pt-br']);

    const espeakRoot = path.join(repoRoot, 'packages/ui/static/vendor/espeak-phonemizer');
    const manifestPath = path.join(espeakRoot, 'lang/manifest.json');
    const wasmPath = path.join(espeakRoot, 'engine/espeak-ng.wasm');
    const dataPath = path.join(espeakRoot, 'lang/data.data');

    assert.equal(fs.existsSync(manifestPath), true, 'lang/manifest.json must exist');
    assert.equal(fs.existsSync(wasmPath), true, 'engine/espeak-ng.wasm must exist');
    assert.equal(fs.existsSync(dataPath), true, 'lang/data.data must exist');

    const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
    assert.ok(Array.isArray(manifest.voices), 'manifest.voices must be an array');
    for (const voice of mappedVoices) {
      assert.ok(
        manifest.voices.includes(voice),
        `manifest.json must include mapped Kokoro eSpeak voice "${voice}"`,
      );
    }

    const wasmBytes = fs.readFileSync(wasmPath);
    assert.ok(wasmBytes.length > 0, 'espeak-ng.wasm must be non-empty');
    assert.deepEqual([...wasmBytes.subarray(0, 4)], [0x00, 0x61, 0x73, 0x6d], 'espeak-ng.wasm must have valid WASM magic header');

    const dataStat = fs.statSync(dataPath);
    assert.equal(
      dataStat.size,
      manifest.data.totalBytes,
      `lang/data.data size (${dataStat.size}) must match manifest.data.totalBytes (${manifest.data.totalBytes})`,
    );
    const computedBytes = Object.values(manifest.data.files).reduce(
      (maxEnd, entry) => Math.max(maxEnd, entry.offset + entry.length),
      0,
    );
    assert.equal(computedBytes, manifest.data.totalBytes, 'manifest.data.files byte spans must match totalBytes');
  });

  it('stores voice overrides by provider and language code across pair switches and migrates legacy maps deterministically', async () => {
    const langMod = await import('../../packages/ui/static/js/lib/language.js');
    const engine = await import('../../packages/ui/static/js/lib/speech-engine.js');
    const EN_ES = {
      id: 'en-es',
      base: { code: 'en', name: 'English', tts_locales: ['en-US'], tts_rate: 1.0 },
      target: { code: 'es', name: 'Spanish', tts_locales: ['es-ES'], tts_rate: 0.92 },
    };
    const EN_FR = {
      id: 'en-fr',
      base: { code: 'en', name: 'English', tts_locales: ['en-US'], tts_rate: 1.0 },
      target: { code: 'fr', name: 'French', tts_locales: ['fr-FR'], tts_rate: 0.92 },
    };
    const ES_EN = {
      id: 'es-en',
      base: { code: 'es', name: 'Spanish', tts_locales: ['es-ES'], tts_rate: 1.0 },
      target: { code: 'en', name: 'English', tts_locales: ['en-US'], tts_rate: 0.92 },
    };

    try {
      langMod.hydrateLanguage({ active: 'en-es', pairs: [EN_ES, EN_FR, ES_EN] });
      langMod.setVoiceOverrides({}, { persist: false });

      // Save English (base) and Spanish (target) in en-es under kokoro
      langMod.setVoiceOverride('base', 'bm_george', 'en-es', 'kokoro');
      langMod.setVoiceOverride('target', 'em_alex', 'en-es', 'kokoro');
      assert.deepEqual(langMod.getVoiceOverrides('kokoro'), { en: 'bm_george', es: 'em_alex' });

      // Switching to en-fr keeps English voice and does not leak Spanish to French
      assert.equal(langMod.getVoiceOverride('base', EN_FR, 'kokoro'), 'bm_george');
      assert.equal(langMod.getVoiceOverride('target', EN_FR, 'kokoro'), '');

      // Reversing pair to es-en carries Spanish voice to base and English voice to target
      assert.equal(langMod.getVoiceOverride('base', ES_EN, 'kokoro'), 'em_alex');
      assert.equal(langMod.getVoiceOverride('target', ES_EN, 'kokoro'), 'bm_george');

      // Prefetch key updates when language voice changes
      const prevAudio = globalThis.Audio;
      const prevFetch = globalThis.fetch;
      globalThis.Audio = class FakeAudio {};
      globalThis.fetch = async () => ({ ok: true });
      try {
        engine.updateTtsConfig({ provider: 'kokoro', ready: true, base_url: 'http://localhost:8880/v1', model: 'kokoro' });
        const keyBefore = engine.prefetchKey('Hola', 'target', 1.0, EN_ES);
        langMod.setVoiceOverride('target', 'ef_dora', EN_ES, 'kokoro');
        const keyAfter = engine.prefetchKey('Hola', 'target', 1.0, EN_ES);
        assert.notEqual(keyBefore, keyAfter);
        assert.ok(keyAfter.includes('|es|ef_dora|'));
      } finally {
        globalThis.Audio = prevAudio;
        globalThis.fetch = prevFetch;
      }

      // Deterministic legacy migration: active pair wins over other pairs, then sorted order
      langMod.setLanguagePair(EN_FR);
      langMod.setVoiceOverrides({
        kokoro: {
          'en-es': { base: 'af_heart', target: 'ef_dora' },
          'en-fr': { base: 'bm_george', target: 'ff_siwis' },
        },
      }, { persist: false, activePairId: 'en-fr' });
      assert.deepEqual(langMod.getVoiceOverrides('kokoro'), {
        en: 'bm_george',
        fr: 'ff_siwis',
        es: 'ef_dora',
      });
    } finally {
      langMod.setVoiceOverrides({}, { persist: false });
      engine.updateTtsConfig({ provider: 'browser', ready: true });
    }
  });

  it('routes unsupported remote Kokoro roles directly to Web Speech and updates Read Player fallback indicator', async () => {
    const langMod = await import('../../packages/ui/static/js/lib/language.js');
    const engine = await import('../../packages/ui/static/js/lib/speech-engine.js');
    const transport = await import('../../packages/ui/static/js/lib/speech-transport.js');
    const playerMod = await import('../../packages/ui/static/js/components/read-player.js');

    const EN_DE = {
      id: 'en-de',
      base: { code: 'en', name: 'English', tts_locales: ['en-US'], tts_rate: 1.0 },
      target: { code: 'de', name: 'German', tts_locales: ['de-DE'], tts_rate: 0.92 },
    };
    const EN_JA = {
      id: 'en-ja',
      base: { code: 'en', name: 'English', tts_locales: ['en-US'], tts_rate: 1.0 },
      target: { code: 'ja', name: 'Japanese', tts_locales: ['ja-JP'], tts_rate: 0.92 },
    };
    const EN_ZH = {
      id: 'en-zh',
      base: { code: 'en', name: 'English', tts_locales: ['en-US'], tts_rate: 1.0 },
      target: { code: 'zh', name: 'Chinese', tts_locales: ['zh-CN'], tts_rate: 0.92 },
    };

    const origFetch = globalThis.fetch;
    const origAudio = globalThis.Audio;
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;
    const origDoc = globalThis.document;
    const origSynth = globalThis.window?.speechSynthesis;

    const fetchCalls = [];
    const spokenTexts = [];
    const fakeEls = {
      '#player-voice': { innerHTML: '', value: '', dataset: {}, setAttribute() {} },
      '#player-base-voice': { innerHTML: '', value: '', dataset: {}, setAttribute() {} },
      '#player-voice-label': { textContent: '' },
      '#player-base-voice-label': { textContent: '' },
      '#player-voices-note': { hidden: true, textContent: '' },
    };

    globalThis.fetch = async (url, init) => {
      fetchCalls.push({ url, init });
      return { ok: true, status: 200, headers: new Headers(), blob: async () => new Blob(['audio']) };
    };
    globalThis.Audio = class {
      constructor(src) { this.src = src; this.playbackRate = 1; }
      play() { setTimeout(() => this.onended?.(), 2); return Promise.resolve(); }
      pause() {}
    };
    URL.createObjectURL = () => 'blob:kokoro-test';
    URL.revokeObjectURL = () => {};
    globalThis.document = { querySelector: (sel) => fakeEls[sel] || null };
    if (globalThis.window) {
      globalThis.window.speechSynthesis = {
        getVoices: () => [
          { name: 'Anna', voiceURI: 'Anna', lang: 'de-DE', localService: true },
          { name: 'Samantha', voiceURI: 'Samantha', lang: 'en-US', localService: true },
        ],
        speak: (u) => { spokenTexts.push(u.text); setTimeout(() => { u.onstart?.(); u.onend?.(); }, 2); },
        cancel: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
      };
    }

    try {
      langMod.hydrateLanguage({ active: 'en-de', pairs: [EN_DE, EN_JA, EN_ZH] });
      engine.setSpeechPair(EN_DE);
      engine.updateTtsConfig({
        provider: 'kokoro',
        ready: true,
        base_url: 'http://localhost:8880/v1',
        model: 'kokoro',
        voices: [{ id: 'af_heart', name: 'Heart', lang: 'en' }],
      });

      // Remote Kokoro: unsupported de/ko/ru/ar -> browser, supported en/ja/zh -> kokoro
      assert.equal(engine.isNeuralRoleSupported('target', EN_DE), false);
      assert.equal(engine.isNeuralRoleSupported('base', EN_DE), true);
      assert.equal(engine.effectiveProviderForRole('target', EN_DE), 'browser');
      assert.equal(engine.effectiveProviderForRole('base', EN_DE), 'kokoro');
      assert.equal(engine.isNeuralRoleSupported('target', EN_JA), true);
      assert.equal(engine.isNeuralRoleSupported('target', EN_ZH), true);

      // Probed remote voice advertising German enables remote Kokoro for German
      assert.equal(
        engine.effectiveProviderForRole('target', EN_DE, {
          provider: 'kokoro',
          remoteVoices: [{ id: 'gf_custom', lang: 'de-DE' }],
        }),
        'kokoro',
      );

      // Speaking German run routes directly to Web Speech with ZERO /api/tts/speak calls
      let fellBack = false;
      const deRes = await transport.speakWithFallback({
        text: 'Guten Tag',
        role: 'target',
        rate: 1.0,
        pair: EN_DE,
        onFallbackToWebSpeech: () => { fellBack = true; },
      });
      assert.equal(deRes.status, 'ok');
      assert.equal(fellBack, true);
      assert.equal(fetchCalls.length, 0);
      assert.deepEqual(spokenTexts, ['Guten Tag']);

      // Speaking English run calls /api/tts/speak
      const enRes = await transport.speakWithFallback({
        text: 'Good day',
        role: 'base',
        rate: 1.0,
        pair: EN_DE,
      });
      assert.equal(enRes.status, 'ok');
      assert.equal(fetchCalls.length, 1);

      // Read Player Voices popover populates Browser voices for German + Kokoro for English + fallback note
      playerMod.syncPlayerVoiceOptions();
      assert.match(fakeEls['#player-voice'].innerHTML, /Anna/);
      assert.match(fakeEls['#player-voice-label'].textContent, /Browser fallback/i);
      assert.match(fakeEls['#player-base-voice'].innerHTML, /Kokoro: Auto/);
      assert.equal(fakeEls['#player-voices-note'].hidden, false);
      assert.match(fakeEls['#player-voices-note'].textContent, /German.*Browser Web Speech/i);
    } finally {
      engine.updateTtsConfig({ provider: 'browser', ready: true });
      globalThis.fetch = origFetch;
      globalThis.Audio = origAudio;
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
      globalThis.document = origDoc;
      if (globalThis.window) globalThis.window.speechSynthesis = origSynth;
    }
  });

  it('resolves live reader rate via getRate after pending neural load, multiple changes, fallback, and static-rate callers', async () => {
    const langMod = await import('../../packages/ui/static/js/lib/language.js');
    const engine = await import('../../packages/ui/static/js/lib/speech-engine.js');
    const transport = await import('../../packages/ui/static/js/lib/speech-transport.js');

    const EN_ES = {
      id: 'en-es',
      base: { code: 'en', name: 'English', tts_locales: ['en-US'], tts_rate: 1.0 },
      target: { code: 'es', name: 'Spanish', tts_locales: ['es-ES'], tts_rate: 1.0 },
    };

    const origFetch = globalThis.fetch;
    const origAudio = globalThis.Audio;
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;
    const origSynth = globalThis.window?.speechSynthesis;

    const playedRates = [];
    const webSpeechRates = [];
    let resolveFetch = null;
    let failNextFetch = false;

    globalThis.fetch = () => new Promise((resolve, reject) => {
      if (failNextFetch) {
        resolveFetch = () => reject(new Error('network down'));
      } else {
        resolveFetch = () => resolve({
          ok: true,
          status: 200,
          headers: new Headers(),
          blob: async () => new Blob(['audio']),
        });
      }
    });
    globalThis.Audio = class {
      constructor(src) { this.src = src; this.playbackRate = 1; }
      play() {
        playedRates.push(this.playbackRate);
        setTimeout(() => this.onended?.(), 2);
        return Promise.resolve();
      }
      pause() {}
    };
    URL.createObjectURL = () => 'blob:live-rate-test';
    URL.revokeObjectURL = () => {};
    if (globalThis.window) {
      globalThis.window.speechSynthesis = {
        getVoices: () => [{ name: 'Monica', voiceURI: 'Monica', lang: 'es-ES', localService: true }],
        speak: (u) => { webSpeechRates.push(u.rate); setTimeout(() => { u.onstart?.(); u.onend?.(); }, 2); },
        cancel: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
      };
    }

    try {
      langMod.hydrateLanguage({ active: 'en-es', pairs: [EN_ES] });
      engine.setSpeechPair(EN_ES);
      engine.updateTtsConfig({
        provider: 'kokoro',
        ready: true,
        base_url: 'http://localhost:8880/v1',
        model: 'kokoro',
      });

      // 1. Multiple mid-load rate changes resolve to the latest rate when neural audio starts
      let currentRate = 1.0;
      const p1 = transport.speakWithFallback({
        text: 'Hola mundo uno',
        role: 'target',
        rate: currentRate,
        getRate: () => currentRate,
        pair: EN_ES,
      });
      await new Promise((r) => setTimeout(r, 5));
      currentRate = 1.2;
      currentRate = 1.5;
      resolveFetch();
      assert.equal((await p1).status, 'ok');
      assert.equal(playedRates[0], 1.5);

      // 2. Non-finite getRate falls back to numeric rate
      const p2 = transport.speakWithFallback({
        text: 'Hola mundo dos',
        role: 'target',
        rate: 0.75,
        getRate: () => Number.NaN,
        pair: EN_ES,
      });
      await new Promise((r) => setTimeout(r, 5));
      resolveFetch();
      assert.equal((await p2).status, 'ok');
      assert.equal(playedRates[1], 0.75);

      // 3. Static-rate caller without getRate uses numeric rate
      const p3 = transport.speakWithFallback({
        text: 'Hola mundo tres',
        role: 'target',
        rate: 0.9,
        pair: EN_ES,
      });
      await new Promise((r) => setTimeout(r, 5));
      resolveFetch();
      assert.equal((await p3).status, 'ok');
      assert.equal(playedRates[2], 0.9);

      // 4. Web Speech fallback after a mid-load rate change uses the latest live rate
      failNextFetch = true;
      currentRate = 1.0;
      const p4 = transport.speakWithFallback({
        text: 'Hola mundo cuatro',
        role: 'target',
        rate: currentRate,
        getRate: () => currentRate,
        pair: EN_ES,
      });
      await new Promise((r) => setTimeout(r, 5));
      currentRate = 1.2;
      resolveFetch();
      assert.equal((await p4).status, 'ok');
      assert.equal(webSpeechRates[0], 1.2);
    } finally {
      engine.clearPrefetchCache();
      engine.updateTtsConfig({ provider: 'browser', ready: true });
      globalThis.fetch = origFetch;
      globalThis.Audio = origAudio;
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
      if (globalThis.window) globalThis.window.speechSynthesis = origSynth;
    }
  });
});

describe('Wave 39: syncTtsConfig same-provider restarts and external cancel guard', () => {
  it('restarts active neural read-aloud on same-provider voice, model, and base_url saves without restarting on unchanged duplicates', async () => {
    const engine = await import('../../packages/ui/static/js/lib/speech-engine.js');
    const readerMod = await import('../../packages/ui/static/js/lib/speech-reader.js');

    const origFetch = globalThis.fetch;
    const origAudio = globalThis.Audio;
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;

    const pendingFetches = [];
    globalThis.fetch = (url, opts = {}) => {
      if (url === '/api/tts/speak') {
        const body = JSON.parse(opts.body);
        return new Promise((resolve, reject) => {
          const entry = {
            body,
            signal: opts.signal,
            resolve: () => resolve({
              ok: true,
              status: 200,
              headers: new Headers(),
              blob: async () => new Blob(['audio']),
            }),
          };
          pendingFetches.push(entry);
          opts.signal?.addEventListener('abort', () => {
            reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }));
          }, { once: true });
        });
      }
      return Promise.resolve({ ok: true, status: 200, headers: new Headers(), json: async () => ({}) });
    };
    const audioInstances = [];
    globalThis.Audio = class {
      constructor(src) { this.src = src; this.playbackRate = 1; audioInstances.push(this); }
      play() { return Promise.resolve(); }
      pause() {}
    };
    URL.createObjectURL = () => 'blob:sync-tts-test';
    URL.revokeObjectURL = () => {};

    try {
      setLanguagePair(EN_ES_PAIR);
      engine.setSpeechPair(EN_ES_PAIR);
      readerMod.syncTtsConfig({
        provider: 'kokoro',
        ready: true,
        base_url: 'http://localhost:8880/v1',
        model: 'kokoro',
        voices: { kokoro: { es: 'ef_dora', en: 'af_heart' } },
      });

      const s1 = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'Hola mundo')]);
      proseSentences = [s1];

      const readPromise = readerMod.readAloud(s1);
      assert.equal(pendingFetches.length, 1);
      assert.equal(pendingFetches[0].body.voice, 'ef_dora');
      assert.equal(reader.engaged, true);

      // 1. Same-provider voice change aborts in-flight fetch and restarts at current run
      readerMod.syncTtsConfig({
        provider: 'kokoro',
        ready: true,
        base_url: 'http://localhost:8880/v1',
        model: 'kokoro',
        voices: { kokoro: { es: 'em_alex', en: 'af_heart' } },
      });
      await readPromise;
      assert.equal(pendingFetches[0].signal.aborted, true);
      assert.equal(pendingFetches.length, 2);
      assert.equal(pendingFetches[1].body.voice, 'em_alex');
      assert.equal(reader.engaged, true);

      // 2. Duplicate unchanged syncTtsConfig call does NOT restart playback
      readerMod.syncTtsConfig({
        provider: 'kokoro',
        ready: true,
        base_url: 'http://localhost:8880/v1',
        model: 'kokoro',
        voices: { kokoro: { es: 'em_alex', en: 'af_heart' } },
      });
      assert.equal(pendingFetches.length, 2);
      assert.equal(pendingFetches[1].signal.aborted, false);

      // 3. Same-provider model change restarts playback
      readerMod.syncTtsConfig({
        provider: 'kokoro',
        ready: true,
        base_url: 'http://localhost:8880/v1',
        model: 'kokoro-v2',
        voices: { kokoro: { es: 'em_alex', en: 'af_heart' } },
      });
      assert.equal(pendingFetches[1].signal.aborted, true);
      assert.equal(pendingFetches.length, 3);
      assert.equal(reader.engaged, true);

      // 4. Same-provider base_url change restarts playback
      readerMod.syncTtsConfig({
        provider: 'kokoro',
        ready: true,
        base_url: 'http://localhost:9999/v1',
        model: 'kokoro-v2',
        voices: { kokoro: { es: 'em_alex', en: 'af_heart' } },
      });
      assert.equal(pendingFetches[2].signal.aborted, true);
      assert.equal(pendingFetches.length, 4);
      assert.equal(reader.engaged, true);

      // Resolve latest fetch and finish playback cleanly
      pendingFetches[3].resolve();
      for (let i = 0; i < 20 && audioInstances.length === 0; i += 1) {
        await new Promise((r) => setTimeout(r, 5));
      }
      assert.equal(audioInstances.length, 1);
      audioInstances[0].onended?.();
      for (let i = 0; i < 40 && reader.state !== 'idle'; i += 1) {
        await new Promise((r) => setTimeout(r, 10));
      }
      assert.equal(reader.state, 'idle');
    } finally {
      readerMod.stopReading({ announceStatus: false });
      engine.clearPrefetchCache();
      readerMod.syncTtsConfig({ provider: 'browser', ready: true });
      globalThis.fetch = origFetch;
      globalThis.Audio = origAudio;
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
    }
  });

  it('pauses reader and notifies player UI when external clearPrefetchCache aborts an active synthesis request', async () => {
    const engine = await import('../../packages/ui/static/js/lib/speech-engine.js');
    const readerMod = await import('../../packages/ui/static/js/lib/speech-reader.js');

    const origFetch = globalThis.fetch;
    const origAudio = globalThis.Audio;
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;

    let uiSyncCount = 0;
    readerMod.registerPlayerHooks({ onUiSync: () => { uiSyncCount += 1; } });

    const fetchSignals = [];
    globalThis.fetch = (url, opts = {}) => {
      if (url === '/api/tts/speak') {
        fetchSignals.push(opts.signal);
        return new Promise((_resolve, reject) => {
          opts.signal?.addEventListener('abort', () => {
            reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }));
          }, { once: true });
        });
      }
      return Promise.resolve({ ok: true, status: 200, headers: new Headers(), json: async () => ({}) });
    };
    globalThis.Audio = class {
      constructor(src) { this.src = src; this.playbackRate = 1; }
      play() { return Promise.resolve(); }
      pause() {}
    };
    URL.createObjectURL = () => 'blob:external-cancel-test';
    URL.revokeObjectURL = () => {};

    try {
      setLanguagePair(EN_ES_PAIR);
      engine.setSpeechPair(EN_ES_PAIR);
      readerMod.syncTtsConfig({
        provider: 'kokoro',
        ready: true,
        base_url: 'http://localhost:8880/v1',
        model: 'kokoro',
      });

      const s1 = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'Buenos días')]);
      proseSentences = [s1];

      const readPromise = readerMod.readAloud(s1);
      assert.equal(fetchSignals.length, 1);
      assert.equal(reader.engaged, true);

      const syncsBefore = uiSyncCount;
      engine.clearPrefetchCache();
      await readPromise;

      assert.equal(fetchSignals[0].aborted, true);
      assert.equal(reader.state, 'paused');
      assert.equal(s1.classList.contains('speaking-paused'), true);
      assert.ok(uiSyncCount > syncsBefore, 'player UI must be notified when external cancel pauses playback');
    } finally {
      readerMod.stopReading({ announceStatus: false });
      engine.clearPrefetchCache();
      readerMod.syncTtsConfig({ provider: 'browser', ready: true });
      globalThis.fetch = origFetch;
      globalThis.Audio = origAudio;
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
    }
  });
});

describe('Wave 49A: unified loading state for all neural TTS providers', () => {
  it('enters loading state for uncached remote neural providers, gates download percent, transitions on ready/fallback, skips cached runs, and cancels on toggle', async () => {
    const engine = await import('../../packages/ui/static/js/lib/speech-engine.js');
    const readerMod = await import('../../packages/ui/static/js/lib/speech-reader.js');
    const readPlayerMod = await import('../../packages/ui/static/js/components/read-player.js');
    const neural = await import('../../packages/ui/static/js/lib/browser-neural-tts.js');

    const origFetch = globalThis.fetch;
    const origAudio = globalThis.Audio;
    const origSynth = window.speechSynthesis;
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;

    const bar = new FakeEl('div');
    bar.hidden = true;
    const headerBtn = new FakeEl('button', [], 'Read aloud');
    const toggleBtn = new FakeEl('button', [], 'Pause');
    const posEl = new FakeEl('span');
    const prevBtn = new FakeEl('button');
    const nextBtn = new FakeEl('button');
    mockElements.set('#read-player', bar);
    mockElements.set('#btn-read-aloud', headerBtn);
    mockElements.set('#player-toggle', toggleBtn);
    mockElements.set('#player-pos', posEl);
    mockElements.set('#player-prev', prevBtn);
    mockElements.set('#player-next', nextBtn);
    readerMod.registerPlayerHooks({ onUiSync: readPlayerMod.syncPlayerUi });

    const { synth, state: synthState } = createMockSynth([
      { name: 'Spanish Local', lang: 'es-ES', voiceURI: 'es-1', localService: true },
    ]);
    window.speechSynthesis = synth;

    // Put browser_neural in a downloading state to verify remote providers do NOT show ONNX download %
    neural.setBrowserNeuralWorkerFactory(() => ({
      addEventListener(type, fn) {
        if (type === 'message') {
          setTimeout(() => fn({ data: { type: 'status', status: 'downloading', progress: 42 } }), 0);
        }
      },
      removeEventListener() {},
      postMessage() {},
      terminate() {},
    }));
    neural.preloadBrowserNeuralModel().catch(() => {});
    await new Promise((r) => setTimeout(r, 15));

    const pendingFetches = [];
    let aborted = false;
    let fetchMode = 'manual';
    let lastAudio = null;

    globalThis.fetch = (url, opts = {}) => {
      if (url === '/api/tts/speak') {
        if (fetchMode === 'fail') {
          return Promise.resolve({ ok: false, status: 500, headers: new Headers(), text: async () => 'err' });
        }
        let text = '';
        try { text = JSON.parse(opts.body || '{}').text || ''; } catch {}
        return new Promise((resolve, reject) => {
          pendingFetches.push({
            text,
            resolve: () => resolve({
              ok: true,
              status: 200,
              headers: new Headers({ 'content-type': 'audio/mpeg' }),
              blob: async () => new Blob(['audio']),
            }),
            reject,
          });
          opts.signal?.addEventListener('abort', () => {
            aborted = true;
            reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }));
          }, { once: true });
        });
      }
      return Promise.resolve({ ok: true, status: 200, headers: new Headers(), json: async () => ({}) });
    };
    globalThis.Audio = class FakeAudio {
      constructor(src) {
        this.src = src;
        this.playbackRate = 1;
        this.onended = null;
        this.onerror = null;
        lastAudio = this;
      }
      play() { return Promise.resolve(); }
      pause() {}
    };
    URL.createObjectURL = () => 'blob:wave49a-remote';
    URL.revokeObjectURL = () => {};

    try {
      setLanguagePair(EN_ES_PAIR);
      engine.setSpeechPair(EN_ES_PAIR);
      engine.clearPrefetchCache();
      readerMod.syncTtsConfig({
        provider: 'openai',
        ready: true,
        model: 'tts-1',
        base_url: 'https://api.openai.com/v1',
        voices: [{ id: 'alloy', name: 'Alloy', lang: 'en' }],
      });

      const s1 = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'Hola mundo')]);
      const s2 = new FakeEl('span', ['sent'], '', [new FakeEl('span', ['es'], 'Hasta luego')]);
      proseSentences = [s1, s2];

      // 1. Uncached remote neural starts in loading state with proper UI and no ONNX download %
      const p1 = readerMod.readAloud(s1);
      await new Promise((r) => setTimeout(r, 15));
      assert.equal(readerMod.reader.state, 'loading');
      assert.equal(headerBtn.textContent, 'Loading…');
      assert.equal(headerBtn.getAttribute('aria-busy'), 'true');
      assert.equal(posEl.textContent, 'Loading voice…');
      assert.equal(bar.classList.contains('is-loading'), true);
      assert.equal(prevBtn.getAttribute('aria-disabled'), 'true');
      assert.equal(nextBtn.getAttribute('aria-disabled'), 'true');

      // Resolving the active sentence fetch transitions to playing and clears loading UI
      const s1Fetch = pendingFetches.find((f) => f.text === 'Hola mundo');
      assert.ok(s1Fetch, 'expected active /api/tts/speak request for first sentence');
      s1Fetch.resolve();
      await new Promise((r) => setTimeout(r, 20));
      assert.equal(readerMod.reader.state, 'playing');
      assert.equal(headerBtn.textContent, 'Pause');
      assert.equal(headerBtn.getAttribute('aria-busy'), null);
      assert.equal(bar.classList.contains('is-loading'), false);
      assert.equal(posEl.textContent, '1 / 2');

      readerMod.stopReading({ announceStatus: false });
      await p1;

      // 2. Cached run skips loading and enters playing immediately
      const pCached = readerMod.readAloud(s1);
      assert.equal(readerMod.reader.state, 'playing');
      assert.equal(bar.classList.contains('is-loading'), false);
      readerMod.stopReading({ announceStatus: false });
      await pCached;

      // 3. Toggle while loading aborts in-flight HTTP request and returns to idle
      engine.clearPrefetchCache();
      aborted = false;
      const pCancel = readerMod.readAloud(s1);
      await new Promise((r) => setTimeout(r, 15));
      assert.equal(readerMod.reader.state, 'loading');
      readerMod.toggleReading();
      await pCancel;
      assert.equal(aborted, true);
      assert.equal(readerMod.reader.state, 'idle');

      // 4. Fallback to Web Speech transitions from loading to playing
      engine.clearPrefetchCache();
      fetchMode = 'fail';
      synthState.spoken.length = 0;
      const pFallback = readerMod.readAloud(s1);
      await new Promise((r) => setTimeout(r, 30));
      assert.equal(readerMod.reader.state, 'playing');
      assert.equal(bar.classList.contains('is-loading'), false);
      assert.ok(synthState.spoken.length >= 1);
      readerMod.stopReading({ announceStatus: false });
      await pFallback;
      void lastAudio;
    } finally {
      readerMod.stopReading({ announceStatus: false });
      engine.clearPrefetchCache();
      readerMod.syncTtsConfig({ provider: 'browser', ready: true });
      neural.resetBrowserNeuralForTests();
      window.speechSynthesis = origSynth;
      globalThis.fetch = origFetch;
      globalThis.Audio = origAudio;
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
    }
  });
});




import { describe, it, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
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
  addEventListener(evt, fn) { (this._listeners[evt] ||= []).push(fn); }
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
  getElementById() {
    return null;
  },
  querySelector(sel) {
    if (sel === '#toasts') return toastBox;
    return null;
  },
  querySelectorAll(sel) {
    if (sel === '#prose .sent') return proseSentences;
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
  };
  return { synth, state };
}

globalThis.window = {
  speechSynthesis: createMockSynth().synth,
  addEventListener() {},
};

const {
  listVoicesFor,
  pickVoiceFor,
  scoreVoice,
  setLanguagePair,
  setVoiceOverride,
} = await import('../../packages/ui/static/js/lib/language.js');

const {
  chunkTextForSpeech,
  pickVoice,
  speakChunkWebSpeech,
  speakViaWebSpeech,
} = await import('../../packages/ui/static/js/lib/speech-engine.js');

const {
  readAloud,
  reader,
  speak,
  stopReading,
} = await import('../../packages/ui/static/js/lib/speech-reader.js');

const speechBarrel = await import('../../packages/ui/static/js/lib/speech.js');
const readPlayer = await import('../../packages/ui/static/js/components/read-player.js');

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
  setLanguagePair(EN_ES_PAIR);
  setVoiceOverride('target', '');
  setVoiceOverride('base', '');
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
  it('has no circular import between speech.js and read-player.js', () => {
    const readPlayerSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/components/read-player.js'),
      'utf8',
    );
    assert.equal(
      /from\s+['"]\.\.\/lib\/speech\.js['"]/.test(readPlayerSrc),
      false,
      'read-player.js must not import from lib/speech.js',
    );
    assert.strictEqual(speechBarrel.PLAYER_TOGGLE_ARIA_LABELS, readPlayer.PLAYER_TOGGLE_ARIA_LABELS);
    assert.strictEqual(speechBarrel.formatPlaybackSpeedAriaLabel, readPlayer.formatPlaybackSpeedAriaLabel);
    assert.equal(speechBarrel.PLAYER_TOGGLE_ARIA_LABELS.play, 'Play read aloud (R)');
    assert.equal(speechBarrel.PLAYER_TOGGLE_ARIA_LABELS.pause, 'Pause read aloud (R)');
    assert.equal(speechBarrel.formatPlaybackSpeedAriaLabel('1.2×'), 'Playback speed 1.2×');
  });
});

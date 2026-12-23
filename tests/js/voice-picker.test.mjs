import test from 'node:test';
import assert from 'node:assert/strict';

import {
  DEFAULT_REMOTE_VOICES,
  browserAutoLabel,
  engineLabelFor,
  fillGroupedSelect,
} from '../../packages/ui/static/js/lib/voice-picker.js';
import { setPreferOnlineBrowserVoices } from '../../packages/ui/static/js/lib/language.js';
import { runWebSpeechUtterance } from '../../packages/ui/static/js/lib/speech-web.js';

function makeMockSelect() {
  return {
    innerHTML: '',
    value: '',
    dataset: {},
    setCount: 0,
    get htmlWrites() { return this.setCount; },
  };
}

function makeTrackedSelect() {
  let html = '';
  let writes = 0;
  return {
    dataset: {},
    value: '',
    get innerHTML() { return html; },
    set innerHTML(v) {
      writes += 1;
      html = v;
    },
    get htmlWrites() { return writes; },
  };
}

test('voice-picker: DEFAULT_REMOTE_VOICES has 9 canonical voices and engineLabelFor maps providers', () => {
  assert.equal(DEFAULT_REMOTE_VOICES.length, 9);
  assert.deepEqual(
    DEFAULT_REMOTE_VOICES.map((v) => v.id),
    ['alloy', 'ash', 'coral', 'echo', 'fable', 'nova', 'onyx', 'sage', 'shimmer'],
  );
  assert.equal(engineLabelFor('browser_neural'), 'Kokoro ONNX');
  assert.equal(engineLabelFor('kokoro'), 'Kokoro');
  assert.equal(engineLabelFor('openedai'), 'OpenedAI');
  assert.equal(engineLabelFor('openai'), 'OpenAI');
  assert.equal(engineLabelFor('custom'), 'Neural');
});

test('voice-picker: browserAutoLabel reflects prefer-online preference', () => {
  setPreferOnlineBrowserVoices(false);
  assert.equal(browserAutoLabel(), 'Auto (highest-ranked browser voice)');
  setPreferOnlineBrowserVoices(true);
  assert.equal(browserAutoLabel(), 'Auto (prefer online browser voice)');
  setPreferOnlineBrowserVoices(false);
});

test('voice-picker: fillGroupedSelect renders groups, unknown saved voice, and skips redundant DOM rebuilds', () => {
  const sel = makeTrackedSelect();
  const opts = {
    autoLabel: 'Auto',
    groups: [
      { label: 'Spanish voices', options: [{ value: 'es-1', label: 'Elena' }] },
      { label: 'Empty group', options: [] },
    ],
  };

  fillGroupedSelect(sel, opts, 'es-1');
  assert.equal(sel.htmlWrites, 1);
  assert.equal(sel.value, 'es-1');
  assert.match(sel.innerHTML, /<optgroup label="Spanish voices">/);
  assert.doesNotMatch(sel.innerHTML, /Empty group/);

  // Same options + known value => no DOM rewrite
  fillGroupedSelect(sel, opts, '');
  assert.equal(sel.htmlWrites, 1);
  assert.equal(sel.value, '');

  // Unknown saved value => appends fallback option using formatUnknownLabel
  fillGroupedSelect(
    sel,
    { ...opts, formatUnknownLabel: (val) => `Custom: ${val}` },
    'legacy-voice',
  );
  assert.equal(sel.htmlWrites, 2);
  assert.match(sel.innerHTML, /Custom: legacy-voice/);
  assert.equal(sel.value, 'legacy-voice');
});

test('speech-web: runWebSpeechUtterance retries with local fallback voice on synthesis-failed', async () => {
  const prevWindow = globalThis.window;
  const prevUtt = globalThis.SpeechSynthesisUtterance;
  const spoken = [];
  const onlineVoice = { name: 'Online ES', lang: 'es-ES', localService: false, voiceURI: 'online-es' };
  const localVoice = { name: 'Local ES', lang: 'es-ES', localService: true, voiceURI: 'local-es' };

  class FakeUtterance {
    constructor(text) {
      this.text = text;
      this.lang = '';
      this.voice = null;
      this.rate = 1;
    }
  }

  globalThis.SpeechSynthesisUtterance = FakeUtterance;
  globalThis.window = {
    speechSynthesis: {
      speaking: false,
      pending: false,
      paused: false,
      getVoices: () => [onlineVoice, localVoice],
      cancel: () => {},
      speak: (u) => {
        spoken.push(u.voice?.name || 'default');
        queueMicrotask(() => {
          if (spoken.length === 1) {
            u.onerror?.({ error: 'synthesis-failed' });
          } else {
            u.onstart?.();
            u.onend?.();
          }
        });
      },
    },
  };

  try {
    const events = [];
    const res = await runWebSpeechUtterance({
      text: 'Hola mundo',
      role: 'target',
      rate: 1.0,
      voiceOverride: onlineVoice,
      startupTimeoutMs: 200,
      enableWatchdog: true,
      onStart: (u) => events.push(`start:${u.voice?.name}`),
      onEnd: (u) => events.push(`end:${u.voice?.name}`),
    });
    assert.equal(res.status, 'ok');
    assert.deepEqual(spoken, ['Online ES', 'Local ES']);
    assert.deepEqual(events, ['start:Local ES', 'end:Local ES']);
  } finally {
    globalThis.window = prevWindow;
    globalThis.SpeechSynthesisUtterance = prevUtt;
  }
});

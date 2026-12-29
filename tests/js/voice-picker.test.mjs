import test from 'node:test';
import assert from 'node:assert/strict';

import {
  DEFAULT_REMOTE_VOICES,
  browserAutoLabel,
  buildNeuralVoiceSelectOptions,
  engineLabelFor,
  fillGroupedSelect,
  formatNeuralVoiceLabel,
  formatUnsupportedLangFallbackNotice,
  inferNeuralVoiceLang,
  populateRoleVoiceSelect,
} from '../../packages/ui/static/js/lib/voice-picker.js';
import {
  resolveVoiceOverride,
  setPreferOnlineBrowserVoices,
} from '../../packages/ui/static/js/lib/language.js';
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

test('voice-picker: buildNeuralVoiceSelectOptions groups matching language first, preserves language labels, and infers Kokoro prefixes', () => {
  const kokoroVoices = [
    { id: 'af_heart', name: 'Heart (US English)', lang: 'en' },
    { id: 'ff_siwis', name: 'Siwis (French)', lang: 'fr' },
    { id: 'ef_dora', name: 'Dora (Spanish)', lang: 'es' },
    { id: 'em_alex', name: 'Alex (Spanish)', lang: 'es' },
  ];

  const settingsOpts = buildNeuralVoiceSelectOptions(kokoroVoices, {
    langCode: 'es',
    langLabel: 'Spanish',
    provider: 'browser_neural',
  });
  assert.deepEqual(settingsOpts.flatOptions, []);
  assert.deepEqual(
    settingsOpts.groups.map((g) => g.label),
    ['Spanish voices', 'Other languages'],
  );
  assert.deepEqual(
    settingsOpts.groups[0].options,
    [
      { value: 'ef_dora', label: 'Dora (Spanish) (es)' },
      { value: 'em_alex', label: 'Alex (Spanish) (es)' },
    ],
  );
  assert.deepEqual(
    settingsOpts.groups[1].options.map((o) => o.value),
    ['af_heart', 'ff_siwis'],
  );

  // Read Player adds engine prefix while keeping language tags
  const playerOpts = buildNeuralVoiceSelectOptions(kokoroVoices, {
    langCode: 'es',
    langLabel: 'Spanish',
    provider: 'browser_neural',
    labelPrefix: 'Kokoro ONNX: ',
  });
  assert.equal(playerOpts.groups[0].options[0].label, 'Kokoro ONNX: Dora (Spanish) (es)');
  assert.equal(playerOpts.groups[1].options[0].label, 'Kokoro ONNX: Heart (US English) (en)');

  // Remote Kokoro server voices without explicit lang infer language from voice prefix
  assert.equal(inferNeuralVoiceLang({ id: 'ef_dora', name: 'ef_dora', lang: '' }, 'kokoro'), 'es');
  assert.equal(inferNeuralVoiceLang({ id: 'jf_alpha', name: 'jf_alpha', lang: '' }, 'kokoro'), 'ja');
  assert.equal(inferNeuralVoiceLang({ id: 'ef_dora', name: 'ef_dora', lang: '' }, 'openai'), '');
  assert.equal(
    formatNeuralVoiceLabel({ id: 'ef_dora', name: 'ef_dora', lang: '' }, { provider: 'kokoro', labelPrefix: 'Kokoro: ' }),
    'Kokoro: ef_dora (es)',
  );

  const mixedRemote = buildNeuralVoiceSelectOptions(
    [
      { id: 'es-elena', name: 'Elena', lang: 'es_ES' },
      { id: 'fr-claire', name: 'Claire', lang: 'fr-FR' },
      { id: 'alloy', name: 'Alloy', lang: '' },
    ],
    { langCode: 'es', langLabel: 'Spanish', provider: 'openedai' },
  );
  assert.deepEqual(
    mixedRemote.groups.map((g) => g.label),
    ['Spanish voices', 'Other languages', 'Other voices'],
  );
  assert.equal(mixedRemote.groups[0].options[0].label, 'Elena (es-ES)');
  assert.equal(mixedRemote.groups[2].options[0].label, 'Alloy');

  // Untagged multilingual OpenAI voices remain flat without empty groups
  const openaiOpts = buildNeuralVoiceSelectOptions(DEFAULT_REMOTE_VOICES, {
    langCode: 'es',
    langLabel: 'Spanish',
    provider: 'openai',
  });
  assert.deepEqual(openaiOpts.groups, []);
  assert.equal(openaiOpts.flatOptions.length, DEFAULT_REMOTE_VOICES.length);
});

test('voice-picker: resolveVoiceOverride resolves provider buckets, legacy pair maps, and flat maps without mutating global state', () => {
  const enJa = {
    id: 'en-ja',
    base: { code: 'en', name: 'English' },
    target: { code: 'ja', name: 'Japanese' },
  };
  const enEs = {
    id: 'en-es',
    base: { code: 'en', name: 'English' },
    target: { code: 'es', name: 'Spanish' },
  };

  // Provider-bucketed language map
  const byProvider = {
    kokoro: { es: 'ef_dora', en: 'af_heart' },
    browser: { ja: 'Kyoko' },
  };
  assert.equal(resolveVoiceOverride(byProvider, 'target', enEs, 'kokoro'), 'ef_dora');
  assert.equal(resolveVoiceOverride(byProvider, 'base', enEs, 'kokoro'), 'af_heart');
  assert.equal(resolveVoiceOverride(byProvider, 'target', enJa, 'browser'), 'Kyoko');
  assert.equal(resolveVoiceOverride(byProvider, 'target', enJa, 'kokoro'), '');

  // Legacy pair-keyed bucket inside a provider, with direct language key taking precedence
  const mixedBucket = {
    browser: {
      'en-ja': { target: 'Kyoko', base: 'Samantha' },
      en: 'Alex',
    },
  };
  assert.equal(resolveVoiceOverride(mixedBucket, 'target', enJa, 'browser'), 'Kyoko');
  assert.equal(resolveVoiceOverride(mixedBucket, 'base', enJa, 'browser'), 'Alex');

  // Legacy flat pair map and flat language map
  assert.equal(
    resolveVoiceOverride({ 'en-es': { target: 'ef_dora', base: 'af_heart' } }, 'target', enEs, 'kokoro'),
    'ef_dora',
  );
  assert.equal(
    resolveVoiceOverride({ es: 'ef_dora', en: 'af_heart' }, 'base', enEs, 'kokoro'),
    'af_heart',
  );

  // Empty / invalid inputs
  assert.equal(resolveVoiceOverride(null, 'target', enEs, 'kokoro'), '');
  assert.equal(resolveVoiceOverride([], 'target', enEs, 'kokoro'), '');
  assert.equal(resolveVoiceOverride({}, 'target', enEs, 'kokoro'), '');
});

test('voice-picker: populateRoleVoiceSelect handles neural vs browser branching, unknown labels, and prefixes', () => {
  const enJa = {
    id: 'en-ja',
    base: { code: 'en', name: 'English', tts_locales: ['en-US'] },
    target: { code: 'ja', name: 'Japanese', tts_locales: ['ja-JP'] },
  };
  const browserVoices = [
    { name: 'Kyoko', voiceURI: 'Kyoko', lang: 'ja-JP', localService: true },
    { name: 'Google 日本語', voiceURI: 'Google 日本語', lang: 'ja-JP', localService: false },
    { name: 'Samantha', voiceURI: 'Samantha', lang: 'en-US', localService: true },
  ];
  const neuralVoices = [
    { id: 'af_heart', name: 'Heart', lang: 'en' },
    { id: 'ef_dora', name: 'Dora', lang: 'es' },
  ];

  // Null select returns cleanly without throwing
  assert.deepEqual(populateRoleVoiceSelect(null, { provider: 'browser' }), { isBrowser: true, partitioned: null });

  // Browser branch with custom autoLabel and preferOnline=true
  const browserSel = makeTrackedSelect();
  const browserRes = populateRoleVoiceSelect(browserSel, {
    role: 'target',
    pair: enJa,
    provider: 'browser',
    browserVoices,
    selectedValue: 'Kyoko',
    browserAutoLabel: 'Browser fallback (Kyoko)',
    preferOnline: true,
    allowUnknown: false,
  });
  assert.equal(browserRes.isBrowser, true);
  assert.equal(browserRes.partitioned.matching.length, 2);
  assert.equal(browserSel.value, 'Kyoko');
  assert.match(browserSel.innerHTML, /Browser fallback \(Kyoko\)/);
  assert.ok(
    browserSel.innerHTML.indexOf('Japanese voices (Online)') < browserSel.innerHTML.indexOf('Japanese voices (Local)'),
    'preferOnline=true places online group before local group',
  );

  // Neural branch in player mode (labelPrefix + allowUnknown: false clears unknown value)
  const playerSel = makeTrackedSelect();
  const playerRes = populateRoleVoiceSelect(playerSel, {
    role: 'base',
    pair: enJa,
    provider: 'browser_neural',
    neuralVoices,
    selectedValue: 'missing-voice',
    neuralAutoLabel: 'Kokoro ONNX: Auto',
    labelPrefix: 'Kokoro ONNX: ',
    allowUnknown: false,
  });
  assert.equal(playerRes.isBrowser, false);
  assert.equal(playerRes.partitioned, null);
  assert.equal(playerSel.value, '');
  assert.match(playerSel.innerHTML, /Kokoro ONNX: Heart \(en\)/);

  // Neural branch in settings mode preserves unknown value via formatUnknownLabel
  const settingsSel = makeTrackedSelect();
  populateRoleVoiceSelect(settingsSel, {
    role: 'base',
    pair: enJa,
    provider: 'kokoro',
    neuralVoices,
    selectedValue: 'saved_custom',
    formatUnknownLabel: (val) => `${val} (saved, unavailable)`,
  });
  assert.equal(settingsSel.value, 'saved_custom');
  assert.match(settingsSel.innerHTML, /saved_custom \(saved, unavailable\)/);
});

test('voice-picker: formatUnsupportedLangFallbackNotice formats single and dual notices for settings and player', () => {
  assert.equal(
    formatUnsupportedLangFallbackNotice({
      providerLabel: 'Kokoro-FastAPI',
      targetName: 'German',
      baseName: 'English',
      targetUnsupported: false,
      baseUnsupported: false,
      context: 'settings',
    }),
    '',
  );
  assert.equal(
    formatUnsupportedLangFallbackNotice({
      providerLabel: 'Kokoro-FastAPI',
      targetName: 'German',
      baseName: 'English',
      targetUnsupported: true,
      baseUnsupported: false,
      context: 'settings',
    }),
    'Kokoro-FastAPI does not support German. German will fall back to Browser Web Speech.',
  );
  assert.equal(
    formatUnsupportedLangFallbackNotice({
      providerLabel: 'Browser Neural (Kokoro)',
      targetName: 'Japanese',
      baseName: 'German',
      targetUnsupported: true,
      baseUnsupported: true,
      context: 'settings',
    }),
    'Browser Neural (Kokoro) does not support Japanese or German. Both voices will fall back to Browser Web Speech.',
  );
  assert.equal(
    formatUnsupportedLangFallbackNotice({
      providerLabel: 'Kokoro ONNX',
      targetName: 'Japanese',
      baseName: 'English',
      targetUnsupported: true,
      baseUnsupported: false,
      context: 'player',
    }),
    'Kokoro ONNX does not support Japanese; using Browser Web Speech.',
  );
  assert.equal(
    formatUnsupportedLangFallbackNotice({
      providerLabel: 'Kokoro ONNX',
      targetName: 'Japanese',
      baseName: 'German',
      targetUnsupported: true,
      baseUnsupported: true,
      context: 'player',
    }),
    'Kokoro ONNX does not support Japanese or German; using Browser Web Speech.',
  );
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

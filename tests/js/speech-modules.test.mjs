import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  chunkTextForSpeech,
  registerSpeechTextPairGetter,
  resolveSpeakRole,
} from '../../packages/ui/static/js/lib/speech-text.js';
import {
  DEFAULT_BROWSER_NEURAL_MODEL,
  ESPEAK_VOICE_BY_LANG_PREFIX,
  ESTIMATED_MODEL_SIZE_MB,
  KOKORO_BROWSER_VOICES,
  defaultKokoroVoiceForLang,
  espeakVoiceForLang,
  isKokoroBrowserVoiceSupported,
  isKokoroLangSupported,
  isKokoroVoiceCompatibleWithLang,
  kokoroVoiceLang,
  normalizeKokoroLangCode,
  resolveKokoroVoiceAndLang,
} from '../../packages/ui/static/js/lib/kokoro-catalog.js';
import {
  KOKORO_CACHE_MARKER_KEY,
  MIN_ONNX_WEIGHT_BYTES,
  clearBrowserNeuralCache,
  clearCacheCompletionMarker,
  getBrowserNeuralCacheStatus,
  isVerifiedOnnxEntry,
  readCacheCompletionMarker,
  writeCacheCompletionMarker,
} from '../../packages/ui/static/js/lib/browser-neural-cache.js';
import {
  getLanguagePair,
  setVoiceOverrides,
} from '../../packages/ui/static/js/lib/language.js';
import * as speechNeural from '../../packages/ui/static/js/lib/speech-neural.js';
import { applyAudioPlaybackRate } from '../../packages/ui/static/js/lib/speech-audio-player.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');
const UI_JS = path.join(ROOT, 'packages/ui/static/js');

const EN_ZH_PAIR = {
  id: 'en-zh',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true },
  target: { code: 'zh', name: 'Chinese', script: 'cjk', word_spaced: false },
};

describe('speech-text.js pure text helpers', () => {
  afterEach(() => {
    registerSpeechTextPairGetter(() => getLanguagePair());
  });

  it('resolves explicit, legacy, auto, and unknown speak roles', () => {
    assert.equal(resolveSpeakRole('Hello', 'base'), 'base');
    assert.equal(resolveSpeakRole('Hola', 'target'), 'target');
    assert.equal(resolveSpeakRole('Hola', 'es'), 'target');
    assert.equal(resolveSpeakRole('Hola', 'unknown-role'), 'target');

    registerSpeechTextPairGetter(() => EN_ZH_PAIR);
    assert.equal(resolveSpeakRole('你好世界', 'auto'), 'target');
    assert.equal(resolveSpeakRole('Hello world', 'auto'), 'base');
  });

  it('chunks spaced text cleanly at sentence, clause, and word boundaries with accurate offsets', () => {
    assert.deepEqual(chunkTextForSpeech('   '), []);
    assert.deepEqual(chunkTextForSpeech('Short sentence.'), [{ text: 'Short sentence.', offset: 0 }]);

    const sentenceText = 'First sentence is here. Second sentence follows quickly. Third sentence finishes.';
    const sentenceChunks = chunkTextForSpeech(sentenceText, { maxChars: 35 });
    assert.ok(sentenceChunks.length >= 2);
    assert.equal(sentenceChunks[0].text, 'First sentence is here.');
    assert.equal(sentenceChunks[0].offset, 0);
    for (const chunk of sentenceChunks) {
      assert.equal(sentenceText.slice(chunk.offset, chunk.offset + chunk.text.length), chunk.text);
    }

    const clauseText = 'Morning light enters the room, soft shadows stretch across the floor, quiet air stays';
    const clauseChunks = chunkTextForSpeech(clauseText, { maxChars: 42 });
    assert.equal(clauseChunks[0].text, 'Morning light enters the room,');

    const spaceText = 'alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu';
    const spaceChunks = chunkTextForSpeech(spaceText, { maxChars: 28 });
    assert.ok(spaceChunks.every((c) => c.text.length <= 28));
    assert.equal(spaceChunks.map((c) => c.text).join(' '), spaceText);
  });

  it('chunks non-spaced text using CJK punctuation or hard limits', () => {
    const zhText = '今天天气非常好。我们去公园散步，然后一起喝茶聊天。晚上回家看书学习。';
    const chunks = chunkTextForSpeech(zhText, { role: 'target', maxChars: 24, pair: EN_ZH_PAIR });
    assert.ok(chunks.length >= 2);
    assert.equal(chunks[0].text.endsWith('，') || chunks[0].text.endsWith('。'), true);
    assert.equal(chunks.map((c) => c.text).join(''), zhText);
  });

  it('chunks long Arabic runs cleanly at Arabic question mark, semicolon, and comma boundaries', () => {
    const EN_AR_PAIR = {
      id: 'en-ar',
      base: { code: 'en', name: 'English', script: 'latin', word_spaced: true },
      target: { code: 'ar', name: 'Arabic', script: 'arabic', word_spaced: true },
    };

    const arQuestion = 'هل تذهب إلى المكتبة كل صباح لقراءة الكتب؟ نعم أحب القراءة هناك كثيراً كل يوم مع أصدقائي';
    const qChunks = chunkTextForSpeech(arQuestion, { role: 'target', maxChars: 50, pair: EN_AR_PAIR });
    assert.ok(qChunks.length >= 2);
    assert.equal(qChunks[0].text.endsWith('؟'), true);
    for (const chunk of qChunks) {
      assert.equal(arQuestion.slice(chunk.offset, chunk.offset + chunk.text.length), chunk.text);
    }

    const arSemicolon = 'أحب السفر إلى المدن القديمة للتعرف على تاريخها؛ لذلك أقرأ عنها دائماً قبل الرحلة بوقت طويل';
    const sChunks = chunkTextForSpeech(arSemicolon, { role: 'target', maxChars: 55, pair: EN_AR_PAIR });
    assert.ok(sChunks.length >= 2);
    assert.equal(sChunks[0].text.endsWith('؛'), true);
    for (const chunk of sChunks) {
      assert.equal(arSemicolon.slice(chunk.offset, chunk.offset + chunk.text.length), chunk.text);
    }

    const arComma = 'في الصباح الباكر نفتح النوافذ ليدخل الهواء النقي، ثم نعد القهوة الطازجة، وبعد ذلك نبدأ العمل اليومي';
    const cChunks = chunkTextForSpeech(arComma, { role: 'target', maxChars: 55, pair: EN_AR_PAIR });
    assert.ok(cChunks.length >= 2);
    assert.equal(cChunks[0].text.endsWith('،'), true);
    for (const chunk of cChunks) {
      assert.equal(arComma.slice(chunk.offset, chunk.offset + chunk.text.length), chunk.text);
    }
  });
});

describe('kokoro-catalog.js static metadata and compatibility helpers', () => {
  it('exposes immutable Kokoro constants and voice catalog', () => {
    assert.equal(DEFAULT_BROWSER_NEURAL_MODEL, 'onnx-community/Kokoro-82M-v1.0-ONNX');
    assert.equal(ESTIMATED_MODEL_SIZE_MB, 86);
    assert.equal(Object.isFrozen(KOKORO_BROWSER_VOICES), true);
    assert.ok(KOKORO_BROWSER_VOICES.length >= 10);
  });

  it('validates Kokoro voices, languages, and voice-language compatibility', () => {
    assert.equal(normalizeKokoroLangCode('es_MX'), 'es');
    assert.equal(normalizeKokoroLangCode('EN-us'), 'en');
    assert.equal(isKokoroBrowserVoiceSupported('af_heart'), true);
    assert.equal(isKokoroBrowserVoiceSupported('ef_dora'), true);
    assert.equal(isKokoroBrowserVoiceSupported('jf_alpha'), false);
    assert.equal(isKokoroBrowserVoiceSupported(''), false);

    assert.equal(kokoroVoiceLang('bf_emma'), 'en');
    assert.equal(kokoroVoiceLang('pf_dora'), 'pt');
    assert.equal(kokoroVoiceLang('zz_none'), '');

    assert.equal(defaultKokoroVoiceForLang('es-ES'), 'ef_dora');
    assert.equal(defaultKokoroVoiceForLang('fr'), 'ff_siwis');
    assert.equal(defaultKokoroVoiceForLang('de'), '');

    assert.equal(isKokoroLangSupported('it'), true);
    assert.equal(isKokoroLangSupported('hi-IN'), true);
    assert.equal(isKokoroLangSupported('ja'), false);

    assert.equal(isKokoroVoiceCompatibleWithLang('ef_dora', 'es-MX'), true);
    assert.equal(isKokoroVoiceCompatibleWithLang('af_heart', 'es'), false);
    assert.equal(isKokoroVoiceCompatibleWithLang('af_heart', ''), true);
    assert.equal(isKokoroVoiceCompatibleWithLang('zz_none', 'en'), false);

    assert.equal(Object.isFrozen(ESPEAK_VOICE_BY_LANG_PREFIX), true);
    assert.equal(espeakVoiceForLang('es-MX'), 'es');
    assert.equal(espeakVoiceForLang('pt_BR'), 'pt-br');
    assert.equal(espeakVoiceForLang('en'), '');
    assert.equal(espeakVoiceForLang('de'), '');

    assert.deepEqual(resolveKokoroVoiceAndLang('', ''), { voice: 'af_heart', lang: 'en' });
    assert.deepEqual(resolveKokoroVoiceAndLang('', 'es-ES'), { voice: 'ef_dora', lang: 'es' });
    assert.deepEqual(resolveKokoroVoiceAndLang('ef_dora', ''), { voice: 'ef_dora', lang: 'es' });
    assert.deepEqual(resolveKokoroVoiceAndLang('af_heart', 'fr'), { voice: 'ff_siwis', lang: 'fr' });
    assert.throws(() => resolveKokoroVoiceAndLang('', 'de'), /does not support "de" offline/);
    assert.throws(() => resolveKokoroVoiceAndLang('zz_bad', ''), /does not support voice "zz_bad" offline/);
  });
});

describe('browser-neural-cache.js Cache Storage and marker helpers', () => {
  const origLocalStorage = globalThis.localStorage;
  const origCaches = globalThis.caches;

  afterEach(() => {
    globalThis.localStorage = origLocalStorage;
    globalThis.caches = origCaches;
  });

  it('persists, reads, and clears the diglot.kokoroCachedModel marker', () => {
    const store = new Map();
    globalThis.localStorage = {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => { store.set(k, String(v)); },
      removeItem: (k) => { store.delete(k); },
    };

    assert.equal(KOKORO_CACHE_MARKER_KEY, 'diglot.kokoroCachedModel');
    assert.equal(readCacheCompletionMarker(), '');

    writeCacheCompletionMarker();
    assert.equal(store.get('diglot.kokoroCachedModel'), DEFAULT_BROWSER_NEURAL_MODEL);
    assert.equal(readCacheCompletionMarker(), DEFAULT_BROWSER_NEURAL_MODEL);

    clearCacheCompletionMarker();
    assert.equal(readCacheCompletionMarker(), '');
  });

  it('verifies ONNX weight entries via content-length, blob size, or completion marker', async () => {
    const store = new Map();
    globalThis.localStorage = {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => { store.set(k, String(v)); },
      removeItem: (k) => { store.delete(k); },
    };

    assert.equal(await isVerifiedOnnxEntry({}, { url: 'https://example.com/tokenizer.json' }), false);

    const byHeader = {
      match: async () => ({ headers: { get: () => String(MIN_ONNX_WEIGHT_BYTES + 1) } }),
    };
    assert.equal(await isVerifiedOnnxEntry(byHeader, { url: 'https://example.com/model.onnx' }), true);

    const tooSmall = {
      match: async () => ({ headers: { get: () => '1024' } }),
    };
    assert.equal(await isVerifiedOnnxEntry(tooSmall, { url: 'https://example.com/model.onnx' }), false);

    const byBlob = {
      match: async () => ({ headers: { get: () => null }, blob: async () => ({ size: MIN_ONNX_WEIGHT_BYTES }) }),
    };
    assert.equal(await isVerifiedOnnxEntry(byBlob, { url: 'https://example.com/model.onnx?q=1' }), true);

    assert.equal(await isVerifiedOnnxEntry({}, { url: 'https://example.com/model.onnx' }), false);
    writeCacheCompletionMarker('custom-model');
    assert.equal(await isVerifiedOnnxEntry({}, { url: 'https://example.com/model.onnx' }), true);
  });

  it('inspects and clears Cache Storage entries cleanly', async () => {
    const store = new Map([['diglot.kokoroCachedModel', DEFAULT_BROWSER_NEURAL_MODEL]]);
    globalThis.localStorage = {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => { store.set(k, String(v)); },
      removeItem: (k) => { store.delete(k); },
    };

    const entries = [
      { url: 'https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/resolve/main/model_q8.onnx' },
      { url: 'https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/resolve/main/config.json' },
    ];
    const deleted = [];
    globalThis.caches = {
      keys: async () => ['transformers-cache', 'unrelated-cache'],
      open: async () => ({
        keys: async () => entries,
        match: async () => ({ headers: { get: () => String(MIN_ONNX_WEIGHT_BYTES * 2) } }),
        delete: async (req) => { deleted.push(req.url); return true; },
      }),
    };

    const changes = [];
    const status = await getBrowserNeuralCacheStatus({
      state: { status: 'idle', cached: false },
      isSupported: () => true,
      onCacheChange: (cached) => changes.push(cached),
    });
    assert.deepEqual(status, { cached: true, entries: 2, supported: true });
    assert.deepEqual(changes, [true]);

    let beforeClearCalled = false;
    let clearedCalled = false;
    const cleared = await clearBrowserNeuralCache({
      onBeforeClear: () => { beforeClearCalled = true; },
      onCleared: () => { clearedCalled = true; },
    });
    assert.equal(beforeClearCalled, true);
    assert.equal(clearedCalled, true);
    assert.equal(cleared.cleared, 2);
    assert.equal(deleted.length, 2);
    assert.equal(readCacheCompletionMarker(), '');
  });
});

describe('speech-neural, speech-audio-player, and speech-prefetch behavior', () => {
  const origAudio = globalThis.Audio;
  const origFetch = globalThis.fetch;
  const origURL = globalThis.URL;
  const origLocalStorage = globalThis.localStorage;

  const EN_DE_PAIR = {
    id: 'en-de',
    base: { code: 'en', name: 'English', script: 'latin', word_spaced: true },
    target: { code: 'de', name: 'German', script: 'latin', word_spaced: true },
  };

  afterEach(() => {
    speechNeural.cancelNeuralSpeech({ audio: true });
    speechNeural.clearPrefetchCache();
    speechNeural.registerNeuralSpeechPairGetter(() => getLanguagePair());
    speechNeural.updateTtsConfig({ provider: 'browser', ready: true, model: '', base_url: '', voices: [] });
    globalThis.Audio = origAudio;
    globalThis.fetch = origFetch;
    globalThis.URL = origURL;
    if (origLocalStorage === undefined) delete globalThis.localStorage;
    else globalThis.localStorage = origLocalStorage;
  });

  it('preserves all 24 public named exports on speech-neural.js', () => {
    const expectedExports = [
      'abortAllTtsControllers',
      'abortTtsController',
      'cancelNeuralSpeech',
      'clearPrefetchCache',
      'effectiveProviderForRole',
      'fetchTtsAudioUrl',
      'getFallbackWarned',
      'getTtsConfig',
      'hasActiveAudio',
      'hasCachedTtsAudio',
      'hasSuspendedAudio',
      'isAbortError',
      'isNeuralRoleSupported',
      'markFallbackWarned',
      'playAudioUrl',
      'prefetchKey',
      'registerNeuralSpeechPairGetter',
      'registerNeuralVoiceRefreshHook',
      'resumeActiveAudio',
      'setActiveAudioRate',
      'stopActiveAudio',
      'suspendActiveAudio',
      'updateTtsConfig',
      'useNeuralTts',
    ];
    for (const name of expectedExports) {
      assert.equal(typeof speechNeural[name], 'function', `Expected speech-neural.js to export function ${name}`);
    }
  });

  it('resolves the same effective provider for getVoiceOverride in prefetchKey and fetchTtsAudioUrl on fallback', async () => {
    const store = new Map();
    globalThis.localStorage = {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => { store.set(k, String(v)); },
      removeItem: (k) => { store.delete(k); },
    };

    let urlCounter = 0;
    globalThis.Audio = class FakeAudio {
      constructor(src) { this.src = src; this.preservesPitch = false; }
      play() { return Promise.resolve(); }
      pause() {}
    };
    globalThis.URL = {
      createObjectURL: () => `blob:test-${++urlCounter}`,
      revokeObjectURL: () => {},
    };

    const requests = [];
    globalThis.fetch = async (_url, opts) => {
      requests.push(JSON.parse(opts.body));
      return {
        ok: true,
        status: 200,
        blob: async () => new Blob(['audio-bytes']),
      };
    };

    // Configure remote Kokoro with only English voices so German falls back to browser.
    speechNeural.updateTtsConfig({
      provider: 'kokoro',
      ready: true,
      base_url: 'http://kokoro.local',
      model: 'kokoro-v1',
      voices: [{ id: 'af_heart', lang: 'en' }],
    });
    setVoiceOverrides({ de: 'kokoro-de-override' }, { persist: false, provider: 'kokoro' });
    setVoiceOverrides({ de: 'browser-de-override' }, { persist: false, provider: 'browser' });

    assert.equal(speechNeural.effectiveProviderForRole('target', EN_DE_PAIR), 'browser');
    assert.equal(speechNeural.effectiveProviderForRole('base', EN_DE_PAIR), 'kokoro');

    const key = speechNeural.prefetchKey('Hallo Welt', 'target', 1.0, EN_DE_PAIR);
    assert.ok(key.startsWith('browser|http://kokoro.local|kokoro-v1|de|browser-de-override|'));
    assert.equal(key.includes('kokoro-de-override'), false);

    const blobUrl = await speechNeural.fetchTtsAudioUrl('Hallo Welt', 'target', 1.0, { pair: EN_DE_PAIR });
    assert.equal(blobUrl, 'blob:test-1');
    assert.equal(requests.length, 1);
    assert.equal(requests[0].voice, 'browser-de-override');
    assert.equal(speechNeural.hasCachedTtsAudio('Hallo Welt', 'target', 1.0, EN_DE_PAIR), true);
  });

  it('sets preservesPitch only when supported and clamps playback rate without dead branches', () => {
    const withPitch = {
      playbackRate: 1.0,
      preservesPitch: false,
      mozPreservesPitch: false,
      webkitPreservesPitch: false,
    };
    applyAudioPlaybackRate(withPitch, 'target', 1.5, EN_DE_PAIR);
    assert.equal(withPitch.preservesPitch, true);
    assert.equal(withPitch.mozPreservesPitch, true);
    assert.equal(withPitch.webkitPreservesPitch, true);
    assert.ok(withPitch.playbackRate >= 0.5 && withPitch.playbackRate <= 2.0);

    const withoutPitch = { playbackRate: 1.0 };
    applyAudioPlaybackRate(withoutPitch, 'base', 10.0, EN_DE_PAIR);
    assert.equal(withoutPitch.playbackRate, 2.0);
    assert.equal('preservesPitch' in withoutPitch, false);

    const audioPlayerSrc = fs.readFileSync(path.join(UI_JS, 'lib/speech-audio-player.js'), 'utf8');
    assert.equal(/if\s*\(\s*['"]preservesPitch['"]\s+in\s+audio\s*\)[^{]*\belse\b/.test(audioPlayerSrc), false);
  });

  it('protects active blob URLs during cache eviction and clearing, and revokes uncached URLs on stop', async () => {
    const revoked = [];
    let urlCounter = 0;

    globalThis.Audio = class FakeAudio {
      constructor(src) {
        this.src = src;
        this.preservesPitch = false;
        this.playbackRate = 1.0;
        this.paused = false;
      }
      play() { return Promise.resolve(); }
      pause() { this.paused = true; }
    };
    globalThis.URL = {
      createObjectURL: () => `blob:audio-${++urlCounter}`,
      revokeObjectURL: (u) => { revoked.push(u); },
    };
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      blob: async () => new Blob(['audio']),
    });

    speechNeural.updateTtsConfig({
      provider: 'kokoro',
      ready: true,
      base_url: 'http://kokoro.local',
      model: 'kokoro-v1',
      voices: [{ id: 'af_heart', lang: 'en' }],
    });

    // 1. Uncached URL is revoked on stopActiveAudio().
    const uncachedPromise = speechNeural.playAudioUrl('blob:uncached-1', () => true, { role: 'base', pair: EN_DE_PAIR });
    assert.equal(speechNeural.hasActiveAudio(), true);
    speechNeural.cancelNeuralSpeech({ audio: true });
    assert.deepEqual(await uncachedPromise, { status: 'canceled' });
    assert.deepEqual(revoked, ['blob:uncached-1']);
    revoked.length = 0;

    // 2. Cached URL is NOT revoked by stopActiveAudio() while still cached.
    const url1 = await speechNeural.fetchTtsAudioUrl('Sentence 1', 'base', 1.0, { pair: EN_DE_PAIR });
    const play1 = speechNeural.playAudioUrl(url1, () => true, { role: 'base', pair: EN_DE_PAIR });
    speechNeural.cancelNeuralSpeech({ audio: true });
    assert.deepEqual(await play1, { status: 'canceled' });
    assert.deepEqual(revoked, []);

    // 3. Evicting url1 while it is actively playing skips revoking url1 until playback stops.
    const playActive = speechNeural.playAudioUrl(url1, () => true, { role: 'base', pair: EN_DE_PAIR });
    for (let i = 2; i <= 7; i += 1) {
      await speechNeural.fetchTtsAudioUrl(`Sentence ${i}`, 'base', 1.0, { pair: EN_DE_PAIR });
    }
    assert.equal(revoked.includes(url1), false);
    assert.equal(speechNeural.hasCachedTtsAudio('Sentence 1', 'base', 1.0, EN_DE_PAIR), false);

    // Stopping active audio now revokes url1 because it was evicted from cache.
    speechNeural.cancelNeuralSpeech({ audio: true });
    assert.deepEqual(await playActive, { status: 'canceled' });
    assert.equal(revoked.includes(url1), true);
    revoked.length = 0;

    // 4. clearPrefetchCache() skips revoking the currently active URL, then stopActiveAudio() revokes it.
    const url2 = await speechNeural.fetchTtsAudioUrl('Sentence 2', 'base', 1.0, { pair: EN_DE_PAIR });
    const play2 = speechNeural.playAudioUrl(url2, () => true, { role: 'base', pair: EN_DE_PAIR });
    speechNeural.clearPrefetchCache();
    assert.equal(revoked.includes(url2), false);
    assert.ok(revoked.length >= 4);

    speechNeural.cancelNeuralSpeech({ audio: true });
    assert.deepEqual(await play2, { status: 'canceled' });
    assert.equal(revoked.includes(url2), true);
  });

  it('handles explicit provider overrides and fallbacks in effectiveProviderForRole', () => {
    assert.equal(speechNeural.effectiveProviderForRole('target', EN_DE_PAIR, 'browser'), 'browser');
    assert.equal(speechNeural.effectiveProviderForRole('target', EN_DE_PAIR, { provider: 'kokoro', ready: false }), 'browser');
    assert.equal(speechNeural.effectiveProviderForRole('base', EN_DE_PAIR, 'browser_neural'), 'browser_neural');
    assert.equal(speechNeural.effectiveProviderForRole('target', EN_DE_PAIR, 'browser_neural'), 'browser');
    assert.equal(
      speechNeural.effectiveProviderForRole('base', EN_DE_PAIR, { provider: 'kokoro', remoteVoices: [{ id: 'af_heart', lang: 'en' }] }),
      'kokoro',
    );
    assert.equal(
      speechNeural.effectiveProviderForRole('target', EN_DE_PAIR, { provider: 'kokoro', voices: [{ id: 'af_heart', lang: 'en' }] }),
      'browser',
    );
    assert.equal(speechNeural.effectiveProviderForRole('target', EN_DE_PAIR, 'openai'), 'openai');
  });
});

describe('speech transport module boundaries and size guardrails', () => {
  it('removes toast coupling from speech-web.js and keeps neural modules cleanly decoupled', () => {
    const speechWebSrc = fs.readFileSync(path.join(UI_JS, 'lib/speech-web.js'), 'utf8');
    const speechWebVoicesSrc = fs.readFileSync(path.join(UI_JS, 'lib/speech-web-voices.js'), 'utf8');
    const speechNeuralSrc = fs.readFileSync(path.join(UI_JS, 'lib/speech-neural.js'), 'utf8');
    const speechAudioPlayerSrc = fs.readFileSync(path.join(UI_JS, 'lib/speech-audio-player.js'), 'utf8');
    const speechPrefetchSrc = fs.readFileSync(path.join(UI_JS, 'lib/speech-prefetch.js'), 'utf8');
    const settingsVoicesSrc = fs.readFileSync(path.join(UI_JS, 'modals/settings-tts/voices.js'), 'utf8');

    assert.equal(speechWebSrc.includes('toast.js'), false);
    assert.equal(/\btoast\s*\(/.test(speechWebSrc), false);
    assert.equal(speechWebVoicesSrc.includes('toast.js'), false);
    assert.equal(/\btoast\s*\(/.test(speechWebVoicesSrc), false);

    assert.equal(speechNeuralSrc.includes('speech-web.js'), false);
    assert.equal(speechAudioPlayerSrc.includes('speech-web.js'), false);
    assert.equal(speechPrefetchSrc.includes('speech-web.js'), false);

    assert.equal(speechPrefetchSrc.includes('./speech-text.js'), true);
    assert.equal(speechNeuralSrc.includes('./speech-text.js'), false);
    assert.equal(speechAudioPlayerSrc.includes('./speech-text.js'), false);

    assert.equal(speechAudioPlayerSrc.includes('speech-prefetch.js'), false);
    assert.equal(speechAudioPlayerSrc.includes('speech-neural.js'), false);
    assert.equal(speechPrefetchSrc.includes('speech-audio-player.js'), false);
    assert.equal(speechPrefetchSrc.includes('speech-neural.js'), false);

    assert.equal(settingsVoicesSrc.includes('kokoro-catalog.js'), true);
    assert.equal(settingsVoicesSrc.includes('browser-neural-tts.js'), false);
  });

  it('keeps all new and refactored speech transport modules below 350 LOC', () => {
    const modules = [
      'lib/speech-text.js',
      'lib/speech-web-voices.js',
      'lib/speech-web.js',
      'lib/speech-neural.js',
      'lib/speech-audio-player.js',
      'lib/speech-prefetch.js',
      'lib/kokoro-catalog.js',
      'lib/kokoro-chunking.js',
      'lib/kokoro-audio.js',
      'lib/kokoro-worker-controller.js',
      'lib/kokoro-worker.js',
      'lib/browser-neural-cache.js',
      'lib/browser-neural-state.js',
      'lib/browser-neural-worker.js',
      'lib/browser-neural-tts.js',
    ];
    for (const rel of modules) {
      const lines = fs.readFileSync(path.join(UI_JS, rel), 'utf8').trimEnd().split('\n').length;
      assert.ok(lines < 350, `Expected ${rel} to stay below 350 LOC, found ${lines}`);
    }

    const workerSrc = fs.readFileSync(path.join(UI_JS, 'lib/kokoro-worker.js'), 'utf8');
    const workerLines = workerSrc.trimEnd().split('\n').length;
    assert.ok(workerLines < 80, `Expected kokoro-worker.js to stay below 80 LOC, found ${workerLines}`);
    assert.equal(workerSrc.includes('DEFAULT_MODEL_ID'), false);
    assert.equal(workerSrc.includes('DEFAULT_VOICE_BY_LANG'), false);
    assert.equal(workerSrc.includes('SUPPORTED_VOICE_PREFIXES'), false);
    assert.equal(workerSrc.includes('ESPEAK_VOICE_BY_LANG_PREFIX'), false);
  });
});

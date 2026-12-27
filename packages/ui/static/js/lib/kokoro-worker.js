/**
 * Dedicated Web Worker for zero-setup in-browser Kokoro ONNX neural TTS.
 *
 * Lazy-loads `kokoro-js` only on explicit `load` or `synthesize` messages so
 * page startup incurs zero network or memory overhead. Runs ONNX inference off
 * the main thread on local WASM with q8 weights and transfers WAV buffers
 * zero-copy back to the main thread.
 */

import { installGlobalErrorHandlers } from './diag.js';

const DEFAULT_MODEL_ID = 'onnx-community/Kokoro-82M-v1.0-ONNX';
const KOKORO_VENDOR_DIR_URL = new URL('../../vendor/kokoro/', import.meta.url).href;
const KOKORO_MODULE_URL = new URL('../../vendor/kokoro/index.js', import.meta.url).href;
const ESPEAK_MODULE_URL = new URL('../../vendor/espeak-phonemizer/espeak.mjs', import.meta.url).href;
const ESPEAK_DIST_URL = new URL('../../vendor/espeak-phonemizer', import.meta.url).href;

// kokoro-js 1.2.1 bundles an English-only eSpeak phonemizer and voice table,
// even though the Kokoro-82M v1.0 ONNX weights include Spanish, French, Hindi,
// Italian, and Portuguese voices. Non-English requests are phonemized with the
// bundled multilingual eSpeak WebAssembly build and passed straight to the
// tokenizer/model methods on the KokoroTTS instance.
const ESPEAK_VOICE_BY_LANG_PREFIX = Object.freeze({
  es: 'es',
  fr: 'fr',
  hi: 'hi',
  it: 'it',
  pt: 'pt-br',
});
const LANG_BY_VOICE_PREFIX_CHAR = Object.freeze({
  a: 'en',
  b: 'en',
  e: 'es',
  f: 'fr',
  h: 'hi',
  i: 'it',
  p: 'pt',
});
const DEFAULT_VOICE_BY_LANG = Object.freeze({
  en: 'af_heart',
  es: 'ef_dora',
  fr: 'ff_siwis',
  hi: 'hf_alpha',
  it: 'if_sara',
  pt: 'pf_dora',
});
const SUPPORTED_VOICE_PREFIXES = new Set([
  'af', 'am', 'bf', 'bm',
  'ef', 'em', 'ff', 'fm', 'hf', 'hm', 'if', 'im', 'pf', 'pm',
]);
const KOKORO_PHONEME_DISALLOWED = /[^AIOQSTWYabcdefghijklmnopqrstuvwxyzæçðøŋœɐɑɒɔɕɖəɚɛɜɟɡɣɤɥɨɪɯɰɲɳɴɸɹɾɻʁɽʂʃʈʊʋʌʎʒʔʝʣʤʥʦʧʨʰʲˈˌː̃βθχᵊᵝᵻꭧ;:,.!?—…"()“”\s]/gu;
const MAX_KOKORO_TOKENS = 450;
const MAX_ENGLISH_CHARS = 250;
const CHUNK_SILENCE_MS = 90;
const SYNTHESIS_CANCELED_ERROR = 'SynthesisCanceledError';

installGlobalErrorHandlers('kokoro-worker', self);

let ttsInstance = null;
let loadedModelId = '';
let activeDevice = 'wasm';
let loadPromise = null;
let loadGeneration = 0;
let runtimeLoaderOverride = null;
let phonemizerLoaderOverride = null;
let phonemizerPromise = null;
let activeEspeakVoice = '';
const activeSynthesisIds = new Set();
const canceledSynthesisIds = new Set();

function createSynthesisCanceledError() {
  const err = new Error('Synthesis canceled.');
  err.name = SYNTHESIS_CANCELED_ERROR;
  return err;
}

function isSynthesisCanceled(id) {
  return id !== undefined && id !== null && canceledSynthesisIds.has(id);
}

function assertNotCanceled(id, gen) {
  if (isSynthesisCanceled(id)) {
    throw createSynthesisCanceledError();
  }
  if (gen !== undefined && gen !== loadGeneration) {
    throw new Error('Model download canceled.');
  }
}

function yieldToEventLoop() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

/**
 * Test-only dependency injection hook so unit tests can mock the Kokoro
 * runtime without passing untrusted module URLs over postMessage.
 */
export function setKokoroRuntimeLoaderForTests(loader) {
  runtimeLoaderOverride = typeof loader === 'function' ? loader : null;
}

export function setKokoroPhonemizerLoaderForTests(loader) {
  phonemizerLoaderOverride = typeof loader === 'function' ? loader : null;
  phonemizerPromise = null;
  activeEspeakVoice = '';
}

function voicePrefix(voice) {
  return String(voice || '').trim().slice(0, 2).toLowerCase();
}

function normalizeLangCode(lang) {
  return String(lang || '').trim().toLowerCase().replace('_', '-').split('-')[0];
}

function langForVoice(voice) {
  if (!SUPPORTED_VOICE_PREFIXES.has(voicePrefix(voice))) return '';
  return LANG_BY_VOICE_PREFIX_CHAR[String(voice || '').trim().charAt(0).toLowerCase()] || '';
}

function espeakVoiceForLang(langCode) {
  const code = normalizeLangCode(langCode);
  return (code && ESPEAK_VOICE_BY_LANG_PREFIX[code]) || '';
}

function resolveVoiceAndLang(rawVoice, rawLang) {
  const requestedVoice = String(rawVoice || '').trim();
  const requestedLang = normalizeLangCode(rawLang);
  if (requestedLang && !DEFAULT_VOICE_BY_LANG[requestedLang]) {
    throw new Error(
      `Browser Neural (Kokoro) does not support "${requestedLang}" offline. `
      + 'Use English, Spanish, French, Hindi, Italian, or Portuguese voices, '
      + 'or switch to Browser Web Speech or Kokoro-FastAPI for other languages.',
    );
  }
  if (!requestedVoice) {
    const voice = DEFAULT_VOICE_BY_LANG[requestedLang] || 'af_heart';
    return { voice, lang: requestedLang || langForVoice(voice) };
  }
  const prefix = voicePrefix(requestedVoice);
  if (!SUPPORTED_VOICE_PREFIXES.has(prefix)) {
    throw new Error(
      `Browser Neural (Kokoro) does not support voice "${requestedVoice}" offline. `
      + 'Use English, Spanish, French, Hindi, Italian, or Portuguese voices, '
      + 'or switch to Browser Web Speech or Kokoro-FastAPI for other languages.',
    );
  }
  const voiceLang = langForVoice(requestedVoice);
  if (requestedLang && voiceLang !== requestedLang) {
    return { voice: DEFAULT_VOICE_BY_LANG[requestedLang], lang: requestedLang };
  }
  return { voice: requestedVoice, lang: requestedLang || voiceLang };
}

function sanitizeKokoroPhonemes(raw) {
  return String(raw || '')
    .replace(/-/g, ' ')
    .replace(/।/g, '.')
    .replace(KOKORO_PHONEME_DISALLOWED, '')
    .replace(/\s+/gu, ' ')
    .trim();
}

async function ensureEspeakPhonemizer() {
  if (!phonemizerPromise) {
    phonemizerPromise = (async () => {
      const mod = phonemizerLoaderOverride
        ? await phonemizerLoaderOverride()
        : await import(/* @vite-ignore */ ESPEAK_MODULE_URL);
      if (
        !mod
        || typeof mod.initialize !== 'function'
        || typeof mod.setVoice !== 'function'
        || typeof mod.getPhonemes !== 'function'
      ) {
        throw new Error('Failed to initialize multilingual Kokoro phonemizer.');
      }
      await mod.initialize(ESPEAK_DIST_URL);
      return mod;
    })().catch((err) => {
      phonemizerPromise = null;
      activeEspeakVoice = '';
      throw err;
    });
  }
  return phonemizerPromise;
}

async function phonemizeClausesWithEspeak(text, langCode) {
  const language = espeakVoiceForLang(langCode);
  if (!language) {
    throw new Error(`Browser Neural (Kokoro) does not support language "${langCode}" offline.`);
  }
  const espeak = await ensureEspeakPhonemizer();
  if (activeEspeakVoice !== language) {
    await espeak.setVoice(language);
    activeEspeakVoice = language;
  }
  const rawClauses = espeak.getPhonemes(text);
  const clauses = (Array.isArray(rawClauses) ? rawClauses : [])
    .map((clause) => {
      const core = sanitizeKokoroPhonemes(clause?.phonemes);
      const terminator = sanitizeKokoroPhonemes(clause?.terminator);
      if (!core) return '';
      return `${core}${terminator || (clause?.isSentenceEnd ? '.' : '')}`;
    })
    .filter(Boolean);
  if (!clauses.length) {
    throw new Error('Browser Neural (Kokoro) could not phonemize this text.');
  }
  return clauses;
}

function tokenLengthOf(inputIds) {
  if (!inputIds) return 0;
  if (Array.isArray(inputIds.dims) && inputIds.dims.length) {
    return Number(inputIds.dims[inputIds.dims.length - 1]) || 0;
  }
  if (typeof inputIds.size === 'number') return inputIds.size;
  if (typeof inputIds.length === 'number') return inputIds.length;
  if (inputIds.data && typeof inputIds.data.length === 'number') return inputIds.data.length;
  return 0;
}

function splitLongStringByWords(text, maxChars) {
  const cleaned = String(text || '').trim();
  if (!cleaned) return [];
  if (cleaned.length <= maxChars) return [cleaned];

  const segments = [];
  const clauses = cleaned.match(/[^.!?;:,\n]+[.!?;:,\n]*\s*/g) || [cleaned];
  let current = '';

  const flushCurrent = () => {
    const trimmed = current.trim();
    if (trimmed) segments.push(trimmed);
    current = '';
  };

  for (const rawClause of clauses) {
    const clause = rawClause.trim();
    if (!clause) continue;
    if (current && current.length + 1 + clause.length <= maxChars) {
      current = `${current} ${clause}`;
      continue;
    }
    if (current) flushCurrent();
    if (clause.length <= maxChars) {
      current = clause;
      continue;
    }
    const words = clause.split(/\s+/);
    for (const word of words) {
      if (!word) continue;
      if (current && current.length + 1 + word.length <= maxChars) {
        current = `${current} ${word}`;
      } else if (word.length <= maxChars) {
        if (current) flushCurrent();
        current = word;
      } else {
        if (current) flushCurrent();
        for (let i = 0; i < word.length; i += maxChars) {
          segments.push(word.slice(i, i + maxChars));
        }
      }
    }
  }
  flushCurrent();
  return segments;
}

function splitPhonemeSegmentForTokenizer(segment, tokenizer) {
  const tokenized = tokenizer(segment, { truncation: true });
  const inputIds = tokenized?.input_ids;
  if (!inputIds) {
    throw new Error('Failed to tokenize Kokoro phonemes.');
  }
  const len = tokenLengthOf(inputIds);
  if (len <= MAX_KOKORO_TOKENS) {
    return [{ text: segment, inputIds }];
  }

  const words = segment.split(/\s+/).filter(Boolean);
  if (words.length <= 1) {
    if (segment.length <= 2) return [{ text: segment, inputIds }];
    const mid = Math.ceil(segment.length / 2);
    return [
      ...splitPhonemeSegmentForTokenizer(segment.slice(0, mid).trim(), tokenizer),
      ...splitPhonemeSegmentForTokenizer(segment.slice(mid).trim(), tokenizer),
    ];
  }
  const mid = Math.ceil(words.length / 2);
  const left = words.slice(0, mid).join(' ');
  const right = words.slice(mid).join(' ');
  return [
    ...splitPhonemeSegmentForTokenizer(left, tokenizer),
    ...splitPhonemeSegmentForTokenizer(right, tokenizer),
  ];
}

function buildTokenSafePhonemeChunks(clauses, tokenizer) {
  const joined = clauses.join(' ').trim();
  const fullTokenized = tokenizer(joined, { truncation: true });
  const fullIds = fullTokenized?.input_ids;
  if (!fullIds) {
    throw new Error('Failed to tokenize Kokoro phonemes.');
  }
  if (tokenLengthOf(fullIds) <= MAX_KOKORO_TOKENS) {
    return [{ text: joined, inputIds: fullIds }];
  }

  const chunks = [];
  let current = '';
  let currentIds = null;

  for (const clause of clauses) {
    const candidate = current ? `${current} ${clause}` : clause;
    const candTokenized = tokenizer(candidate, { truncation: true });
    const candIds = candTokenized?.input_ids;
    if (!candIds) {
      throw new Error('Failed to tokenize Kokoro phonemes.');
    }
    if (tokenLengthOf(candIds) <= MAX_KOKORO_TOKENS) {
      current = candidate;
      currentIds = candIds;
      continue;
    }
    if (current && currentIds) {
      chunks.push({ text: current, inputIds: currentIds });
      current = '';
      currentIds = null;
    }
    const splitParts = splitPhonemeSegmentForTokenizer(clause, tokenizer);
    if (splitParts.length === 1) {
      current = splitParts[0].text;
      currentIds = splitParts[0].inputIds;
    } else {
      chunks.push(...splitParts);
    }
  }
  if (current && currentIds) {
    chunks.push({ text: current, inputIds: currentIds });
  }
  return chunks;
}

function toFloat32Samples(generated) {
  return generated?.audio instanceof Float32Array
    ? generated.audio
    : new Float32Array(generated?.audio || []);
}

function stitchAudioChunks(chunkResults) {
  if (chunkResults.length === 1) return chunkResults[0];
  const sampleRate = Number(chunkResults[0]?.sampling_rate) || 24000;
  const gapSamples = Math.max(0, Math.round((sampleRate * CHUNK_SILENCE_MS) / 1000));
  const arrays = chunkResults.map(toFloat32Samples);
  const totalSamples = arrays.reduce((sum, arr) => sum + arr.length, 0)
    + gapSamples * Math.max(0, arrays.length - 1);
  const stitched = new Float32Array(totalSamples);
  let offset = 0;
  for (let i = 0; i < arrays.length; i += 1) {
    stitched.set(arrays[i], offset);
    offset += arrays[i].length;
    if (i < arrays.length - 1) offset += gapSamples;
  }
  return { audio: stitched, sampling_rate: sampleRate };
}

async function generateWithKokoro(instance, text, voice, gen = loadGeneration, reqId = null, lang = '') {
  const resolved = resolveVoiceAndLang(voice, lang);
  const effVoice = resolved.voice;
  const effLang = resolved.lang;
  assertNotCanceled(reqId, gen);
  if (effLang === 'en') {
    const segments = splitLongStringByWords(text, MAX_ENGLISH_CHARS);
    if (segments.length <= 1) {
      const generated = await instance.generate(text, { voice: effVoice });
      assertNotCanceled(reqId, gen);
      return generated;
    }
    const results = [];
    for (let i = 0; i < segments.length; i += 1) {
      if (i > 0) await yieldToEventLoop();
      assertNotCanceled(reqId, gen);
      results.push(await instance.generate(segments[i], { voice: effVoice }));
    }
    assertNotCanceled(reqId, gen);
    return stitchAudioChunks(results);
  }
  if (typeof instance?.tokenizer === 'function' && typeof instance?.generate_from_ids === 'function') {
    assertNotCanceled(reqId, gen);
    const clauses = await phonemizeClausesWithEspeak(text, effLang);
    assertNotCanceled(reqId, gen);
    const chunks = buildTokenSafePhonemeChunks(clauses, (ph, opts) => instance.tokenizer(ph, opts));
    const results = [];
    for (let i = 0; i < chunks.length; i += 1) {
      if (i > 0) await yieldToEventLoop();
      assertNotCanceled(reqId, gen);
      results.push(await instance.generate_from_ids(chunks[i].inputIds, { voice: effVoice }));
    }
    assertNotCanceled(reqId, gen);
    return stitchAudioChunks(results);
  }
  // Lightweight test doubles only implement generate(); real kokoro-js
  // instances expose tokenizer() and generate_from_ids().
  const generated = await instance.generate(text, { voice: effVoice });
  assertNotCanceled(reqId, gen);
  return generated;
}

function assertNoCustomModuleUrl(msg) {
  if (msg && msg.moduleUrl !== undefined && msg.moduleUrl !== null && String(msg.moduleUrl).trim() !== '') {
    throw new Error('Custom moduleUrl overrides are not permitted.');
  }
}

function encodePcmToWav(float32Samples, sampleRate) {
  const numSamples = float32Samples.length;
  const bytesPerSample = 2;
  const dataSize = numSamples * bytesPerSample;
  const buffer = new ArrayBuffer(44 + dataSize);
  const view = new DataView(buffer);

  const writeStr = (offset, str) => {
    for (let i = 0; i < str.length; i += 1) {
      view.setUint8(offset + i, str.charCodeAt(i));
    }
  };

  writeStr(0, 'RIFF');
  view.setUint32(4, 36 + dataSize, true);
  writeStr(8, 'WAVE');
  writeStr(12, 'fmt ');
  view.setUint32(16, 16, true); // PCM chunk size
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, 1, true); // Mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * bytesPerSample, true);
  view.setUint16(32, bytesPerSample, true);
  view.setUint16(34, 16, true); // Bits per sample
  writeStr(36, 'data');
  view.setUint32(40, dataSize, true);

  let offset = 44;
  for (let i = 0; i < numSamples; i += 1) {
    const clamped = Math.max(-1, Math.min(1, float32Samples[i] || 0));
    view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
    offset += 2;
  }
  return buffer;
}

function emitLoadProgress(info, gen) {
  if (gen !== loadGeneration) return;
  const rawProgress = Number(info?.progress);
  const loaded = Number(info?.loaded) || 0;
  const total = Number(info?.total) || 0;
  const pct = Number.isFinite(rawProgress)
    ? Math.max(0, Math.min(100, rawProgress))
    : (total > 0 ? Math.max(0, Math.min(100, (loaded / total) * 100)) : 0);
  self.postMessage({
    type: 'progress',
    status: String(info?.status || 'downloading'),
    file: String(info?.file || ''),
    progress: pct,
    loaded,
    total,
    device: 'wasm',
  });
}

async function importKokoroRuntime() {
  const mod = runtimeLoaderOverride
    ? await runtimeLoaderOverride()
    : await import(/* @vite-ignore */ KOKORO_MODULE_URL);
  if (mod?.env && typeof mod.env === 'object') {
    mod.env.wasmPaths = KOKORO_VENDOR_DIR_URL;
  }
  const KokoroTTS = mod?.KokoroTTS || mod?.default?.KokoroTTS || mod?.default;
  if (!KokoroTTS || typeof KokoroTTS.from_pretrained !== 'function') {
    throw new Error('Failed to initialize Kokoro ONNX runtime module.');
  }
  return KokoroTTS;
}

async function loadKokoroModel(targetModel, gen) {
  self.postMessage({
    type: 'progress',
    status: 'loading',
    file: '',
    progress: 0,
    loaded: 0,
    total: 0,
    device: 'wasm',
  });

  const KokoroTTS = await importKokoroRuntime();
  if (gen !== loadGeneration) {
    throw new Error('Model download canceled.');
  }

  const instance = await KokoroTTS.from_pretrained(targetModel, {
    dtype: 'q8',
    device: 'wasm',
    progress_callback: (info) => emitLoadProgress(info, gen),
  });
  if (gen !== loadGeneration) {
    throw new Error('Model download canceled.');
  }

  ttsInstance = instance;
  activeDevice = 'wasm';
  self.postMessage({
    type: 'ready',
    model: targetModel,
    device: activeDevice,
  });
  return instance;
}

function ensureModelLoaded(modelId) {
  const targetModel = String(modelId || DEFAULT_MODEL_ID).trim() || DEFAULT_MODEL_ID;
  if (ttsInstance && loadedModelId === targetModel) {
    return Promise.resolve(ttsInstance);
  }
  if (loadPromise && loadedModelId === targetModel) {
    return loadPromise;
  }

  const gen = ++loadGeneration;
  loadedModelId = targetModel;

  loadPromise = loadKokoroModel(targetModel, gen).catch((err) => {
    if (gen === loadGeneration) {
      ttsInstance = null;
      loadedModelId = '';
      loadPromise = null;
    }
    throw err;
  });

  return loadPromise;
}

function startSpeculativeEspeak() {
  const promise = ensureEspeakPhonemizer();
  promise.catch(() => {});
  return promise;
}

const MAX_WORKER_STACK_CHARS = 800;

function formatWorkerError(err, fallbackMessage) {
  const name = typeof err?.name === 'string' && err.name.trim() ? err.name.trim() : 'Error';
  const message = typeof err?.message === 'string' && err.message.trim()
    ? err.message.trim()
    : fallbackMessage;
  const rawStack = typeof err?.stack === 'string' ? err.stack.trim() : '';
  const stack = rawStack.length > MAX_WORKER_STACK_CHARS
    ? `${rawStack.slice(0, MAX_WORKER_STACK_CHARS - 1)}…`
    : rawStack;
  const payload = { error: message, name };
  if (stack) payload.stack = stack;
  return payload;
}

self.addEventListener('message', async (event) => {
  const msg = event?.data || {};
  const { type, id } = msg;

  if (type === 'cancel') {
    loadGeneration += 1;
    loadPromise = null;
    if (!ttsInstance) loadedModelId = '';
    self.postMessage({ type: 'canceled', id });
    return;
  }

  if (type === 'cancel_synthesize') {
    if (id !== undefined && id !== null && activeSynthesisIds.has(id)) {
      canceledSynthesisIds.add(id);
    }
    return;
  }

  if (type === 'load') {
    try {
      assertNoCustomModuleUrl(msg);
      const tasks = [ensureModelLoaded(msg.model)];
      if (msg.preloadEspeak) {
        tasks.push(startSpeculativeEspeak());
      }
      await Promise.all(tasks);
      self.postMessage({
        type: 'loaded',
        id,
        model: loadedModelId,
        device: activeDevice,
      });
    } catch (err) {
      self.postMessage({
        type: 'error',
        id,
        ...formatWorkerError(err, 'Failed to load Kokoro ONNX model.'),
      });
    }
    return;
  }

  if (type === 'synthesize') {
    if (id !== undefined && id !== null) {
      activeSynthesisIds.add(id);
    }
    try {
      assertNoCustomModuleUrl(msg);
      const text = String(msg.text || '').trim();
      if (!text) {
        throw new Error('Text to synthesize must not be empty.');
      }
      const { voice, lang } = resolveVoiceAndLang(msg.voice, msg.lang);
      const reqGen = loadGeneration;
      const modelTask = ensureModelLoaded(msg.model);
      if (espeakVoiceForLang(lang)) {
        startSpeculativeEspeak();
      }
      const instance = await modelTask;
      const activeGen = ttsInstance ? loadGeneration : reqGen;
      assertNotCanceled(id, activeGen);
      const generated = await generateWithKokoro(instance, text, voice, activeGen, id, lang);
      assertNotCanceled(id, activeGen);
      const samples = toFloat32Samples(generated);
      const sampleRate = Number(generated?.sampling_rate) || 24000;
      const wavBuffer = encodePcmToWav(samples, sampleRate);
      const duration = sampleRate > 0 ? samples.length / sampleRate : 0;
      self.postMessage(
        {
          type: 'audio',
          id,
          wavBuffer,
          sampleRate,
          duration,
        },
        [wavBuffer],
      );
    } catch (err) {
      if (err?.name === SYNTHESIS_CANCELED_ERROR || isSynthesisCanceled(id)) {
        self.postMessage({ type: 'canceled', id });
      } else {
        self.postMessage({
          type: 'error',
          id,
          ...formatWorkerError(err, 'Browser neural synthesis failed.'),
        });
      }
    } finally {
      if (id !== undefined && id !== null) {
        activeSynthesisIds.delete(id);
        canceledSynthesisIds.delete(id);
      }
    }
  }
});

/**
 * Side-effect-free controller factory for the Kokoro ONNX Web Worker.
 *
 * Manages ONNX model lifecycle, multilingual eSpeak WASM lazy-loading,
 * synthesis cancellation, error formatting, and worker RPC routing without
 * touching global `self`.
 */

import {
  DEFAULT_BROWSER_NEURAL_MODEL,
  espeakVoiceForLang,
  resolveKokoroVoiceAndLang,
} from './kokoro-catalog.js';
import {
  MAX_ENGLISH_CHARS,
  buildTokenSafePhonemeChunks,
  sanitizeKokoroPhonemes,
  splitLongStringByWords,
} from './kokoro-chunking.js';
import { encodePcmToWav, stitchAudioChunks, toFloat32Samples } from './kokoro-audio.js';

const KOKORO_VENDOR_DIR_URL = new URL('../../vendor/kokoro/', import.meta.url).href;
const KOKORO_MODULE_URL = new URL('../../vendor/kokoro/index.js', import.meta.url).href;
const ESPEAK_MODULE_URL = new URL('../../vendor/espeak-phonemizer/espeak.mjs', import.meta.url).href;
const ESPEAK_DIST_URL = new URL('../../vendor/espeak-phonemizer', import.meta.url).href;
const SYNTHESIS_CANCELED_ERROR = 'SynthesisCanceledError';
const MAX_WORKER_STACK_CHARS = 800;

function createSynthesisCanceledError() {
  const err = new Error('Synthesis canceled.');
  err.name = SYNTHESIS_CANCELED_ERROR;
  return err;
}

const defaultYieldToEventLoop = () => new Promise((resolve) => setTimeout(resolve, 0));

function assertNoCustomModuleUrl(msg) {
  if (msg && msg.moduleUrl !== undefined && msg.moduleUrl !== null && String(msg.moduleUrl).trim() !== '') {
    throw new Error('Custom moduleUrl overrides are not permitted.');
  }
}

export function formatWorkerError(err, fallbackMessage) {
  const name = typeof err?.name === 'string' && err.name.trim() ? err.name.trim() : 'Error';
  const message = typeof err?.message === 'string' && err.message.trim() ? err.message.trim() : fallbackMessage;
  const rawStack = typeof err?.stack === 'string' ? err.stack.trim() : '';
  const stack = rawStack.length > MAX_WORKER_STACK_CHARS
    ? `${rawStack.slice(0, MAX_WORKER_STACK_CHARS - 1)}…`
    : rawStack;
  return stack ? { error: message, name, stack } : { error: message, name };
}

export function createKokoroWorkerController(options = {}) {
  const post = typeof options.postMessage === 'function' ? options.postMessage : () => {};
  const yieldToEventLoop = typeof options.yieldToEventLoop === 'function'
    ? options.yieldToEventLoop
    : defaultYieldToEventLoop;
  const kokoroVendorDirUrl = options.kokoroVendorDirUrl || KOKORO_VENDOR_DIR_URL;
  const espeakDistUrl = options.espeakDistUrl || ESPEAK_DIST_URL;
  const emit = (msg, transfer) => (transfer ? post(msg, transfer) : post(msg));

  let ttsInstance = null;
  let loadedModelId = '';
  let activeDevice = 'wasm';
  let loadPromise = null;
  let loadGeneration = 0;
  let runtimeLoaderOverride = typeof options.runtimeLoader === 'function' ? options.runtimeLoader : null;
  let phonemizerLoaderOverride = typeof options.phonemizerLoader === 'function' ? options.phonemizerLoader : null;
  let phonemizerPromise = null;
  let activeEspeakVoice = '';
  const activeSynthesisIds = new Set();
  const canceledSynthesisIds = new Set();

  const isSynthesisCanceled = (id) => id !== undefined && id !== null && canceledSynthesisIds.has(id);

  function assertNotCanceled(id, gen) {
    if (isSynthesisCanceled(id)) throw createSynthesisCanceledError();
    if (gen !== undefined && gen !== loadGeneration) throw new Error('Model download canceled.');
  }

  async function ensureEspeakPhonemizer() {
    if (!phonemizerPromise) {
      phonemizerPromise = (async () => {
        const mod = phonemizerLoaderOverride
          ? await phonemizerLoaderOverride()
          : await import(/* @vite-ignore */ ESPEAK_MODULE_URL);
        if (!mod || typeof mod.initialize !== 'function' || typeof mod.setVoice !== 'function'
          || typeof mod.getPhonemes !== 'function') {
          throw new Error('Failed to initialize multilingual Kokoro phonemizer.');
        }
        await mod.initialize(espeakDistUrl);
        return mod;
      })().catch((err) => {
        phonemizerPromise = null;
        activeEspeakVoice = '';
        throw err;
      });
    }
    return phonemizerPromise;
  }

  function startSpeculativeEspeak() {
    const promise = ensureEspeakPhonemizer();
    promise.catch(() => {});
    return promise;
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
        return core ? `${core}${terminator || (clause?.isSentenceEnd ? '.' : '')}` : '';
      })
      .filter(Boolean);
    if (!clauses.length) {
      throw new Error('Browser Neural (Kokoro) could not phonemize this text.');
    }
    return clauses;
  }

  async function runChunkedSynthesis(items, gen, reqId, synthFn) {
    const results = [];
    for (let i = 0; i < items.length; i += 1) {
      if (i > 0) await yieldToEventLoop();
      assertNotCanceled(reqId, gen);
      results.push(await synthFn(items[i]));
    }
    assertNotCanceled(reqId, gen);
    return stitchAudioChunks(results);
  }

  async function generateWithKokoro(instance, text, voice, gen = loadGeneration, reqId = null, lang = '') {
    const { voice: effVoice, lang: effLang } = resolveKokoroVoiceAndLang(voice, lang);
    assertNotCanceled(reqId, gen);
    if (effLang === 'en') {
      const segments = splitLongStringByWords(text, MAX_ENGLISH_CHARS);
      if (segments.length <= 1) {
        const generated = await instance.generate(text, { voice: effVoice });
        assertNotCanceled(reqId, gen);
        return generated;
      }
      return runChunkedSynthesis(segments, gen, reqId, (seg) => instance.generate(seg, { voice: effVoice }));
    }
    if (typeof instance?.tokenizer === 'function' && typeof instance?.generate_from_ids === 'function') {
      assertNotCanceled(reqId, gen);
      const clauses = await phonemizeClausesWithEspeak(text, effLang);
      assertNotCanceled(reqId, gen);
      const chunks = buildTokenSafePhonemeChunks(clauses, (ph, opts) => instance.tokenizer(ph, opts));
      return runChunkedSynthesis(chunks, gen, reqId, (ch) => instance.generate_from_ids(ch.inputIds, { voice: effVoice }));
    }
    // Lightweight test doubles only implement generate(); real kokoro-js
    // instances expose tokenizer() and generate_from_ids().
    const generated = await instance.generate(text, { voice: effVoice });
    assertNotCanceled(reqId, gen);
    return generated;
  }

  function emitLoadProgress(info, gen) {
    if (gen !== loadGeneration) return;
    const rawProgress = Number(info?.progress);
    const loaded = Number(info?.loaded) || 0;
    const total = Number(info?.total) || 0;
    const progress = Number.isFinite(rawProgress)
      ? Math.max(0, Math.min(100, rawProgress))
      : (total > 0 ? Math.max(0, Math.min(100, (loaded / total) * 100)) : 0);
    emit({
      type: 'progress',
      status: String(info?.status || 'downloading'),
      file: String(info?.file || ''),
      progress,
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
      mod.env.wasmPaths = kokoroVendorDirUrl;
    }
    const KokoroTTS = mod?.KokoroTTS || mod?.default?.KokoroTTS || mod?.default;
    if (!KokoroTTS || typeof KokoroTTS.from_pretrained !== 'function') {
      throw new Error('Failed to initialize Kokoro ONNX runtime module.');
    }
    return KokoroTTS;
  }

  async function loadKokoroModel(targetModel, gen) {
    emit({ type: 'progress', status: 'loading', file: '', progress: 0, loaded: 0, total: 0, device: 'wasm' });
    const KokoroTTS = await importKokoroRuntime();
    if (gen !== loadGeneration) throw new Error('Model download canceled.');

    const instance = await KokoroTTS.from_pretrained(targetModel, {
      dtype: 'q8',
      device: 'wasm',
      progress_callback: (info) => emitLoadProgress(info, gen),
    });
    if (gen !== loadGeneration) throw new Error('Model download canceled.');

    ttsInstance = instance;
    activeDevice = 'wasm';
    emit({ type: 'ready', model: targetModel, device: activeDevice });
    return instance;
  }

  function ensureModelLoaded(modelId) {
    const targetModel = String(modelId || DEFAULT_BROWSER_NEURAL_MODEL).trim() || DEFAULT_BROWSER_NEURAL_MODEL;
    if (ttsInstance && loadedModelId === targetModel) return Promise.resolve(ttsInstance);
    if (loadPromise && loadedModelId === targetModel) return loadPromise;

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

  async function handleMessage(rawMsg = {}) {
    const msg = rawMsg || {};
    const { type, id } = msg;

    if (type === 'cancel') {
      loadGeneration += 1;
      loadPromise = null;
      if (!ttsInstance) loadedModelId = '';
      emit({ type: 'canceled', id });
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
        if (msg.preloadEspeak) tasks.push(startSpeculativeEspeak());
        await Promise.all(tasks);
        emit({ type: 'loaded', id, model: loadedModelId, device: activeDevice });
      } catch (err) {
        emit({ type: 'error', id, ...formatWorkerError(err, 'Failed to load Kokoro ONNX model.') });
      }
      return;
    }

    if (type === 'synthesize') {
      if (id !== undefined && id !== null) activeSynthesisIds.add(id);
      try {
        assertNoCustomModuleUrl(msg);
        const text = String(msg.text || '').trim();
        if (!text) throw new Error('Text to synthesize must not be empty.');
        const { voice, lang } = resolveKokoroVoiceAndLang(msg.voice, msg.lang);
        const reqGen = loadGeneration;
        const modelTask = ensureModelLoaded(msg.model);
        if (espeakVoiceForLang(lang)) startSpeculativeEspeak();
        const instance = await modelTask;
        const activeGen = ttsInstance ? loadGeneration : reqGen;
        assertNotCanceled(id, activeGen);
        const generated = await generateWithKokoro(instance, text, voice, activeGen, id, lang);
        assertNotCanceled(id, activeGen);
        const samples = toFloat32Samples(generated);
        const sampleRate = Number(generated?.sampling_rate) || 24000;
        const wavBuffer = encodePcmToWav(samples, sampleRate);
        const duration = sampleRate > 0 ? samples.length / sampleRate : 0;
        emit({ type: 'audio', id, wavBuffer, sampleRate, duration }, [wavBuffer]);
      } catch (err) {
        if (err?.name === SYNTHESIS_CANCELED_ERROR || isSynthesisCanceled(id)) {
          emit({ type: 'canceled', id });
        } else {
          emit({ type: 'error', id, ...formatWorkerError(err, 'Browser neural synthesis failed.') });
        }
      } finally {
        if (id !== undefined && id !== null) {
          activeSynthesisIds.delete(id);
          canceledSynthesisIds.delete(id);
        }
      }
    }
  }

  return {
    handleMessage,
    setRuntimeLoader(loader) {
      runtimeLoaderOverride = typeof loader === 'function' ? loader : null;
    },
    setPhonemizerLoader(loader) {
      phonemizerLoaderOverride = typeof loader === 'function' ? loader : null;
      phonemizerPromise = null;
      activeEspeakVoice = '';
    },
  };
}

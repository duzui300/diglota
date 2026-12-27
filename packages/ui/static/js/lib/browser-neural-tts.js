/**
 * Main-thread controller for zero-setup in-browser Kokoro ONNX neural TTS.
 *
 * Manages lazy Web Worker initialization, download progress reporting,
 * Cache Storage persistence/clearing, cancellation, and WAV Blob synthesis.
 */

import { logError, logWarn } from './diag.js';

export const DEFAULT_BROWSER_NEURAL_MODEL = 'onnx-community/Kokoro-82M-v1.0-ONNX';
export const ESTIMATED_MODEL_SIZE_MB = 86;

export const KOKORO_BROWSER_VOICES = Object.freeze([
  { id: 'af_heart', name: 'Heart (US English)', lang: 'en' },
  { id: 'af_bella', name: 'Bella (US English)', lang: 'en' },
  { id: 'af_nicole', name: 'Nicole (US English)', lang: 'en' },
  { id: 'am_michael', name: 'Michael (US English)', lang: 'en' },
  { id: 'bf_emma', name: 'Emma (UK English)', lang: 'en' },
  { id: 'bm_george', name: 'George (UK English)', lang: 'en' },
  { id: 'ef_dora', name: 'Dora (Spanish)', lang: 'es' },
  { id: 'em_alex', name: 'Alex (Spanish)', lang: 'es' },
  { id: 'ff_siwis', name: 'Siwis (French)', lang: 'fr' },
  { id: 'if_sara', name: 'Sara (Italian)', lang: 'it' },
  { id: 'pf_dora', name: 'Dora (Portuguese)', lang: 'pt' },
  { id: 'hf_alpha', name: 'Alpha (Hindi)', lang: 'hi' },
]);

const KOKORO_LANG_DEFAULTS = Object.freeze({
  en: 'af_heart',
  es: 'ef_dora',
  fr: 'ff_siwis',
  it: 'if_sara',
  pt: 'pf_dora',
  hi: 'hf_alpha',
});

const KOKORO_BROWSER_VOICE_PREFIXES = new Set([
  'af', 'am', 'bf', 'bm',
  'ef', 'em', 'ff', 'fm', 'hf', 'hm', 'if', 'im', 'pf', 'pm',
]);

const KOKORO_LANG_BY_PREFIX_CHAR = Object.freeze({
  a: 'en',
  b: 'en',
  e: 'es',
  f: 'fr',
  h: 'hi',
  i: 'it',
  p: 'pt',
});

let worker = null;
let workerFactory = null;
let reqSeq = 0;
const pendingRequests = new Map();
const synthesisQueue = [];
let activeSynthesis = null;
const stateListeners = new Set();

let state = {
  status: 'idle', // 'idle' | 'downloading' | 'ready' | 'error' | 'unsupported'
  progress: 0,
  loaded: 0,
  total: 0,
  file: '',
  device: '',
  cached: false,
  model: DEFAULT_BROWSER_NEURAL_MODEL,
  error: '',
};

function notifyState() {
  const snapshot = getBrowserNeuralState();
  for (const fn of Array.from(stateListeners)) {
    try {
      fn(snapshot);
    } catch (err) {
      logWarn('browser-neural-tts', 'State listener failed', err);
    }
  }
}

function setState(patch) {
  state = { ...state, ...patch };
  notifyState();
}

export function getBrowserNeuralState() {
  return { ...state };
}

export function subscribeBrowserNeuralState(fn) {
  if (typeof fn !== 'function') return () => {};
  stateListeners.add(fn);
  return () => {
    stateListeners.delete(fn);
  };
}

export function setBrowserNeuralWorkerFactory(factory) {
  workerFactory = typeof factory === 'function' ? factory : null;
}

function normalizeKokoroLangCode(lang) {
  return String(lang || '').trim().toLowerCase().replace('_', '-').split('-')[0];
}

export function isKokoroBrowserVoiceSupported(voice) {
  const prefix = String(voice || '').trim().slice(0, 2).toLowerCase();
  return KOKORO_BROWSER_VOICE_PREFIXES.has(prefix);
}

export function kokoroVoiceLang(voice) {
  if (!isKokoroBrowserVoiceSupported(voice)) return '';
  const first = String(voice || '').trim().charAt(0).toLowerCase();
  return KOKORO_LANG_BY_PREFIX_CHAR[first] || '';
}

export function defaultKokoroVoiceForLang(lang) {
  const code = normalizeKokoroLangCode(lang);
  return (code && KOKORO_LANG_DEFAULTS[code]) || '';
}

export function isKokoroLangSupported(lang) {
  return Boolean(defaultKokoroVoiceForLang(lang));
}

export function isKokoroVoiceCompatibleWithLang(voice, lang) {
  if (!isKokoroBrowserVoiceSupported(voice)) return false;
  const code = normalizeKokoroLangCode(lang);
  if (!code) return true;
  return kokoroVoiceLang(voice) === code;
}

const KOKORO_CACHE_MARKER_KEY = 'diglot.kokoroCachedModel';
const MIN_ONNX_WEIGHT_BYTES = 1024 * 1024; // 1 MiB minimum for real ONNX model weights

function writeCacheCompletionMarker(model) {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(KOKORO_CACHE_MARKER_KEY, String(model || DEFAULT_BROWSER_NEURAL_MODEL));
    }
  } catch { /* private mode */ }
}

function readCacheCompletionMarker() {
  try {
    return typeof localStorage !== 'undefined' ? (localStorage.getItem(KOKORO_CACHE_MARKER_KEY) || '') : '';
  } catch {
    return '';
  }
}

function clearCacheCompletionMarker() {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.removeItem(KOKORO_CACHE_MARKER_KEY);
    }
  } catch { /* private mode */ }
}

export function isBrowserNeuralSupported() {
  if (workerFactory) return true;
  return Boolean(
    typeof Worker !== 'undefined'
    && typeof WebAssembly !== 'undefined'
    && typeof Blob !== 'undefined'
    && typeof URL !== 'undefined'
    && typeof URL.createObjectURL === 'function',
  );
}

function createAbortError(message = 'The operation was aborted.') {
  const err = new Error(message);
  err.name = 'AbortError';
  return err;
}

function rejectAllPending(err) {
  while (synthesisQueue.length > 0) {
    const queued = synthesisQueue.shift();
    queued.cleanup?.();
    try { queued.reject(err); } catch {}
  }
  if (activeSynthesis) {
    const current = activeSynthesis;
    activeSynthesis = null;
    current.cleanup?.();
    if (!current.abandoned) {
      try { current.reject(err); } catch {}
    }
  }
  for (const [id, entry] of pendingRequests.entries()) {
    pendingRequests.delete(id);
    try { entry.reject(err); } catch {}
  }
}

function pickNextQueuedSynthesisIndex() {
  for (let i = 0; i < synthesisQueue.length; i += 1) {
    if (synthesisQueue[i].priority === 'active') return i;
  }
  return synthesisQueue.length > 0 ? 0 : -1;
}

function drainSynthesisQueue() {
  while (!activeSynthesis && synthesisQueue.length > 0) {
    const idx = pickNextQueuedSynthesisIndex();
    if (idx < 0) return;
    const entry = synthesisQueue.splice(idx, 1)[0];
    if (entry.signal?.aborted) {
      entry.cleanup?.();
      try { entry.reject(createAbortError()); } catch {}
      continue;
    }
    let w;
    try {
      w = ensureWorker();
    } catch (err) {
      entry.cleanup?.();
      try { entry.reject(err); } catch {}
      continue;
    }
    const id = ++reqSeq;
    entry.id = id;
    entry.dispatched = true;
    activeSynthesis = entry;
    try {
      w.postMessage({ ...entry.payload, id });
      return;
    } catch (err) {
      activeSynthesis = null;
      entry.cleanup?.();
      try { entry.reject(err); } catch {}
    }
  }
}

function terminateWorker() {
  if (worker) {
    try { worker.terminate?.(); } catch {}
    worker = null;
  }
}

function buildWorkerError(msg) {
  const errMsg = String(msg?.error || 'Browser neural TTS failed.');
  const err = new Error(errMsg);
  if (typeof msg?.name === 'string' && msg.name.trim()) {
    err.name = msg.name.trim();
  }
  if (typeof msg?.stack === 'string' && msg.stack.trim()) {
    err.workerStack = msg.stack.trim();
  }
  return err;
}

function settleWorkerRequest(entry, msg) {
  if (!entry) return;
  if (entry.abandoned) {
    if (msg.type === 'error') {
      const err = buildWorkerError(msg);
      logWarn('browser-neural-tts', 'Abandoned browser neural TTS request failed', err, {
        id: msg.id || entry.id || 0,
        ...(err.workerStack ? { stack: err.workerStack } : {}),
      });
    }
    return;
  }
  if (msg.type === 'loaded') {
    writeCacheCompletionMarker(msg.model || state.model);
    setState({
      status: 'ready',
      progress: 100,
      cached: true,
      model: String(msg.model || state.model),
      device: String(msg.device || state.device || 'wasm'),
      error: '',
    });
    entry.resolve({ model: state.model, device: state.device });
  } else if (msg.type === 'audio') {
    const wavBuffer = msg.wavBuffer;
    const blob = new Blob([wavBuffer], { type: 'audio/wav' });
    entry.resolve({
      blob,
      sampleRate: Number(msg.sampleRate) || 24000,
      duration: Number(msg.duration) || 0,
    });
  } else if (msg.type === 'canceled') {
    const cancelMsg = entry.payload?.type === 'synthesize'
      ? 'Synthesis canceled.'
      : 'Model download canceled.';
    entry.reject(createAbortError(cancelMsg));
  } else if (msg.type === 'error') {
    const err = buildWorkerError(msg);
    if (state.status !== 'ready') {
      setState({ status: 'error', error: err.message });
    }
    logWarn('browser-neural-tts', 'Browser neural TTS worker returned an error', err, {
      id: msg.id || entry.id || 0,
      ...(err.workerStack ? { stack: err.workerStack } : {}),
    });
    entry.reject(err);
  }
}

function ensureWorker() {
  if (worker) return worker;
  if (!isBrowserNeuralSupported()) {
    setState({
      status: 'unsupported',
      error: 'This browser does not support Web Workers or WebAssembly for local neural TTS.',
    });
    throw new Error(state.error);
  }

  const instance = workerFactory
    ? workerFactory()
    : new Worker(new URL('./kokoro-worker.js', import.meta.url), { type: 'module' });

  const handleMessage = (event) => {
    const msg = event?.data || {};
    if (msg.type === 'progress') {
      setState({
        status: 'downloading',
        progress: Number.isFinite(Number(msg.progress)) ? Number(msg.progress) : state.progress,
        loaded: Number(msg.loaded) || 0,
        total: Number(msg.total) || 0,
        file: String(msg.file || ''),
        device: String(msg.device || state.device || ''),
        error: '',
      });
      return;
    }
    if (msg.type === 'ready') {
      writeCacheCompletionMarker(msg.model || state.model);
      setState({
        status: 'ready',
        progress: 100,
        cached: true,
        model: String(msg.model || state.model),
        device: String(msg.device || state.device || 'wasm'),
        error: '',
      });
      return;
    }
    if (activeSynthesis && msg.id === activeSynthesis.id) {
      const current = activeSynthesis;
      activeSynthesis = null;
      current.cleanup?.();
      settleWorkerRequest(current, msg);
      drainSynthesisQueue();
      return;
    }
    const entry = msg.id ? pendingRequests.get(msg.id) : null;
    if (!entry) {
      if (msg.type === 'error') {
        const err = buildWorkerError(msg);
        logWarn('browser-neural-tts', 'Stale browser neural TTS worker error', err, {
          id: msg.id || 0,
          ...(err.workerStack ? { stack: err.workerStack } : {}),
        });
      }
      return;
    }
    pendingRequests.delete(msg.id);
    settleWorkerRequest(entry, msg);
  };

  const handleError = (event) => {
    const errMsg = event?.message || 'Browser neural TTS worker encountered an error.';
    logError('browser-neural-tts', 'Browser neural TTS worker crashed', event?.error || errMsg);
    setState({ status: 'error', error: errMsg });
    rejectAllPending(new Error(errMsg));
    terminateWorker();
  };

  const handleMessageError = (event) => {
    const errMsg = 'Browser neural TTS worker message could not be deserialized.';
    logError('browser-neural-tts', errMsg, event?.data || errMsg);
    setState({ status: 'error', error: errMsg });
    rejectAllPending(new Error(errMsg));
    terminateWorker();
  };

  if (typeof instance.addEventListener === 'function') {
    instance.addEventListener('message', handleMessage);
    instance.addEventListener('error', handleError);
    instance.addEventListener('messageerror', handleMessageError);
  } else {
    instance.onmessage = handleMessage;
    instance.onerror = handleError;
    instance.onmessageerror = handleMessageError;
  }

  worker = instance;
  return worker;
}

function sendWorkerRequest(payload, { signal } = {}) {
  if (signal?.aborted) {
    return Promise.reject(createAbortError());
  }
  const w = ensureWorker();
  const id = ++reqSeq;
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      if (pendingRequests.has(id)) {
        pendingRequests.delete(id);
        reject(createAbortError());
      }
    };
    if (signal) {
      signal.addEventListener('abort', onAbort, { once: true });
    }
    pendingRequests.set(id, {
      resolve: (val) => {
        signal?.removeEventListener?.('abort', onAbort);
        resolve(val);
      },
      reject: (err) => {
        signal?.removeEventListener?.('abort', onAbort);
        reject(err);
      },
    });
    try {
      w.postMessage({ ...payload, id });
    } catch (err) {
      signal?.removeEventListener?.('abort', onAbort);
      pendingRequests.delete(id);
      reject(err);
    }
  });
}

async function isVerifiedOnnxEntry(cache, req) {
  const url = String(req?.url || '');
  if (!/\.onnx(?:[?#]|$)/i.test(url)) return false;
  if (typeof cache?.match !== 'function') {
    return Boolean(readCacheCompletionMarker());
  }
  const resp = await cache.match(req);
  if (!resp) return false;
  const contentLength = Number(resp.headers?.get?.('content-length'));
  if (Number.isFinite(contentLength) && contentLength > 0) {
    return contentLength >= MIN_ONNX_WEIGHT_BYTES;
  }
  if (typeof resp.blob === 'function') {
    const blob = await resp.blob();
    if (blob && Number.isFinite(blob.size)) {
      return blob.size >= MIN_ONNX_WEIGHT_BYTES;
    }
  }
  return Boolean(readCacheCompletionMarker());
}

export async function getBrowserNeuralCacheStatus() {
  if (state.status === 'ready') {
    return { cached: true, entries: 1, supported: isBrowserNeuralSupported() };
  }
  const supported = isBrowserNeuralSupported();
  if (typeof caches === 'undefined' || typeof caches.keys !== 'function') {
    return { cached: state.cached, entries: 0, supported };
  }
  try {
    const names = await caches.keys();
    let entries = 0;
    let hasVerifiedWeights = false;
    for (const name of names) {
      if (!/transformers|kokoro|onnx/i.test(name)) continue;
      const cache = await caches.open(name);
      const keys = await cache.keys();
      const kokoroKeys = keys.filter((req) => /kokoro|onnx/i.test(req?.url || ''));
      entries += kokoroKeys.length;
      if (!hasVerifiedWeights) {
        for (const req of kokoroKeys) {
          if (await isVerifiedOnnxEntry(cache, req)) {
            hasVerifiedWeights = true;
            break;
          }
        }
      }
    }
    const cached = hasVerifiedWeights;
    if (cached !== state.cached) {
      setState({ cached, status: cached && state.status === 'idle' ? 'ready' : state.status });
    }
    return { cached, entries, supported };
  } catch (err) {
    logWarn('browser-neural-tts', 'Failed to inspect browser neural TTS cache', err);
    return { cached: state.cached, entries: 0, supported };
  }
}

export async function preloadBrowserNeuralModel({
  model = DEFAULT_BROWSER_NEURAL_MODEL,
  preloadEspeak = false,
  onProgress,
} = {}) {
  if (!isBrowserNeuralSupported()) {
    const msg = 'This browser does not support Web Workers or WebAssembly for local neural TTS.';
    setState({ status: 'unsupported', error: msg });
    throw new Error(msg);
  }
  const unsub = typeof onProgress === 'function' ? subscribeBrowserNeuralState(onProgress) : null;
  if (state.status !== 'ready') {
    setState({ status: 'downloading', progress: 0, error: '', model });
  }
  try {
    return await sendWorkerRequest({ type: 'load', model, preloadEspeak: Boolean(preloadEspeak) });
  } finally {
    unsub?.();
  }
}

export function cancelBrowserNeuralDownload() {
  if (worker) {
    try { worker.postMessage({ type: 'cancel' }); } catch {}
  }
  rejectAllPending(createAbortError('Model download canceled.'));
  terminateWorker();
  setState({
    status: state.cached ? 'ready' : 'idle',
    progress: state.cached ? 100 : 0,
    loaded: 0,
    total: 0,
    file: '',
    error: '',
  });
}

export async function clearBrowserNeuralCache() {
  cancelBrowserNeuralDownload();
  let deleted = 0;
  if (typeof caches !== 'undefined' && typeof caches.keys === 'function') {
    try {
      const names = await caches.keys();
      for (const name of names) {
        if (!/transformers|kokoro|onnx/i.test(name)) continue;
        const cache = await caches.open(name);
        const keys = await cache.keys();
        for (const req of keys) {
          if (/kokoro|onnx/i.test(req?.url || '')) {
            await cache.delete(req);
            deleted += 1;
          }
        }
      }
    } catch (err) {
      logWarn('browser-neural-tts', 'Failed to clear browser neural TTS cache', err);
    }
  }
  clearCacheCompletionMarker();
  setState({
    status: 'idle',
    progress: 0,
    loaded: 0,
    total: 0,
    file: '',
    cached: false,
    error: '',
  });
  return { cleared: deleted };
}

function enqueueSynthesisRequest(payload, { signal, priority = 'active' } = {}) {
  if (signal?.aborted) {
    return Promise.reject(createAbortError());
  }
  ensureWorker();
  const normPriority = priority === 'prefetch' ? 'prefetch' : 'active';
  return new Promise((resolve, reject) => {
    const entry = {
      id: 0,
      payload,
      priority: normPriority,
      signal: signal || null,
      dispatched: false,
      abandoned: false,
      resolve,
      reject,
      cleanup: null,
    };
    const onAbort = () => {
      entry.cleanup?.();
      if (!entry.dispatched) {
        const idx = synthesisQueue.indexOf(entry);
        if (idx >= 0) synthesisQueue.splice(idx, 1);
        reject(createAbortError());
        return;
      }
      if (activeSynthesis === entry && !entry.abandoned) {
        entry.abandoned = true;
        if (worker && entry.id) {
          try { worker.postMessage({ type: 'cancel_synthesize', id: entry.id }); } catch {}
        }
        reject(createAbortError());
      }
    };
    entry.cleanup = () => {
      signal?.removeEventListener?.('abort', onAbort);
    };
    if (signal) {
      signal.addEventListener('abort', onAbort, { once: true });
    }
    synthesisQueue.push(entry);
    drainSynthesisQueue();
  });
}

export async function synthesizeBrowserNeural(
  text,
  { voice = '', lang = '', model = DEFAULT_BROWSER_NEURAL_MODEL, signal, priority = 'active' } = {},
) {
  const cleaned = String(text || '').trim();
  if (!cleaned) {
    throw new Error('Text to synthesize must not be empty.');
  }
  const requestedVoice = String(voice || '').trim();
  const normLang = normalizeKokoroLangCode(lang);
  if (normLang && !isKokoroLangSupported(normLang)) {
    throw new Error(
      `Browser Neural (Kokoro) does not support ${normLang} offline. `
      + 'Use English, Spanish, French, Hindi, Italian, or Portuguese voices, '
      + 'or switch to Browser Web Speech or Kokoro-FastAPI for other languages.',
    );
  }
  let effVoice = requestedVoice;
  const langFallback = defaultKokoroVoiceForLang(normLang);
  if (!effVoice || !isKokoroBrowserVoiceSupported(effVoice)) {
    if (langFallback) {
      if (requestedVoice) {
        logWarn('browser-neural-tts', 'Ignoring unsupported Kokoro voice override; falling back to language default', null, {
          requestedVoice,
          fallbackVoice: langFallback,
          lang: normLang,
        });
      }
      effVoice = langFallback;
    }
  } else if (normLang && !isKokoroVoiceCompatibleWithLang(effVoice, normLang)) {
    logWarn('browser-neural-tts', 'Ignoring language-mismatched Kokoro voice override; falling back to language default', null, {
      requestedVoice,
      voiceLang: kokoroVoiceLang(effVoice),
      lang: normLang,
      fallbackVoice: langFallback,
    });
    effVoice = langFallback;
  }
  if (!effVoice || !isKokoroBrowserVoiceSupported(effVoice)) {
    const shown = requestedVoice || String(lang || '').trim() || 'this language';
    throw new Error(
      `Browser Neural (Kokoro) does not support ${shown} offline. `
      + 'Use English, Spanish, French, Hindi, Italian, or Portuguese voices, '
      + 'or switch to Browser Web Speech or Kokoro-FastAPI for other languages.',
    );
  }
  const effLang = normLang || kokoroVoiceLang(effVoice);
  const result = await enqueueSynthesisRequest(
    {
      type: 'synthesize',
      text: cleaned,
      voice: effVoice,
      lang: effLang,
      model: model || DEFAULT_BROWSER_NEURAL_MODEL,
    },
    { signal, priority },
  );
  return result.blob;
}

export function resetBrowserNeuralForTests() {
  rejectAllPending(createAbortError('Reset'));
  terminateWorker();
  clearCacheCompletionMarker();
  workerFactory = null;
  state = {
    status: 'idle',
    progress: 0,
    loaded: 0,
    total: 0,
    file: '',
    device: '',
    cached: false,
    model: DEFAULT_BROWSER_NEURAL_MODEL,
    error: '',
  };
}

/**
 * Web Worker lifecycle, RPC dispatch, and prioritized synthesis queue for
 * in-browser Kokoro ONNX neural TTS.
 */

import { logError, logWarn, recordExternalEntry } from './diag.js';
import { clearCacheCompletionMarker, writeCacheCompletionMarker } from './browser-neural-cache.js';
import {
  getBrowserNeuralState,
  resetBrowserNeuralState,
  setBrowserNeuralState,
} from './browser-neural-state.js';

let worker = null;
let workerFactory = null;
let reqSeq = 0;
const pendingRequests = new Map();
const synthesisQueue = [];
let activeSynthesis = null;

export function setBrowserNeuralWorkerFactory(factory) {
  workerFactory = typeof factory === 'function' ? factory : null;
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

function logWorkerError(logMessage, msg, fallbackId = 0) {
  const err = buildWorkerError(msg);
  logWarn('browser-neural-tts', logMessage, err, {
    id: msg.id || fallbackId || 0,
    ...(err.workerStack ? { stack: err.workerStack } : {}),
  });
  return err;
}

function markBrowserNeuralReady(msg = {}) {
  const current = getBrowserNeuralState();
  const model = String(msg.model || current.model);
  const device = String(msg.device || current.device || 'wasm');
  writeCacheCompletionMarker(model);
  setBrowserNeuralState({ status: 'ready', progress: 100, cached: true, model, device, error: '' });
  return { model, device };
}

function handleProgressMessage(msg) {
  const current = getBrowserNeuralState();
  setBrowserNeuralState({
    status: 'downloading',
    progress: Number.isFinite(Number(msg.progress)) ? Number(msg.progress) : current.progress,
    loaded: Number(msg.loaded) || 0,
    total: Number(msg.total) || 0,
    file: String(msg.file || ''),
    device: String(msg.device || current.device || ''),
    error: '',
  });
}

function recoverFromWorkerCrash(errMsg, logMessage, logDetail) {
  logError('browser-neural-tts', logMessage, logDetail);
  setBrowserNeuralState({ status: 'error', error: errMsg });
  rejectAllPending(new Error(errMsg));
  terminateWorker();
}

function settleWorkerRequest(entry, msg) {
  if (!entry) return;
  if (entry.abandoned) {
    if (msg.type === 'error') {
      logWorkerError('Abandoned browser neural TTS request failed', msg, entry.id);
    }
    return;
  }
  if (msg.type === 'loaded') {
    entry.resolve(markBrowserNeuralReady(msg));
  } else if (msg.type === 'audio') {
    const blob = new Blob([msg.wavBuffer], { type: 'audio/wav' });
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
    const err = logWorkerError('Browser neural TTS worker returned an error', msg, entry.id);
    if (getBrowserNeuralState().status !== 'ready') {
      setBrowserNeuralState({ status: 'error', error: err.message });
    }
    entry.reject(err);
  }
}

function handleWorkerMessage(event) {
  const msg = event?.data || {};
  if (msg.type === 'diag') {
    if (msg.entry && typeof msg.entry === 'object') {
      recordExternalEntry(msg.entry);
    }
    return;
  }
  if (msg.type === 'progress') {
    handleProgressMessage(msg);
    return;
  }
  if (msg.type === 'ready') {
    markBrowserNeuralReady(msg);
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
      logWorkerError('Stale browser neural TTS worker error', msg);
    }
    return;
  }
  pendingRequests.delete(msg.id);
  settleWorkerRequest(entry, msg);
}

function handleWorkerError(event) {
  const errMsg = event?.message || 'Browser neural TTS worker encountered an error.';
  recoverFromWorkerCrash(errMsg, 'Browser neural TTS worker crashed', event?.error || errMsg);
}

function handleWorkerMessageError(event) {
  const errMsg = 'Browser neural TTS worker message could not be deserialized.';
  recoverFromWorkerCrash(errMsg, errMsg, event?.data || errMsg);
}

function ensureWorker() {
  if (worker) return worker;
  if (!isBrowserNeuralSupported()) {
    const error = 'This browser does not support Web Workers or WebAssembly for local neural TTS.';
    setBrowserNeuralState({ status: 'unsupported', error });
    throw new Error(error);
  }

  const instance = workerFactory
    ? workerFactory()
    : new Worker(new URL('./kokoro-worker.js', import.meta.url), { type: 'module' });

  if (typeof instance.addEventListener === 'function') {
    instance.addEventListener('message', handleWorkerMessage);
    instance.addEventListener('error', handleWorkerError);
    instance.addEventListener('messageerror', handleWorkerMessageError);
  } else {
    instance.onmessage = handleWorkerMessage;
    instance.onerror = handleWorkerError;
    instance.onmessageerror = handleWorkerMessageError;
  }

  worker = instance;
  return worker;
}

export function sendWorkerRequest(payload, { signal } = {}) {
  if (signal?.aborted) return Promise.reject(createAbortError());
  const w = ensureWorker();
  const id = ++reqSeq;
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      if (!pendingRequests.delete(id)) return;
      reject(createAbortError());
    };
    if (signal) signal.addEventListener('abort', onAbort, { once: true });
    pendingRequests.set(id, {
      resolve: (val) => { signal?.removeEventListener?.('abort', onAbort); resolve(val); },
      reject: (err) => { signal?.removeEventListener?.('abort', onAbort); reject(err); },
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

export function cancelBrowserNeuralDownload() {
  if (worker) {
    try { worker.postMessage({ type: 'cancel' }); } catch {}
  }
  rejectAllPending(createAbortError('Model download canceled.'));
  terminateWorker();
  const cached = getBrowserNeuralState().cached;
  setBrowserNeuralState({
    status: cached ? 'ready' : 'idle', progress: cached ? 100 : 0,
    loaded: 0, total: 0, file: '', error: '',
  });
}

export function enqueueSynthesisRequest(payload, { signal, priority = 'active' } = {}) {
  if (signal?.aborted) {
    return Promise.reject(createAbortError());
  }
  ensureWorker();
  const normPriority = priority === 'prefetch' ? 'prefetch' : 'active';
  return new Promise((resolve, reject) => {
    const entry = {
      id: 0, payload, priority: normPriority, signal: signal || null,
      dispatched: false, abandoned: false, resolve, reject, cleanup: null,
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
    entry.cleanup = () => { signal?.removeEventListener?.('abort', onAbort); };
    if (signal) signal.addEventListener('abort', onAbort, { once: true });
    synthesisQueue.push(entry);
    drainSynthesisQueue();
  });
}

export function resetBrowserNeuralForTests() {
  rejectAllPending(createAbortError('Reset'));
  terminateWorker();
  clearCacheCompletionMarker();
  workerFactory = null;
  resetBrowserNeuralState();
}

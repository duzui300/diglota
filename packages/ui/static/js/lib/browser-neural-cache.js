/**
 * Cache Storage verification and localStorage completion marker helpers for
 * in-browser Kokoro ONNX neural TTS weights.
 */

import { logWarn } from './diag.js';
import { DEFAULT_BROWSER_NEURAL_MODEL } from './kokoro-catalog.js';

export const KOKORO_CACHE_MARKER_KEY = 'diglot.kokoroCachedModel';
export const MIN_ONNX_WEIGHT_BYTES = 1024 * 1024; // 1 MiB minimum for real ONNX model weights

const CACHE_NAME_RE = /transformers|kokoro|onnx/i;
const CACHE_URL_RE = /kokoro|onnx/i;
const ONNX_URL_RE = /\.onnx(?:[?#]|$)/i;

export function writeCacheCompletionMarker(model) {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(KOKORO_CACHE_MARKER_KEY, String(model || DEFAULT_BROWSER_NEURAL_MODEL));
    }
  } catch { /* private mode */ }
}

export function readCacheCompletionMarker() {
  try {
    return typeof localStorage !== 'undefined' ? (localStorage.getItem(KOKORO_CACHE_MARKER_KEY) || '') : '';
  } catch {
    return '';
  }
}

export function clearCacheCompletionMarker() {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.removeItem(KOKORO_CACHE_MARKER_KEY);
    }
  } catch { /* private mode */ }
}

export async function isVerifiedOnnxEntry(cache, req) {
  const url = String(req?.url || '');
  if (!ONNX_URL_RE.test(url)) return false;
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

async function hasVerifiedWeightsInCache(cache, kokoroKeys) {
  for (const req of kokoroKeys) {
    if (await isVerifiedOnnxEntry(cache, req)) return true;
  }
  return false;
}

export async function getBrowserNeuralCacheStatus({
  state = null,
  isSupported = () => false,
  onCacheChange = null,
} = {}) {
  const supported = Boolean(isSupported());
  if (state?.status === 'ready') {
    return { cached: true, entries: 1, supported };
  }
  const prevCached = Boolean(state?.cached);
  if (typeof caches === 'undefined' || typeof caches.keys !== 'function') {
    return { cached: prevCached, entries: 0, supported };
  }
  try {
    const names = await caches.keys();
    let entries = 0;
    let hasVerifiedWeights = false;
    for (const name of names) {
      if (!CACHE_NAME_RE.test(name)) continue;
      const cache = await caches.open(name);
      const keys = await cache.keys();
      const kokoroKeys = keys.filter((req) => CACHE_URL_RE.test(req?.url || ''));
      entries += kokoroKeys.length;
      if (!hasVerifiedWeights) {
        hasVerifiedWeights = await hasVerifiedWeightsInCache(cache, kokoroKeys);
      }
    }
    const cached = hasVerifiedWeights;
    if (cached !== prevCached) {
      onCacheChange?.(cached);
    }
    return { cached, entries, supported };
  } catch (err) {
    logWarn('browser-neural-tts', 'Failed to inspect browser neural TTS cache', err);
    return { cached: prevCached, entries: 0, supported };
  }
}

export async function clearBrowserNeuralCache({
  onBeforeClear = null,
  onCleared = null,
} = {}) {
  onBeforeClear?.();
  let deleted = 0;
  if (typeof caches !== 'undefined' && typeof caches.keys === 'function') {
    try {
      const names = await caches.keys();
      for (const name of names) {
        if (!CACHE_NAME_RE.test(name)) continue;
        const cache = await caches.open(name);
        const keys = await cache.keys();
        for (const req of keys) {
          if (CACHE_URL_RE.test(req?.url || '')) {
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
  onCleared?.();
  return { cleared: deleted };
}

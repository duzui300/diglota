/**
 * Neural/remote TTS prefetch transport: owns per-slot AbortControllers,
 * LRU audio blob URL cache, in-flight request deduplication, and synthesis
 * dispatch for both remote HTTP TTS and in-browser ONNX TTS.
 */

import { logWarn } from './diag.js';
import { synthesizeBrowserNeural } from './browser-neural-tts.js';
import { DEFAULT_BROWSER_NEURAL_MODEL } from './kokoro-catalog.js';
import {
  baseCode,
  getLanguagePair,
  getVoiceOverride,
  normalizeLangCode,
  targetCode,
} from './language.js';
import { resolveSpeakRole } from './speech-text.js';

const MAX_PREFETCH_ENTRIES = 6;

let prefetchPairGetter = () => getLanguagePair();
let activeUrlGetter = () => null;
let configGetter = () => ({ provider: 'browser', base_url: '', model: '' });
let effectiveProviderGetter = () => 'browser';

// In-memory audio blob URL prefetch cache keyed by `${provider}|...|${text}`.
const prefetchCache = new Map();
const prefetchInflight = new Map();
let cacheGeneration = 0;

// Per-slot AbortControllers for neural TTS requests.
let activeTtsController = null;
let prefetchTtsController = null;
let snippetTtsController = null;

export function registerPrefetchPairGetter(fn) {
  prefetchPairGetter = typeof fn === 'function' ? fn : () => getLanguagePair();
}

export function registerPrefetchActiveUrlGetter(fn) {
  activeUrlGetter = typeof fn === 'function' ? fn : () => null;
}

export function registerPrefetchProviderHooks({ getConfig, getEffectiveProvider } = {}) {
  if (typeof getConfig === 'function') configGetter = getConfig;
  if (typeof getEffectiveProvider === 'function') effectiveProviderGetter = getEffectiveProvider;
}

export function isPrefetchUrlCached(url) {
  return Boolean(url && Array.from(prefetchCache.values()).includes(url));
}

function currentPair(pair = null) {
  return pair || prefetchPairGetter();
}

export function isAbortError(err) {
  return Boolean(err && err.name === 'AbortError');
}

function createAbortError() {
  const err = new Error('The operation was aborted.');
  err.name = 'AbortError';
  return err;
}

function getSlotController(slot) {
  if (slot === 'active') return activeTtsController;
  if (slot === 'prefetch') return prefetchTtsController;
  if (slot === 'snippet') return snippetTtsController;
  return null;
}

function setSlotController(slot, controller) {
  if (slot === 'active') activeTtsController = controller;
  else if (slot === 'prefetch') prefetchTtsController = controller;
  else if (slot === 'snippet') snippetTtsController = controller;
}

export function abortTtsController(slot) {
  const controller = getSlotController(slot);
  if (!controller) return;
  setSlotController(slot, null);
  try { controller.abort(); } catch (err) { logWarn('speech', 'Failed to abort TTS request', err, { slot }); }
}

function clearTtsControllerIfCurrent(slot, controller) {
  if (controller && getSlotController(slot) === controller) {
    setSlotController(slot, null);
  }
}

function startTtsController(slot) {
  abortTtsController(slot);
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  setSlotController(slot, controller);
  return controller;
}

export function abortAllTtsControllers() {
  abortTtsController('active');
  abortTtsController('prefetch');
  abortTtsController('snippet');
}

export function clearPrefetchCache() {
  cacheGeneration += 1;
  abortAllTtsControllers();
  const activeUrl = activeUrlGetter();
  for (const url of prefetchCache.values()) {
    if (url && url !== activeUrl) {
      try { URL.revokeObjectURL(url); } catch (err) { logWarn('speech', 'Failed to revoke prefetched audio URL', err); }
    }
  }
  prefetchCache.clear();
  prefetchInflight.clear();
}

export function prefetchKey(text, role, _rateMultiplier = 1.0, pair = null) {
  const effectivePair = currentPair(pair);
  const roleKey = resolveSpeakRole(text, role, effectivePair);
  const lang = normalizeLangCode(roleKey === 'base' ? baseCode(effectivePair) : targetCode(effectivePair));
  const effProvider = effectiveProviderGetter(roleKey, effectivePair);
  const voice = getVoiceOverride(roleKey, effectivePair, effProvider);
  const config = configGetter();
  return `${effProvider}|${config.base_url || ''}|${config.model || ''}|${lang}|${voice}|1.00|${text}`;
}

export function hasCachedTtsAudio(text, role, rateMultiplier = 1.0, pair = null) {
  const key = prefetchKey(text, role, rateMultiplier, pair);
  return prefetchCache.has(key);
}

function promoteInflightSlot(existing, slot) {
  if (slot === 'active' && existing.slot === 'prefetch') {
    if (activeTtsController && activeTtsController !== existing.controller) {
      abortTtsController('active');
    }
    if (prefetchTtsController === existing.controller) {
      prefetchTtsController = null;
    }
    activeTtsController = existing.controller;
    existing.slot = 'active';
  } else if (slot !== existing.slot && getSlotController(slot) !== existing.controller) {
    abortTtsController(slot);
  }
}

function evictOldestPrefetchEntry() {
  const activeUrl = activeUrlGetter();
  while (prefetchCache.size >= MAX_PREFETCH_ENTRIES) {
    const oldestKey = prefetchCache.keys().next().value;
    const oldestUrl = prefetchCache.get(oldestKey);
    prefetchCache.delete(oldestKey);
    if (oldestUrl && oldestUrl !== activeUrl) {
      try { URL.revokeObjectURL(oldestUrl); } catch (err) {
        logWarn('speech', 'Failed to revoke evicted TTS audio URL', err);
      }
    }
  }
}

function cacheSynthesizedBlob(key, blob, isStale) {
  const url = URL.createObjectURL(blob);
  if (isStale()) {
    try { URL.revokeObjectURL(url); } catch (err) {
      logWarn('speech', 'Failed to revoke stale TTS audio URL', err);
    }
    throw createAbortError();
  }
  evictOldestPrefetchEntry();
  prefetchCache.set(key, url);
  return url;
}

async function fetchRemoteTtsBlob({ text, roleKey, voice, lang, pair, signal, isStale }) {
  const res = await fetch('/api/tts/speak', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Diglota-Request': '1',
    },
    body: JSON.stringify({
      text,
      role: roleKey,
      voice,
      speed: 1.0,
      lang,
      pair: pair?.id || undefined,
    }),
    signal,
  });
  if (!res.ok) {
    if (isStale()) throw createAbortError();
    let detail = `HTTP ${res.status}`;
    let data = null;
    try {
      data = await res.json();
      if (data?.detail) detail = data.detail;
    } catch (err) {
      logWarn('speech', 'Failed to parse TTS error response', err, { status: res.status });
    }
    if (isStale()) throw createAbortError();
    const error = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
    error.status = res.status;
    if (data && typeof data === 'object') error.data = data;
    const bodyRequestId = data && typeof data.request_id === 'string' ? data.request_id.trim() : '';
    const headerRequestId = typeof res.headers?.get === 'function'
      ? String(res.headers.get('X-Request-ID') || '').trim()
      : '';
    const requestId = bodyRequestId || headerRequestId;
    if (requestId) error.requestId = requestId;
    logWarn('speech', 'Remote TTS request failed', error, { status: res.status });
    throw error;
  }
  return res.blob();
}

export async function fetchTtsAudioUrl(text, role, rateMultiplier = 1.0, { slot = 'active', pair } = {}) {
  const effectivePair = currentPair(pair);
  const roleKey = resolveSpeakRole(text, role, effectivePair);
  const key = prefetchKey(text, roleKey, rateMultiplier, effectivePair);
  if (prefetchCache.has(key)) {
    abortTtsController(slot);
    return prefetchCache.get(key);
  }

  const existing = prefetchInflight.get(key);
  if (existing && existing.generation === cacheGeneration && !existing.controller?.signal?.aborted) {
    promoteInflightSlot(existing, slot);
    return existing.promise;
  }

  const config = configGetter();
  const effProvider = effectiveProviderGetter(roleKey, effectivePair);
  const voice = getVoiceOverride(roleKey, effectivePair, effProvider) || undefined;
  const lang = roleKey === 'base' ? baseCode(effectivePair) : targetCode(effectivePair);
  const generation = cacheGeneration;
  const controller = startTtsController(slot);
  const signal = controller?.signal;
  const isStale = () => Boolean(signal?.aborted) || generation !== cacheGeneration;

  const entry = {
    promise: null,
    controller,
    generation,
    slot,
  };

  const blobPromise = config.provider === 'browser_neural'
    ? synthesizeBrowserNeural(text, {
      voice,
      lang,
      model: DEFAULT_BROWSER_NEURAL_MODEL,
      signal,
      priority: slot === 'prefetch' ? 'prefetch' : 'active',
    })
    : fetchRemoteTtsBlob({ text, roleKey, voice, lang, pair: effectivePair, signal, isStale });

  const req = blobPromise
    .then((blob) => cacheSynthesizedBlob(key, blob, isStale))
    .finally(() => {
      if (prefetchInflight.get(key) === entry) {
        prefetchInflight.delete(key);
      }
      clearTtsControllerIfCurrent(entry.slot, controller);
    });

  entry.promise = req;
  prefetchInflight.set(key, entry);
  return req;
}

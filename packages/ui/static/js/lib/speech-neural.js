/**
 * Neural / remote / in-browser ONNX TTS transport: provider config, audio
 * blob URL prefetch cache, per-slot AbortControllers, and HTML5 Audio playback.
 */

import { logWarn } from './diag.js';
import {
  isBrowserNeuralSupported,
  synthesizeBrowserNeural,
} from './browser-neural-tts.js';
import {
  DEFAULT_BROWSER_NEURAL_MODEL,
  KOKORO_BROWSER_VOICES,
  isKokoroLangSupported,
  isRemoteKokoroLangSupported,
} from './kokoro-catalog.js';
import {
  baseCode,
  getLanguagePair,
  getVoiceOverride,
  getVoiceOverrides,
  normalizeLangCode,
  setActiveVoiceProvider,
  setVoiceOverrides,
  targetCode,
  ttsRateFor,
} from './language.js';
import { resolveSpeakRole } from './speech-text.js';

const MAX_PREFETCH_ENTRIES = 6;

let speechPairGetter = () => getLanguagePair();
let voiceRefreshHook = () => {};
let fallbackWarned = false;

let activeAudio = null;
let activeAudioUrl = null;
let activeAudioRole = 'target';
let activeAudioPair = null;
let activeAudioSuspended = false;
let activeAudioFinish = null;

let ttsConfig = {
  provider: 'browser',
  ready: true,
  model: '',
  base_url: '',
  remoteVoices: [],
};

// In-memory audio blob URL prefetch cache keyed by `${provider}|...|${text}`.
const prefetchCache = new Map();
const prefetchInflight = new Map();
let cacheGeneration = 0;

// Per-slot AbortControllers for neural TTS requests.
let activeTtsController = null;
let prefetchTtsController = null;
let snippetTtsController = null;

export function registerNeuralSpeechPairGetter(fn) {
  speechPairGetter = typeof fn === 'function' ? fn : () => getLanguagePair();
}

export function registerNeuralVoiceRefreshHook(fn) {
  voiceRefreshHook = typeof fn === 'function' ? fn : () => {};
}

function currentPair(pair = null) {
  return pair || speechPairGetter();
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

export function getFallbackWarned() {
  return fallbackWarned;
}

export function markFallbackWarned() {
  fallbackWarned = true;
}

export function getTtsConfig() {
  return { ...ttsConfig, remoteVoices: [...ttsConfig.remoteVoices] };
}

function normalizeTtsConfig(config, prev) {
  const provider = String(config.provider || 'browser').trim().toLowerCase() || 'browser';
  const ready = (provider === 'browser' || provider === 'browser_neural')
    ? true
    : Boolean(config.ready);
  const model = provider === 'browser_neural'
    ? DEFAULT_BROWSER_NEURAL_MODEL
    : (provider === 'browser'
      ? ''
      : (config.model !== undefined ? String(config.model || '') : prev.model));
  const base_url = (provider === 'browser' || provider === 'browser_neural')
    ? ''
    : (config.base_url !== undefined ? String(config.base_url || '') : prev.base_url);

  let remoteVoices = prev.remoteVoices;
  if (Array.isArray(config.voices)) {
    remoteVoices = config.voices.map((v) => ({ ...v }));
  } else if (provider === 'browser_neural') {
    remoteVoices = KOKORO_BROWSER_VOICES.map((v) => ({ ...v }));
  } else if (provider === 'browser' || prev.provider !== provider) {
    remoteVoices = [];
  }

  return {
    ...prev,
    provider,
    ready,
    model,
    base_url,
    remoteVoices,
  };
}

export function updateTtsConfig(config) {
  if (!config || typeof config !== 'object') {
    return { config: getTtsConfig(), providerChanged: false, configChanged: false };
  }
  const prev = ttsConfig;
  const prevVoicesJson = JSON.stringify(getVoiceOverrides());
  const next = normalizeTtsConfig(config, prev);

  ttsConfig = next;
  setActiveVoiceProvider(next.provider);

  if (config.voices && !Array.isArray(config.voices) && typeof config.voices === 'object') {
    setVoiceOverrides(config.voices, { persist: true, provider: next.provider });
  }
  if (config.saved_voices && typeof config.saved_voices === 'object') {
    setVoiceOverrides(config.saved_voices, { persist: true, provider: next.provider });
  }

  const nextVoicesJson = JSON.stringify(getVoiceOverrides());
  const providerChanged = prev.provider !== next.provider;
  const configChanged = providerChanged
    || prev.ready !== next.ready
    || prev.model !== next.model
    || prev.base_url !== next.base_url
    || prevVoicesJson !== nextVoicesJson;

  if (configChanged) {
    fallbackWarned = false;
    clearPrefetchCache();
  }
  voiceRefreshHook();
  return { config: getTtsConfig(), providerChanged, configChanged };
}

export function clearPrefetchCache() {
  cacheGeneration += 1;
  abortAllTtsControllers();
  for (const url of prefetchCache.values()) {
    if (url && url !== activeAudioUrl) {
      try { URL.revokeObjectURL(url); } catch (err) { logWarn('speech', 'Failed to revoke prefetched audio URL', err); }
    }
  }
  prefetchCache.clear();
  prefetchInflight.clear();
}

export function useNeuralTts() {
  if (!ttsConfig.provider || ttsConfig.provider === 'browser' || !ttsConfig.ready) {
    return false;
  }
  const hasAudio = typeof Audio !== 'undefined'
    && typeof URL !== 'undefined'
    && typeof URL.createObjectURL === 'function';
  if (!hasAudio) return false;
  if (ttsConfig.provider === 'browser_neural') {
    return isBrowserNeuralSupported();
  }
  return typeof fetch === 'function';
}

function resolveRoleLang(role, effectivePair) {
  if (role === 'base') return baseCode(effectivePair);
  if (role === 'target' || !role) return targetCode(effectivePair);
  const normRole = normalizeLangCode(role);
  const baseNorm = normalizeLangCode(baseCode(effectivePair));
  const targetNorm = normalizeLangCode(targetCode(effectivePair));
  if (normRole === baseNorm) return baseCode(effectivePair);
  if (normRole === targetNorm) return targetCode(effectivePair);
  return normRole || targetCode(effectivePair);
}

export function isNeuralRoleSupported(role = 'target', pair = null) {
  if (!useNeuralTts()) return false;
  const effectivePair = currentPair(pair);
  const lang = resolveRoleLang(role, effectivePair);
  if (ttsConfig.provider === 'browser_neural') {
    return isKokoroLangSupported(lang);
  }
  if (ttsConfig.provider === 'kokoro') {
    return isRemoteKokoroLangSupported(lang, ttsConfig.remoteVoices);
  }
  return true;
}

export function effectiveProviderForRole(role = 'target', pair = null, providerOrConfig = null) {
  if (providerOrConfig == null) {
    if (!useNeuralTts() || !isNeuralRoleSupported(role, pair)) {
      return 'browser';
    }
    return ttsConfig.provider;
  }
  const isObj = typeof providerOrConfig === 'object';
  const rawProvider = isObj ? providerOrConfig.provider : providerOrConfig;
  const provider = String(rawProvider || 'browser').trim().toLowerCase() || 'browser';
  if (provider === 'browser' || (isObj && providerOrConfig.ready === false)) {
    return 'browser';
  }
  if (provider === 'browser_neural') {
    const effectivePair = currentPair(pair);
    const lang = resolveRoleLang(role, effectivePair);
    return isKokoroLangSupported(lang) ? 'browser_neural' : 'browser';
  }
  if (provider === 'kokoro') {
    const effectivePair = currentPair(pair);
    const lang = resolveRoleLang(role, effectivePair);
    const voices = isObj && Array.isArray(providerOrConfig.remoteVoices)
      ? providerOrConfig.remoteVoices
      : (isObj && Array.isArray(providerOrConfig.voices)
        ? providerOrConfig.voices
        : (ttsConfig.provider === 'kokoro' ? ttsConfig.remoteVoices : []));
    return isRemoteKokoroLangSupported(lang, voices) ? 'kokoro' : 'browser';
  }
  return provider;
}

function applyAudioPlaybackRate(audio, role, rateMultiplier, pair) {
  if (!audio) return;
  const effectivePair = currentPair(pair);
  const roleKey = role === 'base' ? 'base' : 'target';
  const rate = Math.min(Math.max(ttsRateFor(roleKey, effectivePair) * (Number(rateMultiplier) || 1.0), 0.5), 2.0);
  try {
    audio.playbackRate = rate;
    if ('preservesPitch' in audio) audio.preservesPitch = true;
    else audio.preservesPitch = true;
    if ('mozPreservesPitch' in audio) audio.mozPreservesPitch = true;
    if ('webkitPreservesPitch' in audio) audio.webkitPreservesPitch = true;
  } catch (err) {
    logWarn('speech', 'Failed to apply audio playbackRate', err);
  }
}

export function setActiveAudioRate(rateMultiplier) {
  if (!activeAudio) return false;
  applyAudioPlaybackRate(activeAudio, activeAudioRole, rateMultiplier, activeAudioPair);
  return true;
}

export function hasActiveAudio() {
  return Boolean(activeAudio && !activeAudioSuspended);
}

export function hasSuspendedAudio() {
  return Boolean(activeAudio && activeAudioSuspended);
}

export function suspendActiveAudio() {
  if (!activeAudio || activeAudioSuspended) return false;
  try {
    activeAudio.pause();
    activeAudioSuspended = true;
    return true;
  } catch (err) {
    logWarn('speech', 'Failed to pause active audio element', err);
    return false;
  }
}

export async function resumeActiveAudio(rateMultiplier = null) {
  if (!activeAudio || !activeAudioSuspended) return false;
  if (rateMultiplier !== null && rateMultiplier !== undefined) {
    applyAudioPlaybackRate(activeAudio, activeAudioRole, rateMultiplier, activeAudioPair);
  }
  activeAudioSuspended = false;
  try {
    const playPromise = activeAudio.play();
    if (playPromise && typeof playPromise.then === 'function') {
      await playPromise;
    }
    return true;
  } catch (err) {
    logWarn('speech', 'Failed to resume suspended audio element', err);
    activeAudioSuspended = false;
    stopActiveAudio();
    return false;
  }
}

export function stopActiveAudio() {
  activeAudioSuspended = false;
  if (activeAudio) {
    try {
      activeAudio.onended = null;
      activeAudio.onerror = null;
      activeAudio.ontimeupdate = null;
      activeAudio.pause();
      activeAudio.src = '';
    } catch (err) {
      logWarn('speech', 'Failed to stop active audio element', err);
    }
    activeAudio = null;
  }
  activeAudioRole = 'target';
  activeAudioPair = null;
  if (activeAudioUrl && !Array.from(prefetchCache.values()).includes(activeAudioUrl)) {
    try { URL.revokeObjectURL(activeAudioUrl); } catch (err) {
      logWarn('speech', 'Failed to revoke active audio URL', err);
    }
  }
  activeAudioUrl = null;
}

export function cancelNeuralSpeech({ audio = true } = {}) {
  abortAllTtsControllers();
  const settle = activeAudioFinish;
  activeAudioFinish = null;
  if (audio) stopActiveAudio();
  if (typeof settle === 'function') {
    try { settle({ status: 'canceled' }); } catch (err) {
      logWarn('speech', 'Failed to settle canceled audio promise', err);
    }
  }
}

export function prefetchKey(text, role, _rateMultiplier = 1.0, pair = null) {
  const effectivePair = currentPair(pair);
  const roleKey = resolveSpeakRole(text, role, effectivePair);
  const lang = normalizeLangCode(roleKey === 'base' ? baseCode(effectivePair) : targetCode(effectivePair));
  const effProvider = effectiveProviderForRole(roleKey, effectivePair);
  const voice = getVoiceOverride(roleKey, effectivePair, effProvider);
  return `${effProvider}|${ttsConfig.base_url || ''}|${ttsConfig.model || ''}|${lang}|${voice}|1.00|${text}`;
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
  while (prefetchCache.size >= MAX_PREFETCH_ENTRIES) {
    const oldestKey = prefetchCache.keys().next().value;
    const oldestUrl = prefetchCache.get(oldestKey);
    prefetchCache.delete(oldestKey);
    if (oldestUrl && oldestUrl !== activeAudioUrl) {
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

  const voice = getVoiceOverride(roleKey, effectivePair, ttsConfig.provider) || undefined;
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

  const blobPromise = ttsConfig.provider === 'browser_neural'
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

function isAutoplayBlockError(err) {
  return err?.name === 'NotAllowedError'
    || /notallowederror|not allowed|user gesture|autoplay/i.test(String(err?.message || ''));
}

function classifyPlayError(err, fallbackError) {
  if (isAutoplayBlockError(err)) {
    return { status: 'autoplay-blocked', error: err?.name || 'NotAllowedError' };
  }
  return { status: 'error', error: err?.message || fallbackError };
}

export function playAudioUrl(
  url,
  isValid,
  {
    role = 'target',
    rateMultiplier = 1.0,
    pair = null,
    onProgress = null,
  } = {},
) {
  return new Promise((resolve) => {
    if (!isValid()) {
      resolve({ status: 'canceled' });
      return;
    }
    const prevFinish = activeAudioFinish;
    activeAudioFinish = null;
    stopActiveAudio();
    if (typeof prevFinish === 'function') {
      try { prevFinish({ status: 'canceled' }); } catch (err) {
        logWarn('speech', 'Failed to settle previous audio playback', err);
      }
    }
    const effectivePair = currentPair(pair);
    const audio = new Audio(url);
    activeAudio = audio;
    activeAudioUrl = url;
    activeAudioRole = role === 'base' ? 'base' : 'target';
    activeAudioPair = effectivePair;
    activeAudioSuspended = false;
    applyAudioPlaybackRate(audio, activeAudioRole, rateMultiplier, effectivePair);

    let settled = false;
    const finish = (result) => {
      if (settled) return;
      settled = true;
      if (activeAudioFinish === finish) activeAudioFinish = null;
      if (activeAudio === audio) {
        audio.onended = null;
        audio.onerror = null;
        audio.ontimeupdate = null;
        activeAudio = null;
        activeAudioSuspended = false;
      }
      resolve(result);
    };
    activeAudioFinish = finish;
    audio.onended = () => finish({ status: 'ok' });
    audio.onerror = () => finish({ status: 'error', error: 'audio-playback-failed' });
    if (typeof onProgress === 'function') {
      audio.ontimeupdate = () => {
        if (settled || activeAudio !== audio || activeAudioSuspended || !isValid()) return;
        try {
          onProgress(audio.currentTime, audio.duration);
        } catch (err) {
          logWarn('speech', 'Audio progress callback failed', err);
        }
      };
    }
    try {
      const playPromise = audio.play();
      if (playPromise && typeof playPromise.catch === 'function') {
        playPromise.catch((err) => {
          if (!isValid()) {
            finish({ status: 'canceled' });
            return;
          }
          finish(classifyPlayError(err, 'audio-play-rejected'));
        });
      }
    } catch (err) {
      finish(classifyPlayError(err, 'audio-play-threw'));
    }
  });
}

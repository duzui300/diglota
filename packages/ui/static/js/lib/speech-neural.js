/**
 * Neural / remote / in-browser ONNX TTS transport: provider config, audio
 * blob URL prefetch cache, per-slot AbortControllers, and HTML5 Audio playback.
 */

import { logWarn } from './diag.js';
import {
  DEFAULT_BROWSER_NEURAL_MODEL,
  KOKORO_BROWSER_VOICES,
  isBrowserNeuralSupported,
  synthesizeBrowserNeural,
} from './browser-neural-tts.js';
import {
  baseCode,
  getLanguagePair,
  getVoiceOverride,
  getVoiceOverrides,
  setVoiceOverrides,
  targetCode,
  ttsRateFor,
} from './language.js';
import { pickVoice, resolveSpeakRole } from './speech-web.js';

const MAX_PREFETCH_ENTRIES = 6;

let speechPairGetter = () => getLanguagePair();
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

export function updateTtsConfig(config) {
  if (!config || typeof config !== 'object') {
    return { config: getTtsConfig(), providerChanged: false, configChanged: false };
  }
  const prevProvider = ttsConfig.provider;
  const prevReady = ttsConfig.ready;
  const prevModel = ttsConfig.model;
  const prevBaseUrl = ttsConfig.base_url;
  const prevVoicesJson = JSON.stringify(getVoiceOverrides());

  const provider = String(config.provider || 'browser').trim().toLowerCase() || 'browser';
  const nextReady = (provider === 'browser' || provider === 'browser_neural')
    ? true
    : Boolean(config.ready);
  const nextModel = provider === 'browser_neural'
    ? DEFAULT_BROWSER_NEURAL_MODEL
    : (provider === 'browser'
      ? ''
      : (config.model !== undefined ? String(config.model || '') : ttsConfig.model));
  const nextBaseUrl = (provider === 'browser' || provider === 'browser_neural')
    ? ''
    : (config.base_url !== undefined ? String(config.base_url || '') : ttsConfig.base_url);

  let nextRemoteVoices = ttsConfig.remoteVoices;
  if (Array.isArray(config.voices)) {
    nextRemoteVoices = config.voices.map((v) => ({ ...v }));
  } else if (provider === 'browser_neural') {
    nextRemoteVoices = KOKORO_BROWSER_VOICES.map((v) => ({ ...v }));
  } else if (provider === 'browser' || prevProvider !== provider) {
    nextRemoteVoices = [];
  }

  ttsConfig = {
    ...ttsConfig,
    provider,
    ready: nextReady,
    model: nextModel,
    base_url: nextBaseUrl,
    remoteVoices: nextRemoteVoices,
  };
  if (config.voices && !Array.isArray(config.voices) && typeof config.voices === 'object') {
    setVoiceOverrides(config.voices, { persist: true });
  }
  if (config.saved_voices && typeof config.saved_voices === 'object') {
    setVoiceOverrides(config.saved_voices, { persist: true });
  }

  const nextVoicesJson = JSON.stringify(getVoiceOverrides());
  const providerChanged = prevProvider !== provider;
  const configChanged = providerChanged
    || prevReady !== ttsConfig.ready
    || prevModel !== ttsConfig.model
    || prevBaseUrl !== ttsConfig.base_url
    || prevVoicesJson !== nextVoicesJson;

  if (configChanged) {
    fallbackWarned = false;
    clearPrefetchCache();
  }
  pickVoice();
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
  const voice = getVoiceOverride(roleKey, effectivePair.id);
  return `${ttsConfig.provider}|${ttsConfig.base_url || ''}|${ttsConfig.model || ''}|${effectivePair.id || ''}|${roleKey}|${voice}|1.00|${text}`;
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
    return existing.promise;
  }

  const voice = getVoiceOverride(roleKey, effectivePair.id) || undefined;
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

  const cacheBlobUrl = (blob) => {
    const url = URL.createObjectURL(blob);
    if (isStale()) {
      try { URL.revokeObjectURL(url); } catch (err) {
        logWarn('speech', 'Failed to revoke stale TTS audio URL', err);
      }
      throw createAbortError();
    }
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
    prefetchCache.set(key, url);
    return url;
  };

  const req = (ttsConfig.provider === 'browser_neural'
    ? synthesizeBrowserNeural(text, {
      voice,
      lang,
      model: DEFAULT_BROWSER_NEURAL_MODEL,
      signal,
      priority: slot === 'prefetch' ? 'prefetch' : 'active',
    }).then(cacheBlobUrl)
    : fetch('/api/tts/speak', {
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
        pair: effectivePair?.id || undefined,
      }),
      signal,
    }).then(async (res) => {
      if (!res.ok) {
        if (isStale()) throw createAbortError();
        let detail = `HTTP ${res.status}`;
        try {
          const data = await res.json();
          if (data?.detail) detail = data.detail;
        } catch (err) {
          logWarn('speech', 'Failed to parse TTS error response', err, { status: res.status });
        }
        if (isStale()) throw createAbortError();
        throw new Error(detail);
      }
      const blob = await res.blob();
      return cacheBlobUrl(blob);
    })
  ).finally(() => {
    if (prefetchInflight.get(key) === entry) {
      prefetchInflight.delete(key);
    }
    clearTtsControllerIfCurrent(entry.slot, controller);
  });

  entry.promise = req;
  prefetchInflight.set(key, entry);
  return req;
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
          const isAutoplayBlock = err?.name === 'NotAllowedError'
            || /notallowederror|not allowed|user gesture|autoplay/i.test(String(err?.message || ''));
          if (isAutoplayBlock) {
            finish({ status: 'autoplay-blocked', error: err?.name || 'NotAllowedError' });
            return;
          }
          finish({ status: 'error', error: err?.message || 'audio-play-rejected' });
        });
      }
    } catch (err) {
      const isAutoplayBlock = err?.name === 'NotAllowedError'
        || /notallowederror|not allowed|user gesture|autoplay/i.test(String(err?.message || ''));
      if (isAutoplayBlock) {
        finish({ status: 'autoplay-blocked', error: err?.name || 'NotAllowedError' });
      } else {
        finish({ status: 'error', error: err?.message || 'audio-play-threw' });
      }
    }
  });
}

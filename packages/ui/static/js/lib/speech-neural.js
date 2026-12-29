/**
 * Neural / remote / in-browser ONNX TTS provider policy and compatibility
 * facade: owns provider config, role support checks, cross-subsystem
 * cancellation, and wires speech-audio-player.js with speech-prefetch.js.
 */

import { isBrowserNeuralSupported } from './browser-neural-tts.js';
import {
  DEFAULT_BROWSER_NEURAL_MODEL,
  KOKORO_BROWSER_VOICES,
  isKokoroLangSupported,
  isRemoteKokoroLangSupported,
} from './kokoro-catalog.js';
import {
  baseCode,
  getLanguagePair,
  getVoiceOverrides,
  normalizeLangCode,
  setActiveVoiceProvider,
  setVoiceOverrides,
  targetCode,
} from './language.js';
import {
  cancelActiveAudio,
  getActiveAudioUrl,
  hasActiveAudio,
  hasSuspendedAudio,
  playAudioUrl,
  registerAudioPlayerCacheCheck,
  registerAudioPlayerPairGetter,
  resumeActiveAudio,
  setActiveAudioRate,
  stopActiveAudio,
  suspendActiveAudio,
} from './speech-audio-player.js';
import {
  abortAllTtsControllers,
  abortTtsController,
  clearPrefetchCache,
  fetchTtsAudioUrl,
  hasCachedTtsAudio,
  isAbortError,
  isPrefetchUrlCached,
  prefetchKey,
  registerPrefetchActiveUrlGetter,
  registerPrefetchPairGetter,
  registerPrefetchProviderHooks,
} from './speech-prefetch.js';

let speechPairGetter = () => getLanguagePair();
let voiceRefreshHook = () => {};
let fallbackWarned = false;

let ttsConfig = {
  provider: 'browser',
  ready: true,
  model: '',
  base_url: '',
  remoteVoices: [],
};

export function registerNeuralSpeechPairGetter(fn) {
  speechPairGetter = typeof fn === 'function' ? fn : () => getLanguagePair();
  registerAudioPlayerPairGetter(speechPairGetter);
  registerPrefetchPairGetter(speechPairGetter);
}

export function registerNeuralVoiceRefreshHook(fn) {
  voiceRefreshHook = typeof fn === 'function' ? fn : () => {};
}

function currentPair(pair = null) {
  return pair || speechPairGetter();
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

function normalizeProviderName(rawProvider) {
  return String(rawProvider || 'browser').trim().toLowerCase() || 'browser';
}

function normalizeTtsConfig(config, prev) {
  const provider = normalizeProviderName(config.provider);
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

function resolveExplicitProvider(providerOrConfig) {
  const isObj = typeof providerOrConfig === 'object';
  const provider = normalizeProviderName(isObj ? providerOrConfig.provider : providerOrConfig);
  if (isObj && providerOrConfig.ready === false) return 'browser';
  return provider;
}

function resolveRemoteKokoroVoices(providerOrConfig) {
  if (providerOrConfig && typeof providerOrConfig === 'object') {
    if (Array.isArray(providerOrConfig.remoteVoices)) return providerOrConfig.remoteVoices;
    if (Array.isArray(providerOrConfig.voices)) return providerOrConfig.voices;
  }
  return ttsConfig.provider === 'kokoro' ? ttsConfig.remoteVoices : [];
}

function isExplicitProviderSupported(provider, lang, providerOrConfig) {
  if (provider === 'browser_neural') return isKokoroLangSupported(lang);
  if (provider === 'kokoro') {
    return isRemoteKokoroLangSupported(lang, resolveRemoteKokoroVoices(providerOrConfig));
  }
  return true;
}

export function effectiveProviderForRole(role = 'target', pair = null, providerOrConfig = null) {
  if (providerOrConfig == null) {
    return (useNeuralTts() && isNeuralRoleSupported(role, pair)) ? ttsConfig.provider : 'browser';
  }
  const provider = resolveExplicitProvider(providerOrConfig);
  if (provider === 'browser') return 'browser';
  const lang = resolveRoleLang(role, currentPair(pair));
  return isExplicitProviderSupported(provider, lang, providerOrConfig) ? provider : 'browser';
}

export function cancelNeuralSpeech({ audio = true } = {}) {
  abortAllTtsControllers();
  cancelActiveAudio({ audio });
}

registerAudioPlayerCacheCheck(isPrefetchUrlCached);
registerPrefetchActiveUrlGetter(getActiveAudioUrl);
registerPrefetchProviderHooks({
  getConfig: () => ttsConfig,
  getEffectiveProvider: effectiveProviderForRole,
});

export {
  abortAllTtsControllers,
  abortTtsController,
  clearPrefetchCache,
  fetchTtsAudioUrl,
  hasActiveAudio,
  hasCachedTtsAudio,
  hasSuspendedAudio,
  isAbortError,
  playAudioUrl,
  prefetchKey,
  resumeActiveAudio,
  setActiveAudioRate,
  stopActiveAudio,
  suspendActiveAudio,
};

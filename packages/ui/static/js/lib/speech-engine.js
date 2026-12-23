/**
 * Speech transport engine: Web Speech synthesis workarounds, voice selection,
 * and pluggable neural TTS request/cache/playback management.
 */

import { toast } from './dom.js';
import { logWarn } from './diag.js';
import {
  DEFAULT_BROWSER_NEURAL_MODEL,
  KOKORO_BROWSER_VOICES,
  isBrowserNeuralSupported,
  synthesizeBrowserNeural,
} from './browser-neural-tts.js';
import {
  baseCode,
  baseName,
  getLanguagePair,
  getVoiceOverride,
  getVoiceOverrides,
  isNonSpacedRole,
  isWordSpaced,
  listVoicesFor,
  pickVoiceFor,
  selectionTarget,
  setVoiceOverrides,
  targetCode,
  targetName,
  ttsLangFor,
  ttsRateFor,
} from './language.js';

export const RATE_STEPS = [0.6, 0.75, 0.9, 1.0, 1.2, 1.5];

const CANCELED_ERRORS = new Set(['interrupted', 'canceled', 'cancelled']);
const NO_FALLBACK_ERRORS = new Set(['not-allowed', 'audio-busy', 'audio-hardware']);
const VOICE_LOAD_TIMEOUT_MS = 1200;
const VOICE_POLL_INTERVAL_MS = 120;
const POST_CANCEL_DELAY_MS = 40;
export const LOCAL_STARTUP_TIMEOUT_MS = 4500;
export const ONLINE_STARTUP_TIMEOUT_MS = 8000;
const STARTUP_TIMEOUT_MS = LOCAL_STARTUP_TIMEOUT_MS;
const MAX_PREFETCH_ENTRIES = 6;

export function startupTimeoutForVoice(voice, explicitTimeoutMs) {
  if (Number.isFinite(explicitTimeoutMs) && explicitTimeoutMs > 0) {
    return explicitTimeoutMs;
  }
  return voice && voice.localService === false
    ? ONLINE_STARTUP_TIMEOUT_MS
    : STARTUP_TIMEOUT_MS;
}

let targetVoice = null;
let baseVoice = null;
let speechPair = null;
let missingVoiceWarned = false;
let fallbackWarned = false;
let onVoicesSynced = null;
const voicesSyncedListeners = new Set();

export function getSpeechPair() {
  return speechPair || getLanguagePair();
}

export function setSpeechPair(pair) {
  const next = (pair && typeof pair === 'object' && pair.base && pair.target) ? pair : null;
  const prevId = getSpeechPair()?.id || '';
  speechPair = next;
  const nextId = getSpeechPair()?.id || '';
  if (prevId !== nextId) {
    missingVoiceWarned = false;
    clearPrefetchCache();
  }
  pickVoice();
  notifyVoicesSynced();
  return getSpeechPair();
}

// Retained references to prevent GC from dropping onend/onerror callbacks.
let activeUtterance = null;
let activeAudio = null;
let activeAudioUrl = null;
let activeAudioRole = 'target';
let activeAudioPair = null;
let activeAudioSuspended = false;
let activeFinish = null;
let activeSpeakTimer = null;
let activeStartupTimer = null;
let activeWatchdogTimer = null;
let speakSeq = 0;

// Pluggable TTS backend state synced from /api/status and /api/settings.
let ttsConfig = {
  provider: 'browser',
  ready: true,
  model: '',
  base_url: '',
  remoteVoices: [],
};

// In-memory audio blob URL prefetch cache keyed by `${provider}|${role}|${voice}|${speed}|${text}`.
const prefetchCache = new Map();
const prefetchInflight = new Map();
let cacheGeneration = 0;

// Per-slot AbortControllers for neural TTS requests.
let activeTtsController = null;
let prefetchTtsController = null;
let snippetTtsController = null;

export function registerVoicesSyncedHook(fn) {
  onVoicesSynced = typeof fn === 'function' ? fn : null;
}

export function subscribeVoicesChanged(fn) {
  if (typeof fn !== 'function') return () => {};
  voicesSyncedListeners.add(fn);
  return () => {
    voicesSyncedListeners.delete(fn);
  };
}

export function notifyVoicesSynced(voices = null) {
  onVoicesSynced?.(voices);
  for (const fn of Array.from(voicesSyncedListeners)) {
    try { fn(voices); } catch (err) {
      logWarn('speech', 'Voice sync listener failed', err);
    }
  }
}

export function formatSpeechErrorMessage(errorCode) {
  const code = String(errorCode || '').trim().toLowerCase();
  if (code === 'not-allowed') {
    return 'Browser blocked speech playback (not-allowed). Click Play again or check browser audio permissions.';
  }
  if (code === 'audio-busy' || code === 'audio-hardware') {
    return `Audio output is unavailable (${code}). Check your system audio device and try again.`;
  }
  if (code === 'voice-unavailable' || code === 'language-unavailable') {
    return `Selected browser voice is unavailable (${code}). Choose another voice in Settings.`;
  }
  if (code === 'network') {
    return 'Network voice failed (network). Try a local browser voice in Settings.';
  }
  if (code === 'synthesis-unavailable' || code === 'synthesis-failed') {
    return `Browser speech synthesis failed (${code}). Check OS TTS voices or configure a TTS server in Settings.`;
  }
  if (code === 'startup-timeout' || code === 'timed out') {
    return 'Browser speech did not start (startup-timeout). Check OS TTS voices or choose another voice in Settings.';
  }
  if (code === 'playback-timeout') {
    return 'Browser speech stalled before finishing (playback-timeout). Try another voice in Settings.';
  }
  if (code) {
    return `Speech synthesis error (${code}).`;
  }
  return 'Speech synthesis error.';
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

export function closestRateStep(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return 1.0;
  if (RATE_STEPS.includes(num)) return num;
  let best = 1.0;
  let bestDiff = Infinity;
  for (const step of RATE_STEPS) {
    const diff = Math.abs(step - num);
    if (diff < bestDiff) {
      bestDiff = diff;
      best = step;
    }
  }
  return best;
}

export function formatRateLabel(rate) {
  const num = Number(rate) || 1.0;
  const fixed = Math.abs(num * 10 - Math.round(num * 10)) < 1e-6
    ? num.toFixed(1)
    : num.toFixed(2);
  return `${fixed}×`;
}

export function getActiveUtterance() {
  return activeUtterance;
}

export function getTargetVoice() {
  return targetVoice;
}

export function getBaseVoice() {
  return baseVoice;
}

export function getMissingVoiceWarned() {
  return missingVoiceWarned;
}

export function markMissingVoiceWarned() {
  missingVoiceWarned = true;
}

export function resetMissingVoiceWarned() {
  missingVoiceWarned = false;
}

export function getFallbackWarned() {
  return fallbackWarned;
}

export function markFallbackWarned() {
  fallbackWarned = true;
}

export function bumpSpeakSeq() {
  speakSeq += 1;
  return speakSeq;
}

export function getSpeakSeq() {
  return speakSeq;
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

function clearStartupTimer() {
  if (activeStartupTimer !== null) {
    clearTimeout(activeStartupTimer);
    activeStartupTimer = null;
  }
}

function clearActiveTimers() {
  if (activeSpeakTimer !== null) {
    clearTimeout(activeSpeakTimer);
    activeSpeakTimer = null;
  }
  clearStartupTimer();
  if (activeWatchdogTimer !== null) {
    clearTimeout(activeWatchdogTimer);
    activeWatchdogTimer = null;
  }
}

function applyAudioPlaybackRate(audio, role, rateMultiplier, pair) {
  if (!audio) return;
  const effectivePair = pair || getSpeechPair();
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

function stopActiveAudio() {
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

export function cancelActiveSpeech({ synth = true, audio = true } = {}) {
  clearActiveTimers();
  abortAllTtsControllers();
  const settle = activeFinish;
  activeFinish = null;
  activeUtterance = null;
  if (audio) stopActiveAudio();
  if (synth && typeof window !== 'undefined' && window.speechSynthesis) {
    try { window.speechSynthesis.cancel(); } catch (err) {
      logWarn('speech', 'Failed to cancel browser speech synthesis', err);
    }
  }
  if (typeof settle === 'function') {
    try { settle({ status: 'canceled' }); } catch (err) {
      logWarn('speech', 'Failed to settle canceled speech promise', err);
    }
  }
}

export function pickVoice(pair = null) {
  const effectivePair = pair || getSpeechPair();
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  const voices = synth && typeof synth.getVoices === 'function' ? synth.getVoices() : [];
  targetVoice = pickVoiceFor(voices, 'target', '', effectivePair);
  baseVoice = pickVoiceFor(voices, 'base', '', effectivePair);
  return { targetVoice, baseVoice };
}

export function ensureVoicesLoaded(
  timeoutMs = VOICE_LOAD_TIMEOUT_MS,
  { pollIntervalMs = VOICE_POLL_INTERVAL_MS } = {},
) {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  if (!synth || typeof synth.getVoices !== 'function') {
    return Promise.resolve([]);
  }
  const readVoices = () => {
    try {
      const list = synth.getVoices();
      return Array.isArray(list) ? list : [];
    } catch {
      return [];
    }
  };
  const immediate = readVoices();
  if (immediate.length > 0) {
    pickVoice();
    return Promise.resolve(immediate);
  }
  const maxWait = Number.isFinite(Number(timeoutMs)) && Number(timeoutMs) >= 0
    ? Number(timeoutMs)
    : VOICE_LOAD_TIMEOUT_MS;
  const pollMs = Number.isFinite(Number(pollIntervalMs)) && Number(pollIntervalMs) > 0
    ? Math.min(Number(pollIntervalMs), Math.max(20, maxWait || 20))
    : VOICE_POLL_INTERVAL_MS;

  return new Promise((resolve) => {
    let settled = false;
    let timer = null;
    let pollTimer = null;
    const finish = () => {
      if (settled) return;
      settled = true;
      if (timer !== null) clearTimeout(timer);
      if (pollTimer !== null) clearInterval(pollTimer);
      if (typeof synth.removeEventListener === 'function') {
        try { synth.removeEventListener('voiceschanged', onChanged); } catch (err) {
          logWarn('speech', 'Failed to remove voiceschanged listener', err);
        }
      }
      const loaded = readVoices();
      pickVoice();
      notifyVoicesSynced(loaded);
      resolve(loaded);
    };
    const onChanged = () => {
      if (readVoices().length > 0) finish();
    };
    if (typeof synth.addEventListener === 'function') {
      try { synth.addEventListener('voiceschanged', onChanged); } catch (err) {
        logWarn('speech', 'Failed to bind voiceschanged listener', err);
      }
    }
    if (maxWait > 0) {
      pollTimer = setInterval(() => {
        if (readVoices().length > 0) finish();
      }, pollMs);
    }
    timer = setTimeout(finish, maxWait);
  });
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

export function resolveSpeakRole(text, role = 'target', pair = null) {
  if (role === 'base' || role === 'target') return role;
  if (role === 'es') return 'target';
  if (role === 'auto') {
    const effectivePair = pair || getSpeechPair();
    const translateInto = selectionTarget(text, effectivePair);
    const bName = baseName(effectivePair).toLowerCase();
    return String(translateInto || '').toLowerCase() === bName ? 'target' : 'base';
  }
  return 'target';
}

export function utteranceFor(text, role, rateMultiplier = 1.0, { voiceOverride, pair } = {}) {
  const Utterance = typeof SpeechSynthesisUtterance !== 'undefined'
    ? SpeechSynthesisUtterance
    : window.SpeechSynthesisUtterance;
  const utterance = new Utterance(text);
  const effectivePair = pair || getSpeechPair();
  const roleKey = resolveSpeakRole(text, role, effectivePair);
  let voice;
  if (voiceOverride !== undefined) {
    voice = voiceOverride;
  } else if (pair && pair.id && pair.id !== getSpeechPair()?.id) {
    const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
    const voices = synth && typeof synth.getVoices === 'function' ? synth.getVoices() : [];
    voice = pickVoiceFor(voices, roleKey, '', effectivePair);
  } else {
    if ((!targetVoice && roleKey === 'target') || (!baseVoice && roleKey === 'base')) {
      pickVoice(effectivePair);
    }
    voice = roleKey === 'target' ? targetVoice : baseVoice;
  }
  utterance.lang = ttsLangFor(roleKey, voice, effectivePair);
  if (voice) {
    try { utterance.voice = voice; } catch (err) {
      logWarn('speech', 'Failed to assign speech synthesis voice', err);
    }
  }
  utterance.rate = Math.min(Math.max(ttsRateFor(roleKey, effectivePair) * rateMultiplier, 0.5), 2.0);
  return utterance;
}

/**
 * Split long runs into clause-bounded chunks to avoid Chromium's ~15-second
 * silent synthesis cutoff.
 */
export function chunkTextForSpeech(text, { role = 'target', maxChars, pair } = {}) {
  const raw = String(text ?? '').trim();
  if (!raw) return [];
  const effectivePair = pair || getSpeechPair();
  const nonSpaced = !isWordSpaced(role, effectivePair) || isNonSpacedRole(role, raw, effectivePair);
  const limit = Number.isFinite(maxChars) && maxChars > 20
    ? Math.floor(maxChars)
    : (nonSpaced ? 90 : 140);
  if (raw.length <= limit) return [{ text: raw, offset: 0 }];

  const chunks = [];
  let cursor = 0;

  while (cursor < raw.length) {
    while (cursor < raw.length && /\s/.test(raw[cursor])) cursor += 1;
    if (cursor >= raw.length) break;
    const remaining = raw.length - cursor;
    if (remaining <= limit) {
      const piece = raw.slice(cursor).trim();
      if (piece) chunks.push({ text: piece, offset: cursor });
      break;
    }

    const slice = raw.slice(cursor, cursor + limit);
    let cut = -1;

    // 1. Prefer sentence-ending punctuation
    for (let i = slice.length - 1; i >= Math.floor(limit * 0.35); i -= 1) {
      if (/[.!?。！？]/.test(slice[i])) {
        cut = i + 1;
        break;
      }
    }
    // 2. Fall back to clause punctuation
    if (cut < 0) {
      for (let i = slice.length - 1; i >= Math.floor(limit * 0.35); i -= 1) {
        if (/[,;:，；：、—–]/.test(slice[i])) {
          cut = i + 1;
          break;
        }
      }
    }
    // 3. Fall back to whitespace for spaced scripts
    if (cut < 0 && !nonSpaced) {
      const ws = slice.lastIndexOf(' ');
      if (ws >= Math.floor(limit * 0.3)) cut = ws;
    }
    // 4. Hard boundary fallback
    if (cut <= 0) cut = limit;

    const piece = raw.slice(cursor, cursor + cut).trim();
    if (piece) chunks.push({ text: piece, offset: cursor });
    cursor += cut;
  }

  return chunks;
}

function isSameVoice(a, b) {
  if (!a || !b) return false;
  if (a === b) return true;
  if (a.voiceURI && b.voiceURI && a.voiceURI === b.voiceURI) return true;
  return Boolean(a.name && b.name && a.name === b.name && a.lang === b.lang);
}

function pickFallbackVoice(role, failedVoice, pair = null) {
  if (!failedVoice) return { canFallback: false, voice: null };
  const effectivePair = pair || getSpeechPair();
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  const voices = synth && typeof synth.getVoices === 'function' ? synth.getVoices() : [];
  const ranked = listVoicesFor(voices, role, { pair: effectivePair });
  const localAlt = ranked.find((v) => v && v.localService === true && !isSameVoice(v, failedVoice));
  if (localAlt) return { canFallback: true, voice: localAlt };
  return { canFallback: true, voice: null };
}

function ensureSynthResumed(synth) {
  if (synth && synth.paused && typeof synth.resume === 'function') {
    try { synth.resume(); } catch (err) {
      logWarn('speech', 'Failed to resume paused speech synthesis', err);
    }
  }
}

function detachUtteranceHandlers(utterance) {
  if (!utterance) return;
  utterance.onstart = null;
  utterance.onend = null;
  utterance.onerror = null;
  utterance.onboundary = null;
  utterance.onmark = null;
  utterance.onresume = null;
}

function scheduleSpeakWithCancelGuard(synth, isValid, onSpeak) {
  const hasActive = Boolean(synth.speaking || synth.pending);
  if (!hasActive) {
    ensureSynthResumed(synth);
    if (isValid()) onSpeak();
    return;
  }
  try { synth.cancel(); } catch (err) {
    logWarn('speech', 'Failed to cancel pending speech before speaking', err);
  }
  activeSpeakTimer = setTimeout(() => {
    activeSpeakTimer = null;
    if (!isValid()) return;
    ensureSynthResumed(synth);
    onSpeak();
  }, POST_CANCEL_DELAY_MS);
}

export function speakChunkWebSpeech(
  chunkText,
  role,
  rateMultiplier,
  isTokenValid,
  { onBoundary, needsCancel = false, startupTimeoutMs, pair } = {},
) {
  return new Promise((resolve) => {
    const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
    if (!synth || !isTokenValid() || !chunkText.trim()) {
      resolve({ status: 'canceled' });
      return;
    }

    const effectivePair = pair || getSpeechPair();
    const roleKey = resolveSpeakRole(chunkText, role, effectivePair);

    let settled = false;
    let currentUtterance = null;
    const finish = (result) => {
      if (settled) return;
      settled = true;
      clearActiveTimers();
      if (activeFinish === finish) activeFinish = null;
      if (activeUtterance === currentUtterance) activeUtterance = null;
      detachUtteranceHandlers(currentUtterance);
      resolve(result);
    };

    activeFinish = finish;

    const attemptSpeak = (voiceOverride, allowFallback, shouldCancel) => {
      if (settled || !isTokenValid()) {
        finish({ status: 'canceled' });
        return;
      }

      const utterance = utteranceFor(chunkText, roleKey, rateMultiplier, { voiceOverride, pair: effectivePair });
      currentUtterance = utterance;
      activeUtterance = utterance;

      let started = false;
      const effectiveRate = Math.max(0.5, utterance.rate || 1.0);
      const attemptStartupMs = startupTimeoutForVoice(utterance.voice, startupTimeoutMs);
      const watchdogMs = Math.max(
        attemptStartupMs + 4500,
        Math.min(35000, Math.round((chunkText.length * 170) / effectiveRate) + attemptStartupMs),
      );

      const tryFallback = (reasonError) => {
        if (!allowFallback || settled || !isTokenValid()) return false;
        const fb = pickFallbackVoice(roleKey, utterance.voice, effectivePair);
        if (!fb.canFallback) return false;
        logWarn('speech', 'Web Speech utterance failed; retrying with local/default voice', null, {
          role: roleKey,
          error: reasonError,
          fromVoice: utterance.voice?.name || '',
          toVoice: fb.voice?.name || 'default',
        });
        detachUtteranceHandlers(utterance);
        clearActiveTimers();
        attemptSpeak(fb.voice, false, true);
        return true;
      };

      const markStarted = () => {
        if (utterance !== currentUtterance || settled) return;
        started = true;
        clearStartupTimer();
      };
      utterance.onstart = markStarted;
      utterance.onmark = markStarted;
      utterance.onresume = markStarted;
      utterance.onend = () => {
        if (utterance !== currentUtterance) return;
        finish({ status: 'ok' });
      };
      utterance.onerror = (event) => {
        if (utterance !== currentUtterance || settled) return;
        const errCode = String(event?.error || '').toLowerCase();
        if (!isTokenValid() || CANCELED_ERRORS.has(errCode)) {
          finish({ status: 'canceled', error: errCode });
          return;
        }
        if (!NO_FALLBACK_ERRORS.has(errCode) && tryFallback(errCode || 'synthesis-failed')) return;
        finish({ status: 'error', error: errCode || 'synthesis-failed' });
      };
      utterance.onboundary = (event) => {
        if (utterance !== currentUtterance || !isTokenValid()) return;
        if (!started) markStarted();
        if (typeof onBoundary !== 'function') return;
        if (!event || (event.name && event.name !== 'word')) return;
        if (typeof event.charIndex === 'number') onBoundary(event.charIndex);
      };

      const startChunk = () => {
        if (utterance !== currentUtterance || settled || !isTokenValid()) {
          if (!settled) finish({ status: 'canceled' });
          return;
        }
        ensureSynthResumed(synth);

        activeStartupTimer = setTimeout(() => {
          activeStartupTimer = null;
          if (utterance !== currentUtterance || settled || started) return;
          if (!isTokenValid()) {
            finish({ status: 'canceled' });
            return;
          }
          if (tryFallback('startup-timeout')) return;
          if (synth.speaking || synth.pending) {
            try { synth.cancel(); } catch (err) {
              logWarn('speech', 'Speech startup-timeout cancel failed', err);
            }
          }
          finish({ status: 'timeout', error: 'startup-timeout' });
        }, attemptStartupMs);

        activeWatchdogTimer = setTimeout(() => {
          activeWatchdogTimer = null;
          if (utterance !== currentUtterance || settled) return;
          if (synth.speaking || synth.pending) {
            try { synth.cancel(); } catch (err) {
              logWarn('speech', 'Speech watchdog cancel failed', err);
            }
          }
          finish({ status: 'timeout', error: 'playback-timeout' });
        }, watchdogMs);

        try {
          synth.speak(utterance);
        } catch (err) {
          const msg = err?.message || 'speak-threw';
          if (tryFallback(msg)) return;
          finish({ status: 'error', error: msg });
        }
      };

      if (shouldCancel) {
        scheduleSpeakWithCancelGuard(synth, () => utterance === currentUtterance && !settled && isTokenValid(), startChunk);
      } else {
        startChunk();
      }
    };

    attemptSpeak(undefined, true, needsCancel);
  });
}

export function prefetchKey(text, role, _rateMultiplier = 1.0, pair = null) {
  const effectivePair = pair || getSpeechPair();
  const roleKey = resolveSpeakRole(text, role, effectivePair);
  const voice = getVoiceOverride(roleKey, effectivePair.id);
  return `${ttsConfig.provider}|${ttsConfig.base_url || ''}|${ttsConfig.model || ''}|${effectivePair.id || ''}|${roleKey}|${voice}|1.00|${text}`;
}

export async function fetchTtsAudioUrl(text, role, rateMultiplier = 1.0, { slot = 'active', pair } = {}) {
  const effectivePair = pair || getSpeechPair();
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
    const prevFinish = activeFinish;
    activeFinish = null;
    stopActiveAudio();
    if (typeof prevFinish === 'function') {
      try { prevFinish({ status: 'canceled' }); } catch (err) {
        logWarn('speech', 'Failed to settle previous audio playback', err);
      }
    }
    const effectivePair = pair || getSpeechPair();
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
      if (activeFinish === finish) activeFinish = null;
      if (activeAudio === audio) {
        audio.onended = null;
        audio.onerror = null;
        audio.ontimeupdate = null;
        activeAudio = null;
        activeAudioSuspended = false;
      }
      resolve(result);
    };
    activeFinish = finish;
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

export function scheduleMissingVoiceWarning(pair = null, synth = null) {
  const effectivePair = pair || getSpeechPair();
  const activeSynth = synth || (typeof window !== 'undefined' ? window.speechSynthesis : null);
  const immediateVoices = activeSynth && typeof activeSynth.getVoices === 'function'
    ? activeSynth.getVoices()
    : [];
  pickVoice(effectivePair);

  const maybeWarn = (voices) => {
    if (!Array.isArray(voices) || voices.length === 0) return;
    if (getSpeechPair()?.id && effectivePair?.id && getSpeechPair().id !== effectivePair.id) return;
    const matched = pickVoiceFor(voices, 'target', '', effectivePair);
    if (!matched && !missingVoiceWarned) {
      missingVoiceWarned = true;
      toast(`No ${targetName(effectivePair)} voice is installed. Using the default.`);
    }
  };

  if (Array.isArray(immediateVoices) && immediateVoices.length > 0) {
    maybeWarn(immediateVoices);
    return;
  }
  ensureVoicesLoaded()
    .then((loaded) => maybeWarn(loaded))
    .catch(() => {});
}

export function speakViaWebSpeech(
  cleaned,
  role,
  rate,
  isValid,
  {
    startupTimeoutMs,
    voiceOverride,
    pair,
    onStart = null,
    onEnd = null,
    onError = null,
    silentOnAutoplayBlock = false,
  } = {},
) {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  if (!synth) {
    const msg = 'This browser has no speech synthesis';
    toast(msg, 'err');
    onError?.('unsupported', msg);
    return;
  }

  const effectivePair = pair || getSpeechPair();
  const roleKey = resolveSpeakRole(cleaned, role, effectivePair);

  const attemptSpeak = (overrideVoice, allowFallback) => {
    if (!isValid()) return;
    const utterance = utteranceFor(cleaned, roleKey, rate, { voiceOverride: overrideVoice, pair: effectivePair });
    const attemptStartupMs = startupTimeoutForVoice(utterance.voice, startupTimeoutMs);
    activeUtterance = utterance;
    let started = false;

    const tryFallback = (reasonError) => {
      if (!allowFallback || !isValid()) return false;
      const fb = pickFallbackVoice(roleKey, utterance.voice, effectivePair);
      if (!fb.canFallback) return false;
      logWarn('speech', 'Web Speech snippet failed; retrying with local/default voice', null, {
        role: roleKey,
        error: reasonError,
        fromVoice: utterance.voice?.name || '',
        toVoice: fb.voice?.name || 'default',
      });
      detachUtteranceHandlers(utterance);
      clearActiveTimers();
      attemptSpeak(fb.voice, false);
      return true;
    };

    const markStarted = () => {
      if (activeUtterance !== utterance) return;
      if (!started) {
        started = true;
        clearStartupTimer();
        onStart?.(utterance);
      }
    };
    utterance.onstart = markStarted;
    utterance.onboundary = markStarted;
    utterance.onmark = markStarted;
    utterance.onresume = markStarted;
    utterance.onend = () => {
      if (activeUtterance === utterance) {
        clearStartupTimer();
        activeUtterance = null;
        onEnd?.(utterance);
      }
    };
    utterance.onerror = (event) => {
      if (activeUtterance !== utterance) return;
      clearStartupTimer();
      activeUtterance = null;
      const errCode = String(event?.error || '').toLowerCase();
      if (!isValid() || CANCELED_ERRORS.has(errCode)) return;
      if (silentOnAutoplayBlock && errCode === 'not-allowed') {
        onError?.(errCode, formatSpeechErrorMessage(errCode));
        return;
      }
      if (!NO_FALLBACK_ERRORS.has(errCode) && tryFallback(errCode || 'synthesis-failed')) return;
      const detail = errCode || 'synthesis-failed';
      const msg = formatSpeechErrorMessage(detail);
      toast(msg, 'err');
      onError?.(detail, msg);
    };

    scheduleSpeakWithCancelGuard(synth, () => isValid() && activeUtterance === utterance, () => {
      clearStartupTimer();
      activeStartupTimer = setTimeout(() => {
        activeStartupTimer = null;
        if (activeUtterance !== utterance || started || !isValid()) return;
        if (tryFallback('startup-timeout')) return;
        if (synth.speaking || synth.pending) {
          try { synth.cancel(); } catch (err) {
            logWarn('speech', 'Speech snippet startup-timeout cancel failed', err);
          }
        }
        activeUtterance = null;
        const msg = formatSpeechErrorMessage('startup-timeout');
        toast(msg, 'err');
        onError?.('startup-timeout', msg);
      }, attemptStartupMs);
      if (typeof activeStartupTimer?.unref === 'function') {
        activeStartupTimer.unref();
      }
      try {
        synth.speak(utterance);
      } catch (err) {
        clearStartupTimer();
        activeUtterance = null;
        const detail = err?.message || 'speak-threw';
        if (tryFallback(detail)) return;
        const msg = formatSpeechErrorMessage(detail);
        toast(msg, 'err');
        onError?.(detail, msg);
      }
    });
  };

  // Pick voices synchronously and speak immediately within the user gesture
  // call stack (never defer behind ensureVoicesLoaded, which breaks Chromium/
  // Safari user activation). If getVoices() is empty, defer missing-voice
  // warnings until ensureVoicesLoaded() resolves.
  pickVoice(effectivePair);
  if (!isValid()) return;
  attemptSpeak(voiceOverride, true);
  if (voiceOverride === undefined && roleKey === 'target') {
    scheduleMissingVoiceWarning(effectivePair, synth);
  }
}

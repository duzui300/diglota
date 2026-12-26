/**
 * Web Speech synthesis transport: voice loading, clause chunking, utterance
 * construction, and a unified retry/fallback/watchdog runner.
 */

import { toast } from './toast.js';
import { logWarn } from './diag.js';
import {
  baseName,
  getLanguagePair,
  isNonSpacedRole,
  isWordSpaced,
  listVoicesFor,
  pickVoiceFor,
  selectionTarget,
  targetName,
  ttsLangFor,
  ttsRateFor,
} from './language.js';

const CANCELED_ERRORS = new Set(['interrupted', 'canceled', 'cancelled']);
const NO_FALLBACK_ERRORS = new Set(['not-allowed', 'audio-busy', 'audio-hardware']);
const VOICE_LOAD_TIMEOUT_MS = 1200;
const VOICE_POLL_INTERVAL_MS = 120;
const POST_CANCEL_DELAY_MS = 40;
export const LOCAL_STARTUP_TIMEOUT_MS = 4500;
export const ONLINE_STARTUP_TIMEOUT_MS = 8000;
const STARTUP_TIMEOUT_MS = LOCAL_STARTUP_TIMEOUT_MS;

let targetVoice = null;
let baseVoice = null;
let missingVoiceWarned = false;
let onVoicesSynced = null;
const voicesSyncedListeners = new Set();
let speechPairGetter = () => getLanguagePair();

// Retained references to prevent GC from dropping onend/onerror callbacks.
let activeUtterance = null;
let activeWebFinish = null;
let activeSpeakTimer = null;
let activeStartupTimer = null;
let activeWatchdogTimer = null;

export function registerWebSpeechPairGetter(fn) {
  speechPairGetter = typeof fn === 'function' ? fn : () => getLanguagePair();
}

function currentPair(pair = null) {
  return pair || speechPairGetter();
}

export function startupTimeoutForVoice(voice, explicitTimeoutMs) {
  if (Number.isFinite(explicitTimeoutMs) && explicitTimeoutMs > 0) {
    return explicitTimeoutMs;
  }
  return voice && voice.localService === false
    ? ONLINE_STARTUP_TIMEOUT_MS
    : STARTUP_TIMEOUT_MS;
}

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

export function cancelWebSpeech({ synth = true } = {}) {
  clearActiveTimers();
  const settle = activeWebFinish;
  activeWebFinish = null;
  activeUtterance = null;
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
  const effectivePair = currentPair(pair);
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

export function resolveSpeakRole(text, role = 'target', pair = null) {
  if (role === 'base' || role === 'target') return role;
  if (role === 'es') return 'target';
  if (role === 'auto') {
    const effectivePair = currentPair(pair);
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
  const effectivePair = currentPair(pair);
  const roleKey = resolveSpeakRole(text, role, effectivePair);
  let voice;
  if (voiceOverride !== undefined) {
    voice = voiceOverride;
  } else if (pair && pair.id && pair.id !== currentPair()?.id) {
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
  const effectivePair = currentPair(pair);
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

    for (let i = slice.length - 1; i >= Math.floor(limit * 0.35); i -= 1) {
      if (/[.!?。！？]/.test(slice[i])) {
        cut = i + 1;
        break;
      }
    }
    if (cut < 0) {
      for (let i = slice.length - 1; i >= Math.floor(limit * 0.35); i -= 1) {
        if (/[,;:，；：、—–]/.test(slice[i])) {
          cut = i + 1;
          break;
        }
      }
    }
    if (cut < 0 && !nonSpaced) {
      const ws = slice.lastIndexOf(' ');
      if (ws >= Math.floor(limit * 0.3)) cut = ws;
    }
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
  const effectivePair = currentPair(pair);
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

export function scheduleMissingVoiceWarning(pair = null, synth = null) {
  const effectivePair = currentPair(pair);
  const activeSynth = synth || (typeof window !== 'undefined' ? window.speechSynthesis : null);
  const immediateVoices = activeSynth && typeof activeSynth.getVoices === 'function'
    ? activeSynth.getVoices()
    : [];
  pickVoice(effectivePair);

  const maybeWarn = (voices) => {
    if (!Array.isArray(voices) || voices.length === 0) return;
    if (currentPair()?.id && effectivePair?.id && currentPair().id !== effectivePair.id) return;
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
    .catch((err) => {
      logWarn('speech', 'Failed to load browser speech voices', err);
    });
}

/**
 * Unified Web Speech utterance runner with startup timeout, optional playback
 * watchdog, local/default voice fallback retry, and cancel-guard scheduling.
 */
function computeWatchdogMs(text, utteranceRate, attemptStartupMs) {
  const effectiveRate = Math.max(0.5, utteranceRate || 1.0);
  return Math.max(
    attemptStartupMs + 4500,
    Math.min(35000, Math.round((text.length * 170) / effectiveRate) + attemptStartupMs),
  );
}

function tryVoiceFallback({
  allowFallback,
  settled,
  isValid,
  roleKey,
  utterance,
  effectivePair,
  logContext,
  reasonError,
  retryWith,
}) {
  if (!allowFallback || settled() || !isValid()) return false;
  const fb = pickFallbackVoice(roleKey, utterance.voice, effectivePair);
  if (!fb.canFallback) return false;
  logWarn('speech', `${logContext} failed; retrying with local/default voice`, null, {
    role: roleKey,
    error: reasonError,
    fromVoice: utterance.voice?.name || '',
    toVoice: fb.voice?.name || 'default',
  });
  detachUtteranceHandlers(utterance);
  clearActiveTimers();
  retryWith(fb.voice);
  return true;
}

function attachUtteranceHandlers(utterance, ctx) {
  const {
    isCurrent,
    isValid,
    markStarted,
    onEnd,
    onBoundary,
    finish,
    failWith,
    silentOnAutoplayBlock,
    tryFallback,
  } = ctx;

  utterance.onstart = markStarted;
  utterance.onmark = markStarted;
  utterance.onresume = markStarted;
  utterance.onend = () => {
    if (!isCurrent()) return;
    onEnd?.(utterance);
    finish({ status: 'ok' });
  };
  utterance.onerror = (event) => {
    if (!isCurrent()) return;
    const errCode = String(event?.error || '').toLowerCase();
    if (!isValid() || CANCELED_ERRORS.has(errCode)) {
      finish({ status: 'canceled', error: errCode });
      return;
    }
    if (silentOnAutoplayBlock && errCode === 'not-allowed') {
      failWith('error', errCode, { suppressToast: true });
      return;
    }
    const detail = errCode || 'synthesis-failed';
    if (!NO_FALLBACK_ERRORS.has(errCode) && tryFallback(detail)) return;
    failWith('error', detail);
  };
  utterance.onboundary = (event) => {
    if (!isCurrent() || !isValid()) return;
    markStarted();
    if (typeof onBoundary !== 'function') return;
    if (!event || (event.name && event.name !== 'word')) return;
    if (typeof event.charIndex === 'number') onBoundary(event.charIndex);
  };
}

function scheduleAttemptTimers(synth, ctx) {
  const {
    isCurrent,
    isValid,
    hasStarted,
    attemptStartupMs,
    unrefStartupTimer,
    enableWatchdog,
    watchdogMs,
    logContext,
    tryFallback,
    finish,
    failWith,
  } = ctx;

  clearStartupTimer();
  activeStartupTimer = setTimeout(() => {
    activeStartupTimer = null;
    if (!isCurrent() || hasStarted()) return;
    if (!isValid()) {
      finish({ status: 'canceled' });
      return;
    }
    if (tryFallback('startup-timeout')) return;
    if (synth.speaking || synth.pending) {
      try { synth.cancel(); } catch (err) {
        logWarn('speech', `${logContext} startup-timeout cancel failed`, err);
      }
    }
    failWith('timeout', 'startup-timeout');
  }, attemptStartupMs);
  if (unrefStartupTimer && typeof activeStartupTimer?.unref === 'function') {
    activeStartupTimer.unref();
  }

  if (enableWatchdog) {
    activeWatchdogTimer = setTimeout(() => {
      activeWatchdogTimer = null;
      if (!isCurrent()) return;
      if (synth.speaking || synth.pending) {
        try { synth.cancel(); } catch (err) {
          logWarn('speech', 'Speech watchdog cancel failed', err);
        }
      }
      failWith('timeout', 'playback-timeout');
    }, watchdogMs);
  }
}

export function runWebSpeechUtterance({
  text,
  role = 'target',
  rate = 1.0,
  isValid = () => true,
  pair = null,
  voiceOverride,
  startupTimeoutMs,
  needsCancel = false,
  enableWatchdog = false,
  unrefStartupTimer = false,
  onBoundary = null,
  onStart = null,
  onEnd = null,
  onError = null,
  toastOnError = false,
  silentOnAutoplayBlock = false,
  logContext = 'Web Speech utterance',
} = {}) {
  return new Promise((resolve) => {
    const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
    if (!synth || !isValid() || !String(text || '').trim()) {
      resolve({ status: 'canceled' });
      return;
    }

    const effectivePair = currentPair(pair);
    const roleKey = resolveSpeakRole(text, role, effectivePair);

    let settled = false;
    let currentUtterance = null;
    const finish = (result) => {
      if (settled) return;
      settled = true;
      clearActiveTimers();
      if (activeWebFinish === finish) activeWebFinish = null;
      if (activeUtterance === currentUtterance) activeUtterance = null;
      detachUtteranceHandlers(currentUtterance);
      resolve(result);
    };
    activeWebFinish = finish;

    const failWith = (status, detail, { suppressToast = false } = {}) => {
      const msg = formatSpeechErrorMessage(detail);
      if (toastOnError && !suppressToast) toast(msg, 'err');
      onError?.(detail, msg);
      finish({ status, error: detail });
    };

    const attemptSpeak = (overrideVoice, allowFallback, shouldCancel) => {
      if (settled || !isValid()) {
        finish({ status: 'canceled' });
        return;
      }

      const utterance = utteranceFor(text, roleKey, rate, { voiceOverride: overrideVoice, pair: effectivePair });
      currentUtterance = utterance;
      activeUtterance = utterance;

      let started = false;
      const attemptStartupMs = startupTimeoutForVoice(utterance.voice, startupTimeoutMs);
      const watchdogMs = computeWatchdogMs(text, utterance.rate, attemptStartupMs);
      const isCurrent = () => utterance === currentUtterance && !settled;

      const tryFallback = (reasonError) => tryVoiceFallback({
        allowFallback,
        settled: () => settled,
        isValid,
        roleKey,
        utterance,
        effectivePair,
        logContext,
        reasonError,
        retryWith: (fallbackVoice) => attemptSpeak(fallbackVoice, false, true),
      });

      const markStarted = () => {
        if (!isCurrent() || started) return;
        started = true;
        clearStartupTimer();
        onStart?.(utterance);
      };

      attachUtteranceHandlers(utterance, {
        isCurrent,
        isValid,
        markStarted,
        onEnd,
        onBoundary,
        finish,
        failWith,
        silentOnAutoplayBlock,
        tryFallback,
      });

      const startChunk = () => {
        if (!isCurrent() || !isValid()) {
          if (!settled) finish({ status: 'canceled' });
          return;
        }
        ensureSynthResumed(synth);
        scheduleAttemptTimers(synth, {
          isCurrent,
          isValid,
          hasStarted: () => started,
          attemptStartupMs,
          unrefStartupTimer,
          enableWatchdog,
          watchdogMs,
          logContext,
          tryFallback,
          finish,
          failWith,
        });
        try {
          synth.speak(utterance);
        } catch (err) {
          const detail = err?.message || 'speak-threw';
          if (tryFallback(detail)) return;
          failWith('error', detail);
        }
      };

      if (shouldCancel) {
        scheduleSpeakWithCancelGuard(
          synth,
          () => isCurrent() && isValid(),
          startChunk,
        );
      } else {
        startChunk();
      }
    };

    attemptSpeak(voiceOverride, true, needsCancel);
  });
}

export function speakChunkWebSpeech(
  chunkText,
  role,
  rateMultiplier,
  isTokenValid,
  { onBoundary, needsCancel = false, startupTimeoutMs, pair } = {},
) {
  return runWebSpeechUtterance({
    text: chunkText,
    role,
    rate: rateMultiplier,
    isValid: isTokenValid,
    pair,
    startupTimeoutMs,
    needsCancel,
    enableWatchdog: true,
    onBoundary,
    toastOnError: false,
    logContext: 'Web Speech utterance',
  });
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

  const effectivePair = currentPair(pair);
  const roleKey = resolveSpeakRole(cleaned, role, effectivePair);

  // Pick voices synchronously and speak immediately within the user gesture
  // call stack (never defer behind ensureVoicesLoaded, which breaks Chromium/
  // Safari user activation). If getVoices() is empty, defer missing-voice
  // warnings until ensureVoicesLoaded() resolves.
  pickVoice(effectivePair);
  if (!isValid()) return;

  runWebSpeechUtterance({
    text: cleaned,
    role: roleKey,
    rate,
    isValid,
    pair: effectivePair,
    voiceOverride,
    startupTimeoutMs,
    needsCancel: true,
    enableWatchdog: false,
    unrefStartupTimer: true,
    onStart,
    onEnd,
    onError,
    toastOnError: true,
    silentOnAutoplayBlock,
    logContext: 'Web Speech snippet',
  });

  if (voiceOverride === undefined && roleKey === 'target') {
    scheduleMissingVoiceWarning(effectivePair, synth);
  }
}

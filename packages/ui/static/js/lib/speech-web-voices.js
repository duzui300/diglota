/**
 * Web Speech voice discovery, fallback selection, startup timeout calculation,
 * error formatting, and UI-free missing-voice warning scheduling.
 */

import { logWarn } from './diag.js';
import {
  getLanguagePair,
  listVoicesFor,
  pickVoiceFor,
  targetName,
  ttsLangFor,
  ttsRateFor,
} from './language.js';
import { resolveSpeakRole, sanitizeSpeechText } from './speech-text.js';

const VOICE_LOAD_TIMEOUT_MS = 1200;
const VOICE_POLL_INTERVAL_MS = 120;
export const LOCAL_STARTUP_TIMEOUT_MS = 4500;
export const ONLINE_STARTUP_TIMEOUT_MS = 8000;
const STARTUP_TIMEOUT_MS = LOCAL_STARTUP_TIMEOUT_MS;

let targetVoice = null;
let baseVoice = null;
let missingVoiceWarned = false;
let onVoicesSynced = null;
const voicesSyncedListeners = new Set();
let speechPairGetter = () => getLanguagePair();

export function registerWebSpeechPairGetter(fn) {
  speechPairGetter = typeof fn === 'function' ? fn : () => getLanguagePair();
}

export function currentPair(pair = null) {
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

const SPEECH_ERROR_MESSAGES = {
  'not-allowed': 'Browser blocked speech playback (not-allowed). Click Play again or check browser audio permissions.',
  'audio-busy': 'Audio output is unavailable (audio-busy). Check your system audio device and try again.',
  'audio-hardware': 'Audio output is unavailable (audio-hardware). Check your system audio device and try again.',
  'voice-unavailable': 'Selected browser voice is unavailable (voice-unavailable). Choose another voice in Settings.',
  'language-unavailable': 'Selected browser voice is unavailable (language-unavailable). Choose another voice in Settings.',
  network: 'Network voice failed (network). Try a local browser voice in Settings.',
  'synthesis-unavailable': 'Browser speech synthesis failed (synthesis-unavailable). Check OS TTS voices or configure a TTS server in Settings.',
  'synthesis-failed': 'Browser speech synthesis failed (synthesis-failed). Check OS TTS voices or configure a TTS server in Settings.',
  'startup-timeout': 'Browser speech did not start (startup-timeout). Check OS TTS voices or choose another voice in Settings.',
  'timed out': 'Browser speech did not start (startup-timeout). Check OS TTS voices or choose another voice in Settings.',
  'playback-timeout': 'Browser speech stalled before finishing (playback-timeout). Try another voice in Settings.',
};

export function formatSpeechErrorMessage(errorCode) {
  const code = String(errorCode || '').trim().toLowerCase();
  if (Object.prototype.hasOwnProperty.call(SPEECH_ERROR_MESSAGES, code)) {
    return SPEECH_ERROR_MESSAGES[code];
  }
  return code ? `Speech synthesis error (${code}).` : 'Speech synthesis error.';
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

export function pickVoice(pair = null) {
  const effectivePair = currentPair(pair);
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  const voices = synth && typeof synth.getVoices === 'function' ? synth.getVoices() : [];
  targetVoice = pickVoiceFor(voices, 'target', '', effectivePair);
  baseVoice = pickVoiceFor(voices, 'base', '', effectivePair);
  return { targetVoice, baseVoice };
}

function selectUtteranceVoice(roleKey, voiceOverride, pair, effectivePair) {
  if (voiceOverride !== undefined) return voiceOverride;
  if (pair && pair.id && pair.id !== currentPair()?.id) {
    const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
    const voices = synth && typeof synth.getVoices === 'function' ? synth.getVoices() : [];
    return pickVoiceFor(voices, roleKey, '', effectivePair);
  }
  if ((!targetVoice && roleKey === 'target') || (!baseVoice && roleKey === 'base')) {
    pickVoice(effectivePair);
  }
  return roleKey === 'target' ? targetVoice : baseVoice;
}

export function utteranceFor(text, role, rateMultiplier = 1.0, { voiceOverride, pair } = {}) {
  const Utterance = typeof SpeechSynthesisUtterance !== 'undefined'
    ? SpeechSynthesisUtterance
    : window.SpeechSynthesisUtterance;
  const effectivePair = currentPair(pair);
  const roleKey = resolveSpeakRole(text, role, effectivePair);
  const spokenText = sanitizeSpeechText(text, { role: roleKey, pair: effectivePair });
  const utterance = new Utterance(spokenText);
  const voice = selectUtteranceVoice(roleKey, voiceOverride, pair, effectivePair);
  utterance.lang = ttsLangFor(roleKey, voice, effectivePair);
  if (voice) {
    try { utterance.voice = voice; } catch (err) {
      logWarn('speech', 'Failed to assign speech synthesis voice', err);
    }
  }
  utterance.rate = Math.min(Math.max(ttsRateFor(roleKey, effectivePair) * rateMultiplier, 0.5), 2.0);
  return utterance;
}

function readSynthVoices(synth) {
  try {
    const list = synth.getVoices();
    return Array.isArray(list) ? list : [];
  } catch {
    return [];
  }
}

export function ensureVoicesLoaded(
  timeoutMs = VOICE_LOAD_TIMEOUT_MS,
  { pollIntervalMs = VOICE_POLL_INTERVAL_MS } = {},
) {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  if (!synth || typeof synth.getVoices !== 'function') {
    return Promise.resolve([]);
  }
  const immediate = readSynthVoices(synth);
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
      const loaded = readSynthVoices(synth);
      pickVoice();
      notifyVoicesSynced(loaded);
      resolve(loaded);
    };
    const onChanged = () => {
      if (readSynthVoices(synth).length > 0) finish();
    };
    if (typeof synth.addEventListener === 'function') {
      try { synth.addEventListener('voiceschanged', onChanged); } catch (err) {
        logWarn('speech', 'Failed to bind voiceschanged listener', err);
      }
    }
    if (maxWait > 0) {
      pollTimer = setInterval(() => {
        if (readSynthVoices(synth).length > 0) finish();
      }, pollMs);
    }
    timer = setTimeout(finish, maxWait);
  });
}

function isSameVoice(a, b) {
  if (!a || !b) return false;
  if (a === b) return true;
  if (a.voiceURI && b.voiceURI && a.voiceURI === b.voiceURI) return true;
  return Boolean(a.name && b.name && a.name === b.name && a.lang === b.lang);
}

export function pickFallbackVoice(role, failedVoice, pair = null) {
  if (!failedVoice) return { canFallback: false, voice: null };
  const effectivePair = currentPair(pair);
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  const voices = synth && typeof synth.getVoices === 'function' ? synth.getVoices() : [];
  const ranked = listVoicesFor(voices, role, { pair: effectivePair });
  const localAlt = ranked.find((v) => v && v.localService === true && !isSameVoice(v, failedVoice));
  if (localAlt) return { canFallback: true, voice: localAlt };
  return { canFallback: true, voice: null };
}

function maybeWarnMissingVoice(voices, effectivePair, onMissingVoice) {
  if (!Array.isArray(voices) || voices.length === 0) return;
  if (currentPair()?.id && effectivePair?.id && currentPair().id !== effectivePair.id) return;
  const matched = pickVoiceFor(voices, 'target', '', effectivePair);
  if (!matched && !missingVoiceWarned) {
    missingVoiceWarned = true;
    onMissingVoice?.(`No ${targetName(effectivePair)} voice is installed. Using the default.`, effectivePair);
  }
}

export function scheduleMissingVoiceWarning(pair = null, synth = null, { onMissingVoice = null } = {}) {
  const effectivePair = currentPair(pair);
  const activeSynth = synth || (typeof window !== 'undefined' ? window.speechSynthesis : null);
  const immediateVoices = activeSynth && typeof activeSynth.getVoices === 'function'
    ? activeSynth.getVoices()
    : [];
  pickVoice(effectivePair);

  if (Array.isArray(immediateVoices) && immediateVoices.length > 0) {
    maybeWarnMissingVoice(immediateVoices, effectivePair, onMissingVoice);
    return;
  }
  ensureVoicesLoaded()
    .then((loaded) => maybeWarnMissingVoice(loaded, effectivePair, onMissingVoice))
    .catch((err) => {
      logWarn('speech', 'Failed to load browser speech voices', err);
    });
}

export function ensureSynthResumed(synth) {
  if (synth && synth.paused && typeof synth.resume === 'function') {
    try { synth.resume(); } catch (err) {
      logWarn('speech', 'Failed to resume paused speech synthesis', err);
    }
  }
}

export function cancelSynthSafely(synth, logMessage) {
  if (!synth.speaking && !synth.pending) return;
  try { synth.cancel(); } catch (err) {
    logWarn('speech', logMessage, err);
  }
}

export function detachUtteranceHandlers(utterance) {
  if (!utterance) return;
  utterance.onstart = null;
  utterance.onend = null;
  utterance.onerror = null;
  utterance.onboundary = null;
  utterance.onmark = null;
  utterance.onresume = null;
}

export function computeWatchdogMs(text, utteranceRate, attemptStartupMs) {
  const effectiveRate = Math.max(0.5, utteranceRate || 1.0);
  return Math.max(
    attemptStartupMs + 4500,
    Math.min(35000, Math.round((text.length * 170) / effectiveRate) + attemptStartupMs),
  );
}

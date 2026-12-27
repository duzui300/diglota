/**
 * Speech transport coordinator: owns playback rate steps, active speech pair,
 * snippet sequence counter, and cross-transport cancellation while re-exporting
 * the Web Speech (speech-web.js) and Neural/Remote TTS (speech-neural.js)
 * transport APIs.
 */

import { getLanguagePair } from './language.js';
import { registerSpeechTextPairGetter } from './speech-text.js';
import {
  cancelWebSpeech,
  notifyVoicesSynced,
  pickVoice,
  registerWebSpeechPairGetter,
  resetMissingVoiceWarned,
} from './speech-web.js';
import {
  cancelNeuralSpeech,
  clearPrefetchCache,
  registerNeuralSpeechPairGetter,
  registerNeuralVoiceRefreshHook,
} from './speech-neural.js';

export const RATE_STEPS = [0.6, 0.75, 0.9, 1.0, 1.2, 1.5];

let speechPair = null;
let speakSeq = 0;

export function getSpeechPair() {
  return speechPair || getLanguagePair();
}

registerSpeechTextPairGetter(getSpeechPair);
registerWebSpeechPairGetter(getSpeechPair);
registerNeuralSpeechPairGetter(getSpeechPair);
registerNeuralVoiceRefreshHook(pickVoice);

export function setSpeechPair(pair) {
  const next = (pair && typeof pair === 'object' && pair.base && pair.target) ? pair : null;
  const prevId = getSpeechPair()?.id || '';
  speechPair = next;
  const nextId = getSpeechPair()?.id || '';
  if (prevId !== nextId) {
    resetMissingVoiceWarned();
    clearPrefetchCache();
  }
  pickVoice();
  notifyVoicesSynced();
  return getSpeechPair();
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

export function bumpSpeakSeq() {
  speakSeq += 1;
  return speakSeq;
}

export function getSpeakSeq() {
  return speakSeq;
}

export function cancelActiveSpeech({ synth = true, audio = true } = {}) {
  cancelWebSpeech({ synth });
  cancelNeuralSpeech({ audio });
}

export {
  chunkTextForSpeech,
  resolveSpeakRole,
} from './speech-text.js';

export {
  LOCAL_STARTUP_TIMEOUT_MS,
  ONLINE_STARTUP_TIMEOUT_MS,
  ensureVoicesLoaded,
  formatSpeechErrorMessage,
  getActiveUtterance,
  getBaseVoice,
  getMissingVoiceWarned,
  getTargetVoice,
  markMissingVoiceWarned,
  notifyVoicesSynced,
  pickVoice,
  registerVoicesSyncedHook,
  resetMissingVoiceWarned,
  runWebSpeechUtterance,
  scheduleMissingVoiceWarning,
  speakChunkWebSpeech,
  speakViaWebSpeech,
  startupTimeoutForVoice,
  subscribeVoicesChanged,
  utteranceFor,
} from './speech-web.js';

export {
  abortAllTtsControllers,
  abortTtsController,
  clearPrefetchCache,
  effectiveProviderForRole,
  fetchTtsAudioUrl,
  getFallbackWarned,
  getTtsConfig,
  hasActiveAudio,
  hasCachedTtsAudio,
  hasSuspendedAudio,
  isAbortError,
  isNeuralRoleSupported,
  markFallbackWarned,
  playAudioUrl,
  prefetchKey,
  resumeActiveAudio,
  setActiveAudioRate,
  stopActiveAudio,
  suspendActiveAudio,
  updateTtsConfig,
  useNeuralTts,
} from './speech-neural.js';

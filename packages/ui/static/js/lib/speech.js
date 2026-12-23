/**
 * Compatibility barrel for speech synthesis, neural TTS transport, and sentence
 * read-along playback. Kept strictly inside lib/ (zero upward imports from
 * components/).
 */

import { notifyVoicesSynced, pickVoice } from './speech-engine.js';
import { handlePageUnload } from './speech-reader.js';

export const PLAYER_TOGGLE_ARIA_LABELS = Object.freeze({
  play: 'Play read aloud (R)',
  pause: 'Pause read aloud (R)',
});

export function formatPlaybackSpeedAriaLabel(label) {
  return `Playback speed ${label}`;
}

let speechInitHook = null;
let fallbackVoicesBound = false;
let fallbackUnloadBound = false;

export function registerSpeechInitHook(fn) {
  speechInitHook = typeof fn === 'function' ? fn : null;
}

export function initSpeech() {
  if (speechInitHook) {
    speechInitHook();
    return;
  }
  pickVoice();
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  if (synth && !fallbackVoicesBound) {
    fallbackVoicesBound = true;
    const onVoicesChanged = () => {
      pickVoice();
      notifyVoicesSynced();
    };
    if (typeof synth.addEventListener === 'function') {
      synth.addEventListener('voiceschanged', onVoicesChanged);
    } else if ('onvoiceschanged' in synth) {
      synth.onvoiceschanged = onVoicesChanged;
    }
  }
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function' && !fallbackUnloadBound) {
    fallbackUnloadBound = true;
    window.addEventListener('beforeunload', handlePageUnload);
    window.addEventListener('pagehide', handlePageUnload);
  }
  notifyVoicesSynced();
}

export {
  LOCAL_STARTUP_TIMEOUT_MS,
  ONLINE_STARTUP_TIMEOUT_MS,
  RATE_STEPS,
  chunkTextForSpeech,
  clearPrefetchCache,
  ensureVoicesLoaded,
  formatSpeechErrorMessage,
  getActiveUtterance,
  getSpeechPair,
  getTtsConfig,
  pickVoice,
  resolveSpeakRole,
  setSpeechPair,
  startupTimeoutForVoice,
  subscribeVoicesChanged,
} from './speech-engine.js';

export {
  cancelSpeech,
  cycleReadRate,
  pauseReading,
  readAloud,
  reader,
  refreshVoices,
  resumeReading,
  sentenceRuns,
  speak,
  speakBilingualText,
  stepReadRate,
  stepReading,
  stopReading,
  syncTtsConfig,
  toggleReadTargetOnly,
  toggleReading,
} from './speech-reader.js';

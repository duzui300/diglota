/**
 * Compatibility barrel for speech synthesis, neural TTS transport, and sentence
 * read-along playback. Kept strictly inside lib/ (zero upward imports from
 * components/).
 */

import { notifyVoicesSynced, pickVoice } from './speech-engine.js';
import {
  PLAYER_TOGGLE_ARIA_LABELS,
  createDomReaderPresenter,
  formatPlaybackSpeedAriaLabel,
  sentenceRuns,
} from './speech-presenter.js';
import { handlePageUnload, registerReaderPresenter } from './speech-reader.js';

let voicesBound = false;
let unloadBound = false;
let presenterBound = false;

export function initSpeech() {
  if (!presenterBound) {
    presenterBound = true;
    registerReaderPresenter(createDomReaderPresenter());
  }
  pickVoice();
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  if (synth && !voicesBound) {
    voicesBound = true;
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
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function' && !unloadBound) {
    unloadBound = true;
    window.addEventListener('beforeunload', handlePageUnload);
    window.addEventListener('pagehide', handlePageUnload);
  }
  notifyVoicesSynced();
}

export {
  PLAYER_TOGGLE_ARIA_LABELS,
  formatPlaybackSpeedAriaLabel,
  sentenceRuns,
};

export {
  LOCAL_STARTUP_TIMEOUT_MS,
  ONLINE_STARTUP_TIMEOUT_MS,
  RATE_STEPS,
  chunkTextForSpeech,
  clearPrefetchCache,
  effectiveProviderForRole,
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
  speak,
  speakBilingualText,
} from './speech-bilingual.js';

export {
  cancelSpeech,
  cycleReadRate,
  isReaderEngaged,
  isReaderOpen,
  pauseReading,
  readAloud,
  reader,
  refreshVoices,
  registerReaderPresenter,
  resumeReading,
  stepReadRate,
  stepReading,
  stopReading,
  syncTtsConfig,
  toggleReadTargetOnly,
  toggleReading,
} from './speech-reader.js';

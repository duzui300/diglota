/**
 * Compatibility barrel for speech synthesis, neural TTS transport, sentence
 * read-along playback, and player bar bindings.
 */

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

export {
  PLAYER_TOGGLE_ARIA_LABELS,
  formatPlaybackSpeedAriaLabel,
  initSpeech,
  syncPlayerUi,
  syncPlayerVoiceOptions,
  wirePlayerControls,
} from '../components/read-player.js';

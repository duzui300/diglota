/**
 * Compatibility barrel for speech synthesis, neural TTS transport, sentence
 * read-along playback, and player bar bindings.
 */

export {
  RATE_STEPS,
  chunkTextForSpeech,
  ensureVoicesLoaded,
  formatSpeechErrorMessage,
  getActiveUtterance,
  getTtsConfig,
  pickVoice,
  resolveSpeakRole,
  subscribeVoicesChanged,
} from './speech-engine.js';

export {
  cycleReadRate,
  pauseReading,
  readAloud,
  reader,
  refreshVoices,
  resumeReading,
  sentenceRuns,
  speak,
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

/**
 * Compatibility barrel for speech synthesis, neural TTS transport, sentence
 * read-along playback, and player bar bindings.
 */

export const PLAYER_TOGGLE_ARIA_LABELS = Object.freeze({
  play: 'Play read aloud (R)',
  pause: 'Pause read aloud (R)',
});

export function formatPlaybackSpeedAriaLabel(label) {
  return `Playback speed ${label}`;
}

export {
  RATE_STEPS,
  chunkTextForSpeech,
  ensureVoicesLoaded,
  getActiveUtterance,
  getTtsConfig,
  pickVoice,
  resolveSpeakRole,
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
  initSpeech,
  syncPlayerUi,
  syncPlayerVoiceOptions,
  wirePlayerControls,
} from '../components/read-player.js';

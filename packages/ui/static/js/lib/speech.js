/**
 * Compatibility barrel for speech synthesis, neural TTS transport, and sentence
 * read-along playback. Kept strictly inside lib/ (zero upward imports from
 * components/).
 */

import { notifyVoicesSynced, pickVoice } from './speech-engine.js';
import { handlePageUnload, registerReaderPresenter } from './speech-reader.js';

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
let fallbackPresenterBound = false;

function createFallbackDomPresenter() {
  let activeRunNodes = [];
  let activeWordNode = null;
  const clearRunAndWordHighlights = () => {
    for (const node of activeRunNodes) node?.classList?.remove('speaking-run');
    activeRunNodes = [];
    if (activeWordNode) {
      activeWordNode.classList?.remove('speaking-word');
      activeWordNode = null;
    }
  };
  return {
    getSentences() {
      return typeof document !== 'undefined' && typeof document.querySelectorAll === 'function'
        ? Array.from(document.querySelectorAll('#prose .sent'))
        : [];
    },
    scrollSentenceIntoView(sentence) {
      if (sentence && typeof sentence.scrollIntoView === 'function') {
        sentence.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      }
    },
    highlightSentence(prevNode, nextNode, { paused = false } = {}) {
      if (prevNode) prevNode.classList?.remove('speaking', 'speaking-paused');
      if (nextNode) {
        nextNode.classList?.add('speaking');
        nextNode.classList?.toggle('speaking-paused', Boolean(paused));
      }
    },
    setSentencePaused(node, paused) {
      node?.classList?.toggle('speaking-paused', Boolean(paused));
    },
    highlightRun(run) {
      clearRunAndWordHighlights();
      if (!run || !Array.isArray(run.nodes)) return;
      activeRunNodes = run.nodes.filter(Boolean);
      for (const node of activeRunNodes) node.classList?.add('speaking-run');
    },
    highlightWord(node) {
      if (activeWordNode === node) return;
      if (activeWordNode) activeWordNode.classList?.remove('speaking-word');
      activeWordNode = node || null;
      if (activeWordNode) activeWordNode.classList?.add('speaking-word');
    },
    clearWordHighlight() {
      if (activeWordNode) {
        activeWordNode.classList?.remove('speaking-word');
        activeWordNode = null;
      }
    },
    clearRunAndWordHighlights,
  };
}

export function registerSpeechInitHook(fn) {
  speechInitHook = typeof fn === 'function' ? fn : null;
}

export function initSpeech() {
  if (speechInitHook) {
    speechInitHook();
    return;
  }
  if (!fallbackPresenterBound) {
    fallbackPresenterBound = true;
    registerReaderPresenter(createFallbackDomPresenter());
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
  registerReaderPresenter,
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

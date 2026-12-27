/**
 * Reactive state store for in-browser Kokoro ONNX neural TTS download/readiness
 * status and listener subscriptions.
 */

import { logWarn } from './diag.js';
import { DEFAULT_BROWSER_NEURAL_MODEL } from './kokoro-catalog.js';

const stateListeners = new Set();

function initialBrowserNeuralState() {
  return {
    status: 'idle', // 'idle' | 'downloading' | 'ready' | 'error' | 'unsupported'
    progress: 0,
    loaded: 0,
    total: 0,
    file: '',
    device: '',
    cached: false,
    model: DEFAULT_BROWSER_NEURAL_MODEL,
    error: '',
  };
}

let state = initialBrowserNeuralState();

function notifyState() {
  const snapshot = getBrowserNeuralState();
  for (const fn of Array.from(stateListeners)) {
    try {
      fn(snapshot);
    } catch (err) {
      logWarn('browser-neural-tts', 'State listener failed', err);
    }
  }
}

export function getBrowserNeuralState() {
  return { ...state };
}

export function setBrowserNeuralState(patch) {
  state = { ...state, ...patch };
  notifyState();
}

export function resetBrowserNeuralState() {
  state = initialBrowserNeuralState();
}

export function subscribeBrowserNeuralState(fn) {
  if (typeof fn !== 'function') return () => {};
  stateListeners.add(fn);
  return () => {
    stateListeners.delete(fn);
  };
}

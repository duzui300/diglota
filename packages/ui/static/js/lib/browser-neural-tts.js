/**
 * Main-thread controller for zero-setup in-browser Kokoro ONNX neural TTS.
 *
 * Orchestrates static Kokoro catalog validation, Cache Storage inspection/clearing,
 * and lazy Web Worker synthesis while re-exporting catalog/worker/cache APIs for
 * caller compatibility.
 */

import { logWarn } from './diag.js';
import {
  DEFAULT_BROWSER_NEURAL_MODEL,
  ESTIMATED_MODEL_SIZE_MB,
  KOKORO_BROWSER_VOICES,
  defaultKokoroVoiceForLang,
  isKokoroBrowserVoiceSupported,
  isKokoroLangSupported,
  isKokoroVoiceCompatibleWithLang,
  kokoroVoiceLang,
  normalizeKokoroLangCode,
} from './kokoro-catalog.js';
import {
  clearBrowserNeuralCache as clearCacheEntries,
  getBrowserNeuralCacheStatus as inspectCacheStatus,
} from './browser-neural-cache.js';
import {
  getBrowserNeuralState,
  setBrowserNeuralState,
  subscribeBrowserNeuralState,
} from './browser-neural-state.js';
import {
  cancelBrowserNeuralDownload,
  enqueueSynthesisRequest,
  isBrowserNeuralSupported,
  resetBrowserNeuralForTests,
  sendWorkerRequest,
  setBrowserNeuralWorkerFactory,
} from './browser-neural-worker.js';

export {
  DEFAULT_BROWSER_NEURAL_MODEL,
  ESTIMATED_MODEL_SIZE_MB,
  KOKORO_BROWSER_VOICES,
  cancelBrowserNeuralDownload,
  defaultKokoroVoiceForLang,
  getBrowserNeuralState,
  isBrowserNeuralSupported,
  isKokoroBrowserVoiceSupported,
  isKokoroLangSupported,
  isKokoroVoiceCompatibleWithLang,
  kokoroVoiceLang,
  resetBrowserNeuralForTests,
  setBrowserNeuralWorkerFactory,
  subscribeBrowserNeuralState,
};

function unsupportedKokoroError(target) {
  return new Error(
    `Browser Neural (Kokoro) does not support ${target} offline. `
    + 'Use English, Spanish, French, Hindi, Italian, or Portuguese voices, '
    + 'or switch to Browser Web Speech or Kokoro-FastAPI for other languages.',
  );
}

function resolveSynthesisVoice(requestedVoice, normLang, rawLang) {
  if (normLang && !isKokoroLangSupported(normLang)) {
    throw unsupportedKokoroError(normLang);
  }
  let effVoice = requestedVoice;
  const langFallback = defaultKokoroVoiceForLang(normLang);
  if (!effVoice || !isKokoroBrowserVoiceSupported(effVoice)) {
    if (langFallback) {
      if (requestedVoice) {
        logWarn('browser-neural-tts', 'Ignoring unsupported Kokoro voice override; falling back to language default', null, {
          requestedVoice,
          fallbackVoice: langFallback,
          lang: normLang,
        });
      }
      effVoice = langFallback;
    }
  } else if (normLang && !isKokoroVoiceCompatibleWithLang(effVoice, normLang)) {
    logWarn('browser-neural-tts', 'Ignoring language-mismatched Kokoro voice override; falling back to language default', null, {
      requestedVoice,
      voiceLang: kokoroVoiceLang(effVoice),
      lang: normLang,
      fallbackVoice: langFallback,
    });
    effVoice = langFallback;
  }
  if (!effVoice || !isKokoroBrowserVoiceSupported(effVoice)) {
    const shown = requestedVoice || String(rawLang || '').trim() || 'this language';
    throw unsupportedKokoroError(shown);
  }
  return effVoice;
}

export async function getBrowserNeuralCacheStatus() {
  const current = getBrowserNeuralState();
  return inspectCacheStatus({
    state: current,
    isSupported: isBrowserNeuralSupported,
    onCacheChange: (cached) => {
      const latest = getBrowserNeuralState();
      setBrowserNeuralState({
        cached,
        status: cached && latest.status === 'idle' ? 'ready' : latest.status,
      });
    },
  });
}

export async function preloadBrowserNeuralModel({
  model = DEFAULT_BROWSER_NEURAL_MODEL,
  preloadEspeak = false,
  onProgress,
} = {}) {
  if (!isBrowserNeuralSupported()) {
    const msg = 'This browser does not support Web Workers or WebAssembly for local neural TTS.';
    setBrowserNeuralState({ status: 'unsupported', error: msg });
    throw new Error(msg);
  }
  const unsub = typeof onProgress === 'function' ? subscribeBrowserNeuralState(onProgress) : null;
  if (getBrowserNeuralState().status !== 'ready') {
    setBrowserNeuralState({ status: 'downloading', progress: 0, error: '', model });
  }
  try {
    return await sendWorkerRequest({ type: 'load', model, preloadEspeak: Boolean(preloadEspeak) });
  } finally {
    unsub?.();
  }
}

export async function clearBrowserNeuralCache() {
  return clearCacheEntries({
    onBeforeClear: cancelBrowserNeuralDownload,
    onCleared: () => {
      setBrowserNeuralState({
        status: 'idle',
        progress: 0,
        loaded: 0,
        total: 0,
        file: '',
        cached: false,
        error: '',
      });
    },
  });
}

export async function synthesizeBrowserNeural(
  text,
  { voice = '', lang = '', model = DEFAULT_BROWSER_NEURAL_MODEL, signal, priority = 'active' } = {},
) {
  const cleaned = String(text || '').trim();
  if (!cleaned) {
    throw new Error('Text to synthesize must not be empty.');
  }
  const requestedVoice = String(voice || '').trim();
  const normLang = normalizeKokoroLangCode(lang);
  const effVoice = resolveSynthesisVoice(requestedVoice, normLang, lang);
  const effLang = normLang || kokoroVoiceLang(effVoice);
  const result = await enqueueSynthesisRequest(
    {
      type: 'synthesize',
      text: cleaned,
      voice: effVoice,
      lang: effLang,
      model: model || DEFAULT_BROWSER_NEURAL_MODEL,
    },
    { signal, priority },
  );
  return result.blob;
}

/**
 * Speech transport fallback orchestration: attempts neural/remote TTS playback
 * when supported for the requested role and falls back cleanly to Web Speech.
 */

import { logWarn } from './diag.js';
import { toast } from './toast.js';
import { findWordAtCharIndex, resolveProgressCharIndex } from './speech-presenter.js';
import {
  abortTtsController,
  cancelActiveSpeech,
  chunkTextForSpeech,
  fetchTtsAudioUrl,
  getFallbackWarned,
  getSpeechPair,
  isAbortError,
  isNeuralRoleSupported,
  markFallbackWarned,
  playAudioUrl,
  speakChunkWebSpeech,
  speakViaWebSpeech,
} from './speech-engine.js';

export function prefetchRunAudio(nextRun, rate) {
  if (nextRun && nextRun.text && isNeuralRoleSupported(nextRun.role)) {
    fetchTtsAudioUrl(nextRun.text, nextRun.role, rate, { slot: 'prefetch' }).catch((err) => {
      if (isAbortError(err)) return { status: 'canceled' };
      logWarn('speech', 'TTS prefetch failed', err);
      return null;
    });
  } else {
    abortTtsController('prefetch');
  }
}

export function warnNeuralFallbackOnce(err) {
  if (!getFallbackWarned()) {
    markFallbackWarned();
    toast(`Neural TTS unavailable (${err.message}); using browser voice.`);
  }
}

function safeInvokeHook(fn, message) {
  if (typeof fn !== 'function') return;
  try {
    fn();
  } catch (err) {
    logWarn('speech', message, err);
  }
}

function resolveLiveRate(getRate, fallbackRate) {
  if (typeof getRate === 'function') {
    const raw = getRate();
    if (raw !== null && raw !== undefined && raw !== '') {
      const live = Number(raw);
      if (Number.isFinite(live) && live > 0) return live;
    }
  }
  return fallbackRate;
}

async function tryNeuralPlayback({
  text,
  role,
  rate,
  getRate = null,
  pair,
  slot,
  isValid,
  cancelBeforeNeural,
  onAudioReady,
  onProgress,
}) {
  if (cancelBeforeNeural) cancelActiveSpeech();
  try {
    const url = await fetchTtsAudioUrl(text, role, rate, { slot, pair });
    if (!isValid()) return { status: 'canceled' };
    safeInvokeHook(onAudioReady, 'TTS onAudioReady hook failed');
    const liveRate = resolveLiveRate(getRate, rate);
    const res = await playAudioUrl(url, isValid, {
      role,
      rateMultiplier: liveRate,
      pair,
      onProgress,
    });
    if (!isValid() || !res || res.status === 'canceled') return { status: 'canceled' };
    if (res.status === 'ok' || res.status === 'autoplay-blocked') return res;
    throw new Error(res.error || 'audio playback error');
  } catch (err) {
    if (!isValid() || isAbortError(err)) return { status: 'canceled' };
    warnNeuralFallbackOnce(err);
    return null;
  }
}

async function speakChunksWebSpeech({
  text,
  role,
  rate,
  pair,
  isValid,
  needsCancel,
  onBoundary,
}) {
  const chunks = chunkTextForSpeech(text, { role });
  for (let c = 0; c < chunks.length; c += 1) {
    if (!isValid()) return { status: 'canceled' };
    const chunk = chunks[c];
    const res = await speakChunkWebSpeech(chunk.text, role, rate, isValid, {
      needsCancel: needsCancel && c === 0,
      pair,
      onBoundary: typeof onBoundary === 'function'
        ? (charIdx) => onBoundary(chunk.offset + charIdx)
        : null,
    });
    if (!isValid() || res.status !== 'ok') {
      return res;
    }
  }
  return { status: 'ok' };
}

export async function speakWithFallback({
  text,
  role = 'target',
  rate = 1.0,
  getRate = null,
  pair = null,
  slot = 'active',
  isValid = () => true,
  allowNeural = true,
  cancelBeforeNeural = false,
  needsCancel = false,
  onAudioReady = null,
  onFallbackToWebSpeech = null,
  onProgress = null,
  onBoundary = null,
  webSpeechOpts = null,
  useChunkedWebSpeech = true,
}) {
  const effectivePair = pair || getSpeechPair();
  if (allowNeural && isNeuralRoleSupported(role, effectivePair)) {
    const neuralResult = await tryNeuralPlayback({
      text,
      role,
      rate,
      getRate,
      pair: effectivePair,
      slot,
      isValid,
      cancelBeforeNeural,
      onAudioReady,
      onProgress,
    });
    if (neuralResult) return neuralResult;
  }

  safeInvokeHook(onFallbackToWebSpeech, 'TTS fallback hook failed');
  const liveRate = resolveLiveRate(getRate, rate);

  if (!useChunkedWebSpeech) {
    speakViaWebSpeech(text, role, liveRate, isValid, {
      onNotifyError: (msg) => toast(msg, 'err'),
      onMissingVoice: (msg) => toast(msg),
      ...(webSpeechOpts || {}),
      pair: effectivePair,
    });
    return { status: 'ok' };
  }

  return speakChunksWebSpeech({
    text,
    role,
    rate: liveRate,
    pair: effectivePair,
    isValid,
    needsCancel,
    onBoundary,
  });
}

export async function speakRunWithWordTracking({
  run,
  rate,
  getRate = null,
  wordRanges,
  isValid,
  isPlaying,
  needsCancel = false,
  onAudioReady = null,
  onFallbackToWebSpeech = null,
  onHighlightWord = null,
}) {
  const text = String(run?.text || '').trim();
  if (!text || !isValid()) return { status: 'canceled' };
  const highlightAt = (charIndex) => {
    if (!wordRanges.length || typeof charIndex !== 'number') return;
    onHighlightWord?.(findWordAtCharIndex(wordRanges, charIndex));
  };
  return speakWithFallback({
    text,
    role: run.role || 'target',
    rate,
    getRate,
    slot: 'active',
    isValid,
    allowNeural: true,
    needsCancel,
    onAudioReady,
    onFallbackToWebSpeech,
    onProgress: (ct, dur, timings) => {
      if (!wordRanges.length || !isValid() || !isPlaying()) return;
      highlightAt(resolveProgressCharIndex(run.text.length, ct, dur, timings));
    },
    onBoundary: highlightAt,
    useChunkedWebSpeech: true,
  });
}

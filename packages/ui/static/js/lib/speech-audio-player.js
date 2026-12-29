/**
 * HTML5 Audio playback subsystem for neural/remote TTS: owns active audio
 * element state, playback rate and pitch preservation, suspend/resume,
 * cancellation, and safe blob URL revocation.
 */

import { logWarn } from './diag.js';
import { getLanguagePair, ttsRateFor } from './language.js';

let audioPairGetter = () => getLanguagePair();
let isUrlCached = () => false;

let activeAudio = null;
let activeAudioUrl = null;
let activeAudioRole = 'target';
let activeAudioPair = null;
let activeAudioSuspended = false;
let activeAudioFinish = null;

export function registerAudioPlayerPairGetter(fn) {
  audioPairGetter = typeof fn === 'function' ? fn : () => getLanguagePair();
}

export function registerAudioPlayerCacheCheck(fn) {
  isUrlCached = typeof fn === 'function' ? fn : () => false;
}

export function getActiveAudioUrl() {
  return activeAudioUrl;
}

function currentPair(pair = null) {
  return pair || audioPairGetter();
}

export function applyAudioPlaybackRate(audio, role, rateMultiplier, pair) {
  if (!audio) return;
  const effectivePair = currentPair(pair);
  const roleKey = role === 'base' ? 'base' : 'target';
  const rate = Math.min(Math.max(ttsRateFor(roleKey, effectivePair) * (Number(rateMultiplier) || 1.0), 0.5), 2.0);
  try {
    audio.playbackRate = rate;
    if ('preservesPitch' in audio) audio.preservesPitch = true;
    if ('mozPreservesPitch' in audio) audio.mozPreservesPitch = true;
    if ('webkitPreservesPitch' in audio) audio.webkitPreservesPitch = true;
  } catch (err) {
    logWarn('speech', 'Failed to apply audio playbackRate', err);
  }
}

export function setActiveAudioRate(rateMultiplier) {
  if (!activeAudio) return false;
  applyAudioPlaybackRate(activeAudio, activeAudioRole, rateMultiplier, activeAudioPair);
  return true;
}

export function hasActiveAudio() {
  return Boolean(activeAudio && !activeAudioSuspended);
}

export function hasSuspendedAudio() {
  return Boolean(activeAudio && activeAudioSuspended);
}

export function suspendActiveAudio() {
  if (!activeAudio || activeAudioSuspended) return false;
  try {
    activeAudio.pause();
    activeAudioSuspended = true;
    return true;
  } catch (err) {
    logWarn('speech', 'Failed to pause active audio element', err);
    return false;
  }
}

export async function resumeActiveAudio(rateMultiplier = null) {
  if (!activeAudio || !activeAudioSuspended) return false;
  if (rateMultiplier !== null && rateMultiplier !== undefined) {
    applyAudioPlaybackRate(activeAudio, activeAudioRole, rateMultiplier, activeAudioPair);
  }
  activeAudioSuspended = false;
  try {
    const playPromise = activeAudio.play();
    if (playPromise && typeof playPromise.then === 'function') {
      await playPromise;
    }
    return true;
  } catch (err) {
    logWarn('speech', 'Failed to resume suspended audio element', err);
    activeAudioSuspended = false;
    stopActiveAudio();
    return false;
  }
}

export function stopActiveAudio() {
  activeAudioSuspended = false;
  if (activeAudio) {
    try {
      activeAudio.onended = null;
      activeAudio.onerror = null;
      activeAudio.ontimeupdate = null;
      activeAudio.pause();
      activeAudio.src = '';
    } catch (err) {
      logWarn('speech', 'Failed to stop active audio element', err);
    }
    activeAudio = null;
  }
  activeAudioRole = 'target';
  activeAudioPair = null;
  if (activeAudioUrl && !isUrlCached(activeAudioUrl)) {
    try { URL.revokeObjectURL(activeAudioUrl); } catch (err) {
      logWarn('speech', 'Failed to revoke active audio URL', err);
    }
  }
  activeAudioUrl = null;
}

export function cancelActiveAudio({ audio = true } = {}) {
  const settle = activeAudioFinish;
  activeAudioFinish = null;
  if (audio) stopActiveAudio();
  if (typeof settle === 'function') {
    try { settle({ status: 'canceled' }); } catch (err) {
      logWarn('speech', 'Failed to settle canceled audio promise', err);
    }
  }
}

function isAutoplayBlockError(err) {
  return err?.name === 'NotAllowedError'
    || /notallowederror|not allowed|user gesture|autoplay/i.test(String(err?.message || ''));
}

function classifyPlayError(err, fallbackError) {
  if (isAutoplayBlockError(err)) {
    return { status: 'autoplay-blocked', error: err?.name || 'NotAllowedError' };
  }
  return { status: 'error', error: err?.message || fallbackError };
}

export function playAudioUrl(
  url,
  isValid,
  {
    role = 'target',
    rateMultiplier = 1.0,
    pair = null,
    onProgress = null,
  } = {},
) {
  return new Promise((resolve) => {
    if (!isValid()) {
      resolve({ status: 'canceled' });
      return;
    }
    const prevFinish = activeAudioFinish;
    activeAudioFinish = null;
    stopActiveAudio();
    if (typeof prevFinish === 'function') {
      try { prevFinish({ status: 'canceled' }); } catch (err) {
        logWarn('speech', 'Failed to settle previous audio playback', err);
      }
    }
    const effectivePair = currentPair(pair);
    const audio = new Audio(url);
    activeAudio = audio;
    activeAudioUrl = url;
    activeAudioRole = role === 'base' ? 'base' : 'target';
    activeAudioPair = effectivePair;
    activeAudioSuspended = false;
    applyAudioPlaybackRate(audio, activeAudioRole, rateMultiplier, effectivePair);

    let settled = false;
    const finish = (result) => {
      if (settled) return;
      settled = true;
      if (activeAudioFinish === finish) activeAudioFinish = null;
      if (activeAudio === audio) {
        audio.onended = null;
        audio.onerror = null;
        audio.ontimeupdate = null;
        activeAudio = null;
        activeAudioSuspended = false;
      }
      resolve(result);
    };
    activeAudioFinish = finish;
    audio.onended = () => finish({ status: 'ok' });
    audio.onerror = () => finish({ status: 'error', error: 'audio-playback-failed' });
    if (typeof onProgress === 'function') {
      audio.ontimeupdate = () => {
        if (settled || activeAudio !== audio || activeAudioSuspended || !isValid()) return;
        try {
          onProgress(audio.currentTime, audio.duration);
        } catch (err) {
          logWarn('speech', 'Audio progress callback failed', err);
        }
      };
    }
    try {
      const playPromise = audio.play();
      if (playPromise && typeof playPromise.catch === 'function') {
        playPromise.catch((err) => {
          if (!isValid()) {
            finish({ status: 'canceled' });
            return;
          }
          finish(classifyPlayError(err, 'audio-play-rejected'));
        });
      }
    } catch (err) {
      finish(classifyPlayError(err, 'audio-play-threw'));
    }
  });
}

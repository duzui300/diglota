/**
 * Web Speech synthesis transport: unified retry/fallback/watchdog utterance
 * runner with zero direct UI toast coupling.
 */

import { logWarn } from './diag.js';
import { resolveSpeakRole } from './speech-text.js';
import {
  cancelSynthSafely,
  computeWatchdogMs,
  currentPair,
  detachUtteranceHandlers,
  ensureSynthResumed,
  formatSpeechErrorMessage,
  pickFallbackVoice,
  pickVoice,
  scheduleMissingVoiceWarning,
  startupTimeoutForVoice,
  utteranceFor,
} from './speech-web-voices.js';

export { chunkTextForSpeech, resolveSpeakRole } from './speech-text.js';
export {
  LOCAL_STARTUP_TIMEOUT_MS,
  ONLINE_STARTUP_TIMEOUT_MS,
  ensureVoicesLoaded,
  formatSpeechErrorMessage,
  getBaseVoice,
  getMissingVoiceWarned,
  getTargetVoice,
  markMissingVoiceWarned,
  notifyVoicesSynced,
  pickVoice,
  registerVoicesSyncedHook,
  registerWebSpeechPairGetter,
  resetMissingVoiceWarned,
  scheduleMissingVoiceWarning,
  startupTimeoutForVoice,
  subscribeVoicesChanged,
  utteranceFor,
} from './speech-web-voices.js';

const CANCELED_ERRORS = new Set(['interrupted', 'canceled', 'cancelled']);
const NO_FALLBACK_ERRORS = new Set(['not-allowed', 'audio-busy', 'audio-hardware']);
const POST_CANCEL_DELAY_MS = 40;

// Retained references to prevent GC from dropping onend/onerror callbacks.
let activeUtterance = null;
let activeWebFinish = null;
let activeSpeakTimer = null;
let activeStartupTimer = null;
let activeWatchdogTimer = null;

export function getActiveUtterance() {
  return activeUtterance;
}

function clearStartupTimer() {
  if (activeStartupTimer !== null) {
    clearTimeout(activeStartupTimer);
    activeStartupTimer = null;
  }
}

function clearActiveTimers() {
  if (activeSpeakTimer !== null) {
    clearTimeout(activeSpeakTimer);
    activeSpeakTimer = null;
  }
  clearStartupTimer();
  if (activeWatchdogTimer !== null) {
    clearTimeout(activeWatchdogTimer);
    activeWatchdogTimer = null;
  }
}

export function cancelWebSpeech({ synth = true } = {}) {
  clearActiveTimers();
  const settle = activeWebFinish;
  activeWebFinish = null;
  activeUtterance = null;
  if (synth && typeof window !== 'undefined' && window.speechSynthesis) {
    try { window.speechSynthesis.cancel(); } catch (err) {
      logWarn('speech', 'Failed to cancel browser speech synthesis', err);
    }
  }
  if (typeof settle === 'function') {
    try { settle({ status: 'canceled' }); } catch (err) {
      logWarn('speech', 'Failed to settle canceled speech promise', err);
    }
  }
}

function scheduleSpeakWithCancelGuard(synth, isValid, onSpeak) {
  const hasActive = Boolean(synth.speaking || synth.pending);
  if (!hasActive) {
    ensureSynthResumed(synth);
    if (isValid()) onSpeak();
    return;
  }
  try { synth.cancel(); } catch (err) {
    logWarn('speech', 'Failed to cancel pending speech before speaking', err);
  }
  activeSpeakTimer = setTimeout(() => {
    activeSpeakTimer = null;
    if (!isValid()) return;
    ensureSynthResumed(synth);
    onSpeak();
  }, POST_CANCEL_DELAY_MS);
}

function tryVoiceFallback(opts) {
  if (!opts.allowFallback || opts.settled() || !opts.isValid()) return false;
  const fb = pickFallbackVoice(opts.roleKey, opts.utterance.voice, opts.effectivePair);
  if (!fb.canFallback) return false;
  logWarn('speech', `${opts.logContext} failed; retrying with local/default voice`, null, {
    role: opts.roleKey,
    error: opts.reasonError,
    fromVoice: opts.utterance.voice?.name || '',
    toVoice: fb.voice?.name || 'default',
  });
  detachUtteranceHandlers(opts.utterance);
  clearActiveTimers();
  opts.retryWith(fb.voice);
  return true;
}

function handleUtteranceError(event, ctx) {
  if (!ctx.isCurrent()) return;
  const errCode = String(event?.error || '').toLowerCase();
  if (!ctx.isValid() || CANCELED_ERRORS.has(errCode)) {
    ctx.finish({ status: 'canceled', error: errCode });
    return;
  }
  if (ctx.silentOnAutoplayBlock && errCode === 'not-allowed') {
    ctx.failWith('error', errCode, { suppressNotify: true });
    return;
  }
  const detail = errCode || 'synthesis-failed';
  if (!NO_FALLBACK_ERRORS.has(errCode) && ctx.tryFallback(detail)) return;
  ctx.failWith('error', detail);
}

function handleUtteranceBoundary(event, ctx) {
  if (!ctx.isCurrent() || !ctx.isValid()) return;
  ctx.markStarted();
  if (typeof ctx.onBoundary !== 'function') return;
  if (!event || (event.name && event.name !== 'word')) return;
  if (typeof event.charIndex === 'number') ctx.onBoundary(event.charIndex);
}

function attachUtteranceHandlers(utterance, ctx) {
  utterance.onstart = ctx.markStarted;
  utterance.onmark = ctx.markStarted;
  utterance.onresume = ctx.markStarted;
  utterance.onend = () => {
    if (!ctx.isCurrent()) return;
    ctx.onEnd?.(utterance);
    ctx.finish({ status: 'ok' });
  };
  utterance.onerror = (event) => handleUtteranceError(event, ctx);
  utterance.onboundary = (event) => handleUtteranceBoundary(event, ctx);
}

function scheduleAttemptTimers(synth, ctx) {
  clearStartupTimer();
  activeStartupTimer = setTimeout(() => {
    activeStartupTimer = null;
    if (!ctx.isCurrent() || ctx.hasStarted()) return;
    if (!ctx.isValid()) {
      ctx.finish({ status: 'canceled' });
      return;
    }
    if (ctx.tryFallback('startup-timeout')) return;
    cancelSynthSafely(synth, `${ctx.logContext} startup-timeout cancel failed`);
    ctx.failWith('timeout', 'startup-timeout');
  }, ctx.attemptStartupMs);
  if (ctx.unrefStartupTimer && typeof activeStartupTimer?.unref === 'function') {
    activeStartupTimer.unref();
  }

  if (ctx.enableWatchdog) {
    activeWatchdogTimer = setTimeout(() => {
      activeWatchdogTimer = null;
      if (!ctx.isCurrent()) return;
      cancelSynthSafely(synth, 'Speech watchdog cancel failed');
      ctx.failWith('timeout', 'playback-timeout');
    }, ctx.watchdogMs);
  }
}

function executeUtteranceAttempt(runCtx, overrideVoice, allowFallback, shouldCancel) {
  if (runCtx.isSettled() || !runCtx.isValid()) {
    runCtx.finish({ status: 'canceled' });
    return;
  }

  const utterance = utteranceFor(runCtx.text, runCtx.roleKey, runCtx.rate, {
    voiceOverride: overrideVoice, pair: runCtx.effectivePair,
  });
  runCtx.setUtterance(utterance);

  let started = false;
  const attemptStartupMs = startupTimeoutForVoice(utterance.voice, runCtx.startupTimeoutMs);
  const watchdogMs = computeWatchdogMs(runCtx.text, utterance.rate, attemptStartupMs);
  const isCurrent = () => runCtx.isCurrentUtterance(utterance);
  const tryFallback = (reasonError) => tryVoiceFallback({
    allowFallback, settled: runCtx.isSettled, isValid: runCtx.isValid, roleKey: runCtx.roleKey,
    utterance, effectivePair: runCtx.effectivePair, logContext: runCtx.logContext, reasonError,
    retryWith: (fallbackVoice) => executeUtteranceAttempt(runCtx, fallbackVoice, false, true),
  });
  const markStarted = () => {
    if (!isCurrent() || started) return;
    started = true;
    clearStartupTimer();
    runCtx.onStart?.(utterance);
  };

  attachUtteranceHandlers(utterance, {
    isCurrent, isValid: runCtx.isValid, markStarted, onEnd: runCtx.onEnd, onBoundary: runCtx.onBoundary,
    finish: runCtx.finish, failWith: runCtx.failWith, silentOnAutoplayBlock: runCtx.silentOnAutoplayBlock, tryFallback,
  });

  const startChunk = () => {
    if (!isCurrent() || !runCtx.isValid()) {
      if (!runCtx.isSettled()) runCtx.finish({ status: 'canceled' });
      return;
    }
    ensureSynthResumed(runCtx.synth);
    scheduleAttemptTimers(runCtx.synth, {
      isCurrent, isValid: runCtx.isValid, hasStarted: () => started, attemptStartupMs,
      unrefStartupTimer: runCtx.unrefStartupTimer, enableWatchdog: runCtx.enableWatchdog,
      watchdogMs, logContext: runCtx.logContext, tryFallback, finish: runCtx.finish, failWith: runCtx.failWith,
    });
    try {
      runCtx.synth.speak(utterance);
    } catch (err) {
      const detail = err?.message || 'speak-threw';
      if (tryFallback(detail)) return;
      runCtx.failWith('error', detail);
    }
  };

  if (shouldCancel) {
    scheduleSpeakWithCancelGuard(runCtx.synth, () => isCurrent() && runCtx.isValid(), startChunk);
  } else {
    startChunk();
  }
}

export function runWebSpeechUtterance({
  text, role = 'target', rate = 1.0, isValid = () => true, pair = null, voiceOverride,
  startupTimeoutMs, needsCancel = false, enableWatchdog = false, unrefStartupTimer = false,
  onBoundary = null, onStart = null, onEnd = null, onError = null, onNotifyError = null,
  silentOnAutoplayBlock = false, logContext = 'Web Speech utterance',
} = {}) {
  return new Promise((resolve) => {
    const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
    if (!synth || !isValid() || !String(text || '').trim()) {
      resolve({ status: 'canceled' });
      return;
    }
    const effectivePair = currentPair(pair);
    const roleKey = resolveSpeakRole(text, role, effectivePair);
    let settled = false;
    let currentUtterance = null;
    const finish = (result) => {
      if (settled) return;
      settled = true;
      clearActiveTimers();
      if (activeWebFinish === finish) activeWebFinish = null;
      if (activeUtterance === currentUtterance) activeUtterance = null;
      detachUtteranceHandlers(currentUtterance);
      resolve(result);
    };
    activeWebFinish = finish;
    const failWith = (status, detail, { suppressNotify = false } = {}) => {
      const msg = formatSpeechErrorMessage(detail);
      if (!suppressNotify) onNotifyError?.(msg, detail);
      onError?.(detail, msg);
      finish({ status, error: detail });
    };
    const runCtx = {
      synth, text, roleKey, rate, isValid, effectivePair, startupTimeoutMs, enableWatchdog,
      unrefStartupTimer, onBoundary, onStart, onEnd, silentOnAutoplayBlock, logContext, finish, failWith,
      isSettled: () => settled,
      setUtterance: (u) => { currentUtterance = u; activeUtterance = u; },
      isCurrentUtterance: (u) => u === currentUtterance && !settled,
    };
    executeUtteranceAttempt(runCtx, voiceOverride, true, needsCancel);
  });
}

export function speakChunkWebSpeech(
  chunkText, role, rateMultiplier, isTokenValid,
  { onBoundary, needsCancel = false, startupTimeoutMs, pair } = {},
) {
  return runWebSpeechUtterance({
    text: chunkText, role, rate: rateMultiplier, isValid: isTokenValid, pair,
    startupTimeoutMs, needsCancel, enableWatchdog: true, onBoundary,
    logContext: 'Web Speech utterance',
  });
}

export function speakViaWebSpeech(
  cleaned, role, rate, isValid,
  {
    startupTimeoutMs, voiceOverride, pair, onStart = null, onEnd = null,
    onError = null, onNotifyError = null, onMissingVoice = null, silentOnAutoplayBlock = false,
  } = {},
) {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  if (!synth) {
    const msg = 'This browser has no speech synthesis';
    onNotifyError?.(msg, 'unsupported');
    onError?.('unsupported', msg);
    return;
  }

  const effectivePair = currentPair(pair);
  const roleKey = resolveSpeakRole(cleaned, role, effectivePair);

  // Pick voices synchronously and speak immediately within the user gesture
  // call stack (never defer behind ensureVoicesLoaded, which breaks Chromium/
  // Safari user activation). If getVoices() is empty, defer missing-voice
  // warnings until ensureVoicesLoaded() resolves.
  pickVoice(effectivePair);
  if (!isValid()) return;

  runWebSpeechUtterance({
    text: cleaned, role: roleKey, rate, isValid, pair: effectivePair,
    voiceOverride, startupTimeoutMs, needsCancel: true, enableWatchdog: false,
    unrefStartupTimer: true, onStart, onEnd, onError, onNotifyError,
    silentOnAutoplayBlock, logContext: 'Web Speech snippet',
  });

  if (voiceOverride === undefined && roleKey === 'target') {
    scheduleMissingVoiceWarning(effectivePair, synth, { onMissingVoice });
  }
}

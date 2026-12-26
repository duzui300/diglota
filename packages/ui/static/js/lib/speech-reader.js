/**
 * Sentence-by-sentence read-along playback, run segmentation, and prose
 * highlighting backed by speech-engine.js and state.js:store.
 */

import { announce, extractPlainText, toast } from './dom.js';
import { logWarn } from './diag.js';
import { isNonSpacedRole, isWordSpaced, targetName } from './language.js';
import { store } from './state.js';
import {
  RATE_STEPS,
  abortTtsController,
  bumpSpeakSeq,
  cancelActiveSpeech,
  chunkTextForSpeech,
  clearPrefetchCache,
  closestRateStep,
  fetchTtsAudioUrl,
  formatSpeechErrorMessage,
  getFallbackWarned,
  getSpeakSeq,
  getSpeechPair,
  getTtsConfig,
  hasActiveAudio,
  hasCachedTtsAudio,
  hasSuspendedAudio,
  isAbortError,
  isNeuralRoleSupported,
  markFallbackWarned,
  pickVoice,
  playAudioUrl,
  resetMissingVoiceWarned,
  resolveSpeakRole,
  resumeActiveAudio,
  scheduleMissingVoiceWarning,
  setActiveAudioRate,
  speakChunkWebSpeech,
  speakViaWebSpeech,
  suspendActiveAudio,
  updateTtsConfig,
  useNeuralTts,
} from './speech-engine.js';

const PUNCT_ONLY_RE = /^[\p{P}\p{S}\s]+$/u;
const CLOSING_PUNCT_RE = /^[.,!?;:)\]}”’»。、！？）」』】）…]+/;
const OPENING_PUNCT_RE = /[([{“‘«（「『【（¡¿]$/;

const DEFAULT_READER_PRESENTER = Object.freeze({
  getSentences: () => [],
  scrollSentenceIntoView: () => {},
  highlightSentence: () => {},
  setSentencePaused: () => {},
  highlightRun: () => {},
  highlightWord: () => {},
  clearWordHighlight: () => {},
  clearRunAndWordHighlights: () => {},
});

let readerPresenter = DEFAULT_READER_PRESENTER;
let onPlayerUiSync = null;
let onPlayerVoicesSync = null;

export function registerReaderPresenter(presenter = null) {
  readerPresenter = (presenter && typeof presenter === 'object')
    ? { ...DEFAULT_READER_PRESENTER, ...presenter }
    : DEFAULT_READER_PRESENTER;
}

export function registerPlayerHooks({ onUiSync = null, onVoicesSync = null } = {}) {
  if (typeof onUiSync === 'function') onPlayerUiSync = onUiSync;
  if (typeof onVoicesSync === 'function') onPlayerVoicesSync = onVoicesSync;
}

function notifyPlayerUi() {
  onPlayerUiSync?.();
}

function notifyPlayerVoices() {
  onPlayerVoicesSync?.();
}

function readStoredRate() {
  const parsed = store.get('readRate', null);
  return parsed === null ? 1.0 : closestRateStep(parsed);
}

function readStoredTargetOnly() {
  const saved = store.get('readTargetOnly', null);
  if (saved !== null) return saved === true;
  return store.get('readingMode', null) === 'target';
}

export const reader = {
  state: 'idle',
  get active() { return this.state === 'playing'; },
  set active(value) { this.state = value ? 'playing' : 'idle'; },
  get loading() { return this.state === 'loading'; },
  get paused() { return this.state === 'paused'; },
  token: 0,
  node: null,
  index: -1,
  runIndex: 0,
  total: 0,
  rate: readStoredRate(),
  targetOnly: readStoredTargetOnly(),
};

export function syncTtsConfig(config) {
  const { config: nextConfig, providerChanged, configChanged } = updateTtsConfig(config);
  notifyPlayerVoices();
  if (configChanged && hasSuspendedAudio()) {
    cancelActiveSpeech();
  }
  if (providerChanged && (reader.state === 'playing' || reader.state === 'loading') && reader.node) {
    readAloud(reader.node, { startRun: reader.runIndex });
  }
  return nextConfig;
}

export function refreshVoices() {
  resetMissingVoiceWarned();
  const picked = pickVoice();
  notifyPlayerVoices();
  return picked;
}

function clearRunAndWordHighlights() {
  readerPresenter.clearRunAndWordHighlights();
}

function highlightRun(run) {
  readerPresenter.highlightRun(run);
}

function buildWordRanges(run) {
  if (!run || !Array.isArray(run.nodes) || !run.text) return [];
  const wordEls = [];
  for (const node of run.nodes) {
    if (!node) continue;
    if (node.classList?.contains('w')) {
      wordEls.push(node);
    } else if (typeof node.querySelectorAll === 'function') {
      node.querySelectorAll('.w').forEach((el) => wordEls.push(el));
    }
  }
  if (!wordEls.length) return [];
  const ranges = [];
  let cursor = 0;
  for (const el of wordEls) {
    const label = extractPlainText(el);
    if (!label) continue;
    const idx = run.text.indexOf(label, cursor);
    if (idx >= 0) {
      ranges.push({ el, start: idx, end: idx + label.length });
      cursor = idx + label.length;
    }
  }
  return ranges;
}

function highlightWordAt(wordRanges, charIndex) {
  if (!wordRanges || !wordRanges.length || typeof charIndex !== 'number') return;
  let hit = null;
  for (const item of wordRanges) {
    if (charIndex >= item.start && charIndex < item.end) {
      hit = item.el;
      break;
    }
    if (charIndex < item.start) {
      if (item.start - charIndex <= 2) hit = item.el;
      break;
    }
  }
  readerPresenter.highlightWord(hit);
}

function highlight(node, { paused = false } = {}) {
  const prevNode = reader.node;
  if (!node || paused) {
    clearRunAndWordHighlights();
  }
  reader.node = node;
  readerPresenter.highlightSentence(prevNode, node, { paused });
}

function joinRunText(existing, addition, role) {
  if (!existing) return addition;
  if (!addition) return existing;
  const pair = getSpeechPair();
  const nonSpaced = !isWordSpaced(role, pair) || isNonSpacedRole(role, `${existing}${addition}`, pair);
  if (nonSpaced) return `${existing}${addition}`;
  if (CLOSING_PUNCT_RE.test(addition) || OPENING_PUNCT_RE.test(existing)) {
    return `${existing}${addition}`;
  }
  return `${existing} ${addition}`;
}

/* Join adjacent same-language spans cleanly: no ASCII spaces in non-spaced scripts,
 * merge punctuation-only spans into adjacent runs, and skip standalone punctuation. */
export function sentenceRuns(sentence, { targetOnly = false } = {}) {
  const runs = [];
  let pendingLeadingText = '';
  let pendingLeadingNodes = [];

  const children = sentence && sentence.children ? Array.from(sentence.children) : [];
  for (const child of children) {
    if (
      child.classList?.contains('gloss')
      || child.classList?.contains('sent-play')
      || child.classList?.contains('reading-aid')
      || child.classList?.contains('ipa-cue')
    ) continue;

    const role = child.classList?.contains('es') ? 'target' : 'base';
    if (targetOnly && role !== 'target') continue;

    const text = extractPlainText(child);
    if (!text) continue;

    if (PUNCT_ONLY_RE.test(text)) {
      const last = runs[runs.length - 1];
      if (last) {
        last.text = joinRunText(last.text, text, last.role);
        last.nodes.push(child);
      } else {
        pendingLeadingText = pendingLeadingText ? `${pendingLeadingText}${text}` : text;
        pendingLeadingNodes.push(child);
      }
      continue;
    }

    let piece = text;
    const nodes = [child];
    if (pendingLeadingText) {
      piece = joinRunText(pendingLeadingText, piece, role);
      nodes.unshift(...pendingLeadingNodes);
      pendingLeadingText = '';
      pendingLeadingNodes = [];
    }

    const last = runs[runs.length - 1];
    if (last && last.role === role) {
      last.text = joinRunText(last.text, piece, role);
      last.nodes.push(...nodes);
    } else {
      runs.push({ role, text: piece, nodes });
    }
  }

  return runs.filter((run) => run.text && !PUNCT_ONLY_RE.test(run.text));
}

function warnNeuralFallbackOnce(err) {
  if (!getFallbackWarned()) {
    markFallbackWarned();
    toast(`Neural TTS unavailable (${err.message}); using browser voice.`);
  }
}

async function speakWithFallback({
  text,
  role = 'target',
  rate = reader.rate,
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
    if (cancelBeforeNeural) cancelActiveSpeech();
    try {
      const url = await fetchTtsAudioUrl(text, role, rate, { slot, pair: effectivePair });
      if (!isValid()) return { status: 'canceled' };
      if (typeof onAudioReady === 'function') {
        try { onAudioReady(); } catch (err) { logWarn('speech', 'TTS onAudioReady hook failed', err); }
      }
      const res = await playAudioUrl(url, isValid, {
        role,
        rateMultiplier: rate,
        pair: effectivePair,
        onProgress,
      });
      if (!isValid() || !res || res.status === 'canceled') return { status: 'canceled' };
      if (res.status === 'ok' || res.status === 'autoplay-blocked') return res;
      throw new Error(res.error || 'audio playback error');
    } catch (err) {
      if (!isValid() || isAbortError(err)) return { status: 'canceled' };
      warnNeuralFallbackOnce(err);
    }
  }

  if (typeof onFallbackToWebSpeech === 'function') {
    try { onFallbackToWebSpeech(); } catch (err) { logWarn('speech', 'TTS fallback hook failed', err); }
  }

  if (!useChunkedWebSpeech) {
    speakViaWebSpeech(text, role, rate, isValid, { ...(webSpeechOpts || {}), pair: effectivePair });
    return { status: 'ok' };
  }

  const chunks = chunkTextForSpeech(text, { role });
  for (let c = 0; c < chunks.length; c += 1) {
    if (!isValid()) return { status: 'canceled' };
    const chunk = chunks[c];
    const res = await speakChunkWebSpeech(chunk.text, role, rate, isValid, {
      needsCancel: needsCancel && c === 0,
      pair: effectivePair,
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

async function speakRunAsync(
  run,
  token,
  { needsCancel = false, onAudioReady = null, onFallbackToWebSpeech = null } = {},
) {
  const text = String(run?.text || '').trim();
  if (!text || reader.token !== token) return { status: 'canceled' };
  const role = run.role || 'target';
  const wordRanges = buildWordRanges(run);

  return speakWithFallback({
    text,
    role,
    rate: reader.rate,
    slot: 'active',
    isValid: () => reader.token === token,
    allowNeural: true,
    needsCancel,
    onAudioReady,
    onFallbackToWebSpeech,
    onProgress: (currentTime, duration, wordTimings) => {
      if (!wordRanges.length || reader.token !== token || reader.state !== 'playing') return;
      if (Array.isArray(wordTimings) && wordTimings.length) {
        const match = wordTimings.find((w) => currentTime >= w.start && currentTime < w.end);
        if (match && typeof match.charIndex === 'number') {
          highlightWordAt(wordRanges, match.charIndex);
          return;
        }
      }
      if (!Number.isFinite(duration) || duration <= 0 || !Number.isFinite(currentTime)) return;
      const ratio = Math.max(0, Math.min(0.9999, currentTime / duration));
      const charOffset = Math.min(
        Math.max(0, run.text.length - 1),
        Math.floor(ratio * run.text.length),
      );
      highlightWordAt(wordRanges, charOffset);
    },
    onBoundary: (charOffset) => highlightWordAt(wordRanges, charOffset),
    useChunkedWebSpeech: true,
  });
}

function prefetchNextRun(sentences, sentIndex, runIndex, runs) {
  if (!useNeuralTts()) return;
  let nextRun = null;
  if (runIndex + 1 < runs.length) {
    nextRun = runs[runIndex + 1];
  } else {
    for (let j = sentIndex + 1; j < sentences.length; j += 1) {
      const nextRuns = sentenceRuns(sentences[j], { targetOnly: reader.targetOnly });
      if (nextRuns.length) {
        nextRun = nextRuns[0];
        break;
      }
    }
  }
  if (nextRun && nextRun.text && isNeuralRoleSupported(nextRun.role)) {
    fetchTtsAudioUrl(nextRun.text, nextRun.role, reader.rate, { slot: 'prefetch' }).catch((err) => {
      if (isAbortError(err)) return { status: 'canceled' };
      logWarn('speech', 'TTS prefetch failed', err);
      return null;
    });
  } else {
    abortTtsController('prefetch');
  }
}

export function handlePageUnload() {
  reader.token += 1;
  bumpSpeakSeq();
  reader.state = 'idle';
  reader.index = -1;
  reader.runIndex = 0;
  reader.total = 0;
  cancelActiveSpeech();
  clearPrefetchCache();
}

export function pauseReading({ announceStatus = true } = {}) {
  if (reader.state !== 'playing' && reader.state !== 'loading') return;
  const wasLoading = reader.state === 'loading';
  reader.state = 'paused';
  const pauseMessage = reader.total > 0 && reader.index >= 0
    ? `Read aloud paused at sentence ${reader.index + 1} of ${reader.total}.`
    : 'Read aloud paused.';
  if (!wasLoading && useNeuralTts() && hasActiveAudio() && suspendActiveAudio()) {
    readerPresenter.clearWordHighlight();
    if (reader.node) {
      readerPresenter.setSentencePaused(reader.node, true);
    }
    notifyPlayerUi();
    if (announceStatus) announce(pauseMessage);
    return;
  }
  reader.token += 1;
  bumpSpeakSeq();
  cancelActiveSpeech();
  if (reader.node) highlight(reader.node, { paused: true });
  notifyPlayerUi();
  if (announceStatus) announce(pauseMessage);
}

export function resumeReading() {
  if (reader.state === 'playing' || reader.state === 'loading') return;
  const sentences = readerPresenter.getSentences();
  if (!sentences.length) { toast('Nothing to read here'); return; }
  const target = reader.node && sentences.includes(reader.node) ? reader.node : sentences[0];
  const startRun = target === reader.node ? reader.runIndex : 0;

  if (reader.state === 'paused' && target === reader.node && hasSuspendedAudio()) {
    reader.state = 'playing';
    if (reader.node) {
      readerPresenter.setSentencePaused(reader.node, false);
    }
    notifyPlayerUi();
    resumeActiveAudio(reader.rate).then((ok) => {
      if (!ok && reader.state === 'playing') {
        readAloud(target, { startRun });
      }
    });
    return;
  }

  readAloud(target, { startRun });
}

function scrollSentenceIntoView(sentence) {
  readerPresenter.scrollSentenceIntoView(sentence);
}

export function cancelSpeech() {
  if (reader.state !== 'idle') {
    stopReading({ announceStatus: false });
    return;
  }
  bumpSpeakSeq();
  cancelActiveSpeech();
}

export function stopReading({ announceStatus = true } = {}) {
  const wasActive = reader.state !== 'idle';
  reader.state = 'idle';
  reader.token += 1;
  bumpSpeakSeq();
  reader.index = -1;
  reader.runIndex = 0;
  reader.total = 0;
  cancelActiveSpeech();
  highlight(null);
  notifyPlayerUi();
  if (wasActive && announceStatus) announce('Read aloud stopped.');
}

export function stepReading(delta) {
  const sentences = readerPresenter.getSentences();
  if (!sentences.length) return;
  const current = reader.node ? sentences.indexOf(reader.node) : 0;
  const base = current >= 0 ? current : 0;
  const next = Math.max(0, Math.min(sentences.length - 1, base + delta));
  const sentence = sentences[next];
  reader.index = next;
  reader.runIndex = 0;
  reader.total = sentences.length;

  if (reader.state === 'paused') {
    if (hasSuspendedAudio()) {
      reader.token += 1;
      cancelActiveSpeech();
    }
    highlight(sentence, { paused: true });
    scrollSentenceIntoView(sentence);
    notifyPlayerUi();
    announce(`Sentence ${next + 1} of ${sentences.length}.`);
    return;
  }
  readAloud(sentence, { startRun: 0 });
}

export function stepReadRate(delta) {
  const idx = RATE_STEPS.indexOf(reader.rate);
  const current = idx >= 0 ? idx : RATE_STEPS.indexOf(1.0);
  const nextIdx = Math.max(0, Math.min(RATE_STEPS.length - 1, current + delta));
  if (nextIdx === current) return reader.rate;
  reader.rate = RATE_STEPS[nextIdx];
  store.set('readRate', reader.rate);
  if (useNeuralTts()) {
    setActiveAudioRate(reader.rate);
    notifyPlayerUi();
    return reader.rate;
  }
  clearPrefetchCache();
  notifyPlayerUi();
  if (reader.state === 'playing' && reader.node) {
    readAloud(reader.node, { startRun: reader.runIndex });
  }
  return reader.rate;
}

export function cycleReadRate() {
  const idx = RATE_STEPS.indexOf(reader.rate);
  reader.rate = RATE_STEPS[(idx + 1) % RATE_STEPS.length];
  store.set('readRate', reader.rate);
  if (useNeuralTts()) {
    setActiveAudioRate(reader.rate);
    notifyPlayerUi();
    return;
  }
  clearPrefetchCache();
  notifyPlayerUi();
  if (reader.state === 'playing' && reader.node) {
    readAloud(reader.node, { startRun: reader.runIndex });
  }
}

export function setReadTargetOnly(value) {
  const next = Boolean(value);
  if (next === reader.targetOnly) return;
  reader.targetOnly = next;
  store.set('readTargetOnly', reader.targetOnly);
  if (hasSuspendedAudio()) {
    reader.token += 1;
    cancelActiveSpeech();
  }
  notifyPlayerUi();
  if (reader.state === 'playing' && reader.node) {
    readAloud(reader.node, { startRun: reader.runIndex });
  }
}

export function toggleReadTargetOnly() {
  setReadTargetOnly(!reader.targetOnly);
}

export async function readAloud(fromNode, { startRun = 0 } = {}) {
  const sentences = readerPresenter.getSentences();
  if (!sentences.length) { toast('Nothing to read here'); return; }

  const neural = useNeuralTts();
  if (!neural && (typeof window === 'undefined' || !window.speechSynthesis)) {
    toast('This browser has no speech synthesis', 'err');
    return;
  }

  reader.token += 1;
  bumpSpeakSeq();
  const myToken = reader.token;
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  const hadActiveSynth = Boolean(synth && (synth.speaking || synth.pending));
  cancelActiveSpeech({ synth: false, audio: true });

  const start = fromNode ? Math.max(sentences.indexOf(fromNode), 0) : 0;
  reader.total = sentences.length;
  reader.index = start;
  reader.runIndex = Math.max(0, Number(startRun) || 0);

  const isBrowserNeural = getTtsConfig().provider === 'browser_neural';
  const firstRuns = sentenceRuns(sentences[start], { targetOnly: reader.targetOnly });
  const firstRunIdx = Math.min(Math.max(0, reader.runIndex), Math.max(0, firstRuns.length - 1));
  const firstRun = firstRuns[firstRunIdx] || null;
  const initialNeedsLoad = Boolean(
    isBrowserNeural
    && firstRun
    && isNeuralRoleSupported(firstRun.role)
    && !hasCachedTtsAudio(firstRun.text, firstRun.role, reader.rate),
  );
  reader.state = initialNeedsLoad ? 'loading' : 'playing';
  notifyPlayerUi();
  let announcedLoading = false;
  if (initialNeedsLoad) {
    announcedLoading = true;
    announce('Loading neural voice.');
  }

  if (!neural) {
    // Pick voices synchronously and start speaking within the user gesture call
    // stack. If getVoices() is empty, defer missing-voice warnings until
    // ensureVoicesLoaded() resolves.
    scheduleMissingVoiceWarning(getSpeechPair(), synth);
  }

  let spokeAnyRun = false;
  let needsCancel = hadActiveSynth;

  for (let i = start; i < sentences.length; i += 1) {
    if ((reader.state !== 'playing' && reader.state !== 'loading') || reader.token !== myToken) return;
    const sentence = sentences[i];
    const runs = sentenceRuns(sentence, { targetOnly: reader.targetOnly });
    if (!runs.length) continue;

    reader.index = i;
    const initialRun = i === start
      ? Math.min(Math.max(0, reader.runIndex), runs.length - 1)
      : 0;
    reader.runIndex = initialRun;

    highlight(sentence, { paused: false });
    notifyPlayerUi();
    scrollSentenceIntoView(sentence);

    for (let r = initialRun; r < runs.length; r += 1) {
      if (reader.token !== myToken || (reader.state !== 'playing' && reader.state !== 'loading')) return;
      reader.runIndex = r;
      const run = runs[r];
      highlightRun(run);
      spokeAnyRun = true;

      const runUsesNeural = isNeuralRoleSupported(run.role);
      const runNeedsLoad = isBrowserNeural && runUsesNeural && !hasCachedTtsAudio(run.text, run.role, reader.rate);
      if (runNeedsLoad && reader.state !== 'loading') {
        reader.state = 'loading';
        notifyPlayerUi();
        if (!announcedLoading) {
          announcedLoading = true;
          announce('Loading neural voice.');
        }
      } else if (!runNeedsLoad && reader.state === 'loading') {
        reader.state = 'playing';
        notifyPlayerUi();
      }

      const deferPrefetch = isBrowserNeural;
      const transitionToPlaying = () => {
        if (reader.token !== myToken) return;
        if (reader.state === 'loading') {
          reader.state = 'playing';
          notifyPlayerUi();
        }
      };
      const speakPromise = speakRunAsync(run, myToken, {
        needsCancel,
        onAudioReady: () => {
          transitionToPlaying();
          if (deferPrefetch && reader.token === myToken && reader.state === 'playing') {
            prefetchNextRun(sentences, i, r, runs);
          }
        },
        onFallbackToWebSpeech: transitionToPlaying,
      });
      if (!deferPrefetch) {
        prefetchNextRun(sentences, i, r, runs);
      }
      const result = await speakPromise;
      needsCancel = false;
      if (reader.token !== myToken) return;

      if (result.status === 'autoplay-blocked') {
        reader.state = 'paused';
        highlight(sentence, { paused: true });
        notifyPlayerUi();
        const msg = formatSpeechErrorMessage('not-allowed');
        toast(msg, 'err');
        announce(msg);
        return;
      }

      if (result.status === 'error' || result.status === 'timeout') {
        reader.state = 'paused';
        highlight(sentence, { paused: true });
        notifyPlayerUi();
        const detail = result.status === 'timeout'
          ? (result.error || 'startup-timeout')
          : (result.error || 'synthesis-failed');
        toast(`${formatSpeechErrorMessage(detail)} Playback paused.`, 'err');
        return;
      }
      if (result.status === 'canceled') return;
    }

    clearRunAndWordHighlights();
    reader.runIndex = 0;
    if (reader.token !== myToken) return;
    await new Promise((resolve) => setTimeout(resolve, 120));
  }

  if (reader.token !== myToken) return;
  if (!spokeAnyRun && reader.targetOnly) {
    toast(`No ${targetName(getSpeechPair())} phrases to read here`);
  }
  stopReading({ announceStatus: false });
}

export function toggleReading() {
  if (reader.state === 'loading') stopReading();
  else if (reader.state === 'playing') pauseReading();
  else if (reader.state === 'paused') resumeReading();
  else readAloud(reader.node || null, { startRun: reader.runIndex });
}

function prepareSnippetPlayback() {
  if (reader.state === 'playing' || reader.state === 'loading') {
    pauseReading({ announceStatus: false });
  }
  if (hasSuspendedAudio()) {
    reader.token += 1;
    cancelActiveSpeech();
    if (reader.node) highlight(reader.node, { paused: true });
  }
}

export function speak(text, roleOrOptions = 'target') {
  const cleaned = String(text ?? '').trim();
  if (!cleaned) return;

  const opts = typeof roleOrOptions === 'string'
    ? { role: roleOrOptions }
    : (roleOrOptions && typeof roleOrOptions === 'object' ? roleOrOptions : {});
  const pair = opts.pair || getSpeechPair();
  const role = resolveSpeakRole(cleaned, opts.role || 'target', pair);
  const rate = Number.isFinite(Number(opts.rate)) ? Number(opts.rate) : reader.rate;

  prepareSnippetPlayback();

  const mySeq = bumpSpeakSeq();
  const isValid = () => getSpeakSeq() === mySeq;

  const webSpeechOpts = {
    voiceOverride: opts.voiceOverride,
    pair,
    onStart: opts.onStart,
    onEnd: opts.onEnd,
    onError: opts.onError,
    startupTimeoutMs: opts.startupTimeoutMs,
    silentOnAutoplayBlock: Boolean(opts.silentOnAutoplayBlock),
  };

  const allowNeural = opts.provider !== 'browser' && isNeuralRoleSupported(role, pair);
  if (allowNeural) {
    speakWithFallback({
      text: cleaned,
      role,
      rate,
      pair,
      slot: 'snippet',
      isValid,
      allowNeural: true,
      cancelBeforeNeural: true,
      webSpeechOpts,
      useChunkedWebSpeech: false,
    }).then((res) => {
      if (!isValid() || !res || res.status !== 'autoplay-blocked') return;
      if (!opts.silentOnAutoplayBlock) {
        const msg = formatSpeechErrorMessage('not-allowed');
        toast(msg, 'err');
        opts.onError?.('not-allowed', msg);
      }
    });
    return;
  }

  speakViaWebSpeech(cleaned, role, rate, isValid, webSpeechOpts);
}

function normalizeBilingualRuns(runs) {
  if (!Array.isArray(runs) || !runs.length) return [];
  const out = [];
  for (const item of runs) {
    if (!item || typeof item !== 'object') continue;
    const role = item.role === 'base' ? 'base' : item.role === 'target' ? 'target' : null;
    const text = String(item.text || '').trim();
    if (!role || !text || PUNCT_ONLY_RE.test(text)) continue;
    const last = out[out.length - 1];
    if (last && last.role === role) {
      last.text = joinRunText(last.text, text, role);
    } else {
      out.push({ role, text });
    }
  }
  return out;
}

function inferBilingualRuns(text, { term = '', pair = null } = {}) {
  const cleaned = String(text ?? '').trim();
  if (!cleaned) return [];
  const effectivePair = pair || getSpeechPair();
  const baseScript = effectivePair?.base?.script || 'latin';
  const targetScript = effectivePair?.target?.script || 'latin';

  // If scripts differ, split on script boundaries using whitespace/punctuation-aware segments.
  if (baseScript !== targetScript) {
    const tokens = cleaned.match(/[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\p{Script=Cyrillic}\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Greek}]+|[^\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\p{Script=Cyrillic}\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Greek}]+/gu) || [cleaned];
    const runs = [];
    for (const part of tokens) {
      const trimmed = part.trim();
      if (!trimmed) continue;
      if (PUNCT_ONLY_RE.test(trimmed)) {
        const last = runs[runs.length - 1];
        if (last) last.text = joinRunText(last.text, trimmed, last.role);
        continue;
      }
      const role = resolveSpeakRole(trimmed, 'auto', effectivePair);
      const last = runs[runs.length - 1];
      if (last && last.role === role) {
        last.text = joinRunText(last.text, trimmed, role);
      } else {
        runs.push({ role, text: trimmed });
      }
    }
    if (runs.length) return runs;
  }

  // Same-script fallback: if the saved term appears in the sentence, speak surrounding text in base voice
  // when the sentence is longer than the term, and the term itself in target voice.
  const cleanTerm = String(term || '').trim();
  if (cleanTerm) {
    const lowerText = cleaned.toLowerCase();
    const lowerTerm = cleanTerm.toLowerCase();
    const idx = lowerText.indexOf(lowerTerm);
    if (idx >= 0 && cleanTerm.length < cleaned.length) {
      const runs = [];
      const before = cleaned.slice(0, idx).trim();
      const matched = cleaned.slice(idx, idx + cleanTerm.length).trim();
      const after = cleaned.slice(idx + cleanTerm.length).trim();
      if (before && !PUNCT_ONLY_RE.test(before)) runs.push({ role: 'base', text: before });
      if (matched) runs.push({ role: 'target', text: matched });
      if (after && !PUNCT_ONLY_RE.test(after)) runs.push({ role: 'base', text: after });
      if (runs.length) return runs;
    }
  }

  return [{ role: resolveSpeakRole(cleaned, 'target', effectivePair), text: cleaned }];
}

function normalizeSpeechCompareText(value) {
  return String(value ?? '')
    .normalize('NFKC')
    .replace(/[\p{P}\p{S}\s]+/gu, '')
    .toLowerCase();
}

function runsMatchText(normalizedRuns, text) {
  if (!normalizedRuns.length) return false;
  const targetNorm = normalizeSpeechCompareText(text);
  if (!targetNorm) return true;
  const runsNorm = normalizeSpeechCompareText(normalizedRuns.map((run) => run.text).join(''));
  return Boolean(runsNorm) && runsNorm === targetNorm;
}

export async function speakBilingualText(
  text,
  {
    runs = null,
    term = '',
    pair = null,
    rate = null,
    provider = null,
    silentOnAutoplayBlock = false,
  } = {},
) {
  const cleaned = String(text ?? '').trim();
  const effectivePair = pair || getSpeechPair();
  const normalizedRuns = normalizeBilingualRuns(runs);
  const plan = runsMatchText(normalizedRuns, cleaned)
    ? normalizedRuns
    : inferBilingualRuns(cleaned, { term, pair: effectivePair });
  if (!plan.length) return;

  const effectiveRate = Number.isFinite(Number(rate)) ? Number(rate) : reader.rate;

  prepareSnippetPlayback();

  const mySeq = bumpSpeakSeq();
  const isValid = () => getSpeakSeq() === mySeq;
  cancelActiveSpeech();

  for (let i = 0; i < plan.length; i += 1) {
    if (!isValid()) return;
    const run = plan[i];
    const role = run.role === 'base' ? 'base' : 'target';
    const res = await speakWithFallback({
      text: run.text,
      role,
      rate: effectiveRate,
      pair: effectivePair,
      slot: 'snippet',
      isValid,
      allowNeural: provider !== 'browser',
      needsCancel: i === 0,
      useChunkedWebSpeech: true,
    });
    if (!isValid() || res.status === 'canceled') return;
    if (res.status === 'autoplay-blocked') {
      if (!silentOnAutoplayBlock) {
        toast(formatSpeechErrorMessage('not-allowed'), 'err');
      }
      return;
    }
    if (res.status === 'error' || res.status === 'timeout') {
      const detail = res.error || (res.status === 'timeout' ? 'startup-timeout' : 'synthesis-failed');
      if (!(silentOnAutoplayBlock && detail === 'not-allowed')) {
        toast(formatSpeechErrorMessage(detail), 'err');
      }
      return;
    }
  }
}

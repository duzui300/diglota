/**
 * Sentence-by-sentence read-along state machine backed by speech-engine.js,
 * speech-transport.js, speech-presenter.js, and state.js:store.
 */

import { announce } from './dom.js';
import { targetName } from './language.js';
import { store } from './state.js';
import { toast } from './toast.js';
import * as engine from './speech-engine.js';
import { prefetchRunAudio, speakRunWithWordTracking } from './speech-transport.js';
import { DEFAULT_READER_PRESENTER, sentenceRuns } from './speech-presenter.js';
import { registerSnippetHooks, speak, speakBilingualText } from './speech-bilingual.js';

export { sentenceRuns, speak, speakBilingualText };

let readerPresenter = DEFAULT_READER_PRESENTER, onPlayerUiSync = null, onPlayerVoicesSync = null, activeRunUsingWebSpeech = false;

export const registerReaderPresenter = (presenter = null) => {
  readerPresenter = (presenter && typeof presenter === 'object')
    ? { ...DEFAULT_READER_PRESENTER, ...presenter } : DEFAULT_READER_PRESENTER;
};

export function registerPlayerHooks({ onUiSync = null, onVoicesSync = null } = {}) {
  if (typeof onUiSync === 'function') onPlayerUiSync = onUiSync;
  if (typeof onVoicesSync === 'function') onPlayerVoicesSync = onVoicesSync;
}

const notifyPlayerUi = () => { onPlayerUiSync?.(); };
const notifyPlayerVoices = () => { onPlayerVoicesSync?.(); };
const readStoredRate = () => { const p = store.get('readRate', null); return p === null ? 1.0 : engine.closestRateStep(p); };
const readStoredTargetOnly = () => { const s = store.get('readTargetOnly', null); return s !== null ? s === true : store.get('readingMode', null) === 'target'; };

export const reader = {
  state: 'idle',
  get active() { return this.state === 'playing'; },
  set active(value) { this.state = value ? 'playing' : 'idle'; },
  get loading() { return this.state === 'loading'; },
  get paused() { return this.state === 'paused'; },
  get open() { return this.state !== 'idle'; },
  get engaged() { return this.state === 'playing' || this.state === 'loading'; },
  token: 0, node: null, index: -1, runIndex: 0, total: 0,
  rate: readStoredRate(),
  targetOnly: readStoredTargetOnly(),
};

export const isReaderOpen = (r = reader) => Boolean(r && (typeof r.open === 'boolean'
  ? r.open : (typeof r.state === 'string' ? r.state !== 'idle' : (r.active || r.loading || r.paused))));

export const isReaderEngaged = (r = reader) => Boolean(r && (typeof r.engaged === 'boolean'
  ? r.engaged : (typeof r.state === 'string' ? (r.state === 'playing' || r.state === 'loading') : (r.active || r.loading))));

function cancelSuspendedAudio() {
  if (!engine.hasSuspendedAudio()) return false;
  reader.token += 1;
  engine.cancelActiveSpeech();
  return true;
}

const restartIfEngaged = () => { if (reader.engaged && reader.node) readAloud(reader.node, { startRun: reader.runIndex }); };

export function syncTtsConfig(config) {
  const { config: nextConfig, configChanged } = engine.updateTtsConfig(config);
  notifyPlayerVoices();
  if (configChanged && engine.hasSuspendedAudio()) engine.cancelActiveSpeech();
  if (configChanged) restartIfEngaged();
  return nextConfig;
}

export function refreshVoices() {
  engine.resetMissingVoiceWarned();
  const picked = engine.pickVoice();
  notifyPlayerVoices();
  return picked;
}

function highlight(node, { paused = false } = {}) {
  const prevNode = reader.node;
  if (!node || paused) readerPresenter.clearRunAndWordHighlights();
  reader.node = node;
  readerPresenter.highlightSentence(prevNode, node, { paused });
}

function prefetchNextRun(sentences, sentIndex, runIndex, runs) {
  if (!engine.useNeuralTts()) return;
  let nextRun = runIndex + 1 < runs.length ? runs[runIndex + 1] : null;
  for (let j = sentIndex + 1; !nextRun && j < sentences.length; j += 1) {
    const nextRuns = readerPresenter.getSentenceRuns(sentences[j], { targetOnly: reader.targetOnly });
    if (nextRuns.length) nextRun = nextRuns[0];
  }
  prefetchRunAudio(nextRun, reader.rate);
}

function resetReaderState() {
  activeRunUsingWebSpeech = false;
  Object.assign(reader, { state: 'idle', index: -1, runIndex: 0, total: 0 });
  reader.token += 1; engine.bumpSpeakSeq(); engine.cancelActiveSpeech();
}

export function handlePageUnload() { resetReaderState(); engine.clearPrefetchCache(); }

export function pauseReading({ announceStatus = true } = {}) {
  if (!reader.engaged) return;
  const wasLoading = reader.state === 'loading';
  activeRunUsingWebSpeech = false; reader.state = 'paused';
  const pauseMessage = reader.total > 0 && reader.index >= 0
    ? `Read aloud paused at sentence ${reader.index + 1} of ${reader.total}.`
    : 'Read aloud paused.';
  if (!wasLoading && engine.useNeuralTts() && engine.hasActiveAudio() && engine.suspendActiveAudio()) {
    readerPresenter.clearWordHighlight();
    if (reader.node) readerPresenter.setSentencePaused(reader.node, true);
  } else {
    reader.token += 1;
    engine.bumpSpeakSeq();
    engine.cancelActiveSpeech();
    if (reader.node) highlight(reader.node, { paused: true });
  }
  notifyPlayerUi();
  if (announceStatus) announce(pauseMessage);
}

export function resumeReading() {
  if (reader.engaged) return;
  const sentences = readerPresenter.getSentences();
  if (!sentences.length) { toast('Nothing to read here'); return; }
  const target = reader.node && sentences.includes(reader.node) ? reader.node : sentences[0];
  const startRun = target === reader.node ? reader.runIndex : 0;
  if (reader.state === 'paused' && target === reader.node && engine.hasSuspendedAudio()) {
    reader.state = 'playing';
    if (reader.node) readerPresenter.setSentencePaused(reader.node, false);
    notifyPlayerUi();
    engine.resumeActiveAudio(reader.rate).then((ok) => {
      if (!ok && reader.state === 'playing') readAloud(target, { startRun });
    });
    return;
  }
  readAloud(target, { startRun });
}

export function cancelSpeech() {
  if (reader.open) { stopReading({ announceStatus: false }); return; }
  engine.bumpSpeakSeq();
  engine.cancelActiveSpeech();
}

export function stopReading({ announceStatus = true } = {}) {
  const wasActive = reader.open;
  resetReaderState();
  highlight(null);
  notifyPlayerUi();
  if (wasActive && announceStatus) announce('Read aloud stopped.');
}

export function stepReading(delta) {
  const sentences = readerPresenter.getSentences();
  if (!sentences.length) return;
  const current = reader.node ? sentences.indexOf(reader.node) : 0;
  const next = Math.max(0, Math.min(sentences.length - 1, (current >= 0 ? current : 0) + delta));
  const sentence = sentences[next];
  Object.assign(reader, { index: next, runIndex: 0, total: sentences.length });
  if (reader.state === 'paused') {
    cancelSuspendedAudio();
    highlight(sentence, { paused: true });
    readerPresenter.scrollSentenceIntoView(sentence);
    notifyPlayerUi();
    announce(`Sentence ${next + 1} of ${sentences.length}.`);
    return;
  }
  readAloud(sentence, { startRun: 0 });
}

function applyReadRate(nextRate) {
  reader.rate = nextRate;
  store.set('readRate', reader.rate);
  if (engine.useNeuralTts()) {
    const updated = engine.setActiveAudioRate(reader.rate);
    notifyPlayerUi();
    if (!updated && activeRunUsingWebSpeech && reader.active && reader.node) readAloud(reader.node, { startRun: reader.runIndex });
    return reader.rate;
  }
  engine.clearPrefetchCache();
  notifyPlayerUi();
  if (reader.active && reader.node) readAloud(reader.node, { startRun: reader.runIndex });
  return reader.rate;
}

export function stepReadRate(delta) {
  const idx = engine.RATE_STEPS.indexOf(reader.rate);
  const current = idx >= 0 ? idx : engine.RATE_STEPS.indexOf(1.0);
  const nextIdx = Math.max(0, Math.min(engine.RATE_STEPS.length - 1, current + delta));
  return nextIdx === current ? reader.rate : applyReadRate(engine.RATE_STEPS[nextIdx]);
}

export function cycleReadRate() {
  applyReadRate(engine.RATE_STEPS[(engine.RATE_STEPS.indexOf(reader.rate) + 1) % engine.RATE_STEPS.length]);
}

export function setReadTargetOnly(value) {
  const next = Boolean(value);
  if (next === reader.targetOnly) return;
  reader.targetOnly = next;
  store.set('readTargetOnly', reader.targetOnly);
  cancelSuspendedAudio();
  notifyPlayerUi();
  restartIfEngaged();
}

export const toggleReadTargetOnly = () => setReadTargetOnly(!reader.targetOnly);
const isRunActive = (token) => reader.token === token && reader.engaged;
const needsNeuralLoad = (isBrowserNeural, run) => Boolean(
  isBrowserNeural && run && engine.isNeuralRoleSupported(run.role)
  && !engine.hasCachedTtsAudio(run.text, run.role, reader.rate),
);

function updateRunLoadingState(ctx, run) {
  const runNeedsLoad = needsNeuralLoad(ctx.isBrowserNeural, run);
  if (runNeedsLoad && reader.state !== 'loading') {
    reader.state = 'loading';
    notifyPlayerUi();
    if (!ctx.announcedLoading) { ctx.announcedLoading = true; announce('Loading neural voice.'); }
  } else if (!runNeedsLoad && reader.state === 'loading') {
    reader.state = 'playing';
    notifyPlayerUi();
  }
}

function handleRunPlaybackOutcome(result, sentence) {
  if (result.status === 'canceled') {
    if (reader.engaged) {
      reader.state = 'paused';
      highlight(sentence, { paused: true });
      notifyPlayerUi();
    }
    return false;
  }
  if (result.status !== 'autoplay-blocked' && result.status !== 'error' && result.status !== 'timeout') return true;
  reader.state = 'paused';
  highlight(sentence, { paused: true });
  notifyPlayerUi();
  if (result.status === 'autoplay-blocked') {
    const msg = engine.formatSpeechErrorMessage('not-allowed');
    toast(msg, 'err');
  } else {
    const detail = result.status === 'timeout' ? (result.error || 'startup-timeout') : (result.error || 'synthesis-failed');
    toast(`${engine.formatSpeechErrorMessage(detail)} Playback paused.`, 'err');
  }
  return false;
}

async function playSingleRun(ctx, sentenceIndex, sentence, runs, runIdx) {
  reader.runIndex = runIdx; activeRunUsingWebSpeech = false;
  const run = runs[runIdx];
  readerPresenter.highlightRun(run);
  ctx.spokeAnyRun = true;
  updateRunLoadingState(ctx, run);

  const transitionToPlaying = () => {
    if (reader.token === ctx.token && reader.state === 'loading') { reader.state = 'playing'; notifyPlayerUi(); }
  };
  const speakPromise = speakRunWithWordTracking({
    run, rate: reader.rate, getRate: () => reader.rate, wordRanges: readerPresenter.getWordRanges(run),
    isValid: () => reader.token === ctx.token,
    isPlaying: () => reader.state === 'playing',
    needsCancel: ctx.needsCancel,
    onAudioReady: () => {
      if (reader.token === ctx.token) activeRunUsingWebSpeech = false;
      transitionToPlaying();
      if (ctx.isBrowserNeural && reader.token === ctx.token && reader.state === 'playing') prefetchNextRun(ctx.sentences, sentenceIndex, runIdx, runs);
    },
    onFallbackToWebSpeech: () => { if (reader.token === ctx.token) activeRunUsingWebSpeech = true; transitionToPlaying(); },
    onHighlightWord: (hit) => readerPresenter.highlightWord(hit),
  });
  if (!ctx.isBrowserNeural) prefetchNextRun(ctx.sentences, sentenceIndex, runIdx, runs);
  const result = await speakPromise;
  if (reader.token === ctx.token) activeRunUsingWebSpeech = false;
  ctx.needsCancel = false;
  return reader.token === ctx.token && handleRunPlaybackOutcome(result, sentence);
}

function initReadSession(sentences, fromNode, startRun, neural, synth) {
  activeRunUsingWebSpeech = false; reader.token += 1; engine.bumpSpeakSeq();
  const start = fromNode ? Math.max(sentences.indexOf(fromNode), 0) : 0;
  Object.assign(reader, { total: sentences.length, index: start, runIndex: Math.max(0, Number(startRun) || 0) });
  engine.cancelActiveSpeech({ synth: false, audio: true });

  const isBrowserNeural = engine.getTtsConfig().provider === 'browser_neural';
  const firstRuns = readerPresenter.getSentenceRuns(sentences[start], { targetOnly: reader.targetOnly });
  const firstRun = firstRuns[Math.min(reader.runIndex, Math.max(0, firstRuns.length - 1))] || null;
  const initialNeedsLoad = needsNeuralLoad(isBrowserNeural, firstRun);
  reader.state = initialNeedsLoad ? 'loading' : 'playing';
  notifyPlayerUi();
  if (initialNeedsLoad) announce('Loading neural voice.');
  if (!neural) engine.scheduleMissingVoiceWarning(engine.getSpeechPair(), synth, { onMissingVoice: (msg) => toast(msg) });

  return {
    start, token: reader.token, sentences, isBrowserNeural,
    announcedLoading: initialNeedsLoad,
    needsCancel: Boolean(synth && (synth.speaking || synth.pending)),
    spokeAnyRun: false,
  };
}

export async function readAloud(fromNode, { startRun = 0 } = {}) {
  const sentences = readerPresenter.getSentences();
  if (!sentences.length) { toast('Nothing to read here'); return; }
  const neural = engine.useNeuralTts();
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  if (!neural && !synth) { toast('This browser has no speech synthesis', 'err'); return; }

  const ctx = initReadSession(sentences, fromNode, startRun, neural, synth);
  for (let i = ctx.start; i < sentences.length; i += 1) {
    if (!isRunActive(ctx.token)) return;
    const sentence = sentences[i];
    const runs = readerPresenter.getSentenceRuns(sentence, { targetOnly: reader.targetOnly });
    if (!runs.length) continue;

    reader.index = i;
    reader.runIndex = i === ctx.start ? Math.min(reader.runIndex, runs.length - 1) : 0;
    highlight(sentence, { paused: false });
    notifyPlayerUi();
    readerPresenter.scrollSentenceIntoView(sentence);

    for (let r = reader.runIndex; r < runs.length; r += 1) {
      if (!isRunActive(ctx.token) || !(await playSingleRun(ctx, i, sentence, runs, r))) return;
    }
    readerPresenter.clearRunAndWordHighlights();
    reader.runIndex = 0;
    if (reader.token !== ctx.token) return;
    await new Promise((resolve) => setTimeout(resolve, 120));
  }
  if (reader.token !== ctx.token) return;
  if (!ctx.spokeAnyRun && reader.targetOnly) toast(`No ${targetName(engine.getSpeechPair())} phrases to read here`);
  stopReading({ announceStatus: false });
}

export function toggleReading() {
  if (reader.state === 'loading') stopReading();
  else if (reader.state === 'playing') pauseReading();
  else if (reader.state === 'paused') resumeReading();
  else readAloud(reader.node || null, { startRun: reader.runIndex });
}

function prepareSnippetPlayback() {
  if (reader.engaged) pauseReading({ announceStatus: false });
  if (cancelSuspendedAudio() && reader.node) highlight(reader.node, { paused: true });
}

registerSnippetHooks({ getDefaultRate: () => reader.rate, preparePlayback: prepareSnippetPlayback });

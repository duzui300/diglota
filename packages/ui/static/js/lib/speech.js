/**
 * Speech synthesis and interactive sentence-by-sentence read-along player.
 */

import { $, $$, extractPlainText, toast } from './dom.js';
import { isWordSpaced, pickVoiceFor, targetName, ttsLangFor, ttsRateFor } from './language.js';

const RATE_STEPS = [0.8, 1.0, 1.2];

let targetVoice = null;
let baseVoice = null;
let missingVoiceWarned = false;
let playerWired = false;

function readStoredRate() {
  try {
    const parsed = JSON.parse(localStorage.getItem('diglot.readRate') || 'null');
    return RATE_STEPS.includes(parsed) ? parsed : 1.0;
  } catch {
    return 1.0;
  }
}

function readStoredTargetOnly() {
  try {
    return JSON.parse(localStorage.getItem('diglot.readTargetOnly') || 'false') === true;
  } catch {
    return false;
  }
}

function persistPref(key, value) {
  try { localStorage.setItem(`diglot.${key}`, JSON.stringify(value)); } catch { /* private mode */ }
}

export const reader = {
  state: 'idle',
  get active() { return this.state === 'playing'; },
  set active(value) { this.state = value ? 'playing' : 'idle'; },
  get paused() { return this.state === 'paused'; },
  token: 0,
  node: null,
  index: -1,
  total: 0,
  rate: readStoredRate(),
  targetOnly: readStoredTargetOnly(),
};

export function pickVoice() {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  const voices = synth && typeof synth.getVoices === 'function' ? synth.getVoices() : [];
  targetVoice = pickVoiceFor(voices, 'target');
  baseVoice = pickVoiceFor(voices, 'base');
  return { targetVoice, baseVoice };
}

export function refreshVoices() {
  missingVoiceWarned = false;
  return pickVoice();
}

function syncPlayerUi() {
  if (typeof document === 'undefined') return;
  const open = reader.state !== 'idle';
  const playing = reader.state === 'playing';

  const headerBtn = $('#btn-read-aloud');
  if (headerBtn) {
    headerBtn.textContent = playing ? 'Pause' : (reader.state === 'paused' ? 'Resume' : 'Read aloud');
    headerBtn.classList.toggle('active', open);
  }

  const bar = $('#read-player');
  if (bar) bar.hidden = !open;
  document.body.classList.toggle('read-player-open', open);

  const toggleBtn = $('#player-toggle');
  if (toggleBtn) {
    toggleBtn.textContent = playing ? 'Pause' : 'Play';
    toggleBtn.setAttribute('aria-label', playing ? 'Pause read aloud (R)' : 'Resume read aloud (R)');
  }

  const posEl = $('#player-pos');
  if (posEl) {
    posEl.textContent = reader.total > 0 && reader.index >= 0
      ? `${reader.index + 1} / ${reader.total}`
      : '';
  }

  const prevBtn = $('#player-prev');
  if (prevBtn) prevBtn.disabled = reader.index <= 0;
  const nextBtn = $('#player-next');
  if (nextBtn) nextBtn.disabled = reader.total <= 0 || reader.index >= reader.total - 1;

  const rateBtn = $('#player-rate');
  if (rateBtn) rateBtn.textContent = `${reader.rate.toFixed(1)}×`;

  const targetBtn = $('#player-target-only');
  if (targetBtn) {
    targetBtn.classList.toggle('active', reader.targetOnly);
    targetBtn.setAttribute('aria-pressed', String(reader.targetOnly));
  }
}

function wirePlayerControls() {
  if (playerWired || typeof document === 'undefined') return;
  playerWired = true;
  $('#player-prev')?.addEventListener('click', () => stepReading(-1));
  $('#player-toggle')?.addEventListener('click', toggleReading);
  $('#player-next')?.addEventListener('click', () => stepReading(1));
  $('#player-rate')?.addEventListener('click', cycleReadRate);
  $('#player-target-only')?.addEventListener('click', toggleReadTargetOnly);
  $('#player-stop')?.addEventListener('click', stopReading);
  syncPlayerUi();
}

export function initSpeech() {
  if (typeof window !== 'undefined' && window.speechSynthesis) {
    pickVoice();
    window.speechSynthesis.addEventListener?.('voiceschanged', pickVoice);
  }
  wirePlayerControls();
}

function utteranceFor(text, role, rateMultiplier = 1.0) {
  const Utterance = typeof SpeechSynthesisUtterance !== 'undefined'
    ? SpeechSynthesisUtterance
    : window.SpeechSynthesisUtterance;
  const utterance = new Utterance(text);
  const isTarget = role === 'es' || role === 'target';
  const voice = isTarget ? targetVoice : baseVoice;
  const roleKey = isTarget ? 'target' : 'base';
  utterance.lang = ttsLangFor(roleKey, voice);
  if (voice) utterance.voice = voice;
  utterance.rate = Math.min(Math.max(ttsRateFor(roleKey) * rateMultiplier, 0.5), 2.0);
  return utterance;
}

function speakAsync(text, role, token) {
  return new Promise((resolve) => {
    if (typeof window === 'undefined' || !window.speechSynthesis || reader.token !== token || !text.trim()) {
      resolve();
      return;
    }
    const utterance = utteranceFor(text, role, reader.rate);
    const done = () => resolve();
    utterance.onend = done;
    utterance.onerror = done;
    window.speechSynthesis.speak(utterance);
  });
}

/* Join adjacent same-language spans so bold/focus markup inside a phrase
 * does not chop one target sentence into multiple utterances. */
function sentenceRuns(sentence, { targetOnly = false } = {}) {
  const runs = [];
  for (const child of sentence.children) {
    if (
      child.classList.contains('gloss')
      || child.classList.contains('sent-play')
      || child.classList.contains('reading-aid')
      || child.classList.contains('ipa-cue')
    ) continue;
    const role = child.classList.contains('es') ? 'target' : 'base';
    if (targetOnly && role !== 'target') continue;
    const text = extractPlainText(child);
    if (!text) continue;
    const last = runs[runs.length - 1];
    if (last && last.role === role) last.text += isWordSpaced(role) ? ` ${text}` : text;
    else runs.push({ role, text });
  }
  return runs;
}

function highlight(node, { paused = false } = {}) {
  if (reader.node) reader.node.classList.remove('speaking', 'speaking-paused');
  reader.node = node;
  if (node) {
    node.classList.add('speaking');
    node.classList.toggle('speaking-paused', paused);
  }
}

export function pauseReading() {
  if (reader.state !== 'playing') return;
  reader.state = 'paused';
  reader.token += 1;
  if (typeof window !== 'undefined' && window.speechSynthesis) window.speechSynthesis.cancel();
  if (reader.node) highlight(reader.node, { paused: true });
  syncPlayerUi();
}

export function resumeReading() {
  if (reader.state === 'playing') return;
  const sentences = $$('#prose .sent');
  if (!sentences.length) { toast('Nothing to read here'); return; }
  const target = reader.node && sentences.includes(reader.node) ? reader.node : sentences[0];
  readAloud(target);
}

export function stopReading() {
  reader.state = 'idle';
  reader.token += 1;
  reader.index = -1;
  reader.total = 0;
  if (typeof window !== 'undefined' && window.speechSynthesis) window.speechSynthesis.cancel();
  highlight(null);
  syncPlayerUi();
}

export function stepReading(delta) {
  const sentences = $$('#prose .sent');
  if (!sentences.length) return;
  const current = reader.node ? sentences.indexOf(reader.node) : 0;
  const base = current >= 0 ? current : 0;
  const next = Math.max(0, Math.min(sentences.length - 1, base + delta));
  const sentence = sentences[next];
  reader.index = next;
  reader.total = sentences.length;

  if (reader.state === 'paused') {
    highlight(sentence, { paused: true });
    sentence.scrollIntoView({ block: 'center', behavior: 'smooth' });
    syncPlayerUi();
    return;
  }
  readAloud(sentence);
}

export function cycleReadRate() {
  const idx = RATE_STEPS.indexOf(reader.rate);
  reader.rate = RATE_STEPS[(idx + 1) % RATE_STEPS.length];
  persistPref('readRate', reader.rate);
  syncPlayerUi();
  if (reader.state === 'playing' && reader.node) {
    readAloud(reader.node);
  }
}

export function toggleReadTargetOnly() {
  reader.targetOnly = !reader.targetOnly;
  persistPref('readTargetOnly', reader.targetOnly);
  syncPlayerUi();
  if (reader.state === 'playing' && reader.node) {
    readAloud(reader.node);
  }
}

export async function readAloud(fromNode) {
  const sentences = $$('#prose .sent');
  if (!sentences.length) { toast('Nothing to read here'); return; }

  reader.token += 1;
  const myToken = reader.token;
  if (typeof window !== 'undefined' && window.speechSynthesis) window.speechSynthesis.cancel();

  const start = fromNode ? Math.max(sentences.indexOf(fromNode), 0) : 0;
  reader.state = 'playing';
  reader.total = sentences.length;
  reader.index = start;
  syncPlayerUi();

  for (let i = start; i < sentences.length; i += 1) {
    if (reader.state !== 'playing' || reader.token !== myToken) return;
    const sentence = sentences[i];
    const runs = sentenceRuns(sentence, { targetOnly: reader.targetOnly });
    if (!runs.length && reader.targetOnly) continue;

    reader.index = i;
    highlight(sentence, { paused: false });
    syncPlayerUi();
    sentence.scrollIntoView({ block: 'center', behavior: 'smooth' });

    for (const run of runs) {
      if (reader.token !== myToken) return;
      await speakAsync(run.text, run.role, myToken);
    }
    if (reader.token !== myToken) return;
    await new Promise((resolve) => setTimeout(resolve, 120));
  }
  if (reader.token === myToken) stopReading();
}

export function toggleReading() {
  if (reader.state === 'playing') pauseReading();
  else if (reader.state === 'paused') resumeReading();
  else readAloud(reader.node || null);
}

export function speak(text) {
  if (typeof window === 'undefined' || !window.speechSynthesis) {
    toast('This browser has no speech synthesis', 'err');
    return;
  }
  if (reader.state === 'playing') {
    pauseReading();
  } else {
    window.speechSynthesis.cancel();
  }
  window.speechSynthesis.speak(utteranceFor(text, 'target', 1.0));
  if (!targetVoice && !missingVoiceWarned) {
    missingVoiceWarned = true;
    toast(`No ${targetName()} voice is installed. Using the default.`);
  }
}

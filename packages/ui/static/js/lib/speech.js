/**
 * Resilient speech synthesis, pluggable neural TTS playback, and run-aware
 * sentence-by-sentence read-along player.
 */

import { $, $$, escapeHtml, extractPlainText, toast } from './dom.js';
import { api } from './api.js';
import { logWarn } from './diag.js';
import {
  baseName,
  getLanguagePair,
  getVoiceOverride,
  getVoiceOverrides,
  isNonSpacedRole,
  isWordSpaced,
  listVoicesFor,
  pickVoiceFor,
  selectionTarget,
  setVoiceOverride,
  setVoiceOverrides,
  targetCode,
  targetName,
  ttsLangFor,
  ttsRateFor,
} from './language.js';

export const RATE_STEPS = [0.6, 0.75, 0.9, 1.0, 1.2, 1.5];

const PUNCT_ONLY_RE = /^[\p{P}\p{S}\s]+$/u;
const CLOSING_PUNCT_RE = /^[.,!?;:)\]}”’»。、！？）」』】）…]+/;
const OPENING_PUNCT_RE = /[([{“‘«（「『【（¡¿]$/;
const CANCELED_ERRORS = new Set(['interrupted', 'canceled', 'cancelled']);
const VOICE_LOAD_TIMEOUT_MS = 400;
const POST_CANCEL_DELAY_MS = 40;
const KEEPALIVE_INTERVAL_MS = 10000;
const MAX_PREFETCH_ENTRIES = 6;

let targetVoice = null;
let baseVoice = null;
let missingVoiceWarned = false;
let fallbackWarned = false;
let playerWired = false;
let unloadBound = false;
let eventsBound = false;
let voicesChangedBound = false;

// Retained references to prevent GC from dropping onend/onerror callbacks.
let activeUtterance = null;
let activeAudio = null;
let activeAudioUrl = null;
let activeFinish = null;
let activeSpeakTimer = null;
let activeKeepaliveTimer = null;
let activeWatchdogTimer = null;
let activeRunNodes = [];
let activeWordNode = null;
let speakSeq = 0;

// Pluggable TTS backend state synced from /api/status and /api/settings.
let ttsConfig = {
  provider: 'browser',
  ready: true,
  model: '',
  base_url: '',
  remoteVoices: [],
};

// In-memory audio blob URL prefetch cache keyed by `${provider}|${role}|${voice}|${speed}|${text}`.
const prefetchCache = new Map();
const prefetchInflight = new Map();
let cacheGeneration = 0;

// Per-slot AbortControllers for neural TTS requests.
let activeTtsController = null;
let prefetchTtsController = null;
let snippetTtsController = null;

function isAbortError(err) {
  return Boolean(err && err.name === 'AbortError');
}

function createAbortError() {
  const err = new Error('The operation was aborted.');
  err.name = 'AbortError';
  return err;
}

function getSlotController(slot) {
  if (slot === 'active') return activeTtsController;
  if (slot === 'prefetch') return prefetchTtsController;
  if (slot === 'snippet') return snippetTtsController;
  return null;
}

function setSlotController(slot, controller) {
  if (slot === 'active') activeTtsController = controller;
  else if (slot === 'prefetch') prefetchTtsController = controller;
  else if (slot === 'snippet') snippetTtsController = controller;
}

function abortTtsController(slot) {
  const controller = getSlotController(slot);
  if (!controller) return;
  setSlotController(slot, null);
  try { controller.abort(); } catch (err) { logWarn('speech', 'Failed to abort TTS request', err, { slot }); }
}

function clearTtsControllerIfCurrent(slot, controller) {
  if (controller && getSlotController(slot) === controller) {
    setSlotController(slot, null);
  }
}

function startTtsController(slot) {
  abortTtsController(slot);
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  setSlotController(slot, controller);
  return controller;
}

function abortAllTtsControllers() {
  abortTtsController('active');
  abortTtsController('prefetch');
  abortTtsController('snippet');
}

function closestRateStep(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return 1.0;
  if (RATE_STEPS.includes(num)) return num;
  let best = 1.0;
  let bestDiff = Infinity;
  for (const step of RATE_STEPS) {
    const diff = Math.abs(step - num);
    if (diff < bestDiff) {
      bestDiff = diff;
      best = step;
    }
  }
  return best;
}

function formatRateLabel(rate) {
  const num = Number(rate) || 1.0;
  const fixed = Math.abs(num * 10 - Math.round(num * 10)) < 1e-6
    ? num.toFixed(1)
    : num.toFixed(2);
  return `${fixed}×`;
}

function readStoredRate() {
  try {
    const parsed = JSON.parse(localStorage.getItem('diglot.readRate') || 'null');
    return parsed === null ? 1.0 : closestRateStep(parsed);
  } catch (err) {
    logWarn('speech', 'Failed to read stored playback rate', err);
    return 1.0;
  }
}

function readStoredTargetOnly() {
  try {
    const raw = localStorage.getItem('diglot.readTargetOnly');
    if (raw !== null) return JSON.parse(raw) === true;
    const mode = JSON.parse(localStorage.getItem('diglot.readingMode') || 'null');
    return mode === 'target';
  } catch (err) {
    logWarn('speech', 'Failed to read stored target-only preference', err);
    return false;
  }
}

function persistPref(key, value) {
  try { localStorage.setItem(`diglot.${key}`, JSON.stringify(value)); } catch (err) {
    logWarn('speech', 'Failed to persist speech preference', err, { key });
  }
}

export const reader = {
  state: 'idle',
  get active() { return this.state === 'playing'; },
  set active(value) { this.state = value ? 'playing' : 'idle'; },
  get paused() { return this.state === 'paused'; },
  token: 0,
  node: null,
  index: -1,
  runIndex: 0,
  total: 0,
  rate: readStoredRate(),
  targetOnly: readStoredTargetOnly(),
};

export function getActiveUtterance() {
  return activeUtterance;
}

export function getTtsConfig() {
  return { ...ttsConfig, remoteVoices: [...ttsConfig.remoteVoices] };
}

export function syncTtsConfig(config) {
  if (!config || typeof config !== 'object') return getTtsConfig();
  const prevProvider = ttsConfig.provider;
  const provider = String(config.provider || 'browser').trim().toLowerCase() || 'browser';
  ttsConfig = {
    ...ttsConfig,
    provider,
    ready: provider === 'browser' ? true : Boolean(config.ready),
    model: String(config.model || ''),
    base_url: String(config.base_url || ''),
    remoteVoices: Array.isArray(config.voices)
      ? config.voices.map((v) => ({ ...v }))
      : ttsConfig.remoteVoices,
  };
  if (config.voices && !Array.isArray(config.voices) && typeof config.voices === 'object') {
    setVoiceOverrides(config.voices, { persist: true });
  }
  if (config.saved_voices && typeof config.saved_voices === 'object') {
    setVoiceOverrides(config.saved_voices, { persist: true });
  }
  const providerChanged = prevProvider !== provider;
  if (providerChanged) {
    fallbackWarned = false;
    clearPrefetchCache();
  }
  pickVoice();
  syncPlayerVoiceOptions();
  if (providerChanged && reader.state === 'playing' && reader.node) {
    readAloud(reader.node, { startRun: reader.runIndex });
  }
  return getTtsConfig();
}

function clearPrefetchCache() {
  cacheGeneration += 1;
  abortAllTtsControllers();
  for (const url of prefetchCache.values()) {
    if (url && url !== activeAudioUrl) {
      try { URL.revokeObjectURL(url); } catch (err) { logWarn('speech', 'Failed to revoke prefetched audio URL', err); }
    }
  }
  prefetchCache.clear();
  prefetchInflight.clear();
}

function clearActiveTimers() {
  if (activeSpeakTimer !== null) {
    clearTimeout(activeSpeakTimer);
    activeSpeakTimer = null;
  }
  if (activeKeepaliveTimer !== null) {
    clearInterval(activeKeepaliveTimer);
    activeKeepaliveTimer = null;
  }
  if (activeWatchdogTimer !== null) {
    clearTimeout(activeWatchdogTimer);
    activeWatchdogTimer = null;
  }
}

function stopActiveAudio() {
  if (activeAudio) {
    try {
      activeAudio.onended = null;
      activeAudio.onerror = null;
      activeAudio.pause();
      activeAudio.src = '';
    } catch (err) {
      logWarn('speech', 'Failed to stop active audio element', err);
    }
    activeAudio = null;
  }
  if (activeAudioUrl && !Array.from(prefetchCache.values()).includes(activeAudioUrl)) {
    try { URL.revokeObjectURL(activeAudioUrl); } catch (err) {
      logWarn('speech', 'Failed to revoke active audio URL', err);
    }
  }
  activeAudioUrl = null;
}

function cancelActiveSpeech({ synth = true, audio = true } = {}) {
  clearActiveTimers();
  abortAllTtsControllers();
  const settle = activeFinish;
  activeFinish = null;
  activeUtterance = null;
  if (audio) stopActiveAudio();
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

function clearRunAndWordHighlights() {
  for (const node of activeRunNodes) {
    node?.classList?.remove('speaking-run');
  }
  activeRunNodes = [];
  if (activeWordNode) {
    activeWordNode.classList?.remove('speaking-word');
    activeWordNode = null;
  }
}

function highlightRun(run) {
  clearRunAndWordHighlights();
  if (!run || !Array.isArray(run.nodes)) return;
  for (const node of run.nodes) {
    if (node && node.classList) {
      node.classList.add('speaking-run');
      activeRunNodes.push(node);
    }
  }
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
  if (hit === activeWordNode) return;
  if (activeWordNode) activeWordNode.classList?.remove('speaking-word');
  activeWordNode = hit;
  if (activeWordNode) activeWordNode.classList?.add('speaking-word');
}

export function pickVoice() {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  const voices = synth && typeof synth.getVoices === 'function' ? synth.getVoices() : [];
  targetVoice = pickVoiceFor(voices, 'target');
  baseVoice = pickVoiceFor(voices, 'base');
  return { targetVoice, baseVoice };
}

export function refreshVoices() {
  missingVoiceWarned = false;
  const picked = pickVoice();
  syncPlayerVoiceOptions();
  return picked;
}

export function ensureVoicesLoaded(timeoutMs = VOICE_LOAD_TIMEOUT_MS) {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  if (!synth || typeof synth.getVoices !== 'function') {
    return Promise.resolve([]);
  }
  const immediate = synth.getVoices();
  if (Array.isArray(immediate) && immediate.length > 0) {
    pickVoice();
    return Promise.resolve(immediate);
  }
  return new Promise((resolve) => {
    let settled = false;
    let timer = null;
    const finish = () => {
      if (settled) return;
      settled = true;
      if (timer !== null) clearTimeout(timer);
      if (typeof synth.removeEventListener === 'function') {
        try { synth.removeEventListener('voiceschanged', onChanged); } catch (err) {
          logWarn('speech', 'Failed to remove voiceschanged listener', err);
        }
      }
      const loaded = typeof synth.getVoices === 'function' ? (synth.getVoices() || []) : [];
      pickVoice();
      syncPlayerVoiceOptions();
      resolve(loaded);
    };
    const onChanged = () => finish();
    if (typeof synth.addEventListener === 'function') {
      try { synth.addEventListener('voiceschanged', onChanged); } catch (err) {
        logWarn('speech', 'Failed to bind voiceschanged listener', err);
      }
    }
    timer = setTimeout(finish, Math.max(0, Number(timeoutMs) || VOICE_LOAD_TIMEOUT_MS));
  });
}

function useNeuralTts() {
  return Boolean(
    ttsConfig.provider
    && ttsConfig.provider !== 'browser'
    && ttsConfig.ready
    && typeof fetch === 'function'
    && typeof Audio !== 'undefined'
    && typeof URL !== 'undefined'
    && typeof URL.createObjectURL === 'function',
  );
}

export function syncPlayerVoiceOptions() {
  if (typeof document === 'undefined') return;
  const select = $('#player-voice');
  if (!select) return;

  const pair = getLanguagePair();
  const savedTarget = getVoiceOverride('target', pair.id);
  const options = [];

  if (ttsConfig.provider !== 'browser' && ttsConfig.ready) {
    const engineLabel = ttsConfig.provider === 'kokoro'
      ? 'Kokoro'
      : (ttsConfig.provider === 'openedai' ? 'OpenedAI' : (ttsConfig.provider === 'openai' ? 'OpenAI' : 'Neural'));
    options.push({ value: '', label: `${engineLabel}: Auto` });
    const list = ttsConfig.remoteVoices.length ? ttsConfig.remoteVoices : [
      { id: 'alloy', name: 'Alloy' },
      { id: 'nova', name: 'Nova' },
      { id: 'shimmer', name: 'Shimmer' },
    ];
    for (const v of list) {
      const id = String(v.id || v.name || '').trim();
      if (!id) continue;
      options.push({ value: id, label: `${engineLabel}: ${v.name || id}` });
    }
    if (savedTarget && !options.some((o) => o.value === savedTarget)) {
      options.push({ value: savedTarget, label: `${engineLabel}: ${savedTarget}` });
    }
  } else {
    const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
    const allVoices = synth && typeof synth.getVoices === 'function' ? synth.getVoices() : [];
    const ranked = listVoicesFor(allVoices, 'target');
    const autoLabel = targetVoice ? `Auto (${targetVoice.name})` : 'Auto (Browser)';
    options.push({ value: '', label: autoLabel });
    for (const v of ranked.slice(0, 24)) {
      const val = v.voiceURI || v.name;
      if (!val) continue;
      const langTag = v.lang ? ` (${v.lang})` : '';
      options.push({ value: val, label: `${v.name}${langTag}` });
    }
  }

  const signature = options.map((o) => `${o.value}=${o.label}`).join('|');
  if (select.dataset.sig !== signature) {
    select.innerHTML = options
      .map((o) => `<option value="${escapeHtml(o.value)}">${escapeHtml(o.label)}</option>`)
      .join('');
    select.dataset.sig = signature;
  }
  select.value = options.some((o) => o.value === savedTarget) ? savedTarget : '';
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
    toggleBtn.setAttribute('aria-label', playing ? 'Pause read aloud (R)' : 'Play read aloud (R)');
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
  if (rateBtn) {
    const label = formatRateLabel(reader.rate);
    rateBtn.textContent = label;
    rateBtn.setAttribute('aria-label', `Playback speed ${label}`);
  }

  const targetBtn = $('#player-target-only');
  if (targetBtn) {
    targetBtn.classList.toggle('active', reader.targetOnly);
    targetBtn.setAttribute('aria-pressed', String(reader.targetOnly));
  }

  syncPlayerVoiceOptions();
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

  const voiceSel = $('#player-voice');
  if (voiceSel) {
    voiceSel.addEventListener('change', async () => {
      const nextVoice = voiceSel.value || '';
      const updated = setVoiceOverride('target', nextVoice);
      pickVoice();
      clearPrefetchCache();
      try {
        await api('/api/settings', { method: 'POST', body: { tts_voices: updated } });
      } catch (err) {
        logWarn('speech', 'Failed to persist voice override to server', err);
      }
      if (reader.state === 'playing' && reader.node) {
        readAloud(reader.node, { startRun: reader.runIndex });
      }
    });
  }
  syncPlayerUi();
}

function handlePageUnload() {
  reader.token += 1;
  speakSeq += 1;
  reader.state = 'idle';
  reader.index = -1;
  reader.runIndex = 0;
  reader.total = 0;
  cancelActiveSpeech();
  clearPrefetchCache();
}

function bindGlobalSpeechEvents() {
  if (typeof window === 'undefined' || typeof window.addEventListener !== 'function') return;

  if (!unloadBound) {
    unloadBound = true;
    window.addEventListener('beforeunload', handlePageUnload);
    window.addEventListener('pagehide', handlePageUnload);
  }

  if (!eventsBound) {
    eventsBound = true;
    window.addEventListener('diglota:reading-mode-changed', (event) => {
      const mode = event?.detail?.readingMode;
      const shouldTargetOnly = mode === 'target';
      if (shouldTargetOnly !== reader.targetOnly) {
        reader.targetOnly = shouldTargetOnly;
        persistPref('readTargetOnly', reader.targetOnly);
        syncPlayerUi();
        if (reader.state === 'playing' && reader.node) {
          readAloud(reader.node, { startRun: reader.runIndex });
        }
      }
    });
    window.addEventListener('diglota:status-loaded', (event) => {
      const tts = event?.detail?.status?.tts;
      if (tts) {
        syncTtsConfig(tts);
        if (tts.provider && tts.provider !== 'browser' && tts.ready) {
          api('/api/tts/voices').then((data) => {
            if (data) syncTtsConfig(data);
          }).catch((err) => {
            logWarn('speech', 'Failed to load remote TTS voices', err);
          });
        }
      }
    });
  }
}

export function initSpeech() {
  if (typeof window !== 'undefined' && window.speechSynthesis) {
    pickVoice();
    if (!voicesChangedBound) {
      voicesChangedBound = true;
      window.speechSynthesis.addEventListener?.('voiceschanged', () => {
        pickVoice();
        syncPlayerVoiceOptions();
      });
    }
  }
  if (typeof document !== 'undefined' && document.body?.classList?.contains('es-only')) {
    reader.targetOnly = true;
  }
  bindGlobalSpeechEvents();
  wirePlayerControls();
}

export function resolveSpeakRole(text, role = 'target') {
  if (role === 'base' || role === 'target') return role;
  if (role === 'es') return 'target';
  if (role === 'auto') {
    const translateInto = selectionTarget(text);
    const bName = baseName().toLowerCase();
    return String(translateInto || '').toLowerCase() === bName ? 'target' : 'base';
  }
  return 'target';
}

function utteranceFor(text, role, rateMultiplier = 1.0) {
  const Utterance = typeof SpeechSynthesisUtterance !== 'undefined'
    ? SpeechSynthesisUtterance
    : window.SpeechSynthesisUtterance;
  const utterance = new Utterance(text);
  const roleKey = resolveSpeakRole(text, role);
  if ((!targetVoice && roleKey === 'target') || (!baseVoice && roleKey === 'base')) {
    pickVoice();
  }
  const voice = roleKey === 'target' ? targetVoice : baseVoice;
  utterance.lang = ttsLangFor(roleKey, voice);
  if (voice) {
    try { utterance.voice = voice; } catch (err) {
      logWarn('speech', 'Failed to assign speech synthesis voice', err);
    }
  }
  utterance.rate = Math.min(Math.max(ttsRateFor(roleKey) * rateMultiplier, 0.5), 2.0);
  return utterance;
}

/**
 * Split long runs into clause-bounded chunks to avoid Chromium's ~15-second
 * silent synthesis cutoff.
 */
export function chunkTextForSpeech(text, { role = 'target', maxChars } = {}) {
  const raw = String(text ?? '').trim();
  if (!raw) return [];
  const nonSpaced = !isWordSpaced(role) || isNonSpacedRole(role, raw);
  const limit = Number.isFinite(maxChars) && maxChars > 20
    ? Math.floor(maxChars)
    : (nonSpaced ? 110 : 180);
  if (raw.length <= limit) return [{ text: raw, offset: 0 }];

  const chunks = [];
  let cursor = 0;

  while (cursor < raw.length) {
    while (cursor < raw.length && /\s/.test(raw[cursor])) cursor += 1;
    if (cursor >= raw.length) break;
    const remaining = raw.length - cursor;
    if (remaining <= limit) {
      const piece = raw.slice(cursor).trim();
      if (piece) chunks.push({ text: piece, offset: cursor });
      break;
    }

    const slice = raw.slice(cursor, cursor + limit);
    let cut = -1;

    // 1. Prefer sentence-ending punctuation
    for (let i = slice.length - 1; i >= Math.floor(limit * 0.35); i -= 1) {
      if (/[.!?。！？]/.test(slice[i])) {
        cut = i + 1;
        break;
      }
    }
    // 2. Fall back to clause punctuation
    if (cut < 0) {
      for (let i = slice.length - 1; i >= Math.floor(limit * 0.35); i -= 1) {
        if (/[,;:，；：、—–]/.test(slice[i])) {
          cut = i + 1;
          break;
        }
      }
    }
    // 3. Fall back to whitespace for spaced scripts
    if (cut < 0 && !nonSpaced) {
      const ws = slice.lastIndexOf(' ');
      if (ws >= Math.floor(limit * 0.3)) cut = ws;
    }
    // 4. Hard boundary fallback
    if (cut <= 0) cut = limit;

    const piece = raw.slice(cursor, cursor + cut).trim();
    if (piece) chunks.push({ text: piece, offset: cursor });
    cursor += cut;
  }

  return chunks;
}

function scheduleSpeakWithCancelGuard(synth, isValid, onSpeak) {
  const needsDefer = Boolean(synth.speaking || synth.pending);
  try { synth.cancel(); } catch (err) {
    logWarn('speech', 'Failed to cancel pending speech before speaking', err);
  }
  if (!needsDefer) {
    if (isValid()) onSpeak();
    return;
  }
  activeSpeakTimer = setTimeout(() => {
    activeSpeakTimer = null;
    if (!isValid()) return;
    onSpeak();
  }, POST_CANCEL_DELAY_MS);
}

function speakChunkWebSpeech(chunkText, role, rateMultiplier, token, { onBoundary, needsCancel = false } = {}) {
  return new Promise((resolve) => {
    const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
    if (!synth || reader.token !== token || !chunkText.trim()) {
      resolve({ status: 'canceled' });
      return;
    }

    let settled = false;
    const finish = (result) => {
      if (settled) return;
      settled = true;
      clearActiveTimers();
      if (activeFinish === finish) activeFinish = null;
      if (activeUtterance === utterance) activeUtterance = null;
      resolve(result);
    };

    const utterance = utteranceFor(chunkText, role, rateMultiplier);
    activeUtterance = utterance;
    activeFinish = finish;

    const effectiveRate = Math.max(0.5, utterance.rate || 1.0);
    const watchdogMs = Math.max(4500, Math.min(35000, Math.round((chunkText.length * 170) / effectiveRate) + 4500));

    utterance.onend = () => finish({ status: 'ok' });
    utterance.onerror = (event) => {
      const errCode = String(event?.error || '').toLowerCase();
      if (reader.token !== token || CANCELED_ERRORS.has(errCode)) {
        finish({ status: 'canceled', error: errCode });
      } else {
        finish({ status: 'error', error: errCode || 'synthesis-failed' });
      }
    };
    if (typeof onBoundary === 'function') {
      utterance.onboundary = (event) => {
        if (reader.token !== token) return;
        if (!event || (event.name && event.name !== 'word')) return;
        if (typeof event.charIndex === 'number') onBoundary(event.charIndex);
      };
    }

    const startChunk = () => {
      if (settled || reader.token !== token) {
        finish({ status: 'canceled' });
        return;
      }
      // Chromium keepalive prevents ~15s silent cutoff on long chunks.
      if (typeof synth.pause === 'function' && typeof synth.resume === 'function') {
        activeKeepaliveTimer = setInterval(() => {
          if (settled || reader.token !== token) {
            clearActiveTimers();
            return;
          }
          if (synth.speaking && !synth.paused) {
            try {
              synth.pause();
              synth.resume();
            } catch (err) {
              logWarn('speech', 'Speech keepalive pause/resume failed', err);
            }
          }
        }, KEEPALIVE_INTERVAL_MS);
      }
      activeWatchdogTimer = setTimeout(() => {
        if (settled) return;
        try { synth.cancel(); } catch (err) {
          logWarn('speech', 'Speech watchdog cancel failed', err);
        }
        finish({ status: 'timeout' });
      }, watchdogMs);

      try {
        synth.speak(utterance);
      } catch (err) {
        finish({ status: 'error', error: err?.message || 'speak-threw' });
      }
    };

    if (needsCancel) {
      scheduleSpeakWithCancelGuard(synth, () => !settled && reader.token === token, startChunk);
    } else {
      startChunk();
    }
  });
}

function prefetchKey(text, role, rateMultiplier) {
  const voice = getVoiceOverride(role);
  const speed = Math.min(Math.max(ttsRateFor(role) * rateMultiplier, 0.5), 2.0).toFixed(2);
  return `${ttsConfig.provider}|${role}|${voice}|${speed}|${text}`;
}

async function fetchTtsAudioUrl(text, role, rateMultiplier, { slot = 'active' } = {}) {
  const key = prefetchKey(text, role, rateMultiplier);
  if (prefetchCache.has(key)) {
    abortTtsController(slot);
    return prefetchCache.get(key);
  }

  const existing = prefetchInflight.get(key);
  if (existing && existing.generation === cacheGeneration && !existing.controller?.signal?.aborted) {
    if (slot === 'active' && existing.slot === 'prefetch') {
      if (activeTtsController && activeTtsController !== existing.controller) {
        abortTtsController('active');
      }
      if (prefetchTtsController === existing.controller) {
        prefetchTtsController = null;
      }
      activeTtsController = existing.controller;
      existing.slot = 'active';
    } else if (slot !== existing.slot && getSlotController(slot) !== existing.controller) {
      abortTtsController(slot);
    }
    return existing.promise;
  }

  const roleKey = resolveSpeakRole(text, role);
  const speed = Math.min(Math.max(ttsRateFor(roleKey) * rateMultiplier, 0.5), 2.0);
  const voice = getVoiceOverride(roleKey) || undefined;
  const generation = cacheGeneration;
  const controller = startTtsController(slot);
  const signal = controller?.signal;
  const isStale = () => Boolean(signal?.aborted) || generation !== cacheGeneration;

  const entry = {
    promise: null,
    controller,
    generation,
    slot,
  };

  const req = fetch('/api/tts/speak', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Diglota-Request': '1',
    },
    body: JSON.stringify({
      text,
      role: roleKey,
      voice,
      speed: Number(speed.toFixed(2)),
      lang: roleKey === 'target' ? targetCode() : undefined,
    }),
    signal,
  }).then(async (res) => {
    if (!res.ok) {
      if (isStale()) throw createAbortError();
      let detail = `HTTP ${res.status}`;
      try {
        const data = await res.json();
        if (data?.detail) detail = data.detail;
      } catch (err) {
        logWarn('speech', 'Failed to parse TTS error response', err, { status: res.status });
      }
      if (isStale()) throw createAbortError();
      throw new Error(detail);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    if (isStale()) {
      try { URL.revokeObjectURL(url); } catch (err) {
        logWarn('speech', 'Failed to revoke stale TTS audio URL', err);
      }
      throw createAbortError();
    }
    while (prefetchCache.size >= MAX_PREFETCH_ENTRIES) {
      const oldestKey = prefetchCache.keys().next().value;
      const oldestUrl = prefetchCache.get(oldestKey);
      prefetchCache.delete(oldestKey);
      if (oldestUrl && oldestUrl !== activeAudioUrl) {
        try { URL.revokeObjectURL(oldestUrl); } catch (err) {
          logWarn('speech', 'Failed to revoke evicted TTS audio URL', err);
        }
      }
    }
    prefetchCache.set(key, url);
    return url;
  }).finally(() => {
    if (prefetchInflight.get(key) === entry) {
      prefetchInflight.delete(key);
    }
    clearTtsControllerIfCurrent(entry.slot, controller);
  });

  entry.promise = req;
  prefetchInflight.set(key, entry);
  return req;
}

function playAudioUrl(url, isValid) {
  return new Promise((resolve) => {
    if (!isValid()) {
      resolve({ status: 'canceled' });
      return;
    }
    const prevFinish = activeFinish;
    activeFinish = null;
    stopActiveAudio();
    if (typeof prevFinish === 'function') {
      try { prevFinish({ status: 'canceled' }); } catch (err) {
        logWarn('speech', 'Failed to settle previous audio playback', err);
      }
    }
    const audio = new Audio(url);
    activeAudio = audio;
    activeAudioUrl = url;
    let settled = false;
    const finish = (result) => {
      if (settled) return;
      settled = true;
      if (activeFinish === finish) activeFinish = null;
      if (activeAudio === audio) {
        audio.onended = null;
        audio.onerror = null;
        activeAudio = null;
      }
      resolve(result);
    };
    activeFinish = finish;
    audio.onended = () => finish({ status: 'ok' });
    audio.onerror = () => finish({ status: 'error', error: 'audio-playback-failed' });
    try {
      const playPromise = audio.play();
      if (playPromise && typeof playPromise.catch === 'function') {
        playPromise.catch((err) => {
          if (!isValid()) finish({ status: 'canceled' });
          else finish({ status: 'error', error: err?.message || 'audio-play-rejected' });
        });
      }
    } catch (err) {
      finish({ status: 'error', error: err?.message || 'audio-play-threw' });
    }
  });
}

async function speakRunAsync(run, token, { needsCancel = false } = {}) {
  const text = String(run?.text || '').trim();
  if (!text || reader.token !== token) return { status: 'canceled' };
  const role = run.role || 'target';

  if (useNeuralTts()) {
    try {
      const url = await fetchTtsAudioUrl(text, role, reader.rate, { slot: 'active' });
      if (reader.token !== token) return { status: 'canceled' };
      const res = await playAudioUrl(url, () => reader.token === token);
      if (res.status === 'ok' || res.status === 'canceled') return res;
      throw new Error(res.error || 'audio playback error');
    } catch (err) {
      if (reader.token !== token || isAbortError(err)) return { status: 'canceled' };
      if (!fallbackWarned) {
        fallbackWarned = true;
        toast(`Neural TTS unavailable (${err.message}); using browser voice.`);
      }
    }
  }

  const wordRanges = buildWordRanges(run);
  const chunks = chunkTextForSpeech(text, { role });
  for (let c = 0; c < chunks.length; c += 1) {
    if (reader.token !== token) return { status: 'canceled' };
    const chunk = chunks[c];
    const res = await speakChunkWebSpeech(chunk.text, role, reader.rate, token, {
      needsCancel: needsCancel && c === 0,
      onBoundary: (charIdx) => highlightWordAt(wordRanges, chunk.offset + charIdx),
    });
    if (res.status === 'error' || res.status === 'canceled') {
      return res;
    }
  }
  return { status: 'ok' };
}

function joinRunText(existing, addition, role) {
  if (!existing) return addition;
  if (!addition) return existing;
  const nonSpaced = !isWordSpaced(role) || isNonSpacedRole(role, `${existing}${addition}`);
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

function highlight(node, { paused = false } = {}) {
  if (reader.node && reader.node !== node) {
    reader.node.classList.remove('speaking', 'speaking-paused');
  }
  if (!node || paused) {
    clearRunAndWordHighlights();
  }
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
  speakSeq += 1;
  cancelActiveSpeech();
  if (reader.node) highlight(reader.node, { paused: true });
  syncPlayerUi();
}

export function resumeReading() {
  if (reader.state === 'playing') return;
  const sentences = $$('#prose .sent');
  if (!sentences.length) { toast('Nothing to read here'); return; }
  const target = reader.node && sentences.includes(reader.node) ? reader.node : sentences[0];
  const startRun = target === reader.node ? reader.runIndex : 0;
  readAloud(target, { startRun });
}

export function stopReading() {
  reader.state = 'idle';
  reader.token += 1;
  speakSeq += 1;
  reader.index = -1;
  reader.runIndex = 0;
  reader.total = 0;
  cancelActiveSpeech();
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
  reader.runIndex = 0;
  reader.total = sentences.length;

  if (reader.state === 'paused') {
    highlight(sentence, { paused: true });
    sentence.scrollIntoView?.({ block: 'center', behavior: 'smooth' });
    syncPlayerUi();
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
  persistPref('readRate', reader.rate);
  clearPrefetchCache();
  syncPlayerUi();
  if (reader.state === 'playing' && reader.node) {
    readAloud(reader.node, { startRun: reader.runIndex });
  }
  return reader.rate;
}

export function cycleReadRate() {
  const idx = RATE_STEPS.indexOf(reader.rate);
  reader.rate = RATE_STEPS[(idx + 1) % RATE_STEPS.length];
  persistPref('readRate', reader.rate);
  clearPrefetchCache();
  syncPlayerUi();
  if (reader.state === 'playing' && reader.node) {
    readAloud(reader.node, { startRun: reader.runIndex });
  }
}

export function toggleReadTargetOnly() {
  reader.targetOnly = !reader.targetOnly;
  persistPref('readTargetOnly', reader.targetOnly);
  syncPlayerUi();
  if (reader.state === 'playing' && reader.node) {
    readAloud(reader.node, { startRun: reader.runIndex });
  }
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
  if (nextRun && nextRun.text) {
    fetchTtsAudioUrl(nextRun.text, nextRun.role, reader.rate, { slot: 'prefetch' }).catch((err) => {
      if (isAbortError(err)) return { status: 'canceled' };
      logWarn('speech', 'TTS prefetch failed', err);
      return null;
    });
  } else {
    abortTtsController('prefetch');
  }
}

export async function readAloud(fromNode, { startRun = 0 } = {}) {
  const sentences = $$('#prose .sent');
  if (!sentences.length) { toast('Nothing to read here'); return; }

  const neural = useNeuralTts();
  if (!neural && (typeof window === 'undefined' || !window.speechSynthesis)) {
    toast('This browser has no speech synthesis', 'err');
    return;
  }

  reader.token += 1;
  speakSeq += 1;
  const myToken = reader.token;
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  const hadActiveSynth = Boolean(synth && (synth.speaking || synth.pending));
  cancelActiveSpeech({ synth: !hadActiveSynth, audio: true });

  const start = fromNode ? Math.max(sentences.indexOf(fromNode), 0) : 0;
  reader.state = 'playing';
  reader.total = sentences.length;
  reader.index = start;
  reader.runIndex = Math.max(0, Number(startRun) || 0);
  syncPlayerUi();

  if (!neural) {
    await ensureVoicesLoaded();
    if (reader.token !== myToken) return;
    if (!targetVoice && !missingVoiceWarned) {
      missingVoiceWarned = true;
      toast(`No ${targetName()} voice is installed. Using the default.`);
    }
  }

  let spokeAnyRun = false;
  let needsCancel = hadActiveSynth;

  for (let i = start; i < sentences.length; i += 1) {
    if (reader.state !== 'playing' || reader.token !== myToken) return;
    const sentence = sentences[i];
    const runs = sentenceRuns(sentence, { targetOnly: reader.targetOnly });
    if (!runs.length) continue;

    reader.index = i;
    const initialRun = i === start
      ? Math.min(Math.max(0, reader.runIndex), runs.length - 1)
      : 0;
    reader.runIndex = initialRun;

    highlight(sentence, { paused: false });
    syncPlayerUi();
    sentence.scrollIntoView?.({ block: 'center', behavior: 'smooth' });

    for (let r = initialRun; r < runs.length; r += 1) {
      if (reader.token !== myToken || reader.state !== 'playing') return;
      reader.runIndex = r;
      const run = runs[r];
      highlightRun(run);
      spokeAnyRun = true;

      const speakPromise = speakRunAsync(run, myToken, { needsCancel });
      prefetchNextRun(sentences, i, r, runs);
      const result = await speakPromise;
      needsCancel = false;
      if (reader.token !== myToken) return;

      if (result.status === 'error') {
        reader.state = 'paused';
        highlight(sentence, { paused: true });
        syncPlayerUi();
        toast(`Speech synthesis error (${result.error || 'audio failed'}). Playback paused.`, 'err');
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
    toast(`No ${targetName()} phrases to read here`);
  }
  stopReading();
}

export function toggleReading() {
  if (reader.state === 'playing') pauseReading();
  else if (reader.state === 'paused') resumeReading();
  else readAloud(reader.node || null, { startRun: reader.runIndex });
}

export function speak(text, roleOrOptions = 'target') {
  const cleaned = String(text ?? '').trim();
  if (!cleaned) return;

  const opts = typeof roleOrOptions === 'string'
    ? { role: roleOrOptions }
    : (roleOrOptions && typeof roleOrOptions === 'object' ? roleOrOptions : {});
  const role = resolveSpeakRole(cleaned, opts.role || 'target');
  const rate = Number.isFinite(Number(opts.rate)) ? Number(opts.rate) : reader.rate;

  if (reader.state === 'playing') {
    pauseReading();
  }

  speakSeq += 1;
  const mySeq = speakSeq;
  const isValid = () => speakSeq === mySeq;

  if (useNeuralTts()) {
    cancelActiveSpeech();
    fetchTtsAudioUrl(cleaned, role, rate, { slot: 'snippet' })
      .then((url) => {
        if (!isValid()) return null;
        return playAudioUrl(url, isValid);
      })
      .then((res) => {
        if (!isValid() || !res || res.status === 'ok' || res.status === 'canceled') return;
        throw new Error(res.error || 'audio error');
      })
      .catch((err) => {
        if (!isValid() || isAbortError(err)) return;
        if (!fallbackWarned) {
          fallbackWarned = true;
          toast(`Neural TTS unavailable (${err.message}); using browser voice.`);
        }
        speakViaWebSpeech(cleaned, role, rate, isValid);
      });
    return;
  }

  speakViaWebSpeech(cleaned, role, rate, isValid);
}

function speakViaWebSpeech(cleaned, role, rate, isValid) {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  if (!synth) {
    toast('This browser has no speech synthesis', 'err');
    return;
  }

  const runSpeak = () => {
    if (!isValid()) return;
    const utterance = utteranceFor(cleaned, role, rate);
    activeUtterance = utterance;
    utterance.onend = () => {
      if (activeUtterance === utterance) activeUtterance = null;
    };
    utterance.onerror = (event) => {
      if (activeUtterance === utterance) activeUtterance = null;
      const errCode = String(event?.error || '').toLowerCase();
      if (errCode && !CANCELED_ERRORS.has(errCode)) {
        toast(`Speech error (${errCode})`, 'err');
      }
    };
    scheduleSpeakWithCancelGuard(synth, isValid, () => {
      synth.speak(utterance);
    });
    if (role === 'target' && !targetVoice && !missingVoiceWarned) {
      missingVoiceWarned = true;
      toast(`No ${targetName()} voice is installed. Using the default.`);
    }
  };

  const immediateVoices = typeof synth.getVoices === 'function' ? synth.getVoices() : [];
  if (Array.isArray(immediateVoices) && immediateVoices.length > 0) {
    pickVoice();
    runSpeak();
    return;
  }

  ensureVoicesLoaded().then(() => {
    runSpeak();
  });
}

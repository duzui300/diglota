/**
 * Read-aloud player bar DOM bindings and UI synchronization.
 */

import { $, escapeHtml } from '../lib/dom.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { onReadingModeChanged } from '../lib/events.js';
import {
  getLanguagePair,
  getVoiceOverride,
  listVoicesFor,
  setVoiceOverride,
} from '../lib/language.js';
import {
  clearPrefetchCache,
  formatRateLabel,
  getTargetVoice,
  getTtsConfig,
  pickVoice,
  registerVoicesSyncedHook,
} from '../lib/speech-engine.js';
import {
  cycleReadRate,
  handlePageUnload,
  readAloud,
  reader,
  registerPlayerHooks,
  setReadTargetOnly,
  stepReading,
  stopReading,
  toggleReadTargetOnly,
  toggleReading,
} from '../lib/speech-reader.js';

export const PLAYER_TOGGLE_ARIA_LABELS = Object.freeze({
  play: 'Play read aloud (R)',
  pause: 'Pause read aloud (R)',
});

export function formatPlaybackSpeedAriaLabel(label) {
  return `Playback speed ${label}`;
}

let playerWired = false;
let unloadBound = false;
let eventsBound = false;
let voicesChangedBound = false;

export function syncPlayerVoiceOptions() {
  if (typeof document === 'undefined') return;
  const select = $('#player-voice');
  if (!select) return;

  const ttsConfig = getTtsConfig();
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
    const targetVoice = getTargetVoice();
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

export function syncPlayerUi() {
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
    toggleBtn.setAttribute(
      'aria-label',
      playing ? PLAYER_TOGGLE_ARIA_LABELS.pause : PLAYER_TOGGLE_ARIA_LABELS.play,
    );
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
    rateBtn.setAttribute('aria-label', formatPlaybackSpeedAriaLabel(label));
  }

  const targetBtn = $('#player-target-only');
  if (targetBtn) {
    targetBtn.classList.toggle('active', reader.targetOnly);
    targetBtn.setAttribute('aria-pressed', String(reader.targetOnly));
  }

  syncPlayerVoiceOptions();
}

export function wirePlayerControls() {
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

function bindGlobalSpeechEvents() {
  if (typeof window === 'undefined' || typeof window.addEventListener !== 'function') return;

  if (!unloadBound) {
    unloadBound = true;
    window.addEventListener('beforeunload', handlePageUnload);
    window.addEventListener('pagehide', handlePageUnload);
  }

  if (!eventsBound) {
    eventsBound = true;
    onReadingModeChanged((event) => {
      const mode = event?.detail?.readingMode;
      setReadTargetOnly(mode === 'target');
    });
  }
}

registerPlayerHooks({
  onUiSync: syncPlayerUi,
  onVoicesSync: syncPlayerVoiceOptions,
});
registerVoicesSyncedHook(syncPlayerVoiceOptions);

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
  if (typeof document !== 'undefined' && document.body?.classList?.contains('reading-mode-target')) {
    reader.targetOnly = true;
  }
  bindGlobalSpeechEvents();
  wirePlayerControls();
}

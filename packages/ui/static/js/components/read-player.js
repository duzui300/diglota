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
  normalizeLocaleTag,
  partitionVoicesFor,
  setVoiceOverride,
  targetName,
} from '../lib/language.js';
import {
  clearPrefetchCache,
  formatRateLabel,
  getTargetVoice,
  getTtsConfig,
  notifyVoicesSynced,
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
  const flatValues = [];
  const htmlParts = [];
  const sigParts = [];

  const pushOption = (value, label) => {
    flatValues.push(value);
    sigParts.push(`${value}=${label}`);
    htmlParts.push(`<option value="${escapeHtml(value)}">${escapeHtml(label)}</option>`);
  };

  const pushGroup = (groupLabel, items) => {
    if (!items.length) return;
    sigParts.push(`[${groupLabel}]`);
    const optsHtml = items.map((item) => {
      flatValues.push(item.value);
      sigParts.push(`${item.value}=${item.label}`);
      return `<option value="${escapeHtml(item.value)}">${escapeHtml(item.label)}</option>`;
    }).join('');
    htmlParts.push(`<optgroup label="${escapeHtml(groupLabel)}">${optsHtml}</optgroup>`);
  };

  if (ttsConfig.provider !== 'browser' && ttsConfig.ready) {
    const engineLabel = ttsConfig.provider === 'kokoro'
      ? 'Kokoro'
      : (ttsConfig.provider === 'openedai' ? 'OpenedAI' : (ttsConfig.provider === 'openai' ? 'OpenAI' : 'Neural'));
    pushOption('', `${engineLabel}: Auto`);
    const list = ttsConfig.remoteVoices.length ? ttsConfig.remoteVoices : [
      { id: 'alloy', name: 'Alloy' },
      { id: 'nova', name: 'Nova' },
      { id: 'shimmer', name: 'Shimmer' },
    ];
    for (const v of list) {
      const id = String(v.id || v.name || '').trim();
      if (!id) continue;
      pushOption(id, `${engineLabel}: ${v.name || id}`);
    }
    if (savedTarget && !flatValues.includes(savedTarget)) {
      pushOption(savedTarget, `${engineLabel}: ${savedTarget}`);
    }
  } else {
    const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
    const allVoices = synth && typeof synth.getVoices === 'function' ? synth.getVoices() : [];
    const { matching, other } = partitionVoicesFor(allVoices, 'target');
    const targetVoice = getTargetVoice();
    const autoLabel = targetVoice ? `Auto (${targetVoice.name})` : 'Auto (Browser)';
    pushOption('', autoLabel);

    const toVoiceOption = (v) => {
      const val = v.voiceURI || v.name;
      if (!val) return null;
      const normLang = normalizeLocaleTag(v.lang);
      const langTag = normLang ? ` (${normLang})` : '';
      return { value: val, label: `${v.name || val}${langTag}` };
    };
    const matchingOpts = matching.slice(0, 32).map(toVoiceOption).filter(Boolean);
    const otherOpts = other.slice(0, 48).map(toVoiceOption).filter(Boolean);
    pushGroup(`${targetName()} voices`, matchingOpts);
    pushGroup('Other browser voices', otherOpts);

    if (savedTarget && !flatValues.includes(savedTarget)) {
      pushOption(savedTarget, savedTarget);
    }
  }

  const signature = sigParts.join('|');
  if (select.dataset.sig !== signature) {
    select.innerHTML = htmlParts.join('');
    select.dataset.sig = signature;
  }
  select.value = flatValues.includes(savedTarget) ? savedTarget : '';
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
        notifyVoicesSynced(window.speechSynthesis.getVoices?.() || []);
      });
    }
  }
  if (typeof document !== 'undefined' && document.body?.classList?.contains('reading-mode-target')) {
    reader.targetOnly = true;
  }
  bindGlobalSpeechEvents();
  wirePlayerControls();
}

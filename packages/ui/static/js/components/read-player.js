/**
 * Read-aloud player bar DOM bindings, bilingual Voices popover, and UI synchronization.
 */

import { $, escapeHtml } from '../lib/dom.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { onReadingModeChanged } from '../lib/events.js';
import { KOKORO_BROWSER_VOICES } from '../lib/browser-neural-tts.js';
import {
  baseName,
  buildBrowserVoiceGroups,
  getVoiceOverride,
  isOnlineBrowserVoice,
  partitionVoicesFor,
  setVoiceOverride,
  targetName,
} from '../lib/language.js';
import {
  cancelActiveSpeech,
  clearPrefetchCache,
  formatRateLabel,
  getBaseVoice,
  getSpeechPair,
  getTargetVoice,
  getTtsConfig,
  hasSuspendedAudio,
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

function engineLabelFor(provider) {
  if (provider === 'browser_neural') return 'Kokoro ONNX';
  if (provider === 'kokoro') return 'Kokoro';
  if (provider === 'openedai') return 'OpenedAI';
  if (provider === 'openai') return 'OpenAI';
  return 'Neural';
}

function populateRoleSelect(select, role, { ttsConfig, pair, allBrowserVoices }) {
  if (!select) return;
  const isBase = role === 'base';
  const langLabel = isBase ? baseName(pair) : targetName(pair);
  const labelEl = isBase ? $('#player-base-voice-label') : $('#player-voice-label');
  if (labelEl) labelEl.textContent = `${langLabel} voice`;
  select.setAttribute('aria-label', `${langLabel} voice`);

  const savedVoice = getVoiceOverride(role, pair.id);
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
    const engineLabel = engineLabelFor(ttsConfig.provider);
    pushOption('', `${engineLabel}: Auto`);
    const list = ttsConfig.remoteVoices.length
      ? ttsConfig.remoteVoices
      : (ttsConfig.provider === 'browser_neural'
        ? KOKORO_BROWSER_VOICES
        : [
          { id: 'alloy', name: 'Alloy' },
          { id: 'nova', name: 'Nova' },
          { id: 'shimmer', name: 'Shimmer' },
        ]);
    for (const v of list) {
      const id = String(v.id || v.name || '').trim();
      if (!id) continue;
      pushOption(id, `${engineLabel}: ${v.name || id}`);
    }
    if (savedVoice && !flatValues.includes(savedVoice)) {
      pushOption(savedVoice, `${engineLabel}: ${savedVoice}`);
    }
  } else {
    const partitioned = partitionVoicesFor(allBrowserVoices, role, { pair });
    const pickedVoice = isBase ? getBaseVoice() : getTargetVoice();
    const autoLabel = pickedVoice
      ? `Auto (${pickedVoice.name}${isOnlineBrowserVoice(pickedVoice) ? ' · Online' : ''})`
      : 'Auto (Browser)';
    pushOption('', autoLabel);

    for (const group of buildBrowserVoiceGroups(partitioned, langLabel)) {
      pushGroup(group.label, group.options);
    }

    if (savedVoice && !flatValues.includes(savedVoice)) {
      pushOption(savedVoice, savedVoice);
    }
  }

  const signature = sigParts.join('|');
  if (select.dataset.sig !== signature) {
    select.innerHTML = htmlParts.join('');
    select.dataset.sig = signature;
  }
  select.value = flatValues.includes(savedVoice) ? savedVoice : '';
}

export function closeVoicesPopover({ restoreFocus = false } = {}) {
  const pop = $('#player-voices-popover');
  const btn = $('#player-voices-btn');
  if (pop) pop.hidden = true;
  if (btn) {
    btn.setAttribute('aria-expanded', 'false');
    btn.classList.remove('active');
    if (restoreFocus && typeof btn.focus === 'function') {
      btn.focus();
    }
  }
}

function toggleVoicesPopover() {
  const pop = $('#player-voices-popover');
  const btn = $('#player-voices-btn');
  if (!pop || !btn) return;
  const opening = pop.hidden;
  pop.hidden = !opening;
  btn.setAttribute('aria-expanded', String(opening));
  btn.classList.toggle('active', opening);
  if (opening) {
    syncPlayerVoiceOptions();
    const targetSel = $('#player-voice');
    if (targetSel && typeof targetSel.focus === 'function') {
      targetSel.focus();
    }
  }
}

export function syncPlayerVoiceOptions() {
  if (typeof document === 'undefined') return;
  const targetSel = $('#player-voice');
  const baseSel = $('#player-base-voice');
  if (!targetSel && !baseSel) return;

  const ttsConfig = getTtsConfig();
  const pair = getSpeechPair();
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  const allBrowserVoices = synth && typeof synth.getVoices === 'function' ? synth.getVoices() : [];

  populateRoleSelect(targetSel, 'target', { ttsConfig, pair, allBrowserVoices });
  populateRoleSelect(baseSel, 'base', { ttsConfig, pair, allBrowserVoices });
}

export function syncPlayerUi() {
  if (typeof document === 'undefined') return;
  const open = reader.state !== 'idle';
  const playing = reader.state === 'playing';

  const headerBtn = $('#btn-read-aloud');
  if (headerBtn) {
    headerBtn.textContent = playing ? 'Pause' : (reader.state === 'paused' ? 'Resume' : 'Read aloud');
    headerBtn.classList.toggle('active', open);
    headerBtn.setAttribute('aria-pressed', String(playing));
  }

  const bar = $('#read-player');
  if (bar) bar.hidden = !open;
  document.body.classList.toggle('read-player-open', open);
  if (!open) {
    closeVoicesPopover();
  }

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
    const tName = targetName(getSpeechPair());
    targetBtn.textContent = `${tName} only`;
    targetBtn.title = `Read only ${tName} phrases aloud`;
    targetBtn.classList.toggle('active', reader.targetOnly);
    targetBtn.setAttribute('aria-pressed', String(reader.targetOnly));
  }

  syncPlayerVoiceOptions();
}

function handleOptimisticVoiceChange(role, selectEl) {
  const nextVoice = selectEl.value || '';
  const updated = setVoiceOverride(role, nextVoice, getSpeechPair().id);
  pickVoice();
  clearPrefetchCache();
  if (hasSuspendedAudio()) {
    reader.token += 1;
    cancelActiveSpeech();
  }
  if (reader.state === 'playing' && reader.node) {
    readAloud(reader.node, { startRun: reader.runIndex });
  }
  api('/api/settings', { method: 'POST', body: { tts_voices: updated } }).catch((err) => {
    logWarn('speech', 'Failed to persist voice override to server', err);
  });
}

export function wirePlayerControls() {
  if (playerWired || typeof document === 'undefined') return;
  playerWired = true;
  $('#player-prev')?.addEventListener('click', () => stepReading(-1));
  $('#player-toggle')?.addEventListener('click', toggleReading);
  $('#player-next')?.addEventListener('click', () => stepReading(1));
  $('#player-rate')?.addEventListener('click', cycleReadRate);
  $('#player-target-only')?.addEventListener('click', toggleReadTargetOnly);
  $('#player-stop')?.addEventListener('click', () => {
    closeVoicesPopover();
    stopReading();
  });

  const voicesBtn = $('#player-voices-btn');
  if (voicesBtn) {
    voicesBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      toggleVoicesPopover();
    });
  }

  const voiceSel = $('#player-voice');
  if (voiceSel) {
    voiceSel.addEventListener('change', () => handleOptimisticVoiceChange('target', voiceSel));
  }
  const baseVoiceSel = $('#player-base-voice');
  if (baseVoiceSel) {
    baseVoiceSel.addEventListener('change', () => handleOptimisticVoiceChange('base', baseVoiceSel));
  }

  document.addEventListener?.('click', (event) => {
    const pop = $('#player-voices-popover');
    if (!pop || pop.hidden) return;
    const btn = $('#player-voices-btn');
    const target = event?.target;
    if (target && (pop.contains?.(target) || btn?.contains?.(target))) return;
    closeVoicesPopover();
  });

  document.addEventListener?.('keydown', (event) => {
    if (event?.key !== 'Escape') return;
    const pop = $('#player-voices-popover');
    if (!pop || pop.hidden) return;
    event.preventDefault?.();
    event.stopPropagation?.();
    closeVoicesPopover({ restoreFocus: true });
  });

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

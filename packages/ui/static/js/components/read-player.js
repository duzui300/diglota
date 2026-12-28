/**
 * Read-aloud player bar DOM bindings, bilingual Voices popover, and UI synchronization.
 */

import { $ } from '../lib/dom.js';
import { isAriaDisabled, setAriaDisabled } from '../lib/busy-action.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { onReadingModeChanged } from '../lib/events.js';
import { bindOverlayFocus, restoreFocus } from '../lib/focus.js';
import {
  KOKORO_BROWSER_VOICES,
  getBrowserNeuralState,
  subscribeBrowserNeuralState,
} from '../lib/browser-neural-tts.js';
import {
  DEFAULT_REMOTE_VOICES,
  buildNeuralVoiceSelectOptions,
  engineLabelFor,
  fillGroupedSelect,
} from '../lib/voice-picker.js';
import {
  baseCode,
  baseName,
  buildBrowserVoiceGroups,
  getVoiceOverride,
  isOnlineBrowserVoice,
  partitionVoicesFor,
  setVoiceOverride,
  targetCode,
  targetName,
} from '../lib/language.js';
import {
  cancelActiveSpeech,
  clearPrefetchCache,
  effectiveProviderForRole,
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
  PLAYER_TOGGLE_ARIA_LABELS,
  createDomReaderPresenter,
  formatPlaybackSpeedAriaLabel,
} from '../lib/speech-presenter.js';
import {
  cycleReadRate,
  handlePageUnload,
  readAloud,
  reader,
  registerPlayerHooks,
  registerReaderPresenter,
  setReadTargetOnly,
  stepReading,
  stopReading,
  toggleReadTargetOnly,
  toggleReading,
} from '../lib/speech-reader.js';

export { PLAYER_TOGGLE_ARIA_LABELS, formatPlaybackSpeedAriaLabel };

let playerWired = false;
let unloadBound = false;
let eventsBound = false;
let voicesChangedBound = false;
let neuralState = getBrowserNeuralState();
let compactMediaQuery = null;

function isCompactPlayerViewport() {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false;
  }
  if (!compactMediaQuery) {
    compactMediaQuery = window.matchMedia('(max-width: 620px)');
  }
  return Boolean(compactMediaQuery?.matches);
}

function moveCompactControls(compact, { actionsHost, inner, rateBtn, targetBtn, stopBtn }) {
  if (compact) {
    actionsHost.hidden = false;
    for (const btn of [rateBtn, targetBtn]) {
      if (btn && btn.parentElement !== actionsHost && typeof actionsHost.appendChild === 'function') {
        actionsHost.appendChild(btn);
      }
    }
    return;
  }
  actionsHost.hidden = true;
  for (const node of [rateBtn, targetBtn]) {
    if (!node || node.parentElement === inner) continue;
    if (stopBtn && stopBtn.parentElement === inner && typeof inner.insertBefore === 'function') {
      inner.insertBefore(node, stopBtn);
    } else if (typeof inner.appendChild === 'function') {
      inner.appendChild(node);
    }
  }
}

export function syncCompactPlayerLayout() {
  if (typeof document === 'undefined') return;
  const compact = isCompactPlayerViewport();
  const bar = $('#read-player');
  const inner = bar?.querySelector?.('.read-player-inner') || null;
  const pop = $('#player-voices-popover');
  const actionsHost = $('#player-options-actions');
  const voicesBtn = $('#player-voices-btn');
  const rateBtn = $('#player-rate');
  const targetBtn = $('#player-target-only');
  const stopBtn = $('#player-stop');

  bar?.classList?.toggle?.('is-compact', compact);

  if (voicesBtn) {
    voicesBtn.textContent = compact ? 'Options' : 'Voices';
    voicesBtn.title = compact
      ? 'Playback options: voices, speed, and target only'
      : 'Choose target and base voices';
  }
  if (pop) {
    pop.setAttribute?.('aria-label', compact ? 'Read aloud options' : 'Read aloud voices');
  }
  if (!actionsHost || !inner) return;
  moveCompactControls(compact, { actionsHost, inner, rateBtn, targetBtn, stopBtn });
}

function populateRoleSelect(select, role, { ttsConfig, pair, allBrowserVoices }) {
  if (!select) return false;
  const isBase = role === 'base';
  const langLabel = isBase ? baseName(pair) : targetName(pair);
  const labelEl = isBase ? $('#player-base-voice-label') : $('#player-voice-label');
  const provider = effectiveProviderForRole(role, pair);
  const isFallback = Boolean(
    ttsConfig.provider
    && ttsConfig.provider !== 'browser'
    && ttsConfig.ready !== false
    && provider === 'browser',
  );
  if (labelEl) {
    labelEl.textContent = isFallback ? `${langLabel} voice (Browser fallback)` : `${langLabel} voice`;
  }
  select.setAttribute('aria-label', `${langLabel} voice`);

  const savedVoice = getVoiceOverride(role, pair, provider);

  if (provider !== 'browser') {
    const engineLabel = engineLabelFor(provider);
    const langCode = isBase ? baseCode(pair) : targetCode(pair);
    const list = ttsConfig.remoteVoices.length
      ? ttsConfig.remoteVoices
      : (provider === 'browser_neural' ? KOKORO_BROWSER_VOICES : DEFAULT_REMOTE_VOICES);
    fillGroupedSelect(
      select,
      {
        autoLabel: `${engineLabel}: Auto`,
        ...buildNeuralVoiceSelectOptions(list, {
          langCode,
          langLabel,
          provider,
          labelPrefix: `${engineLabel}: `,
        }),
        allowUnknown: false,
      },
      savedVoice,
    );
    return false;
  }

  const partitioned = partitionVoicesFor(allBrowserVoices, role, { pair });
  const pickedVoice = isBase ? getBaseVoice() : getTargetVoice();
  const autoLabel = pickedVoice
    ? `${isFallback ? 'Browser fallback' : 'Auto'} (${pickedVoice.name}${isOnlineBrowserVoice(pickedVoice) ? ' · Online' : ''})`
    : (isFallback ? 'Auto (Browser fallback)' : 'Auto (Browser)');
  fillGroupedSelect(
    select,
    {
      autoLabel,
      groups: buildBrowserVoiceGroups(partitioned, langLabel),
      allowUnknown: false,
    },
    savedVoice,
  );
  return isFallback;
}

export function closeVoicesPopover({ restoreFocus: shouldRestoreFocus = false } = {}) {
  const pop = $('#player-voices-popover');
  const btn = $('#player-voices-btn');
  if (pop) pop.hidden = true;
  document.body?.classList?.remove('voices-popover-open');
  if (btn) {
    btn.setAttribute('aria-expanded', 'false');
    btn.classList.remove('active');
  }
  if (shouldRestoreFocus) {
    restoreFocus(btn);
  }
}

function toggleVoicesPopover() {
  const pop = $('#player-voices-popover');
  const btn = $('#player-voices-btn');
  if (!pop || !btn) return;
  const opening = pop.hidden;
  pop.hidden = !opening;
  document.body?.classList?.toggle('voices-popover-open', opening);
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

  const targetFallback = populateRoleSelect(targetSel, 'target', { ttsConfig, pair, allBrowserVoices });
  const baseFallback = populateRoleSelect(baseSel, 'base', { ttsConfig, pair, allBrowserVoices });
  const noteEl = $('#player-voices-note');
  if (noteEl) {
    if (targetFallback || baseFallback) {
      const engineLabel = engineLabelFor(ttsConfig.provider);
      const names = [];
      if (targetFallback) names.push(targetName(pair));
      if (baseFallback) names.push(baseName(pair));
      noteEl.hidden = false;
      noteEl.textContent = `${engineLabel} does not support ${names.join(' or ')}; using Browser Web Speech.`;
    } else {
      noteEl.hidden = true;
      noteEl.textContent = '';
    }
  }
}

function getDownloadingPercent() {
  const st = neuralState || getBrowserNeuralState();
  const pct = Number.isFinite(Number(st?.progress)) ? Math.round(Number(st.progress)) : 0;
  return (st?.status === 'downloading' && pct > 0 && pct < 100) ? pct : null;
}

function formatLoadingStatusText() {
  const pct = getDownloadingPercent();
  return pct !== null ? `Downloading voice ${pct}%` : 'Loading voice…';
}

function syncHeaderReadButton({ open, loading, playing }) {
  const headerBtn = $('#btn-read-aloud');
  if (!headerBtn) return;
  if (loading) {
    const pct = getDownloadingPercent();
    headerBtn.textContent = pct !== null ? `Loading ${pct}%` : 'Loading…';
    headerBtn.setAttribute?.('aria-busy', 'true');
  } else {
    headerBtn.textContent = playing ? 'Pause' : (reader.state === 'paused' ? 'Resume' : 'Read aloud');
    headerBtn.removeAttribute?.('aria-busy');
  }
  headerBtn.classList.toggle('active', open);
  headerBtn.setAttribute('aria-pressed', String(playing || loading));
}

function syncPlayerBarVisibility({ open, loading }) {
  const bar = $('#read-player');
  const active = document.activeElement;
  const hadFocusInBar = Boolean(
    !open && bar && !bar.hidden && active && (active === bar || bar.contains?.(active)),
  );
  if (bar) {
    bar.hidden = !open;
    bar.classList?.toggle('is-loading', loading);
  }
  document.body.classList.toggle('read-player-open', open);
  if (!open) {
    closeVoicesPopover();
    if (hadFocusInBar) restoreFocus($('#btn-read-aloud'));
  }
}

function syncPlayerToggleButton({ loading, playing }) {
  const toggleBtn = $('#player-toggle');
  if (!toggleBtn) return;
  if (loading) {
    toggleBtn.textContent = 'Loading…';
    toggleBtn.setAttribute('aria-label', PLAYER_TOGGLE_ARIA_LABELS.cancelLoading);
    toggleBtn.setAttribute?.('aria-busy', 'true');
    return;
  }
  toggleBtn.removeAttribute?.('aria-busy');
  toggleBtn.textContent = playing ? 'Pause' : 'Play';
  toggleBtn.setAttribute(
    'aria-label',
    playing ? PLAYER_TOGGLE_ARIA_LABELS.pause : PLAYER_TOGGLE_ARIA_LABELS.play,
  );
}

function syncPlayerPositionStatus(loading) {
  const posEl = $('#player-pos');
  if (!posEl) return;
  if (loading) {
    posEl.textContent = formatLoadingStatusText();
    return;
  }
  posEl.textContent = reader.total > 0 && reader.index >= 0
    ? `${reader.index + 1} / ${reader.total}`
    : '';
}

function syncPlayerNavButtons(loading) {
  const prevBtn = $('#player-prev');
  if (prevBtn) setAriaDisabled(prevBtn, loading || reader.index <= 0, { busy: loading });
  const nextBtn = $('#player-next');
  if (nextBtn) setAriaDisabled(nextBtn, loading || reader.total <= 0 || reader.index >= reader.total - 1, { busy: loading });
}

function syncPlayerRateAndModeControls() {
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
}

export function syncPlayerUi() {
  if (typeof document === 'undefined') return;
  const stateFlags = {
    open: reader.open,
    loading: reader.loading,
    playing: reader.active,
  };

  syncHeaderReadButton(stateFlags);
  syncPlayerBarVisibility(stateFlags);
  syncPlayerToggleButton(stateFlags);
  syncPlayerPositionStatus(stateFlags.loading);
  syncPlayerNavButtons(stateFlags.loading);
  syncPlayerRateAndModeControls();
  syncCompactPlayerLayout();
}

function handleOptimisticVoiceChange(role, selectEl) {
  const nextVoice = selectEl.value || '';
  const pair = getSpeechPair();
  const provider = effectiveProviderForRole(role, pair);
  const updated = setVoiceOverride(role, nextVoice, pair, provider);
  pickVoice();
  syncPlayerVoiceOptions();
  clearPrefetchCache();
  if (hasSuspendedAudio()) {
    reader.token += 1;
    cancelActiveSpeech();
  }
  if (reader.engaged && reader.node) {
    readAloud(reader.node, { startRun: reader.runIndex });
  }
  api('/api/settings', { method: 'POST', body: { tts_voices: updated } }).catch((err) => {
    logWarn('speech', 'Failed to persist voice override to server', err);
  });
}

export function wirePlayerControls() {
  if (playerWired || typeof document === 'undefined') return;
  playerWired = true;
  $('#player-prev')?.addEventListener('click', () => {
    if (isAriaDisabled($('#player-prev'))) return;
    stepReading(-1);
  });
  $('#player-toggle')?.addEventListener('click', toggleReading);
  $('#player-next')?.addEventListener('click', () => {
    if (isAriaDisabled($('#player-next'))) return;
    stepReading(1);
  });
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

  const voicesPopover = $('#player-voices-popover');
  if (voicesPopover) {
    bindOverlayFocus(voicesPopover, {
      onEscape: (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        closeVoicesPopover({ restoreFocus: true });
      },
    });
  }

  document.addEventListener?.('click', (event) => {
    const pop = $('#player-voices-popover');
    if (!pop || pop.hidden) return;
    const btn = $('#player-voices-btn');
    const target = event?.target;
    if (target && (pop.contains?.(target) || btn?.contains?.(target))) return;
    closeVoicesPopover();
  });

  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    compactMediaQuery = compactMediaQuery || window.matchMedia('(max-width: 620px)');
    const onCompactChange = () => syncCompactPlayerLayout();
    if (typeof compactMediaQuery.addEventListener === 'function') {
      compactMediaQuery.addEventListener('change', onCompactChange);
    } else if (typeof compactMediaQuery.addListener === 'function') {
      compactMediaQuery.addListener(onCompactChange);
    }
  }

  syncPlayerUi();
  syncPlayerVoiceOptions();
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

registerReaderPresenter(createDomReaderPresenter());
registerPlayerHooks({
  onUiSync: syncPlayerUi,
  onVoicesSync: syncPlayerVoiceOptions,
});
registerVoicesSyncedHook(syncPlayerVoiceOptions);
subscribeBrowserNeuralState((snapshot) => {
  neuralState = snapshot;
  if (reader.state === 'loading') {
    syncPlayerUi();
  }
});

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

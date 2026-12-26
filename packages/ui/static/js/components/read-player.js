/**
 * Read-aloud player bar DOM bindings, bilingual Voices popover, and UI synchronization.
 */

import { $, $$, scrollIntoViewRespectingMotion } from '../lib/dom.js';
import { isAriaDisabled, setAriaDisabled } from '../lib/busy-action.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { onReadingModeChanged } from '../lib/events.js';
import { bindOverlayFocus, restoreFocus } from '../lib/focus.js';
import {
  KOKORO_BROWSER_VOICES,
  getBrowserNeuralState,
  isKokoroLangSupported,
  subscribeBrowserNeuralState,
} from '../lib/browser-neural-tts.js';
import {
  DEFAULT_REMOTE_VOICES,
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
  registerReaderPresenter,
  setReadTargetOnly,
  stepReading,
  stopReading,
  toggleReadTargetOnly,
  toggleReading,
} from '../lib/speech-reader.js';

export const PLAYER_TOGGLE_ARIA_LABELS = Object.freeze({
  play: 'Play read aloud (R)',
  pause: 'Pause read aloud (R)',
  cancelLoading: 'Cancel loading read aloud',
});

export function formatPlaybackSpeedAriaLabel(label) {
  return `Playback speed ${label}`;
}

let playerWired = false;
let unloadBound = false;
let eventsBound = false;
let voicesChangedBound = false;
let activeRunNodes = [];
let activeWordNode = null;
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

  if (compact) {
    actionsHost.hidden = false;
    if (rateBtn && rateBtn.parentElement !== actionsHost && typeof actionsHost.appendChild === 'function') {
      actionsHost.appendChild(rateBtn);
    }
    if (targetBtn && targetBtn.parentElement !== actionsHost && typeof actionsHost.appendChild === 'function') {
      actionsHost.appendChild(targetBtn);
    }
  } else {
    actionsHost.hidden = true;
    const insertBeforeStop = (node) => {
      if (!node || node.parentElement === inner) return;
      if (stopBtn && stopBtn.parentElement === inner && typeof inner.insertBefore === 'function') {
        inner.insertBefore(node, stopBtn);
      } else if (typeof inner.appendChild === 'function') {
        inner.appendChild(node);
      }
    };
    insertBeforeStop(rateBtn);
    insertBeforeStop(targetBtn);
  }
}

function clearRunAndWordHighlightsDom() {
  for (const node of activeRunNodes) {
    node?.classList?.remove('speaking-run');
  }
  activeRunNodes = [];
  if (activeWordNode) {
    activeWordNode.classList?.remove('speaking-word');
    activeWordNode = null;
  }
}

function createDomReaderPresenter() {
  return {
    getSentences() {
      return typeof document !== 'undefined' ? $$('#prose .sent') : [];
    },
    scrollSentenceIntoView(sentence) {
      if (!sentence || typeof sentence.getBoundingClientRect !== 'function' || typeof window === 'undefined') {
        scrollIntoViewRespectingMotion(sentence, { block: 'nearest', behavior: 'smooth' });
        return;
      }
      const rect = sentence.getBoundingClientRect();
      const bar = $('#reader-bar');
      const player = $('#read-player');
      const barRect = bar && !bar.hidden ? bar.getBoundingClientRect() : null;
      const playerRect = player && !player.hidden ? player.getBoundingClientRect() : null;
      const safeTop = barRect && barRect.bottom > 0 ? barRect.bottom + 8 : 12;
      const safeBottom = playerRect && playerRect.top > 0
        ? Math.min(window.innerHeight, playerRect.top - 8)
        : window.innerHeight - 12;
      if (rect.top >= safeTop && rect.bottom <= safeBottom) {
        return;
      }
      scrollIntoViewRespectingMotion(sentence, { block: 'nearest', behavior: 'smooth' });
    },
    highlightSentence(prevNode, nextNode, { paused = false } = {}) {
      if (prevNode && prevNode !== nextNode) {
        prevNode.classList?.remove('speaking', 'speaking-paused');
      }
      if (nextNode) {
        nextNode.classList?.add('speaking');
        nextNode.classList?.toggle('speaking-paused', paused);
      }
    },
    setSentencePaused(node, paused) {
      if (!node) return;
      node.classList?.add('speaking');
      node.classList?.toggle('speaking-paused', Boolean(paused));
    },
    highlightRun(run) {
      clearRunAndWordHighlightsDom();
      if (!run || !Array.isArray(run.nodes)) return;
      for (const node of run.nodes) {
        if (node && node.classList) {
          node.classList.add('speaking-run');
          activeRunNodes.push(node);
        }
      }
    },
    highlightWord(hit) {
      if (hit === activeWordNode) return;
      if (activeWordNode) activeWordNode.classList?.remove('speaking-word');
      activeWordNode = hit || null;
      if (activeWordNode) activeWordNode.classList?.add('speaking-word');
    },
    clearWordHighlight() {
      if (activeWordNode) {
        activeWordNode.classList?.remove('speaking-word');
        activeWordNode = null;
      }
    },
    clearRunAndWordHighlights: clearRunAndWordHighlightsDom,
  };
}

function effectiveProviderForRole(ttsConfig, role, pair) {
  if (!ttsConfig || ttsConfig.provider === 'browser' || !ttsConfig.ready) {
    return 'browser';
  }
  if (ttsConfig.provider === 'browser_neural') {
    const roleLang = role === 'base' ? baseCode(pair) : targetCode(pair);
    if (!isKokoroLangSupported(roleLang)) {
      return 'browser';
    }
  }
  return ttsConfig.provider;
}

function populateRoleSelect(select, role, { ttsConfig, pair, allBrowserVoices }) {
  if (!select) return;
  const isBase = role === 'base';
  const langLabel = isBase ? baseName(pair) : targetName(pair);
  const labelEl = isBase ? $('#player-base-voice-label') : $('#player-voice-label');
  if (labelEl) labelEl.textContent = `${langLabel} voice`;
  select.setAttribute('aria-label', `${langLabel} voice`);

  const provider = effectiveProviderForRole(ttsConfig, role, pair);
  const savedVoice = getVoiceOverride(role, pair.id, provider);

  if (provider !== 'browser') {
    const engineLabel = engineLabelFor(provider);
    const list = ttsConfig.remoteVoices.length
      ? ttsConfig.remoteVoices
      : (provider === 'browser_neural' ? KOKORO_BROWSER_VOICES : DEFAULT_REMOTE_VOICES);
    const flatOptions = list
      .map((v) => {
        const id = String(v.id || v.name || '').trim();
        return id ? { value: id, label: `${engineLabel}: ${v.name || id}` } : null;
      })
      .filter(Boolean);
    fillGroupedSelect(
      select,
      {
        autoLabel: `${engineLabel}: Auto`,
        flatOptions,
        allowUnknown: false,
      },
      savedVoice,
    );
    return;
  }

  const partitioned = partitionVoicesFor(allBrowserVoices, role, { pair });
  const pickedVoice = isBase ? getBaseVoice() : getTargetVoice();
  const autoLabel = pickedVoice
    ? `Auto (${pickedVoice.name}${isOnlineBrowserVoice(pickedVoice) ? ' · Online' : ''})`
    : 'Auto (Browser)';
  fillGroupedSelect(
    select,
    {
      autoLabel,
      groups: buildBrowserVoiceGroups(partitioned, langLabel),
      allowUnknown: false,
    },
    savedVoice,
  );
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

  populateRoleSelect(targetSel, 'target', { ttsConfig, pair, allBrowserVoices });
  populateRoleSelect(baseSel, 'base', { ttsConfig, pair, allBrowserVoices });
}

function formatLoadingStatusText() {
  const st = neuralState || getBrowserNeuralState();
  const pct = Number.isFinite(Number(st?.progress)) ? Math.round(Number(st.progress)) : 0;
  if (st?.status === 'downloading' && pct > 0 && pct < 100) {
    return `Downloading voice ${pct}%`;
  }
  return 'Loading voice…';
}

export function syncPlayerUi() {
  if (typeof document === 'undefined') return;
  const open = reader.state !== 'idle';
  const loading = reader.state === 'loading';
  const playing = reader.state === 'playing';
  const loadingStatus = loading ? formatLoadingStatusText() : '';

  const headerBtn = $('#btn-read-aloud');
  if (headerBtn) {
    if (loading) {
      const pct = Number.isFinite(Number(neuralState?.progress)) ? Math.round(Number(neuralState.progress)) : 0;
      headerBtn.textContent = (neuralState?.status === 'downloading' && pct > 0 && pct < 100)
        ? `Loading ${pct}%`
        : 'Loading…';
    } else {
      headerBtn.textContent = playing ? 'Pause' : (reader.state === 'paused' ? 'Resume' : 'Read aloud');
    }
    headerBtn.classList.toggle('active', open);
    headerBtn.setAttribute('aria-pressed', String(playing || loading));
  }

  const bar = $('#read-player');
  if (bar) {
    bar.hidden = !open;
    bar.classList?.toggle('is-loading', loading);
  }
  document.body.classList.toggle('read-player-open', open);
  if (!open) {
    closeVoicesPopover();
  }

  const toggleBtn = $('#player-toggle');
  if (toggleBtn) {
    if (loading) {
      toggleBtn.textContent = 'Loading…';
      toggleBtn.setAttribute('aria-label', PLAYER_TOGGLE_ARIA_LABELS.cancelLoading);
    } else {
      toggleBtn.textContent = playing ? 'Pause' : 'Play';
      toggleBtn.setAttribute(
        'aria-label',
        playing ? PLAYER_TOGGLE_ARIA_LABELS.pause : PLAYER_TOGGLE_ARIA_LABELS.play,
      );
    }
  }

  const posEl = $('#player-pos');
  if (posEl) {
    if (loading) {
      posEl.textContent = loadingStatus;
    } else {
      posEl.textContent = reader.total > 0 && reader.index >= 0
        ? `${reader.index + 1} / ${reader.total}`
        : '';
    }
  }

  const prevBtn = $('#player-prev');
  if (prevBtn) setAriaDisabled(prevBtn, loading || reader.index <= 0, { busy: loading });
  const nextBtn = $('#player-next');
  if (nextBtn) setAriaDisabled(nextBtn, loading || reader.total <= 0 || reader.index >= reader.total - 1, { busy: loading });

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

  syncCompactPlayerLayout();
}

function handleOptimisticVoiceChange(role, selectEl) {
  const nextVoice = selectEl.value || '';
  const pair = getSpeechPair();
  const provider = effectiveProviderForRole(getTtsConfig(), role, pair);
  const updated = setVoiceOverride(role, nextVoice, pair.id, provider);
  pickVoice();
  syncPlayerVoiceOptions();
  clearPrefetchCache();
  if (hasSuspendedAudio()) {
    reader.token += 1;
    cancelActiveSpeech();
  }
  if ((reader.state === 'playing' || reader.state === 'loading') && reader.node) {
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

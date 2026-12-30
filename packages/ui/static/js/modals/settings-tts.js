import { $, $$, syncToggleGroup } from '../lib/dom.js';
import { logWarn } from '../lib/diag.js';
import {
  KOKORO_BROWSER_VOICES,
  getBrowserNeuralCacheStatus,
  getBrowserNeuralState,
  subscribeBrowserNeuralState,
} from '../lib/browser-neural-tts.js';
import { getVoiceOverrides, setVoiceOverride } from '../lib/language.js';
import { effectiveProviderForRole, subscribeVoicesChanged } from '../lib/speech.js';
import { syncNeuralPanel, wireNeuralModelControls } from './settings-tts/neural-panel.js';
import {
  TTS_PRESETS,
  applyTtsPreset,
  isRemoteProvider,
  renderStatusHtml,
  resolveTtsPresets,
  resolveTtsSamples,
  ttsSectionHtml,
  updateVoicePairLabels,
  wireSetupCopyButtons,
} from './settings-tts/presets.js';
import { stopPreviewAudio, wireVoicePreviewControls } from './settings-tts/preview.js';
import { invalidateVoiceSelects, populateVoiceSelects } from './settings-tts/voices.js';
import {
  bindLiveVoicesChanged,
  createVoiceProber,
  wireConnectionCheck,
  wireVoiceUtilityControls,
} from './settings-tts/voice-controls.js';

export { TTS_PRESETS, isRemoteProvider, populateVoiceSelects, stopPreviewAudio, ttsSectionHtml };

function syncStatusChip(state, prober, { checking = false, neuralState = null } = {}) {
  if (!state.stateEl) return;
  state.stateEl.innerHTML = renderStatusHtml(state.selectedProvider, {
    tts: {
      ...state.tts,
      provider: state.selectedProvider,
      base_url: $('#set-tts-base-url')?.value.trim() ?? state.tts.base_url,
      model: $('#set-tts-model')?.value.trim() ?? state.tts.model,
    },
    probe: prober.getLatestProbe(),
    checking,
    neuralState,
  });
}

function refreshNeuralCacheStatus(state, onStatusChip) {
  getBrowserNeuralCacheStatus()
    .then(() => syncNeuralPanel(getBrowserNeuralState(), {
      selectedProvider: state.selectedProvider,
      syncStatusChip: onStatusChip,
      pair: state.currentPair,
    }))
    .catch((err) => {
      logWarn('settings-tts', 'Failed to refresh browser neural cache status', err);
    });
}

function readTtsSectionValues(provider, pair, remoteVoices = []) {
  const remote = isRemoteProvider(provider);
  const result = {
    tts_provider: provider,
    tts_base_url: remote ? ($('#set-tts-base-url')?.value.trim() || '') : '',
    tts_model: remote ? ($('#set-tts-model')?.value.trim() || '') : '',
  };
  const ttsKey = $('#set-tts-key')?.value.trim();
  if (ttsKey) result.tts_api_key = ttsKey;
  else if (!remote && !result.tts_base_url) result.tts_api_key = '';
  const providerCfg = { provider, remoteVoices };
  const targetProvider = effectiveProviderForRole('target', pair, providerCfg);
  const baseProvider = effectiveProviderForRole('base', pair, providerCfg);
  setVoiceOverride('target', $('#set-tts-target-voice')?.value || '', pair, targetProvider);
  setVoiceOverride('base', $('#set-tts-base-voice')?.value || '', pair, baseProvider);
  result.tts_voices = getVoiceOverrides();
  return result;
}

function applyPresetSelection(presetId, state, prober, onStatusChip) {
  const preset = state.presets.find((p) => p.id === presetId);
  if (!preset) return;
  state.selectedProvider = preset.id;
  const button = $(`#settings-tts-presets [data-tts-preset="${presetId}"]`);
  if (button) syncToggleGroup($$('#settings-tts-presets [data-tts-preset]'), button);
  applyTtsPreset(preset, state.presetModels, state.currentPair);

  if (preset.id === 'browser_neural') {
    prober.reset({ nextLatestProbe: null });
    syncNeuralPanel(getBrowserNeuralState(), {
      selectedProvider: state.selectedProvider,
      syncStatusChip: onStatusChip,
      pair: state.currentPair,
    });
    refreshNeuralCacheStatus(state, onStatusChip);
    populateVoiceSelects(state.selectedProvider, { tts: state.tts, activePair: state.currentPair, remoteVoices: KOKORO_BROWSER_VOICES });
    return;
  }
  if (preset.id === 'browser') {
    prober.reset({ nextLatestProbe: null });
    onStatusChip();
    populateVoiceSelects(state.selectedProvider, { tts: state.tts, activePair: state.currentPair, remoteVoices: prober.getRemoteVoices() });
    return;
  }
  prober.reset({ nextRemoteVoices: [], nextLatestProbe: null });
  populateVoiceSelects(state.selectedProvider, { tts: state.tts, activePair: state.currentPair, remoteVoices: [], probe: null });
  prober.probeCandidateVoices(preset.id, $('#set-tts-base-url')?.value.trim() || preset.base_url, { refresh: true });
}

export function wireTtsSection({ tts, activePair, ttsVoicesPayload }) {
  const presets = resolveTtsPresets(ttsVoicesPayload);
  const state = {
    tts,
    currentPair: activePair,
    selectedProvider: tts.provider || 'browser',
    presets,
    presetModels: new Set(presets.map((p) => p.model).filter(Boolean)),
    samples: resolveTtsSamples(ttsVoicesPayload),
    stateEl: $('#settings-tts-state'),
    ttsTestResult: $('#settings-tts-test-result'),
  };
  let prober = null;
  const onStatusChip = (opts) => syncStatusChip(state, prober, opts);
  const getSelectedProvider = () => state.selectedProvider;
  const getCurrentPair = () => state.currentPair;
  prober = createVoiceProber({ tts, initialPayload: ttsVoicesPayload, getSelectedProvider, getCurrentPair, syncStatusChip: onStatusChip });
  const onNeuralState = (st) => syncNeuralPanel(st, { selectedProvider: state.selectedProvider, syncStatusChip: onStatusChip, pair: state.currentPair });

  wireSetupCopyButtons(state.selectedProvider);
  populateVoiceSelects(state.selectedProvider, {
    tts, activePair: state.currentPair, remoteVoices: prober.getRemoteVoices(), probe: prober.getLatestProbe(),
  });
  if (state.selectedProvider === 'browser_neural') refreshNeuralCacheStatus(state, onStatusChip);

  let unsubEngine = null;
  let unsubNeural = null;
  let liveVoices = null;
  const targetSel = $('#set-tts-target-voice');
  const cleanup = () => {
    stopPreviewAudio(); invalidateVoiceSelects(targetSel);
    unsubEngine?.(); unsubEngine = null;
    unsubNeural?.(); unsubNeural = null;
    liveVoices?.unbind?.(); liveVoices = null;
  };
  liveVoices = bindLiveVoicesChanged({
    targetSel,
    getSelectedProvider,
    getCurrentPair,
    getRemoteVoices: prober.getRemoteVoices,
    onDisconnect: cleanup,
    onBrowserVoicesChanged: () => populateVoiceSelects(state.selectedProvider, {
      tts, activePair: state.currentPair, remoteVoices: prober.getRemoteVoices(), waitForVoices: false, preserveSelection: true,
    }),
  });
  unsubEngine = subscribeVoicesChanged(liveVoices.onChanged);
  unsubNeural = subscribeBrowserNeuralState(onNeuralState);

  const selectPresetById = (presetId) => applyPresetSelection(presetId, state, prober, onStatusChip);
  $$('#settings-tts-presets [data-tts-preset]').forEach((btn) => {
    btn.addEventListener('click', () => selectPresetById(btn.dataset.ttsPreset));
  });

  wireNeuralModelControls({ selectPresetById, getCurrentPair });
  wireConnectionCheck({ getSelectedProvider, probeCandidateVoices: prober.probeCandidateVoices, ttsTestResult: state.ttsTestResult });
  wireVoicePreviewControls({
    getSelectedProvider,
    getCurrentPair,
    getRemoteVoices: prober.getRemoteVoices,
    getSamples: () => {
      const latest = prober.getLatestProbe();
      return latest?.samples ? resolveTtsSamples(latest) : state.samples;
    },
    ttsTestResult: state.ttsTestResult,
  });
  wireVoiceUtilityControls({ tts, getSelectedProvider, getCurrentPair, getRemoteVoices: prober.getRemoteVoices, ttsTestResult: state.ttsTestResult });

  return {
    getSelectedProvider,
    readValues: (pair = state.currentPair) => readTtsSectionValues(state.selectedProvider, pair, prober.getRemoteVoices()),
    onPairChanged: (nextPair) => {
      if (!nextPair) return;
      state.currentPair = nextPair;
      updateVoicePairLabels(state.currentPair);
      if (state.selectedProvider === 'browser_neural') onNeuralState(getBrowserNeuralState());
      populateVoiceSelects(state.selectedProvider, {
        tts, activePair: state.currentPair, remoteVoices: prober.getRemoteVoices(), probe: prober.getLatestProbe(), waitForVoices: false, preserveSelection: false,
      });
    },
    cleanup,
  };
}

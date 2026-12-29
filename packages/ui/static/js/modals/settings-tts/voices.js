import { $ } from '../../lib/dom.js';
import { toast } from '../../lib/toast.js';
import { runFocusPreservingAction } from '../../lib/busy-action.js';
import { api } from '../../lib/api.js';
import { KOKORO_BROWSER_VOICES, isRemoteKokoroLangSupported } from '../../lib/kokoro-catalog.js';
import {
  baseCode,
  baseName,
  buildBrowserVoiceGroups,
  getPreferOnlineBrowserVoices,
  getVoiceOverride,
  normalizeLangCode,
  partitionVoicesFor,
  setPreferOnlineBrowserVoices,
  targetCode,
  targetName,
} from '../../lib/language.js';
import { clearPrefetchCache, effectiveProviderForRole, ensureVoicesLoaded, refreshVoices } from '../../lib/speech.js';
import {
  DEFAULT_REMOTE_VOICES,
  browserAutoLabel,
  buildNeuralVoiceSelectOptions,
  fillGroupedSelect,
} from '../../lib/voice-picker.js';
import { getKokoroPairSupport } from './neural-panel.js';
import { isRemoteProvider, setTtsTestResult } from './presets.js';

export function readImmediateBrowserVoices() {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  if (!synth || typeof synth.getVoices !== 'function') {
    return { synthAvailable: false, voices: [] };
  }
  try {
    const list = synth.getVoices();
    return { synthAvailable: true, voices: Array.isArray(list) ? list : [] };
  } catch {
    return { synthAvailable: true, voices: [] };
  }
}

export function updateBrowserVoiceNote(noteEl, { synthAvailable, checking = false, allVoices = [], targetMatching = [], pair = null }) {
  if (!noteEl) return;
  const tName = targetName(pair);
  if (!synthAvailable) {
    noteEl.hidden = false;
    noteEl.className = 'settings-voice-note small warn';
    noteEl.textContent = 'This browser does not expose the Web Speech API (speechSynthesis). Choose Browser Neural (Kokoro) or a local/cloud TTS preset above.';
    return;
  }
  if (checking) {
    noteEl.hidden = false;
    noteEl.className = 'settings-voice-note small muted';
    noteEl.textContent = 'Checking browser voices…';
    return;
  }
  if (!allVoices.length) {
    noteEl.hidden = false;
    noteEl.className = 'settings-voice-note small warn';
    noteEl.textContent = 'Your browser reported 0 Web Speech voices. Install OS speech voices (for example, speech-dispatcher and espeak-ng on Linux, or system TTS voices on macOS/Windows), then click Refresh voices — or select Browser Neural (Kokoro) or a local/cloud TTS preset above.';
    return;
  }
  if (!targetMatching.length) {
    noteEl.hidden = false;
    noteEl.className = 'settings-voice-note small muted';
    noteEl.textContent = `Found ${allVoices.length} browser voice${allVoices.length === 1 ? '' : 's'}, but none matched ${tName}. You can choose any voice from “Other browser voices” above or install a ${tName} OS voice.`;
    return;
  }
  noteEl.hidden = true;
  noteEl.className = 'settings-voice-note small muted';
  noteEl.textContent = '';
}

function getRemoteKokoroPairSupport(pair, remoteVoices = []) {
  const tCode = normalizeLangCode(targetCode(pair));
  const bCode = normalizeLangCode(baseCode(pair));
  const targetSupported = isRemoteKokoroLangSupported(tCode, remoteVoices);
  const baseSupported = isRemoteKokoroLangSupported(bCode, remoteVoices);
  return {
    targetCode: tCode,
    baseCode: bCode,
    targetSupported,
    baseSupported,
    anySupported: targetSupported || baseSupported,
  };
}

export function updateRemoteVoiceNote(noteEl, probe, { provider = '', pair = null, remoteVoices = [] } = {}) {
  if (!noteEl) return;
  const messages = [];
  if (provider === 'kokoro' && pair) {
    const support = getRemoteKokoroPairSupport(pair, remoteVoices);
    if (!support.targetSupported || !support.baseSupported) {
      const tName = targetName(pair);
      const bName = baseName(pair);
      if (!support.anySupported) {
        messages.push(`Kokoro-FastAPI does not support ${tName} or ${bName}. Both voices will fall back to Browser Web Speech.`);
      } else {
        const unsupportedName = support.targetSupported ? bName : tName;
        messages.push(`Kokoro-FastAPI does not support ${unsupportedName}. ${unsupportedName} will fall back to Browser Web Speech.`);
      }
    }
  }
  if (probe && (probe.fallback_used || probe.reachable === false)) {
    const reason = probe.error ? ` (${probe.error})` : '';
    messages.push(`Endpoint unreachable${reason}. Showing default placeholder voices — start your local server and click Check connection.`);
  }
  if (messages.length) {
    noteEl.hidden = false;
    noteEl.className = 'settings-voice-note small warn';
    noteEl.textContent = messages.join(' ');
    return;
  }
  noteEl.hidden = true;
  noteEl.className = 'settings-voice-note small muted';
  noteEl.textContent = '';
}

function updateNeuralVoiceNote(noteEl, support, pair) {
  if (!noteEl) return;
  if (support.targetSupported && support.baseSupported) {
    noteEl.hidden = true;
    noteEl.className = 'settings-voice-note small muted';
    noteEl.textContent = '';
    return;
  }
  const tName = targetName(pair);
  const bName = baseName(pair);
  noteEl.hidden = false;
  noteEl.className = 'settings-voice-note small warn';
  if (!support.anySupported) {
    noteEl.textContent = `Browser Neural (Kokoro) does not support ${tName} or ${bName}. Both voices will fall back to Browser Web Speech.`;
    return;
  }
  const unsupportedName = support.targetSupported ? bName : tName;
  noteEl.textContent = `Browser Neural (Kokoro) does not support ${unsupportedName}. ${unsupportedName} will fall back to Browser Web Speech.`;
}

function resolveSavedVoice(ttsVoices, provider, role, pair) {
  if (!ttsVoices || typeof ttsVoices !== 'object') return '';
  const roleKey = role === 'base' ? 'base' : 'target';
  const langCode = normalizeLangCode(roleKey === 'base' ? baseCode(pair) : targetCode(pair));
  const pairId = pair?.id || '';
  const pairKey = String(pairId).toLowerCase();
  const providerBucket = provider && ttsVoices[provider];
  if (providerBucket && typeof providerBucket === 'object') {
    if (langCode && typeof providerBucket[langCode] === 'string' && providerBucket[langCode].trim()) {
      return providerBucket[langCode].trim();
    }
    const scoped = providerBucket[pairId] || providerBucket[pairKey];
    if (scoped && typeof scoped === 'object' && typeof scoped[roleKey] === 'string' && scoped[roleKey].trim()) {
      return scoped[roleKey].trim();
    }
  }
  const flatPair = ttsVoices[pairId] || ttsVoices[pairKey];
  if (flatPair && typeof flatPair === 'object' && typeof flatPair[roleKey] === 'string' && flatPair[roleKey].trim()) {
    return flatPair[roleKey].trim();
  }
  return '';
}

function providerUsesBrowserVoices(provider, pair, remoteVoices = []) {
  const cfg = { provider, remoteVoices };
  return effectiveProviderForRole('target', pair, cfg) === 'browser'
    || effectiveProviderForRole('base', pair, cfg) === 'browser';
}

const formatUnavailableVoiceLabel = (val) => `${val} (saved, unavailable)`;

function resolveInitialRoleValues({ tts, provider, activePair, remoteVoices = [], preserveSelection, targetSel, baseSel }) {
  const cfg = { provider, remoteVoices };
  const targetProvider = effectiveProviderForRole('target', activePair, cfg);
  const baseProvider = effectiveProviderForRole('base', activePair, cfg);
  const canPreserveTarget = preserveSelection
    && Boolean(targetSel.value)
    && targetSel.dataset?.effectiveProvider === targetProvider;
  const canPreserveBase = preserveSelection
    && Boolean(baseSel.value)
    && baseSel.dataset?.effectiveProvider === baseProvider;
  const savedTarget = canPreserveTarget
    ? targetSel.value
    : (resolveSavedVoice(tts?.voices, targetProvider, 'target', activePair)
      || getVoiceOverride('target', activePair, targetProvider)
      || '');
  const savedBase = canPreserveBase
    ? baseSel.value
    : (resolveSavedVoice(tts?.voices, baseProvider, 'base', activePair)
      || getVoiceOverride('base', activePair, baseProvider)
      || '');
  return { savedTarget, savedBase, targetProvider, baseProvider };
}

function fillBrowserRoleSelect(selectEl, voices, role, activePair, selectedValue) {
  const part = partitionVoicesFor(voices, role, { pair: activePair });
  const label = role === 'base' ? baseName(activePair) : targetName(activePair);
  fillGroupedSelect(
    selectEl,
    {
      autoLabel: browserAutoLabel(),
      groups: buildBrowserVoiceGroups(part, label),
      formatUnknownLabel: formatUnavailableVoiceLabel,
    },
    selectedValue,
  );
  return part;
}

async function populateBrowserSelects({ targetSel, baseSel, noteEl, activePair, savedTarget, savedBase, waitForVoices, timeoutMs }) {
  const render = (voices, { synthAvailable, checking = false, targetValue = savedTarget, baseValue = savedBase }) => {
    const targetPart = fillBrowserRoleSelect(targetSel, voices, 'target', activePair, targetValue);
    fillBrowserRoleSelect(baseSel, voices, 'base', activePair, baseValue);
    updateBrowserVoiceNote(noteEl, {
      synthAvailable,
      checking,
      allVoices: voices,
      targetMatching: targetPart.matching,
      pair: activePair,
    });
  };

  const immediate = readImmediateBrowserVoices();
  if (!immediate.synthAvailable) {
    render([], { synthAvailable: false, checking: false });
    return [];
  }
  if (immediate.voices.length > 0 || !waitForVoices) {
    render(immediate.voices, { synthAvailable: true, checking: false });
    return immediate.voices;
  }

  render([], { synthAvailable: true, checking: true });
  const loaded = await ensureVoicesLoaded(timeoutMs);
  if ($('#set-tts-target-voice') !== targetSel || targetSel.isConnected === false) {
    return loaded;
  }
  render(loaded, {
    synthAvailable: true,
    checking: false,
    targetValue: targetSel.value || savedTarget,
    baseValue: baseSel.value || savedBase,
  });
  return loaded;
}

async function loadBrowserVoicesForFallback(waitForVoices, timeoutMs) {
  const immediate = readImmediateBrowserVoices();
  if (!immediate.synthAvailable) return [];
  if (immediate.voices.length > 0 || !waitForVoices) return immediate.voices;
  return ensureVoicesLoaded(timeoutMs);
}

async function populateBrowserNeuralSelects({ targetSel, baseSel, noteEl, activePair, savedTarget, savedBase, waitForVoices, timeoutMs }) {
  const support = getKokoroPairSupport(activePair);
  updateNeuralVoiceNote(noteEl, support, activePair);

  const needsBrowserVoices = !support.targetSupported || !support.baseSupported;
  const browserVoices = needsBrowserVoices
    ? await loadBrowserVoicesForFallback(waitForVoices, timeoutMs)
    : [];

  if (support.targetSupported) {
    fillGroupedSelect(
      targetSel,
      {
        autoLabel: 'Auto (language-matched Kokoro)',
        ...buildNeuralVoiceSelectOptions(KOKORO_BROWSER_VOICES, {
          langCode: targetCode(activePair),
          langLabel: targetName(activePair),
          provider: 'browser_neural',
        }),
        formatUnknownLabel: formatUnavailableVoiceLabel,
      },
      savedTarget,
    );
  } else {
    fillBrowserRoleSelect(targetSel, browserVoices, 'target', activePair, savedTarget);
  }

  if (support.baseSupported) {
    fillGroupedSelect(
      baseSel,
      {
        autoLabel: 'Auto (language-matched Kokoro)',
        ...buildNeuralVoiceSelectOptions(KOKORO_BROWSER_VOICES, {
          langCode: baseCode(activePair),
          langLabel: baseName(activePair),
          provider: 'browser_neural',
        }),
        formatUnknownLabel: formatUnavailableVoiceLabel,
      },
      savedBase,
    );
  } else {
    fillBrowserRoleSelect(baseSel, browserVoices, 'base', activePair, savedBase);
  }

  return support.anySupported ? KOKORO_BROWSER_VOICES : browserVoices;
}

export async function populateVoiceSelects(
  provider,
  { tts, activePair, remoteVoices, probe = null, waitForVoices = true, preserveSelection = false, timeoutMs = 1200 },
) {
  const targetSel = $('#set-tts-target-voice');
  const baseSel = $('#set-tts-base-voice');
  const noteEl = $('#settings-tts-voice-note');
  const refreshBtn = $('#settings-tts-refresh-voices');
  const checkBtn = $('#settings-tts-check-connection');
  const browserOptsEl = $('#settings-tts-browser-options');
  if (!targetSel || !baseSel) return [];

  const usesBrowserVoices = providerUsesBrowserVoices(provider, activePair, remoteVoices);
  if (refreshBtn) refreshBtn.hidden = !usesBrowserVoices;
  if (checkBtn) checkBtn.hidden = !isRemoteProvider(provider);
  if (browserOptsEl) browserOptsEl.hidden = !usesBrowserVoices;

  const { savedTarget, savedBase, targetProvider, baseProvider } = resolveInitialRoleValues({
    tts,
    provider,
    activePair,
    remoteVoices,
    preserveSelection,
    targetSel,
    baseSel,
  });
  if (targetSel.dataset) targetSel.dataset.effectiveProvider = targetProvider;
  if (baseSel.dataset) baseSel.dataset.effectiveProvider = baseProvider;

  if (provider === 'browser') {
    return populateBrowserSelects({
      targetSel,
      baseSel,
      noteEl,
      activePair,
      savedTarget,
      savedBase,
      waitForVoices,
      timeoutMs,
    });
  }

  if (provider === 'browser_neural') {
    return populateBrowserNeuralSelects({
      targetSel,
      baseSel,
      noteEl,
      activePair,
      savedTarget,
      savedBase,
      waitForVoices,
      timeoutMs,
    });
  }

  updateRemoteVoiceNote(noteEl, probe, { provider, pair: activePair, remoteVoices });
  const serverList = Array.isArray(remoteVoices) && remoteVoices.length ? remoteVoices : DEFAULT_REMOTE_VOICES;
  const targetUsesBrowser = targetProvider === 'browser';
  const baseUsesBrowser = baseProvider === 'browser';
  const browserVoices = (targetUsesBrowser || baseUsesBrowser)
    ? await loadBrowserVoicesForFallback(waitForVoices, timeoutMs)
    : [];

  if (targetUsesBrowser) {
    fillBrowserRoleSelect(targetSel, browserVoices, 'target', activePair, savedTarget);
  } else {
    fillGroupedSelect(
      targetSel,
      {
        autoLabel: 'Auto (language-matched)',
        ...buildNeuralVoiceSelectOptions(serverList, {
          langCode: targetCode(activePair),
          langLabel: targetName(activePair),
          provider,
        }),
        formatUnknownLabel: formatUnavailableVoiceLabel,
      },
      savedTarget,
    );
  }

  if (baseUsesBrowser) {
    fillBrowserRoleSelect(baseSel, browserVoices, 'base', activePair, savedBase);
  } else {
    fillGroupedSelect(
      baseSel,
      {
        autoLabel: 'Auto (language-matched)',
        ...buildNeuralVoiceSelectOptions(serverList, {
          langCode: baseCode(activePair),
          langLabel: baseName(activePair),
          provider,
        }),
        formatUnknownLabel: formatUnavailableVoiceLabel,
      },
      savedBase,
    );
  }
  return serverList;
}

export function createVoiceProber({ tts, initialPayload, getSelectedProvider, getCurrentPair, syncStatusChip }) {
  let probeSeq = 0;
  let latestProbe = initialPayload || null;
  let remoteVoices = Array.isArray(initialPayload?.voices) ? initialPayload.voices : [];

  const applyProbeResult = async (payload, voices) => {
    latestProbe = payload;
    remoteVoices = voices;
    syncStatusChip();
    await populateVoiceSelects(getSelectedProvider(), {
      tts,
      activePair: getCurrentPair(),
      remoteVoices,
      probe: latestProbe,
      preserveSelection: true,
    });
    return payload;
  };

  const probeCandidateVoices = async (provider, baseUrl, { refresh = true, apiKey = '' } = {}) => {
    const mySeq = ++probeSeq;
    syncStatusChip({ checking: true });
    const body = { provider, refresh: Boolean(refresh) };
    if (baseUrl) body.base_url = baseUrl;
    const trimmedKey = String(apiKey || '').trim();
    if (trimmedKey) body.api_key = trimmedKey;
    try {
      const payload = await api('/api/tts/voices/probe', { method: 'POST', body });
      if (mySeq !== probeSeq || getSelectedProvider() !== provider) return null;
      const voices = Array.isArray(payload?.voices) ? payload.voices : [];
      return applyProbeResult(payload, voices);
    } catch (err) {
      if (mySeq !== probeSeq || getSelectedProvider() !== provider) return null;
      const fallbackProbe = {
        provider,
        ready: Boolean(baseUrl),
        reachable: false,
        fallback_used: true,
        error: err?.message || 'Connection check failed.',
        voices: DEFAULT_REMOTE_VOICES,
      };
      return applyProbeResult(fallbackProbe, DEFAULT_REMOTE_VOICES);
    }
  };

  return {
    probeCandidateVoices,
    getLatestProbe: () => latestProbe,
    getRemoteVoices: () => remoteVoices,
    reset: ({ nextRemoteVoices = remoteVoices, nextLatestProbe = null } = {}) => {
      remoteVoices = nextRemoteVoices;
      latestProbe = nextLatestProbe;
    },
  };
}

export function wireConnectionCheck({ getSelectedProvider, probeCandidateVoices, ttsTestResult }) {
  const checkConnBtn = $('#settings-tts-check-connection');
  if (!checkConnBtn) return;
  checkConnBtn.addEventListener('click', async () => {
    const provider = getSelectedProvider();
    if (!isRemoteProvider(provider)) return;
    await runFocusPreservingAction(
      checkConnBtn,
      async () => {
        const baseUrl = $('#set-tts-base-url')?.value.trim() || '';
        const apiKey = $('#set-tts-key')?.value.trim() || '';
        const res = await probeCandidateVoices(provider, baseUrl, { refresh: true, apiKey });
        if (ttsTestResult && res) {
          if (res.reachable) {
            const lat = Number.isFinite(res.latency_ms) ? ` in ${res.latency_ms} ms` : '';
            const msg = `Connected${lat} (${(res.voices || []).length} voices)`;
            setTtsTestResult(ttsTestResult, `✓ ${msg}`, { kind: 'ok', politeness: 'polite', spokenText: msg });
          } else {
            const errMsg = res.error || 'Endpoint unreachable';
            setTtsTestResult(ttsTestResult, `✗ ${errMsg}`, { kind: 'err', politeness: 'assertive', spokenText: errMsg });
          }
        }
      },
      { busyText: 'Checking…' },
    );
  });
}

export function bindLiveVoicesChanged({
  targetSel,
  getSelectedProvider,
  getCurrentPair = null,
  getRemoteVoices = null,
  onBrowserVoicesChanged,
  onDisconnect,
}) {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  const onChanged = () => {
    if (!targetSel || targetSel.isConnected === false || $('#set-tts-target-voice') !== targetSel) {
      onDisconnect?.();
      return;
    }
    const provider = getSelectedProvider();
    const usesBrowserVoices = typeof getCurrentPair === 'function'
      ? providerUsesBrowserVoices(provider, getCurrentPair(), getRemoteVoices?.() || [])
      : (provider === 'browser' || provider === 'browser_neural' || provider === 'kokoro');
    if (usesBrowserVoices) {
      onBrowserVoicesChanged();
    }
  };
  synth?.addEventListener?.('voiceschanged', onChanged);
  return {
    onChanged,
    unbind: () => synth?.removeEventListener?.('voiceschanged', onChanged),
  };
}

export function wireVoiceUtilityControls({ tts, getSelectedProvider, getCurrentPair, getRemoteVoices, ttsTestResult }) {
  const preferOnlineToggle = $('#set-tts-prefer-online');
  if (preferOnlineToggle) {
    preferOnlineToggle.checked = getPreferOnlineBrowserVoices();
    preferOnlineToggle.addEventListener('change', () => {
      setPreferOnlineBrowserVoices(preferOnlineToggle.checked);
      refreshVoices();
      const provider = getSelectedProvider();
      const activePair = getCurrentPair();
      const remoteVoices = getRemoteVoices();
      if (providerUsesBrowserVoices(provider, activePair, remoteVoices)) {
        populateVoiceSelects(provider, {
          tts,
          activePair,
          remoteVoices,
          waitForVoices: false,
          preserveSelection: true,
        });
      }
    });
  }

  const refreshVoicesBtn = $('#settings-tts-refresh-voices');
  if (refreshVoicesBtn) {
    refreshVoicesBtn.addEventListener('click', async () => {
      await runFocusPreservingAction(
        refreshVoicesBtn,
        async () => {
          refreshVoices();
          const provider = getSelectedProvider();
          const activePair = getCurrentPair();
          const remoteVoices = getRemoteVoices();
          const voices = await populateVoiceSelects(provider, {
            tts,
            activePair,
            remoteVoices,
            waitForVoices: true,
            preserveSelection: true,
            timeoutMs: 1200,
          });
          if (ttsTestResult && providerUsesBrowserVoices(provider, activePair, remoteVoices)) {
            const browserVoices = provider === 'browser' ? voices : readImmediateBrowserVoices().voices;
            if (browserVoices.length) {
              const msg = `Found ${browserVoices.length} browser voice${browserVoices.length === 1 ? '' : 's'}.`;
              setTtsTestResult(ttsTestResult, `✓ ${msg}`, { kind: 'ok', politeness: 'polite', spokenText: msg });
            } else {
              const errMsg = 'Browser still reported 0 Web Speech voices.';
              setTtsTestResult(ttsTestResult, `✗ ${errMsg}`, { kind: 'err', politeness: 'assertive', spokenText: errMsg });
            }
          }
        },
        { busyText: 'Refreshing…' },
      );
    });
  }

  const clearCacheBtn = $('#settings-tts-cache-clear');
  if (clearCacheBtn) {
    clearCacheBtn.addEventListener('click', async () => {
      await runFocusPreservingAction(clearCacheBtn, async () => {
        try {
          clearPrefetchCache();
          const res = await api('/api/tts/cache/clear', { method: 'POST' });
          const info = $('#settings-tts-cache-info');
          if (info) info.textContent = '0 clips (0 B)';
          toast(`Cleared ${res.cleared_files || 0} cached audio clips.`);
        } catch (err) {
          toast(err.message, 'err');
        }
      });
    });
  }
}

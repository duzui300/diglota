import { $ } from '../../lib/dom.js';
import { KOKORO_BROWSER_VOICES, isRemoteKokoroLangSupported } from '../../lib/kokoro-catalog.js';
import {
  baseCode,
  baseName,
  getVoiceOverride,
  normalizeLangCode,
  resolveVoiceOverride,
  targetCode,
  targetName,
} from '../../lib/language.js';
import { effectiveProviderForRole, ensureVoicesLoaded } from '../../lib/speech.js';
import {
  DEFAULT_REMOTE_VOICES,
  formatUnsupportedLangFallbackNotice,
  populateRoleVoiceSelect,
} from '../../lib/voice-picker.js';
import { getKokoroPairSupport } from './neural-panel.js';
import { isRemoteProvider } from './presets.js';

let populateSeq = 0;

export function invalidateVoiceSelects(targetSel = null) {
  if (targetSel && $('#set-tts-target-voice') && $('#set-tts-target-voice') !== targetSel) {
    return;
  }
  populateSeq += 1;
}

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
    const notice = formatUnsupportedLangFallbackNotice({
      providerLabel: 'Kokoro-FastAPI',
      targetName: targetName(pair),
      baseName: baseName(pair),
      targetUnsupported: !support.targetSupported,
      baseUnsupported: !support.baseSupported,
      context: 'settings',
    });
    if (notice) messages.push(notice);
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
  const notice = formatUnsupportedLangFallbackNotice({
    providerLabel: 'Browser Neural (Kokoro)',
    targetName: targetName(pair),
    baseName: baseName(pair),
    targetUnsupported: !support.targetSupported,
    baseUnsupported: !support.baseSupported,
    context: 'settings',
  });
  if (!notice) {
    noteEl.hidden = true;
    noteEl.className = 'settings-voice-note small muted';
    noteEl.textContent = '';
    return;
  }
  noteEl.hidden = false;
  noteEl.className = 'settings-voice-note small warn';
  noteEl.textContent = notice;
}

export function providerUsesBrowserVoices(provider, pair, remoteVoices = []) {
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
    : (resolveVoiceOverride(tts?.voices, 'target', activePair, targetProvider)
      || getVoiceOverride('target', activePair, targetProvider)
      || '');
  const savedBase = canPreserveBase
    ? baseSel.value
    : (resolveVoiceOverride(tts?.voices, 'base', activePair, baseProvider)
      || getVoiceOverride('base', activePair, baseProvider)
      || '');
  return { savedTarget, savedBase, targetProvider, baseProvider };
}

async function populateBrowserSelects({ targetSel, baseSel, noteEl, activePair, savedTarget, savedBase, waitForVoices, timeoutMs, isStale }) {
  const render = (voices, { synthAvailable, checking = false, targetValue = savedTarget, baseValue = savedBase }) => {
    const { partitioned: targetPart } = populateRoleVoiceSelect(targetSel, {
      role: 'target',
      pair: activePair,
      provider: 'browser',
      browserVoices: voices,
      selectedValue: targetValue,
      formatUnknownLabel: formatUnavailableVoiceLabel,
    });
    populateRoleVoiceSelect(baseSel, {
      role: 'base',
      pair: activePair,
      provider: 'browser',
      browserVoices: voices,
      selectedValue: baseValue,
      formatUnknownLabel: formatUnavailableVoiceLabel,
    });
    updateBrowserVoiceNote(noteEl, {
      synthAvailable,
      checking,
      allVoices: voices,
      targetMatching: targetPart?.matching || [],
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
  if (isStale()) {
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

async function populateBrowserNeuralSelects({
  targetSel,
  baseSel,
  noteEl,
  activePair,
  savedTarget,
  savedBase,
  waitForVoices,
  timeoutMs,
  isStale,
}) {
  const support = getKokoroPairSupport(activePair);
  updateNeuralVoiceNote(noteEl, support, activePair);

  const needsBrowserVoices = !support.targetSupported || !support.baseSupported;
  const browserVoices = needsBrowserVoices
    ? await loadBrowserVoicesForFallback(waitForVoices, timeoutMs)
    : [];
  if (isStale()) {
    return support.anySupported ? KOKORO_BROWSER_VOICES : browserVoices;
  }

  populateRoleVoiceSelect(targetSel, {
    role: 'target',
    pair: activePair,
    provider: support.targetSupported ? 'browser_neural' : 'browser',
    neuralVoices: KOKORO_BROWSER_VOICES,
    browserVoices,
    selectedValue: savedTarget,
    neuralAutoLabel: 'Auto (language-matched Kokoro)',
    formatUnknownLabel: formatUnavailableVoiceLabel,
  });
  populateRoleVoiceSelect(baseSel, {
    role: 'base',
    pair: activePair,
    provider: support.baseSupported ? 'browser_neural' : 'browser',
    neuralVoices: KOKORO_BROWSER_VOICES,
    browserVoices,
    selectedValue: savedBase,
    neuralAutoLabel: 'Auto (language-matched Kokoro)',
    formatUnknownLabel: formatUnavailableVoiceLabel,
  });

  return support.anySupported ? KOKORO_BROWSER_VOICES : browserVoices;
}

export async function populateVoiceSelects(
  provider,
  { tts, activePair, remoteVoices, probe = null, waitForVoices = true, preserveSelection = false, timeoutMs = 1200 },
) {
  const seq = ++populateSeq;
  const targetSel = $('#set-tts-target-voice');
  const baseSel = $('#set-tts-base-voice');
  const noteEl = $('#settings-tts-voice-note');
  const refreshBtn = $('#settings-tts-refresh-voices');
  const checkBtn = $('#settings-tts-check-connection');
  const browserOptsEl = $('#settings-tts-browser-options');
  if (!targetSel || !baseSel) return [];
  const isStale = () => (
    seq !== populateSeq
    || $('#set-tts-target-voice') !== targetSel
    || $('#set-tts-base-voice') !== baseSel
    || targetSel.isConnected === false
    || baseSel.isConnected === false
  );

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
      isStale,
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
      isStale,
    });
  }

  updateRemoteVoiceNote(noteEl, probe, { provider, pair: activePair, remoteVoices });
  const serverList = Array.isArray(remoteVoices) && remoteVoices.length ? remoteVoices : DEFAULT_REMOTE_VOICES;
  const browserVoices = (targetProvider === 'browser' || baseProvider === 'browser')
    ? await loadBrowserVoicesForFallback(waitForVoices, timeoutMs)
    : [];
  if (isStale()) return serverList;

  populateRoleVoiceSelect(targetSel, {
    role: 'target',
    pair: activePair,
    provider: targetProvider,
    neuralVoices: serverList,
    browserVoices,
    selectedValue: savedTarget,
    neuralAutoLabel: 'Auto (language-matched)',
    formatUnknownLabel: formatUnavailableVoiceLabel,
  });
  populateRoleVoiceSelect(baseSel, {
    role: 'base',
    pair: activePair,
    provider: baseProvider,
    neuralVoices: serverList,
    browserVoices,
    selectedValue: savedBase,
    neuralAutoLabel: 'Auto (language-matched)',
    formatUnknownLabel: formatUnavailableVoiceLabel,
  });
  return serverList;
}

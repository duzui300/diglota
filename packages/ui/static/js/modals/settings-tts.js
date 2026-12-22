import { $, $$, escapeHtml, syncToggleGroup, toast } from '../lib/dom.js';
import { api } from '../lib/api.js';
import {
  baseCode,
  baseName,
  buildBrowserVoiceGroups,
  getPreferOnlineBrowserVoices,
  getVoiceOverride,
  partitionVoicesFor,
  pickVoiceFor,
  setPreferOnlineBrowserVoices,
  setVoiceOverride,
  targetCode,
  targetName,
} from '../lib/language.js';
import { ensureVoicesLoaded, refreshVoices, speak, subscribeVoicesChanged } from '../lib/speech.js';

export const TTS_PRESETS = [
  { id: 'browser', label: 'Browser Web Speech', base_url: '', model: '', local: true },
  { id: 'kokoro', label: 'Kokoro-FastAPI', base_url: 'http://localhost:8880/v1', model: 'kokoro', local: true },
  { id: 'openedai', label: 'OpenedAI Speech', base_url: 'http://localhost:8000/v1', model: 'tts-1', local: true },
  { id: 'openai', label: 'OpenAI TTS', base_url: 'https://api.openai.com/v1', model: 'tts-1', local: false },
];

const TTS_SAMPLES = {
  es: 'Hola, esta es una prueba de voz para tu lectura bilingüe.',
  en: 'Hello, this is a voice sample for your bilingual reading session.',
  fr: 'Bonjour, ceci est un exemple de voix pour votre lecture bilingue.',
  de: 'Hallo, dies ist eine Stimmprobe für dein zweisprachiges Lesen.',
  ja: 'こんにちは、これはバイリンガル読書の音声テストです。',
  ko: '안녕하세요, 이중 언어 읽기 음성 테스트입니다.',
  zh: '你好，这是双语阅读的语音测试。',
};

const DEFAULT_REMOTE_VOICES = [
  { id: 'alloy', name: 'Alloy' },
  { id: 'ash', name: 'Ash' },
  { id: 'coral', name: 'Coral' },
  { id: 'echo', name: 'Echo' },
  { id: 'fable', name: 'Fable' },
  { id: 'nova', name: 'Nova' },
  { id: 'onyx', name: 'Onyx' },
  { id: 'sage', name: 'Sage' },
  { id: 'shimmer', name: 'Shimmer' },
];

function formatBytes(bytes) {
  const num = Number(bytes) || 0;
  if (num < 1024) return `${num} B`;
  if (num < 1024 * 1024) return `${(num / 1024).toFixed(1)} KB`;
  return `${(num / (1024 * 1024)).toFixed(1)} MB`;
}

function ttsEndpointFieldsHtml(tts, ttsIsBrowser) {
  const ttsKeyNote = tts.key_set
    ? `Key saved (${escapeHtml(tts.key_hint || 'set')}). Leave blank to keep it.`
    : (tts.local ? 'Optional for local servers.' : 'Required for cloud providers; optional for localhost.');
  return `<div id="settings-tts-endpoint-fields" ${ttsIsBrowser ? 'hidden' : ''}>
    <div class="field">
      <label for="set-tts-base-url">TTS API base URL</label>
      <input type="text" id="set-tts-base-url" autocapitalize="off" autocorrect="off" spellcheck="false"
             placeholder="http://localhost:8880/v1" value="${escapeHtml(tts.base_url || '')}">
    </div>
    <div class="field">
      <label for="set-tts-model">TTS model</label>
      <input type="text" id="set-tts-model" autocapitalize="off" autocorrect="off" spellcheck="false"
             placeholder="e.g. kokoro or tts-1" value="${escapeHtml(tts.model || '')}">
    </div>
    <div class="field">
      <label for="set-tts-key">TTS API key <span class="muted">${ttsKeyNote}</span></label>
      <input type="password" id="set-tts-key" autocapitalize="off" autocorrect="off" spellcheck="false"
             placeholder="${tts.key_set ? 'leave blank to keep current key' : 'optional for localhost'}">
    </div>
  </div>`;
}

export function ttsSectionHtml(tts, ttsVoicesPayload) {
  const ttsProvider = tts.provider || 'browser';
  const ttsIsBrowser = ttsProvider === 'browser';
  const cacheStats = ttsVoicesPayload?.cache || { files: 0, bytes: 0, max_bytes: 250 * 1024 * 1024 };
  const ttsStatus = ttsIsBrowser
    ? '<span class="chip ok">Browser Web Speech</span>'
    : (tts.ready
      ? `<span class="chip ok">Ready</span> <span class="small muted">${escapeHtml(tts.model || ttsProvider)}</span>`
      : '<span class="chip warn">Incomplete</span>');

  return `
    <section class="settings-section settings-tts-card">
      <div class="settings-section-head">
        <h3>Voice &amp; Audio (TTS)</h3>
        <div class="settings-state" id="settings-tts-state">${ttsStatus}</div>
      </div>
      <p class="small muted" style="margin:4px 0 12px">Use built-in browser voices offline or connect any OpenAI-compatible <code>/v1/audio/speech</code> server (Kokoro-FastAPI, OpenedAI Speech, Piper HTTP, or OpenAI TTS) with local audio caching.</p>
      <fieldset class="field">
        <legend>TTS engine preset</legend>
        <div class="chips provider-presets" id="settings-tts-presets" role="group" aria-label="TTS engine presets">
          ${TTS_PRESETS.map((p) => {
            const active = p.id === ttsProvider;
            return `<button type="button" class="choice sm${active ? ' active' : ''}" data-tts-preset="${escapeHtml(p.id)}" aria-pressed="${active ? 'true' : 'false'}"
                    title="${escapeHtml(p.base_url || 'Built-in browser speechSynthesis')}">${escapeHtml(p.label)}</button>`;
          }).join('')}
        </div>
      </fieldset>
      ${ttsEndpointFieldsHtml(tts, ttsIsBrowser)}
      <div class="settings-voice-grid">
        <div class="field">
          <label for="set-tts-target-voice">${escapeHtml(targetName())} voice</label>
          <div class="settings-voice-row">
            <select id="set-tts-target-voice" aria-label="${escapeHtml(targetName())} voice"></select>
            <button type="button" class="btn ghost xs settings-voice-preview" id="settings-tts-preview-target"
                    title="Preview ${escapeHtml(targetName())} voice" aria-label="Preview ${escapeHtml(targetName())} voice">Preview</button>
          </div>
        </div>
        <div class="field">
          <label for="set-tts-base-voice">${escapeHtml(baseName())} voice</label>
          <div class="settings-voice-row">
            <select id="set-tts-base-voice" aria-label="${escapeHtml(baseName())} voice"></select>
            <button type="button" class="btn ghost xs settings-voice-preview" id="settings-tts-preview-base"
                    title="Preview ${escapeHtml(baseName())} voice" aria-label="Preview ${escapeHtml(baseName())} voice">Preview</button>
          </div>
        </div>
      </div>
      <div id="settings-tts-browser-options" class="settings-browser-options" ${ttsIsBrowser ? '' : 'hidden'}>
        <label class="toggle" for="set-tts-prefer-online">
          <input type="checkbox" id="set-tts-prefer-online" ${getPreferOnlineBrowserVoices() ? 'checked' : ''}>
          <span>Prefer online browser voices in Auto mode</span>
        </label>
        <p class="small muted">Uses higher-quality cloud voices (such as Edge Natural or Google voices) when available, with automatic fallback to local voices if offline.</p>
      </div>
      <div id="settings-tts-voice-note" class="settings-voice-note small muted" role="status" aria-live="polite" hidden></div>
      <div id="settings-tts-test-result" class="settings-test-result" aria-live="polite" hidden></div>
      <div class="row" style="margin-top:10px;flex-wrap:wrap;gap:8px">
        <button type="button" class="btn sm" id="settings-tts-test">Test voice</button>
        <button type="button" class="btn ghost sm" id="settings-tts-refresh-voices" ${ttsIsBrowser ? '' : 'hidden'}>Refresh voices</button>
        <button type="button" class="btn ghost sm" id="settings-tts-cache-clear">Clear audio cache</button>
        <span class="small muted" id="settings-tts-cache-info">${cacheStats.files} clips (${formatBytes(cacheStats.bytes)})</span>
      </div>
    </section>`;
}

function browserAutoLabel() {
  return getPreferOnlineBrowserVoices()
    ? 'Auto (prefer online browser voice)'
    : 'Auto (highest-ranked browser voice)';
}

function fillGroupedSelect(sel, { autoLabel, groups = [], flatOptions = [] }, currentVal) {
  const knownValues = new Set(['']);
  const parts = [`<option value="">${escapeHtml(autoLabel)}</option>`];

  for (const opt of flatOptions) {
    if (!opt || !opt.value) continue;
    knownValues.add(opt.value);
    parts.push(`<option value="${escapeHtml(opt.value)}">${escapeHtml(opt.label)}</option>`);
  }

  for (const group of groups) {
    const items = (group?.options || []).filter((o) => o && o.value);
    if (!items.length) continue;
    const inner = items.map((opt) => {
      knownValues.add(opt.value);
      return `<option value="${escapeHtml(opt.value)}">${escapeHtml(opt.label)}</option>`;
    }).join('');
    parts.push(`<optgroup label="${escapeHtml(group.label)}">${inner}</optgroup>`);
  }

  if (currentVal && !knownValues.has(currentVal)) {
    parts.push(`<option value="${escapeHtml(currentVal)}">${escapeHtml(currentVal)}</option>`);
  }
  sel.innerHTML = parts.join('');
  sel.value = currentVal || '';
}

function updateBrowserVoiceNote(noteEl, { synthAvailable, checking = false, allVoices = [], targetMatching = [] }) {
  if (!noteEl) return;
  if (!synthAvailable) {
    noteEl.hidden = false;
    noteEl.className = 'settings-voice-note small warn';
    noteEl.textContent = 'This browser does not expose the Web Speech API (speechSynthesis). Choose a local or cloud TTS preset above (Kokoro-FastAPI, OpenedAI Speech, or OpenAI TTS).';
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
    noteEl.textContent = 'Your browser reported 0 Web Speech voices. Install OS speech voices (for example, speech-dispatcher and espeak-ng on Linux, or system TTS voices on macOS/Windows), then click Refresh voices — or select a local/cloud TTS preset above (Kokoro-FastAPI, OpenedAI Speech, or OpenAI TTS).';
    return;
  }
  if (!targetMatching.length) {
    noteEl.hidden = false;
    noteEl.className = 'settings-voice-note small muted';
    noteEl.textContent = `Found ${allVoices.length} browser voice${allVoices.length === 1 ? '' : 's'}, but none matched ${targetName()}. You can choose any voice from “Other browser voices” above or install a ${targetName()} OS voice.`;
    return;
  }
  noteEl.hidden = true;
  noteEl.className = 'settings-voice-note small muted';
  noteEl.textContent = '';
}

function readImmediateBrowserVoices() {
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

export async function populateVoiceSelects(
  provider,
  { tts, activePair, remoteVoices, waitForVoices = true, preserveSelection = false, timeoutMs = 1200 },
) {
  const targetSel = $('#set-tts-target-voice');
  const baseSel = $('#set-tts-base-voice');
  const noteEl = $('#settings-tts-voice-note');
  const refreshBtn = $('#settings-tts-refresh-voices');
  const browserOptsEl = $('#settings-tts-browser-options');
  if (!targetSel || !baseSel) return [];

  if (refreshBtn) refreshBtn.hidden = provider !== 'browser';
  if (browserOptsEl) browserOptsEl.hidden = provider !== 'browser';

  const pairKey = String(activePair?.id || '').toLowerCase();
  const savedMap = tts?.voices?.[activePair?.id] || tts?.voices?.[pairKey] || {};
  const savedTarget = (preserveSelection && targetSel.value)
    ? targetSel.value
    : (savedMap.target || getVoiceOverride('target', activePair?.id) || '');
  const savedBase = (preserveSelection && baseSel.value)
    ? baseSel.value
    : (savedMap.base || getVoiceOverride('base', activePair?.id) || '');

  if (provider === 'browser') {
    const renderBrowserVoices = (voices, { synthAvailable, checking = false, targetValue = savedTarget, baseValue = savedBase }) => {
      const targetPart = partitionVoicesFor(voices, 'target');
      const basePart = partitionVoicesFor(voices, 'base');
      const autoLabel = browserAutoLabel();
      fillGroupedSelect(
        targetSel,
        {
          autoLabel,
          groups: buildBrowserVoiceGroups(targetPart, targetName()),
        },
        targetValue,
      );
      fillGroupedSelect(
        baseSel,
        {
          autoLabel,
          groups: buildBrowserVoiceGroups(basePart, baseName()),
        },
        baseValue,
      );
      updateBrowserVoiceNote(noteEl, {
        synthAvailable,
        checking,
        allVoices: voices,
        targetMatching: targetPart.matching,
      });
    };

    const immediate = readImmediateBrowserVoices();
    if (!immediate.synthAvailable) {
      renderBrowserVoices([], { synthAvailable: false, checking: false });
      return [];
    }
    if (immediate.voices.length > 0 || !waitForVoices) {
      renderBrowserVoices(immediate.voices, { synthAvailable: true, checking: false });
      return immediate.voices;
    }

    renderBrowserVoices([], { synthAvailable: true, checking: true });
    const loaded = await ensureVoicesLoaded(timeoutMs);
    if ($('#set-tts-target-voice') !== targetSel || targetSel.isConnected === false) {
      return loaded;
    }
    const nextTarget = targetSel.value || savedTarget;
    const nextBase = baseSel.value || savedBase;
    renderBrowserVoices(loaded, {
      synthAvailable: true,
      checking: false,
      targetValue: nextTarget,
      baseValue: nextBase,
    });
    return loaded;
  }

  if (noteEl) {
    noteEl.hidden = true;
    noteEl.textContent = '';
  }
  const serverList = remoteVoices.length ? remoteVoices : DEFAULT_REMOTE_VOICES;
  const flatOptions = serverList.map((v) => ({
    value: v.id || v.name,
    label: v.lang ? `${v.name || v.id} (${v.lang})` : (v.name || v.id),
  }));
  fillGroupedSelect(targetSel, { autoLabel: 'Auto (server default)', flatOptions }, savedTarget);
  fillGroupedSelect(baseSel, { autoLabel: 'Auto (server default)', flatOptions }, savedBase);
  return serverList;
}

async function runRemoteTtsTest(provider, chosenVoice, langCode, sampleText, ttsTestBtn, ttsTestResult) {
  const originalLabel = ttsTestBtn ? ttsTestBtn.textContent : 'Test voice';
  if (ttsTestBtn) {
    ttsTestBtn.disabled = true;
    ttsTestBtn.innerHTML = '<span class="spinner"></span> testing…';
  }
  ttsTestResult.hidden = false;
  ttsTestResult.className = 'settings-test-result';
  ttsTestResult.textContent = 'Synthesizing sample…';
  try {
    const payload = {
      provider,
      base_url: $('#set-tts-base-url')?.value.trim() || null,
      model: $('#set-tts-model')?.value.trim() || null,
      voice: chosenVoice || null,
      lang: langCode,
      text: sampleText,
    };
    const typedKey = $('#set-tts-key')?.value.trim();
    if (typedKey) payload.api_key = typedKey;

    const res = await fetch('/api/tts/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Diglota-Request': '1' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const data = await res.json();
        if (data?.detail) detail = data.detail;
      } catch {}
      throw new Error(detail);
    }
    const latency = res.headers.get('X-TTS-Latency-Ms');
    const url = URL.createObjectURL(await res.blob());
    const audio = new Audio(url);
    audio.onended = () => { try { URL.revokeObjectURL(url); } catch {} };
    audio.onerror = () => { try { URL.revokeObjectURL(url); } catch {} };
    await audio.play().catch(() => {});
    ttsTestResult.className = 'settings-test-result ok';
    ttsTestResult.textContent = `✓ Sample synthesized${latency ? ` in ${latency} ms` : ''}`;
  } catch (err) {
    ttsTestResult.className = 'settings-test-result err';
    ttsTestResult.textContent = `✗ ${err.message}`;
  } finally {
    if (ttsTestBtn) {
      ttsTestBtn.disabled = false;
      ttsTestBtn.textContent = originalLabel;
    }
  }
}

function applyTtsPreset(preset, ttsPresetModels) {
  const fields = $('#settings-tts-endpoint-fields');
  if (fields) fields.hidden = preset.id === 'browser';
  const refreshBtn = $('#settings-tts-refresh-voices');
  if (refreshBtn) refreshBtn.hidden = preset.id !== 'browser';
  const browserOptsEl = $('#settings-tts-browser-options');
  if (browserOptsEl) browserOptsEl.hidden = preset.id !== 'browser';
  if (preset.id !== 'browser') {
    const urlInput = $('#set-tts-base-url');
    const modelInput = $('#set-tts-model');
    const keyInput = $('#set-tts-key');
    if (urlInput) urlInput.value = preset.base_url;
    if (modelInput) {
      modelInput.placeholder = `e.g. ${preset.model}`;
      if (!modelInput.value.trim() || ttsPresetModels.has(modelInput.value.trim())) {
        modelInput.value = preset.model;
      }
    }
    if (keyInput) keyInput.placeholder = preset.local ? 'optional for localhost' : 'paste your API key';
  }
  const testRes = $('#settings-tts-test-result');
  if (testRes) { testRes.hidden = true; testRes.textContent = ''; }
}

export function wireTtsSection({ tts, activePair, ttsVoicesPayload }) {
  const remoteVoices = Array.isArray(ttsVoicesPayload?.voices) ? ttsVoicesPayload.voices : [];
  let selectedProvider = tts.provider || 'browser';
  const targetSel = $('#set-tts-target-voice');

  populateVoiceSelects(selectedProvider, { tts, activePair, remoteVoices });

  let unsubscribeEngine = null;
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  const onLiveVoicesChanged = () => {
    if (!targetSel || targetSel.isConnected === false || $('#set-tts-target-voice') !== targetSel) {
      unsubscribeEngine?.();
      unsubscribeEngine = null;
      synth?.removeEventListener?.('voiceschanged', onLiveVoicesChanged);
      return;
    }
    if (selectedProvider === 'browser') {
      populateVoiceSelects(selectedProvider, {
        tts,
        activePair,
        remoteVoices,
        waitForVoices: false,
        preserveSelection: true,
      });
    }
  };
  unsubscribeEngine = subscribeVoicesChanged(onLiveVoicesChanged);
  synth?.addEventListener?.('voiceschanged', onLiveVoicesChanged);

  const ttsPresetModels = new Set(TTS_PRESETS.map((p) => p.model).filter(Boolean));
  $$('#settings-tts-presets [data-tts-preset]').forEach((button) => {
    button.addEventListener('click', () => {
      const preset = TTS_PRESETS.find((p) => p.id === button.dataset.ttsPreset);
      if (!preset) return;
      selectedProvider = preset.id;
      syncToggleGroup($$('#settings-tts-presets [data-tts-preset]'), button);
      applyTtsPreset(preset, ttsPresetModels);
      populateVoiceSelects(selectedProvider, { tts, activePair, remoteVoices });
    });
  });

  const ttsTestBtn = $('#settings-tts-test');
  const ttsTestResult = $('#settings-tts-test-result');
  const previewRole = async (role, triggerBtn) => {
    if (!ttsTestResult) return;
    const isBase = role === 'base';
    const selectEl = isBase ? $('#set-tts-base-voice') : $('#set-tts-target-voice');
    const chosenVoice = selectEl?.value || '';
    const langCode = isBase ? baseCode() : targetCode();
    const langLabel = isBase ? baseName() : targetName();
    const sampleText = TTS_SAMPLES[langCode] || TTS_SAMPLES.en;

    if (selectedProvider === 'browser') {
      setVoiceOverride(role, chosenVoice, activePair.id);
      refreshVoices();
      const { voices } = readImmediateBrowserVoices();
      const resolvedVoice = chosenVoice ? pickVoiceFor(voices, role, chosenVoice) : undefined;
      const voiceLabel = resolvedVoice?.name
        ? ` — ${resolvedVoice.name}`
        : (chosenVoice ? ` — ${chosenVoice}` : '');
      ttsTestResult.hidden = false;
      ttsTestResult.className = 'settings-test-result';
      ttsTestResult.textContent = `Testing ${langLabel} voice${voiceLabel}…`;
      speak(sampleText, {
        role,
        provider: 'browser',
        voiceOverride: chosenVoice ? (resolvedVoice || null) : undefined,
        onStart: (utterance) => {
          const activeName = utterance?.voice?.name ? ` — ${utterance.voice.name}` : voiceLabel;
          ttsTestResult.hidden = false;
          ttsTestResult.className = 'settings-test-result ok';
          ttsTestResult.textContent = `✓ Playing ${langLabel} voice${activeName}`;
        },
        onEnd: (utterance) => {
          const activeName = utterance?.voice?.name ? ` — ${utterance.voice.name}` : voiceLabel;
          ttsTestResult.hidden = false;
          ttsTestResult.className = 'settings-test-result ok';
          ttsTestResult.textContent = `✓ Played ${langLabel} voice${activeName}`;
        },
        onError: (_code, message) => {
          ttsTestResult.hidden = false;
          ttsTestResult.className = 'settings-test-result err';
          ttsTestResult.textContent = `✗ ${message || 'Browser speech playback failed.'}`;
        },
      });
      return;
    }
    await runRemoteTtsTest(selectedProvider, chosenVoice, langCode, sampleText, triggerBtn || ttsTestBtn, ttsTestResult);
  };

  if (ttsTestBtn && ttsTestResult) {
    ttsTestBtn.addEventListener('click', () => previewRole('target', ttsTestBtn));
  }
  const previewTargetBtn = $('#settings-tts-preview-target');
  if (previewTargetBtn) {
    previewTargetBtn.addEventListener('click', () => previewRole('target', previewTargetBtn));
  }
  const previewBaseBtn = $('#settings-tts-preview-base');
  if (previewBaseBtn) {
    previewBaseBtn.addEventListener('click', () => previewRole('base', previewBaseBtn));
  }

  const preferOnlineToggle = $('#set-tts-prefer-online');
  if (preferOnlineToggle) {
    preferOnlineToggle.checked = getPreferOnlineBrowserVoices();
    preferOnlineToggle.addEventListener('change', () => {
      setPreferOnlineBrowserVoices(preferOnlineToggle.checked);
      refreshVoices();
      if (selectedProvider === 'browser') {
        populateVoiceSelects(selectedProvider, {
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
      refreshVoicesBtn.disabled = true;
      const prevLabel = refreshVoicesBtn.textContent;
      refreshVoicesBtn.textContent = 'Refreshing…';
      try {
        refreshVoices();
        const voices = await populateVoiceSelects(selectedProvider, {
          tts,
          activePair,
          remoteVoices,
          waitForVoices: true,
          preserveSelection: true,
          timeoutMs: 1200,
        });
        if (ttsTestResult && selectedProvider === 'browser') {
          ttsTestResult.hidden = false;
          ttsTestResult.className = voices.length ? 'settings-test-result ok' : 'settings-test-result err';
          ttsTestResult.textContent = voices.length
            ? `✓ Found ${voices.length} browser voice${voices.length === 1 ? '' : 's'}.`
            : '✗ Browser still reported 0 Web Speech voices.';
        }
      } finally {
        refreshVoicesBtn.disabled = false;
        refreshVoicesBtn.textContent = prevLabel;
      }
    });
  }

  const clearCacheBtn = $('#settings-tts-cache-clear');
  if (clearCacheBtn) {
    clearCacheBtn.addEventListener('click', async () => {
      clearCacheBtn.disabled = true;
      try {
        const res = await api('/api/tts/cache/clear', { method: 'POST' });
        const info = $('#settings-tts-cache-info');
        if (info) info.textContent = '0 clips (0 B)';
        toast(`Cleared ${res.cleared_files || 0} cached audio clips.`);
      } catch (err) {
        toast(err.message, 'err');
      } finally {
        clearCacheBtn.disabled = false;
      }
    });
  }

  return { getSelectedProvider: () => selectedProvider };
}

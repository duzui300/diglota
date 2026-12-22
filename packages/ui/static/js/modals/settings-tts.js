import { $, $$, escapeHtml, syncToggleGroup, toast } from '../lib/dom.js';
import { api } from '../lib/api.js';
import { baseName, getVoiceOverride, listVoicesFor, setVoiceOverride, targetCode, targetName } from '../lib/language.js';
import { ensureVoicesLoaded, refreshVoices, speak } from '../lib/speech.js';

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
          <select id="set-tts-target-voice" aria-label="${escapeHtml(targetName())} voice"></select>
        </div>
        <div class="field">
          <label for="set-tts-base-voice">${escapeHtml(baseName())} voice</label>
          <select id="set-tts-base-voice" aria-label="${escapeHtml(baseName())} voice"></select>
        </div>
      </div>
      <div id="settings-tts-test-result" class="settings-test-result" aria-live="polite" hidden></div>
      <div class="row" style="margin-top:10px;flex-wrap:wrap;gap:8px">
        <button type="button" class="btn sm" id="settings-tts-test">Test voice</button>
        <button type="button" class="btn ghost sm" id="settings-tts-cache-clear">Clear audio cache</button>
        <span class="small muted" id="settings-tts-cache-info">${cacheStats.files} clips (${formatBytes(cacheStats.bytes)})</span>
      </div>
    </section>`;
}

function fillSelect(sel, opts, currentVal) {
  sel.innerHTML = opts
    .map((o) => `<option value="${escapeHtml(o.value)}">${escapeHtml(o.label)}</option>`)
    .join('');
  if (currentVal && !opts.some((o) => o.value === currentVal)) {
    sel.insertAdjacentHTML('beforeend', `<option value="${escapeHtml(currentVal)}">${escapeHtml(currentVal)}</option>`);
  }
  sel.value = currentVal || '';
}

async function populateVoiceSelects(provider, { tts, activePair, remoteVoices }) {
  const targetSel = $('#set-tts-target-voice');
  const baseSel = $('#set-tts-base-voice');
  if (!targetSel || !baseSel) return;

  const savedTarget = (tts.voices?.[activePair.id]?.target) || getVoiceOverride('target', activePair.id) || '';
  const savedBase = (tts.voices?.[activePair.id]?.base) || getVoiceOverride('base', activePair.id) || '';

  if (provider === 'browser') {
    const voices = await ensureVoicesLoaded(300);
    const toOpts = (ranked) => [
      { value: '', label: 'Auto (highest-ranked browser voice)' },
      ...ranked.map((v) => ({
        value: v.voiceURI || v.name,
        label: `${v.name}${v.lang ? ` (${v.lang})` : ''}`,
      })),
    ];
    fillSelect(targetSel, toOpts(listVoicesFor(voices, 'target')), savedTarget);
    fillSelect(baseSel, toOpts(listVoicesFor(voices, 'base')), savedBase);
    return;
  }

  const serverList = remoteVoices.length ? remoteVoices : DEFAULT_REMOTE_VOICES;
  const opts = [
    { value: '', label: 'Auto (server default)' },
    ...serverList.map((v) => ({
      value: v.id || v.name,
      label: v.lang ? `${v.name || v.id} (${v.lang})` : (v.name || v.id),
    })),
  ];
  fillSelect(targetSel, opts, savedTarget);
  fillSelect(baseSel, opts, savedBase);
}

async function runRemoteTtsTest(provider, chosenVoice, langCode, sampleText, ttsTestBtn, ttsTestResult) {
  ttsTestBtn.disabled = true;
  ttsTestBtn.innerHTML = '<span class="spinner"></span> testing…';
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
    ttsTestBtn.disabled = false;
    ttsTestBtn.textContent = 'Test voice';
  }
}

function applyTtsPreset(preset, ttsPresetModels) {
  const fields = $('#settings-tts-endpoint-fields');
  if (fields) fields.hidden = preset.id === 'browser';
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

  populateVoiceSelects(selectedProvider, { tts, activePair, remoteVoices });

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
  if (ttsTestBtn && ttsTestResult) {
    ttsTestBtn.addEventListener('click', async () => {
      const chosenVoice = $('#set-tts-target-voice')?.value || '';
      const langCode = targetCode();
      const sampleText = TTS_SAMPLES[langCode] || TTS_SAMPLES.en;
      if (selectedProvider === 'browser') {
        setVoiceOverride('target', chosenVoice, activePair.id);
        refreshVoices();
        speak(sampleText, 'target');
        ttsTestResult.hidden = false;
        ttsTestResult.className = 'settings-test-result ok';
        ttsTestResult.textContent = `✓ Playing browser voice sample (${targetName()})`;
        return;
      }
      await runRemoteTtsTest(selectedProvider, chosenVoice, langCode, sampleText, ttsTestBtn, ttsTestResult);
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

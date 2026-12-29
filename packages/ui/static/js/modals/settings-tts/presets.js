import { $, $$, escapeHtml, setStatusBanner } from '../../lib/dom.js';
import { toast } from '../../lib/toast.js';
import {
  DEFAULT_BROWSER_NEURAL_MODEL,
  ESTIMATED_MODEL_SIZE_MB,
  getBrowserNeuralState,
  isBrowserNeuralSupported,
} from '../../lib/browser-neural-tts.js';
import {
  baseName,
  getLanguagePair,
  getPreferOnlineBrowserVoices,
  targetName,
} from '../../lib/language.js';
import { effectiveProviderForRole } from '../../lib/speech.js';
import { browserNeuralPanelHtml, focusElementIfVisible } from './neural-panel.js';

export const TTS_PRESETS = [
  { id: 'browser', label: 'Browser Web Speech', base_url: '', model: '', local: true, default_voice: '' },
  {
    id: 'browser_neural',
    label: 'Browser Neural (Kokoro)',
    base_url: '',
    model: DEFAULT_BROWSER_NEURAL_MODEL,
    local: true,
    default_voice: 'af_heart',
  },
  {
    id: 'kokoro',
    label: 'Kokoro-FastAPI',
    base_url: 'http://localhost:8880/v1',
    model: 'kokoro',
    local: true,
    default_voice: 'af_heart',
  },
  {
    id: 'openedai',
    label: 'OpenedAI Speech',
    base_url: 'http://localhost:8000/v1',
    model: 'tts-1',
    local: true,
    default_voice: 'alloy',
  },
  {
    id: 'openai',
    label: 'OpenAI TTS',
    base_url: 'https://api.openai.com/v1',
    model: 'tts-1',
    local: false,
    default_voice: 'alloy',
  },
];

export const LOCAL_SETUP_GUIDES = {
  kokoro: {
    title: 'Run Kokoro-FastAPI locally',
    commands: [
      {
        label: 'Docker (CPU)',
        cmd: 'docker run -p 8880:8880 ghcr.io/remsky/kokoro-fastapi-cpu:latest',
      },
      {
        label: 'uv (Python)',
        cmd: 'uvx --from kokoro-fastapi uvicorn api.src.main:app --host 127.0.0.1 --port 8880',
      },
    ],
  },
  openedai: {
    title: 'Run OpenedAI Speech locally',
    commands: [
      {
        label: 'Docker (CPU)',
        cmd: 'docker run -p 8000:8000 ghcr.io/matatonic/openedai-speech-min:latest',
      },
      {
        label: 'uv (Piper / Coqui)',
        cmd: 'uvx --from openedai-speech python speech.py --port 8000',
      },
    ],
  },
};

export const TTS_SAMPLES = {
  es: 'Hola, esta es una prueba de voz para tu lectura bilingüe.',
  en: 'Hello, this is a voice sample for your bilingual reading session.',
  fr: 'Bonjour, ceci est un exemple de voix pour votre lecture bilingue.',
  de: 'Hallo, dies ist eine Stimmprobe für dein zweisprachiges Lesen.',
  it: 'Ciao, questa è una prova vocale per la tua lettura bilingue.',
  pt: 'Olá, esta é uma amostra de voz para a sua leitura bilíngue.',
  ja: 'こんにちは、これはバイリンガル読書の音声テストです。',
  ko: '안녕하세요, 이중 언어 읽기 음성 테스트입니다.',
  zh: '你好，这是双语阅读的语音测试。',
  hi: 'नमस्ते, यह आपके द्विभाषी पठन सत्र के लिए एक आवाज़ नमूना है।',
  ru: 'Привет, это проверка голоса для вашего двуязычного чтения.',
  ar: 'مرحبًا، هذه عينة صوتية لجلسة القراءة ثنائية اللغة.',
};

export function resolveTtsPresets(payload) {
  return Array.isArray(payload?.presets) && payload.presets.length > 0
    ? payload.presets
    : TTS_PRESETS;
}

export function resolveTtsSamples(payload) {
  const raw = payload?.samples;
  if (raw && typeof raw === 'object' && Object.keys(raw).length > 0) {
    return { ...TTS_SAMPLES, ...raw };
  }
  return TTS_SAMPLES;
}

export function formatBytes(bytes) {
  const num = Number(bytes) || 0;
  if (num < 1024) return `${num} B`;
  if (num < 1024 * 1024) return `${(num / 1024).toFixed(1)} KB`;
  return `${(num / (1024 * 1024)).toFixed(1)} MB`;
}

export function isRemoteProvider(provider) {
  return provider !== 'browser' && provider !== 'browser_neural';
}

function renderNeuralStatusHtml(neuralState) {
  const st = neuralState || getBrowserNeuralState();
  if (!isBrowserNeuralSupported() || st.status === 'unsupported') {
    return '<span class="chip warn">Unavailable</span> <span class="small muted">Browser unsupported</span>';
  }
  if (st.status === 'downloading') {
    const pct = Math.round(Number(st.progress) || 0);
    return `<span class="chip">Downloading…</span> <span class="small muted">${pct}%</span>`;
  }
  if (st.status === 'ready' || st.cached) {
    const dev = st.device ? ` · ${escapeHtml(st.device.toUpperCase())}` : '';
    return `<span class="chip ok">Ready · Local ONNX</span> <span class="small muted">Cached${dev}</span>`;
  }
  if (st.status === 'error') {
    return '<span class="chip warn">Download failed</span>';
  }
  return `<span class="chip">Model not downloaded</span> <span class="small muted">~${ESTIMATED_MODEL_SIZE_MB} MB one-time</span>`;
}

function renderRemoteStatusHtml(provider, { tts = {}, probe = null, checking = false }) {
  if (checking) {
    return '<span class="chip">Checking…</span>';
  }
  const ready = probe ? Boolean(probe.ready) : Boolean(tts.ready);
  if (!ready) {
    return '<span class="chip warn">Incomplete</span>';
  }
  if (probe && probe.reachable === false) {
    return '<span class="chip warn">Unreachable</span>';
  }
  const latencySuffix = probe && Number.isFinite(probe.latency_ms)
    ? ` · ${probe.latency_ms} ms`
    : '';
  const modelText = tts.model || probe?.model || provider;
  return `<span class="chip ok">Ready</span> <span class="small muted">${escapeHtml(modelText)}${escapeHtml(latencySuffix)}</span>`;
}

export function renderStatusHtml(provider, { tts = {}, probe = null, checking = false, neuralState = null } = {}) {
  if (provider === 'browser') {
    return '<span class="chip ok">Browser Web Speech</span>';
  }
  if (provider === 'browser_neural') {
    return renderNeuralStatusHtml(neuralState);
  }
  return renderRemoteStatusHtml(provider, { tts, probe, checking });
}

export function setTtsTestResult(resultEl, text, { kind = '', politeness = 'polite', spokenText = null } = {}) {
  setStatusBanner(resultEl, text, { baseClass: 'settings-test-result', kind, politeness, spokenText });
}

export function setupGuideHtml(provider) {
  const guide = LOCAL_SETUP_GUIDES[provider];
  if (!guide) return '';
  const items = guide.commands.map((item, idx) => `
    <div class="settings-setup-cmd">
      <div class="settings-setup-cmd-head">
        <span class="small muted">${escapeHtml(item.label)}</span>
        <button type="button" class="btn ghost xs" data-copy-cmd="${idx}" aria-label="Copy ${escapeHtml(item.label)} command">Copy</button>
      </div>
      <pre><code>${escapeHtml(item.cmd)}</code></pre>
    </div>`).join('');
  return `
    <details id="settings-tts-setup-guide" class="settings-setup-guide">
      <summary>${escapeHtml(guide.title)} (Docker / uv)</summary>
      <div class="settings-setup-body">${items}</div>
    </details>`;
}

export function ttsEndpointFieldsHtml(tts, ttsIsRemote) {
  const ttsKeyNote = tts.key_set
    ? `Key saved (${escapeHtml(tts.key_hint || 'set')}). Leave blank to keep it.`
    : (tts.local ? 'Optional for local servers.' : 'Required for cloud providers; optional for localhost.');
  return `<div id="settings-tts-endpoint-fields" ${ttsIsRemote ? '' : 'hidden'}>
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
    <div id="settings-tts-setup-slot">${setupGuideHtml(tts.provider || 'browser')}</div>
  </div>`;
}

export function ttsSectionHtml(tts, ttsVoicesPayload, activePair = getLanguagePair()) {
  const ttsProvider = tts.provider || 'browser';
  const providerCfg = { provider: ttsProvider, remoteVoices: ttsVoicesPayload?.voices || [] };
  const targetProvider = effectiveProviderForRole('target', activePair, providerCfg);
  const baseProvider = effectiveProviderForRole('base', activePair, providerCfg);
  const usesBrowserVoices = targetProvider === 'browser' || baseProvider === 'browser';
  const ttsIsRemote = isRemoteProvider(ttsProvider);
  const cacheStats = ttsVoicesPayload?.cache || { files: 0, bytes: 0, max_bytes: 250 * 1024 * 1024 };
  const presets = resolveTtsPresets(ttsVoicesPayload);
  const ttsStatus = renderStatusHtml(ttsProvider, { tts, probe: ttsVoicesPayload });

  return `
    <section class="settings-section settings-tts-card">
      <div class="settings-section-head">
        <h3>Voice &amp; Audio (TTS)</h3>
        <div class="settings-state" id="settings-tts-state">${ttsStatus}</div>
      </div>
      <p class="small muted" style="margin:4px 0 12px">Use built-in browser voices, zero-setup in-browser Kokoro ONNX neural speech, or connect any OpenAI-compatible <code>/v1/audio/speech</code> server (Kokoro-FastAPI, OpenedAI Speech, Piper HTTP, or OpenAI TTS).</p>
      <fieldset class="field">
        <legend>TTS engine preset</legend>
        <div class="chips provider-presets" id="settings-tts-presets" role="group" aria-label="TTS engine presets">
          ${presets.map((p) => {
            const active = p.id === ttsProvider;
            const title = p.base_url
              || (p.id === 'browser_neural' ? 'In-browser Kokoro ONNX neural TTS (English, Spanish, French, Hindi, Italian, Portuguese)' : 'Built-in browser speechSynthesis');
            return `<button type="button" class="choice sm${active ? ' active' : ''}" data-tts-preset="${escapeHtml(p.id)}" aria-pressed="${active ? 'true' : 'false'}"
                    title="${escapeHtml(title)}">${escapeHtml(p.label)}</button>`;
          }).join('')}
        </div>
      </fieldset>
      ${browserNeuralPanelHtml(ttsProvider, activePair)}
      ${ttsEndpointFieldsHtml(tts, ttsIsRemote)}
      <div class="settings-voice-grid">
        <div class="field">
          <label for="set-tts-target-voice" id="set-tts-target-voice-label">${escapeHtml(targetName())} voice</label>
          <div class="settings-voice-row">
            <select id="set-tts-target-voice" aria-label="${escapeHtml(targetName())} voice"></select>
            <button type="button" class="btn ghost xs settings-voice-preview" id="settings-tts-preview-target"
                    title="Preview ${escapeHtml(targetName())} voice" aria-label="Preview ${escapeHtml(targetName())} voice">Preview</button>
          </div>
        </div>
        <div class="field">
          <label for="set-tts-base-voice" id="set-tts-base-voice-label">${escapeHtml(baseName())} voice</label>
          <div class="settings-voice-row">
            <select id="set-tts-base-voice" aria-label="${escapeHtml(baseName())} voice"></select>
            <button type="button" class="btn ghost xs settings-voice-preview" id="settings-tts-preview-base"
                    title="Preview ${escapeHtml(baseName())} voice" aria-label="Preview ${escapeHtml(baseName())} voice">Preview</button>
          </div>
        </div>
      </div>
      <div id="settings-tts-browser-options" class="settings-browser-options" ${usesBrowserVoices ? '' : 'hidden'}>
        <label class="toggle" for="set-tts-prefer-online">
          <input type="checkbox" id="set-tts-prefer-online" ${getPreferOnlineBrowserVoices() ? 'checked' : ''}>
          <span>Prefer online browser voices in Auto mode</span>
        </label>
        <p class="small muted">Uses higher-quality cloud voices (such as Edge Natural or Google voices) when available, with automatic fallback to local voices if offline.</p>
      </div>
      <div id="settings-tts-voice-note" class="settings-voice-note small muted" role="status" aria-live="polite" hidden></div>
      <div id="settings-tts-test-result" class="settings-test-result" hidden></div>
      <div class="row" style="margin-top:10px;flex-wrap:wrap;gap:8px">
        <button type="button" class="btn sm" id="settings-tts-test">Test voice</button>
        <button type="button" class="btn ghost sm" id="settings-tts-check-connection" ${ttsIsRemote ? '' : 'hidden'}>Check connection</button>
        <button type="button" class="btn ghost sm" id="settings-tts-refresh-voices" ${usesBrowserVoices ? '' : 'hidden'}>Refresh voices</button>
        <button type="button" class="btn ghost sm" id="settings-tts-cache-clear">Clear audio cache</button>
        <span class="small muted" id="settings-tts-cache-info">${cacheStats.files} clips (${formatBytes(cacheStats.bytes)})</span>
      </div>
    </section>`;
}

export function wireSetupCopyButtons(provider) {
  const slot = $('#settings-tts-setup-slot');
  if (!slot) return;
  slot.innerHTML = setupGuideHtml(provider);
  const guide = LOCAL_SETUP_GUIDES[provider];
  if (!guide) return;
  $$('[data-copy-cmd]', slot).forEach((btn) => {
    btn.addEventListener('click', async () => {
      const idx = Number(btn.dataset.copyCmd);
      const item = guide.commands[idx];
      if (!item) return;
      try {
        if (navigator?.clipboard?.writeText) {
          await navigator.clipboard.writeText(item.cmd);
          const prev = btn.textContent;
          btn.textContent = 'Copied';
          setTimeout(() => { btn.textContent = prev; }, 1400);
          toast('Setup command copied.');
        }
      } catch {
        toast('Copy failed — select the command manually.', 'err');
      }
    });
  });
}

function toggleNeuralPanelForPreset(presetId) {
  const neuralPanel = $('#settings-tts-browser-neural-panel');
  const active = typeof document !== 'undefined' ? document.activeElement : null;
  const hideNeuralPanel = presetId !== 'browser_neural';
  const focusInNeuralPanel = Boolean(
    hideNeuralPanel
    && neuralPanel
    && active
    && (active === neuralPanel || neuralPanel.contains?.(active) || active === $('#settings-tts-neural-fallback')),
  );
  if (neuralPanel) neuralPanel.hidden = hideNeuralPanel;
  if (focusInNeuralPanel) {
    focusElementIfVisible($(`#settings-tts-presets [data-tts-preset="${presetId}"]`))
      || focusElementIfVisible($('#settings-tts-presets [data-tts-preset="browser"]'));
  }
}

function syncPresetEndpointInputs(preset, remote, ttsPresetModels) {
  const urlInput = $('#set-tts-base-url');
  const modelInput = $('#set-tts-model');
  const keyInput = $('#set-tts-key');
  if (!remote) {
    if (urlInput) urlInput.value = '';
    if (modelInput) modelInput.value = '';
    if (keyInput) keyInput.value = '';
    return;
  }
  if (urlInput) urlInput.value = preset.base_url;
  if (modelInput) {
    modelInput.placeholder = `e.g. ${preset.model}`;
    if (!modelInput.value.trim() || ttsPresetModels.has(modelInput.value.trim())) {
      modelInput.value = preset.model;
    }
  }
  if (keyInput) keyInput.placeholder = preset.local ? 'optional for localhost' : 'paste your API key';
  wireSetupCopyButtons(preset.id);
}

export function applyTtsPreset(preset, ttsPresetModels, pair = getLanguagePair()) {
  const remote = isRemoteProvider(preset.id);
  const usesBrowserVoices = effectiveProviderForRole('target', pair, preset.id) === 'browser'
    || effectiveProviderForRole('base', pair, preset.id) === 'browser';
  const fields = $('#settings-tts-endpoint-fields');
  if (fields) fields.hidden = !remote;
  toggleNeuralPanelForPreset(preset.id);

  const refreshBtn = $('#settings-tts-refresh-voices');
  if (refreshBtn) refreshBtn.hidden = !usesBrowserVoices;
  const checkBtn = $('#settings-tts-check-connection');
  if (checkBtn) checkBtn.hidden = !remote;
  const browserOptsEl = $('#settings-tts-browser-options');
  if (browserOptsEl) browserOptsEl.hidden = !usesBrowserVoices;

  syncPresetEndpointInputs(preset, remote, ttsPresetModels);

  const testRes = $('#settings-tts-test-result');
  if (testRes) { testRes.hidden = true; testRes.textContent = ''; }
}

export function updateVoicePairLabels(pair) {
  const tName = targetName(pair);
  const bName = baseName(pair);
  const targetLabel = $('#set-tts-target-voice-label');
  const baseLabel = $('#set-tts-base-voice-label');
  const targetSel = $('#set-tts-target-voice');
  const baseSel = $('#set-tts-base-voice');
  const previewTargetBtn = $('#settings-tts-preview-target');
  const previewBaseBtn = $('#settings-tts-preview-base');
  if (targetLabel) targetLabel.textContent = `${tName} voice`;
  if (baseLabel) baseLabel.textContent = `${bName} voice`;
  if (targetSel) targetSel.setAttribute('aria-label', `${tName} voice`);
  if (baseSel) baseSel.setAttribute('aria-label', `${bName} voice`);
  if (previewTargetBtn) {
    previewTargetBtn.title = `Preview ${tName} voice`;
    previewTargetBtn.setAttribute('aria-label', `Preview ${tName} voice`);
  }
  if (previewBaseBtn) {
    previewBaseBtn.title = `Preview ${bName} voice`;
    previewBaseBtn.setAttribute('aria-label', `Preview ${bName} voice`);
  }
}

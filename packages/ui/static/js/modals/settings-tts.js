import { $, $$, announce, escapeHtml, syncToggleGroup, toast } from '../lib/dom.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import {
  DEFAULT_BROWSER_NEURAL_MODEL,
  ESTIMATED_MODEL_SIZE_MB,
  KOKORO_BROWSER_VOICES,
  cancelBrowserNeuralDownload,
  clearBrowserNeuralCache,
  getBrowserNeuralCacheStatus,
  getBrowserNeuralState,
  isBrowserNeuralSupported,
  preloadBrowserNeuralModel,
  subscribeBrowserNeuralState,
  synthesizeBrowserNeural,
} from '../lib/browser-neural-tts.js';
import {
  baseCode,
  baseName,
  buildBrowserVoiceGroups,
  getPreferOnlineBrowserVoices,
  getVoiceOverride,
  partitionVoicesFor,
  pickVoiceFor,
  setPreferOnlineBrowserVoices,
  targetCode,
  targetName,
} from '../lib/language.js';
import { clearPrefetchCache, ensureVoicesLoaded, refreshVoices, speak, subscribeVoicesChanged } from '../lib/speech.js';
import { DEFAULT_REMOTE_VOICES, browserAutoLabel, fillGroupedSelect } from '../lib/voice-picker.js';

export const TTS_PRESETS = [
  { id: 'browser', label: 'Browser Web Speech', base_url: '', model: '', local: true },
  {
    id: 'browser_neural',
    label: 'Browser Neural (Kokoro)',
    base_url: '',
    model: DEFAULT_BROWSER_NEURAL_MODEL,
    local: true,
  },
  { id: 'kokoro', label: 'Kokoro-FastAPI', base_url: 'http://localhost:8880/v1', model: 'kokoro', local: true },
  { id: 'openedai', label: 'OpenedAI Speech', base_url: 'http://localhost:8000/v1', model: 'tts-1', local: true },
  { id: 'openai', label: 'OpenAI TTS', base_url: 'https://api.openai.com/v1', model: 'tts-1', local: false },
];

const LOCAL_SETUP_GUIDES = {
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

const TTS_SAMPLES = {
  es: 'Hola, esta es una prueba de voz para tu lectura bilingüe.',
  en: 'Hello, this is a voice sample for your bilingual reading session.',
  fr: 'Bonjour, ceci est un exemple de voix pour votre lecture bilingue.',
  de: 'Hallo, dies ist eine Stimmprobe für dein zweisprachiges Lesen.',
  ja: 'こんにちは、これはバイリンガル読書の音声テストです。',
  ko: '안녕하세요, 이중 언어 읽기 음성 테스트입니다.',
  zh: '你好，这是双语阅读的语音测试。',
};

function formatBytes(bytes) {
  const num = Number(bytes) || 0;
  if (num < 1024) return `${num} B`;
  if (num < 1024 * 1024) return `${(num / 1024).toFixed(1)} KB`;
  return `${(num / (1024 * 1024)).toFixed(1)} MB`;
}

function isRemoteProvider(provider) {
  return provider !== 'browser' && provider !== 'browser_neural';
}

function renderStatusHtml(provider, { tts = {}, probe = null, checking = false, neuralState = null } = {}) {
  if (provider === 'browser') {
    return '<span class="chip ok">Browser Web Speech</span>';
  }
  if (provider === 'browser_neural') {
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
  if (checking) {
    return '<span class="chip">Checking…</span>';
  }
  const hasUrl = Boolean(probe?.base_url ?? tts.base_url);
  const ready = probe ? Boolean(probe.ready) : Boolean(tts.ready);
  if (!ready && !hasUrl) {
    return '<span class="chip warn">Incomplete</span>';
  }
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

function setupGuideHtml(provider) {
  const guide = LOCAL_SETUP_GUIDES[provider];
  if (!guide) return '';
  const items = guide.commands.map((item, idx) => `
    <div class="settings-setup-cmd">
      <div class="settings-setup-cmd-head">
        <span class="small muted">${escapeHtml(item.label)}</span>
        <button type="button" class="btn ghost xs" data-copy-cmd="${idx}">Copy</button>
      </div>
      <pre><code>${escapeHtml(item.cmd)}</code></pre>
    </div>`).join('');
  return `
    <details id="settings-tts-setup-guide" class="settings-setup-guide">
      <summary>${escapeHtml(guide.title)} (Docker / uv)</summary>
      <div class="settings-setup-body">${items}</div>
    </details>`;
}

let activePreviewAudio = null;
let activePreviewUrl = '';

export function stopPreviewAudio() {
  const audio = activePreviewAudio;
  const url = activePreviewUrl;
  activePreviewAudio = null;
  activePreviewUrl = '';
  if (audio) {
    audio.onended = null;
    audio.onerror = null;
    try { audio.pause?.(); } catch {}
  }
  if (url) {
    try { URL.revokeObjectURL(url); } catch {}
  }
}

function focusElementIfVisible(el) {
  if (!el || el.hidden || typeof el.focus !== 'function') return false;
  el.focus();
  return true;
}

function browserNeuralPanelHtml(provider) {
  const hidden = provider !== 'browser_neural';
  const st = getBrowserNeuralState();
  const pct = st.status === 'ready' || st.cached ? 100 : Math.round(Number(st.progress) || 0);
  const downloading = st.status === 'downloading';
  const cached = st.status === 'ready' || st.cached;
  const unsupported = !isBrowserNeuralSupported() || st.status === 'unsupported';
  const statusText = unsupported
    ? (st.error || 'This browser does not support Web Workers or WebAssembly.')
    : (downloading
      ? `Downloading Kokoro ONNX model (${pct}%)${st.file ? ` · ${st.file}` : ''}…`
      : (cached
        ? 'Kokoro ONNX model is cached in this browser for offline neural speech.'
        : (st.status === 'error'
          ? `Download failed: ${st.error || 'check your connection'}`
          : `Zero-setup neural voices for English, Spanish, French, Hindi, Italian, and Portuguese running locally in a Web Worker (~${ESTIMATED_MODEL_SIZE_MB} MB one-time download, cached in browser).`)));

  return `
    <div id="settings-tts-browser-neural-panel" class="settings-browser-neural" ${hidden ? 'hidden' : ''}>
      <div class="settings-neural-head">
        <span class="small" id="settings-tts-neural-status" role="status" aria-live="polite">${escapeHtml(statusText)}</span>
      </div>
      <div class="settings-neural-progress-wrap" id="settings-tts-neural-progress-wrap" ${(downloading || cached) ? '' : 'hidden'}>
        <div class="settings-neural-progress-bar" role="progressbar" aria-label="Kokoro model download progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}">
          <div class="settings-neural-progress-fill" id="settings-tts-neural-progress-fill" style="width:${pct}%"></div>
        </div>
      </div>
      <div class="row" style="margin-top:8px;flex-wrap:wrap;gap:8px">
        <button type="button" class="btn sm" id="settings-tts-neural-download" ${(downloading || cached || unsupported) ? 'hidden' : ''}>Download model (~${ESTIMATED_MODEL_SIZE_MB} MB)</button>
        <button type="button" class="btn ghost sm" id="settings-tts-neural-cancel" ${downloading ? '' : 'hidden'}>Cancel download</button>
        <button type="button" class="btn ghost sm" id="settings-tts-neural-clear" ${cached ? '' : 'hidden'}>Clear model cache</button>
        <button type="button" class="btn ghost sm" id="settings-tts-neural-fallback" ${(unsupported || st.status === 'error') ? '' : 'hidden'}>Switch to Browser Web Speech</button>
      </div>
    </div>`;
}

function ttsEndpointFieldsHtml(tts, ttsIsRemote) {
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

export function ttsSectionHtml(tts, ttsVoicesPayload) {
  const ttsProvider = tts.provider || 'browser';
  const ttsIsBrowser = ttsProvider === 'browser';
  const ttsIsRemote = isRemoteProvider(ttsProvider);
  const cacheStats = ttsVoicesPayload?.cache || { files: 0, bytes: 0, max_bytes: 250 * 1024 * 1024 };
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
          ${TTS_PRESETS.map((p) => {
            const active = p.id === ttsProvider;
            const title = p.base_url
              || (p.id === 'browser_neural' ? 'In-browser Kokoro ONNX neural TTS (English, Spanish, French, Hindi, Italian, Portuguese)' : 'Built-in browser speechSynthesis');
            return `<button type="button" class="choice sm${active ? ' active' : ''}" data-tts-preset="${escapeHtml(p.id)}" aria-pressed="${active ? 'true' : 'false'}"
                    title="${escapeHtml(title)}">${escapeHtml(p.label)}</button>`;
          }).join('')}
        </div>
      </fieldset>
      ${browserNeuralPanelHtml(ttsProvider)}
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
      <div id="settings-tts-browser-options" class="settings-browser-options" ${ttsIsBrowser ? '' : 'hidden'}>
        <label class="toggle" for="set-tts-prefer-online">
          <input type="checkbox" id="set-tts-prefer-online" ${getPreferOnlineBrowserVoices() ? 'checked' : ''}>
          <span>Prefer online browser voices in Auto mode</span>
        </label>
        <p class="small muted">Uses higher-quality cloud voices (such as Edge Natural or Google voices) when available, with automatic fallback to local voices if offline.</p>
      </div>
      <div id="settings-tts-voice-note" class="settings-voice-note small muted" role="status" aria-live="polite" hidden></div>
      <div id="settings-tts-test-result" class="settings-test-result" role="status" aria-live="polite" hidden></div>
      <div class="row" style="margin-top:10px;flex-wrap:wrap;gap:8px">
        <button type="button" class="btn sm" id="settings-tts-test">Test voice</button>
        <button type="button" class="btn ghost sm" id="settings-tts-check-connection" ${ttsIsRemote ? '' : 'hidden'}>Check connection</button>
        <button type="button" class="btn ghost sm" id="settings-tts-refresh-voices" ${ttsIsBrowser ? '' : 'hidden'}>Refresh voices</button>
        <button type="button" class="btn ghost sm" id="settings-tts-cache-clear">Clear audio cache</button>
        <span class="small muted" id="settings-tts-cache-info">${cacheStats.files} clips (${formatBytes(cacheStats.bytes)})</span>
      </div>
    </section>`;
}

function updateBrowserVoiceNote(noteEl, { synthAvailable, checking = false, allVoices = [], targetMatching = [], pair = null }) {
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

function updateRemoteVoiceNote(noteEl, probe) {
  if (!noteEl) return;
  if (probe && (probe.fallback_used || probe.reachable === false)) {
    noteEl.hidden = false;
    noteEl.className = 'settings-voice-note small warn';
    const reason = probe.error ? ` (${probe.error})` : '';
    noteEl.textContent = `Endpoint unreachable${reason}. Showing default placeholder voices — start your local server and click Check connection.`;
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
  { tts, activePair, remoteVoices, probe = null, waitForVoices = true, preserveSelection = false, timeoutMs = 1200 },
) {
  const targetSel = $('#set-tts-target-voice');
  const baseSel = $('#set-tts-base-voice');
  const noteEl = $('#settings-tts-voice-note');
  const refreshBtn = $('#settings-tts-refresh-voices');
  const checkBtn = $('#settings-tts-check-connection');
  const browserOptsEl = $('#settings-tts-browser-options');
  if (!targetSel || !baseSel) return [];

  if (refreshBtn) refreshBtn.hidden = provider !== 'browser';
  if (checkBtn) checkBtn.hidden = !isRemoteProvider(provider);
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
      const targetPart = partitionVoicesFor(voices, 'target', { pair: activePair });
      const basePart = partitionVoicesFor(voices, 'base', { pair: activePair });
      const autoLabel = browserAutoLabel();
      fillGroupedSelect(
        targetSel,
        {
          autoLabel,
          groups: buildBrowserVoiceGroups(targetPart, targetName(activePair)),
        },
        targetValue,
      );
      fillGroupedSelect(
        baseSel,
        {
          autoLabel,
          groups: buildBrowserVoiceGroups(basePart, baseName(activePair)),
        },
        baseValue,
      );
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

  if (provider === 'browser_neural') {
    if (noteEl) {
      noteEl.hidden = true;
      noteEl.textContent = '';
    }
    const flatOptions = KOKORO_BROWSER_VOICES.map((v) => ({
      value: v.id,
      label: v.lang ? `${v.name} (${v.lang})` : v.name,
    }));
    fillGroupedSelect(targetSel, { autoLabel: 'Auto (language-matched Kokoro)', flatOptions }, savedTarget);
    fillGroupedSelect(baseSel, { autoLabel: 'Auto (language-matched Kokoro)', flatOptions }, savedBase);
    return KOKORO_BROWSER_VOICES;
  }

  updateRemoteVoiceNote(noteEl, probe);
  const serverList = Array.isArray(remoteVoices) && remoteVoices.length ? remoteVoices : DEFAULT_REMOTE_VOICES;
  const flatOptions = serverList.map((v) => ({
    value: v.id || v.name,
    label: v.lang ? `${v.name || v.id} (${v.lang})` : (v.name || v.id),
  }));
  fillGroupedSelect(targetSel, { autoLabel: 'Auto (language-matched)', flatOptions }, savedTarget);
  fillGroupedSelect(baseSel, { autoLabel: 'Auto (language-matched)', flatOptions }, savedBase);
  return serverList;
}

async function runRemoteTtsTest(provider, role, chosenVoice, langCode, sampleText, ttsTestBtn, ttsTestResult) {
  stopPreviewAudio();
  const originalLabel = ttsTestBtn ? ttsTestBtn.textContent : 'Test voice';
  if (ttsTestBtn) {
    ttsTestBtn.disabled = true;
    ttsTestBtn.innerHTML = '<span class="spinner" aria-hidden="true"></span> testing…';
  }
  ttsTestResult.hidden = false;
  ttsTestResult.className = 'settings-test-result';
  ttsTestResult.textContent = 'Synthesizing sample…';
  try {
    const payload = {
      provider,
      base_url: $('#set-tts-base-url')?.value.trim() || null,
      model: $('#set-tts-model')?.value.trim() || null,
      role,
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
    stopPreviewAudio();
    const audio = new Audio(url);
    activePreviewAudio = audio;
    activePreviewUrl = url;
    audio.onended = () => {
      if (activePreviewAudio === audio) {
        activePreviewAudio = null;
        activePreviewUrl = '';
      }
      try { URL.revokeObjectURL(url); } catch {}
      announce('Voice sample playback finished.', { politeness: 'polite' });
    };
    audio.onerror = () => {
      if (activePreviewAudio === audio) {
        activePreviewAudio = null;
        activePreviewUrl = '';
      }
      try { URL.revokeObjectURL(url); } catch {}
      announce('Voice sample playback failed.', { politeness: 'assertive' });
    };
    await audio.play().catch((err) => {
      logWarn('settings-tts', 'Voice sample playback failed', err);
    });
    ttsTestResult.className = 'settings-test-result ok';
    ttsTestResult.textContent = `✓ Sample synthesized${latency ? ` in ${latency} ms` : ''}`;
  } catch (err) {
    ttsTestResult.className = 'settings-test-result err';
    ttsTestResult.textContent = `✗ ${err.message}`;
    announce(err.message || 'Voice test failed.', { politeness: 'assertive' });
  } finally {
    if (ttsTestBtn) {
      ttsTestBtn.disabled = false;
      ttsTestBtn.textContent = originalLabel;
    }
  }
}

function wireSetupCopyButtons(provider) {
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

function applyTtsPreset(preset, ttsPresetModels) {
  const remote = isRemoteProvider(preset.id);
  const fields = $('#settings-tts-endpoint-fields');
  if (fields) fields.hidden = !remote;
  const neuralPanel = $('#settings-tts-browser-neural-panel');
  const active = typeof document !== 'undefined' ? document.activeElement : null;
  const hideNeuralPanel = preset.id !== 'browser_neural';
  const focusInNeuralPanel = Boolean(
    hideNeuralPanel
    && neuralPanel
    && active
    && (active === neuralPanel || neuralPanel.contains?.(active) || active === $('#settings-tts-neural-fallback')),
  );
  if (neuralPanel) neuralPanel.hidden = hideNeuralPanel;
  if (focusInNeuralPanel) {
    focusElementIfVisible($(`#settings-tts-presets [data-tts-preset="${preset.id}"]`))
      || focusElementIfVisible($('#settings-tts-presets [data-tts-preset="browser"]'));
  }
  const refreshBtn = $('#settings-tts-refresh-voices');
  if (refreshBtn) refreshBtn.hidden = preset.id !== 'browser';
  const checkBtn = $('#settings-tts-check-connection');
  if (checkBtn) checkBtn.hidden = !remote;
  const browserOptsEl = $('#settings-tts-browser-options');
  if (browserOptsEl) browserOptsEl.hidden = preset.id !== 'browser';
  const urlInput = $('#set-tts-base-url');
  const modelInput = $('#set-tts-model');
  const keyInput = $('#set-tts-key');
  if (remote) {
    if (urlInput) urlInput.value = preset.base_url;
    if (modelInput) {
      modelInput.placeholder = `e.g. ${preset.model}`;
      if (!modelInput.value.trim() || ttsPresetModels.has(modelInput.value.trim())) {
        modelInput.value = preset.model;
      }
    }
    if (keyInput) keyInput.placeholder = preset.local ? 'optional for localhost' : 'paste your API key';
    wireSetupCopyButtons(preset.id);
  } else {
    if (urlInput) urlInput.value = '';
    if (modelInput) modelInput.value = '';
    if (keyInput) keyInput.value = '';
  }
  const testRes = $('#settings-tts-test-result');
  if (testRes) { testRes.hidden = true; testRes.textContent = ''; }
}

function updateVoicePairLabels(pair) {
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

function wireNeuralModelControls({ selectPresetById }) {
  const dlBtn = $('#settings-tts-neural-download');
  if (dlBtn) {
    dlBtn.addEventListener('click', async () => {
      try {
        await preloadBrowserNeuralModel();
        toast('Kokoro ONNX model downloaded and cached.', 'ok');
      } catch (err) {
        if (err?.name !== 'AbortError') {
          toast(err?.message || 'Model download failed.', 'err');
        }
      }
    });
  }
  const cancelBtn = $('#settings-tts-neural-cancel');
  if (cancelBtn) {
    cancelBtn.addEventListener('click', () => {
      cancelBrowserNeuralDownload();
      toast('Model download canceled.');
    });
  }
  const clearNeuralBtn = $('#settings-tts-neural-clear');
  if (clearNeuralBtn) {
    clearNeuralBtn.addEventListener('click', async () => {
      clearNeuralBtn.disabled = true;
      try {
        await clearBrowserNeuralCache();
        clearPrefetchCache();
        toast('Cleared cached Kokoro ONNX model.');
      } finally {
        clearNeuralBtn.disabled = false;
      }
    });
  }
  const fallbackBtn = $('#settings-tts-neural-fallback');
  if (fallbackBtn) {
    fallbackBtn.addEventListener('click', () => {
      selectPresetById('browser');
      toast('Switched to Browser Web Speech.');
    });
  }
}

function wireConnectionCheck({ getSelectedProvider, probeCandidateVoices, ttsTestResult }) {
  const checkConnBtn = $('#settings-tts-check-connection');
  if (!checkConnBtn) return;
  checkConnBtn.addEventListener('click', async () => {
    const provider = getSelectedProvider();
    if (!isRemoteProvider(provider)) return;
    checkConnBtn.disabled = true;
    const prev = checkConnBtn.textContent;
    checkConnBtn.textContent = 'Checking…';
    try {
      const baseUrl = $('#set-tts-base-url')?.value.trim() || '';
      const res = await probeCandidateVoices(provider, baseUrl, { refresh: true });
      if (ttsTestResult && res) {
        ttsTestResult.hidden = false;
        if (res.reachable) {
          ttsTestResult.className = 'settings-test-result ok';
          const lat = Number.isFinite(res.latency_ms) ? ` in ${res.latency_ms} ms` : '';
          const msg = `Connected${lat} (${(res.voices || []).length} voices)`;
          ttsTestResult.textContent = `✓ ${msg}`;
        } else {
          ttsTestResult.className = 'settings-test-result err';
          const errMsg = res.error || 'Endpoint unreachable';
          ttsTestResult.textContent = `✗ ${errMsg}`;
          announce(errMsg, { politeness: 'assertive' });
        }
      }
    } finally {
      checkConnBtn.disabled = false;
      checkConnBtn.textContent = prev;
    }
  });
}

function previewBrowserRole({ role, currentPair, chosenVoice, langLabel, sampleText, ttsTestResult }) {
  stopPreviewAudio();
  // Ephemeral preview: do NOT call setVoiceOverride() or mutate localStorage.
  const { voices } = readImmediateBrowserVoices();
  const resolvedVoice = chosenVoice ? pickVoiceFor(voices, role, chosenVoice, currentPair) : undefined;
  const voiceLabel = resolvedVoice?.name
    ? ` — ${resolvedVoice.name}`
    : (chosenVoice ? ` — ${chosenVoice}` : '');
  ttsTestResult.hidden = false;
  ttsTestResult.className = 'settings-test-result';
  ttsTestResult.textContent = `Testing ${langLabel} voice${voiceLabel}…`;
  speak(sampleText, {
    role,
    pair: currentPair,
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
      const errText = message || 'Browser speech playback failed.';
      ttsTestResult.textContent = `✗ ${errText}`;
      announce(errText, { politeness: 'assertive' });
    },
  });
}

async function previewBrowserNeuralRole({ chosenVoice, langCode, langLabel, sampleText, triggerBtn, ttsTestResult }) {
  stopPreviewAudio();
  const originalLabel = triggerBtn ? triggerBtn.textContent : 'Test voice';
  if (triggerBtn) {
    triggerBtn.disabled = true;
    triggerBtn.innerHTML = '<span class="spinner" aria-hidden="true"></span> testing…';
  }
  ttsTestResult.hidden = false;
  ttsTestResult.className = 'settings-test-result';
  ttsTestResult.textContent = `Synthesizing ${langLabel} sample locally…`;
  try {
    const started = performance.now();
    const blob = await synthesizeBrowserNeural(sampleText, { voice: chosenVoice, lang: langCode });
    const elapsed = Math.round(performance.now() - started);
    const url = URL.createObjectURL(blob);
    stopPreviewAudio();
    const audio = new Audio(url);
    activePreviewAudio = audio;
    activePreviewUrl = url;
    audio.onended = () => {
      if (activePreviewAudio === audio) {
        activePreviewAudio = null;
        activePreviewUrl = '';
      }
      try { URL.revokeObjectURL(url); } catch {}
      announce(`Played ${langLabel} sample.`, { politeness: 'polite' });
    };
    audio.onerror = () => {
      if (activePreviewAudio === audio) {
        activePreviewAudio = null;
        activePreviewUrl = '';
      }
      try { URL.revokeObjectURL(url); } catch {}
      announce('Browser neural sample playback failed.', { politeness: 'assertive' });
    };
    await audio.play().catch((err) => {
      logWarn('settings-tts', 'Browser neural voice sample playback failed', err);
    });
    ttsTestResult.className = 'settings-test-result ok';
    ttsTestResult.textContent = `✓ Sample synthesized locally in ${elapsed} ms`;
  } catch (err) {
    ttsTestResult.className = 'settings-test-result err';
    const errText = err?.message || 'Browser neural synthesis failed.';
    ttsTestResult.textContent = `✗ ${errText}`;
    announce(errText, { politeness: 'assertive' });
  } finally {
    if (triggerBtn) {
      triggerBtn.disabled = false;
      triggerBtn.textContent = originalLabel;
    }
  }
}

function wireVoicePreviewControls({ getSelectedProvider, getCurrentPair, ttsTestResult }) {
  const ttsTestBtn = $('#settings-tts-test');
  const previewRole = async (role, triggerBtn) => {
    if (!ttsTestResult) return;
    const provider = getSelectedProvider();
    const currentPair = getCurrentPair();
    const isBase = role === 'base';
    const selectEl = isBase ? $('#set-tts-base-voice') : $('#set-tts-target-voice');
    const chosenVoice = selectEl?.value || '';
    const langCode = isBase ? baseCode(currentPair) : targetCode(currentPair);
    const langLabel = isBase ? baseName(currentPair) : targetName(currentPair);
    const sampleText = TTS_SAMPLES[langCode] || TTS_SAMPLES.en;

    if (provider === 'browser') {
      previewBrowserRole({ role, currentPair, chosenVoice, langLabel, sampleText, ttsTestResult });
      return;
    }
    if (provider === 'browser_neural') {
      await previewBrowserNeuralRole({
        chosenVoice,
        langCode,
        langLabel,
        sampleText,
        triggerBtn: triggerBtn || ttsTestBtn,
        ttsTestResult,
      });
      return;
    }
    await runRemoteTtsTest(provider, role, chosenVoice, langCode, sampleText, triggerBtn || ttsTestBtn, ttsTestResult);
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
}

function wireVoiceUtilityControls({ tts, getSelectedProvider, getCurrentPair, getRemoteVoices, ttsTestResult }) {
  const preferOnlineToggle = $('#set-tts-prefer-online');
  if (preferOnlineToggle) {
    preferOnlineToggle.checked = getPreferOnlineBrowserVoices();
    preferOnlineToggle.addEventListener('change', () => {
      setPreferOnlineBrowserVoices(preferOnlineToggle.checked);
      refreshVoices();
      if (getSelectedProvider() === 'browser') {
        populateVoiceSelects('browser', {
          tts,
          activePair: getCurrentPair(),
          remoteVoices: getRemoteVoices(),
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
        const provider = getSelectedProvider();
        const voices = await populateVoiceSelects(provider, {
          tts,
          activePair: getCurrentPair(),
          remoteVoices: getRemoteVoices(),
          waitForVoices: true,
          preserveSelection: true,
          timeoutMs: 1200,
        });
        if (ttsTestResult && provider === 'browser') {
          ttsTestResult.hidden = false;
          if (voices.length) {
            ttsTestResult.className = 'settings-test-result ok';
            const msg = `Found ${voices.length} browser voice${voices.length === 1 ? '' : 's'}.`;
            ttsTestResult.textContent = `✓ ${msg}`;
          } else {
            ttsTestResult.className = 'settings-test-result err';
            const errMsg = 'Browser still reported 0 Web Speech voices.';
            ttsTestResult.textContent = `✗ ${errMsg}`;
            announce(errMsg, { politeness: 'assertive' });
          }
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
        clearPrefetchCache();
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
}

export function wireTtsSection({ tts, activePair, ttsVoicesPayload }) {
  let currentPair = activePair;
  let remoteVoices = Array.isArray(ttsVoicesPayload?.voices) ? ttsVoicesPayload.voices : [];
  let latestProbe = ttsVoicesPayload || null;
  let selectedProvider = tts.provider || 'browser';
  let probeSeq = 0;
  const targetSel = $('#set-tts-target-voice');
  const stateEl = $('#settings-tts-state');
  const ttsTestResult = $('#settings-tts-test-result');

  const syncStatusChip = ({ checking = false, neuralState = null } = {}) => {
    if (!stateEl) return;
    stateEl.innerHTML = renderStatusHtml(selectedProvider, {
      tts: {
        ...tts,
        provider: selectedProvider,
        base_url: $('#set-tts-base-url')?.value.trim() ?? tts.base_url,
        model: $('#set-tts-model')?.value.trim() ?? tts.model,
      },
      probe: latestProbe,
      checking,
      neuralState,
    });
  };

  const syncNeuralPanel = (st = getBrowserNeuralState()) => {
    const statusEl = $('#settings-tts-neural-status');
    const progWrap = $('#settings-tts-neural-progress-wrap');
    const progFill = $('#settings-tts-neural-progress-fill');
    const progBar = progWrap?.querySelector?.('[role="progressbar"]');
    const dlBtn = $('#settings-tts-neural-download');
    const cancelBtn = $('#settings-tts-neural-cancel');
    const clearBtn = $('#settings-tts-neural-clear');
    const fbBtn = $('#settings-tts-neural-fallback');
    const downloading = st.status === 'downloading';
    const cached = st.status === 'ready' || st.cached;
    const unsupported = !isBrowserNeuralSupported() || st.status === 'unsupported';
    const pct = cached ? 100 : Math.round(Number(st.progress) || 0);

    if (statusEl) {
      statusEl.textContent = unsupported
        ? (st.error || 'This browser does not support Web Workers or WebAssembly.')
        : (downloading
          ? `Downloading Kokoro ONNX model (${pct}%)${st.file ? ` · ${st.file}` : ''}…`
          : (cached
            ? `Kokoro ONNX model is cached in this browser for offline neural speech${st.device ? ` (${st.device.toUpperCase()})` : ''}.`
            : (st.status === 'error'
              ? `Download failed: ${st.error || 'check your connection'}`
              : `Zero-setup neural voices for English, Spanish, French, Hindi, Italian, and Portuguese running locally in a Web Worker (~${ESTIMATED_MODEL_SIZE_MB} MB one-time download, cached in browser).`)));
    }
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    const hideDl = downloading || cached || unsupported;
    const hideCancel = !downloading;
    const hideClear = !cached;
    const hideFb = !(unsupported || st.status === 'error');

    if (progWrap) progWrap.hidden = !(downloading || cached);
    if (progFill) progFill.style.width = `${pct}%`;
    if (progBar) progBar.setAttribute('aria-valuenow', String(pct));
    if (dlBtn) dlBtn.hidden = hideDl;
    if (cancelBtn) cancelBtn.hidden = hideCancel;
    if (clearBtn) clearBtn.hidden = hideClear;
    if (fbBtn) fbBtn.hidden = hideFb;

    if (active) {
      if (active === dlBtn && hideDl) {
        focusElementIfVisible(cancelBtn) || focusElementIfVisible(clearBtn) || focusElementIfVisible(fbBtn);
      } else if (active === cancelBtn && hideCancel) {
        focusElementIfVisible(dlBtn) || focusElementIfVisible(clearBtn) || focusElementIfVisible(fbBtn);
      } else if (active === clearBtn && hideClear) {
        focusElementIfVisible(dlBtn) || focusElementIfVisible(fbBtn);
      } else if (active === fbBtn && hideFb) {
        focusElementIfVisible(dlBtn) || focusElementIfVisible($('#settings-tts-presets [data-tts-preset="browser"]'));
      }
    }
    if (selectedProvider === 'browser_neural') {
      syncStatusChip({ neuralState: st });
    }
  };

  wireSetupCopyButtons(selectedProvider);
  populateVoiceSelects(selectedProvider, { tts, activePair: currentPair, remoteVoices, probe: latestProbe });

  if (selectedProvider === 'browser_neural') {
    getBrowserNeuralCacheStatus()
      .then(() => syncNeuralPanel())
      .catch((err) => {
        logWarn('settings-tts', 'Failed to refresh browser neural cache status', err);
      });
  }

  const probeCandidateVoices = async (provider, baseUrl, { refresh = true } = {}) => {
    const mySeq = ++probeSeq;
    syncStatusChip({ checking: true });
    const body = { provider, refresh: Boolean(refresh) };
    if (baseUrl) body.base_url = baseUrl;
    try {
      const payload = await api('/api/tts/voices/probe', { method: 'POST', body });
      if (mySeq !== probeSeq || selectedProvider !== provider) return null;
      latestProbe = payload;
      remoteVoices = Array.isArray(payload?.voices) ? payload.voices : [];
      syncStatusChip();
      await populateVoiceSelects(selectedProvider, {
        tts,
        activePair: currentPair,
        remoteVoices,
        probe: latestProbe,
        preserveSelection: true,
      });
      return payload;
    } catch (err) {
      if (mySeq !== probeSeq || selectedProvider !== provider) return null;
      latestProbe = {
        provider,
        ready: Boolean(baseUrl),
        reachable: false,
        fallback_used: true,
        error: err?.message || 'Connection check failed.',
        voices: DEFAULT_REMOTE_VOICES,
      };
      remoteVoices = DEFAULT_REMOTE_VOICES;
      syncStatusChip();
      await populateVoiceSelects(selectedProvider, {
        tts,
        activePair: currentPair,
        remoteVoices,
        probe: latestProbe,
        preserveSelection: true,
      });
      return latestProbe;
    }
  };

  let unsubscribeEngine = null;
  let unsubscribeNeural = null;
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : null;
  const cleanup = () => {
    stopPreviewAudio();
    unsubscribeEngine?.();
    unsubscribeEngine = null;
    unsubscribeNeural?.();
    unsubscribeNeural = null;
    synth?.removeEventListener?.('voiceschanged', onLiveVoicesChanged);
  };
  const onLiveVoicesChanged = () => {
    if (!targetSel || targetSel.isConnected === false || $('#set-tts-target-voice') !== targetSel) {
      cleanup();
      return;
    }
    if (selectedProvider === 'browser') {
      populateVoiceSelects(selectedProvider, {
        tts,
        activePair: currentPair,
        remoteVoices,
        waitForVoices: false,
        preserveSelection: true,
      });
    }
  };
  unsubscribeEngine = subscribeVoicesChanged(onLiveVoicesChanged);
  unsubscribeNeural = subscribeBrowserNeuralState(syncNeuralPanel);
  synth?.addEventListener?.('voiceschanged', onLiveVoicesChanged);

  const ttsPresetModels = new Set(TTS_PRESETS.map((p) => p.model).filter(Boolean));
  const selectPresetById = (presetId) => {
    const preset = TTS_PRESETS.find((p) => p.id === presetId);
    const button = $(`#settings-tts-presets [data-tts-preset="${presetId}"]`);
    if (!preset) return;
    selectedProvider = preset.id;
    if (button) syncToggleGroup($$('#settings-tts-presets [data-tts-preset]'), button);
    applyTtsPreset(preset, ttsPresetModels);
    if (preset.id === 'browser_neural') {
      latestProbe = null;
      syncNeuralPanel();
      getBrowserNeuralCacheStatus()
        .then(() => syncNeuralPanel())
        .catch((err) => {
          logWarn('settings-tts', 'Failed to refresh browser neural cache status', err);
        });
      populateVoiceSelects(selectedProvider, { tts, activePair: currentPair, remoteVoices: KOKORO_BROWSER_VOICES });
      return;
    }
    if (preset.id === 'browser') {
      latestProbe = null;
      syncStatusChip();
      populateVoiceSelects(selectedProvider, { tts, activePair: currentPair, remoteVoices });
      return;
    }
    remoteVoices = [];
    latestProbe = null;
    populateVoiceSelects(selectedProvider, { tts, activePair: currentPair, remoteVoices: [], probe: null });
    probeCandidateVoices(preset.id, $('#set-tts-base-url')?.value.trim() || preset.base_url, { refresh: true });
  };

  $$('#settings-tts-presets [data-tts-preset]').forEach((button) => {
    button.addEventListener('click', () => selectPresetById(button.dataset.ttsPreset));
  });

  wireNeuralModelControls({ selectPresetById });
  wireConnectionCheck({
    getSelectedProvider: () => selectedProvider,
    probeCandidateVoices,
    ttsTestResult,
  });
  wireVoicePreviewControls({
    getSelectedProvider: () => selectedProvider,
    getCurrentPair: () => currentPair,
    ttsTestResult,
  });
  wireVoiceUtilityControls({
    tts,
    getSelectedProvider: () => selectedProvider,
    getCurrentPair: () => currentPair,
    getRemoteVoices: () => remoteVoices,
    ttsTestResult,
  });

  return {
    getSelectedProvider: () => selectedProvider,
    onPairChanged: (nextPair) => {
      if (!nextPair) return;
      currentPair = nextPair;
      updateVoicePairLabels(currentPair);
      populateVoiceSelects(selectedProvider, {
        tts,
        activePair: currentPair,
        remoteVoices,
        probe: latestProbe,
        waitForVoices: false,
        preserveSelection: false,
      });
    },
    cleanup,
  };
}

import { bindConfirmAction } from '../lib/confirm-action.js';
import { $, $$, announce, escapeHtml, syncToggleGroup } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { runFocusPreservingAction } from '../lib/busy-action.js';
import { api } from '../lib/api.js';
import { clearRecentErrors, getRecentErrors, logWarn } from '../lib/diag.js';
import { onPairChanged } from '../lib/events.js';
import { prefs, refreshDuePill, savePref } from '../lib/state.js';
import { getLanguagePair } from '../lib/language.js';
import { syncLanguageLabels } from '../components/shell.js';
import { refreshVoices, syncTtsConfig } from '../lib/speech.js';
import { closeModal, openModal } from '../components/overlays.js';
import { isRemoteProvider, ttsSectionHtml, wireTtsSection } from './settings-tts.js';

const PROVIDER_PRESETS = [
  { id: 'openai', label: 'OpenAI', base_url: 'https://api.openai.com/v1', model: 'gpt-4o-mini', local: false },
  { id: 'deepseek', label: 'DeepSeek', base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat', local: false },
  { id: 'openrouter', label: 'OpenRouter', base_url: 'https://openrouter.ai/api/v1', model: 'openai/gpt-4o-mini', local: false },
  { id: 'ollama', label: 'Ollama', base_url: 'http://localhost:11434/v1', model: 'qwen2.5:7b', local: true },
  { id: 'lmstudio', label: 'LM Studio', base_url: 'http://localhost:1234/v1', model: 'local-model', local: true },
];

const LOCAL_LOOKUP_PRESETS = [
  { id: 'ollama', label: 'Ollama (local)', base_url: 'http://localhost:11434/v1', model: 'qwen2.5:7b', local: true },
  { id: 'lmstudio', label: 'LM Studio (local)', base_url: 'http://localhost:1234/v1', model: 'local-model', local: true },
];

function defaultAiSectionHtml(llm) {
  const defaultStatus = llm.ready
    ? `<span class="chip ok">Ready</span> <span class="small muted">${escapeHtml(llm.model || '')}</span>`
    : '<span class="chip warn">Not configured</span> <span class="small muted">Reading and review still work offline.</span>';
  const keyNote = llm.key_set
    ? `Key saved (${escapeHtml(llm.key_hint || 'set')}). Leave blank to keep it.`
    : (llm.local ? 'Optional for local servers.' : 'Required for cloud providers; optional for localhost.');

  return `
    <section class="settings-section">
      <div class="settings-section-head">
        <h3>Default AI model</h3>
        <div class="settings-state">${defaultStatus}</div>
      </div>
      <p class="small muted" style="margin:4px 0 12px">Used for weaving new lessons, grammar explanations, and sentence translations.</p>
      <fieldset class="field">
        <legend>Quick presets</legend>
        <div class="chips provider-presets" id="settings-presets" role="group" aria-label="Quick presets">
          ${PROVIDER_PRESETS.map((p) => `
            <button type="button" class="choice sm" data-preset="${escapeHtml(p.id)}" aria-pressed="false"
                    title="${escapeHtml(p.base_url)}">${escapeHtml(p.label)}</button>`).join('')}
        </div>
      </fieldset>
      <div class="field">
        <label for="set-base-url">API base URL</label>
        <input type="text" id="set-base-url" autocapitalize="off" autocorrect="off" spellcheck="false"
               placeholder="https://api.openai.com/v1" value="${escapeHtml(llm.base_url || '')}">
      </div>
      <div class="field">
        <label for="set-model">Model</label>
        <input type="text" id="set-model" autocapitalize="off" autocorrect="off" spellcheck="false"
               placeholder="e.g. gpt-4o-mini or qwen2.5:7b" value="${escapeHtml(llm.model || '')}">
      </div>
      <div class="field">
        <label for="set-key">API key <span class="muted">${keyNote}</span></label>
        <input type="password" id="set-key" autocapitalize="off" autocorrect="off" spellcheck="false"
               placeholder="${llm.key_set ? 'leave blank to keep current key' : 'paste your API key (optional for localhost)'}">
        <p class="small muted" style="margin:6px 0 0">Stored locally on this machine and sent only to your chosen endpoint.</p>
      </div>
      <div id="settings-test-result" class="settings-test-result" aria-live="polite" hidden></div>
      <div class="row" style="margin-top:10px">
        <button type="button" class="btn sm" id="settings-test">Test connection</button>
        <button type="button" class="btn ghost sm" id="settings-clear">Clear key</button>
      </div>
    </section>`;
}

function localLookupSectionHtml(lookup) {
  const lookupStatus = lookup.override
    ? (lookup.ready
      ? `<span class="chip ok">Custom: ${escapeHtml(lookup.effective_model || lookup.model || 'ready')}</span>`
      : '<span class="chip warn">Incomplete</span>')
    : '<span class="chip">Using default model</span>';
  const lookupKeyNote = lookup.key_set
    ? `Key saved (${escapeHtml(lookup.key_hint || 'set')}).`
    : (lookup.local ? 'Optional for local servers.' : 'Optional for localhost or same endpoint.');

  return `
    <section class="settings-section settings-lookup-card">
      <div class="settings-section-head">
        <h3>Local / Fast Word Lookup model <span class="muted small">(optional)</span></h3>
        <div class="settings-state">${lookupStatus}</div>
      </div>
      <p class="small muted" style="margin:4px 0 12px">Route quick word lookups to a fast local model (like Ollama or LM Studio) while keeping your default model for weaving full lessons.</p>
      <fieldset class="field">
        <legend>Local server presets</legend>
        <div class="chips provider-presets" id="settings-lookup-presets" role="group" aria-label="Local server presets">
          ${LOCAL_LOOKUP_PRESETS.map((p) => `
            <button type="button" class="choice sm" data-lookup-preset="${escapeHtml(p.id)}" aria-pressed="false"
                    title="${escapeHtml(p.base_url)}">${escapeHtml(p.label)}</button>`).join('')}
        </div>
      </fieldset>
      <div class="field">
        <label for="set-lookup-base-url">API base URL <span class="muted">(leave blank to use default)</span></label>
        <input type="text" id="set-lookup-base-url" autocapitalize="off" autocorrect="off" spellcheck="false"
               placeholder="http://localhost:11434/v1" value="${escapeHtml(lookup.base_url || '')}">
      </div>
      <div class="field">
        <label for="set-lookup-model">Model <span class="muted">(leave blank to use default)</span></label>
        <input type="text" id="set-lookup-model" autocapitalize="off" autocorrect="off" spellcheck="false"
               placeholder="e.g. qwen2.5:7b or gemma3:4b" value="${escapeHtml(lookup.model || '')}">
      </div>
      <div class="field">
        <label for="set-lookup-key">API key <span class="muted">${lookupKeyNote}</span></label>
        <input type="password" id="set-lookup-key" autocapitalize="off" autocorrect="off" spellcheck="false"
               placeholder="${lookup.key_set ? 'leave blank to keep current key' : 'optional for localhost'}">
      </div>
      <div id="settings-lookup-test-result" class="settings-test-result" aria-live="polite" hidden></div>
      <div class="row" style="margin-top:10px">
        <button type="button" class="btn sm" id="settings-lookup-test">Test lookup connection</button>
        <button type="button" class="btn ghost sm" id="set-lookup-clear">Use default model</button>
      </div>
    </section>`;
}

function shortcutsSectionHtml() {
  return `
    <section class="settings-section settings-shortcuts-card">
      <div class="settings-section-head">
        <h3>Keyboard shortcuts</h3>
      </div>
      <p class="small muted" style="margin:4px 0 10px">Disable single-key shortcuts if you use voice dictation or prefer not to trigger actions from unmodified letter keys. Quick switcher (Ctrl/Cmd+K) and Esc stay active.</p>
      <label class="toggle" for="set-shortcuts-enabled">
        <input type="checkbox" id="set-shortcuts-enabled" ${prefs.shortcutsEnabled !== false ? 'checked' : ''}>
        <span>Enable single-key shortcuts</span>
      </label>
    </section>`;
}

function formatDiagTime(ts) {
  try {
    return new Date(ts).toISOString().slice(11, 19);
  } catch {
    return '';
  }
}

function renderDiagnosticsEntriesHtml(entries) {
  if (!entries.length) {
    return '<p class="small muted" style="margin:0">No recent errors recorded.</p>';
  }
  const items = [...entries].reverse().map((entry) => {
    const time = formatDiagTime(entry.ts);
    const level = entry.level === 'error' ? 'error' : 'warn';
    const scope = entry.scope || 'app';
    const message = entry.message || '';
    const errMsg = entry.error?.message && entry.error.message !== message ? entry.error.message : '';
    const reqId = entry.error?.requestId || '';
    return `
      <li style="padding:6px 8px;border:1px solid var(--line);border-radius:var(--radius-sm);background:var(--page)">
        <div class="row" style="gap:6px;margin-bottom:2px">
          <span class="chip ${level === 'error' ? 'warn' : ''}">${escapeHtml(level)}</span>
          <strong class="small">${escapeHtml(scope)}</strong>
          ${time ? `<span class="small muted">${escapeHtml(time)}</span>` : ''}
          ${reqId ? `<code class="small">req:${escapeHtml(reqId)}</code>` : ''}
        </div>
        <div class="small">${escapeHtml(message)}${errMsg ? ` — <span class="muted">${escapeHtml(errMsg)}</span>` : ''}</div>
      </li>`;
  }).join('');
  return `<ul style="list-style:none;margin:0;padding:0;max-height:220px;overflow:auto;display:grid;gap:6px">${items}</ul>`;
}

function diagnosticsSectionHtml() {
  const entries = getRecentErrors();
  const countLabel = `${entries.length} ${entries.length === 1 ? 'event' : 'events'}`;
  return `
    <section class="settings-section settings-diagnostics-card" aria-labelledby="settings-diag-heading">
      <div class="settings-section-head">
        <h3 id="settings-diag-heading">Diagnostics</h3>
        <div class="settings-state" id="settings-diag-count">
          <span class="chip ${entries.length ? 'warn' : ''}">${escapeHtml(countLabel)}</span>
        </div>
      </div>
      <p class="small muted" style="margin:4px 0 10px">Recent local warnings and errors kept in memory on this device. Nothing is sent anywhere.</p>
      <div id="settings-diag-list" class="settings-diag-list" aria-live="polite">
        ${renderDiagnosticsEntriesHtml(entries)}
      </div>
      <div id="settings-diag-status" class="settings-test-result" aria-live="polite" hidden></div>
      <div class="row" style="margin-top:10px">
        <button type="button" class="btn sm" id="settings-diag-copy">Copy diagnostics</button>
        <button type="button" class="btn ghost sm" id="settings-diag-clear">Clear</button>
      </div>
    </section>`;
}

function wireDiagnosticsSection() {
  const listEl = $('#settings-diag-list');
  const countEl = $('#settings-diag-count');
  const statusEl = $('#settings-diag-status');
  const copyBtn = $('#settings-diag-copy');
  const clearBtn = $('#settings-diag-clear');
  if (!listEl) return;

  const setDiagStatus = (text, kind = '') => {
    if (!statusEl) return;
    statusEl.hidden = false;
    statusEl.className = `settings-test-result ${kind}`.trim();
    statusEl.textContent = text;
  };

  const renderDiagnostics = () => {
    const entries = getRecentErrors();
    const countLabel = `${entries.length} ${entries.length === 1 ? 'event' : 'events'}`;
    if (countEl) {
      countEl.innerHTML = `<span class="chip ${entries.length ? 'warn' : ''}">${escapeHtml(countLabel)}</span>`;
    }
    listEl.innerHTML = renderDiagnosticsEntriesHtml(entries);
  };

  copyBtn?.addEventListener('click', async () => {
    const entries = getRecentErrors();
    const payload = JSON.stringify({
      generatedAt: new Date().toISOString(),
      source: 'web-ui',
      count: entries.length,
      entries,
    }, null, 2);
    try {
      if (!navigator?.clipboard?.writeText) {
        throw new Error('Clipboard API is unavailable.');
      }
      await navigator.clipboard.writeText(payload);
      setDiagStatus('✓ Copied diagnostics to clipboard.', 'ok');
      toast('Diagnostics copied.', 'ok');
      announce('Diagnostics copied to clipboard.', { politeness: 'polite' });
    } catch (err) {
      logWarn('settings', 'Failed to copy diagnostics', err);
      renderDiagnostics();
      setDiagStatus('✗ Could not copy diagnostics to clipboard.', 'err');
      toast('Could not copy diagnostics.', 'err');
      announce('Could not copy diagnostics.', { politeness: 'assertive' });
    }
  });

  clearBtn?.addEventListener('click', () => {
    clearRecentErrors();
    renderDiagnostics();
    setDiagStatus('✓ Diagnostics cleared.', 'ok');
    toast('Diagnostics cleared.');
    announce('Diagnostics cleared.', { politeness: 'polite' });
  });
}

function summarizeSaved(fresh) {
  const parts = [];
  if (fresh.llm?.ready) parts.push(`default: ${fresh.llm.model}`);
  if (fresh.lookup_llm?.override) {
    parts.push(fresh.lookup_llm.ready ? `lookup: ${fresh.lookup_llm.effective_model}` : 'lookup: incomplete');
  }
  return parts.length ? `Saved (${parts.join(', ')}).` : 'Settings saved.';
}

function wireProbe({ btnId, resultId, role, urlId, modelId, keyId, label }) {
  const btn = $(btnId);
  const resultEl = $(resultId);
  if (!btn || !resultEl) return;
  btn.addEventListener('click', async () => {
    await runFocusPreservingAction(
      btn,
      async () => {
        resultEl.hidden = false;
        resultEl.className = 'settings-test-result';
        resultEl.textContent = 'Testing endpoint…';
        const payload = {
          role,
          base_url: $(urlId).value.trim() || null,
          model: $(modelId).value.trim() || null,
        };
        const typedKey = $(keyId).value.trim();
        if (typedKey) payload.api_key = typedKey;
        try {
          const res = await api('/api/settings/test', { method: 'POST', body: payload });
          resultEl.className = 'settings-test-result ok';
          resultEl.textContent = `✓ Connected in ${res.latency_ms} ms${res.model ? ` (${res.model})` : ''}`;
        } catch (err) {
          resultEl.className = 'settings-test-result err';
          resultEl.textContent = `✗ ${err.message || 'Connection failed'}`;
        }
      },
      { busyHtml: '<span class="spinner" aria-hidden="true"></span> testing…', restoreLabel: label },
    );
  });
}

function wirePresetGroup({ selector, attr, presets, urlId, modelId, keyId, resultId }) {
  const presetModels = new Set(presets.map((p) => p.model));
  $$(selector).forEach((button) => {
    button.addEventListener('click', () => {
      const preset = presets.find((p) => p.id === button.dataset[attr]);
      if (!preset) return;
      syncToggleGroup($$(selector), button);
      const urlInput = $(urlId);
      const modelInput = $(modelId);
      const keyInput = keyId ? $(keyId) : null;
      if (urlInput) urlInput.value = preset.base_url;
      if (modelInput) {
        modelInput.placeholder = `e.g. ${preset.model}`;
        if (!modelInput.value.trim() || presetModels.has(modelInput.value.trim())) {
          modelInput.value = preset.model;
        }
      }
      if (keyInput) keyInput.placeholder = preset.local ? 'optional for local servers' : 'paste your API key';
      const res = $(resultId);
      if (res) { res.hidden = true; res.textContent = ''; }
    });
  });
}

function wireQuitButton() {
  const button = $('#settings-quit');
  if (!button) return;
  bindConfirmAction(button, {
    confirmText: 'Quit the app?',
    confirmAriaLabel: 'Confirm quit the app',
    confirmTitle: 'Click again to stop Diglota',
    announceMessage: () => 'Confirm quit the app. Activate again to stop Diglota.',
    onConfirm: async (_event, { disarm }) => {
      await runFocusPreservingAction(button, async () => {
        try {
          await api('/api/quit', { method: 'POST' });
          closeModal();
          toast('Stopped. Everything is saved. You can close this tab.');
        } catch (err) {
          disarm();
          announce(err.message || 'Could not stop the app.', { politeness: 'assertive' });
          toast(err.message, 'err');
        }
      });
    },
  });
}

function buildSettingsPayload(ttsSection, activePair) {
  const body = {
    llm_base_url: $('#set-base-url').value.trim(),
    llm_model: $('#set-model').value.trim(),
    lookup_llm_base_url: $('#set-lookup-base-url').value.trim(),
    lookup_llm_model: $('#set-lookup-model').value.trim(),
    ...ttsSection.readValues(activePair),
  };
  const defaultKey = $('#set-key').value.trim();
  if (defaultKey) body.llm_api_key = defaultKey;
  const lookupKey = $('#set-lookup-key').value.trim();
  if (lookupKey) body.lookup_llm_api_key = lookupKey;
  else if (!body.lookup_llm_base_url && !body.lookup_llm_model) body.lookup_llm_api_key = '';
  return body;
}

export async function openSettings() {
  let current;
  let ttsVoicesPayload = null;
  try {
    [current, ttsVoicesPayload] = await Promise.all([
      api('/api/settings'),
      api('/api/tts/voices').catch((err) => {
        logWarn('settings', 'Failed to load TTS voices', err);
        return null;
      }),
    ]);
  } catch (err) {
    toast(err.message, 'err');
    return;
  }

  const llm = current.llm || {};
  const lookup = current.lookup_llm || {};
  const tts = current.tts || { provider: 'browser', ready: true, voices: {} };
  let activePair = getLanguagePair();
  let unsubscribePairChanged = null;
  let ttsSection = null;

  openModal('Settings', `
    ${defaultAiSectionHtml(llm)}
    ${localLookupSectionHtml(lookup)}
    ${ttsSectionHtml(tts, ttsVoicesPayload)}
    ${shortcutsSectionHtml()}
    ${diagnosticsSectionHtml()}
    <div class="row settings-footer">
      <button type="button" class="btn primary" id="settings-save">Save settings</button>
      <span class="spacer"></span>
      <button type="button" class="btn ghost sm" id="settings-quit"
              title="Stop the local app server. Everything is already saved on disk.">Quit the app</button>
    </div>`, {
    onClose: () => {
      unsubscribePairChanged?.();
      unsubscribePairChanged = null;
      ttsSection?.cleanup?.();
    },
  });

  const send = async (body, button, { reopen = false } = {}) => {
    const label = button?.textContent;
    await runFocusPreservingAction(
      button,
      async () => {
        try {
          const fresh = await api('/api/settings', { method: 'POST', body });
          if (fresh.tts) {
            syncTtsConfig(fresh.tts);
            if (fresh.tts.provider && isRemoteProvider(fresh.tts.provider) && fresh.tts.ready) {
              api('/api/tts/voices')
                .then((v) => { if (v) syncTtsConfig(v); })
                .catch((err) => {
                  logWarn('settings', 'Failed to refresh TTS voices after save', err);
                });
            }
          }
          refreshVoices();
          await refreshDuePill();
          syncLanguageLabels();
          toast(summarizeSaved(fresh), 'ok');
          if (reopen) openSettings();
          else closeModal();
        } catch (err) {
          toast(err.message, 'err');
        }
      },
      { busyHtml: '<span class="spinner" aria-hidden="true"></span> saving', restoreLabel: label },
    );
  };

  const shortcutsToggle = $('#set-shortcuts-enabled');
  if (shortcutsToggle) {
    shortcutsToggle.addEventListener('change', () => {
      savePref('shortcutsEnabled', shortcutsToggle.checked);
      toast(shortcutsToggle.checked ? 'Single-key shortcuts enabled' : 'Single-key shortcuts disabled');
    });
  }

  ttsSection = wireTtsSection({ tts, activePair, ttsVoicesPayload });

  unsubscribePairChanged = onPairChanged(() => {
    activePair = getLanguagePair();
    ttsSection?.onPairChanged?.(activePair);
  });

  $('#settings-save').addEventListener('click', () => {
    send(buildSettingsPayload(ttsSection, activePair), $('#settings-save'));
  });

  wirePresetGroup({
    selector: '#settings-presets [data-preset]',
    attr: 'preset',
    presets: PROVIDER_PRESETS,
    urlId: '#set-base-url',
    modelId: '#set-model',
    keyId: '#set-key',
    resultId: '#settings-test-result',
  });
  wirePresetGroup({
    selector: '#settings-lookup-presets [data-lookup-preset]',
    attr: 'lookupPreset',
    presets: LOCAL_LOOKUP_PRESETS,
    urlId: '#set-lookup-base-url',
    modelId: '#set-lookup-model',
    resultId: '#settings-lookup-test-result',
  });

  wireProbe({
    btnId: '#settings-test',
    resultId: '#settings-test-result',
    role: 'default',
    urlId: '#set-base-url',
    modelId: '#set-model',
    keyId: '#set-key',
    label: 'Test connection',
  });
  wireProbe({
    btnId: '#settings-lookup-test',
    resultId: '#settings-lookup-test-result',
    role: 'lookup',
    urlId: '#set-lookup-base-url',
    modelId: '#set-lookup-model',
    keyId: '#set-lookup-key',
    label: 'Test lookup connection',
  });

  $('#settings-clear').addEventListener('click', () =>
    send({ llm_api_key: '', llm_base_url: '', llm_model: '' }, $('#settings-clear'), { reopen: true }));
  $('#set-lookup-clear').addEventListener('click', () =>
    send({ lookup_llm_api_key: '', lookup_llm_base_url: '', lookup_llm_model: '' }, $('#set-lookup-clear'), { reopen: true }));
  wireDiagnosticsSection();
  wireQuitButton();
}

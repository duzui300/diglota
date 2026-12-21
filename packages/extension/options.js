import { $, clearFieldError, setFieldError } from './vendor/dom.js';
import { discoverServer, normalizeServerUrl, probeServer } from './lib/server.js';

const STORAGE_SERVER_KEY = 'diglota.serverUrl';
const STORAGE_THEME_KEY = 'diglota.theme';

function setStatus(message, kind = '') {
  const el = $('#status-msg');
  if (!el) return;
  el.hidden = false;
  el.textContent = message;
  el.className = `status ${kind}`.trim();
}

async function init() {
  const stored = await chrome.storage.local.get([STORAGE_SERVER_KEY, STORAGE_THEME_KEY]);
  const theme = stored[STORAGE_THEME_KEY]
    || (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'night' : 'paper');
  document.documentElement.dataset.theme = theme;

  const input = $('#server-url');
  if (input) input.value = stored[STORAGE_SERVER_KEY] || '';

  const extIdEl = $('#ext-id');
  if (extIdEl) extIdEl.textContent = chrome.runtime.id || '(unavailable)';
}

$('#btn-save')?.addEventListener('click', async () => {
  const input = $('#server-url');
  const statusEl = $('#status-msg');
  const raw = (input?.value || '').trim();
  if (raw) {
    const normalized = normalizeServerUrl(raw);
    if (!normalized) {
      if (statusEl) statusEl.className = 'status err';
      setFieldError(
        input,
        statusEl,
        'Enter a valid local loopback URL such as http://127.0.0.1:8787.',
        { hideOnClear: false },
      );
      return;
    }
    clearFieldError(input, statusEl, { hide: false, clearText: false });
    input.value = normalized;
    await chrome.storage.local.set({ [STORAGE_SERVER_KEY]: normalized });
    setStatus(`Saved custom server: ${normalized}`, 'ok');
    return;
  }
  clearFieldError(input, statusEl, { hide: false, clearText: false });
  await chrome.storage.local.set({ [STORAGE_SERVER_KEY]: '' });
  setStatus('Saved. Using automatic local server discovery.', 'ok');
});

$('#btn-test')?.addEventListener('click', async () => {
  const input = $('#server-url');
  const statusEl = $('#status-msg');
  clearFieldError(input, statusEl, { hide: false, clearText: false });
  const raw = (input?.value || '').trim();
  setStatus('Checking connection…');
  if (raw) {
    const res = await probeServer(raw, { timeoutMs: 2000 });
    if (res.ok) {
      const pair = res.status?.active_pair || res.status?.language_pair || '';
      const mode = res.status?.mode || 'web';
      setStatus(`Connected to ${res.baseUrl} (${mode}${pair ? `, ${pair}` : ''}).`, 'ok');
    } else if (res.code === 'origin_refused') {
      setStatus(
        `${res.error} Copy your extension ID below and restart Diglota with DIGLOT_ALLOWED_EXTENSION_IDS set.`,
        'err',
      );
    } else {
      setStatus(res.error || 'Could not reach Diglota at that address.', 'err');
    }
    return;
  }
  const found = await discoverServer({ timeoutMs: 1500 });
  if (found.ok) {
    const pair = found.status?.active_pair || found.status?.language_pair || '';
    const mode = found.status?.mode || 'web';
    setStatus(`Auto-discovered ${found.baseUrl} (${mode}${pair ? `, ${pair}` : ''}).`, 'ok');
  } else if (found.code === 'origin_refused') {
    setStatus(
      `${found.error} Copy your extension ID below and restart Diglota with DIGLOT_ALLOWED_EXTENSION_IDS set.`,
      'err',
    );
  } else {
    setStatus(found.error || 'No running Diglota server found.', 'err');
  }
});

$('#btn-reset')?.addEventListener('click', async () => {
  const input = $('#server-url');
  if (input) input.value = '';
  clearFieldError(input, $('#status-msg'), { hide: false, clearText: false });
  await chrome.storage.local.set({ [STORAGE_SERVER_KEY]: '' });
  setStatus('Reset to automatic discovery.', 'ok');
});

$('#btn-copy-id')?.addEventListener('click', async () => {
  const id = chrome.runtime.id || '';
  if (!id) return;
  try {
    await navigator.clipboard.writeText(id);
    setStatus('Copied extension ID to clipboard.', 'ok');
  } catch {
    setStatus('Select and copy the extension ID above.', '');
  }
});

init();

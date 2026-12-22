import { $, clearFieldError, setFieldError } from './vendor/dom.js';
import { discoverServer, normalizeServerUrl, probeServer } from './lib/server.js';

export const STORAGE_SERVER_KEY = 'diglota.serverUrl';
export const STORAGE_THEME_KEY = 'diglota.theme';

export function createOptionsController({
  doc = typeof document !== 'undefined' ? document : null,
  win = typeof window !== 'undefined' ? window : null,
  chromeApi = typeof chrome !== 'undefined' ? chrome : null,
  nav = typeof navigator !== 'undefined' ? navigator : null,
  probeServerImpl = probeServer,
  discoverServerImpl = discoverServer,
  normalizeServerUrlImpl = normalizeServerUrl,
} = {}) {
  const query = (sel) => (doc ? $(sel, doc) : null);

  function setStatus(message, kind = '') {
    const el = query('#status-msg');
    if (!el) return;
    el.hidden = false;
    el.textContent = message;
    el.className = `status ${kind}`.trim();
  }

  async function init() {
    const stored = await chromeApi.storage.local.get([STORAGE_SERVER_KEY, STORAGE_THEME_KEY]);
    const theme = stored[STORAGE_THEME_KEY]
      || (win?.matchMedia && win.matchMedia('(prefers-color-scheme: dark)').matches ? 'night' : 'paper');
    if (doc?.documentElement) {
      doc.documentElement.dataset.theme = theme;
    }

    const input = query('#server-url');
    if (input) input.value = stored[STORAGE_SERVER_KEY] || '';

    const extIdEl = query('#ext-id');
    if (extIdEl) extIdEl.textContent = chromeApi?.runtime?.id || '(unavailable)';
  }

  async function handleSave() {
    const input = query('#server-url');
    const statusEl = query('#status-msg');
    const raw = (input?.value || '').trim();
    if (raw) {
      const normalized = normalizeServerUrlImpl(raw);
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
      await chromeApi.storage.local.set({ [STORAGE_SERVER_KEY]: normalized });
      setStatus(`Saved custom server: ${normalized}`, 'ok');
      return;
    }
    clearFieldError(input, statusEl, { hide: false, clearText: false });
    await chromeApi.storage.local.set({ [STORAGE_SERVER_KEY]: '' });
    setStatus('Saved. Using automatic local server discovery.', 'ok');
  }

  async function handleTest() {
    const input = query('#server-url');
    const statusEl = query('#status-msg');
    clearFieldError(input, statusEl, { hide: false, clearText: false });
    const raw = (input?.value || '').trim();
    setStatus('Checking connection…');
    if (raw) {
      const res = await probeServerImpl(raw, { timeoutMs: 2000 });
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
    const found = await discoverServerImpl({ timeoutMs: 1500 });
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
  }

  async function handleReset() {
    const input = query('#server-url');
    if (input) input.value = '';
    clearFieldError(input, query('#status-msg'), { hide: false, clearText: false });
    await chromeApi.storage.local.set({ [STORAGE_SERVER_KEY]: '' });
    setStatus('Reset to automatic discovery.', 'ok');
  }

  async function handleCopyId() {
    const id = chromeApi?.runtime?.id || '';
    if (!id) return;
    try {
      await nav.clipboard.writeText(id);
      setStatus('Copied extension ID to clipboard.', 'ok');
    } catch {
      setStatus('Select and copy the extension ID above.', '');
    }
  }

  function bind() {
    query('#btn-save')?.addEventListener('click', handleSave);
    query('#btn-test')?.addEventListener('click', handleTest);
    query('#btn-reset')?.addEventListener('click', handleReset);
    query('#btn-copy-id')?.addEventListener('click', handleCopyId);
  }

  return {
    setStatus,
    init,
    handleSave,
    handleTest,
    handleReset,
    handleCopyId,
    bind,
  };
}

if (typeof document !== 'undefined' && typeof chrome !== 'undefined' && chrome?.storage?.local) {
  const controller = createOptionsController();
  controller.bind();
  controller.init();
}

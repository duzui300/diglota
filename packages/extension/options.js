import { $, clearFieldError, setFieldError } from './vendor/dom.js';
import { installGlobalErrorHandlers, logError } from './vendor/diag.js';
import { THEME_STORAGE_KEY, applyThemeToDocument, resolveTheme } from './vendor/theme.js';
import { discoverServer, normalizeServerUrl, probeServer } from './lib/server.js';

export const STORAGE_SERVER_KEY = 'diglota.serverUrl';
export const STORAGE_THEME_KEY = THEME_STORAGE_KEY;

export function resolveExtensionId(chromeApi) {
  try {
    if (typeof chromeApi?.runtime?.getURL === 'function') {
      const rawUrl = chromeApi.runtime.getURL('');
      if (rawUrl) {
        const host = new URL(rawUrl).hostname;
        if (host) return host;
      }
    }
  } catch {
    // Fall back to chrome.runtime.id when getURL is unavailable or throws.
  }
  return chromeApi?.runtime?.id || '';
}

function formatOriginRefusedMessage(errorText) {
  const base = String(errorText || 'Diglota refused this extension origin.').trim();
  if (/DIGLOT_ALLOWED_EXTENSION_IDS/i.test(base) && /copy|settings/i.test(base)) {
    return base;
  }
  return `${base} Copy your extension ID below and restart Diglota with DIGLOT_ALLOWED_EXTENSION_IDS set.`;
}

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

  function setStatus(message, kind = '', selector = '#status-msg') {
    const el = query(selector) || query('#status-msg');
    if (!el) return;
    el.hidden = false;
    el.textContent = message;
    el.className = `status ${kind}`.trim();
  }

  async function init() {
    const stored = await chromeApi.storage.local.get([STORAGE_SERVER_KEY, STORAGE_THEME_KEY]);
    const theme = resolveTheme(stored[STORAGE_THEME_KEY], win);
    applyThemeToDocument(theme, doc);

    const input = query('#server-url');
    if (input) input.value = stored[STORAGE_SERVER_KEY] || '';

    const extIdEl = query('#ext-id');
    if (extIdEl) extIdEl.textContent = resolveExtensionId(chromeApi) || '(unavailable)';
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
    const testBtn = query('#btn-test');
    clearFieldError(input, statusEl, { hide: false, clearText: false });
    const raw = (input?.value || '').trim();
    if (testBtn) {
      testBtn.disabled = true;
      if (typeof testBtn.setAttribute === 'function') {
        testBtn.setAttribute('aria-busy', 'true');
      }
    }
    setStatus('Checking connection…');
    try {
      if (raw) {
        const res = await probeServerImpl(raw, { timeoutMs: 2000 });
        if (res.ok) {
          const pair = res.status?.active_pair || res.status?.language_pair || '';
          const mode = res.status?.mode || 'web';
          setStatus(`Connected to ${res.baseUrl} (${mode}${pair ? `, ${pair}` : ''}).`, 'ok');
        } else {
          const message = res.code === 'origin_refused'
            ? formatOriginRefusedMessage(res.error)
            : (res.error || 'Could not reach Diglota at that address.');
          if (statusEl) statusEl.className = 'status err';
          setFieldError(input, statusEl, message, { hideOnClear: false });
        }
        return;
      }
      const found = await discoverServerImpl({ timeoutMs: 1500 });
      if (found.ok) {
        const pair = found.status?.active_pair || found.status?.language_pair || '';
        const mode = found.status?.mode || 'web';
        setStatus(`Auto-discovered ${found.baseUrl} (${mode}${pair ? `, ${pair}` : ''}).`, 'ok');
      } else if (found.code === 'origin_refused') {
        setStatus(formatOriginRefusedMessage(found.error), 'err');
      } else {
        setStatus(found.error || 'No running Diglota server found.', 'err');
      }
    } finally {
      if (testBtn) {
        testBtn.disabled = false;
        if (typeof testBtn.removeAttribute === 'function') {
          testBtn.removeAttribute('aria-busy');
        }
      }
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
    const id = resolveExtensionId(chromeApi);
    if (!id) return;
    try {
      await nav.clipboard.writeText(id);
      setStatus('Copied extension ID to clipboard.', 'ok', '#copy-status-msg');
    } catch {
      setStatus('Select and copy the extension ID above.', '', '#copy-status-msg');
    }
  }

  function bind() {
    const form = query('#server-form');
    if (form) {
      form.addEventListener('submit', (event) => {
        if (event && typeof event.preventDefault === 'function') {
          event.preventDefault();
        }
        return handleSave();
      });
    } else {
      query('#btn-save')?.addEventListener('click', handleSave);
    }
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
  installGlobalErrorHandlers('extension-options');
  const controller = createOptionsController();
  controller.bind();
  controller.init().catch((err) => {
    logError('extension-options', 'Options initialization failed', err);
  });
}

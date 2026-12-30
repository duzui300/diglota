import { $, clearFieldError, setFieldError, setStatusBanner } from './vendor/dom.js';
import { runFocusPreservingAction } from './vendor/busy-action.js';
import {
  clearRecentErrors,
  getRecentErrors,
  installGlobalErrorHandlers,
  logError,
  logWarn,
  renderDiagnosticsListHtml,
} from './vendor/diag.js';
import { THEME_STORAGE_KEY, applyThemeToDocument, resolveTheme } from './vendor/theme.js';
import {
  STORAGE_KEYS,
  clearStoredDiagnostics,
  installExtensionDiagnosticsSink,
  mergeDiagnosticsEntries,
  normalizeStoredDiagnostics,
  readStoredDiagnostics,
} from './lib/contracts.js';
import { discoverServer, normalizeServerUrl, probeServer } from './lib/server.js';

export const STORAGE_SERVER_KEY = STORAGE_KEYS.serverUrl;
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
  let storedDiagnostics = [];
  let diagRenderSeq = 0;

  function renderDiagnosticsEntries(entries) {
    const countEl = query('#diag-count');
    if (countEl) {
      countEl.textContent = `(${entries.length} ${entries.length === 1 ? 'event' : 'events'})`;
    }
    const listEl = query('#diag-list');
    if (!listEl) return;
    listEl.innerHTML = renderDiagnosticsListHtml(entries, { defaultScope: 'extension' });
  }

  function currentDiagnostics(stored = storedDiagnostics) {
    return mergeDiagnosticsEntries(stored, getRecentErrors());
  }

  function setStatus(message, kind = '', selector = '#status-msg') {
    const el = query(selector) || query('#status-msg');
    if (!el) return;
    setStatusBanner(el, message, {
      baseClass: 'status',
      kind,
      politeness: kind === 'err' ? 'assertive' : 'polite',
    });
  }

  async function init() {
    const stored = await chromeApi.storage.local.get([
      STORAGE_SERVER_KEY,
      STORAGE_THEME_KEY,
      STORAGE_KEYS.diagnostics,
    ]);
    const theme = resolveTheme(stored[STORAGE_THEME_KEY], win);
    applyThemeToDocument(theme, doc);

    const input = query('#server-url');
    if (input) input.value = stored[STORAGE_SERVER_KEY] || '';

    const extIdEl = query('#ext-id');
    if (extIdEl) extIdEl.textContent = resolveExtensionId(chromeApi) || '(unavailable)';

    diagRenderSeq += 1;
    storedDiagnostics = normalizeStoredDiagnostics(stored[STORAGE_KEYS.diagnostics]);
    renderDiagnosticsEntries(currentDiagnostics());
  }

  function renderDiagnostics(entriesOverride = null) {
    if (Array.isArray(entriesOverride)) {
      diagRenderSeq += 1;
      storedDiagnostics = normalizeStoredDiagnostics(entriesOverride);
      renderDiagnosticsEntries(currentDiagnostics());
      return Promise.resolve();
    }
    renderDiagnosticsEntries(currentDiagnostics());
    const seq = ++diagRenderSeq;
    return readStoredDiagnostics(chromeApi).then((stored) => {
      if (seq !== diagRenderSeq) return;
      storedDiagnostics = stored;
      renderDiagnosticsEntries(currentDiagnostics());
    });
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
          { hideOnClear: false, clearClasses: 'err' },
        );
        return;
      }
      clearFieldError(input, statusEl, { hide: false, clearText: false, clearClasses: 'err' });
      input.value = normalized;
      await chromeApi.storage.local.set({ [STORAGE_SERVER_KEY]: normalized });
      setStatus(`Saved custom server: ${normalized}`, 'ok');
      return;
    }
    clearFieldError(input, statusEl, { hide: false, clearText: false, clearClasses: 'err' });
    await chromeApi.storage.local.set({ [STORAGE_SERVER_KEY]: '' });
    setStatus('Saved. Using automatic local server discovery.', 'ok');
  }

  async function handleTest() {
    const input = query('#server-url');
    const statusEl = query('#status-msg');
    const testBtn = query('#btn-test');
    const runProbe = async () => {
      clearFieldError(input, statusEl, { hide: false, clearText: false, clearClasses: 'err' });
      const raw = (input?.value || '').trim();
      setStatus('Checking connection…');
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
          setFieldError(input, statusEl, message, { hideOnClear: false, clearClasses: 'err' });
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
    };
    if (testBtn) {
      await runFocusPreservingAction(testBtn, runProbe);
    } else {
      await runProbe();
    }
  }

  async function handleReset() {
    const input = query('#server-url');
    if (input) input.value = '';
    clearFieldError(input, query('#status-msg'), { hide: false, clearText: false, clearClasses: 'err' });
    await chromeApi.storage.local.set({ [STORAGE_SERVER_KEY]: '' });
    setStatus('Reset to automatic discovery.', 'ok');
  }

  async function handleCopyId() {
    const id = resolveExtensionId(chromeApi);
    if (!id) {
      setStatus('Extension ID is unavailable in this browser context.', 'err', '#copy-status-msg');
      return;
    }
    try {
      await nav.clipboard.writeText(id);
      setStatus('Copied extension ID to clipboard.', 'ok', '#copy-status-msg');
    } catch (err) {
      logWarn('extension-options', 'Failed to copy extension ID', err);
      renderDiagnostics();
      setStatus('Select and copy the extension ID above.', '', '#copy-status-msg');
    }
  }

  async function handleCopyDiagnostics() {
    const seq = ++diagRenderSeq;
    const stored = await readStoredDiagnostics(chromeApi);
    if (seq === diagRenderSeq) {
      storedDiagnostics = stored;
    }
    const entries = currentDiagnostics(stored);
    const payload = JSON.stringify({
      generatedAt: new Date().toISOString(),
      source: 'extension-options',
      count: entries.length,
      entries,
    }, null, 2);
    try {
      if (!nav?.clipboard?.writeText) {
        throw new Error('Clipboard API is unavailable.');
      }
      await nav.clipboard.writeText(payload);
      setStatus('Copied diagnostics to clipboard.', 'ok', '#diag-status-msg');
    } catch (err) {
      logWarn('extension-options', 'Failed to copy diagnostics', err);
      renderDiagnostics();
      setStatus('Could not copy diagnostics to clipboard.', 'err', '#diag-status-msg');
    }
  }

  async function handleClearDiagnostics() {
    diagRenderSeq += 1;
    clearRecentErrors();
    storedDiagnostics = [];
    renderDiagnosticsEntries([]);
    await clearStoredDiagnostics(chromeApi);
    setStatus('Diagnostics cleared.', 'ok', '#diag-status-msg');
  }

  function runAsync(action, fn, statusSelector = '#status-msg') {
    return (event) => Promise.resolve()
      .then(() => fn(event))
      .catch((err) => {
        logError('extension-options', `${action} failed`, err);
        renderDiagnostics();
        setStatus(err?.message || `${action} failed.`, 'err', statusSelector);
      });
  }

  function bind() {
    const form = query('#server-form');
    if (form) {
      form.addEventListener('submit', (event) => {
        if (event && typeof event.preventDefault === 'function') {
          event.preventDefault();
        }
        return Promise.resolve()
          .then(() => handleSave())
          .catch((err) => {
            logError('extension-options', 'Save settings failed', err);
            renderDiagnostics();
            setStatus(err?.message || 'Save settings failed.', 'err');
          });
      });
    } else {
      query('#btn-save')?.addEventListener('click', runAsync('Save settings', handleSave));
    }
    query('#btn-test')?.addEventListener('click', runAsync('Test connection', handleTest));
    query('#btn-reset')?.addEventListener('click', runAsync('Reset settings', handleReset));
    query('#btn-copy-id')?.addEventListener(
      'click',
      runAsync('Copy extension ID', handleCopyId, '#copy-status-msg'),
    );
    query('#btn-copy-diag')?.addEventListener(
      'click',
      runAsync('Copy diagnostics', handleCopyDiagnostics, '#diag-status-msg'),
    );
    query('#btn-clear-diag')?.addEventListener(
      'click',
      runAsync('Clear diagnostics', handleClearDiagnostics, '#diag-status-msg'),
    );

    const onStorageChanged = (changes, areaName) => {
      if (areaName && areaName !== 'local') return;
      if (!changes || !Object.prototype.hasOwnProperty.call(changes, STORAGE_KEYS.diagnostics)) return;
      diagRenderSeq += 1;
      storedDiagnostics = normalizeStoredDiagnostics(changes[STORAGE_KEYS.diagnostics]?.newValue);
      renderDiagnosticsEntries(currentDiagnostics());
    };
    chromeApi?.storage?.onChanged?.addListener?.(onStorageChanged);
    win?.addEventListener?.('unload', () => {
      chromeApi?.storage?.onChanged?.removeListener?.(onStorageChanged);
    });
  }

  return {
    setStatus,
    init,
    renderDiagnostics,
    handleSave,
    handleTest,
    handleReset,
    handleCopyId,
    handleCopyDiagnostics,
    handleClearDiagnostics,
    bind,
  };
}

export function bootOptionsPage() {
  installExtensionDiagnosticsSink(typeof chrome !== 'undefined' ? chrome : null);
  installGlobalErrorHandlers('extension-options');
  const controller = createOptionsController();
  controller.bind();
  return controller.init().catch((err) => {
    logError('extension-options', 'Options initialization failed', err);
  });
}

if (typeof document !== 'undefined' && typeof chrome !== 'undefined' && chrome?.storage?.local) {
  bootOptionsPage();
}

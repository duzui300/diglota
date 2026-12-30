/**
 * Shared constants, status helpers, protocol guards, and runtime message
 * action contracts for the Diglota browser extension.
 */

import {
  MAX_RECENT_ERRORS,
  addDiagnosticsListener,
  sanitizeDiagnosticsEntry,
} from '../vendor/diag.js';

export const STORAGE_KEYS = Object.freeze({
  serverUrl: 'diglota.serverUrl',
  lastBaseUrl: 'diglota.lastBaseUrl',
  jobs: 'diglota.jobs',
  choice: 'diglota.choice',
  notified: 'diglota.notifiedIds',
  badgeFlag: 'diglota.badgeFlag',
  diagnostics: 'diglota.diagnostics',
});

export const DEFAULT_CHOICE = Object.freeze({
  level: 'auto',
  ratio: null,
  weave: 'chunk',
});

export const MIN_SELECTION_WORDS = 120;
export const DEFAULT_SUBMIT_LABEL = 'Weave & save to Diglota';

export const UNSUPPORTED_PROTOCOLS = new Set([
  'chrome:',
  'edge:',
  'about:',
  'chrome-extension:',
  'moz-extension:',
  'devtools:',
  'view-source:',
  'chrome-search:',
  'brave:',
  'opera:',
  'vivaldi:',
]);

export const ACTIONS = Object.freeze({
  DISCOVER: 'discover',
  GET_STATE: 'getState',
  TRACK_JOB: 'trackJob',
  POLL_NOW: 'pollNow',
  CANCEL_JOB: 'cancelJob',
  DISMISS_JOB: 'dismissJob',
  OPEN_LESSON: 'openLesson',
  OPEN_APP: 'openApp',
  CLEAR_BADGE: 'clearBadge',
  SAVE_CHOICE: 'saveChoice',
});

export function isUnsupportedUrl(rawUrl) {
  const value = String(rawUrl || '').trim();
  if (!value) return false;
  const colonIdx = value.indexOf(':');
  if (colonIdx <= 0) return false;
  const protocol = value.slice(0, colonIdx + 1).toLowerCase();
  return UNSUPPORTED_PROTOCOLS.has(protocol);
}

export function isWeaveReady(status) {
  return Boolean(status?.weave_ready ?? status?.llm?.weave?.ready ?? status?.llm?.ready);
}

export function targetLabelFromStatus(status) {
  return status?.language?.target?.name || 'target language';
}

export function pairCodeFromStatus(status) {
  const base = status?.language?.base?.code;
  const target = status?.language?.target?.code;
  if (base && target) return `${base.toUpperCase()} → ${target.toUpperCase()}`;
  return (status?.active_pair || status?.language_pair || 'Diglota').toUpperCase();
}

export function isFocusWithin(doc, container) {
  if (!doc || !container) return false;
  const active = doc.activeElement;
  if (!active) return false;
  return active === container || (typeof container.contains === 'function' && container.contains(active));
}

export function isFocusLost(doc) {
  if (!doc) return false;
  const active = doc.activeElement;
  if (!active || active === doc.body || active === doc.documentElement) return true;
  if (active.isConnected === false) return true;
  if (active.hidden) return true;
  if (typeof active.closest === 'function' && active.closest('[hidden]')) return true;
  return false;
}

const diagWriteQueues = new WeakMap();
const installedDiagSinks = new WeakMap();

function getStorageLocal(chromeApi) {
  const local = chromeApi?.storage?.local;
  if (!local || typeof local.get !== 'function' || typeof local.set !== 'function') {
    return null;
  }
  return local;
}

function enqueueDiagOp(storageLocal, op) {
  const prev = diagWriteQueues.get(storageLocal) || Promise.resolve();
  const next = prev.then(op, op);
  diagWriteQueues.set(storageLocal, next.catch(() => {}));
  return next;
}

function diagnosticFingerprint(entry) {
  return JSON.stringify([
    entry.ts,
    entry.level,
    entry.scope,
    entry.message,
    entry.error || null,
    entry.meta || null,
  ]);
}

export function normalizeStoredDiagnostics(entries) {
  if (!Array.isArray(entries)) return [];
  const cleaned = [];
  for (const raw of entries) {
    const entry = sanitizeDiagnosticsEntry(raw);
    if (entry) cleaned.push(entry);
  }
  return cleaned.slice(-MAX_RECENT_ERRORS);
}

export function mergeDiagnosticsEntries(storedEntries = [], localEntries = []) {
  const merged = [];
  const seen = new Set();
  const addList = (list) => {
    for (const raw of (Array.isArray(list) ? list : [])) {
      const entry = sanitizeDiagnosticsEntry(raw);
      if (!entry) continue;
      const key = diagnosticFingerprint(entry);
      if (seen.has(key)) continue;
      seen.add(key);
      merged.push(entry);
    }
  };
  addList(storedEntries);
  addList(localEntries);
  merged.sort((a, b) => (a.ts - b.ts));
  return merged.slice(-MAX_RECENT_ERRORS);
}

export function appendStoredDiagnostic(chromeApi, rawEntry) {
  const storageLocal = getStorageLocal(chromeApi);
  const entry = sanitizeDiagnosticsEntry(rawEntry);
  if (!storageLocal || !entry) return Promise.resolve([]);
  return enqueueDiagOp(storageLocal, async () => {
    try {
      const stored = await storageLocal.get([STORAGE_KEYS.diagnostics]);
      const existing = normalizeStoredDiagnostics(stored?.[STORAGE_KEYS.diagnostics]);
      existing.push(entry);
      const next = existing.slice(-MAX_RECENT_ERRORS);
      await storageLocal.set({ [STORAGE_KEYS.diagnostics]: next });
      return next;
    } catch {
      return [];
    }
  });
}

export async function readStoredDiagnostics(chromeApi) {
  const storageLocal = getStorageLocal(chromeApi);
  if (!storageLocal) return [];
  const pending = diagWriteQueues.get(storageLocal);
  if (pending) {
    try {
      await pending;
    } catch {
      // Ignore pending write failures.
    }
  }
  try {
    const stored = await storageLocal.get([STORAGE_KEYS.diagnostics]);
    return normalizeStoredDiagnostics(stored?.[STORAGE_KEYS.diagnostics]);
  } catch {
    return [];
  }
}

export function clearStoredDiagnostics(chromeApi) {
  const storageLocal = getStorageLocal(chromeApi);
  if (!storageLocal) return Promise.resolve();
  return enqueueDiagOp(storageLocal, async () => {
    try {
      await storageLocal.set({ [STORAGE_KEYS.diagnostics]: [] });
    } catch {
      // Ignore storage write failures.
    }
  });
}

export function installExtensionDiagnosticsSink(chromeApi) {
  const storageLocal = getStorageLocal(chromeApi);
  if (!storageLocal) return () => {};
  const existing = installedDiagSinks.get(storageLocal);
  if (existing) return existing;
  const unsubscribe = addDiagnosticsListener((entry) => {
    void appendStoredDiagnostic(chromeApi, entry);
  });
  const teardown = () => {
    installedDiagSinks.delete(storageLocal);
    unsubscribe();
  };
  installedDiagSinks.set(storageLocal, teardown);
  return teardown;
}

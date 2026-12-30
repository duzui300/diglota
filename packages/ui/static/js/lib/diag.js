/**
 * Local-only client diagnostics helpers shared between the web UI and
 * the MV3 browser extension (synced to packages/extension/vendor/diag.js).
 *
 * Zero external dependencies. Never transmits telemetry or logs sensitive
 * article bodies, selection text, or credentials.
 */

import { escapeHtml } from './dom.js';

const PREFIX = '[diglota]';
export const MAX_RECENT_ERRORS = 50;
const MAX_MESSAGE_CHARS = 240;
const MAX_META_STRING_CHARS = 160;
const SENSITIVE_KEY_RE = /^(text|html|body|content|selection|selectiontext|fallbacktext|prose|cookie|token|authorization|password|secret|apikey|api_key)$/i;

const recentErrors = [];
const entryListeners = new Set();
const installedTargets = new WeakSet();

function truncate(value, maxLen) {
  const str = String(value ?? '').replace(/\s+/g, ' ').trim();
  if (str.length <= maxLen) return str;
  return `${str.slice(0, maxLen - 1)}…`;
}

function sanitizeUrl(raw) {
  const str = String(raw || '').trim();
  if (!str) return '';
  return truncate(str.split(/[?#]/)[0], MAX_META_STRING_CHARS);
}

function formatError(err) {
  if (err == null) return null;
  if (typeof err === 'string') {
    return { message: truncate(err, MAX_MESSAGE_CHARS) };
  }
  if (typeof err === 'object') {
    const out = {};
    if (typeof err.name === 'string' && err.name.trim()) {
      out.name = truncate(err.name, 64);
    }
    if (typeof err.message === 'string' && err.message.trim()) {
      out.message = truncate(err.message, MAX_MESSAGE_CHARS);
    }
    if (typeof err.status === 'number' && Number.isFinite(err.status)) {
      out.status = err.status;
    }
    if (typeof err.code === 'string' && err.code.trim()) {
      out.code = truncate(err.code, 64);
    }
    const rawRequestId = typeof err.requestId === 'string' && err.requestId.trim()
      ? err.requestId
      : (err.data && typeof err.data.request_id === 'string' && err.data.request_id.trim()
        ? err.data.request_id
        : '');
    if (rawRequestId) {
      out.requestId = truncate(rawRequestId, 64);
    }
    if (Object.keys(out).length > 0) return out;
  }
  return { message: truncate(err, MAX_MESSAGE_CHARS) };
}

function sanitizeMeta(meta) {
  if (!meta || typeof meta !== 'object') return null;
  const out = {};
  for (const [key, value] of Object.entries(meta)) {
    if (!key || SENSITIVE_KEY_RE.test(key)) continue;
    if (value === undefined || value === null) continue;
    if (typeof value === 'boolean' || typeof value === 'number') {
      if (typeof value === 'number' && !Number.isFinite(value)) continue;
      out[key] = value;
    } else if (typeof value === 'string') {
      const cleaned = key === 'filename' || key === 'url'
        ? sanitizeUrl(value)
        : truncate(value, MAX_META_STRING_CHARS);
      if (cleaned) out[key] = cleaned;
    }
  }
  return Object.keys(out).length ? out : null;
}

function isErrorLike(value) {
  if (!value) return false;
  if (value instanceof Error) return true;
  if (typeof value === 'string') return true;
  if (typeof value === 'object') {
    return (
      typeof value.message === 'string'
      || typeof value.stack === 'string'
      || (typeof value.name === 'string' && /error/i.test(value.name))
    );
  }
  return false;
}

function cloneEntry(item) {
  return {
    ...item,
    ...(item.error ? { error: { ...item.error } } : {}),
    ...(item.meta ? { meta: { ...item.meta } } : {}),
  };
}

function pushEntry(entry) {
  if (recentErrors.length >= MAX_RECENT_ERRORS) {
    recentErrors.shift();
  }
  recentErrors.push(entry);
}

function notifyListeners(entry) {
  if (!entryListeners.size) return;
  for (const listener of [...entryListeners]) {
    try {
      listener(cloneEntry(entry));
    } catch {
      // Ignore listener failures to prevent recursive logging loops.
    }
  }
}

export function sanitizeDiagnosticsEntry(rawEntry) {
  if (!rawEntry || typeof rawEntry !== 'object') return null;
  const cleanScope = truncate(rawEntry.scope || 'app', 48) || 'app';
  const cleanMessage = truncate(rawEntry.message || 'Unexpected event', MAX_MESSAGE_CHARS);
  const ts = typeof rawEntry.ts === 'number' && Number.isFinite(rawEntry.ts) ? rawEntry.ts : Date.now();
  const level = rawEntry.level === 'error' ? 'error' : 'warn';
  const entry = {
    ts,
    level,
    scope: cleanScope,
    message: cleanMessage,
  };
  if (rawEntry.error != null) {
    const errInfo = formatError(rawEntry.error);
    if (errInfo) entry.error = errInfo;
  }
  if (rawEntry.meta && typeof rawEntry.meta === 'object') {
    const metaInfo = sanitizeMeta(rawEntry.meta);
    if (metaInfo) entry.meta = metaInfo;
  }
  return entry;
}

function recordEntry(level, scope, message, errorOrMeta = null, meta = null) {
  const cleanScope = truncate(scope || 'app', 48) || 'app';
  const cleanMessage = truncate(message || 'Unexpected event', MAX_MESSAGE_CHARS);

  let errInfo = null;
  let metaInfo = null;
  if (meta !== null && meta !== undefined) {
    errInfo = formatError(errorOrMeta);
    metaInfo = sanitizeMeta(meta);
  } else if (isErrorLike(errorOrMeta)) {
    errInfo = formatError(errorOrMeta);
  } else if (errorOrMeta && typeof errorOrMeta === 'object') {
    metaInfo = sanitizeMeta(errorOrMeta);
  }

  const entry = {
    ts: Date.now(),
    level,
    scope: cleanScope,
    message: cleanMessage,
  };
  if (errInfo) entry.error = errInfo;
  if (metaInfo) entry.meta = metaInfo;

  pushEntry(entry);

  const label = `${PREFIX} [${cleanScope}] ${cleanMessage}`;
  const detail = {};
  if (errInfo) detail.error = errInfo;
  if (metaInfo) detail.meta = metaInfo;
  const hasDetail = Object.keys(detail).length > 0;

  try {
    const fn = level === 'error'
      ? (typeof console !== 'undefined' && typeof console.error === 'function' ? console.error : null)
      : (typeof console !== 'undefined' && typeof console.warn === 'function' ? console.warn : null);
    if (fn) {
      if (hasDetail) fn.call(console, label, detail);
      else fn.call(console, label);
    }
  } catch {
    // Ignore console failures in restricted environments.
  }

  notifyListeners(entry);
  return entry;
}

export function addDiagnosticsListener(listener) {
  if (typeof listener !== 'function') {
    return () => {};
  }
  entryListeners.add(listener);
  return () => {
    entryListeners.delete(listener);
  };
}

export function recordExternalEntry(rawEntry) {
  const entry = sanitizeDiagnosticsEntry(rawEntry);
  if (!entry) return null;
  pushEntry(entry);
  return cloneEntry(entry);
}

export function logWarn(scope, message, errorOrMeta = null, meta = null) {
  return recordEntry('warn', scope, message, errorOrMeta, meta);
}

export function logError(scope, message, errorOrMeta = null, meta = null) {
  return recordEntry('error', scope, message, errorOrMeta, meta);
}

export function getRecentErrors() {
  return recentErrors.map(cloneEntry);
}

export function clearRecentErrors() {
  recentErrors.length = 0;
}

function formatDiagTime(ts) {
  try {
    return new Date(ts).toISOString().slice(11, 19);
  } catch {
    return '';
  }
}

export function renderDiagnosticsListHtml(entries, { defaultScope = 'app' } = {}) {
  const list = Array.isArray(entries) ? entries : [];
  if (!list.length) {
    return '<p class="small muted" style="margin:0">No recent errors recorded.</p>';
  }
  const items = [...list].reverse().map((entry) => {
    const time = formatDiagTime(entry.ts);
    const level = entry.level === 'error' ? 'error' : 'warn';
    const scope = entry.scope || defaultScope;
    const message = entry.message || '';
    const errMsg = entry.error?.message && entry.error.message !== message ? entry.error.message : '';
    const reqId = entry.error?.requestId || '';
    return `
      <li class="diag-item">
        <div class="diag-meta">
          <span class="diag-badge${level === 'error' ? ' err' : ''}">${escapeHtml(level)}</span>
          <strong>${escapeHtml(scope)}</strong>
          ${time ? `<span class="small muted">${escapeHtml(time)}</span>` : ''}
          ${reqId ? `<code>req:${escapeHtml(reqId)}</code>` : ''}
        </div>
        <div>${escapeHtml(message)}${errMsg ? ` — <span class="muted">${escapeHtml(errMsg)}</span>` : ''}</div>
      </li>`;
  }).join('');
  return `<div class="diag-region" tabindex="0" role="region" aria-label="Recent diagnostics"><ul class="diag-items">${items}</ul></div>`;
}

export function installGlobalErrorHandlers(scope = 'app', target = globalThis) {
  if (!target || typeof target.addEventListener !== 'function') {
    return () => {};
  }
  if (installedTargets.has(target)) {
    return () => {};
  }
  installedTargets.add(target);

  const onError = (event) => {
    const err = event && (event.error || event.message || 'Uncaught error');
    const meta = {};
    if (event && typeof event.filename === 'string' && event.filename) {
      meta.filename = event.filename;
    }
    if (event && typeof event.lineno === 'number' && event.lineno > 0) {
      meta.lineno = event.lineno;
    }
    if (event && typeof event.colno === 'number' && event.colno > 0) {
      meta.colno = event.colno;
    }
    logError(scope, 'Uncaught error', err, Object.keys(meta).length ? meta : null);
  };

  const onUnhandledRejection = (event) => {
    const reason = event && 'reason' in event ? event.reason : 'Unhandled promise rejection';
    logError(scope, 'Unhandled promise rejection', reason);
  };

  target.addEventListener('error', onError);
  target.addEventListener('unhandledrejection', onUnhandledRejection);

  return () => {
    if (typeof target.removeEventListener === 'function') {
      target.removeEventListener('error', onError);
      target.removeEventListener('unhandledrejection', onUnhandledRejection);
    }
    installedTargets.delete(target);
  };
}

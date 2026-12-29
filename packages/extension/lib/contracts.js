/**
 * Shared constants, status helpers, protocol guards, and runtime message
 * action contracts for the Diglota browser extension.
 */

export const STORAGE_KEYS = Object.freeze({
  serverUrl: 'diglota.serverUrl',
  lastBaseUrl: 'diglota.lastBaseUrl',
  jobs: 'diglota.jobs',
  choice: 'diglota.choice',
  notified: 'diglota.notifiedIds',
  badgeFlag: 'diglota.badgeFlag',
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

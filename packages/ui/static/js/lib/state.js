import { api, invalidateGlossary } from './api.js';
import { $ } from './dom.js';
import { logWarn } from './diag.js';
import { emitPairChanged, emitReaderPairChanged, emitReadingModeChanged } from './events.js';
import {
  activeReadingAids,
  getLanguagePair,
  hydrateLanguage,
  syncLanguageLabels as defaultSyncLanguageLabels,
} from './language-state.js';
import { normalizeTheme } from './theme.js';

function defaultSyncDuePill(status) {
  if (typeof document === 'undefined' || !status) return;
  const due = Number(status.due || 0);
  const newReady = Number(status.new_ready || 0);
  const reviewable = due + newReady;
  const pill = $('#due-pill');
  if (pill) {
    pill.hidden = !reviewable;
    pill.textContent = reviewable;
  }
  const subDue = $('#sub-tab-due-count');
  if (subDue) {
    subDue.hidden = !reviewable;
    subDue.textContent = reviewable;
  }
}

const shellHooks = {
  syncActiveTab: () => {},
  syncDuePill: defaultSyncDuePill,
  syncLanguageLabels: defaultSyncLanguageLabels,
  syncShellPrefs: () => {},
};

export function registerShellHooks(hooks = {}) {
  if (typeof hooks.syncActiveTab === 'function') shellHooks.syncActiveTab = hooks.syncActiveTab;
  if (typeof hooks.syncDuePill === 'function') shellHooks.syncDuePill = hooks.syncDuePill;
  if (typeof hooks.syncLanguageLabels === 'function') shellHooks.syncLanguageLabels = hooks.syncLanguageLabels;
  if (typeof hooks.syncShellPrefs === 'function') shellHooks.syncShellPrefs = hooks.syncShellPrefs;
}

export const store = {
  get(key, fallback) {
    try {
      const raw = localStorage.getItem(`diglot.${key}`);
      return raw === null ? fallback : JSON.parse(raw);
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try { localStorage.setItem(`diglot.${key}`, JSON.stringify(value)); } catch {}
  },
};

const VALID_READING_MODES = new Set(['bilingual', 'fade', 'target']);
const VALID_GLOSS_MODES = new Set(['adaptive', 'all', 'off']);

function initialTheme() {
  return normalizeTheme(store.get('theme', 'paper'));
}

function initialReadingMode() {
  const saved = store.get('readingMode', null);
  if (VALID_READING_MODES.has(saved)) return saved;
  if (store.get('esOnly', false)) return 'target';
  if (store.get('dim', false)) return 'fade';
  return 'bilingual';
}

function initialGlossMode() {
  const saved = store.get('glossMode', null);
  if (VALID_GLOSS_MODES.has(saved)) return saved;
  if (store.get('gloss', true) === false) return 'off';
  return 'adaptive';
}

function initialShortcutsEnabled() {
  const saved = store.get('shortcutsEnabled', true);
  return typeof saved === 'boolean' ? saved : true;
}

function initialReadingAids() {
  const saved = store.get('readingAids', {});
  return (saved && typeof saved === 'object' && !Array.isArray(saved)) ? { ...saved } : {};
}

export const prefs = {
  theme: initialTheme(),
  readingMode: initialReadingMode(),
  glossMode: initialGlossMode(),
  size: store.get('size', 19.5),
  shortcutsEnabled: initialShortcutsEnabled(),
  readingAids: initialReadingAids(),
};

function readingAidKey(aid) {
  return aid && aid.lang ? `${aid.lang}:${aid.id}` : String(aid?.id || '');
}

export function getReadingAidMode(aid) {
  if (!aid || !aid.id) return 'off';
  const modes = Array.isArray(aid.modes) && aid.modes.length ? aid.modes : ['off'];
  const key = readingAidKey(aid);
  const saved = prefs.readingAids[key] ?? prefs.readingAids[aid.id];
  if (typeof saved === 'string' && modes.includes(saved)) return saved;
  return modes.includes(aid.default_mode) ? aid.default_mode : modes[0];
}

export function setReadingAidMode(aid, mode) {
  if (!aid || !aid.id) return;
  const modes = Array.isArray(aid.modes) && aid.modes.length ? aid.modes : ['off'];
  if (!modes.includes(mode)) return;
  prefs.readingAids = {
    ...prefs.readingAids,
    [readingAidKey(aid)]: mode,
  };
  store.set('readingAids', prefs.readingAids);
  applyPrefs();
}

export const STAGE_ORDER = [
  ['new', 'New', 'var(--stage-1)'],
  ['learning', 'Learning', 'var(--stage-2)'],
  ['young', 'Young', 'var(--stage-3)'],
  ['mature', 'Mature', 'var(--stage-4)'],
];

let lastAppliedReadingMode = null;
let readerPairOverride = null;

export function getReaderPair() {
  return readerPairOverride;
}

export function getEffectiveReadingAidPair() {
  return readerPairOverride || getLanguagePair();
}

export function setReaderPair(pair) {
  const next = (pair && typeof pair === 'object') ? pair : null;
  const prev = readerPairOverride;
  if (prev === next && (!prev || prev.id === next?.id)) return readerPairOverride;
  readerPairOverride = next;
  emitReaderPairChanged(next);
  return readerPairOverride;
}

export function applyPrefs() {
  if (typeof document === 'undefined') return;
  const theme = normalizeTheme(prefs.theme);
  const readingMode = VALID_READING_MODES.has(prefs.readingMode) ? prefs.readingMode : 'bilingual';
  const glossMode = VALID_GLOSS_MODES.has(prefs.glossMode) ? prefs.glossMode : 'adaptive';

  shellHooks.syncShellPrefs({
    theme,
    size: prefs.size,
    readingMode,
    glossMode,
    readingAids: activeReadingAids(getEffectiveReadingAidPair()),
    getReadingAidMode,
  });

  if (readingMode !== lastAppliedReadingMode) {
    lastAppliedReadingMode = readingMode;
    emitReadingModeChanged(readingMode);
  }
}

export function savePref(key, value) {
  prefs[key] = value;
  store.set(key, value);
  applyPrefs();
}

export let statusInfo = null;

export async function refreshDuePill() {
  try {
    const status = await api('/api/status');
    statusInfo = status;
    shellHooks.syncDuePill(status);
    hydrateLanguage(status);
    shellHooks.syncLanguageLabels();
    return status;
  } catch (err) {
    logWarn('state', 'Failed to refresh status', err);
    return null;
  }
}

export async function switchLanguagePair(pairId) {
  await api('/api/settings', { method: 'POST', body: { active_pair: pairId } });
  invalidateGlossary();
  await refreshDuePill();
  shellHooks.syncLanguageLabels();
  emitPairChanged(pairId);
}

export function setActiveTab(name) {
  shellHooks.syncActiveTab(name);
}

const routeCleanups = new Set();

export function registerRouteCleanup(fn) {
  if (typeof fn !== 'function') return () => {};
  routeCleanups.add(fn);
  return () => {
    routeCleanups.delete(fn);
  };
}

export function runRouteCleanups() {
  for (const fn of [...routeCleanups]) {
    routeCleanups.delete(fn);
    try {
      fn();
    } catch (err) {
      logWarn('state', 'Route cleanup failed', err);
    }
  }
}

import { $, $$ } from './dom.js';
import { api, invalidateGlossary } from './api.js';
import { hydrateLanguage, syncLanguageLabels } from './language.js';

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

const VALID_THEMES = new Set(['paper', 'sepia', 'night']);
const VALID_READING_MODES = new Set(['bilingual', 'fade', 'target']);
const VALID_GLOSS_MODES = new Set(['adaptive', 'all', 'off']);

function initialTheme() {
  const saved = store.get('theme', 'paper');
  return VALID_THEMES.has(saved) ? saved : 'paper';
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

export const prefs = {
  theme: initialTheme(),
  readingMode: initialReadingMode(),
  glossMode: initialGlossMode(),
  size: store.get('size', 19.5),
  shortcutsEnabled: initialShortcutsEnabled(),
};

export const STAGE_ORDER = [
  ['new', 'New', 'var(--stage-1)'],
  ['learning', 'Learning', 'var(--stage-2)'],
  ['young', 'Young', 'var(--stage-3)'],
  ['mature', 'Mature', 'var(--stage-4)'],
];

export function applyPrefs() {
  if (typeof document === 'undefined') return;
  const theme = VALID_THEMES.has(prefs.theme) ? prefs.theme : 'paper';
  document.documentElement.dataset.theme = theme;
  document.documentElement.style.setProperty('--reader-size', `${prefs.size}px`);
  const readingMode = VALID_READING_MODES.has(prefs.readingMode) ? prefs.readingMode : 'bilingual';
  const glossMode = VALID_GLOSS_MODES.has(prefs.glossMode) ? prefs.glossMode : 'adaptive';
  document.body.classList.toggle('dim-english', readingMode === 'fade');
  document.body.classList.toggle('es-only', readingMode === 'target');
  document.body.classList.toggle('gloss-adaptive', glossMode === 'adaptive');
  document.body.classList.toggle('gloss-all', glossMode === 'all');
  document.body.classList.toggle('hide-gloss', glossMode === 'off');
  $$('.theme-switch button').forEach((b) => b.classList.toggle('active', b.dataset.themeSet === theme));
  $$('#seg-reading-mode [data-reading-mode]').forEach((btn) => {
    const active = btn.dataset.readingMode === readingMode;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', String(active));
  });
  const glossSeg = $('#seg-gloss-mode');
  const glossDisabled = readingMode === 'target';
  if (glossSeg) {
    glossSeg.classList.toggle('is-disabled', glossDisabled);
    glossSeg.setAttribute('aria-disabled', String(glossDisabled));
  }
  $$('#seg-gloss-mode [data-gloss-mode]').forEach((btn) => {
    const active = btn.dataset.glossMode === glossMode;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', String(active));
    btn.disabled = glossDisabled;
  });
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
    const pill = $('#due-pill');
    if (pill) {
      pill.hidden = !status.due;
      pill.textContent = status.due;
    }
    hydrateLanguage(status);
    syncLanguageLabels();
  } catch {}
}

export async function switchLanguagePair(pairId) {
  await api('/api/settings', { method: 'POST', body: { active_pair: pairId } });
  invalidateGlossary();
  await refreshDuePill();
  syncLanguageLabels();
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('diglota:pair-changed', { detail: { pairId } }));
  }
}

export function setActiveTab(name) {
  $$('.tabs a').forEach((a) => a.classList.toggle('active', a.dataset.tab === name));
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
    try { fn(); } catch {}
  }
}

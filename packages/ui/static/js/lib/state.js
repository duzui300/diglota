/**
 * Shared client preferences, constants, status/grading state, and route cleanup registry.
 */

import { $, $$ } from './dom.js';
import { api, invalidateGlossary } from './api.js';
import { hydrateLanguage, loadLanguagePair, syncLanguageLabels } from './language.js';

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
    try { localStorage.setItem(`diglot.${key}`, JSON.stringify(value)); } catch { /* private mode */ }
  },
};

const VALID_READING_MODES = new Set(['bilingual', 'fade', 'target']);
const VALID_GLOSS_MODES = new Set(['adaptive', 'all', 'off']);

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

export const prefs = {
  theme: store.get('theme', 'paper'),
  pageColor: store.get('pageColor', ''),
  readingMode: initialReadingMode(),
  glossMode: initialGlossMode(),
  size: store.get('size', 19.5),
};

export const STAGE_ORDER = [
  ['new', 'New', 'var(--stage-1)'],
  ['learning', 'Learning', 'var(--stage-2)'],
  ['young', 'Young', 'var(--stage-3)'],
  ['mature', 'Mature', 'var(--stage-4)'],
];

export const REGISTER_LABELS = {
  news: 'News',
  essay: 'Essay',
  conversation: 'Conversation',
  academic: 'Academic',
  fiction: 'Fiction',
  unspecified: 'Other',
};

// The taxonomy's order, so the filter row does not reshuffle as the library
// grows -- a moving row has to be re-read every time.
export const REGISTER_ORDER = ['news', 'essay', 'conversation', 'academic', 'fiction', 'unspecified'];

function relativeLuminance(hex) {
  const match = /^#?([0-9a-f]{6})$/i.exec(String(hex || ''));
  if (!match) return 0.6;
  const value = parseInt(match[1], 16);
  const channel = (part) => {
    const c = part / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel((value >> 16) & 255)
    + 0.7152 * channel((value >> 8) & 255)
    + 0.0722 * channel(value & 255);
}

function pageTone(hex) {
  return relativeLuminance(hex) < 0.18 ? 'dark' : 'light';
}

export function themePageHex(theme) {
  return { paper: '#e9ece0', sepia: '#e4d6bd', night: '#151d17' }[theme] || '#e9ece0';
}

export function applyPrefs() {
  if (typeof document === 'undefined') return;
  document.documentElement.dataset.theme = prefs.theme;
  if (prefs.pageColor) {
    document.documentElement.style.setProperty('--page', prefs.pageColor);
    document.documentElement.dataset.pageTone = pageTone(prefs.pageColor);
  } else {
    document.documentElement.style.removeProperty('--page');
    delete document.documentElement.dataset.pageTone;
  }
  document.documentElement.style.setProperty('--reader-size', `${prefs.size}px`);
  const readingMode = VALID_READING_MODES.has(prefs.readingMode) ? prefs.readingMode : 'bilingual';
  const glossMode = VALID_GLOSS_MODES.has(prefs.glossMode) ? prefs.glossMode : 'adaptive';
  document.body.classList.toggle('dim-english', readingMode === 'fade');
  document.body.classList.toggle('es-only', readingMode === 'target');
  document.body.classList.toggle('gloss-adaptive', glossMode === 'adaptive');
  document.body.classList.toggle('gloss-all', glossMode === 'all');
  document.body.classList.toggle('hide-gloss', glossMode === 'off');
  $$('.theme-switch button').forEach((b) => b.classList.toggle('active',
    !prefs.pageColor && b.dataset.themeSet === prefs.theme));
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
  reportMode(key, value);
}

/* Mode changes are the one scaffolding signal the server cannot observe for
   itself -- it never sees which reading mode you were in. Sent with
   `sendBeacon`, which hands the request to the browser and returns
   immediately, so a toggle costs the reader nothing. Only fires on an actual
   change, which is a handful of events per session. */
export function reportMode(key, value) {
  let kind = null;
  if (key === 'readingMode') {
    if (value === 'target') kind = 'spanish-only';
    else if (value === 'fade') kind = 'focus';
  } else if (key === 'glossMode') {
    if (value === 'off') kind = 'gloss-off';
    else if (value === 'all') kind = 'gloss-on';
    else if (value === 'adaptive') kind = 'gloss-adaptive';
  }
  if (!kind || typeof navigator === 'undefined' || !navigator.sendBeacon) return;
  const slug = location.hash.startsWith('#/read/')
    ? decodeURIComponent(location.hash.replace('#/read/', '')) : null;
  try {
    navigator.sendBeacon('/api/scaffolding',
      new Blob([JSON.stringify({ kind, slug })], { type: 'application/json' }));
  } catch { /* telemetry must never break the reader */ }
}

export let gradingInfo = null;
export let statusInfo = null;

export function gradingNote() {
  if (!gradingInfo || gradingInfo.primary === 'jev') return '';
  if (gradingInfo.primary === 'local') {
    return `<div class="grading-note">No AI model is configured. Answers are checked locally
      against the lesson’s own wording.</div>`;
  }
  return `<div class="grading-note">No calibrated judge is configured. The tutor model
    grades these, so the scores are rougher than usual.</div>`;
}

export async function refreshDuePill() {
  try {
    const status = await api('/api/status');
    statusInfo = status;
    const pill = $('#due-pill');
    if (pill) {
      pill.hidden = !status.due;
      pill.textContent = status.due;
    }
    gradingInfo = status.grading || null;
    hydrateLanguage(status);
    await loadLanguagePair(api, '/api/languages');
    syncLanguageLabels();
  } catch { /* the pill is not worth an error toast */ }
}

export async function switchLanguagePair(pairId) {
  await api('/api/settings', { method: 'POST', body: { active_pair: pairId } });
  invalidateGlossary();
  await loadLanguagePair(api, '/api/languages');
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

/**
 * Register a cleanup callback to be invoked on the next hash route transition.
 * Returns an unsubscribe function if a view cleans up earlier (e.g. in-page re-render).
 */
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
    try { fn(); } catch { /* cleanup must never block navigation */ }
  }
}
